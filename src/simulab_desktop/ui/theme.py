"""@brief Central parameterized native widget palette."""

from PySide6.QtGui import QColor, QPalette, QFont
from PySide6.QtWidgets import QApplication, QWidget

COLORS = {"background": "#10161f", "panel": "#18212d", "raised": "#202d3b", "line": "#314152", "text": "#dce7ef", "muted": "#9aafc0", "accent": "#44d7b6", "warning": "#f5c36a", "error": "#f77e81"}
DARK_WHITE_CANVAS = "dark-white-canvas"
THEME_LABELS = {
    "dark": "Dark",
    DARK_WHITE_CANVAS: "Dark with White Canvas",
    "light": "Light",
    "contrast": "High Contrast",
}
_DARK_WIDGETS = {**COLORS, "selection_text": "#10251f"}
_LIGHT_CANVAS = {"outside": "#dce4ee", "page": "#f8fafc", "grid": "#bbc9d5", "border": "#93a6bb",
                 "ink": "#234050", "muted": "#43566a", "on": "#076c56", "accent": "#075d8f"}
_PALETTES = {
    "dark": _DARK_WIDGETS,
    DARK_WHITE_CANVAS: _DARK_WIDGETS,
    "light": {**COLORS, "background": "#edf2f7", "panel": "#fcfdff", "raised": "#e2eaf3",
              "line": "#a4b3c5", "text": "#173044", "muted": "#475c70", "accent": "#00685f",
              "selection_text": "#ffffff", "link": "#134d98"},
    "contrast": {**COLORS, "background": "#000000", "panel": "#0b1219", "raised": "#192737",
                 "line": "#a6bbc9", "text": "#ffffff", "muted": "#c7d7e1", "accent": "#60ebd8",
                 "selection_text": "#00120f"},
}
_CANVAS = {
    "dark": {"outside": "#0e161e", "page": "#17232e", "grid": "#304554", "border": "#597180",
             "ink": "#a8cbd3", "muted": "#9cb5c5", "on": "#62dec0", "accent": "#44d7b6"},
    "light": _LIGHT_CANVAS,
    DARK_WHITE_CANVAS: {**_LIGHT_CANVAS, "outside": "#ffffff", "page": "#ffffff"},
    "contrast": {"outside": "#000000", "page": "#071019", "grid": "#38526a", "border": "#7d9eb6",
                 "ink": "#e9f4ff", "muted": "#b9d1e3", "on": "#72f7d7", "accent": "#60ebd8"},
}


def saved_theme(settings) -> str:
    """@brief Resolve a saved appearance, including the earlier light-theme setting."""
    name = settings.get("theme")
    if isinstance(name, str) and name in THEME_LABELS:
        return name
    return "light" if settings.get("lightTheme") is True else "dark"


def _current_theme():
    application = QApplication.instance()
    name = application.property("simulabTheme") if application is not None else None
    return name if isinstance(name, str) and name in THEME_LABELS else "dark"


def canvas_colors():
    """@brief Return the colors for the active schematic surface and symbol ink."""
    return _CANVAS[_current_theme()]


def canvas_stroke(color):
    """@brief Make a schematic stroke readable over the active page while keeping its hue."""
    ink = QColor(color)
    theme = _current_theme()
    if theme in ("light", DARK_WHITE_CANVAS) and ink.lightnessF() > 0.43:
        ink = ink.darker(185)
    elif theme == "contrast" and ink.lightnessF() < 0.35:
        ink = ink.lighter(230) if ink.lightnessF() > 0.1 else QColor(_CANVAS[theme]["ink"])
    return ink


def apply_widget_theme(target, theme):
    """@brief Apply a theme to the supplied Qt widget or application and its children.
    @param target Scope receiving the palette and stylesheet.
    @param theme One of the keys in THEME_LABELS.
    """
    if theme not in THEME_LABELS:
        raise ValueError(f"Unknown appearance theme: {theme}")
    palette = QPalette()
    c = _PALETTES[theme]
    for role, key in [(QPalette.ColorRole.Window, "panel"), (QPalette.ColorRole.Base, "background"), (QPalette.ColorRole.AlternateBase, "raised"), (QPalette.ColorRole.WindowText, "text"), (QPalette.ColorRole.Text, "text"), (QPalette.ColorRole.Button, "raised"), (QPalette.ColorRole.ButtonText, "text"), (QPalette.ColorRole.Highlight, "accent")]:
        palette.setColor(role, QColor(c[key]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(c["selection_text"]))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(c["panel"]))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(c["text"]))
    palette.setColor(QPalette.ColorRole.Link, QColor(c.get("link", c["accent"])))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(c["muted"]))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(c["muted"]))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(c["muted"]))
    target.setPalette(palette)
    target.setFont(QFont("Segoe UI", 10))
    stylesheet = f"""
        QMainWindow, QDialog {{ background: {c['background']}; }}
        QToolTip {{ color: {c['text']}; background-color: {c['panel']}; border: 1px solid {c['line']}; }}
        QDockWidget::title {{ padding: 8px; background: {c['raised']}; font-weight: bold; }}
        QToolBar {{ border: 0; spacing: 8px; padding: 7px; background: {c['panel']}; }}
        QToolButton, QPushButton {{ padding: 6px 10px; border-radius: 5px; border: 1px solid {c['line']}; background: {c['raised']}; }}
        QToolButton:hover, QPushButton:hover {{ border-color: {c['accent']}; }}
        QToolButton:checked {{ background: {c['accent']}; color: {c['selection_text']}; }}
        QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{ padding: 5px; border: 1px solid {c['line']}; border-radius: 4px; }}
        QTreeWidget, QListWidget, QTableWidget, QPlainTextEdit {{ border: 1px solid {c['line']}; }}
        QHeaderView::section {{ padding: 5px; background: {c['raised']}; border: 0; }}
        QTabBar::tab {{ padding: 8px 14px; }}
        QTabBar::tab:selected {{ color: {c['accent']}; }}
        QStatusBar {{ background: {c['panel']}; color: {c['muted']}; }}
        QSplitter::handle {{ background: {c['line']}; }}
        QLabel#muted {{ color: {c['muted']}; }}
        QProgressBar {{ border: 1px solid {c['line']}; border-radius: 4px; text-align: center; min-height: 18px; }}
        QProgressBar::chunk {{ background: {c['accent']}; }}
        QProgressBar#compiler-progress-line {{ border: none; border-radius: 1px; min-height: 3px; background: {c['line']}; }}
        QProgressBar#compiler-progress-line::chunk {{ background: {c['accent']}; border-radius: 1px; }}
        QProgressBar#pcbProgress {{ border: none; min-height: 2px; background: {c['line']}; }}
        QProgressBar#pcbProgress::chunk {{ background: {c['accent']}; }}
    """
    if isinstance(target, QWidget):
        # A widget stylesheet must override color roles inherited from the application's theme.
        stylesheet += f"""
            QWidget {{ color: {c['text']}; selection-color: {c['selection_text']};
                       selection-background-color: {c['accent']}; }}
            QWidget:disabled {{ color: {c['muted']}; }}
            QMenuBar, QMenu, QScrollArea, QStackedWidget, QGroupBox, QTabWidget::pane {{
                background-color: {c['panel']};
            }}
            QScrollArea > QWidget > QWidget {{ background-color: {c['panel']}; }}
            QMenuBar::item:selected, QMenuBar::item:pressed, QMenu::item:selected {{
                background-color: {c['raised']}; color: {c['text']};
            }}
            QMenu::item:selected:disabled {{ color: {c['muted']}; }}
            QTabBar::tab {{ background-color: {c['raised']}; }}
            QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QAbstractItemView, QPlainTextEdit {{
                background-color: {c['background']};
            }}
            QScrollBar, QScrollBar::add-line, QScrollBar::sub-line {{ background-color: {c['panel']}; }}
            QScrollBar::handle {{ background-color: {c['line']}; min-width: 14px; min-height: 14px; }}
        """
    target.setStyleSheet(stylesheet)


def apply_theme(application, *, theme="dark", light=False):
    """@brief Apply an approved theme to an injected QApplication.
    @param application Qt application owning the widgets.
    @param theme One of the keys in THEME_LABELS.
    @param light Compatibility flag for hosts using the earlier light palette API.
    """
    theme = "light" if light else theme
    if theme not in THEME_LABELS:
        raise ValueError(f"Unknown appearance theme: {theme}")
    application.setProperty("simulabTheme", theme)
    application.setStyle("Fusion")
    apply_widget_theme(application, theme)
