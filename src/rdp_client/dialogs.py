"""接続先の編集画面と、パスワードの入力画面。"""

import dataclasses
import ipaddress

from PySide6.QtCore import QStorageInfo, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .network import lookup_mac
from .profiles import AudioMode, DriveMode, GatewayMode, Profile, ResizeMode
from .wol import format_mac, parse_mac

_BUTTONS = QDialogButtonBox.StandardButton


def _combo(choices: dict, current) -> QComboBox:
    box = QComboBox()
    for value, label in choices.items():
        box.addItem(label, value)
    if current in choices:
        box.setCurrentIndex(list(choices).index(current))
    return box


def _check(label: str, checked: bool) -> QCheckBox:
    box = QCheckBox(label)
    box.setChecked(checked)
    return box


def _page(*rows: tuple[str, QWidget | QHBoxLayout]) -> QWidget:
    page = QWidget()
    form = QFormLayout(page)
    for label, field in rows:
        form.addRow(label, field)
    return page


def _button_box(dialog: QDialog, accept: _BUTTONS, label: str) -> QDialogButtonBox:
    buttons = QDialogButtonBox(accept | _BUTTONS.Cancel)
    buttons.button(accept).setText(label)
    buttons.button(_BUTTONS.Cancel).setText("キャンセル")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    return buttons


def _local_drives() -> list[str]:
    roots = (volume.rootPath() for volume in QStorageInfo.mountedVolumes())
    return sorted({root[:2].upper() for root in roots if root[1:2] == ":"})


class ProfileDialog(QDialog):
    """Profileを編集する。保存が押されたら profile に結果が入る。"""

    def __init__(self, profile: Profile, has_password: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("接続先の設定")
        self.setMinimumWidth(520)
        self.profile = profile
        self.new_password = ""

        tabs = QTabWidget()
        tabs.addTab(self._general(profile, has_password), "基本")
        tabs.addTab(self._display(profile), "画面と入力")
        tabs.addTab(self._resources(profile), "共有")
        tabs.addTab(self._advanced(profile), "詳細")
        tabs.addTab(self._wol(profile), "Wake On LAN")
        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(_button_box(self, _BUTTONS.Save, "保存"))

    def _general(self, p: Profile, has_password: bool) -> QWidget:
        self.name = QLineEdit(p.name, placeholderText="空欄なら接続先をそのまま表示")
        self.host = QLineEdit(p.host, placeholderText="ホスト名またはIPアドレス")
        self.port = QSpinBox(minimum=1, maximum=65535, value=p.port)
        self.user = QLineEdit(p.user, placeholderText="ユーザ名 または ドメイン\\ユーザ名")
        self.password = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText(
            "保存済み（変更するときだけ入力）" if has_password else "空欄なら接続時に入力"
        )
        self.forget = _check("保存済みのパスワードを削除する", False)
        self.forget.setEnabled(has_password)
        return _page(
            ("名前", self.name),
            ("接続先", self.host),
            ("ポート", self.port),
            ("ユーザ", self.user),
            ("パスワード", self.password),
            ("", self.forget),
        )

    def _display(self, p: Profile) -> QWidget:
        self.mode = _combo(
            {
                ResizeMode.DYNAMIC: "動的な解像度",
                ResizeMode.RECONNECT: "スマート再接続",
                ResizeMode.SCROLL: "スクロールバー（固定解像度）",
                ResizeMode.SCALE: "拡大縮小",
            },
            p.resize_mode,
        )
        self.width_box = QSpinBox(minimum=200, maximum=8192, value=p.width)
        self.height_box = QSpinBox(minimum=200, maximum=8192, value=p.height)
        size = QHBoxLayout()
        for widget in (self.width_box, QLabel("x"), self.height_box):
            size.addWidget(widget)
        size.addStretch()

        def update_size() -> None:
            fixed = self.mode.currentData() == ResizeMode.SCROLL
            self.width_box.setEnabled(fixed)
            self.height_box.setEnabled(fixed)

        self.mode.currentIndexChanged.connect(update_size)
        update_size()
        self.color = _combo({32: "32ビット", 24: "24ビット", 16: "16ビット"}, p.color_depth)
        self.unicode_keys = _check("文字キーをUnicodeで送る（Unicodeモード）", p.unicode_keys)
        self.windows_keys = _check("Windowsキーなどをリモート側で使う", p.windows_keys)
        return _page(
            ("サイズ変更", self.mode),
            ("固定解像度", size),
            ("色", self.color),
            ("キー入力", self.unicode_keys),
            ("", self.windows_keys),
        )

    def _resources(self, p: Profile) -> QWidget:
        self.clipboard = _check("クリップボード", p.clipboard)
        self.printers = _check("プリンター", p.printers)
        self.smart_cards = _check("スマートカード", p.smart_cards)
        self.ports = _check("シリアルポート", p.ports)
        self.microphone = _check("マイク", p.microphone)
        self.audio = _combo(
            {
                AudioMode.LOCAL: "このPCで再生",
                AudioMode.REMOTE: "リモート側で再生",
                AudioMode.NONE: "再生しない",
            },
            p.audio,
        )
        self.drive_mode = _combo(
            {
                DriveMode.NONE: "共有しない",
                DriveMode.ALL: "すべて共有",
                DriveMode.SELECTED: "選んだドライブだけ共有",
            },
            p.drive_mode,
        )
        # 今つながっていないドライブも、設定が消えないように並べる
        names = sorted({*_local_drives(), *p.drives})
        self.drive_boxes = {name: _check(name, name in p.drives) for name in names}
        drives = QHBoxLayout()
        for box in self.drive_boxes.values():
            drives.addWidget(box)
        drives.addStretch()

        def update_drives() -> None:
            for box in self.drive_boxes.values():
                box.setEnabled(self.drive_mode.currentData() == DriveMode.SELECTED)

        self.drive_mode.currentIndexChanged.connect(update_drives)
        update_drives()
        return _page(
            ("ドライブ", self.drive_mode),
            ("", drives),
            ("その他", self.clipboard),
            ("", self.printers),
            ("", self.smart_cards),
            ("", self.ports),
            ("", self.microphone),
            ("音声", self.audio),
        )

    def _advanced(self, p: Profile) -> QWidget:
        self.nla = _check("ネットワークレベル認証(NLA)を使う", p.nla)
        self.auth_level = _combo(
            {2: "警告を表示する", 1: "接続しない", 0: "確認せずに接続する（非推奨）"}, p.auth_level
        )
        self.admin = _check("管理用セッションに接続する", p.admin_session)
        self.reconnect = _check("切れたら自動で再接続する", p.auto_reconnect)
        self.wallpaper = _check("壁紙", p.wallpaper)
        self.fonts = _check("文字を滑らかにする", p.font_smoothing)
        self.animations = _check("アニメーション", p.animations)
        self.gateway_mode = _combo(
            {
                GatewayMode.NONE: "使わない",
                GatewayMode.ALWAYS: "常に使う",
                GatewayMode.DETECT: "直接つながらないときだけ使う",
            },
            p.gateway_mode,
        )
        self.gateway_host = QLineEdit(p.gateway_host)
        return _page(
            ("認証", self.nla),
            ("証明書を検証できないとき", self.auth_level),
            ("セッション", self.admin),
            ("", self.reconnect),
            ("表示効果", self.wallpaper),
            ("", self.fonts),
            ("", self.animations),
            ("RDゲートウェイ", self.gateway_mode),
            ("ゲートウェイのサーバ", self.gateway_host),
        )

    def _wol(self, p: Profile) -> QWidget:
        self.mac = QLineEdit(p.mac, placeholderText="AA:BB:CC:DD:EE:FF")
        row = QHBoxLayout()
        row.addWidget(self.mac, 1)
        row.addWidget(QPushButton("接続先から取得", clicked=self._find_mac))
        self.wol_address = QLineEdit(
            p.wol_address, placeholderText="空欄なら、このPCの全NICからブロードキャスト"
        )
        self.wol_port = QSpinBox(minimum=1, maximum=65535, value=p.wol_port)
        note = QLabel(
            "「接続先から取得」は、同じセグメントで起動中のPCにだけ使えます。\n"
            "別セグメントのPCには、送信先にそのセグメントのブロードキャストアドレスを\n"
            "指定します（途中のルーターの許可も必要です）。"
        )
        return _page(
            ("MACアドレス", row),
            ("送信先", self.wol_address),
            ("ポート", self.wol_port),
            ("", note),
        )

    def _find_mac(self) -> None:
        host = self.host.text().strip()
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            mac = lookup_mac(host) if host else None
        finally:
            QGuiApplication.restoreOverrideCursor()
        if mac:
            self.mac.setText(format_mac(mac))
        else:
            QMessageBox.information(self, "Wake On LAN", "MACアドレスを取得できませんでした。")

    def accept(self) -> None:
        try:
            self.profile = self._collect()
        except ValueError as error:
            QMessageBox.warning(self, "接続先の設定", str(error))
            return
        self.new_password = self.password.text()
        super().accept()

    def _collect(self) -> Profile:
        host, mac = self.host.text().strip(), self.mac.text().strip()
        wol_address = self.wol_address.text().strip()
        gateway_mode = GatewayMode(self.gateway_mode.currentData())
        gateway_host = self.gateway_host.text().strip()
        if not host:
            raise ValueError("接続先を入力してください。")
        if gateway_mode is not GatewayMode.NONE and not gateway_host:
            raise ValueError("RDゲートウェイのサーバを入力してください。")
        if wol_address:
            try:
                ipaddress.IPv4Address(wol_address)
            except ValueError:
                message = "Wake On LANの送信先はIPv4アドレスで入力してください。"
                raise ValueError(message) from None
        return dataclasses.replace(
            self.profile,
            name=self.name.text().strip(),
            host=host,
            port=self.port.value(),
            user=self.user.text().strip(),
            resize_mode=ResizeMode(self.mode.currentData()),
            width=self.width_box.value(),
            height=self.height_box.value(),
            color_depth=self.color.currentData(),
            unicode_keys=self.unicode_keys.isChecked(),
            windows_keys=self.windows_keys.isChecked(),
            clipboard=self.clipboard.isChecked(),
            drive_mode=DriveMode(self.drive_mode.currentData()),
            drives=[name for name, box in self.drive_boxes.items() if box.isChecked()],
            printers=self.printers.isChecked(),
            smart_cards=self.smart_cards.isChecked(),
            ports=self.ports.isChecked(),
            audio=AudioMode(self.audio.currentData()),
            microphone=self.microphone.isChecked(),
            nla=self.nla.isChecked(),
            auth_level=self.auth_level.currentData(),
            admin_session=self.admin.isChecked(),
            auto_reconnect=self.reconnect.isChecked(),
            wallpaper=self.wallpaper.isChecked(),
            font_smoothing=self.fonts.isChecked(),
            animations=self.animations.isChecked(),
            gateway_mode=gateway_mode,
            gateway_host=gateway_host,
            mac=format_mac(parse_mac(mac)) if mac else "",
            wol_address=wol_address,
            wol_port=self.wol_port.value(),
        )


class PasswordDialog(QDialog):
    def __init__(self, profile: Profile, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{profile.title} に接続")
        self.setMinimumWidth(380)
        self.user = QLineEdit(profile.user)
        self.password = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.save = _check("ユーザとパスワードを保存する", False)
        form = QFormLayout(self)
        form.addRow("ユーザ", self.user)
        form.addRow("パスワード", self.password)
        form.addRow("", self.save)
        form.addRow(_button_box(self, _BUTTONS.Ok, "接続"))
        (self.password if profile.user else self.user).setFocus()
