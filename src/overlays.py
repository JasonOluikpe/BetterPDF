from typing import Callable, Optional

from PyQt5.QtCore import QBuffer, QEasingCurve, QEvent, QPoint, QPointF, QRect, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import (
    QApplication, QColorDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from src import animation as anim
from src.fonts import editor_font_family, first_available
from src.icons import draw_icon

SWATCHES = ('#000000', '#FFFFFF', '#E5534B', '#F78C6C', '#FFD60A', '#3FB950', '#0078D7', '#8957E5')


class ColorPopup(QWidget):
    colorPicked = pyqtSignal(QColor)

    CELL = 26
    GAP = 6

    def __init__(self, current: Optional[QColor] = None, parent=None):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self._current = QColor(current) if current is not None else None
        self._hover = -1
        self._cols = 4
        width = 24 + self._cols * self.CELL + (self._cols - 1) * self.GAP
        height = 24 + 2 * self.CELL + self.GAP + 8 + 28
        self.setFixedSize(width, height)

    def _cell(self, index):
        r, c = divmod(index, self._cols)
        return QRectF(12 + c * (self.CELL + self.GAP), 12 + r * (self.CELL + self.GAP), self.CELL, self.CELL)

    def _custom_rect(self):
        return QRectF(12, self.height() - 40, self.width() - 24, 28)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QColor('#3C3C3C'))
        painter.setBrush(QColor('#252526'))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        for i, color in enumerate(SWATCHES):
            rect = self._cell(i)
            painter.setPen(QPen(QColor(255, 255, 255, 90 if i == self._hover else 40), 1))
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(rect, 6, 6)
            if self._current is not None and self._current.name().lower() == color.lower():
                painter.setPen(QPen(QColor('#0078D7'), 2))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(rect.adjusted(-3, -3, 3, 3), 8, 8)
        custom = self._custom_rect()
        hovered = self._hover == len(SWATCHES)
        painter.setPen(QColor('#555555' if hovered else '#3C3C3C'))
        painter.setBrush(QColor('#2D2D2D' if hovered else '#2A2A2A'))
        painter.drawRoundedRect(custom, 6, 6)
        font = QFont(editor_font_family())
        font.setPixelSize(13)
        painter.setFont(font)
        painter.setPen(QColor('#DDDDDD'))
        painter.drawText(custom, Qt.AlignCenter, 'Custom…')

    def _index_at(self, pos):
        for i in range(len(SWATCHES)):
            if self._cell(i).adjusted(-3, -3, 3, 3).contains(QPointF(pos)):
                return i
        if self._custom_rect().contains(QPointF(pos)):
            return len(SWATCHES)
        return -1

    def mouseMoveEvent(self, event):
        index = self._index_at(event.pos())
        if index != self._hover:
            self._hover = index
            self.setCursor(Qt.PointingHandCursor if index >= 0 else Qt.ArrowCursor)
            self.update()

    def mousePressEvent(self, event):
        index = self._index_at(event.pos())
        if index < 0:
            return
        if index < len(SWATCHES):
            color = QColor(SWATCHES[index])
            self.close()
            self.colorPicked.emit(color)
            return
        start = self._current or QColor('#000000')
        self.hide()
        chosen = QColorDialog.getColor(start, None, 'Color')
        self.close()
        if chosen.isValid():
            self.colorPicked.emit(chosen)

    def leaveEvent(self, event):
        self._hover = -1
        self.update()

    def popup_at(self, global_pos: QPoint):
        self.move(global_pos)
        self.show()


class Anchored(QWidget):
    def __init__(self, canvas, page: int, rect: QRectF, pad: int = 0):
        super().__init__(canvas.viewport())
        self.canvas = canvas
        self.page = page
        self.rect_pts = QRectF(rect)
        self.pad = pad

    def reposition(self):
        box = self.canvas.pts_to_viewport(self.page, self.rect_pts)
        self.setGeometry(box.adjusted(-self.pad, -self.pad, self.pad, self.pad))


class ObjectBox(Anchored):
    committed = pyqtSignal(object)
    cancelled = pyqtSignal()
    deleted = pyqtSignal()

    HANDLE = 9

    def __init__(self, canvas, page: int, rect: QRectF, pixmap: QPixmap, keep_aspect: bool = True):
        super().__init__(canvas, page, rect, pad=8)
        self.pixmap = pixmap
        self.original = QRectF(rect)
        self.keep_aspect = keep_aspect
        self._drag = None
        self._drag_start = QPointF()
        self._rect_start = QRectF()
        self._lift = anim.LiftEffect(self, radius=2, blur=10, drop=3, strength=0.35)
        self.setGraphicsEffect(self._lift)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.reposition()
        self.show()
        self.raise_()
        self.setFocus()
        self._lift.set_opacity(0.0)
        anim.animate(self, 0.0, 1.0, anim.EDITOR_FADE_IN_MS, self._lift.set_opacity)

    def changed(self):
        return self.rect_pts != self.original

    def _handles(self):
        r = QRectF(self.rect()).adjusted(self.pad, self.pad, -self.pad, -self.pad)
        cx, cy = r.center().x(), r.center().y()
        return {
            'tl': r.topLeft(), 'tr': r.topRight(), 'bl': r.bottomLeft(), 'br': r.bottomRight(),
            't': QPointF(cx, r.top()), 'b': QPointF(cx, r.bottom()), 'l': QPointF(r.left(), cy), 'r': QPointF(r.right(), cy),
        }

    def _hit(self, pos):
        for name, point in self._handles().items():
            if abs(pos.x() - point.x()) <= self.HANDLE and abs(pos.y() - point.y()) <= self.HANDLE:
                return name
        return 'move'

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.Antialiasing)
        body = QRectF(self.rect()).adjusted(self.pad, self.pad, -self.pad, -self.pad)
        painter.drawPixmap(body.toRect(), self.pixmap)
        painter.setPen(QPen(QColor('#0078D7'), 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(body)
        painter.setBrush(QColor('#FFFFFF'))
        for point in self._handles().values():
            painter.drawRect(QRectF(point.x() - 4, point.y() - 4, 8, 8))

    def mouseMoveEvent(self, event):
        if self._drag is None:
            cursors = {'tl': Qt.SizeFDiagCursor, 'br': Qt.SizeFDiagCursor, 'tr': Qt.SizeBDiagCursor, 'bl': Qt.SizeBDiagCursor,
                       't': Qt.SizeVerCursor, 'b': Qt.SizeVerCursor, 'l': Qt.SizeHorCursor, 'r': Qt.SizeHorCursor, 'move': Qt.SizeAllCursor}
            self.setCursor(cursors[self._hit(event.pos())])
            return
        d = (QPointF(event.globalPos()) - self._drag_start) / self.canvas.zoom
        r = QRectF(self._rect_start)
        mode = self._drag
        if mode == 'move':
            r.translate(d)
        else:
            if 'l' in mode:
                r.setLeft(r.left() + d.x())
            if 'r' in mode:
                r.setRight(r.right() + d.x())
            if 't' in mode:
                r.setTop(r.top() + d.y())
            if 'b' in mode:
                r.setBottom(r.bottom() + d.y())
            if self.keep_aspect and len(mode) == 2:
                ratio = self._rect_start.width() / max(1.0, self._rect_start.height())
                w = max(8.0, r.width())
                h = w / ratio
                if 't' in mode:
                    r.setTop(r.bottom() - h)
                else:
                    r.setBottom(r.top() + h)
            if r.width() < 8 or r.height() < 8:
                return
        self.rect_pts = r.normalized()
        self.reposition()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        self._drag = self._hit(event.pos())
        self._drag_start = QPointF(event.globalPos())
        self._rect_start = QRectF(self.rect_pts)
        self.setFocus()

    def mouseReleaseEvent(self, event):
        self._drag = None

    def mouseDoubleClickEvent(self, event):
        self.committed.emit(QRectF(self.rect_pts))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.committed.emit(QRectF(self.rect_pts))
        elif event.key() == Qt.Key_Escape:
            self.cancelled.emit()
        elif event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.deleted.emit()
        else:
            step = 10.0 if event.modifiers() & Qt.ShiftModifier else 1.0
            move = {Qt.Key_Left: (-step, 0), Qt.Key_Right: (step, 0), Qt.Key_Up: (0, -step), Qt.Key_Down: (0, step)}.get(event.key())
            if move:
                self.rect_pts.translate(*move)
                self.reposition()
            else:
                super().keyPressEvent(event)


class GlyphButton(QPushButton):
    def __init__(self, name: str, size: int = 26, parent=None):
        super().__init__(parent)
        self._name = name
        self._hover = False
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setFlat(True)

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self._hover:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor('#333333'))
            painter.drawRoundedRect(QRectF(self.rect()), 5, 5)
        draw_icon(painter, self._name, QRectF(self.rect()).adjusted(4, 4, -4, -4), '#B8B8C0')


class NotePopover(Anchored):
    committed = pyqtSignal(str)
    deleted = pyqtSignal()

    def __init__(self, canvas, page: int, point: QPointF, text: str):
        super().__init__(canvas, page, QRectF(point.x(), point.y(), 1, 1), pad=0)
        self.setObjectName('NotePopover')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet('#NotePopover { background: #252526; border: 1px solid #3C3C3C; border-radius: 8px; }'
                           '#NotePopover QPlainTextEdit { background: transparent; border: none; color: #DDDDDD; selection-background-color: #0078D7; }')
        self.setFixedSize(260, 150)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
        self.edit = QPlainTextEdit()
        font = QFont(editor_font_family())
        font.setPixelSize(14)
        self.edit.setFont(font)
        self.edit.setPlainText(text)
        self.edit.setPlaceholderText('Write a comment')
        layout.addWidget(self.edit, 1)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        hint = QLabel('Esc to save')
        hint.setStyleSheet('color: #8B8B96; font-size: 11px;')
        row.addWidget(hint)
        row.addStretch(1)
        trash = GlyphButton('trash')
        trash.setToolTip('Delete comment')
        trash.clicked.connect(self.deleted)
        row.addWidget(trash)
        layout.addLayout(row)
        self._lift = anim.LiftEffect(self, radius=8, blur=20, drop=7, strength=0.55)
        self.setGraphicsEffect(self._lift)
        self.edit.installEventFilter(self)
        self.reposition()
        self.show()
        self.raise_()
        self.edit.setFocus()
        self.edit.moveCursor(self.edit.textCursor().End)
        self._lift.set_opacity(0.0)
        anim.animate(self, 0.0, 1.0, anim.QUICK_OPEN_MS, self._lift.set_opacity)

    def reposition(self):
        anchor = self.canvas.pts_to_viewport(self.page, self.rect_pts)
        view = self.canvas.viewport().rect()
        x = max(6, min(anchor.x() + 22, view.width() - self.width() - 6))
        y = max(6, min(anchor.y() - 4, view.height() - self.height() - 6))
        self.move(int(x), int(y))

    def eventFilter(self, obj, event):
        if obj is self.edit and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.committed.emit(self.edit.toPlainText())
            return True
        return False


class Overlay(QFrame):
    def __init__(self, window, name):
        super().__init__(window)
        self._window = window
        self._slide = 1.0
        self._anim = None
        self._closing = False
        self.setObjectName(name)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f'#{name} {{ background: #252526; border: 1px solid #454545; border-radius: 8px; }}'
                           f'#{name} QLabel {{ color: #9D9D9D; background: transparent; }}')
        self._lift = anim.LiftEffect(self, radius=8, blur=24, drop=9, strength=0.7)
        self.setGraphicsEffect(self._lift)

    def _place(self):
        drop = int(round((1.0 - self._slide) * anim.QUICK_OPEN_SLIDE_PX))
        self.move((self._window.width() - self.width()) // 2, 16 - drop)

    def reposition(self):
        self._place()

    def _animate(self, show: bool):
        anim.cancel(self._anim)
        self._closing = not show
        start = self._slide

        def frame(p):
            self._slide = p
            self._lift.set_opacity(p)
            self._place()

        def done():
            self._anim = None
            self._lift.set_opacity(1.0 if show else 0.0)
            if not show:
                self._closing = False
                self.hide()

        self._anim = anim.animate(self, start, 1.0 if show else 0.0, anim.QUICK_OPEN_MS if show else anim.QUICK_OPEN_MS * 0.7, frame, done,
                                  QEasingCurve.OutCubic if show else QEasingCurve.InCubic)

    def _show_overlay(self):
        self._slide = 0.0
        self.adjustSize()
        self._place()
        self.show()
        self.raise_()
        self._animate(True)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def _hide_overlay(self):
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self._animate(False)

    def shake(self):
        base = self.x()
        wiggle = anim.shake(3.0)
        anim.animate(self, 0.0, 1.0, anim.SHAKE_MS, lambda t: self.move(base + int(wiggle(t) * anim.SHAKE_PX), self.y()), None, QEasingCurve.Linear)

    def _inside(self, obj):
        target = obj
        while target is not None:
            if target is self:
                return True
            target = target.parent() if hasattr(target, 'parent') else None
        return False


class Prompt(Overlay):
    def __init__(self, window):
        super().__init__(window, 'PromptFrame')
        self._callback: Optional[Callable] = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(6)
        self.title = QLabel()
        font = QFont(editor_font_family())
        font.setPixelSize(12)
        self.title.setFont(font)
        layout.addWidget(self.title)
        self.input = QLineEdit()
        self.input.setObjectName('Prompt')
        font.setPixelSize(14)
        self.input.setFont(font)
        self.input.installEventFilter(self)
        layout.addWidget(self.input)
        self.hide()

    def ask(self, title: str, callback: Callable, placeholder: str = '', password: bool = False, default: str = ''):
        self._callback = callback
        self.title.setText(title)
        self.input.setPlaceholderText(placeholder)
        self.input.setEchoMode(QLineEdit.Password if password else QLineEdit.Normal)
        self.input.setText(default)
        self.input.selectAll()
        self.setFixedWidth(min(max(380, min(560, int(self._window.width() * 0.45))), self._window.width() - 24))
        self._show_overlay()
        self.input.setFocus()

    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is self.input and kind == QEvent.KeyPress:
            if event.key() == Qt.Key_Escape:
                self._hide_overlay()
                return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                callback = self._callback
                if callback is None:
                    return True
                if callback(self.input.text()) is False:
                    self.shake()
                    return True
                self._hide_overlay()
                return True
        elif kind == QEvent.MouseButtonPress and self.isVisible() and not self._closing:
            if not self._inside(obj):
                self._hide_overlay()
        return False


class _Pad(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(480, 170)
        self.setCursor(Qt.CrossCursor)
        self.strokes = []
        self._current = None
        self.color = QColor('#111111')

    def clear(self):
        self.strokes = []
        self._current = None
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor('#F4F4F6'))
        painter.drawRoundedRect(QRectF(self.rect()), 6, 6)
        painter.setPen(QPen(QColor('#C8C8D0'), 1, Qt.DashLine))
        painter.drawLine(20, self.height() - 38, self.width() - 20, self.height() - 38)
        self.paint_strokes(painter)

    def paint_strokes(self, painter):
        pen = QPen(self.color, 2.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        painter.setPen(pen)
        for stroke in self.strokes + ([self._current] if self._current else []):
            path = QPainterPath(stroke[0])
            for p in stroke[1:]:
                path.lineTo(p)
            painter.drawPath(path)
            if len(stroke) == 1:
                painter.drawPoint(stroke[0])

    def mousePressEvent(self, event):
        self._current = [QPointF(event.pos())]
        self.update()

    def mouseMoveEvent(self, event):
        if self._current is not None:
            self._current.append(QPointF(event.pos()))
            self.update()

    def mouseReleaseEvent(self, event):
        if self._current is not None:
            self.strokes.append(self._current)
            self._current = None
            self.update()

    def image(self) -> Optional[QImage]:
        if not self.strokes:
            return None
        image = QImage(self.width() * 2, self.height() * 2, QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.scale(2, 2)
        self.paint_strokes(painter)
        painter.end()
        return trim(image)


def trim(image: QImage) -> QImage:
    w, h = image.width(), image.height()
    left, right, top, bottom = w, 0, h, 0
    for y in range(h):
        for x in range(w):
            if image.pixelColor(x, y).alpha() > 8:
                left, right = min(left, x), max(right, x)
                top, bottom = min(top, y), max(bottom, y)
    if right <= left or bottom <= top:
        return image
    pad = 6
    x0, y0 = max(0, left - pad), max(0, top - pad)
    return image.copy(QRect(x0, y0, min(w - x0, right - left + 2 * pad), min(h - y0, bottom - top + 2 * pad)))


class SignaturePad(Overlay):
    signatureReady = pyqtSignal(bytes)

    def __init__(self, window):
        super().__init__(window, 'SignaturePad')
        self._mode = 'draw'
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        layout.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(6)
        self.draw_tab = self._tab('Draw', 'draw')
        self.type_tab = self._tab('Type', 'type')
        head.addWidget(self.draw_tab)
        head.addWidget(self.type_tab)
        head.addStretch(1)
        layout.addLayout(head)
        self.pad = _Pad()
        layout.addWidget(self.pad)
        self.typed = QLineEdit()
        self.typed.setObjectName('Prompt')
        self.typed.setPlaceholderText('Type your name')
        self.typed.setFixedHeight(40)
        self.typed.hide()
        self.typed.installEventFilter(self)
        layout.addWidget(self.typed)
        row = QHBoxLayout()
        clear = QPushButton('Clear')
        clear.clicked.connect(self._clear)
        use = QPushButton('Use signature')
        use.setDefault(True)
        use.clicked.connect(self._use)
        row.addWidget(clear)
        row.addStretch(1)
        row.addWidget(use)
        layout.addLayout(row)
        self.setFixedWidth(504)
        self.hide()

    def _tab(self, text, mode):
        button = QPushButton(text)
        button.setCheckable(True)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(lambda: self._set_mode(mode))
        return button

    def _set_mode(self, mode):
        self._mode = mode
        self.draw_tab.setChecked(mode == 'draw')
        self.type_tab.setChecked(mode == 'type')
        self.pad.setVisible(mode == 'draw')
        self.typed.setVisible(mode == 'type')
        if mode == 'type':
            self.typed.setFocus()
        self.adjustSize()
        self._place()

    def _clear(self):
        self.pad.clear()
        self.typed.clear()

    def _use(self):
        image = self._typed_image() if self._mode == 'type' else self.pad.image()
        if image is None:
            self.shake()
            return
        buffer = QBuffer()
        buffer.open(QBuffer.WriteOnly)
        image.save(buffer, 'PNG')
        data = bytes(buffer.data())
        self._hide_overlay()
        self.signatureReady.emit(data)

    def _typed_image(self) -> Optional[QImage]:
        text = self.typed.text().strip()
        if not text:
            return None
        family = first_available('Segoe Script', 'Brush Script MT', 'Snell Roundhand', 'Apple Chancery', 'Lucida Handwriting', 'URW Chancery L', 'Times New Roman')
        font = QFont(family)
        font.setPixelSize(96)
        font.setItalic(True)
        metrics = QFontMetrics(font)
        image = QImage(metrics.horizontalAdvance(text) + 40, metrics.height() + 30, QImage.Format_ARGB32)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setFont(font)
        painter.setPen(QColor('#111122'))
        painter.drawText(20, 15 + metrics.ascent(), text)
        painter.end()
        return trim(image)

    def open_pad(self):
        self.pad.clear()
        self.typed.clear()
        self._set_mode('draw')
        self._show_overlay()

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.KeyPress and self.isVisible() and event.key() == Qt.Key_Escape:
            self._hide_overlay()
            return True
        if kind == QEvent.KeyPress and obj is self.typed and event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self._use()
            return True
        if kind == QEvent.MouseButtonPress and self.isVisible() and not self._closing:
            if not self._inside(obj):
                self._hide_overlay()
        return False
