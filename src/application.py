import ctypes
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from src import animation as anim
from src.fonts import load_fonts
from src.theme import application_icon, install_palette

APP_NAME = 'BetterPDF'


def create_application(argv):
    if sys.platform == 'win32':
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_NAME)
        except (AttributeError, OSError):
            pass
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_UseHighDpiPixmaps, True)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setWindowIcon(application_icon())
    load_fonts()
    app.setStyle('Fusion')
    if anim.TIME_SCALE > 0:
        for effect in (Qt.UIEffect.UI_AnimateMenu, Qt.UIEffect.UI_FadeMenu, Qt.UIEffect.UI_AnimateCombo,
                       Qt.UIEffect.UI_AnimateTooltip, Qt.UIEffect.UI_FadeTooltip):
            app.setEffectEnabled(effect, True)
    install_palette(app)
    return app
