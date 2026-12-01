import re
import statistics
from dataclasses import dataclass
from typing import Dict, List, Optional

try:
    import pymupdf as fitz
except ImportError:
    import fitz

from src import fontlib

GENERIC = re.compile(r'^(type3|n/a|unnamed.*|f\d+|font\d*|t\d+|tt\d+|c\d+_\d+|g\d+)(\s*\(\d+ 0 R\))?$', re.I)
XREF_IN_NAME = re.compile(r'\((\d+) 0 R\)')
WIDTH_GOOD = 0.0065
WIDTH_OK = 0.016
WIDTH_LOOSE = 0.04


@dataclass
class FontId:
    family: str
    weight: int
    italic: bool
    confidence: float
    source: str
    face: Optional[object] = None


def is_generic(name: str) -> bool:
    if not name:
        return True
    stripped = name.split('+', 1)[1] if re.match(r'^[A-Z]{6}\+', name) else name
    return bool(GENERIC.match(stripped.strip()))


def span_xref(name: str) -> int:
    m = XREF_IN_NAME.search(name or '')
    return int(m.group(1)) if m else 0


class Observations:
    def __init__(self):
        self.samples: Dict[str, List[float]] = {}
        self.spans: List[tuple] = []
        self.slant = None

    def add_char(self, ch: str, adv_em: float):
        self.samples.setdefault(ch, []).append(adv_em)

    @property
    def count(self):
        return sum(len(v) for v in self.samples.values())

    def table(self):
        return {ch: (statistics.median(v), len(v)) for ch, v in self.samples.items() if v}


class Identifier:
    def __init__(self, doc):
        self.doc = doc
        self.obs: Dict[int, Observations] = {}
        self.cache: Dict[tuple, FontId] = {}
        self.observed_pages = set()
        self.families = set()

    def reset(self):
        self.obs.clear()
        self.cache.clear()
        self.observed_pages.clear()
        self.families.clear()

    def prime(self, xrefs, page):
        for xref in xrefs:
            self.ensure(xref, page)
        ordered = sorted(xrefs, key=lambda x: -(self.obs[x].count if x in self.obs else 0))
        for xref in ordered:
            self.identify(f'Type3 ({xref} 0 R)', 0, page)

    def observe(self, index: int):
        if index in self.observed_pages:
            return
        self.observed_pages.add(index)
        try:
            data = self.doc[index].get_text('rawdict', flags=fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_MEDIABOX_CLIP)
        except Exception:
            return
        for block in data['blocks']:
            if block.get('type') != 0:
                continue
            for line in block['lines']:
                dx, dy = line['dir']
                if abs(dy) > 0.02 or dx < 0:
                    continue
                for span in line['spans']:
                    xref = span_xref(span['font'])
                    if not xref:
                        continue
                    chars = span.get('chars') or []
                    size = span['size']
                    if size <= 0 or len(chars) < 2:
                        continue
                    ob = self.obs.setdefault(xref, Observations())
                    for a, b in zip(chars, chars[1:]):
                        ch = a['c']
                        adv = (b['origin'][0] - a['origin'][0]) / size
                        if ch and 0.0 < adv < 2.5:
                            ob.add_char(ch, adv)
                    if len(ob.spans) < 6 and len(chars) >= 8:
                        ob.spans.append((index, tuple(span['bbox']), size, ''.join(c['c'] for c in chars)))

    def ensure(self, xref: int, page: int, want: int = 160):
        self.observe(page)
        ob = self.obs.get(xref)
        if ob is not None and ob.count >= want:
            return ob
        for p in range(len(self.doc)):
            if ob is not None and ob.count >= want:
                break
            if p in self.observed_pages:
                continue
            self.observe(p)
            ob = self.obs.get(xref)
        return ob

    def by_name(self, name: str, flags: int) -> FontId:
        weight = fontlib.parse_weight(name)
        if weight == 400 and (flags & 16):
            weight = 700
        italic = fontlib.parse_italic(name) or bool(flags & 2)
        face = fontlib.find(name, weight, italic)
        if face is not None:
            return FontId(face.family, weight, italic, 1.0, 'name', face)
        return FontId(fontlib.raw_family(name) or name, weight, italic, 0.6, 'name')

    def by_widths(self, xref: int, page: int) -> Optional[FontId]:
        ob = self.ensure(xref, page)
        if ob is None or ob.count < 6:
            return None
        table = ob.table()
        fontlib.wait(5.0)
        rich = ob.count >= 25 and len(table) >= 8
        everything = fontlib.faces()
        ranked = []
        if rich:
            tiers = [[f for f in everything if f.bundled], [f for f in everything if not f.bundled]]
        else:
            tiers = [[f for f in everything if f.key in self.families]]
        for tier in tiers:
            for face in tier:
                sc = _score(face, table, 8 if rich else 3)
                if sc is not None:
                    ranked.append((sc, face))
            if ranked and min(r[0] for r in ranked) <= WIDTH_GOOD:
                break
        if not ranked:
            return None
        ranked.sort(key=lambda t: t[0])
        score, best = ranked[0]
        if score > (WIDTH_LOOSE if rich else WIDTH_GOOD):
            return None
        if rich and score <= WIDTH_OK:
            self.families.add(best.key)
        italic = best.italic
        slant = self._slant(ob)
        if slant is not None:
            want_italic = slant > 0.09
            if want_italic != best.italic:
                sibling = fontlib.find(best.family, best.weight, want_italic)
                if sibling is not None and sibling.italic == want_italic:
                    best = sibling
        margin = 0.004 if (rich and ob.count >= 120) else 0.012
        near = [f for sc, f in ranked if sc <= score + margin and f.key == best.key]
        near += [f for f in fontlib.siblings(best) if f not in near and abs(f.weight - best.weight) <= 300]
        refined = self._refine(ob, near, best)
        if refined is not None:
            best = refined
        confidence = 1.0 if score <= WIDTH_GOOD else (0.7 if score <= WIDTH_OK else 0.3)
        return FontId(best.family, best.weight, best.italic, confidence, 'widths', best)

    def _refine(self, ob, faces, fallback):
        samples = []
        for index, bbox, size, text in ob.spans[:2]:
            ink = _ink_original(self.doc[index], bbox, size, len(text))
            if ink is not None:
                samples.append((ink, size, text))
        if not samples:
            return None
        target = statistics.median([s[0] for s in samples])
        slant = self._slant(ob)
        best, best_err = None, None
        for face in faces:
            if (slant is not None and slant > 0.09) != face.italic:
                continue
            inks = [_ink_candidate(face, text, size) for _i, size, text in samples]
            inks = [v for v in inks if v]
            if not inks:
                continue
            value = statistics.median(inks)
            err = abs(value - target) / max(target, 1e-6)
            if best_err is None or err < best_err:
                best, best_err = face, err
        return best

    def _slant(self, ob: Observations) -> Optional[float]:
        if ob.slant is not None:
            return ob.slant or None
        values = []
        for index, bbox, size, text in ob.spans[:2]:
            value = _shear(self.doc[index], bbox, size)
            if value is not None:
                values.append(value)
        ob.slant = statistics.median(values) if values else 0
        return ob.slant or None

    def identify(self, name: str, flags: int, page: int) -> Optional[FontId]:
        xref = span_xref(name)
        key = (xref, name if not xref else '', flags if not xref else 0)
        if key in self.cache:
            return self.cache[key]
        result = None
        if is_generic(name):
            if xref:
                result = self.by_widths(xref, page)
        else:
            result = self.by_name(name, flags)
        self.cache[key] = result
        return result


def _score(face, table, minimum=8) -> Optional[float]:
    font = fontlib.font(face)
    errors = []
    weights = []
    missing = 0
    total = 0
    for ch, (median, count) in table.items():
        total += count
        code = ord(ch)
        if ch == ' ' or font.has_glyph(code):
            try:
                adv = font.glyph_advance(code if ch != ' ' else 32)
            except Exception:
                continue
            errors.append(median - adv)
            weights.append(count)
        else:
            missing += count
    if len(errors) < minimum or missing > 0.25 * total:
        return None
    order = sorted(range(len(errors)), key=lambda i: errors[i])
    cumulative, mid = 0, errors[order[len(order) // 2]]
    half = sum(weights) / 2
    for i in order:
        cumulative += weights[i]
        if cumulative >= half:
            mid = errors[i]
            break
    residuals = sorted(((abs(e - mid), w) for e, w in zip(errors, weights)), key=lambda t: t[0])
    keep = sum(w for _r, w in residuals) * 0.8
    acc, wsum = 0.0, 0
    for r, w in residuals:
        if wsum >= keep:
            break
        take = min(w, keep - wsum)
        acc += r * take
        wsum += take
    return acc / max(wsum, 1) + 0.002 * (missing / max(total, 1)) * 10


def _crop(page, bbox, size, nchars=0):
    try:
        rect = fitz.Rect(bbox)
        if rect.is_empty or rect.height < 4 or rect.width < 12:
            return None
        if rect.width > 160:
            rect = fitz.Rect(rect.x0, rect.y0, rect.x0 + 160, rect.y1)
        zoom = max(1.5, 30.0 / rect.height)
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=rect, colorspace=fitz.csGRAY, alpha=False, annots=False)
    except Exception:
        return None
    if pix.width < 8 or pix.height < 8:
        return None
    return pix.samples, pix.width, pix.height, zoom, rect


def _shear(page, bbox, size=0) -> Optional[float]:
    crop = _crop(page, bbox, size)
    if crop is None:
        return None
    s, w, h, _zoom, _rect = crop
    bg = statistics.median([s[0], s[w - 1], s[(h - 1) * w], s[h * w - 1]])
    ink = []
    for y in range(h):
        row = y * w
        for x in range(w):
            if abs(s[row + x] - bg) > 90:
                ink.append((x, y))
    if len(ink) < 60:
        return None
    ymid = sum(p[1] for p in ink) / len(ink)
    best, best_value = 0.0, -1.0
    for step in range(-2, 9):
        shear = step * 0.05
        bins = {}
        for x, y in ink:
            key = int(round(x + shear * (y - ymid)))
            bins[key] = bins.get(key, 0) + 1
        value = sum(c * c for c in bins.values())
        if value > best_value:
            best, best_value = shear, value
    return best


def _ink_original(page, bbox, size, nchars):
    if nchars < 3:
        return None
    crop = _crop(page, bbox, size)
    if crop is None:
        return None
    s, w, h, zoom, rect = crop
    bg = statistics.median([s[0], s[w - 1], s[(h - 1) * w], s[h * w - 1]])
    diffs = [abs(v - bg) for v in s]
    peak = max(diffs)
    if peak < 60:
        return None
    frac = rect.width / max(fitz.Rect(bbox).width, 1e-6)
    return sum(diffs) / peak / (zoom * zoom * size * size * max(nchars * frac, 1))


_scratch_cache = {}


def _ink_candidate(face, text, size):
    try:
        zoom = max(2.0, 40.0 / size)
        buffer = _scratch_cache.get(face.path)
        if buffer is None:
            with open(face.path, 'rb') as handle:
                buffer = handle.read()
            _scratch_cache[face.path] = buffer
        font = fontlib.font(face)
        width = font.text_length(text, fontsize=size) + 8
        doc = fitz.open()
        page = doc.new_page(width=width, height=size * 2)
        page.insert_font(fontname='F0', fontbuffer=buffer)
        page.insert_text((4, size * 1.3), text, fontname='F0', fontsize=size, color=(0, 0, 0))
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY, alpha=False, annots=False)
        s = pix.samples
        doc.close()
    except Exception:
        return None
    ink = (len(s) * 255 - sum(s)) / 255.0
    return ink / (zoom * zoom * size * size * len(text))
