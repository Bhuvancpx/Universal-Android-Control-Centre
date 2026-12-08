import sys
from PySide6.QtWidgets import QApplication
from core.adb import Adb, locate_adb
from core.store import Store, setup_logging
from ui import theme
from ui.main_window import MainWindow


def main():
    store = Store()
    setup_logging(store.log_file)
    app = QApplication(sys.argv)
    # Saved appearance is applied before the window is built, so every widget
    # starts in the user's theme, accent and font size.
    theme.apply_prefs(store.cfg)
    adb = Adb()
    adb.user_path = store.cfg.get("adb_path")
    adb.path = locate_adb(adb.user_path)
    win = MainWindow(adb, store)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
