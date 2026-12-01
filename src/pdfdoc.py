import io
import math
import re
import os
import statistics
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

try:
    import pymupdf as fitz
except ImportError:
    import fitz

from src.layout import Paragraph, layout, write_pieces
from src import fontlib
from src.fontlib import raw_family
from src.identify import Identifier, is_generic, span_xref
from src.typography import FontResolver, Style, detect_style


MAX_UNDO = 30
MAX_UNDO_BYTES = 500 * 1024 * 1024


class PDFError(Exception):
    pass


@dataclass
class TLine:
    rect: object
    runs: list
    baseline: float
    x0: float
    decos: list = field(default_factory=list)


@dataclass
class TBlock:
    page: int
    rect: object
    lines: list
    align: str
    leading: float
    editable: bool
    index: int

    @property
    def single_line(self):
        return len(self.lines) == 1

    @property
    def text(self):
        return ''.join(t for line in self.lines for t, _s in line.runs)

    @property
    def dominant(self):
        counter = Counter()
        for line in self.lines:
            for text, style in line.runs:
                counter[style] += len(text.strip())
        if not counter:
            return Style()
        return counter.most_common(1)[0][0]


def _rgb(value):
    v = int(value)
    return ((v >> 16) & 255, (v >> 8) & 255, v & 255)


class PDFDocument:
    def __init__(self):
        self.doc = None
        self.path: Optional[Path] = None
        self.modified = False
        self.epoch = 0
        self.revs: dict = {}
        self.password = ''
        self._undo: list = []
        self._redo: list = []
        self._undo_bytes = 0
        self._blocks: dict = {}
        self._words: dict = {}
        self._resolver: Optional[FontResolver] = None
        self._identifier = None
        self.undo_disabled = False

    @property
    def open(self):
        return self.doc is not None

    @property
    def name(self):
        return self.path.name if self.path else 'Untitled.pdf'

    @property
    def resolver(self):
        if self._resolver is None:
            self._resolver = FontResolver(self.doc)
        return self._resolver

    def load_bytes(self, data: bytes, path=None, password=''):
        doc = fitz.open(stream=data, filetype='pdf')
        if doc.needs_pass:
            if not password or not doc.authenticate(password):
                doc.close()
                raise PDFError('password')
        self._swap(doc)
        self.password = password
        self.path = Path(path) if path else None
        self.modified = False
        self._undo.clear()
        self._redo.clear()
        self._undo_bytes = 0
        self.undo_disabled = False

    def load(self, path, password=''):
        path = Path(path)
        try:
            data = path.read_bytes()
        except OSError as error:
            raise PDFError(str(error))
        try:
            self.load_bytes(data, path, password)
        except PDFError:
            raise
        except Exception as error:
            raise PDFError(f'Could not open {path.name}: {error}')

    def new(self, width=595, height=842):
        doc = fitz.open()
        doc.new_page(width=width, height=height)
        self._swap(doc)
        self.path = None
        self.modified = False
        self._undo.clear()
        self._redo.clear()
        self._undo_bytes = 0
        self.undo_disabled = False

    def _swap(self, doc):
        old = self.doc
        self.doc = doc
        self._resolver = None
        self._identifier = None
        self.touch_all()
        if old is not None:
            try:
                old.close()
            except Exception:
                pass

    def touch(self, index):
        self.revs[index] = self.revs.get(index, 0) + 1
        self._blocks.pop(index, None)
        self._words.pop(index, None)

    def touch_all(self):
        self.epoch += 1
        self.revs.clear()
        self._blocks.clear()
        self._words.clear()

    def key(self, index):
        return (self.epoch, self.revs.get(index, 0))

    def checkpoint(self):
        self.modified = True
        self._redo.clear()
        if self.undo_disabled:
            return
        try:
            data = self.doc.tobytes(garbage=0, deflate=False)
        except Exception:
            return
        if len(data) > MAX_UNDO_BYTES // 4:
            self.undo_disabled = True
            self._undo.clear()
            self._undo_bytes = 0
            return
        self._undo.append(data)
        self._undo_bytes += len(data)
        while len(self._undo) > MAX_UNDO or self._undo_bytes > MAX_UNDO_BYTES:
            dropped = self._undo.pop(0)
            self._undo_bytes -= len(dropped)

    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)

    def _restore(self, data):
        self._swap(fitz.open(stream=data, filetype='pdf'))

    def undo(self):
        if not self._undo:
            return False
        self._redo.append(self.doc.tobytes(garbage=0, deflate=False))
        data = self._undo.pop()
        self._undo_bytes -= len(data)
        self._restore(data)
        self.modified = True
        return True

    def redo(self):
        if not self._redo:
            return False
        self._undo.append(self.doc.tobytes(garbage=0, deflate=False))
        self._restore(self._redo.pop())
        self.modified = True
        return True

    def to_bytes(self, **kwargs):
        options = dict(garbage=3, deflate=True)
        options.update(kwargs)
        return self.doc.tobytes(**options)

    def save(self, path=None, **kwargs):
        target = Path(path) if path else self.path
        if target is None:
            raise PDFError('No path to save to')
        if self.password and 'encryption' not in kwargs:
            kwargs.update(encryption=fitz.PDF_ENCRYPT_AES_256, user_pw=self.password, owner_pw=self.password)
        data = self.to_bytes(**kwargs)
        fd, temp = tempfile.mkstemp(dir=str(target.parent), prefix='.better-pdf-', suffix='.tmp')
        try:
            with os.fdopen(fd, 'wb') as handle:
                handle.write(data)
            os.replace(temp, target)
        except OSError as error:
            try:
                os.unlink(temp)
            except OSError:
                pass
            raise PDFError(str(error))
        self.path = target
        self.modified = False
        return target

    def save_copy(self, path, **kwargs):
        data = self.to_bytes(**kwargs)
        try:
            Path(path).write_bytes(data)
        except OSError as error:
            raise PDFError(str(error))

    def close(self):
        if self.doc is not None:
            self.doc.close()
            self.doc = None

    def page_count(self):
        return self.doc.page_count if self.doc else 0

    def page(self, index):
        return self.doc[index]

    def view_size(self, index):
        rect = self.doc[index].rect
        return rect.width, rect.height

    def to_view_rect(self, index, rect):
        return (fitz.Rect(rect) * self.doc[index].rotation_matrix).normalize()

    def to_page_rect(self, index, rect):
        return (fitz.Rect(rect) * self.doc[index].derotation_matrix).normalize()

    def to_page_point(self, index, point):
        return fitz.Point(point) * self.doc[index].derotation_matrix

    def pixmap(self, index, scale, clip=None):
        page = self.doc[index]
        return page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, alpha=False, annots=True)

    def background(self, index, view_rect):
        page = self.doc[index]
        rect = fitz.Rect(view_rect) & page.rect
        if rect.is_empty:
            return (255, 255, 255)
        pad = fitz.Rect(rect.x0 - 3, rect.y0 - 3, rect.x1 + 3, rect.y1 + 3) & page.rect
        pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=pad, alpha=False, annots=False)
        samples, n = pix.samples, pix.n
        total = pix.width * pix.height
        counts = Counter()
        step = max(1, total // 3000)
        for p in range(0, total, step):
            o = p * n
            counts[(samples[o] >> 3, samples[o + 1] >> 3, samples[o + 2] >> 3)] += 1
        if not counts:
            return (255, 255, 255)
        r, g, b = counts.most_common(1)[0][0]
        return (r << 3 | 4, g << 3 | 4, b << 3 | 4)

    def _font_xrefs(self, page):
        mapping = {}
        for entry in page.get_fonts(full=True):
            xref, basefont = entry[0], entry[3]
            stripped = basefont.split('+', 1)[1] if len(basefont) > 7 and basefont[6] == '+' else basefont
            mapping.setdefault(stripped, xref)
            mapping.setdefault(basefont, xref)
            mapping.setdefault(fontlib.normalize(basefont), xref)
        return mapping

    @property
    def identifier(self):
        if self._identifier is None:
            self._identifier = Identifier(self.doc)
        return self._identifier

    def _content_drawings(self, page):
        has_annots = False
        try:
            has_annots = any(a.type[0] not in (1, 2, 20) for a in page.annots() or [])
        except Exception:
            pass
        if not has_annots:
            return page.get_drawings()
        scratch = fitz.open()
        try:
            scratch.insert_pdf(self.doc, from_page=page.number, to_page=page.number, links=False, annots=False)
            return scratch[0].get_drawings()
        finally:
            scratch.close()

    def _page_decorations(self, page):
        found = []
        try:
            drawings = self._content_drawings(page)
        except Exception:
            return found
        for d in drawings:
            r = d.get('rect')
            if r is None:
                continue
            thin = r.height <= 2.6 and r.width >= 3
            if not thin:
                continue
            color = d.get('fill') or d.get('color')
            found.append((r.x0, r.x1, (r.y0 + r.y1) / 2, color))
        return found

    def _line_decorations(self, line, spans, decos):
        marks = {}
        if not decos:
            return marks
        base = line['spans'][0]['origin'][1]
        size = max(s['size'] for s in line['spans'])
        chars = [(si, ci, c) for si, span in enumerate(spans) for ci, c in enumerate(span['chars'])]
        for dx0, dx1, dy, _color in decos:
            off = dy - base
            kind = None
            if 0.03 * size <= off <= 0.30 * size:
                kind = 'underline'
            elif -0.42 * size <= off <= -0.15 * size:
                kind = 'strike'
            if kind is None:
                continue
            covered = [(si, ci, c) for si, ci, c in chars if c['c'].strip() and dx0 - 1.0 <= (c['bbox'][0] + c['bbox'][2]) / 2 <= dx1 + 1.0]
            if not covered:
                continue
            width = max(c['bbox'][2] for _a, _b, c in covered) - min(c['bbox'][0] for _a, _b, c in covered)
            if (dx1 - dx0) > width + 4 + 0.15 * size:
                continue
            for si, ci, c in chars:
                if dx0 - 1.0 <= (c['bbox'][0] + c['bbox'][2]) / 2 <= dx1 + 1.0:
                    marks.setdefault((si, ci), set()).add(kind)
            marks.setdefault('rects', []).append(fitz.Rect(dx0, dy - 1.2, dx1, dy + 1.2))
        return marks

    def _span_style(self, span, xrefs, index):
        name = span['font']
        ident = self.identifier
        fid = ident.identify(name, span['flags'], index)
        generic = is_generic(name)
        if fid is None:
            return None
        if generic:
            xref = 0
            font = fid.family
        else:
            xref = xrefs.get(name, 0) or xrefs.get(fontlib.normalize(name), 0)
            if not xref:
                norm = fontlib.normalize(name)
                xref = next((v for k, v in xrefs.items() if norm and k.startswith(norm)), 0)
            font = raw_family(name) or fid.family
        weight = fid.weight
        return Style(font=font, size=round(span['size'], 2), color=_rgb(span['color']), bold=weight >= 600, italic=fid.italic,
                     xref=xref, weight=weight, spacing=self._span_spacing(span, fid.face))

    @staticmethod
    def _span_spacing(span, face):
        if face is None:
            return 0.0
        chars = span.get('chars') or []
        size = span['size']
        if size <= 0 or len(chars) < 5:
            return 0.0
        try:
            font = fontlib.font(face)
            errors = []
            for a, b in zip(chars, chars[1:]):
                ch = a['c']
                if not ch or (ch != ' ' and not font.has_glyph(ord(ch))):
                    continue
                observed = (b['origin'][0] - a['origin'][0]) / size
                errors.append(observed - font.glyph_advance(ord(ch)))
        except Exception:
            return 0.0
        if len(errors) < 4:
            return 0.0
        value = statistics.median(errors) * size
        return round(value, 2) if abs(value) >= 0.15 else 0.0

    def _fallback_style(self, span):
        flags = span['flags']
        font = 'Courier' if flags & 8 else ('Times' if flags & 4 else 'Helvetica')
        bold = bool(flags & 16)
        return Style(font=font, size=round(span['size'], 2), color=_rgb(span['color']), bold=bold, italic=bool(flags & 2),
                     xref=0, weight=700 if bold else 400)

    def blocks(self, index) -> List[TBlock]:
        cached = self._blocks.get(index)
        if cached is not None:
            return cached
        page = self.doc[index]
        rot = page.rotation_matrix
        xrefs = self._font_xrefs(page)
        data = page.get_text('rawdict', flags=fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_MEDIABOX_CLIP)
        generic = set()
        for block in data['blocks']:
            if block.get('type') == 0:
                for line in block['lines']:
                    for span in line['spans']:
                        if is_generic(span['font']) and span_xref(span['font']):
                            generic.add(span_xref(span['font']))
        if generic:
            self.identifier.prime(sorted(generic), index)
        decos = self._page_decorations(page)
        result = []
        for b_index, block in enumerate(data['blocks']):
            if block.get('type') != 0:
                continue
            lines = []
            editable = True
            for line in block['lines']:
                dx, dy = line['dir']
                view_dir = fitz.Point(dx, dy) * fitz.Matrix(rot.a, rot.b, rot.c, rot.d, 0, 0)
                if abs(view_dir.y) > 0.02 or view_dir.x < 0:
                    editable = False
                spans = [sp for sp in line['spans'] if sp.get('chars')]
                if not spans:
                    continue
                marks = self._line_decorations(line, spans, decos)
                styles = [self._span_style(sp, xrefs, index) for sp in spans]
                resolved = [st for st in styles]
                for k, st in enumerate(resolved):
                    if st is not None:
                        continue
                    pick = None
                    blank = not ''.join(c['c'] for c in spans[k]['chars']).strip()
                    for n in (k - 1, k + 1, k - 2, k + 2):
                        if 0 <= n < len(styles) and styles[n] is not None:
                            other = styles[n]
                            if blank or (abs(other.size - spans[k]['size']) < 0.6 and other.color == _rgb(spans[k]['color'])):
                                pick = other
                                break
                    if pick is None:
                        resolved[k] = self._fallback_style(spans[k])
                    elif blank:
                        resolved[k] = pick
                    else:
                        resolved[k] = pick.with_(size=round(spans[k]['size'], 2))
                runs = []
                for si, (span, style) in enumerate(zip(spans, resolved)):
                    for ci, ch in enumerate(span['chars']):
                        text = ch['c']
                        if not text:
                            continue
                        kinds = marks.get((si, ci), ())
                        st = style
                        if kinds:
                            st = style.with_(underline='underline' in kinds, strike='strike' in kinds)
                        if runs and runs[-1][1] == st:
                            runs[-1] = (runs[-1][0] + text, st)
                        else:
                            runs.append((text, st))
                if not runs or not ''.join(t for t, _s in runs).strip():
                    continue
                origin = fitz.Point(line['spans'][0]['origin']) * rot
                rect = (fitz.Rect(line['bbox']) * rot).normalize()
                tl = TLine(rect, runs, origin.y, rect.x0)
                tl.decos = [(fitz.Rect(r) * rot).normalize() for r in marks.get('rects', [])]
                lines.append(tl)
            if not lines:
                continue
            groups = [[lines[0]]]
            for ln in lines[1:]:
                if self._line_style(groups[-1][-1]).same_face(self._line_style(ln)):
                    groups[-1].append(ln)
                else:
                    groups.append([ln])
            for group in groups:
                rect = fitz.Rect(group[0].rect)
                for ln in group[1:]:
                    rect |= ln.rect
                tb = TBlock(index, rect, group, 'left', 0.0, editable, b_index)
                tb.leading = self._leading(tb)
                tb.align = self._align(tb)
                result.append(tb)
        result = self._join_blocks(result)
        self._blocks[index] = result
        return result

    @staticmethod
    def _line_style(line):
        counter = Counter()
        for text, style in line.runs:
            counter[style.with_(underline=False, strike=False)] += len(text.strip())
        if not counter:
            return Style()
        return counter.most_common(1)[0][0]

    BULLETS = ('\u2022', '\u25aa', '\u25cf', '\u25e6', '\u25cb', '\u25a0', '\u2023', '\u00b7', '-', '\u2013', '\u2014', '*', '\u2192')

    def _continues(self, a: TBlock, b: TBlock) -> bool:
        if not (a.editable and b.editable) or a.align != 'left' or b.align not in ('left', 'justify'):
            return False
        last, first = a.lines[-1], b.lines[0]
        sa, sb = a.dominant, b.dominant
        if not sa.same_face(sb):
            return False
        if any(st.underline != sa.underline for ln in (last, first) for _t, st in ln.runs if _t.strip()):
            return False
        if abs(last.rect.x0 - first.rect.x0) > 2.0:
            return False
        gap = first.baseline - last.baseline
        size = sa.size
        if gap < 0.85 * size or gap > 2.6 * size:
            return False
        if len(a.lines) > 1 and abs(gap - a.leading) > 0.2 * a.leading:
            return False
        head = first.runs[0][0].lstrip()
        if head[:1] in self.BULLETS or re.match(r'^\d+[.)]\s', head):
            return False
        right = max(a.rect.x1, b.rect.x1)
        word = head.split(' ')[0] if head else ''
        needed = self.resolver.width(word + ' ', first.runs[0][1]) if word else 0
        return (right - last.rect.x1) < needed - 0.5

    def _join_blocks(self, blocks):
        out = []
        for b in blocks:
            if out and self._continues(out[-1], b):
                a = out[-1]
                a.lines = a.lines + b.lines
                a.rect = fitz.Rect(a.rect) | fitz.Rect(b.rect)
                a.leading = self._leading(a)
                a.align = self._align(a)
            else:
                out.append(b)
        return out

    @staticmethod
    def _leading(block):
        if len(block.lines) > 1:
            gaps = [b.baseline - a.baseline for a, b in zip(block.lines, block.lines[1:]) if b.baseline - a.baseline > 0.5]
            if gaps:
                return statistics.median(gaps)
        return block.dominant.size * 1.2

    @staticmethod
    def _align(block):
        lines = block.lines
        if len(lines) < 2:
            return 'left'
        tol = 2.0
        lefts = [ln.rect.x0 for ln in lines]
        rights = [ln.rect.x1 for ln in lines]
        centers = [(ln.rect.x0 + ln.rect.x1) / 2 for ln in lines]
        if max(lefts) - min(lefts) <= tol:
            if len(lines) >= 3 and max(rights[:-1]) - min(rights[:-1]) <= tol and rights[-1] <= max(rights) + tol:
                return 'justify'
            return 'left'
        if max(centers) - min(centers) <= tol:
            return 'center'
        if max(rights) - min(rights) <= tol:
            return 'right'
        return 'left'

    def paragraphs(self, block: TBlock) -> List[Paragraph]:
        paragraphs: List[Paragraph] = []
        current = Paragraph(align=block.align)
        resolver = self.resolver
        for i, line in enumerate(block.lines):
            runs = list(line.runs)
            if current.runs:
                last_text, last_style = current.runs[-1]
                if not (last_text.endswith('-') and runs and runs[0][0][:1].islower()):
                    current.runs.append((' ', last_style))
            current.runs.extend(runs)
            if i == len(block.lines) - 1:
                break
            hard = block.align in ('center', 'right')
            if not hard:
                first_text, first_style = block.lines[i + 1].runs[0]
                word = first_text.strip().split(' ')[0] if first_text.strip() else ''
                needed = resolver.width(word + ' ', first_style) if word else 0
                free = block.rect.x1 - line.rect.x1
                hard = free >= needed - 0.5
            if hard:
                paragraphs.append(current)
                current = Paragraph(align=block.align)
        paragraphs.append(current)
        for p in paragraphs:
            p.runs = self._trim(p.runs)
        return paragraphs

    @staticmethod
    def _trim(runs):
        out = []
        for text, style in runs:
            if out and out[-1][1] == style:
                out[-1] = (out[-1][0] + text, style)
            else:
                out.append((text, style))
        while out and not out[-1][0].strip() and len(out) > 1:
            out.pop()
        if out:
            out[-1] = (out[-1][0].rstrip(' ') or ' ', out[-1][1])
        return out

    def block_at(self, index, point, slop=1.5):
        best = None
        for block in self.blocks(index):
            r = fitz.Rect(block.rect)
            r.x0 -= slop
            r.x1 += slop
            r.y0 -= slop
            r.y1 += slop
            if r.contains(point):
                for line in block.lines:
                    lr = fitz.Rect(line.rect)
                    lr.x0 -= slop
                    lr.x1 += slop
                    lr.y0 -= slop
                    lr.y1 += slop
                    if lr.contains(point):
                        return block
                best = best or block
        return best

    def nearest_style(self, index, point):
        best, best_d = None, None
        for block in self.blocks(index):
            r = block.rect
            dx = max(r.x0 - point.x, 0, point.x - r.x1)
            dy = max(r.y0 - point.y, 0, point.y - r.y1)
            d = dx * dx + dy * dy
            if best_d is None or d < best_d:
                best, best_d = block, d
        return best.dominant if best is not None else None

    def auto_style(self, index, point):
        style = self.nearest_style(index, point)
        bg = self.background(index, fitz.Rect(point.x - 12, point.y - 8, point.x + 40, point.y + 8))
        luminance = (0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]) / 255
        if style is None:
            style = Style(font='Helvetica', size=12.0, color=(0, 0, 0))
            if luminance < 0.5:
                style = style.with_(color=(255, 255, 255))
            return style
        text_lum = (0.299 * style.color[0] + 0.587 * style.color[1] + 0.114 * style.color[2]) / 255
        if abs(luminance - text_lum) < 0.3:
            style = style.with_(color=(0, 0, 0) if luminance >= 0.5 else (255, 255, 255))
        return style

    def words(self, index):
        cached = self._words.get(index)
        if cached is not None:
            return cached
        page = self.doc[index]
        rot = page.rotation_matrix
        raw = page.get_text('words', flags=fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_MEDIABOX_CLIP)
        raw.sort(key=lambda w: (w[5], w[6], w[7]))
        out = [((fitz.Rect(w[:4]) * rot).normalize(), w[4], w[5], w[6]) for w in raw]
        self._words[index] = out
        return out

    def links(self, index):
        return [(self.to_view_rect(index, link['from']), link) for link in self.doc[index].get_links()]

    def search(self, index, needle):
        if not needle:
            return []
        return [self.to_view_rect(index, r) for r in self.doc[index].search_for(needle)]

    def form_fields(self, index):
        page = self.doc[index]
        out = []
        try:
            widgets = list(page.widgets() or [])
        except Exception:
            return out
        for w in widgets:
            kind = w.field_type
            try:
                choices = list(w.choice_values or [])
            except Exception:
                choices = []
            out.append({
                'xref': w.xref,
                'name': w.field_name,
                'type': kind,
                'rect': self.to_view_rect(index, w.rect),
                'value': w.field_value,
                'choices': choices,
                'multiline': bool(w.field_flags & 4096) if kind == fitz.PDF_WIDGET_TYPE_TEXT else False,
                'readonly': bool(w.field_flags & 1),
                'font_size': w.text_fontsize,
            })
        return out

    def set_field(self, index, xref, value):
        page = self.doc[index]
        for w in page.widgets() or []:
            if w.xref != xref:
                continue
            self.checkpoint()
            if w.field_type in (fitz.PDF_WIDGET_TYPE_CHECKBOX, fitz.PDF_WIDGET_TYPE_RADIOBUTTON):
                w.field_value = w.on_state() if value else 'Off'
            else:
                w.field_value = value
            w.update()
            self.touch(index)
            return True
        return False

    def annotations(self, index):
        out = []
        for annot in self.doc[index].annots() or []:
            info = annot.info
            out.append({
                'xref': annot.xref,
                'type': annot.type[1],
                'rect': self.to_view_rect(index, annot.rect),
                'content': info.get('content', ''),
                'author': info.get('title', ''),
            })
        return out

    def _annot(self, index, xref):
        page = self.doc[index]
        for annot in page.annots() or []:
            if annot.xref == xref:
                return page, annot
        return None, None

    def delete_annot(self, index, xref):
        page, annot = self._annot(index, xref)
        if annot is None:
            return False
        self.checkpoint()
        page.delete_annot(annot)
        self.touch(index)
        return True

    def set_annot_content(self, index, xref, text):
        page, annot = self._annot(index, xref)
        if annot is None:
            return False
        self.checkpoint()
        annot.set_info(content=text)
        annot.update()
        self.touch(index)
        return True

    def all_annotations(self):
        out = []
        for i in range(self.page_count()):
            for a in self.annotations(i):
                if a['type'] in ('Widget', 'Link', 'Popup'):
                    continue
                a['page'] = i
                out.append(a)
        return out

    def add_markup(self, index, kind, view_rects, color=(1, 0.9, 0)):
        page = self.doc[index]
        derot = page.derotation_matrix
        quads = []
        for r in view_rects:
            q = fitz.Rect(r).quad
            quads.append(fitz.Quad(q.ul * derot, q.ur * derot, q.ll * derot, q.lr * derot))
        if not quads:
            return False
        self.checkpoint()
        method = {'highlight': page.add_highlight_annot, 'underline': page.add_underline_annot,
                  'strike': page.add_strikeout_annot, 'squiggly': page.add_squiggly_annot}[kind]
        annot = method(quads=quads)
        annot.set_colors(stroke=color)
        annot.set_info(title='Better PDF')
        annot.update()
        self.touch(index)
        return True

    def add_ink(self, index, strokes, color=(0, 0, 0), width=2.0):
        page = self.doc[index]
        converted = [[tuple(self.to_page_point(index, p)) for p in stroke] for stroke in strokes if len(stroke) > 1]
        if not converted:
            return False
        self.checkpoint()
        annot = page.add_ink_annot(converted)
        annot.set_colors(stroke=color)
        annot.set_border(width=width)
        annot.set_info(title='Better PDF')
        annot.update()
        self.touch(index)
        return True

    def add_shape(self, index, kind, a, b, color=(0, 0, 0), width=2.0):
        page = self.doc[index]
        if kind in ('rect', 'ellipse'):
            rect = self.to_page_rect(index, fitz.Rect(a, b))
            if rect.width < 1 or rect.height < 1:
                return False
            self.checkpoint()
            annot = page.add_rect_annot(rect) if kind == 'rect' else page.add_circle_annot(rect)
        else:
            self.checkpoint()
            annot = page.add_line_annot(self.to_page_point(index, a), self.to_page_point(index, b))
            if kind == 'arrow':
                annot.set_line_ends(fitz.PDF_ANNOT_LE_NONE, fitz.PDF_ANNOT_LE_CLOSED_ARROW)
        annot.set_colors(stroke=color)
        annot.set_border(width=width)
        annot.set_info(title='Better PDF')
        annot.update()
        self.touch(index)
        return True

    def add_note(self, index, point, text=''):
        page = self.doc[index]
        self.checkpoint()
        annot = page.add_text_annot(self.to_page_point(index, point), text, icon='Comment')
        annot.set_colors(stroke=(1, 0.8, 0))
        annot.set_info(title='Better PDF', content=text)
        annot.update()
        self.touch(index)
        return annot.xref

    def add_redaction(self, index, view_rect):
        page = self.doc[index]
        self.checkpoint()
        page.add_redact_annot(self.to_page_rect(index, view_rect), fill=(0, 0, 0))
        self.touch(index)

    def redaction_count(self):
        total = 0
        for page in self.doc:
            for annot in page.annots() or []:
                if annot.type[0] == fitz.PDF_ANNOT_REDACT:
                    total += 1
        return total

    def apply_redactions(self):
        self.checkpoint()
        count = 0
        for i, page in enumerate(self.doc):
            marked = [a for a in (page.annots() or []) if a.type[0] == fitz.PDF_ANNOT_REDACT]
            if marked:
                count += len(marked)
                page.apply_redactions()
                self.touch(i)
        return count

    def images(self, index):
        page = self.doc[index]
        out = []
        try:
            infos = page.get_image_info(xrefs=True)
        except Exception:
            return out
        for info in infos:
            if not info.get('xref'):
                continue
            if info.get('width', 2) <= 1 and info.get('height', 2) <= 1:
                continue
            rect = self.to_view_rect(index, info['bbox'])
            if rect.width < 4 or rect.height < 4:
                continue
            out.append({'xref': info['xref'], 'rect': rect})
        return out

    def image_pixmap(self, xref):
        pix = fitz.Pixmap(self.doc, xref)
        smask = self.doc.extract_image(xref).get('smask', 0)
        if pix.colorspace is not None and pix.colorspace.n > 3:
            pix = fitz.Pixmap(fitz.csRGB, pix)
        if smask:
            try:
                pix = fitz.Pixmap(pix, fitz.Pixmap(self.doc, smask))
            except Exception:
                pass
        return pix

    def move_image(self, index, xref, new_view_rect):
        page = self.doc[index]
        pix = self.image_pixmap(xref)
        self.checkpoint()
        page.delete_image(xref)
        page.insert_image(self.to_page_rect(index, new_view_rect), pixmap=pix, keep_proportion=False)
        self.touch(index)

    def delete_image(self, index, xref):
        self.checkpoint()
        self.doc[index].delete_image(xref)
        self.touch(index)

    def insert_image(self, index, view_rect, data: bytes):
        page = self.doc[index]
        self.checkpoint()
        page.insert_image(self.to_page_rect(index, view_rect), stream=data, keep_proportion=False)
        self.touch(index)

    def _remove_lines(self, index, lines):
        page = self.doc[index]
        for line in lines:
            r = fitz.Rect(line.rect)
            h = r.height
            band = fitz.Rect(r.x0 + 0.4, r.y0 + h * 0.3, r.x1 - 0.4, r.y1 - h * 0.3)
            if band.is_empty:
                band = r
            page.add_redact_annot(self.to_page_rect(index, band), fill=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE, text=fitz.PDF_REDACT_TEXT_REMOVE)
        decorated = [r for line in lines for r in line.decos]
        if decorated:
            for r in decorated:
                page.add_redact_annot(self.to_page_rect(index, fitz.Rect(r.x0 - 0.5, r.y0, r.x1 + 0.5, r.y1)), fill=False)
            page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED, text=fitz.PDF_REDACT_TEXT_NONE)

    def _write(self, index, paragraphs, x0, width, baseline, leading):
        page = self.doc[index]
        resolver = self.resolver
        pieces, _bottom = layout(paragraphs, resolver, x0, width, baseline, leading)
        for piece in pieces:
            p = self.to_page_point(index, (piece.x, piece.y))
            piece.x, piece.y = p.x, p.y
        rotation = page.rotation
        if rotation == 0:
            write_pieces(page, pieces, resolver)
            return
        for piece in pieces:
            if not piece.text.strip():
                continue
            name = resolver.register(page, piece.choice)
            color = tuple(c / 255.0 for c in piece.style.color)
            kwargs = dict(fontname=name, fontsize=piece.style.size, color=color, rotate=rotation % 360)
            if piece.style.bold and not piece.choice.real_bold:
                kwargs.update(render_mode=2, border_width=0.028, fill=color)
            page.insert_text(fitz.Point(piece.x, piece.y), piece.text, **kwargs)

    def _growth(self, block: TBlock, paragraphs, x0, baseline, width, leading):
        if not paragraphs:
            return 0.0
        _pieces, last = layout(paragraphs, self.resolver, x0, width, baseline, leading)
        new_height = last - baseline
        old_height = block.lines[-1].baseline - block.lines[0].baseline
        return max(0.0, new_height - old_height)

    def _flow_elements(self, index, block):
        page = self.doc[index]
        own = [fitz.Rect(line.rect) for line in block.lines]
        found = []
        for other in self.blocks(index):
            if other is block:
                continue
            for line in other.lines:
                found.append(fitz.Rect(line.rect))
        try:
            for d in self._content_drawings(page):
                r = fitz.Rect(d['rect'])
                if r.is_empty and r.width < 0.1 and r.height < 0.1:
                    continue
                found.append(r)
        except Exception:
            pass
        try:
            for info in page.get_image_info():
                if info.get('width', 2) <= 1 and info.get('height', 2) <= 1:
                    continue
                found.append(fitz.Rect(info['bbox']))
        except Exception:
            pass
        for annot in page.annots() or []:
            found.append(fitz.Rect(annot.rect))
        for link in page.get_links():
            found.append(fitz.Rect(link['from']))
        return found, own

    def _push_down(self, block: TBlock, shift: float):
        index = block.page
        page = self.doc[index]
        if page.rotation != 0 or shift <= 0.5:
            return False
        pr = fitz.Rect(page.rect)
        elements, own = self._flow_elements(index, block)
        old_bottom = block.rect.y1
        wide = block.rect.width >= 0.55 * pr.width
        xr0, xr1 = (pr.x0, pr.x1) if wide else (max(pr.x0, block.rect.x0 - 6), min(pr.x1, block.rect.x1 + 6))
        pool = []
        for r in elements:
            if r.x1 < xr0 or r.x0 > xr1:
                continue
            if r.width * r.height > 0.6 * pr.width * pr.height:
                continue
            if r.y0 <= block.rect.y0 and r.y1 >= old_bottom:
                continue
            if r.y0 >= old_bottom - 1.0:
                pool.append(r)
        if not pool:
            return False
        first_top = min(r.y0 for r in pool)
        y_cut = max(old_bottom, min((old_bottom + first_top) / 2.0, first_top - 0.5))
        footer_top = pr.y1 - max(45.0, 0.07 * pr.height)
        body = [r for r in pool if r.y0 < footer_top]
        foot = [r for r in pool if r.y0 >= footer_top]
        body_bottom = max((r.y1 for r in body), default=y_cut)
        if foot:
            limit = min(r.y0 for r in foot)
            margin = 6.0
        else:
            limit = pr.y1
            margin = min(24.0, max(0.0, pr.y1 - max(r.y1 for r in pool)))
        available = max(0.0, limit - margin - body_bottom)
        extra = max(0.0, shift - available)
        moves = []
        if foot:
            if body:
                c1 = body_bottom + margin / 2.0
                moves.append((fitz.Rect(xr0, y_cut, xr1, c1), shift))
                c2 = max(c1, limit - margin / 2.0)
            else:
                c2 = y_cut
            if extra > 0.01:
                moves.append((fitz.Rect(xr0, c2, xr1, pr.y1), extra))
        else:
            moves.append((fitz.Rect(xr0, y_cut, xr1, pr.y1), shift))
            extra = max(0.0, body_bottom + shift + margin - pr.y1)
        src = fitz.open()
        src.insert_pdf(self.doc, from_page=index, to_page=index, links=False, annots=False)
        region = fitz.Rect(xr0, y_cut, xr1, max(m[0].y1 for m in moves))
        links = [dict(l) for l in page.get_links() if fitz.Rect(l['from']).y0 >= y_cut - 0.01 and fitz.Rect(l['from']).x1 >= xr0 and fitz.Rect(l['from']).x0 <= xr1]
        annots = [a for a in (page.annots() or []) if fitz.Rect(a.rect).y0 >= y_cut - 0.01 and fitz.Rect(a.rect).x1 >= xr0 and fitz.Rect(a.rect).x0 <= xr1]
        widgets = [w for w in (page.widgets() or []) if fitz.Rect(w.rect).y0 >= y_cut - 0.01]
        shifts = lambda y: shift if y < moves[0][0].y1 else moves[-1][1]
        for l in links:
            self._shift_link(page, l, shifts(fitz.Rect(l['from']).y0))
        for a in annots:
            self._shift_annot(page, a, shifts(fitz.Rect(a.rect).y0))
        for w in widgets:
            try:
                r = fitz.Rect(w.rect)
                dy = shifts(r.y0)
                w.rect = fitz.Rect(r.x0, r.y0 + dy, r.x1, r.y1 + dy)
                w.update()
            except Exception:
                pass
        page.add_redact_annot(region, fill=False)
        page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_REMOVE, graphics=fitz.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED, text=fitz.PDF_REDACT_TEXT_REMOVE)
        resized = False
        if extra > 0.01:
            mb = fitz.Rect(page.mediabox)
            page.set_mediabox(fitz.Rect(mb.x0, mb.y0 - extra, mb.x1, mb.y1))
            try:
                self.doc.xref_set_key(page.xref, 'CropBox', 'null')
            except Exception:
                pass
            resized = True
        for clip, dy in moves:
            if clip.height <= 0.01:
                continue
            target = fitz.Rect(clip.x0, clip.y0 + dy, clip.x1, clip.y1 + dy)
            page.show_pdf_page(target, src, 0, keep_proportion=False, overlay=True, clip=clip)
        src.close()
        return resized

    @staticmethod
    def _shift_link(page, link, dy):
        try:
            r = fitz.Rect(link['from'])
            link['from'] = fitz.Rect(r.x0, r.y0 + dy, r.x1, r.y1 + dy)
            page.update_link(link)
        except Exception:
            pass

    @staticmethod
    def _shift_annot(page, annot, dy):
        try:
            kind = annot.type[0]
            r = fitz.Rect(annot.rect)
            if kind in (8, 9, 10, 11):
                verts = annot.vertices or []
                quads = [fitz.Quad(verts[i:i + 4]) for i in range(0, len(verts) - 3, 4)]
                moved = [fitz.Quad(q.ul + (0, dy), q.ur + (0, dy), q.ll + (0, dy), q.lr + (0, dy)) for q in quads]
                colors = annot.colors
                info = annot.info
                adder = {8: page.add_highlight_annot, 9: page.add_squiggly_annot, 10: page.add_underline_annot, 11: page.add_strikeout_annot}[kind]
                page.delete_annot(annot)
                created = adder(quads=moved)
                if colors.get('stroke'):
                    created.set_colors(stroke=colors['stroke'])
                created.set_info(info)
                created.update()
            elif kind == 15:
                strokes = annot.vertices or []
                colors = annot.colors
                border = annot.border
                moved = [[(p[0], p[1] + dy) for p in stroke] for stroke in strokes]
                page.delete_annot(annot)
                created = page.add_ink_annot(moved)
                created.set_colors(stroke=colors.get('stroke'))
                created.set_border(width=border.get('width', 1))
                created.update()
            elif kind == 3:
                verts = annot.vertices or []
                colors = annot.colors
                border = annot.border
                ends = annot.line_ends
                page.delete_annot(annot)
                created = page.add_line_annot(fitz.Point(verts[0][0], verts[0][1] + dy), fitz.Point(verts[1][0], verts[1][1] + dy))
                created.set_colors(stroke=colors.get('stroke'))
                created.set_border(width=border.get('width', 1))
                created.set_line_ends(*ends)
                created.update()
            else:
                annot.set_rect(fitz.Rect(r.x0, r.y0 + dy, r.x1, r.y1 + dy))
                annot.update()
        except Exception:
            pass

    def edit_block(self, block: TBlock, paragraphs, x0, baseline, width, leading):
        index = block.page
        self.checkpoint()
        resized = False
        shift = self._growth(block, paragraphs, x0, baseline, width, leading)
        if shift > 0.5:
            resized = bool(self._push_down(block, shift))
        self._remove_lines(index, block.lines)
        if paragraphs and any(r[0].strip() for p in paragraphs for r in p.runs):
            self._write(index, paragraphs, x0, width, baseline, leading)
        self.touch(index)
        return resized

    def delete_block(self, block: TBlock):
        self.checkpoint()
        self._remove_lines(block.page, block.lines)
        self.touch(block.page)

    def add_text(self, index, paragraphs, x0, baseline, width, leading):
        self.checkpoint()
        self._write(index, paragraphs, x0, width, baseline, leading)
        self.touch(index)

    def rotate_pages(self, indices, delta):
        self.checkpoint()
        for i in indices:
            page = self.doc[i]
            page.set_rotation((page.rotation + delta) % 360)
        self.touch_all()

    def delete_pages(self, indices):
        drop = set(indices)
        keep = [i for i in range(self.page_count()) if i not in drop]
        if not keep:
            raise PDFError('A document needs at least one page')
        self.checkpoint()
        self.doc.select(keep)
        self.touch_all()

    def reorder(self, order):
        self.checkpoint()
        self.doc.select(order)
        self.touch_all()

    def duplicate_pages(self, indices):
        wanted = set(indices)
        order = []
        for i in range(self.page_count()):
            order.append(i)
            if i in wanted:
                order.append(i)
        self.checkpoint()
        self.doc.select(order)
        self.touch_all()

    def insert_blank(self, after, like=None):
        width, height = 595, 842
        if like is not None and 0 <= like < self.page_count():
            r = self.doc[like].mediabox
            width, height = r.width, r.height
        self.checkpoint()
        self.doc.new_page(pno=after + 1, width=width, height=height)
        self.touch_all()
        return after + 1

    def extract(self, indices, path):
        out = fitz.open()
        for i in sorted(indices):
            out.insert_pdf(self.doc, from_page=i, to_page=i)
        out.save(str(path), garbage=3, deflate=True)
        out.close()

    def merge(self, source_bytes, at=None, password=''):
        other = fitz.open(stream=source_bytes, filetype='pdf')
        if other.needs_pass and not other.authenticate(password):
            other.close()
            raise PDFError('password')
        self.checkpoint()
        start = self.page_count() if at is None else at
        count = other.page_count
        self.doc.insert_pdf(other, start_at=start)
        other.close()
        self.touch_all()
        return start, count

    def crop(self, index, view_rect):
        page = self.doc[index]
        rect = self.to_page_rect(index, view_rect) & page.mediabox
        if rect.is_empty or rect.width < 10 or rect.height < 10:
            raise PDFError('The crop area is too small')
        self.checkpoint()
        page.set_cropbox(rect)
        self.touch_all()

    def reset_crop(self, index):
        page = self.doc[index]
        self.checkpoint()
        page.set_cropbox(page.mediabox)
        self.touch_all()

    def add_page_numbers(self, template='{n}', position='bottom-center', start=1, size=10, margin=28):
        self.checkpoint()
        count = self.page_count()
        resolver = self.resolver
        style = Style(font='Helvetica', size=float(size), color=(60, 60, 60))
        for i in range(count):
            width, height = self.view_size(i)
            text = template.replace('{n}', str(i + start)).replace('{total}', str(count + start - 1))
            tw = resolver.width(text, style)
            vert, horiz = position.split('-')
            y = height - margin + size * 0.3 if vert == 'bottom' else margin + size * 0.7
            x = {'left': margin, 'center': (width - tw) / 2, 'right': width - margin - tw}[horiz]
            self._write(i, [Paragraph(runs=[(text, style)])], x, tw + 4, y, size * 1.2)
            self.touch(i)

    def add_watermark(self, text, opacity=0.18, color=(0.5, 0.5, 0.5), angle=45):
        self.checkpoint()
        font = fitz.Font('hebo')
        unit = font.text_length(text, fontsize=1.0) or 1.0
        radians = math.radians(angle)
        for i, page in enumerate(self.doc):
            view = page.rect
            rotation = page.rotation
            derot = page.derotation_matrix
            linear = fitz.Matrix(derot.a, derot.b, derot.c, derot.d, 0, 0)
            diagonal = math.hypot(view.width, view.height)
            size = max(18.0, min(0.7 * diagonal / unit, 160.0))
            length = unit * size
            along = fitz.Point(math.cos(radians), -math.sin(radians)) * linear
            down = fitz.Point(math.sin(radians), math.cos(radians)) * linear
            center = fitz.Point(view.width / 2, view.height / 2) * derot
            start = fitz.Point(center.x - along.x * length / 2 + down.x * size * 0.3,
                               center.y - along.y * length / 2 + down.y * size * 0.3)
            phi = -math.degrees(math.atan2(along.y, along.x))
            page.set_rotation(0)
            shape = page.new_shape()
            shape.insert_text(start, text, fontname='hebo', fontsize=size, color=color, fill=color,
                              fill_opacity=opacity, stroke_opacity=opacity, morph=(start, fitz.Matrix(phi)))
            shape.commit()
            page.set_rotation(rotation)
            self.touch(i)

    def toc(self):
        try:
            return self.doc.get_toc(simple=True)
        except Exception:
            return []

    def set_toc(self, entries):
        self.checkpoint()
        self.doc.set_toc(entries)

    def add_bookmark(self, title, page_number):
        toc = self.toc()
        toc.append([1, title, page_number + 1])
        self.set_toc(toc)

    def metadata(self):
        return dict(self.doc.metadata or {})

    def set_metadata(self, **values):
        meta = self.metadata()
        meta.update(values)
        self.checkpoint()
        self.doc.set_metadata(meta)

    def ocr_available(self):
        try:
            return bool(fitz.get_tessdata())
        except Exception:
            return False

    def ocr(self, language='eng', progress=None):
        out = fitz.open()
        for i in range(self.page_count()):
            pix = self.doc[i].get_pixmap(dpi=300)
            ocr_page = fitz.open('pdf', pix.pdfocr_tobytes(language=language))
            out.insert_pdf(ocr_page)
            ocr_page.close()
            if progress is not None:
                progress(i + 1, self.page_count())
        self.checkpoint()
        self._swap(fitz.open('pdf', out.tobytes()))
        out.close()

    def optimize(self, path, dpi=130, quality=72):
        try:
            if hasattr(self.doc, 'rewrite_images'):
                self.doc.rewrite_images(dpi_threshold=dpi + 20, dpi_target=dpi, quality=quality)
        except Exception:
            pass
        data = self.doc.tobytes(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, clean=True)
        Path(path).write_bytes(data)
        return len(data)

    def export_images(self, folder, dpi=150, fmt='png'):
        folder = Path(folder)
        stem = self.path.stem if self.path else 'page'
        for i in range(self.page_count()):
            self.doc[i].get_pixmap(dpi=dpi, alpha=False).save(str(folder / f'{stem}-{i + 1:03d}.{fmt}'))
        return self.page_count()

    def export_text(self, path):
        parts = [self.doc[i].get_text('text', sort=True) for i in range(self.page_count())]
        Path(path).write_text('\n\f\n'.join(parts), encoding='utf-8')

    def export_docx(self, path):
        from docx import Document
        from docx.shared import Inches, Pt, RGBColor
        document = Document()
        for i in range(self.page_count()):
            if i:
                document.add_page_break()
            blocks = sorted(self.blocks(i), key=lambda b: (round(b.rect.y0 / 4), b.rect.x0))
            for block in blocks:
                for paragraph in self.paragraphs(block):
                    p = document.add_paragraph()
                    p.alignment = {'center': 1, 'right': 2, 'justify': 3}.get(paragraph.align, 0)
                    for text, style in paragraph.runs:
                        run = p.add_run(text)
                        run.bold = style.bold
                        run.italic = style.italic
                        run.font.size = Pt(max(6, min(style.size, 72)))
                        run.font.color.rgb = RGBColor(*style.color)
                        run.font.name = style.font.split('+')[-1].replace('-Bold', '').replace('-Italic', '').replace('MT', '')
            for info in self.images(i):
                try:
                    pix = self.image_pixmap(info['xref'])
                    if pix.alpha:
                        pix = fitz.Pixmap(pix, 0)
                    width = min(info['rect'].width / 72.0, 6.0)
                    document.add_picture(io.BytesIO(pix.tobytes('png')), width=Inches(max(0.3, width)))
                except Exception:
                    continue
        document.save(str(path))
