"""UI Styling and theme constants."""
STYLE = """
* { font-family: 'Segoe UI', -apple-system, sans-serif; font-size: 13px; color: #e6e8ee; }
QMainWindow, QWidget { background: #0b0d12; }
#side { background: #12151d; border-right: 1px solid #1f2433; }
#brand { font-size: 14px; font-weight: 800; color: #3d7bff; padding: 16px 14px 10px 14px; letter-spacing: 0.5px; }
#conn { padding: 6px 14px; color: #9aa3b5; font-size: 12px; }
#devSelect { margin: 6px 12px; font-size: 12px; }
QListWidget { background: transparent; border: none; outline: none; }
QListWidget::item { padding: 11px 16px; border-left: 3px solid transparent; }
QListWidget::item:selected { background: #1b2234; border-left: 3px solid #3d7bff; color: #ffffff; font-weight: 600; }
QListWidget::item:hover { background: #161a26; }
#card { background: #141722; border: 1px solid #1f2433; border-radius: 10px; }
#cardTitle { color: #8e98ad; font-size: 11px; font-weight: 700; letter-spacing: 0.5px; }
#big { font-size: 26px; font-weight: 700; color: #ffffff; }
#sub { color: #8e98ad; font-size: 12px; }
#h1 { font-size: 19px; font-weight: 700; color: #ffffff; }
#note { color: #8e98ad; font-size: 12px; }
#badge { background: #1b2234; border: 1px solid #2a3550; border-radius: 6px; padding: 4px 8px; font-weight: 600; font-size: 12px; color: #6ea8ff; }
QPushButton { background: #1f2538; border: 1px solid #2a344d; border-radius: 7px; padding: 7px 14px; }
QPushButton:hover { background: #28314a; }
QPushButton:disabled { color: #525a6c; background: #141722; border-color: #1a1e2b; }
QPushButton#primary { background: #2563eb; border: 1px solid #3b82f6; font-weight: 600; color: #ffffff; }
QPushButton#primary:hover { background: #3b82f6; }
QPushButton#danger { background: #3c1920; border: 1px solid #6b242e; color: #f87171; }
QPushButton#danger:hover { background: #52222b; }
QProgressBar { background: #1a1e2c; border: none; border-radius: 4px; }
QProgressBar::chunk { background: #2563eb; border-radius: 4px; }
QTableWidget { background: #10131b; alternate-background-color: #131722; border: 1px solid #1f2433;
  gridline-color: #1a1f2d; selection-background-color: #1e3a70; }
QHeaderView::section { background: #161a25; padding: 6px; border: none; border-right: 1px solid #1f2433; font-weight: 600; color: #cbd5e1; }
QPlainTextEdit, QLineEdit, QComboBox { background: #10131b; border: 1px solid #1f2433; border-radius: 6px; padding: 5px; font-family: Consolas, monospace; }
QComboBox::drop-down { border: none; }
QStatusBar { background: #12151d; color: #8e98ad; border-top: 1px solid #1f2433; }
QScrollBar:vertical { background: #10131b; width: 10px; } QScrollBar::handle:vertical { background: #262e42; border-radius: 5px; }
"""
OK, WARN, BAD = "#4ade80", "#fbbf24", "#f87171"
