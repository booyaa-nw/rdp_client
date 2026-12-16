"""Windows標準のRDP ActiveXコントロールを、Qtのウィジェット内に埋め込む。

PySide6のQAxWidgetは、このコントロールのイベント(切断など)を受け取れず、IDispatchを
持たないインターフェース(NonScriptable系)も使えない。そのためATLのホストウィンドウと
comtypesで直接扱う。
"""

import ctypes
from ctypes import wintypes as w

import comtypes
import comtypes.client
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

_CLSID = "{A0C63C30-F08D-4AB4-907C-34905D770C7D}"  # Microsoft RDP Client Control version 11
_WS_CHILD, _WS_VISIBLE, _WS_CLIPCHILDREN = 0x40000000, 0x10000000, 0x02000000

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_atl = ctypes.WinDLL("atl")

_user32.CreateWindowExW.restype = w.HWND
_user32.CreateWindowExW.argtypes = (
    w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID,
)
_user32.MoveWindow.argtypes = (
    w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.BOOL,
)
_user32.DestroyWindow.argtypes = (w.HWND,)
_kernel32.GetModuleHandleW.restype = w.HMODULE
_kernel32.GetModuleHandleW.argtypes = (w.LPCWSTR,)
_atl.AtlAxGetControl.argtypes = (w.HWND, ctypes.POINTER(ctypes.POINTER(comtypes.IUnknown)))
_atl.AtlAxGetControl.restype = ctypes.HRESULT


class RdpControl(QWidget):
    """RDPコントロール1個を持つウィジェット。eventsはOnConnectedなどのメソッドを持つ。"""

    def __init__(self, events: object) -> None:
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)

        self.types = comtypes.client.GetModule("mstscax.dll")
        _atl.AtlAxWinInit()
        self._window = _user32.CreateWindowExW(
            0, "AtlAxWin", _CLSID, _WS_CHILD | _WS_VISIBLE | _WS_CLIPCHILDREN,
            0, 0, 100, 100, int(self.winId()), None, _kernel32.GetModuleHandleW(None), None,
        )
        if not self._window:
            raise ctypes.WinError(ctypes.get_last_error())
        unknown = ctypes.POINTER(comtypes.IUnknown)()
        _atl.AtlAxGetControl(self._window, ctypes.byref(unknown))
        self.client = unknown.QueryInterface(self.types.IMsRdpClient10)
        self._subscription = comtypes.client.GetEvents(
            self.client, events, interface=self.types.IMsTscAxEvents
        )

    def set_password(self, password: str) -> None:
        self.client.QueryInterface(self.types.IMsTscNonScriptable).ClearTextPassword = password

    def drives(self) -> dict[str, object]:
        """共有できるドライブ。{"C:": ドライブのCOMオブジェクト}"""
        settings = self.client.QueryInterface(self.types.IMsRdpClientNonScriptable5)
        collection = settings.DriveCollection
        items = [collection.DriveByIndex[i] for i in range(collection.DriveCount)]
        return {item.Name[:2].upper(): item for item in items}

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._window:
            ratio = self.devicePixelRatioF()
            _user32.MoveWindow(
                self._window, 0, 0, round(self.width() * ratio), round(self.height() * ratio), True
            )

    def dispose(self) -> None:
        """COMの参照を解放してからウィンドウを破棄する。切断後に呼ぶこと。"""
        if self._window:
            window, self._window = self._window, None
            self._subscription = self.client = None
            _user32.DestroyWindow(window)
