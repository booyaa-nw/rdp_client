"""rdp_client エントリポイント。"""

import sys


def main() -> int:
    if sys.platform != "win32":
        print("rdp_client は Windows 専用です（Windows標準のRDPコントロールを使うため）。")
        return 1
    from PySide6.QtWidgets import QApplication, QMessageBox

    from .app import MainWindow
    from .profiles import ProfileStore, default_path

    app = QApplication(sys.argv)
    store = ProfileStore(default_path())
    try:
        store.load()
    except ValueError as error:
        # 続けて保存すると設定を失うため、起動しない
        QMessageBox.critical(None, "rdp_client", str(error))
        return 1
    window = MainWindow(store)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
