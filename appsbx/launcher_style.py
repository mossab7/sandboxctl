"""Window-local themes, vector illustrations and controls for AppSBX."""
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QComboBox, QLabel, QPushButton, QWidget, QSizePolicy


DARK = dict(bg="#10141d", side="#161c28", panel="#1b2230", surface="#212a3b",
            text="#f3f6fc", muted="#a5b3c9", line="#30394d", hover="#2b374a",
            active="#193d40", accent="#63e5c1", warning="#ffbb82", error="#ff9696",
            disabled="#8894a8", control="#151c29")
LIGHT = dict(bg="#eff3f8", side="#fafcff", panel="#ffffff", surface="#ebf1f7",
             text="#172238", muted="#526178", line="#d7e0ea", hover="#e2eaf3",
             active="#d4f4ea", accent="#006b58", warning="#9a4c00", error="#ac303b",
             disabled="#6c7a90", control="#f4f7fb")


# Draw each symbol on a common 24-unit grid. Cache at 2x for HiDPI displays.
SYMBOLS = {
    "brand": '<path fill="#5be2be" stroke="none" d="M12 0 23 6 12 12 1 6ZM1 8l10 5.6v10L1 18Z"/><path fill="#29afab" stroke="none" d="M13 13.6 23 8v10l-10 5.6Z"/>',
    "realms": '<rect x="3" y="3" width="7" height="7" rx="1.4"/><rect x="14" y="3" width="7" height="7" rx="1.4"/><rect x="3" y="14" width="7" height="7" rx="1.4"/><rect x="14" y="14" width="7" height="7" rx="1.4"/>',
    "network": '<circle cx="12" cy="12" r="9.4"/><ellipse cx="12" cy="12" rx="4.2" ry="9.4"/><path d="M3 12h18"/>',
    "activity": '<path d="M2 12h5l3-9 4 18 3-9h5"/>',
    "settings": '<path d="M3 7h4m4 0h10M3 17h10m4 0h4"/><circle cx="9" cy="7" r="2.4"/><circle cx="15" cy="17" r="2.4"/>',
    "graphics": '<rect x="2" y="4" width="20" height="14" rx="2"/><path d="M8 21h8M12 18v3"/>',
    "search": '<circle cx="10" cy="10" r="6.8"/><path d="m15 15 6 6"/>',
    "sun": '<circle cx="12" cy="12" r="4.2"/><path d="M12 1v3m0 16v3M1 12h3m16 0h3M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2"/>',
    "moon": '<path d="M20 16A9 9 0 0 1 8 4a9 9 0 1 0 12 12Z"/>',
    "down": '<path d="m6 9 6 6 6-6"/>',
    "plus": '<path d="M12 4v16M4 12h16"/>',
    "sort": '<path d="M3 6h14M3 12h10M3 18h5m10-9v12m-3-3 3 3 3-3"/>',
    "play": '<path d="M6 4v16l14-8Z" fill="COLOR"/>',
    "stop": '<rect x="5" y="5" width="14" height="14" rx="2" fill="COLOR"/>',
    "more": '<circle cx="5" cy="12" r="1.1"/><circle cx="12" cy="12" r="1.1"/><circle cx="19" cy="12" r="1.1"/>',
    "box": '<path d="M12 2 2.8 7v10L12 22l9.2-5V7ZM3 7l9 5 9-5m-9 5v10M7 4.7l9.5 5.1"/>',
    "mountain": '<path d="M2 19 10 4l4 8 2.5-4L22 19ZM7 10l3 1 2.5-1M14 12l2 3"/>',
    "leaf": '<path d="M5 18C1 7 11 6 20 3c1 14-6 19-15 15Zm-2 3 12-11"/>',
    "bolt": '<path d="m14 2-10 12h7l-1 8 10-12h-7Z"/>',
    "compass": '<circle cx="12" cy="12" r="9.5"/><path d="m16 8-2.5 5.5L8 16l2.5-5.5Z"/>',
    "shield": '<path d="M12 2 3.5 5v6q0 7 8.5 11 8.5-4 8.5-11V5ZM8 11l3 3 5-5"/>',
    "star": '<path d="m12 2 3 6.5 7 .8-5.2 5 1.4 7-6.2-3.4-6.2 3.4 1.4-7-5.2-5 7-.8Z"/>',
}


@lru_cache(maxsize=96)
def icon(name: str, color: str, size: int = 18) -> QIcon:
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" stroke="{color}" '
           f'stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" fill="none">'
           + SYMBOLS[name].replace("COLOR", color) + "</svg>")
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


def label(text="", role="", *, wrap=False):
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setObjectName(role)
    result.setWordWrap(wrap)
    return result


def button(text, role, callback):
    result = QPushButton(text)
    result.setObjectName(role)
    result.setCursor(Qt.CursorShape.PointingHandCursor)
    result.clicked.connect(callback)
    return result


class ElidedTitle(QLabel):
    def __init__(self, text):
        super().__init__()
        self.full_name = text
        self.setObjectName("title")
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAccessibleName(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(self.fontMetrics().elidedText(self.full_name, Qt.TextElideMode.ElideRight, self.width()))


class Choice(QComboBox):
    """A native popup and keyboard interaction with a theme-aware indicator."""
    def __init__(self, description):
        super().__init__()
        self.setAccessibleName(description)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        color = self.palette().text().color().name()
        icon("down", color).paint(painter, self.width() - 25, (self.height() - 15)//2, 15, 15)
        painter.end()

    def wheelEvent(self, event):
        # Scrolling the sandbox list must not accidentally change network routes.
        event.ignore()


class Panorama(QWidget):
    """Paint a scalable original landscape behind the application controls."""
    def __init__(self):
        super().__init__()
        self.landscape = QSvgRenderer(str(Path(__file__).with_name("horizon.svg")), self)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 18, 18)
        p.setClipPath(clip)
        w = max(self.width(), self.height() * 3.85)
        h = max(self.height(), w * .22)
        self.landscape.render(p, QRectF((self.width() - w) * .87, (self.height() - h) * .54, w, h))
        p.end()


def stylesheet(p):
    return """
    QWidget { color: %(text)s; font-family: "Lato", "Noto Sans", "DejaVu Sans"; font-size: 14px; }
    QMainWindow, #page, QDialog, QMessageBox { background: %(bg)s; }
    QLabel, QScrollArea, QListWidget, #scrollContent { background: transparent; border: 0; }
    #sidebar { background: %(side)s; border-right: 1px solid %(line)s; }
    #logo { font-size: 25px; font-weight: 900; }
    #heading { font-size: 26px; font-weight: 800; }
    #heroTitle { color: #ffffff; font-size: 37px; font-weight: 900; }
    #heroTitle[compact=true] { font-size: 27px; }
    #heroDescription { color: #d6e6f3; font-size: 15px; }
    #caption { color: %(muted)s; font-size: 11px; font-weight: 800; letter-spacing: 1.5px; }
    #muted, #status, #mini { color: %(muted)s; }
    #mini, #status { font-size: 13px; }
    #status[state="running"] { color: %(accent)s; }
    #status[state="starting"], #warning { color: %(warning)s; }
    #status[state="error"], #error { color: %(error)s; }
    #divider { background: %(line)s; }
    #row, #panel { background: %(panel)s; border-radius: 12px; border: 1px solid %(line)s; }
    #row:hover { border-color: %(disabled)s; }
    #title { font-size: 17px; font-weight: 800; }
    QPushButton { border: 1px solid %(line)s; border-radius: 8px; background: %(surface)s; padding: 9px 14px; font-weight: 700; }
    QPushButton:hover { background: %(hover)s; border-color: %(disabled)s; }
    QPushButton:pressed { background: %(active)s; }
    QPushButton#primary { background: #61e3bf; border: 1px solid #61e3bf; color: #0d2b29; }
    QPushButton#primary:hover { background: #89f6d5; border-color: #89f6d5; }
    QPushButton#primary:pressed { background: #47c5ac; }
    QPushButton#danger { color: %(error)s; }
    QPushButton#danger:hover { border-color: %(error)s; }
    QPushButton#nav, QPushButton#subtle, QPushButton#more { color: %(muted)s; background: transparent; border-color: transparent; }
    QPushButton#nav { padding: 12px 14px; font-size: 15px; text-align: left; }
    QPushButton#nav:hover, QPushButton#subtle:hover, QPushButton#more:hover { background: %(hover)s; color: %(text)s; }
    QPushButton#nav:checked { background: %(active)s; color: %(accent)s; }
    QPushButton#more { padding: 5px; }
    QPushButton#more::menu-indicator { image: none; width: 0; }
    QPushButton:focus, QPushButton#nav:focus, QPushButton#more:focus, QPushButton#primary:focus, QPushButton#subtle:focus { border-color: %(accent)s; }
    QPushButton:disabled, QPushButton#primary:disabled, QComboBox:disabled { background: %(surface)s; color: %(disabled)s; border-color: %(line)s; }
    QLineEdit, QComboBox, QTextEdit { background: %(control)s; border: 1px solid %(line)s; border-radius: 8px; padding: 9px 12px; selection-background-color: %(active)s; selection-color: %(text)s; }
    QComboBox { padding-right: 30px; }
    QComboBox::drop-down { border: 0; width: 24px; }
    QComboBox::down-arrow { image: none; }
    QComboBox:hover, QLineEdit:focus, QComboBox:focus { border-color: %(accent)s; }
    QComboBox QAbstractItemView, QMenu { background: %(panel)s; color: %(text)s; border: 1px solid %(line)s; padding: 6px; outline: 0; selection-background-color: %(hover)s; selection-color: %(text)s; }
    QComboBox QAbstractItemView::item, QMenu::item { padding: 8px 16px; border-radius: 4px; }
    QMenu::item:selected { background: %(hover)s; }
    QMenu::separator { height: 1px; background: %(line)s; margin: 4px; }
    QListWidget { outline: 0; }
    QListWidget::item { border: none; background: transparent; }
    QScrollBar:vertical { background: transparent; width: 14px; margin-left: 8px; }
    QScrollBar::handle:vertical { background: %(disabled)s; border-radius: 4px; min-height: 24px; }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
    QProgressBar { border-radius: 3px; background: %(control)s; height: 6px; }
    QProgressBar::chunk { background: %(accent)s; border-radius: 3px; }
    QTextEdit#detailsLog { font-family: "DejaVu Sans Mono", monospace; font-size: 12px; }
    """ % p
