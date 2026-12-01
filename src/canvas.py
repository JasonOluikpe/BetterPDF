import math
import webbrowser
from typing import Optional

try:
    import pymupdf as fitz
except ImportError:
    import fitz

from PyQt5.QtCore import QEasingCurve, QEvent, QPoint, QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QGuiApplication, QImage, QKeySequence, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QAbstractScrollArea, QComboBox, QLineEdit, QPlainTextEdit

from src import animation as anim
from src.inline_editor import QtFonts, TextSession
from src.overlays import NotePopover, ObjectBox
from src.pdfdoc import PDFDocument, PDFError

GAP = 16
MARGIN = 28
MIN_ZOOM = 0.1
MAX_ZOOM = 6.0
CACHE_PAGES = 10
FULL_RENDER_PIXELS = 14_000_000
ACCENT = QColor('#0078D7')
MARKUP_TOOLS = {'highlight', 'underline', 'strike'}
SHAPE_TOOLS = {'rect', 'ellipse', 'line', 'arrow'}
TOOL_KEYS = {
    Qt.Key_V: 'select', Qt.Key_T: 'text', Qt.Key_H: 'highlight', Qt.Key_U: 'underline', Qt.Key_K: 'strike',
    Qt.Key_N: 'note', Qt.Key_D: 'draw', Qt.Key_R: 'rect', Qt.Key_O: 'ellipse', Qt.Key_L: 'line', Qt.Key_A: 'arrow',
    Qt.Key_S: 'sign', Qt.Key_I: 'image', Qt.Key_X: 'redact', Qt.Key_C: 'crop',
}
DEFAULT_COLORS = {
    'highlight': (1.0, 0.84, 0.04), 'underline': (0.9, 0.2, 0.2), 'strike': (0.9, 0.2, 0.2), 'note': (1.0, 0.8, 0.0),
    'draw': (0.0, 0.47, 0.84), 'shape': (0.9, 0.2, 0.2),
}


class _Entry:
    __slots__ = ('key', 'pixmap', 'clip', 'scale')

    def __init__(self, key, pixmap, clip, scale):
        self.key = key
        self.pixmap = pixmap
        self.clip = clip
        self.scale = scale


class PageCanvas(QAbstractScrollArea):
    pageChanged = pyqtSignal(int)
    zoomChanged = pyqtSignal(float)
    message = pyqtSignal(str, int)
    modified = pyqtSignal()
    toolChanged = pyqtSignal(str)
    structureChanged = pyqtSignal()
    needSignature = pyqtSignal()
    needImage = pyqtSignal(int, object)
    selectionChanged = pyqtSignal(bool)
    focused = pyqtSignal()
    editingChanged = pyqtSignal(bool)

    def __init__(self, doc: PDFDocument, parent=None):
        super().__init__(parent)
        self.setObjectName('PageCanvas')
        self.doc = doc
        self.zoom = 1.0
        self.fit_mode = 'width'
        self.tool = 'select'
        self.dark = False
        self.current_page = 0
        self.qt_fonts = QtFonts(doc)
        self.tool_colors = dict(DEFAULT_COLORS)
        self.stroke_width = 2.0
        self.signature_png: Optional[bytes] = None
        self._tops = []
        self._sizes = []
        self._content_w = 0
        self._content_h = 0
        self._cache = {}
        self._fast = False
        self._fast_timer = QTimer(self)
        self._fast_timer.setSingleShot(True)
        self._fast_timer.setInterval(120)
        self._fast_timer.timeout.connect(self._end_fast)
        self._hover = None
        self._press = None
        self._pan = None
        self._space = False
        self._selection = None
        self._selection_text = ''
        self._selection_rects = []
        self._search_text = ''
        self._search_cache = {}
        self._search_current = None
        self._selected_annot = None
        self._stroke = None
        self._drag_rect = None
        self._crop = None
        self._session: Optional[TextSession] = None
        self._box: Optional[ObjectBox] = None
        self._box_info = None
        self._note: Optional[NotePopover] = None
        self._note_target = None
        self._field_widget = None
        self._field_target = None
        self._form_cache = {}
        self._pending_signature = None
        self._flash = None
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFrameShape(QAbstractScrollArea.NoFrame)
        self.viewport().setAutoFillBackground(False)
        self.verticalScrollBar().setSingleStep(48)
        self.horizontalScrollBar().setSingleStep(48)
        self.grabGesture(Qt.PinchGesture)
        self.reload()

    def reload(self):
        self.commit_overlays()
        self.qt_fonts = QtFonts(self.doc)
        self._cache.clear()
        self._search_cache.clear()
        self._form_cache.clear()
        self._selection = None
        self._selection_rects = []
        self._selected_annot = None
        self._relayout()
        self.viewport().update()

    def doc_changed(self, page=None):
        if page is None:
            self._cache.clear()
        else:
            self._cache.pop(page, None)
        self._search_cache.clear()
        self._form_cache.clear()
        self.viewport().update()
        self.modified.emit()

    def structure_changed(self):
        self.commit_overlays()
        self._cache.clear()
        self._search_cache.clear()
        self._form_cache.clear()
        self._selection = None
        self._selection_rects = []
        self._selected_annot = None
        self.current_page = min(self.current_page, max(0, self.doc.page_count() - 1))
        self._relayout()
        self.viewport().update()
        self.structureChanged.emit()
        self.modified.emit()

    def _relayout(self):
        count = self.doc.page_count()
        if self.fit_mode:
            self._apply_fit(emit=False)
        self._tops, self._sizes = [], []
        y = GAP
        width = 0
        for i in range(count):
            w, h = self.doc.view_size(i)
            pw, ph = w * self.zoom, h * self.zoom
            self._tops.append(y)
            self._sizes.append((pw, ph))
            y += ph + GAP
            width = max(width, pw)
        self._content_w = int(width + 2 * MARGIN)
        self._content_h = int(y)
        self._update_bars()

    def _update_bars(self):
        view = self.viewport().size()
        hbar, vbar = self.horizontalScrollBar(), self.verticalScrollBar()
        hbar.setRange(0, max(0, self._content_w - view.width()))
        hbar.setPageStep(view.width())
        vbar.setRange(0, max(0, self._content_h - view.height()))
        vbar.setPageStep(int(view.height() * 0.9))

    def _apply_fit(self, emit=True):
        count = self.doc.page_count()
        if not count:
            return
        view = self.viewport().size()
        widest = max(self.doc.view_size(i)[0] for i in range(count))
        zoom = (view.width() - 2 * MARGIN) / widest
        if self.fit_mode == 'page':
            index = min(self.current_page, count - 1)
            _w, h = self.doc.view_size(index)
            zoom = min(zoom, (view.height() - 2 * GAP) / h)
        zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        if abs(zoom - self.zoom) > 1e-4:
            self.zoom = zoom
            if emit:
                self.zoomChanged.emit(zoom)

    def page_origin(self, i):
        w, _h = self._sizes[i]
        x = (max(self._content_w, self.viewport().width()) - w) / 2 - self.horizontalScrollBar().value()
        y = self._tops[i] - self.verticalScrollBar().value()
        return QPointF(x, y)

    def pts_to_viewport(self, page, rect) -> QRect:
        o = self.page_origin(page)
        z = self.zoom
        r = QRectF(rect)
        return QRect(int(round(o.x() + r.x() * z)), int(round(o.y() + r.y() * z)), max(1, int(round(r.width() * z))), max(1, int(round(r.height() * z))))

    def viewport_to_pts(self, page, pos) -> QPointF:
        o = self.page_origin(page)
        return QPointF((pos.x() - o.x()) / self.zoom, (pos.y() - o.y()) / self.zoom)

    def page_at(self, pos, loose=False):
        y = pos.y() + self.verticalScrollBar().value()
        for i, top in enumerate(self._tops):
            if top - GAP / 2 <= y <= top + self._sizes[i][1] + GAP / 2:
                if loose:
                    return i
                o = self.page_origin(i)
                if o.x() <= pos.x() <= o.x() + self._sizes[i][0] and top <= y <= top + self._sizes[i][1]:
                    return i
        return None

    def visible_pages(self):
        if not self._tops:
            return []
        top = self.verticalScrollBar().value()
        bottom = top + self.viewport().height()
        out = []
        for i, t in enumerate(self._tops):
            if t + self._sizes[i][1] >= top and t <= bottom:
                out.append(i)
            elif t > bottom:
                break
        return out

    def _centered_page(self):
        if not self._tops:
            return 0
        center = self.verticalScrollBar().value() + self.viewport().height() * 0.4
        best = 0
        for i, t in enumerate(self._tops):
            if t <= center:
                best = i
            else:
                break
        return best

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fit_mode:
            old = self.zoom
            self._relayout()
            if abs(old - self.zoom) > 1e-4:
                self._cache.clear()
                self.zoomChanged.emit(self.zoom)
        else:
            self._update_bars()
        self._reposition_overlays()

    def scrollContentsBy(self, dx, dy):
        self.viewport().update()
        self._reposition_overlays()
        page = self._centered_page()
        if page != self.current_page:
            self.current_page = page
            self.pageChanged.emit(page)

    def _reposition_overlays(self):
        for widget in (self._session, self._box, self._note):
            if widget is not None:
                widget.reposition()
        if self._field_widget is not None:
            self._place_field_widget()

    def set_zoom(self, zoom, anchor: Optional[QPoint] = None, fit=None):
        zoom = max(MIN_ZOOM, min(MAX_ZOOM, zoom))
        self.fit_mode = fit
        if abs(zoom - self.zoom) < 1e-4 and fit is None:
            return
        self.commit_overlays()
        view = self.viewport()
        anchor = anchor or QPoint(view.width() // 2, view.height() // 2)
        page = self.page_at(anchor, loose=True)
        if page is None:
            page = self.current_page
        pts = self.viewport_to_pts(page, anchor) if self._tops else QPointF(0, 0)
        self.zoom = zoom
        self._relayout()
        o = self.page_origin(page)
        hbar, vbar = self.horizontalScrollBar(), self.verticalScrollBar()
        hbar.setValue(int(hbar.value() + (o.x() + pts.x() * zoom - anchor.x())))
        vbar.setValue(int(vbar.value() + (o.y() + pts.y() * zoom - anchor.y())))
        self._fast = True
        self._fast_timer.start()
        self.viewport().update()
        self.zoomChanged.emit(self.zoom)

    def zoom_by(self, factor, anchor=None):
        self.set_zoom(self.zoom * factor, anchor)

    def _fit(self, mode):
        self.commit_overlays()
        self.fit_mode = mode
        self._relayout()
        self._cache.clear()
        self.viewport().update()
        self.zoomChanged.emit(self.zoom)
        self.go_to(self.current_page, animate=False)

    def fit_width(self):
        self._fit('width')

    def fit_page(self):
        self._fit('page')

    def actual_size(self):
        self.set_zoom(1.0)

    def _end_fast(self):
        self._fast = False
        self.viewport().update()

    def go_to(self, page, y_pts=None, animate=True):
        if not self._tops:
            return
        page = max(0, min(page, len(self._tops) - 1))
        target = self._tops[page] - GAP + (y_pts * self.zoom if y_pts else 0)
        bar = self.verticalScrollBar()
        target = max(0, min(int(target), bar.maximum()))
        if not animate or anim.ms(150) <= 0:
            bar.setValue(target)
        else:
            anim.animate(self, float(bar.value()), float(target), 160, lambda v: bar.setValue(int(v)))
        if page != self.current_page:
            self.current_page = page
            self.pageChanged.emit(page)

    def go_to_rect(self, page, rect):
        top = self._tops[page] + rect.y0 * self.zoom
        bar = self.verticalScrollBar()
        if top < bar.value() + 40 or top > bar.value() + self.viewport().height() - 80:
            bar.setValue(max(0, int(top - self.viewport().height() * 0.3)))
        hbar = self.horizontalScrollBar()
        px = self.page_origin(page).x() + rect.x0 * self.zoom
        if px < 20 or px > self.viewport().width() - 40:
            hbar.setValue(int(hbar.value() + px - self.viewport().width() * 0.3))
        self.current_page = self._centered_page()
        self.pageChanged.emit(self.current_page)

    def set_tool(self, tool):
        if tool == self.tool:
            return
        self.commit_overlays()
        self._crop = None
        self._stroke = None
        self._drag_rect = None
        if tool not in MARKUP_TOOLS and tool != 'select':
            self.clear_selection()
        self.tool = tool
        self._update_cursor(self.viewport().mapFromGlobal(QCursor.pos()))
        self.toolChanged.emit(tool)
        self.viewport().update()

    def set_dark(self, dark):
        self.dark = dark
        self._cache.clear()
        self.viewport().update()

    def tool_color(self, tool=None):
        key = tool or self.tool
        if key in SHAPE_TOOLS:
            key = 'shape'
        return self.tool_colors.get(key, (0, 0, 0))

    def set_tool_color(self, tool, color: QColor):
        key = 'shape' if tool in SHAPE_TOOLS else tool
        self.tool_colors[key] = (color.redF(), color.greenF(), color.blueF())
        self.viewport().update()

    def _render_entry(self, i, visible_pts):
        dpr = self.viewport().devicePixelRatioF()
        scale = self.zoom * dpr
        w, h = self.doc.view_size(i)
        clip = None
        if w * h * scale * scale > FULL_RENDER_PIXELS:
            pad_y = self.viewport().height() / self.zoom * 0.6
            clip = fitz.Rect(max(0, visible_pts.x0 - 120), max(0, visible_pts.y0 - pad_y), min(w, visible_pts.x1 + 120), min(h, visible_pts.y1 + pad_y))
            if clip.is_empty:
                clip = fitz.Rect(0, 0, min(w, 100), min(h, 100))
        pix = self.doc.pixmap(i, scale, clip)
        image = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888 if pix.n == 3 else QImage.Format_RGBA8888).copy()
        if self.dark:
            image.invertPixels(QImage.InvertRgb)
        pixmap = QPixmap.fromImage(image)
        pixmap.setDevicePixelRatio(dpr)
        origin = clip if clip is not None else fitz.Rect(0, 0, w, h)
        return _Entry((self.doc.key(i), round(scale, 4), self.dark), pixmap, origin, scale)

    def _visible_pts(self, i):
        o = self.page_origin(i)
        view = self.viewport().rect()
        z = self.zoom
        x0 = max(0.0, (view.left() - o.x()) / z)
        y0 = max(0.0, (view.top() - o.y()) / z)
        return fitz.Rect(x0, y0, max(x0 + 1, (view.right() - o.x()) / z), max(y0 + 1, (view.bottom() - o.y()) / z))

    def _entry_for(self, i):
        dpr = self.viewport().devicePixelRatioF()
        key = (self.doc.key(i), round(self.zoom * dpr, 4), self.dark)
        entry = self._cache.get(i)
        vis = self._visible_pts(i)
        w, h = self.doc.view_size(i)
        if entry is not None and entry.key == key:
            full = entry.clip.width >= w - 1 and entry.clip.height >= h - 1
            if full or entry.clip.contains(fitz.Rect(vis.x0, vis.y0, min(vis.x1, w), min(vis.y1, h))):
                return entry, True
        if self._fast and entry is not None:
            return entry, False
        try:
            fresh = self._render_entry(i, vis)
        except Exception:
            return entry, False
        self._cache[i] = fresh
        if len(self._cache) > CACHE_PAGES:
            far = sorted(self._cache, key=lambda p: abs(p - self.current_page), reverse=True)
            for p in far[:len(self._cache) - CACHE_PAGES]:
                self._cache.pop(p, None)
        return fresh, True

    def paintEvent(self, event):
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.Antialiasing)
        painter.fillRect(event.rect(), QColor('#1A1A1A'))
        if not self._tops:
            return
        for i in self.visible_pages():
            self._paint_page(painter, i)
        self._paint_overlays(painter)

    def _paint_page(self, painter, i):
        o = self.page_origin(i)
        w, h = self._sizes[i]
        rect = QRectF(o.x(), o.y(), w, h)
        painter.setPen(Qt.NoPen)
        for k in range(5):
            spread = 7.0 * (1 - k / 4)
            painter.setBrush(QColor(0, 0, 0, 22))
            painter.drawRoundedRect(rect.adjusted(-spread, -spread, spread, spread).translated(0, 3), 3 + spread, 3 + spread)
        painter.setBrush(QColor('#202020' if self.dark else '#FFFFFF'))
        painter.drawRect(rect)
        entry, exact = self._entry_for(i)
        if entry is None:
            return
        painter.save()
        painter.setClipRect(rect)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        if exact:
            target = QRectF(o.x() + entry.clip.x0 * self.zoom, o.y() + entry.clip.y0 * self.zoom, entry.clip.width * self.zoom, entry.clip.height * self.zoom)
        else:
            ratio = self.zoom / (entry.scale / self.viewport().devicePixelRatioF())
            dpr = entry.pixmap.devicePixelRatio()
            target = QRectF(o.x() + entry.clip.x0 * self.zoom, o.y() + entry.clip.y0 * self.zoom, entry.pixmap.width() / dpr * ratio, entry.pixmap.height() / dpr * ratio)
        painter.drawPixmap(target, entry.pixmap, QRectF(0, 0, entry.pixmap.width(), entry.pixmap.height()))
        painter.restore()

    def _pts_rect(self, page, r) -> QRectF:
        o = self.page_origin(page)
        z = self.zoom
        return QRectF(o.x() + r.x0 * z, o.y() + r.y0 * z, (r.x1 - r.x0) * z, (r.y1 - r.y0) * z)

    def _paint_overlays(self, painter):
        visible = self.visible_pages()
        painter.setRenderHint(QPainter.Antialiasing)
        for i in visible:
            if self.tool == 'select':
                for f in self._fields(i):
                    painter.setPen(QPen(QColor(0, 120, 215, 130), 1))
                    painter.setBrush(QColor(0, 120, 215, 38))
                    painter.drawRoundedRect(self._pts_rect(i, f['rect']), 2, 2)
            if self._search_text:
                for idx, r in enumerate(self._matches(i)):
                    current = self._search_current == (i, idx)
                    painter.setPen(QPen(QColor('#FF8C00'), 1.5) if current else Qt.NoPen)
                    painter.setBrush(QColor(255, 140, 0, 110) if current else QColor(255, 214, 10, 100))
                    painter.drawRoundedRect(self._pts_rect(i, r).adjusted(-1, -1, 1, 1), 2, 2)
        if self._selection_rects:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(0, 120, 215, 85))
            for page, r in self._selection_rects:
                if page in visible:
                    painter.drawRect(self._pts_rect(page, r))
        hov = self._hover
        if hov is not None and self._session is None and self._box is None and self._press is None:
            kind, page, payload = hov
            if page in visible:
                r = payload.rect if kind == 'block' else payload['rect']
                painter.setPen(QPen(QColor(0, 120, 215, 190), 1.2))
                painter.setBrush(QColor(0, 120, 215, 22))
                painter.drawRoundedRect(self._pts_rect(page, r).adjusted(-2, -2, 2, 2), 3, 3)
        if self._selected_annot is not None:
            page, xref = self._selected_annot
            if page in visible:
                for a in self.doc.annotations(page):
                    if a['xref'] == xref:
                        painter.setPen(QPen(ACCENT, 1.5, Qt.DashLine))
                        painter.setBrush(Qt.NoBrush)
                        painter.drawRect(self._pts_rect(page, a['rect']).adjusted(-3, -3, 3, 3))
        if self._stroke is not None:
            page, points = self._stroke
            pen = QPen(QColor.fromRgbF(*self.tool_color('draw')), self.stroke_width * self.zoom)
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            o = self.page_origin(page)
            path = QPainterPath()
            path.moveTo(o.x() + points[0].x * self.zoom, o.y() + points[0].y * self.zoom)
            for p in points[1:]:
                path.lineTo(o.x() + p.x * self.zoom, o.y() + p.y * self.zoom)
            painter.drawPath(path)
        if self._drag_rect is not None:
            self._paint_drag(painter)
        if self._crop is not None:
            page, rect = self._crop
            if page in visible:
                o = self.page_origin(page)
                w, h = self._sizes[page]
                box = self._pts_rect(page, rect)
                shade = QPainterPath()
                shade.addRect(QRectF(o.x(), o.y(), w, h))
                hole = QPainterPath()
                hole.addRect(box)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(0, 0, 0, 150))
                painter.drawPath(shade.subtracted(hole))
                painter.setPen(QPen(ACCENT, 1.5))
                painter.setBrush(Qt.NoBrush)
                painter.drawRect(box)
        if self._flash is not None:
            page, rect, alpha = self._flash
            if page in visible:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(0, 120, 215, int(90 * alpha)))
                painter.drawRoundedRect(self._pts_rect(page, rect).adjusted(-3, -3, 3, 3), 4, 4)

    def _paint_drag(self, painter):
        page, a, b = self._drag_rect
        tool = self.tool
        o = self.page_origin(page)
        z = self.zoom
        pa = QPointF(o.x() + a.x * z, o.y() + a.y * z)
        pb = QPointF(o.x() + b.x * z, o.y() + b.y * z)
        if tool in SHAPE_TOOLS:
            painter.setPen(QPen(QColor.fromRgbF(*self.tool_color(tool)), self.stroke_width * z))
            painter.setBrush(Qt.NoBrush)
            r = QRectF(pa, pb).normalized()
            if tool == 'rect':
                painter.drawRect(r)
            elif tool == 'ellipse':
                painter.drawEllipse(r)
            else:
                painter.drawLine(pa, pb)
            return
        r = QRectF(pa, pb).normalized()
        if tool == 'redact':
            painter.setPen(QPen(QColor('#E5534B'), 1.5, Qt.DashLine))
            painter.setBrush(QColor(0, 0, 0, 110))
        elif tool == 'text':
            painter.setPen(QPen(ACCENT, 1.2, Qt.DashLine))
            painter.setBrush(QColor(0, 120, 215, 25))
        else:
            painter.setPen(QPen(ACCENT, 1.5))
            painter.setBrush(QColor(0, 120, 215, 30))
        painter.drawRect(r)

    def _fields(self, i):
        cached = self._form_cache.get(i)
        if cached is None or cached[0] != self.doc.key(i):
            try:
                fields = self.doc.form_fields(i)
            except Exception:
                fields = []
            cached = (self.doc.key(i), fields)
            self._form_cache[i] = cached
        return cached[1]

    def _matches(self, i):
        entry = self._search_cache.get(i)
        if entry is None or entry[0] != self.doc.key(i):
            entry = (self.doc.key(i), self.doc.search(i, self._search_text))
            self._search_cache[i] = entry
        return entry[1]

    def set_search(self, text):
        self._search_text = text
        self._search_cache.clear()
        self._search_current = None
        self.viewport().update()

    def find(self, text, forward=True):
        if text != self._search_text:
            self.set_search(text)
        if not text:
            return False
        count = self.doc.page_count()
        if self._search_current is None:
            page, idx = self.current_page, (-1 if forward else None)
        else:
            page, idx = self._search_current
        for _step in range(count + 1):
            matches = self._matches(page)
            if matches:
                if forward:
                    start = (idx + 1) if idx is not None else 0
                    if start < len(matches):
                        return self._select_match(page, start)
                else:
                    start = (idx - 1) if idx is not None else len(matches) - 1
                    if start >= 0:
                        return self._select_match(page, start)
            page = (page + (1 if forward else -1)) % count
            idx = -1 if forward else None
        self._search_current = None
        self.viewport().update()
        return False

    def _select_match(self, page, idx):
        self._search_current = (page, idx)
        self.go_to_rect(page, self._matches(page)[idx])
        self.viewport().update()
        return True

    def match_total(self):
        return sum(len(self._matches(i)) for i in range(self.doc.page_count()))

    def clear_search(self):
        self.set_search('')

    def hit(self, pos):
        page = self.page_at(pos)
        if page is None:
            return None, None
        pts = self.viewport_to_pts(page, pos)
        return page, fitz.Point(pts.x(), pts.y())

    def _annot_at(self, page, pt):
        best = None
        for a in self.doc.annotations(page):
            if a['type'] in ('Widget', 'Link', 'Popup', 'Redact'):
                continue
            r = fitz.Rect(a['rect'])
            r.x0 -= 3
            r.y0 -= 3
            r.x1 += 3
            r.y1 += 3
            if r.contains(pt):
                if a['type'] in ('Highlight', 'Underline', 'StrikeOut', 'Squiggly') and self.doc.block_at(page, pt) is not None:
                    best = best or a
                    continue
                return a
        return best

    def _image_at(self, page, pt):
        for info in reversed(self.doc.images(page)):
            if info['rect'].contains(pt):
                return info
        return None

    def _field_at(self, page, pt):
        for f in self._fields(page):
            if f['rect'].contains(pt):
                return f
        return None

    def _link_at(self, page, pt):
        for rect, link in self.doc.links(page):
            if rect.contains(pt):
                return link
        return None

    def _nearest_word(self, page, pt):
        words = self.doc.words(page)
        if not words:
            return None
        best, best_d = None, None
        for idx, (rect, _t, _b, _l) in enumerate(words):
            if rect.contains(pt):
                return idx
            dx = max(rect.x0 - pt.x, 0, pt.x - rect.x1)
            dy = max(rect.y0 - pt.y, 0, pt.y - rect.y1)
            d = dy * dy * 6 + dx * dx
            if best_d is None or d < best_d:
                best, best_d = idx, d
        return best

    def _line_rects(self, page, i0, i1):
        words = self.doc.words(page)
        rects, text = [], []
        last, row = None, None
        for idx in range(i0, i1 + 1):
            rect, word, block, line = words[idx]
            if (block, line) == last and row is not None:
                row.x1 = max(row.x1, rect.x1)
                row.y0 = min(row.y0, rect.y0)
                row.y1 = max(row.y1, rect.y1)
                text.append(' ')
            else:
                if row is not None:
                    rects.append(row)
                    text.append('\n')
                row = fitz.Rect(rect)
            text.append(word)
            last = (block, line)
        if row is not None:
            rects.append(row)
        return rects, ''.join(text)

    def _set_selection(self, page, a, b):
        words = self.doc.words(page)
        if a is None or b is None or not words:
            self.clear_selection()
            return
        i0, i1 = sorted((a, b))
        self._selection = (page, i0, i1)
        rects, text = self._line_rects(page, i0, i1)
        self._selection_rects = [(page, r) for r in rects]
        self._selection_text = text
        self.selectionChanged.emit(True)
        self.viewport().update()

    def clear_selection(self):
        if self._selection is not None or self._selection_rects:
            self._selection = None
            self._selection_rects = []
            self._selection_text = ''
            self.selectionChanged.emit(False)
            self.viewport().update()

    def has_selection(self):
        return bool(self._selection_rects)

    def selected_text(self):
        return self._selection_text

    def select_all_text(self):
        words = self.doc.words(self.current_page)
        if words:
            self._set_selection(self.current_page, 0, len(words) - 1)

    def copy_selection(self):
        if self._selection_text:
            QGuiApplication.clipboard().setText(self._selection_text)
            self.message.emit('Copied', 1500)
            return True
        return False

    def apply_markup(self, kind):
        if self._selection is None:
            return False
        page, i0, i1 = self._selection
        rects, _text = self._line_rects(page, i0, i1)
        ok = self.doc.add_markup(page, kind, rects, self.tool_color(kind))
        self.clear_selection()
        if ok:
            self.doc_changed(page)
        return ok

    def commit_overlays(self):
        if self._session is not None:
            self._session.commit()
        if self._box is not None:
            self._box_commit(self._box.rect_pts)
        if self._note is not None:
            self._note_commit(self._note.edit.toPlainText())
        if self._field_widget is not None:
            self._field_commit()

    def has_overlay(self):
        return any(w is not None for w in (self._session, self._box, self._note, self._field_widget))

    def begin_text_edit(self, page, block=None, point=None, width=None, click=None):
        self.commit_overlays()
        self.clear_selection()
        self._hover = None
        if block is not None and not block.editable:
            self.message.emit('This text is rotated and cannot be edited in place', 3000)
            return
        session = TextSession(self, page, block, point, width, click)
        session.done.connect(lambda result, s=session: self._session_done(s, result))
        self._session = session
        self.editingChanged.emit(True)
        self.message.emit('Editing text: Esc or click away to finish', 0)

    def _session_done(self, session, result):
        if self._session is session:
            self._session = None
        session.deleteLater()
        self.setFocus()
        self.editingChanged.emit(False)
        self.message.emit('', 0)
        if result is None:
            self.viewport().update()
            return
        try:
            kind = result[0]
            if kind == 'delete':
                self.doc.delete_block(result[1])
                page = result[1].page
            elif kind == 'edit':
                _k, block, paragraphs, x0, baseline, width, leading = result
                resized = self.doc.edit_block(block, paragraphs, x0, baseline, width, leading)
                page = block.page
                if resized:
                    self.structure_changed()
                    return
            else:
                _k, page, paragraphs, x0, baseline, width, leading = result
                self.doc.add_text(page, paragraphs, x0, baseline, width, leading)
        except Exception as error:
            self.message.emit(f'Could not apply the change: {error}', 5000)
            return
        self.doc_changed(page)

    def _open_image_box(self, page, info):
        self.commit_overlays()
        self.clear_selection()
        pix = self.doc.image_pixmap(info['xref'])
        image = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGBA8888 if pix.alpha else QImage.Format_RGB888).copy()
        r = info['rect']
        box = ObjectBox(self, page, QRectF(r.x0, r.y0, r.width, r.height), QPixmap.fromImage(image))
        self._attach_box(box, ('existing', page, info))

    def place_png(self, page, point: QPointF, data: bytes, width_pts=150.0):
        image = QImage.fromData(data)
        if image.isNull():
            self.message.emit('Could not read that image', 3000)
            return
        ratio = image.height() / max(1, image.width())
        view_w, view_h = self.doc.view_size(page)
        width = min(width_pts, view_w - 20)
        height = width * ratio
        x = max(4, min(point.x() - width / 2, view_w - width - 4))
        y = max(4, min(point.y() - height / 2, view_h - height - 4))
        self._attach_box(ObjectBox(self, page, QRectF(x, y, width, height), QPixmap.fromImage(image)), ('new', page, data))

    def place_image_file(self, page, point: QPointF, path):
        try:
            with open(path, 'rb') as handle:
                data = handle.read()
        except OSError as error:
            self.message.emit(str(error), 3000)
            return
        image = QImage.fromData(data)
        if image.isNull():
            self.message.emit('That file is not an image Better PDF can read', 3000)
            return
        view_w, _h = self.doc.view_size(page)
        self.place_png(page, point, data, min(image.width() * 0.75, view_w * 0.5))

    def _attach_box(self, box, info):
        self._box = box
        self._box_info = info
        box.committed.connect(self._box_commit)
        box.cancelled.connect(self._box_clear)
        box.deleted.connect(self._box_delete)
        self.editingChanged.emit(True)
        self.message.emit('Enter to place, Esc to cancel, Delete to remove', 0)

    def _box_clear(self):
        box = self._box
        self._box = None
        self._box_info = None
        if box is not None:
            box.hide()
            box.deleteLater()
        self.setFocus()
        self.editingChanged.emit(False)
        self.message.emit('', 0)

    def _box_commit(self, rect):
        box, info = self._box, self._box_info
        if box is None:
            return
        page = info[1]
        view_rect = fitz.Rect(rect.left(), rect.top(), rect.right(), rect.bottom())
        changed = info[0] == 'new' or box.changed()
        try:
            if info[0] == 'new':
                self.doc.insert_image(page, view_rect, info[2])
            elif box.changed():
                self.doc.move_image(page, info[2]['xref'], view_rect)
        except Exception as error:
            self.message.emit(f'Could not place the image: {error}', 4000)
            self._box_clear()
            return
        self._box_clear()
        if changed:
            self.doc_changed(page)

    def _box_delete(self):
        info = self._box_info
        if info is None:
            return
        if info[0] == 'existing':
            try:
                self.doc.delete_image(info[1], info[2]['xref'])
            except Exception as error:
                self.message.emit(str(error), 3000)
                return
            page = info[1]
            self._box_clear()
            self.doc_changed(page)
        else:
            self._box_clear()

    def open_note(self, page, xref, point, text):
        self.commit_overlays()
        popover = NotePopover(self, page, QPointF(point.x, point.y), text)
        self._note = popover
        self._note_target = (page, xref)
        popover.committed.connect(self._note_commit)
        popover.deleted.connect(self._note_delete)

    def _note_clear(self):
        note = self._note
        self._note = None
        if note is not None:
            note.hide()
            note.deleteLater()
        self.setFocus()

    def _note_commit(self, text):
        if self._note is None:
            return
        page, xref = self._note_target
        self._note_clear()
        for a in self.doc.annotations(page):
            if a['xref'] == xref:
                if a['content'] != text:
                    self.doc.set_annot_content(page, xref, text)
                    self.doc_changed(page)
                return

    def _note_delete(self):
        if self._note is None:
            return
        page, xref = self._note_target
        self._note_clear()
        self.doc.delete_annot(page, xref)
        self._selected_annot = None
        self.doc_changed(page)

    def _open_field(self, page, field):
        self.commit_overlays()
        kind = field['type']
        parent = self.viewport()
        if kind in (fitz.PDF_WIDGET_TYPE_COMBOBOX, fitz.PDF_WIDGET_TYPE_LISTBOX):
            widget = QComboBox(parent)
            widget.addItems(field['choices'])
            widget.setCurrentText(str(field['value'] or ''))
            widget.activated.connect(lambda _i: self._field_commit())
        elif field['multiline']:
            widget = QPlainTextEdit(parent)
            widget.setPlainText(str(field['value'] or ''))
        else:
            widget = QLineEdit(parent)
            widget.setText(str(field['value'] or ''))
            widget.returnPressed.connect(self._field_commit)
        widget.setStyleSheet('background: #FFFFFF; color: #111111; border: 1.5px solid #0078D7; selection-background-color: #0078D7; selection-color: white;')
        widget.installEventFilter(self)
        self._field_widget = widget
        self._field_target = (page, field)
        self._place_field_widget()
        widget.show()
        widget.raise_()
        widget.setFocus()
        if isinstance(widget, QLineEdit):
            widget.selectAll()
        self.editingChanged.emit(True)

    def _place_field_widget(self):
        page, field = self._field_target
        r = field['rect']
        widget = self._field_widget
        widget.setGeometry(self.pts_to_viewport(page, QRectF(r.x0, r.y0, r.width, r.height)))
        font = widget.font()
        size = field['font_size'] if field['font_size'] and field['font_size'] > 0 else min(12.0, r.height * 0.7)
        font.setPixelSize(max(8, int(size * self.zoom)))
        widget.setFont(font)

    def _field_commit(self):
        widget = self._field_widget
        if widget is None:
            return
        page, field = self._field_target
        if isinstance(widget, QComboBox):
            value = widget.currentText()
        elif isinstance(widget, QPlainTextEdit):
            value = widget.toPlainText()
        else:
            value = widget.text()
        self._field_widget = None
        widget.hide()
        widget.deleteLater()
        self.setFocus()
        self.editingChanged.emit(False)
        if str(field['value'] or '') != value:
            try:
                self.doc.set_field(page, field['xref'], value)
            except Exception as error:
                self.message.emit(f'Could not fill that field: {error}', 4000)
                return
            self.doc_changed(page)

    def _field_cancel(self):
        widget = self._field_widget
        self._field_widget = None
        if widget is not None:
            widget.hide()
            widget.deleteLater()
        self.setFocus()
        self.editingChanged.emit(False)

    def eventFilter(self, obj, event):
        if obj is self._field_widget and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self._field_cancel()
            return True
        if obj is self._field_widget and event.type() == QEvent.FocusOut:
            QTimer.singleShot(0, self._field_commit)
        return False

    def _toggle_field(self, page, field):
        value = str(field['value']).lower()
        on = value not in ('yes', 'on', 'true', '1', 'x')
        if field['type'] == fitz.PDF_WIDGET_TYPE_RADIOBUTTON:
            on = True
        self.doc.set_field(page, field['xref'], on)
        self.doc_changed(page)

    def follow_link(self, link):
        kind = link.get('kind')
        if kind == fitz.LINK_GOTO:
            target = link.get('to')
            self.go_to(link.get('page', 0), target.y if target else None)
        elif kind == fitz.LINK_URI:
            webbrowser.open(link.get('uri', ''))
        elif kind == fitz.LINK_NAMED:
            targets = {'NextPage': self.current_page + 1, 'PrevPage': self.current_page - 1, 'FirstPage': 0, 'LastPage': self.doc.page_count() - 1}
            name = link.get('name', '')
            if name in targets:
                self.go_to(targets[name])

    def flash(self, page, rect):
        def frame(t):
            self._flash = (page, rect, 1.0 - t)
            self.viewport().update()

        def done():
            self._flash = None
            self.viewport().update()

        anim.animate(self, 0.0, 1.0, 600, frame, done, QEasingCurve.Linear)

    def _update_cursor(self, pos):
        cursor = Qt.ArrowCursor
        hover = None
        if self._pan is not None:
            cursor = Qt.ClosedHandCursor
        elif self._space:
            cursor = Qt.OpenHandCursor
        elif self.tool != 'select':
            cursor = Qt.IBeamCursor if self.tool == 'text' else Qt.CrossCursor
        else:
            page, pt = self.hit(pos)
            if page is not None:
                field = self._field_at(page, pt)
                block = self.doc.block_at(page, pt)
                if field is not None and not field['readonly']:
                    cursor = Qt.PointingHandCursor
                elif block is not None:
                    cursor = Qt.IBeamCursor
                    hover = ('block', page, block)
                else:
                    img = self._image_at(page, pt)
                    if img is not None:
                        cursor = Qt.SizeAllCursor
                        hover = ('image', page, img)
                    elif self._link_at(page, pt) is not None or self._annot_at(page, pt) is not None:
                        cursor = Qt.PointingHandCursor
        self.viewport().setCursor(cursor)
        old = self._hover
        same = (hover is None and old is None) or (hover is not None and old is not None and hover[0] == old[0] and hover[1] == old[1] and hover[2] is old[2])
        if not same:
            self._hover = hover
            self.viewport().update()

    def mousePressEvent(self, event):
        self.setFocus()
        if event.button() == Qt.MiddleButton or (event.button() == Qt.LeftButton and self._space):
            self._pan = (event.pos(), self.horizontalScrollBar().value(), self.verticalScrollBar().value())
            self._update_cursor(event.pos())
            return
        if event.button() != Qt.LeftButton:
            return
        self.commit_overlays()
        page, pt = self.hit(event.pos())
        if page is None:
            self.clear_selection()
            self._selected_annot = None
            self.viewport().update()
            return
        tool = self.tool
        if tool == 'select':
            self._press_select(event, page, pt)
        elif tool == 'text':
            block = self.doc.block_at(page, pt)
            if block is not None:
                self.begin_text_edit(page, block=block, click=QPointF(pt.x, pt.y))
            else:
                self._press = {'kind': 'newtext', 'page': page, 'start': pt}
                self._drag_rect = (page, pt, pt)
        elif tool in MARKUP_TOOLS:
            self.clear_selection()
            self._press = {'kind': 'markup', 'page': page, 'anchor': self._nearest_word(page, pt)}
        elif tool == 'note':
            xref = self.doc.add_note(page, pt, '')
            self.doc_changed(page)
            self.open_note(page, xref, pt, '')
        elif tool == 'draw':
            self._stroke = (page, [pt])
            self._press = {'kind': 'draw', 'page': page}
        elif tool in SHAPE_TOOLS or tool in ('redact', 'crop'):
            self._press = {'kind': 'drag', 'page': page, 'start': pt}
            self._drag_rect = (page, pt, pt)
            if tool == 'crop':
                self._crop = None
        elif tool == 'sign':
            if self.signature_png is None:
                self._pending_signature = (page, pt)
                self.needSignature.emit()
            else:
                self.place_png(page, QPointF(pt.x, pt.y), self.signature_png, 150.0)
        elif tool == 'image':
            self.needImage.emit(page, QPointF(pt.x, pt.y))

    def _press_select(self, event, page, pt):
        self._selected_annot = None
        field = self._field_at(page, pt)
        if field is not None and not field['readonly']:
            kind = field['type']
            if kind in (fitz.PDF_WIDGET_TYPE_CHECKBOX, fitz.PDF_WIDGET_TYPE_RADIOBUTTON):
                self._toggle_field(page, field)
            elif kind in (fitz.PDF_WIDGET_TYPE_TEXT, fitz.PDF_WIDGET_TYPE_COMBOBOX, fitz.PDF_WIDGET_TYPE_LISTBOX):
                self._open_field(page, field)
            self.clear_selection()
            return
        link = self._link_at(page, pt)
        block = self.doc.block_at(page, pt)
        if link is not None and (event.modifiers() & Qt.ControlModifier or block is None):
            self.follow_link(link)
            return
        annot = self._annot_at(page, pt)
        if annot is not None and (block is None or annot['type'] in ('Text', 'Ink', 'Line', 'Square', 'Circle')):
            self.clear_selection()
            self._selected_annot = (page, annot['xref'])
            self._press = {'kind': 'annot', 'page': page, 'annot': annot}
            self.viewport().update()
            return
        if block is None:
            img = self._image_at(page, pt)
            if img is not None:
                self.clear_selection()
                self._open_image_box(page, img)
                return
        self._press = {'kind': 'text' if block is not None else 'select', 'page': page, 'block': block, 'pt': pt,
                       'pos': event.pos(), 'anchor': self._nearest_word(page, pt), 'moved': False}
        self.clear_selection()

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        page, pt = self.hit(event.pos())
        if page is None:
            return
        if self.tool != 'select':
            self.mousePressEvent(event)
            return
        annot = self._annot_at(page, pt)
        if annot is not None and annot['type'] == 'Text':
            self.open_note(page, annot['xref'], fitz.Point(annot['rect'].x0, annot['rect'].y0), annot['content'])
            return
        block = self.doc.block_at(page, pt)
        if block is not None:
            self.begin_text_edit(page, block=block, click=QPointF(pt.x, pt.y))
            return
        idx = self._nearest_word(page, pt)
        if idx is not None:
            self._set_selection(page, idx, idx)

    def mouseMoveEvent(self, event):
        if self._pan is not None:
            start, hx, vy = self._pan
            delta = event.pos() - start
            self.horizontalScrollBar().setValue(hx - delta.x())
            self.verticalScrollBar().setValue(vy - delta.y())
            return
        press = self._press
        if press is None:
            self._update_cursor(event.pos())
            return
        kind = press['kind']
        page = press['page']
        o = self.page_origin(page)
        w, h = self.doc.view_size(page)
        pt = fitz.Point(max(0, min(w, (event.pos().x() - o.x()) / self.zoom)), max(0, min(h, (event.pos().y() - o.y()) / self.zoom)))
        if kind in ('text', 'select'):
            if not press['moved'] and (event.pos() - press['pos']).manhattanLength() > 4:
                press['moved'] = True
            if press['moved']:
                idx = self._nearest_word(page, pt)
                if press['anchor'] is not None and idx is not None:
                    self._set_selection(page, press['anchor'], idx)
                self._auto_scroll(event.pos())
        elif kind == 'markup':
            idx = self._nearest_word(page, pt)
            if press['anchor'] is not None and idx is not None:
                self._set_selection(page, press['anchor'], idx)
        elif kind == 'draw':
            points = self._stroke[1]
            if (points[-1].x - pt.x) ** 2 + (points[-1].y - pt.y) ** 2 > 0.6 / max(self.zoom, 0.3):
                points.append(pt)
                self.viewport().update()
        elif kind in ('drag', 'newtext'):
            start = press['start']
            if event.modifiers() & Qt.ShiftModifier and self.tool in ('rect', 'ellipse'):
                side = max(abs(pt.x - start.x), abs(pt.y - start.y))
                pt = fitz.Point(start.x + math.copysign(side, pt.x - start.x), start.y + math.copysign(side, pt.y - start.y))
            elif event.modifiers() & Qt.ShiftModifier and self.tool in ('line', 'arrow'):
                dx, dy = pt.x - start.x, pt.y - start.y
                angle = round(math.atan2(dy, dx) / (math.pi / 4)) * (math.pi / 4)
                length = math.hypot(dx, dy)
                pt = fitz.Point(start.x + length * math.cos(angle), start.y + length * math.sin(angle))
            self._drag_rect = (page, start, pt)
            self.viewport().update()

    def _auto_scroll(self, pos):
        bar = self.verticalScrollBar()
        if pos.y() < 24:
            bar.setValue(bar.value() - 24)
        elif pos.y() > self.viewport().height() - 24:
            bar.setValue(bar.value() + 24)

    def mouseReleaseEvent(self, event):
        if self._pan is not None:
            self._pan = None
            self._update_cursor(event.pos())
            return
        press = self._press
        self._press = None
        if press is None:
            return
        kind = press['kind']
        page = press['page']
        if kind == 'text':
            if not press['moved']:
                pt = press['pt']
                self.begin_text_edit(page, block=press['block'], click=QPointF(pt.x, pt.y))
            return
        if kind in ('select', 'annot'):
            return
        if kind == 'markup':
            if self._selection is not None:
                self.apply_markup(self.tool)
            return
        if kind == 'draw':
            stroke = self._stroke
            self._stroke = None
            if stroke is not None:
                self.doc.add_ink(page, [stroke[1]], self.tool_color('draw'), self.stroke_width)
                self.doc_changed(page)
            return
        drag = self._drag_rect
        self._drag_rect = None
        if drag is None:
            return
        _p, a, b = drag
        tool = self.tool
        small = abs(a.x - b.x) < 3 and abs(a.y - b.y) < 3
        if kind == 'newtext':
            width = None if small else abs(b.x - a.x)
            self.begin_text_edit(page, point=QPointF(min(a.x, b.x), min(a.y, b.y)), width=width)
            return
        if small:
            self.viewport().update()
            return
        if tool in SHAPE_TOOLS:
            if self.doc.add_shape(page, tool, a, b, self.tool_color(tool), self.stroke_width):
                self.doc_changed(page)
        elif tool == 'redact':
            self.doc.add_redaction(page, fitz.Rect(a, b).normalize())
            self.doc_changed(page)
            count = self.doc.redaction_count()
            self.message.emit(f'{count} area{"s" if count != 1 else ""} marked. Press Enter to permanently remove the content', 0)
        elif tool == 'crop':
            self._crop = (page, fitz.Rect(a, b).normalize())
            self.message.emit('Press Enter to crop this page, Shift+Enter for all pages, Esc to cancel', 0)
            self.viewport().update()

    def apply_crop(self, all_pages=False):
        if self._crop is None:
            return False
        page, rect = self._crop
        self._crop = None
        try:
            if all_pages:
                sw, sh = self.doc.view_size(page)
                for i in range(self.doc.page_count()):
                    w, h = self.doc.view_size(i)
                    self.doc.crop(i, fitz.Rect(rect.x0 / sw * w, rect.y0 / sh * h, rect.x1 / sw * w, rect.y1 / sh * h))
            else:
                self.doc.crop(page, rect)
        except PDFError as error:
            self.message.emit(str(error), 3000)
            return False
        self.message.emit('', 0)
        self.structure_changed()
        self.set_tool('select')
        return True

    def apply_redactions(self):
        count = self.doc.apply_redactions()
        if count:
            self.doc_changed()
            self.message.emit(f'Removed content from {count} area{"s" if count != 1 else ""}', 3000)
        else:
            self.message.emit('Nothing is marked for redaction', 2500)
        return count

    def delete_selected_annotation(self):
        if self._selected_annot is None:
            return False
        page, xref = self._selected_annot
        self._selected_annot = None
        if self.doc.delete_annot(page, xref):
            self.doc_changed(page)
            return True
        return False

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            delta = event.angleDelta().y() or event.pixelDelta().y()
            if delta:
                self.zoom_by(1.0 + 0.1 * (delta / 120.0), event.pos())
            event.accept()
            return
        if event.modifiers() & Qt.ShiftModifier:
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - event.angleDelta().y())
            return
        super().wheelEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.NativeGesture and event.gestureType() == Qt.ZoomNativeGesture:
            self.zoom_by(1.0 + event.value(), event.pos())
            return True
        return super().viewportEvent(event)

    def event(self, event):
        if event.type() == QEvent.Gesture:
            pinch = event.gesture(Qt.PinchGesture)
            if pinch is not None and pinch.changeFlags() & 1:
                self.zoom_by(pinch.scaleFactor() / max(0.01, pinch.lastScaleFactor()))
                return True
        return super().event(event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.focused.emit()

    def keyPressEvent(self, event):
        key = event.key()
        mods = event.modifiers()
        if key == Qt.Key_Space and not event.isAutoRepeat():
            self._space = True
            self._update_cursor(self.viewport().mapFromGlobal(QCursor.pos()))
            return
        if event.matches(QKeySequence.Copy) and self.copy_selection():
            return
        if event.matches(QKeySequence.SelectAll):
            self.select_all_text()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            if self._crop is not None:
                self.apply_crop(bool(mods & Qt.ShiftModifier))
                return
            if self.tool == 'redact' and self.doc.redaction_count():
                self.apply_redactions()
                return
        if key == Qt.Key_Escape:
            if self._crop is not None:
                self._crop = None
                self.message.emit('', 0)
                self.viewport().update()
                return
            if self._selection is not None or self._selected_annot is not None:
                self.clear_selection()
                self._selected_annot = None
                self.viewport().update()
                return
            if self.tool != 'select':
                self.set_tool('select')
                return
        if key in (Qt.Key_Delete, Qt.Key_Backspace) and self._selected_annot is not None:
            self.delete_selected_annotation()
            return
        if not mods & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier) and key in TOOL_KEYS and not self.has_overlay():
            self.set_tool(TOOL_KEYS[key])
            return
        bar = self.verticalScrollBar()
        hbar = self.horizontalScrollBar()
        if key == Qt.Key_PageDown or (key == Qt.Key_Space and mods & Qt.ShiftModifier):
            bar.setValue(bar.value() + bar.pageStep())
        elif key == Qt.Key_PageUp:
            bar.setValue(bar.value() - bar.pageStep())
        elif key == Qt.Key_Home:
            self.go_to(0)
        elif key == Qt.Key_End:
            self.go_to(self.doc.page_count() - 1)
        elif key == Qt.Key_Down:
            bar.setValue(bar.value() + 60)
        elif key == Qt.Key_Up:
            bar.setValue(bar.value() - 60)
        elif key == Qt.Key_Right:
            if hbar.maximum() > 0:
                hbar.setValue(hbar.value() + 60)
            else:
                self.go_to(self.current_page + 1)
        elif key == Qt.Key_Left:
            if hbar.maximum() > 0:
                hbar.setValue(hbar.value() - 60)
            else:
                self.go_to(self.current_page - 1)
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key_Space and not event.isAutoRepeat():
            self._space = False
            self._update_cursor(self.viewport().mapFromGlobal(QCursor.pos()))
            return
        super().keyReleaseEvent(event)

    def leaveEvent(self, event):
        if self._hover is not None:
            self._hover = None
            self.viewport().update()

    def pending_signature(self):
        pending, self._pending_signature = self._pending_signature, None
        return pending
