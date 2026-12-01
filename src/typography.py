import re
from dataclasses import dataclass, replace
from typing import Optional

try:
    import pymupdf as fitz
except ImportError:
    import fitz

from src import fontlib
from src.kerning import kerner_for
from src.fontlib import family_key, normalize, parse_italic, parse_weight, start as start_font_scan

BASE14 = {
    ('helv', False, False): 'helv', ('helv', True, False): 'hebo', ('helv', False, True): 'heit', ('helv', True, True): 'hebi',
    ('tiro', False, False): 'tiro', ('tiro', True, False): 'tibo', ('tiro', False, True): 'tiit', ('tiro', True, True): 'tibi',
    ('cour', False, False): 'cour', ('cour', True, False): 'cobo', ('cour', False, True): 'coit', ('cour', True, True): 'cobi',
}
SERIF_HINTS = fontlib.SERIF_HINTS
MONO_HINTS = fontlib.MONO_HINTS
SANS_OVERRIDES = ('sans', 'arial', 'helvet', 'calibri', 'verdana', 'tahoma', 'segoe', 'roboto')


@dataclass(frozen=True)
class Style:
    font: str = 'Helvetica'
    size: float = 11.0
    color: tuple = (0, 0, 0)
    bold: bool = False
    italic: bool = False
    xref: int = 0
    weight: int = 0
    underline: bool = False
    strike: bool = False
    spacing: float = 0.0

    def with_(self, **changes):
        if 'weight' in changes and 'bold' not in changes:
            changes['bold'] = changes['weight'] >= 600
        if 'bold' in changes and 'weight' not in changes:
            changes['weight'] = 700 if changes['bold'] else 400
        return replace(self, **changes)

    @property
    def eff_weight(self) -> int:
        return self.weight or (700 if self.bold else 400)

    def same_face(self, other) -> bool:
        return (family_key(self.font) == family_key(other.font) and self.eff_weight == other.eff_weight
                and self.italic == other.italic and abs(self.size - other.size) < 0.31 and self.color == other.color)


def detect_style(name: str, flags: int):
    weight = parse_weight(name)
    bold = bool(flags & 16) or weight >= 600
    italic = bool(flags & 2) or parse_italic(name)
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


def system_font_path(name: str, bold: bool, italic: bool) -> Optional[str]:
    face = fontlib.find(name, 700 if bold else 400, italic)
    return face.path if face else None


@dataclass
class FontChoice:
    name: str
    font: object
    buffer: Optional[bytes] = None
    file: Optional[str] = None
    real_bold: bool = True
    real_italic: bool = True
    weight: int = 400
    italic: bool = False
    kern: object = None

    def kern_offsets(self, text: str, size: float):
        if self.kern is None or len(text) < 2:
            return [0.0] * len(text)
        out = [0.0]
        for a, b in zip(text, text[1:]):
            out.append(self.kern.pair(a, b) * size)
        return out

    def length(self, text: str, size: float) -> float:
        total = self.font.text_length(text, fontsize=size)
        if self.kern is not None:
            total += sum(self.kern_offsets(text, size))
        return total

    def chunks(self, text: str, size: float):
        offsets = self.kern_offsets(text, size)
        out = []
        current = ''
        pending = 0.0
        for ch, off in zip(text, offsets):
            if current and abs(off) > 0.004:
                out.append((current, pending))
                current = ''
                pending = off
            current += ch
        if current:
            out.append((current, pending))
        return out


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
            name, ext, _kind, buffer = self.doc.extract_font(xref)
            if buffer and ext in ('ttf', 'otf', 'cff', 'pfa', 'pfb'):
                font = fitz.Font(fontbuffer=buffer)
                choice = FontChoice(f'E{xref}', font, buffer=bytes(buffer), weight=parse_weight(name or font.name or ''),
                                    italic=parse_italic(name or font.name or ''))
        except Exception:
            choice = None
        self._embedded[xref] = choice
        return choice

    def system(self, name: str, weight: int, italic: bool):
        key = (family_key(name), weight, italic)
        if key in self._system:
            return self._system[key]
        choice = None
        face = fontlib.find(name, weight, italic)
        if face is not None:
            try:
                choice = FontChoice(f'S{abs(hash(face.path)) % 10**8}', fontlib.font(face), file=face.path,
                                    real_bold=abs(face.weight - weight) <= 100 or weight < 600,
                                    real_italic=face.italic == italic or not italic, weight=face.weight, italic=face.italic,
                                    kern=kerner_for(face.path))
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
        weight = style.eff_weight
        emb = self.embedded(style.xref)
        if emb is not None and abs(emb.weight - weight) < 100 and emb.italic == style.italic:
            out.append(emb)
        sys_choice = self.system(style.font, weight, style.italic)
        if sys_choice is not None:
            out.append(sys_choice)
        bold = weight >= 600
        out.append(self.base(style.font, bold, style.italic))
        out.append(self.base('Helvetica', bold, style.italic))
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
            total += choice.length(segment, style.size)
        return total + style.spacing * len(text)
