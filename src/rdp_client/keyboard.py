"""Windowsのキー入力を横取りし、RDPコントロールへUnicodeで送る。

RDPコントロールの入力ウィンドウ(IHWindowClass)は専用スレッドで動くため、Qtのイベント
フィルタでは拾えない。そこで低レベルキーボードフックを使う。対象は、登録した
セッションの入力ウィンドウにフォーカスがあるときだけで、それ以外のキーには触れない。
"""

import ctypes
import threading
from collections.abc import Callable
from ctypes import wintypes as w

from .keymap import is_printable, packet_messages, should_try_unicode

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_LRESULT = ctypes.c_ssize_t
_HOOKPROC = ctypes.WINFUNCTYPE(_LRESULT, ctypes.c_int, w.WPARAM, w.LPARAM)
_ENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", w.DWORD),
        ("scanCode", w.DWORD),
        ("flags", w.DWORD),
        ("time", w.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", w.DWORD),
        ("flags", w.DWORD),
        ("hwndActive", w.HWND),
        ("hwndFocus", w.HWND),
        ("hwndCapture", w.HWND),
        ("hwndMenuOwner", w.HWND),
        ("hwndMoveSize", w.HWND),
        ("hwndCaret", w.HWND),
        ("rcCaret", w.RECT),
    ]


def _declare(func, restype, *argtypes) -> None:
    func.restype = restype
    func.argtypes = argtypes


_declare(_user32.SetWindowsHookExW, w.HHOOK, ctypes.c_int, _HOOKPROC, w.HINSTANCE, w.DWORD)
_declare(_user32.CallNextHookEx, _LRESULT, w.HHOOK, ctypes.c_int, w.WPARAM, w.LPARAM)
_declare(_user32.UnhookWindowsHookEx, w.BOOL, w.HHOOK)
_declare(_user32.GetMessageW, ctypes.c_int, ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
_declare(_user32.PostMessageW, w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_declare(_user32.PostThreadMessageW, w.BOOL, w.DWORD, w.UINT, w.WPARAM, w.LPARAM)
_declare(_user32.EnumChildWindows, w.BOOL, w.HWND, _ENUMPROC, w.LPARAM)
_declare(_user32.GetClassNameW, ctypes.c_int, w.HWND, w.LPWSTR, ctypes.c_int)
_declare(_user32.GetGUIThreadInfo, w.BOOL, w.DWORD, ctypes.POINTER(_GUITHREADINFO))
_declare(_user32.GetWindowThreadProcessId, w.DWORD, w.HWND, ctypes.POINTER(w.DWORD))
_declare(_user32.GetKeyboardLayout, w.HKL, w.DWORD)
_declare(_user32.GetAsyncKeyState, w.SHORT, ctypes.c_int)
_declare(_user32.GetKeyState, w.SHORT, ctypes.c_int)
_declare(_user32.SetFocus, w.HWND, w.HWND)
_declare(_user32.IsChild, w.BOOL, w.HWND, w.HWND)
_declare(
    _user32.ToUnicodeEx, ctypes.c_int,
    w.UINT, w.UINT, ctypes.POINTER(ctypes.c_ubyte), w.LPWSTR, ctypes.c_int, w.UINT, w.HKL,
)
_declare(_kernel32.GetModuleHandleW, w.HMODULE, w.LPCWSTR)

_WH_KEYBOARD_LL = 13
_WM_QUIT = 0x0012
_LLKHF_UP = 0x80
_VK_SHIFT, _VK_CONTROL, _VK_MENU, _VK_CAPITAL = 0x10, 0x11, 0x12, 0x14
_VK_LWIN, _VK_RWIN = 0x5B, 0x5C
_INPUT_CLASS = "IHWindowClass"
_TOUNICODE_KEEP_STATE = 0x4  # デッドキーの内部状態を変えない


def _class_name(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(64)
    _user32.GetClassNameW(hwnd, buffer, 64)
    return buffer.value


def find_input_window(host: int) -> int | None:
    """hostの下にあるRDPコントロールの入力ウィンドウを探す（接続するまで存在しない）。"""
    found: list[int] = []

    def visit(hwnd, _):
        if _class_name(hwnd).startswith(_INPUT_CLASS):
            found.append(hwnd)
        return not found

    _user32.EnumChildWindows(host, _ENUMPROC(visit), 0)
    return found[0] if found else None


def post_text(input_window: int, text: str) -> bool:
    """textをUnicodeキーイベントとしてリモートへ送る。"""
    return all(
        _user32.PostMessageW(input_window, *message) for message in packet_messages(text)
    )


def _pressed(vk: int) -> bool:
    return bool(_user32.GetAsyncKeyState(vk) & 0x8000)


def _to_text(vk: int, scan: int, *, altgr: bool, layout: int) -> str:
    state = (ctypes.c_ubyte * 256)()
    if _pressed(_VK_SHIFT):
        state[_VK_SHIFT] = 0x80
    if altgr:
        state[_VK_CONTROL] = state[_VK_MENU] = 0x80
    if _user32.GetKeyState(_VK_CAPITAL) & 1:
        state[_VK_CAPITAL] = 1
    buffer = ctypes.create_unicode_buffer(8)
    count = _user32.ToUnicodeEx(vk, scan, state, buffer, 8, _TOUNICODE_KEEP_STATE, layout)
    return buffer.value[:count] if count > 0 else ""


class UnicodeKeyHook:
    """セッションの入力ウィンドウ宛ての文字キーをUnicodeに置き換えるフック。

    フックの応答が遅れるとPC全体のキー入力が重くなるため、UIとは別のスレッドで動かす。
    """

    def __init__(self, is_target: Callable[[int], bool]) -> None:
        self._is_target = is_target
        self._swallowed: set[int] = set()
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._ready = threading.Event()
        self._error = 0

    def start(self) -> None:
        if self._thread:
            return
        self._ready.clear()
        self._error = 0
        self._thread = threading.Thread(target=self._run, name="unicode-key-hook", daemon=True)
        self._thread.start()
        self._ready.wait()
        if self._error:
            self._thread = None
            raise ctypes.WinError(self._error)

    def stop(self) -> None:
        if not self._thread:
            return
        _user32.PostThreadMessageW(self._thread_id, _WM_QUIT, 0, 0)
        self._thread.join(2)
        self._thread = None
        self._swallowed.clear()

    def _run(self) -> None:
        self._thread_id = threading.get_native_id()
        proc = _HOOKPROC(self._on_key)
        hook = _user32.SetWindowsHookExW(
            _WH_KEYBOARD_LL, proc, _kernel32.GetModuleHandleW(None), 0
        )
        if not hook:
            self._error = ctypes.get_last_error() or 1
        self._ready.set()
        if not hook:
            return
        message = w.MSG()
        while _user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            pass
        _user32.UnhookWindowsHookEx(hook)

    def _on_key(self, code: int, wparam: int, lparam: int) -> int:
        try:
            if code == 0 and self._handle(_KBDLLHOOKSTRUCT.from_address(lparam)):
                return 1
        except Exception:  # noqa: BLE001  例外でPC全体のキー入力を止めない
            pass
        return _user32.CallNextHookEx(None, code, wparam, lparam)

    def _handle(self, key: _KBDLLHOOKSTRUCT) -> bool:
        """自分で処理したらTrue（元のキーは捨てる）。"""
        if key.flags & _LLKHF_UP:
            # 押下を置き換えたキーは、離したときも捨てる（途中でモードを変えても対にする）
            if key.vkCode in self._swallowed:
                self._swallowed.discard(key.vkCode)
                return True
            return False

        ctrl, alt = _pressed(_VK_CONTROL), _pressed(_VK_MENU)
        win = _pressed(_VK_LWIN) or _pressed(_VK_RWIN)
        if not should_try_unicode(key.vkCode, ctrl=ctrl, alt=alt, win=win):
            return False

        info = _GUITHREADINFO(cbSize=ctypes.sizeof(_GUITHREADINFO))
        if not _user32.GetGUIThreadInfo(0, ctypes.byref(info)) or not info.hwndFocus:
            return False
        focus = info.hwndFocus
        if not _class_name(focus).startswith(_INPUT_CLASS) or not self._is_target(focus):
            return False

        layout = _user32.GetKeyboardLayout(_user32.GetWindowThreadProcessId(focus, None))
        text = _to_text(key.vkCode, key.scanCode, altgr=ctrl and alt, layout=layout)
        if not is_printable(text) or not post_text(focus, text):
            return False
        self._swallowed.add(key.vkCode)
        return True


def is_descendant(host: int, hwnd: int) -> bool:
    return bool(_user32.IsChild(host, hwnd))


def set_focus(hwnd: int) -> None:
    _user32.SetFocus(hwnd)
