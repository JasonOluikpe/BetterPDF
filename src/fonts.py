from functools import lru_cache

from PyQt5.QtGui import QFontDatabase
from PyQt5.QtWidgets import QApplication

from src.paths import resource_path

FALLBACK_FAMILIES = ('Inconsolata', 'Menlo', 'DejaVu Sans Mono', 'Cascadia Mono', 'Courier New')
_editor_family = None


def load_fonts():
    global _editor_family
    assets = resource_path('assets')
    files = sorted(
        p for p in assets.glob('*')
        if p.suffix.lower() in ('.ttf', '.otf')
    ) if assets.is_dir() else []
    files.sort(key=lambda p: 'consolas' not in p.name.lower())
    for path in files:
        font_id = QFontDatabase.addApplicationFont(str(path))
        if font_id == -1:
            continue
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families and _editor_family is None:
            _editor_family = families[0]
    _installed_families.cache_clear()


def editor_font_family() -> str:
    return _editor_family or first_available(*FALLBACK_FAMILIES)


@lru_cache(maxsize=1)
def _installed_families() -> frozenset:
    return frozenset(QFontDatabase().families())


def installed_families() -> list:
    return sorted(_installed_families())


def first_available(*families: str) -> str:
    installed = _installed_families()
    for family in families:
        if family in installed:
            return family
    return QApplication.font().family()


def ui_font_family() -> str:
    return first_available('Segoe UI')


def display_font_family() -> str:
    return first_available('Arial', 'Helvetica Neue', 'Helvetica', 'Segoe UI')


def stylesheet_fonts() -> dict:
    title = first_available('Segoe UI Semibold')
    has_semibold = title == 'Segoe UI Semibold'
    return {
        'UI_FONT': ui_font_family(),
        'TITLE_FONT': title if has_semibold else ui_font_family(),
        'TITLE_WEIGHT': 'normal' if has_semibold else '600',
        'FIND_FONT': first_available('Verdana'),
        'MONO_FONT': editor_font_family(),
    }
