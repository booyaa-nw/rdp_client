"""メイン画面。接続はタブで開き、別ウィンドウへ出し入れできる。"""

import dataclasses
from datetime import datetime

from comtypes import COMError
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import passwords, wol
from .dialogs import PasswordDialog, ProfileDialog
from .keyboard import UnicodeKeyHook, is_descendant, set_focus
from .network import broadcast_routes
from .profiles import Profile, ProfileStore
from .session import RdpSession


class SessionPage(QWidget):
    """RDP画面と、その上の操作バー。タブと別ウィンドウの間をこのまま移動する。"""

    def __init__(self, profile: Profile, main: MainWindow) -> None:
        super().__init__()
        self.title = profile.title
        self.session = RdpSession(profile)

        self.unicode_box = QCheckBox("Unicodeモード")
        self.unicode_box.setChecked(profile.unicode_keys)
        self.unicode_box.toggled.connect(lambda on: main.set_unicode(self, on))
        self.text = QLineEdit(placeholderText="ローカルのIMEで入力した文字列を送る")
        self.text.returnPressed.connect(self._send_text)
        self.text.installEventFilter(self)
        send = QPushButton("送信", clicked=self._send_text)
        self.reconnect_button = QPushButton("再接続", clicked=self.session.reconnect)
        self.reconnect_button.hide()
        self.session.state_changed.connect(
            lambda: self.reconnect_button.setHidden(self.session.connected)
        )
        self.pop_button = QPushButton("ポップアウト", clicked=lambda: main.toggle_pop(self))
        close = QPushButton("閉じる", clicked=lambda: main.close_page(self))

        bar = QHBoxLayout()
        bar.setContentsMargins(4, 4, 4, 0)
        bar.addWidget(self.unicode_box)
        bar.addWidget(self.text, 1)
        for button in (send, self.reconnect_button, self.pop_button, close):
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            bar.addWidget(button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(bar)
        layout.addWidget(self.session, 1)

    def eventFilter(self, watched, event) -> bool:
        # RDP側のネイティブウィンドウが持つフォーカスをQtへ戻す（でないと入力欄に打てない）
        if watched is self.text and event.type() == QEvent.Type.MouseButtonPress:
            set_focus(int(self.window().winId()))
        return super().eventFilter(watched, event)

    def _send_text(self) -> None:
        if self.session.send_text(self.text.text()):
            self.text.clear()
        else:
            self.session.log.emit("送信できません（未接続）")


class PopWindow(QMainWindow):
    """ポップアウト先。閉じると接続を保ったままタブへ戻す。"""

    def __init__(self, page: SessionPage, main: MainWindow) -> None:
        super().__init__()
        self._page, self._main = page, main
        self.setWindowTitle(page.title)
        self.setCentralWidget(page)

    def closeEvent(self, event) -> None:
        if self.centralWidget() is self._page:
            self._main.pop_in(self._page)
        event.accept()


class MainWindow(QMainWindow):
    def __init__(self, store: ProfileStore) -> None:
        super().__init__()
        self.store = store
        self.setWindowTitle("rdp_client")
        self.resize(1400, 900)
        self.pages: list[SessionPage] = []
        self._closing: set[SessionPage] = set()
        self._quitting = False
        self._windows: dict[SessionPage, PopWindow] = {}
        # フックは別スレッドから読むため、ウィンドウハンドルを不変の組で持つ
        self._unicode_hosts: tuple[int, ...] = ()
        self.hook = UnicodeKeyHook(self._is_unicode_target)

        self.tabs = QTabWidget()
        self.log_view = QPlainTextEdit(readOnly=True, maximumBlockCount=1000)
        self.log_view.setMaximumHeight(90)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(self.log_view)
        splitter = QSplitter()
        splitter.addWidget(self._build_sidebar())
        splitter.addWidget(body)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([220, 1180])
        self.setCentralWidget(splitter)
        self._show_profiles()

    # --- 接続先の一覧 ---

    def _build_sidebar(self) -> QWidget:
        self.filter = QLineEdit(placeholderText="絞り込み", clearButtonEnabled=True)
        self.filter.textChanged.connect(lambda _text: self._show_profiles())
        self.list = QListWidget()
        self.list.itemActivated.connect(lambda _item: self.connect_selected())
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)

        self._selection_controls: list[QAction | QPushButton] = []
        grid = QGridLayout()
        commands = (
            ("接続", self.connect_selected, True),
            ("起動 (WOL)", self.wake_selected, True),
            ("新規", self.add_profile, False),
            ("編集", self.edit_selected, True),
            ("複製", self.copy_selected, True),
            ("削除", self.delete_selected, True),
        )
        for index, (label, handler, needs_selection) in enumerate(commands):
            # clicked / triggered はチェック状態を渡してくるので受け流す
            action = QAction(label, self.list)
            action.triggered.connect(lambda _checked=False, run=handler: run())
            self.list.addAction(action)
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, run=handler: run())
            grid.addWidget(button, index // 2, index % 2)
            if needs_selection:
                self._selection_controls += [action, button]
        self.list.currentItemChanged.connect(lambda *_items: self._update_controls())

        sidebar = QWidget()
        layout = QVBoxLayout(sidebar)
        layout.addWidget(self.filter)
        layout.addWidget(self.list, 1)
        layout.addLayout(grid)
        return sidebar

    def _show_profiles(self, select: str | None = None) -> None:
        current = self._selected()
        selected = select or (current.id if current else None)
        words = self.filter.text().casefold().split()
        self.list.clear()
        for profile in self.store.profiles:
            target = f"{profile.name} {profile.host} {profile.user}".casefold()
            if not all(word in target for word in words):
                continue
            item = QListWidgetItem(profile.title)
            item.setToolTip(f"{profile.host}:{profile.port}")
            item.setData(Qt.ItemDataRole.UserRole, profile.id)
            self.list.addItem(item)
            if profile.id == selected:
                self.list.setCurrentItem(item)
        self._update_controls()

    def _update_controls(self) -> None:
        for control in self._selection_controls:
            control.setEnabled(self.list.currentItem() is not None)

    def _selected(self) -> Profile | None:
        item = self.list.currentItem()
        profile_id = item.data(Qt.ItemDataRole.UserRole) if item else None
        return next((p for p in self.store.profiles if p.id == profile_id), None)

    def add_profile(self) -> None:
        self._edit(Profile())

    def edit_selected(self) -> None:
        if profile := self._selected():
            self._edit(profile)

    def copy_selected(self) -> None:
        if profile := self._selected():
            self._edit(
                dataclasses.replace(
                    profile,
                    id=Profile().id,
                    name=f"{profile.title} のコピー",
                    drives=[*profile.drives],
                )
            )

    def _edit(self, profile: Profile) -> None:
        dialog = ProfileDialog(profile, passwords.load(profile.id) is not None, self)
        if dialog.exec() != ProfileDialog.DialogCode.Accepted or not self._save(dialog.profile):
            return
        if dialog.new_password:
            passwords.save(profile.id, dialog.new_password)
        elif dialog.forget.isChecked():
            passwords.delete(profile.id)

    def _save(self, profile: Profile) -> bool:
        try:
            self.store.put(profile)
        except OSError as error:
            QMessageBox.critical(self, "保存", f"保存できませんでした: {error}")
            return False
        self._show_profiles(select=profile.id)
        return True

    def delete_selected(self) -> None:
        profile = self._selected()
        if not profile:
            return
        answer = QMessageBox.question(
            self, "削除", f"「{profile.title}」と保存済みのパスワードを削除しますか？"
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            self.store.remove(profile.id)
        except OSError as error:
            QMessageBox.critical(self, "削除", f"削除できませんでした: {error}")
            return
        passwords.delete(profile.id)
        self._show_profiles()

    def wake_selected(self) -> None:
        profile = self._selected()
        if not profile:
            return
        if not profile.mac:
            QMessageBox.information(
                self, "Wake On LAN", "編集画面の「Wake On LAN」でMACアドレスを設定してください。"
            )
            return
        routes = [("", profile.wol_address)] if profile.wol_address else broadcast_routes()
        sent = wol.send(wol.parse_mac(profile.mac), routes, profile.wol_port)
        result = f"起動信号を送信: {', '.join(sent)}" if sent else "起動信号を送信できませんでした"
        self.log(f"[{profile.title}] {result}")

    # --- 接続 ---

    def connect_selected(self) -> None:
        profile = self._selected()
        if not profile:
            return
        password = passwords.load(profile.id)
        if password is None:
            dialog = PasswordDialog(profile, self)
            if dialog.exec() != PasswordDialog.DialogCode.Accepted:
                return
            password = dialog.password.text()
            profile = dataclasses.replace(profile, user=dialog.user.text().strip())
            if dialog.save.isChecked() and self._save(profile):
                passwords.save(profile.id, password)
        self.open_session(profile, password)

    def open_session(self, profile: Profile, password: str) -> SessionPage:
        page = SessionPage(profile, self)
        page.session.log.connect(lambda message: self.log(f"[{page.title}] {message}"))
        page.session.state_changed.connect(self._refresh_hook)
        self.pages.append(page)
        self.tabs.setCurrentIndex(self.tabs.addTab(page, page.title))
        self._refresh_hook()
        # 先にレイアウトを確定させ、表示領域の大きさで接続する
        QTimer.singleShot(0, lambda: self._start(page, password))
        return page

    def _start(self, page: SessionPage, password: str) -> None:
        try:
            page.session.connect_to(password)
        except COMError as error:
            self.log(f"[{page.title}] 設定を適用できず、接続できませんでした: {error}")

    def log(self, message: str) -> None:
        self.log_view.appendPlainText(f"{datetime.now():%H:%M:%S} {message}")

    # --- Unicodeモード ---

    def set_unicode(self, page: SessionPage, enabled: bool) -> None:
        page.session.unicode_keys = enabled
        self._refresh_hook()

    def _refresh_hook(self) -> None:
        self._unicode_hosts = tuple(
            int(page.session.control.winId())
            for page in self.pages
            if page.session.unicode_keys and page.session.connected
        )
        if self._unicode_hosts:
            self.hook.start()
        else:
            self.hook.stop()

    def _is_unicode_target(self, hwnd: int) -> bool:
        return any(is_descendant(host, hwnd) for host in self._unicode_hosts)

    # --- ポップアウト / ポップイン ---

    def toggle_pop(self, page: SessionPage) -> None:
        if page in self._windows:
            self.pop_in(page)
        else:
            self.pop_out(page)

    def pop_out(self, page: SessionPage) -> None:
        size = page.size()
        self.tabs.removeTab(self.tabs.indexOf(page))
        window = self._windows[page] = PopWindow(page, self)
        window.resize(size)
        page.pop_button.setText("タブに戻す")
        page.show()
        window.show()
        self._refresh_hook()

    def pop_in(self, page: SessionPage) -> None:
        window = self._windows.pop(page)
        window.takeCentralWidget()
        self.tabs.setCurrentIndex(self.tabs.addTab(page, page.title))
        page.pop_button.setText("ポップアウト")
        window.close()
        window.deleteLater()
        self._refresh_hook()

    # --- 終了 ---

    def close_page(self, page: SessionPage) -> None:
        if page in self._windows:
            self.pop_in(page)
        self.tabs.removeTab(self.tabs.indexOf(page))
        self.pages.remove(page)
        self._refresh_hook()
        # 切断の完了(closed)はCOMのコールバック中に届くため、破棄は次のイベント処理で行う
        page.session.closed.connect(lambda: QTimer.singleShot(0, lambda: self._destroy(page)))
        if page.session.disconnect_from():
            self._closing.add(page)
        else:
            self._destroy(page)

    def _destroy(self, page: SessionPage) -> None:
        self._closing.discard(page)
        page.session.control.dispose()
        page.deleteLater()
        if self._quitting and not self._closing:
            self.close()

    def closeEvent(self, event) -> None:
        if not self._quitting:
            self._quitting = True
            self.hook.stop()
            for page in list(self.pages):
                self.close_page(page)
            # 切断イベントが来ない場合でも終了できるようにする
            QTimer.singleShot(3000, self._force_close)
        if self._closing:
            event.ignore()
        else:
            event.accept()

    def _force_close(self) -> None:
        self._closing.clear()
        self.close()
