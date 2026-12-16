"""WindowsのRDPコントロール(mstscax)を1接続ぶん包むウィジェット。"""

from collections import deque

from comtypes import COMError
from PySide6.QtCore import QSize, QTimer, Signal
from PySide6.QtWidgets import QScrollArea, QVBoxLayout, QWidget

from .control import RdpControl
from .display import display_args, fit_desktop_size
from .keyboard import find_input_window, post_text
from .keymap import normalize_text
from .profiles import AudioMode, DriveMode, GatewayMode, Profile, ResizeMode

_RESIZE_DELAY_MS = 500
_SEND_INTERVAL_MS = 30  # 10ms以下ではWindows 11のメモ帳で文字が化けた
_LOGON_CONTINUE = -2  # ログオン処理の継続を示す通知で、エラーではない
_NORMAL_DISCONNECT = (1, 2)  # 1: こちらから切断  2: リモート側の利用者が切断


_AUDIO = {AudioMode.LOCAL: 0, AudioMode.REMOTE: 1, AudioMode.NONE: 2}
_GATEWAY_USAGE = {GatewayMode.ALWAYS: 1, GatewayMode.DETECT: 2}

_CONNECTION_TYPE_LAN = 6

# IMsRdpClientAdvancedSettings::PerformanceFlags
_NO_WALLPAPER, _NO_FULL_WINDOW_DRAG, _NO_MENU_ANIMATIONS = 0x1, 0x2, 0x4
_FONT_SMOOTHING, _DESKTOP_COMPOSITION = 0x80, 0x100


def _performance_flags(profile: Profile) -> int:
    flags = _DESKTOP_COMPOSITION
    if not profile.wallpaper:
        flags |= _NO_WALLPAPER
    if not profile.animations:
        flags |= _NO_FULL_WINDOW_DRAG | _NO_MENU_ANIMATIONS
    if profile.font_smoothing:
        flags |= _FONT_SMOOTHING
    return flags


class RdpSession(QWidget):
    log = Signal(str)
    state_changed = Signal()
    closed = Signal()

    def __init__(self, profile: Profile, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.profile = profile
        self.unicode_keys = profile.unicode_keys
        self.connected = False
        self.disconnect_count = 0
        self._last_size: tuple[int, int] | None = None

        self.control = RdpControl(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._scroll = QScrollArea()
        self._scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self._scroll.setWidget(self.control)
        layout.addWidget(self._scroll)

        self._pending: deque[str] = deque()
        self._send_timer = QTimer(self, interval=_SEND_INTERVAL_MS)
        self._send_timer.timeout.connect(self._send_next)
        self._resize_timer = QTimer(self, singleShot=True, interval=_RESIZE_DELAY_MS)
        self._resize_timer.timeout.connect(self._apply_size)

    # --- 接続 ---

    def connect_to(self, password: str) -> None:
        p = self.profile
        if p.resize_mode is ResizeMode.SCROLL:
            ratio = self.devicePixelRatioF()
            size = (p.width, p.height)
            self._scroll.setWidgetResizable(False)
            self.control.setFixedSize(QSize(*(round(v / ratio) for v in size)))
        else:
            self._scroll.setWidgetResizable(True)
            size = self._view_pixels()
        self._last_size = size

        client = self.control.client
        client.Server = p.host
        client.Domain, client.UserName = p.split_user()
        client.DesktopWidth, client.DesktopHeight = size
        client.ColorDepth = p.color_depth
        # 1: Windowsキーなどを、フォーカス中はリモート側で働かせる  0: このPCで働かせる
        client.SecuredSettings2.KeyboardHookMode = int(p.windows_keys)

        advanced = client.AdvancedSettings9
        advanced.RDPPort = p.port
        advanced.EnableCredSspSupport = p.nla
        advanced.AuthenticationLevel = p.auth_level
        advanced.ConnectToAdministerServer = p.admin_session
        advanced.EnableAutoReconnect = p.auto_reconnect
        advanced.SmartSizing = p.resize_mode is ResizeMode.SCALE
        # 回線の自動判定が有効だと、PerformanceFlagsの指定が無視される
        advanced.BandwidthDetection = False
        advanced.NetworkConnectionType = _CONNECTION_TYPE_LAN
        advanced.PerformanceFlags = _performance_flags(p)
        # 入力欄にフォーカスがあるまま文字列を送れるようにする
        advanced.allowBackgroundInput = 1

        advanced.RedirectClipboard = p.clipboard
        advanced.RedirectPrinters = p.printers
        advanced.RedirectSmartCards = p.smart_cards
        advanced.RedirectPorts = p.ports
        advanced.AudioRedirectionMode = _AUDIO[p.audio]
        advanced.AudioCaptureRedirectionMode = p.microphone
        self._share_drives()

        if p.gateway_mode is not GatewayMode.NONE:
            gateway = client.TransportSettings2
            gateway.GatewayProfileUsageMethod = 1  # 既定値ではなく、ここでの指定を使う
            gateway.GatewayUsageMethod = _GATEWAY_USAGE[p.gateway_mode]
            gateway.GatewayHostname = p.gateway_host
            gateway.GatewayCredSharing = 1  # 接続先と同じ資格情報を使う
        if password:
            self.control.set_password(password)
        client.Connect()

    def _share_drives(self) -> None:
        p = self.profile
        self.control.client.AdvancedSettings9.RedirectDrives = p.drive_mode is DriveMode.ALL
        if p.drive_mode is not DriveMode.SELECTED:
            return
        available = self.control.drives()
        for name, drive in available.items():
            drive.RedirectionState = name in p.drives
        if missing := [name for name in p.drives if name not in available]:
            self.log.emit(f"見つからないため共有しないドライブ: {', '.join(missing)}")

    def reconnect(self) -> None:
        """切断後に、同じ設定とパスワードで接続し直す。"""
        client = self.control.client
        if client.Connected:
            return
        if self.profile.resize_mode is not ResizeMode.SCROLL:
            self._last_size = client.DesktopWidth, client.DesktopHeight = self._view_pixels()
        client.Connect()

    def disconnect_from(self) -> bool:
        """切断を始める。完了はclosedで通知する。未接続ならFalse。"""
        if not self.control.client.Connected:
            return False
        self.control.client.Disconnect()
        return True

    # --- 文字の送信 ---

    def input_window(self) -> int | None:
        return find_input_window(int(self.control.winId()))

    def send_text(self, text: str) -> bool:
        """1文字ずつ間隔を空けて送る。未接続なら送らずFalseを返す。"""
        if not self.connected:
            return False
        self._pending.extend(normalize_text(text))
        self._send_timer.start()
        return True

    def _send_next(self) -> None:
        window = self.input_window() if self.connected else None
        if not window or not self._pending:
            self._pending.clear()
            self._send_timer.stop()
            return
        post_text(window, self._pending.popleft())

    # --- 画面サイズ ---

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._resize_timer.start()

    def _view_pixels(self) -> tuple[int, int]:
        ratio = self.devicePixelRatioF()
        return fit_desktop_size(round(self.width() * ratio), round(self.height() * ratio))

    def _apply_size(self) -> None:
        if self.profile.resize_mode not in (ResizeMode.DYNAMIC, ResizeMode.RECONNECT):
            return
        size = self._view_pixels()
        if not self.connected or not self.isVisible() or size == self._last_size:
            return
        self._last_size = size
        client = self.control.client
        try:
            if self.profile.resize_mode is ResizeMode.RECONNECT:
                client.Reconnect(*size)
            else:
                client.UpdateSessionDisplaySettings(*display_args(size, self.devicePixelRatioF()))
        except COMError as error:
            self.log.emit(f"サイズ変更に失敗: {error}")
        else:
            self.log.emit(f"画面サイズの変更を要求: {size[0]}x{size[1]}")

    # --- RDPコントロールのイベント（comtypesが名前で呼び出す） ---

    def OnConnecting(self) -> None:
        self.log.emit("接続中")

    def OnConnected(self) -> None:
        self._set_connected(True, "接続しました")

    def OnLoginComplete(self) -> None:
        self.log.emit("ログイン完了")
        self._resize_timer.start()  # 接続中にウィンドウサイズが変わっていた場合に合わせる

    def OnDisconnected(self, reason: int) -> None:
        self.disconnect_count += 1
        if reason in _NORMAL_DISCONNECT:
            message = "切断しました"
        else:
            client = self.control.client
            extended = client.ExtendedDisconnectReason
            detail = client.GetErrorDescription(reason, extended)
            message = f"切断 (理由 {reason}/{extended}) {detail or ''}".rstrip()
        self._set_connected(False, message)
        self.closed.emit()

    def OnAutoReconnecting2(self, reason: int, _network: bool, count: int, _max: int) -> None:
        self.log.emit(f"自動再接続 {count}回目 (理由 {reason})")

    def OnRemoteDesktopSizeChange(self, width: int, height: int) -> None:
        self.log.emit(f"リモートの画面サイズ: {width}x{height}")

    def OnLogonError(self, code: int) -> None:
        if code != _LOGON_CONTINUE:
            self.log.emit(f"ログオンエラー: {code}")

    def OnFatalError(self, code: int) -> None:
        self.log.emit(f"致命的エラー: {code}")

    def OnWarning(self, code: int) -> None:
        self.log.emit(f"警告: {code}")

    def _set_connected(self, connected: bool, message: str) -> None:
        self.connected = connected
        self.log.emit(message)
        self.state_changed.emit()
