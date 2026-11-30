from PyQt5.QtCore import QPoint, QPointF, QRectF, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import QMenu, QWidget

from src import animation as anim
from src.icons import draw_icon
from src.overlays import ColorPopup

BUTTON = 38
PAD = 7
GROUPS = (
    (('select', 'Select and edit', 'V'),),
    (('text', 'Add text', 'T'), ('image', 'Add image', 'I'), ('sign', 'Sign', 'S')),
    (('highlight', 'Highlight', 'H'), ('underline', 'Underline', 'U'), ('strike', 'Strikethrough', 'K'),
     ('note', 'Comment', 'N'), ('draw', 'Draw', 'D'), ('shape', 'Shapes', 'R')),
    (('redact', 'Redact', 'X'), ('crop', 'Crop page', 'C')),
)
SHAPES = (('rect', 'Rectangle'), ('ellipse', 'Ellipse'), ('line', 'Line'), ('arrow', 'Arrow'))
SHAPE_TOOLS = ('rect', 'ellipse', 'line', 'arrow')


class ToolDock(QWidget):
    toolPicked = pyqtSignal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self._buttons = []
        self._tool = 'select'
        self._hover = -1
        self._hover_amount = {}
        self._anims = {}
        self.setMouseTracking(True)
        x = PAD
        for gi, group in enumerate(GROUPS):
            if gi:
                x += 9
            for name, tip, key in group:
                self._buttons.append((name, tip, key, QRectF(x, PAD, BUTTON, BUTTON)))
                x += BUTTON + 2
            x -= 2
        self.setFixedSize(int(x + PAD), BUTTON + 2 * PAD)
        self._lift = anim.LiftEffect(self, radius=14, blur=22, drop=8, strength=0.65)
        self.setGraphicsEffect(self._lift)

    def set_tool(self, tool):
        self._tool = tool
        self.update()

    def _is_selected(self, name):
        if name == 'shape':
            return self._tool in SHAPE_TOOLS
        return self._tool == name

    def _index_at(self, pos):
        for i, (_n, _t, _k, rect) in enumerate(self._buttons):
            if rect.adjusted(-1, -PAD, 1, PAD).contains(QPointF(pos)):
                return i
        return -1

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor('#3C3C3C'), 1))
        painter.setBrush(QColor('#252526'))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)
        painter.setPen(QPen(QColor('#3A3A3C'), 1))
        index = 0
        for gi, group in enumerate(GROUPS):
            if gi:
                sx = self._buttons[index][3].left() - 5
                painter.drawLine(QPointF(sx, PAD + 8), QPointF(sx, self.height() - PAD - 8))
            index += len(group)
        for i, (name, _tip, _key, rect) in enumerate(self._buttons):
            selected = self._is_selected(name)
            hover = self._hover_amount.get(i, 0.0)
            if selected:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor('#0078D7'))
                painter.drawRoundedRect(rect, 10, 10)
            elif hover > 0:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(255, 255, 255, int(26 * hover)))
                painter.drawRoundedRect(rect, 10, 10)
            lift = 0 if selected else -1.5 * hover
            draw_icon(painter, name, rect.adjusted(9, 9 + lift, -9, -9 + lift), '#FFFFFF' if selected else '#C8C8D0')
            if name == 'shape':
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor('#FFFFFF' if selected else '#8B8B96'))
                painter.drawPolygon(QPointF(rect.right() - 9, rect.bottom() - 7), QPointF(rect.right() - 5, rect.bottom() - 7), QPointF(rect.right() - 7, rect.bottom() - 4.5))

    def _animate_hover(self, index, target):
        anim.cancel(self._anims.get(index))

        def frame(v):
            self._hover_amount[index] = v
            self.update()

        self._anims[index] = anim.animate(self, self._hover_amount.get(index, 0.0), target, 90, frame)

    def mouseMoveEvent(self, event):
        index = self._index_at(event.pos())
        if index != self._hover:
            if self._hover >= 0:
                self._animate_hover(self._hover, 0.0)
            self._hover = index
            if index >= 0:
                self._animate_hover(index, 1.0)
                _name, tip, key, _r = self._buttons[index]
                self.setToolTip(f'{tip}  ({key})')
                self.setCursor(Qt.PointingHandCursor)
            else:
                self.setCursor(Qt.ArrowCursor)

    def leaveEvent(self, event):
        if self._hover >= 0:
            self._animate_hover(self._hover, 0.0)
        self._hover = -1

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            return
        index = self._index_at(event.pos())
        if index < 0:
            return
        name = self._buttons[index][0]
        if name == 'shape':
            menu = QMenu(self)
            for key, label in SHAPES:
                action = menu.addAction(label)
                action.setCheckable(True)
                action.setChecked(self._tool == key)
                action.triggered.connect(lambda _c, k=key: self.toolPicked.emit(k))
            rect = self._buttons[index][3]
            menu.exec_(self.mapToGlobal(QPoint(int(rect.left()), -menu.sizeHint().height() - 6)))
            return
        self.toolPicked.emit(name)


COLOR_TOOLS = {'highlight', 'underline', 'strike', 'draw', 'rect', 'ellipse', 'line', 'arrow'}
WIDTH_TOOLS = {'draw', 'rect', 'ellipse', 'line', 'arrow'}
PALETTE = ('#FFD60A', '#3FB950', '#0078D7', '#E5534B', '#F78C6C', '#8957E5', '#000000', '#FFFFFF')
WIDTHS = (1.0, 2.0, 4.0, 7.0)


class ToolOptions(QWidget):
    colorPicked = pyqtSignal(QColor)
    widthPicked = pyqtSignal(float)

    def __init__(self, parent):
        super().__init__(parent)
        self._tool = 'select'
        self._color = QColor('#FFD60A')
        self._width = 2.0
        self.setMouseTracking(True)
        self._lift = anim.LiftEffect(self, radius=10, blur=18, drop=6, strength=0.55)
        self.setGraphicsEffect(self._lift)
        self.hide()

    @staticmethod
    def wants(tool):
        return tool in COLOR_TOOLS

    def configure(self, tool, color: QColor, width: float):
        self._tool = tool
        self._color = QColor(color)
        self._width = width
        w = 12 + (len(PALETTE) + 1) * 26 + (14 + len(WIDTHS) * 26 if tool in WIDTH_TOOLS else 0) + 6
        self.setFixedSize(w, 40)
        self.update()

    def _color_rect(self, i):
        return QRectF(12 + i * 26, 8, 24, 24)

    def _width_rect(self, i):
        return QRectF(12 + (len(PALETTE) + 1) * 26 + 14 + i * 26, 8, 24, 24)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor('#3C3C3C'), 1))
        painter.setBrush(QColor('#252526'))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        for i, c in enumerate(PALETTE):
            r = self._color_rect(i).adjusted(3, 3, -3, -3)
            painter.setPen(QPen(QColor(255, 255, 255, 60), 1))
            painter.setBrush(QColor(c))
            painter.drawEllipse(r)
            if QColor(c).name() == self._color.name():
                painter.setPen(QPen(QColor('#0078D7'), 2))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(r.adjusted(-3, -3, 3, 3))
        custom = self._color_rect(len(PALETTE)).adjusted(3, 3, -3, -3)
        painter.setPen(QPen(QColor('#8B8B96'), 1.4))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(custom)
        painter.drawLine(QPointF(custom.center().x(), custom.top() + 4), QPointF(custom.center().x(), custom.bottom() - 4))
        painter.drawLine(QPointF(custom.left() + 4, custom.center().y()), QPointF(custom.right() - 4, custom.center().y()))
        if self._tool in WIDTH_TOOLS:
            sx = 12 + (len(PALETTE) + 1) * 26 + 6
            painter.setPen(QPen(QColor('#3A3A3C'), 1))
            painter.drawLine(QPointF(sx, 10), QPointF(sx, 30))
            for i, w in enumerate(WIDTHS):
                r = self._width_rect(i)
                active = abs(w - self._width) < 0.01
                if active:
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QColor('#0078D7'))
                    painter.drawRoundedRect(r, 6, 6)
                painter.setPen(QPen(QColor('#FFFFFF' if active else '#C8C8D0'), min(w, 5), Qt.SolidLine, Qt.RoundCap))
                painter.drawLine(QPointF(r.left() + 6, r.center().y()), QPointF(r.right() - 6, r.center().y()))

    def mousePressEvent(self, event):
        pos = QPointF(event.pos())
        for i, c in enumerate(PALETTE):
            if self._color_rect(i).contains(pos):
                self.colorPicked.emit(QColor(c))
                return
        if self._color_rect(len(PALETTE)).contains(pos):
            popup = ColorPopup(self._color, self)
            popup.colorPicked.connect(self.colorPicked)
            popup.popup_at(self.mapToGlobal(QPoint(0, -popup.height() - 6)))
            return
        if self._tool in WIDTH_TOOLS:
            for i, w in enumerate(WIDTHS):
                if self._width_rect(i).contains(pos):
                    self.widthPicked.emit(w)
                    return

    def mouseMoveEvent(self, event):
        pos = QPointF(event.pos())
        over = any(self._color_rect(i).contains(pos) for i in range(len(PALETTE) + 1))
        if not over and self._tool in WIDTH_TOOLS:
            over = any(self._width_rect(i).contains(pos) for i in range(len(WIDTHS)))
        self.setCursor(Qt.PointingHandCursor if over else Qt.ArrowCursor)
