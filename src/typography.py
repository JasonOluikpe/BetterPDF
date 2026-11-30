import os
import re
import sys
import threading
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

try:
    import pymupdf as fitz
except ImportError:
    import fitz


STYLE_WORDS = ('bolditalic', 'boldoblique', 'semibold', 'demibold', 'bold', 'italic', 'oblique', 'regular', 'roman', 'normal', 'book', 'medium', 'black', 'heavy')
BASE14 = {
    ('helv', False, False): 'helv', ('helv', True, False): 'hebo', ('helv', False, True): 'heit', ('helv', True, True): 'hebi',
    ('tiro', False, False): 'tiro', ('tiro', True, False): 'tibo', ('tiro', False, True): 'tiit', ('tiro', True, True): 'tibi',
    ('cour', False, False): 'cour', ('cour', True, False): 'cobo', ('cour', False, True): 'coit', ('cour', True, True): 'cobi',
}
SERIF_HINTS = ('times', 'serif', 'georgia', 'garamond', 'palatino', 'bookman', 'cambria', 'minion', 'baskerville', 'didot', 'century', 'song', 'mincho', 'roman')
MONO_HINTS = ('courier', 'mono', 'consolas', 'menlo', 'monaco', 'typewriter', 'lucida console', 'cascadia', 'code', 'fixed')
SANS_OVERRIDES = ('sans', 'arial', 'helvet', 'calibri', 'verdana', 'tahoma', 'segoe', 'roboto')


@dataclass(frozen=True)
class Style:
    font: str = 'Helvetica'
    size: float = 11.0
    color: tuple = (0, 0, 0)
    bold: bool = False
    italic: bool = False
    xref: int = 0

    def with_(self, **changes):
        return replace(self, **changes)


def normalize(name: str) -> str:
    name = name.split('+', 1)[1] if re.match(r'^[A-Z]{6}\+', name) else name
    return re.sub(r'[\s_\-,]+', '', name).lower()


def family_key(name: str) -> str:
    key = normalize(name)
    for word in STYLE_WORDS:
        key = key.replace(word, '')
    key = re.sub(r'(psmt|mt|ps)$', '', key)
    return key


def detect_style(name: str, flags: int):
    lowered = normalize(name)
    bold = bool(flags & 16) or 'bold' in lowered or 'black' in lowered or 'heavy' in lowered
    italic = bool(flags & 2) or 'italic' in lowered or 'oblique' in lowered
    return bold, italic


def base14_family(name: str) -> str:
    lowered = name.lower()
    if any(h in lowered for h in MONO_HINTS):
        return 'cour'
    if any(h in lowered for h in SANS_OVERRIDES):
        return 'helv'
    if any(h in lowered for h in SERIF_HINTS):
        return 'tiro'
    return 'helv'


def base14_name(name: str, bold: bool, italic: bool) -> str:
    return BASE14[(base14_family(name), bold, italic)]


_index: dict = {}
_index_ready = threading.Event()
_index_started = False


def _font_dirs():
    dirs = []
    if sys.platform == 'win32':
        dirs.append(Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts')
        local = os.environ.get('LOCALAPPDATA')
        if local:
            dirs.append(Path(local) / 'Microsoft' / 'Windows' / 'Fonts')
    elif sys.platform == 'darwin':
        dirs += [Path('/System/Library/Fonts'), Path('/Library/Fonts'), Path.home() / 'Library' / 'Fonts']
    else:
        dirs += [Path('/usr/share/fonts'), Path('/usr/local/share/fonts'), Path.home() / '.fonts', Path.home() / '.local/share/fonts']
    return [d for d in dirs if d.is_dir()]


def _scan():
    found = {}
    for folder in _font_dirs():
        for root, _dirs, files in os.walk(folder):
            for filename in files:
                if not filename.lower().endswith(('.ttf', '.otf')):
                    continue
                path = os.path.join(root, filename)
                try:
                    name = fitz.Font(fontfile=path).name
                except Exception:
                    continue
                if not name:
                    continue
                bold, italic = detect_style(name, 0)
                stem = Path(filename.lower()).stem
                if not bold and stem.endswith(('bd', 'bold', 'bi', 'z')) and 'bold' in normalize(name):
                    bold = True
                found.setdefault((family_key(name), bold, italic), path)
    _index.update(found)
    _index_ready.set()


def start_font_scan():
    global _index_started
    if _index_started:
        return
    _index_started = True
    threading.Thread(target=_scan, daemon=True).start()


def system_font_path(name: str, bold: bool, italic: bool) -> Optional[str]:
    if not _index_started:
        start_font_scan()
    if not _index_ready.is_set():
        _index_ready.wait(timeout=3.0)
    key = family_key(name)
    for candidate in ((key, bold, italic), (key, bold, False), (key, False, italic), (key, False, False)):
        path = _index.get(candidate)
        if path:
            return path
    return None


@dataclass
class FontChoice:
    name: str
    font: object
    buffer: Optional[bytes] = None
    file: Optional[str] = None
    real_bold: bool = True
    real_italic: bool = True


class FontResolver:
    def __init__(self, doc):
        self.doc = doc
        self._embedded: dict = {}
        self._system: dict = {}
        self._base: dict = {}

    def embedded(self, xref: int):
        if not xref:
            return None
        if xref in self._embedded:
            return self._embedded[xref]
        choice = None
        try:
            _name, ext, _kind, buffer = self.doc.extract_font(xref)
            if buffer and ext in ('ttf', 'otf', 'cff', 'pfa', 'pfb'):
                font = fitz.Font(fontbuffer=buffer)
                choice = FontChoice(f'E{xref}', font, buffer=bytes(buffer))
        except Exception:
            choice = None
        self._embedded[xref] = choice
        return choice

    def system(self, name: str, bold: bool, italic: bool):
        key = (family_key(name), bold, italic)
        if key in self._system:
            return self._system[key]
        choice = None
        path = system_font_path(name, bold, italic)
        if path:
            try:
                font = fitz.Font(fontfile=path)
                detected_bold, detected_italic = detect_style(font.name, 0)
                choice = FontChoice(f'S{abs(hash(path)) % 10**8}', font, file=path,
                                    real_bold=(not bold) or detected_bold, real_italic=(not italic) or detected_italic)
            except Exception:
                choice = None
        self._system[key] = choice
        return choice

    def base(self, name: str, bold: bool, italic: bool):
        key = base14_name(name, bold, italic)
        if key not in self._base:
            self._base[key] = FontChoice(key, fitz.Font(key))
        return self._base[key]

    def chain(self, style: Style):
        out = []
        emb = self.embedded(style.xref)
        if emb is not None:
            out.append(emb)
        sys_choice = self.system(style.font, style.bold, style.italic)
        if sys_choice is not None:
            out.append(sys_choice)
        out.append(self.base(style.font, style.bold, style.italic))
        out.append(self.base('Helvetica', style.bold, style.italic))
        return out

    def segments(self, text: str, style: Style):
        chain = self.chain(style)
        segments = []
        for ch in text:
            chosen = None
            if ch == '\t':
                ch = ' '
            for choice in chain:
                if ch == ' ' or choice.font.has_glyph(ord(ch)):
                    chosen = choice
                    break
            if chosen is None:
                chosen = chain[-1]
                ch = '?'
            if segments and segments[-1][1] is chosen:
                segments[-1][0] += ch
            else:
                segments.append([ch, chosen])
        return [(t, c) for t, c in segments]

    def register(self, page, choice: FontChoice):
        if choice.buffer is not None:
            page.insert_font(fontname=choice.name, fontbuffer=choice.buffer)
        elif choice.file is not None:
            page.insert_font(fontname=choice.name, fontfile=choice.file)
        return choice.name

    def width(self, text: str, style: Style) -> float:
        total = 0.0
        for segment, choice in self.segments(text, style):
            total += choice.font.text_length(segment, fontsize=style.size)
        return total
