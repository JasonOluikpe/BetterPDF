import ctypes
import sys
from string import Template

from PyQt5.QtGui import QColor, QIcon, QPalette

from src.fonts import stylesheet_fonts
from src.paths import resource_path


def install_palette(app):
    palette = app.palette()
    colors = {
        QPalette.ColorRole.Window: '#222222',
        QPalette.ColorRole.WindowText: '#DDDDDD',
        QPalette.ColorRole.Base: '#1A1A1A',
        QPalette.ColorRole.AlternateBase: '#252526',
        QPalette.ColorRole.Text: '#DDDDDD',
        QPalette.ColorRole.Button: '#2A2A2A',
        QPalette.ColorRole.ButtonText: '#DDDDDD',
        QPalette.ColorRole.Highlight: '#0078D7',
        QPalette.ColorRole.HighlightedText: '#FFFFFF',
        QPalette.ColorRole.ToolTipBase: '#222222',
        QPalette.ColorRole.ToolTipText: '#FFFFFF',
        QPalette.ColorRole.PlaceholderText: '#888888',
    }
    for role, color in colors.items():
        palette.setColor(role, QColor(color))
    app.setPalette(palette)


def application_icon():
    filename = 'logo.ico' if sys.platform == 'win32' else 'logo.png'
    return QIcon(str(resource_path('assets') / filename))


def apply_window_theme(window):
    window.setWindowIcon(application_icon())
    window.setStyleSheet(load_stylesheet())
    _enable_dark_titlebar(window)


def load_stylesheet():
    try:
        from src._stylesheet import STYLESHEET
        text = STYLESHEET
    except ImportError:
        try:
            text = resource_path('src/style.qss').read_text(encoding='utf-8')
        except OSError:
            return ''
    return Template(text).safe_substitute(stylesheet_fonts())


def _enable_dark_titlebar(window):
    if sys.platform != 'win32':
        return
    try:
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            int(window.winId()), 20, ctypes.byref(value), ctypes.sizeof(value)
        )
    except (AttributeError, OSError, ctypes.ArgumentError):
        pass
