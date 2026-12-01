import json
import os
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

try:
    import pymupdf as fitz
except ImportError:
    import fitz

from src.paths import resource_path

WEIGHT_TOKENS = (
    ('extralight', 200), ('ultralight', 200), ('extrabold', 800), ('ultrabold', 800), ('semibold', 600), ('demibold', 600),
    ('extrablack', 900), ('ultrablack', 900), ('thin', 100), ('hairline', 100), ('light', 300), ('regular', 400), ('normal', 400),
    ('book', 400), ('roman', 400), ('medium', 500), ('bold', 700), ('black', 900), ('heavy', 900),
)
STYLE_TOKENS = tuple(t for t, _w in WEIGHT_TOKENS) + ('italic', 'oblique', 'slanted', 'condensed', 'narrow', 'cond', 'oblique', 'it', 'bd', 'bi', 'z')
ALIASES = {
    'calibri': 'carlito', 'cambria': 'caladea', 'georgia': 'gelasio', 'sourcesanspro': 'sourcesans3', 'segoeui': 'opensans',
    'helveticaneue': 'inter', 'sfprotext': 'inter', 'sfprodisplay': 'inter', 'sanfrancisco': 'inter', 'systemui': 'inter',
    'googlesans': 'dmsans', 'productsans': 'dmsans', 'verdana': 'opensans', 'tahoma': 'opensans', 'trebuchetms': 'opensans',
}
SERIF_HINTS = ('times', 'serif', 'georgia', 'garamond', 'palatino', 'bookman', 'cambria', 'minion', 'baskerville', 'didot', 'century', 'song', 'mincho', 'roman', 'lora', 'bitter', 'caladea', 'gelasio', 'merriweather', 'playfair')
MONO_HINTS = ('courier', 'mono', 'consolas', 'menlo', 'monaco', 'typewriter', 'cascadia', 'fixed', 'code')


def normalize(name: str) -> str:
    if re.match(r'^[A-Z]{6}\+', name):
        name = name.split('+', 1)[1]
    return re.sub(r'[\s_\-,]+', '', name).lower()


def parse_weight(*names: str) -> int:
    for name in names:
        low = normalize(name)
        for token, weight in WEIGHT_TOKENS:
            if token in low:
                return weight
    return 400


def parse_italic(*names: str) -> bool:
    return any(('italic' in normalize(n) or 'oblique' in normalize(n)) for n in names)


def family_key(name: str) -> str:
    key = normalize(name)
    for token in STYLE_TOKENS:
        if len(token) > 2:
            key = key.replace(token, '')
    key = re.sub(r'(psmt|mt|ps|regular)$', '', key)
    key = re.sub(r'\(.*?\)', '', key)
    return ALIASES.get(key, key)


def raw_key(name: str) -> str:
    key = normalize(name)
    for token in STYLE_TOKENS:
        if len(token) > 2:
            key = key.replace(token, '')
    return re.sub(r'(psmt|mt|ps|regular)$', '', key)


def classify(name: str) -> str:
    low = name.lower()
    if any(h in low for h in MONO_HINTS):
        return 'mono'
    if any(h in low for h in SERIF_HINTS):
        return 'serif'
    return 'sans'


@dataclass(eq=False)
class Face:
    path: str
    family: str
    weight: int
    italic: bool
    bundled: bool
    qt: str
    kind: str = 'sans'

    @property
    def key(self):
        return family_key(self.family)


_faces: List[Face] = []
_by_key: Dict[str, List[Face]] = {}
_lock = threading.Lock()
_ready = threading.Event()
_started = False
_fonts: Dict[str, object] = {}


def _add(face: Face):
    _faces.append(face)
    _by_key.setdefault(face.key, []).append(face)


def _load_bundled():
    folder = resource_path('assets') / 'fonts'
    manifest = folder / 'manifest.json'
    try:
        entries = json.loads(manifest.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return
    for entry in entries:
        path = folder / entry['file']
        if path.is_file():
            _add(Face(str(path), entry['family'], int(entry['weight']), bool(entry['italic']), True, entry['qt'], entry.get('kind', 'sans')))


def _font_dirs():
    dirs = []
    if sys.platform == 'win32':
        dirs.append(Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts')
        local = os.environ.get('LOCALAPPDATA')
        if local:
            dirs.append(Path(local) / 'Microsoft' / 'Windows' / 'Fonts')
    elif sys.platform == 'darwin':
        dirs += [Path('/System/Library/Fonts'), Path('/System/Library/Fonts/Supplemental'), Path('/Library/Fonts'), Path.home() / 'Library' / 'Fonts']
    return [d for d in dirs if d.is_dir()]


def _scan():
    seen = set()
    found = []
    for folder in _font_dirs():
        for root, _dirs, files in os.walk(folder):
            for filename in files:
                if not filename.lower().endswith(('.ttf', '.otf')):
                    continue
                path = os.path.join(root, filename)
                if path in seen:
                    continue
                seen.add(path)
                try:
                    font = fitz.Font(fontfile=path)
                    name = font.name
                except Exception:
                    continue
                if not name:
                    continue
                stem = Path(filename).stem
                weight = parse_weight(name, stem)
                italic = parse_italic(name, stem)
                family = re.sub(r'[-_ ]+$', '', raw_family(name))
                if not family:
                    continue
                found.append(Face(path, family, weight, italic, False, family, classify(name)))
    with _lock:
        bundled_keys = {(f.key, f.weight, f.italic) for f in _faces if f.bundled}
        for face in found:
            if (face.key, face.weight, face.italic) in bundled_keys:
                continue
            _add(face)
    _ready.set()


def raw_family(name: str) -> str:
    if re.match(r'^[A-Z]{6}\+', name):
        name = name.split('+', 1)[1]
    base = re.split(r'[-,]', name)[0]
    base = re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', base)
    return base.strip()


def start():
    global _started
    if _started:
        return
    _started = True
    _load_bundled()
    threading.Thread(target=_scan, daemon=True).start()


def wait(timeout=4.0):
    start()
    _ready.wait(timeout)


def ready() -> bool:
    return _ready.is_set()


def faces() -> List[Face]:
    start()
    with _lock:
        return list(_faces)


def bundled_faces() -> List[Face]:
    start()
    return [f for f in _faces if f.bundled]


def families() -> List[str]:
    start()
    names = {}
    for face in faces():
        names.setdefault(face.key, face.family)
    return sorted(names.values(), key=str.lower)


def find(family: str, weight: int, italic: bool, strict: bool = False) -> Optional[Face]:
    start()
    key = family_key(family)
    candidates = _by_key.get(key)
    if not candidates:
        wait(3.0)
        candidates = _by_key.get(key)
    if not candidates:
        return None
    best = min(candidates, key=lambda f: (abs(f.weight - weight) + (0 if f.italic == italic else 1000), not f.bundled))
    if strict and (abs(best.weight - weight) > 50 or best.italic != italic):
        return None
    return best


def siblings(face: Face) -> List[Face]:
    return list(_by_key.get(face.key, ()))


def by_qt(qt_name: str) -> Optional[Face]:
    start()
    for face in _faces:
        if face.bundled and face.qt == qt_name:
            return face
    return None


def font(face: Face):
    cached = _fonts.get(face.path)
    if cached is None:
        cached = fitz.Font(fontfile=face.path)
        _fonts[face.path] = cached
    return cached


def default_for_kind(kind: str, weight: int, italic: bool) -> Optional[Face]:
    start()
    family = {'sans': 'Roboto', 'serif': 'Gelasio', 'mono': ''}.get(kind, 'Roboto')
    return find(family, weight, italic) if family else None


def qt_bytes(face: Face) -> bytes:
    with open(face.path, 'rb') as handle:
        data = handle.read()
    try:
        import io
        from fontTools.ttLib import TTFont
    except ImportError:
        return data
    try:
        font = TTFont(io.BytesIO(data))
        name = font['name']
        style = 'Italic' if face.italic and face.weight == 400 else (f'{weight_name(face.weight)}' + (' Italic' if face.italic else ''))
        unique = f'BPDF {face.family} {style}'
        for nid in (1, 2, 3, 4, 6, 16, 17, 21, 22, 25):
            name.removeNames(nameID=nid)
        for pid, eid, lid in ((3, 1, 0x409), (1, 0, 0)):
            name.setName(unique, 1, pid, eid, lid)
            name.setName('Italic' if face.italic else 'Regular', 2, pid, eid, lid)
            name.setName(unique, 3, pid, eid, lid)
            name.setName(unique, 4, pid, eid, lid)
            name.setName(unique.replace(' ', '-'), 6, pid, eid, lid)
        out = io.BytesIO()
        font.save(out)
        return out.getvalue()
    except Exception:
        return data


def weight_name(weight: int) -> str:
    names = {100: 'Thin', 200: 'ExtraLight', 300: 'Light', 400: 'Regular', 500: 'Medium', 600: 'SemiBold', 700: 'Bold', 800: 'ExtraBold', 900: 'Black'}
    return names.get(weight, 'Regular')
