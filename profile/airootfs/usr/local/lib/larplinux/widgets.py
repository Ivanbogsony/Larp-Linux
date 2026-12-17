"""Shared widgets, keyboard focus and styling for the LarpLinux hub."""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

ACCENT = "#bef461"
STYLE = """
* { color: #ecf1ee; font-family: "Inter Variable", "Inter", "Segoe UI", "DejaVu Sans"; font-size: 14px; }
QWidget#root, QScrollArea, QWidget#page { background: #101316; }
QLabel { background: transparent; }
QLabel#wordmark { font-size: 23px; font-weight: 850; letter-spacing: -1px; }
QLabel#hero { font-size: 56px; font-weight: 830; letter-spacing: -2px; }
QLabel#title { font-size: 28px; font-weight: 780; letter-spacing: -1px; }
QLabel#mid { font-size: 18px; font-weight: 680; }
QLabel#meme { font-size: 25px; font-weight: 670; }
QLabel#small { font-size: 12px; color: #adb6bb; }
QLabel#body { font-size: 14px; color: #bec7ce; }
QLabel#meta, QLabel#badge {
    font-family: "JetBrains Mono", "Consolas", monospace;
    font-size: 12px; font-weight: 600; color: #b9c3c4; letter-spacing: 1px;
}
QLabel#badge { color: #bef461; background: #212d1c; border-radius: 6px; padding: 5px 10px; }
QLabel#warning { color: #ffb893; font-weight: 600; font-size: 13px; }
QLabel#success { color: #bef461; font-size: 14px; font-weight: 650; }
QFrame#card { background: #191d21; border: 1px solid #2c3338; border-radius: 16px; }
QFrame#rule { background: #2a3035; border: none; max-height: 1px; min-height: 1px; }
QPushButton, QLineEdit {
    background-color: #24292e; border: 1px solid #343b41; border-radius: 9px;
    padding: 10px 15px; font-size: 14px; font-weight: 590;
}
QPushButton:hover { background-color: #32393f; }
QPushButton:pressed { background-color: #15191b; }
QPushButton:disabled { background-color: #1d2226; color: #697278; border-color: #2a3036; }
QPushButton#primary { background-color: #bef461; color: #162009; border-color: #bef461; font-weight: 720; }
QPushButton#primary:hover { background-color: #d3ff8c; }
QPushButton#primary:pressed { background-color: #a0dc3a; }
QPushButton#danger { color: #220e0b; background-color: #ff947b; border-color: #ff947b; }
QPushButton#danger:hover { background-color: #ffb39e; }
QPushButton#primary:disabled, QPushButton#danger:disabled {
    color: #858b86; background-color: #272e2c; border-color: #303832;
}
QPushButton#nav, QPushButton#text, QPushButton#topic {
    background: transparent; border-color: transparent; color: #b6c0c6; padding: 8px 12px;
}
QPushButton#topic { text-align: left; padding: 11px 12px; }
QPushButton#nav:checked, QPushButton#topic:checked { color: #bef461; background: #24311e; }
QPushButton#text { text-align: left; color: #e2ebe6; padding: 8px; }
QPushButton#nav:hover, QPushButton#text:hover, QPushButton#topic:hover { background: #272e33; }
QPushButton#disk { text-align: left; border: 1px solid #3a434c; background: #191e22; padding: 14px; }
QPushButton#disk:hover { background: #252b2f; }
QPushButton#disk:checked { color: #d0ff8d; background: #26321e; border: 1px solid #bef461; }
QLineEdit { background: #161a1e; padding: 10px 12px; font-weight: 450; selection-background-color: #4a6330; }
QLineEdit:focus, QPushButton:focus, QCheckBox:focus { border: 1px solid #bef461; }
QPushButton#primary:focus, QPushButton#danger:focus { border: 1px solid #ffffff; }
QCheckBox { spacing: 9px; font-weight: 550; border: 1px solid transparent; padding: 2px; }
QCheckBox::indicator { width: 18px; height: 18px; }
QCheckBox::indicator:unchecked { border-radius: 5px; background: #232a30; border: 1px solid #879292; }
QCheckBox::indicator:checked { border-radius: 5px; background: #bef461; border: 4px solid #4d6926; }
QProgressBar { height: 7px; border-radius: 3px; border: none; background: #30363c; }
QProgressBar::chunk { background: #bef461; border-radius: 3px; }
QScrollBar:vertical { width: 9px; background: transparent; }
QScrollBar::handle:vertical { background: #475055; min-height: 24px; border-radius: 4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QToolTip { color: #f0f3f5; background: #242a30; border: 1px solid #4b555d; }
QMessageBox { background: #191d21; }
"""


def box(widget=None, *, row=False, gap=12, pad=0):
    layout = QHBoxLayout(widget) if row else QVBoxLayout(widget)
    if isinstance(pad, int):
        pad = (pad,) * 4
    layout.setContentsMargins(*pad)
    layout.setSpacing(gap)
    return layout


def label(text="", name="body", *, wrap=True):
    value = QLabel(text)
    value.setObjectName(name)
    value.setTextFormat(Qt.TextFormat.PlainText)
    value.setWordWrap(wrap)
    if wrap:
        value.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    return value


def button(text, fn, style=""):
    action = QPushButton(text)
    action.setObjectName(style)
    action.setCursor(Qt.CursorShape.PointingHandCursor)
    action.clicked.connect(lambda _checked=False: fn())
    action.setAutoDefault(False)
    return action


def card(*, pad=22, gap=12):
    frame = QFrame()
    frame.setObjectName("card")
    return frame, box(frame, pad=pad, gap=gap)


def divider():
    rule = QFrame()
    rule.setObjectName("rule")
    return rule


def scroll(widget):
    widget.setObjectName("page")
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(widget)
    return area


def header(text, note):
    row = box(row=True)
    row.addWidget(label(text, "title"), 1)
    row.addWidget(label(note, "meta", wrap=False))
    return row


def forget(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().deleteLater()
        elif item.layout():
            forget(item.layout())
