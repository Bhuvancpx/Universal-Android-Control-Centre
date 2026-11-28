"""Application entry point: Store -> logging -> QApplication -> ADB -> MainWindow."""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from core import APP_NAME, APP_VERSION
from core.adb import Adb, locate_adb
from core.store import Store, setup_logging
from ui.main_window import MainWindow
from ui.theme import STYLE


def main() -> int:
    store = Store()
    setup_logging(store.log_file, store.adb_log_file)

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setStyleSheet(STYLE)

    adb = Adb()
    adb.user_path = store.cfg.get("adb_path")
    adb.path = locate_adb(adb.user_path)

    win = MainWindow(adb, store)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
