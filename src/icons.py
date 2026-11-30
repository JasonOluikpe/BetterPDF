from PyQt5.QtCore import QPointF, QRectF, Qt
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPen


def _pen(color, width=1.6):
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def draw_icon(painter: QPainter, name: str, rect: QRectF, color: str) -> None:
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    side = min(rect.width(), rect.height())
    scale = side / 24.0
    painter.translate(rect.center().x() - side / 2, rect.center().y() - side / 2)
    painter.scale(scale, scale)
    painter.setPen(_pen(color))
    painter.setBrush(Qt.NoBrush)
    p = QPainterPath()
    if name == 'select':
        p.moveTo(6, 4)
        p.lineTo(6, 18)
        p.lineTo(10, 14.5)
        p.lineTo(13, 20.5)
        p.lineTo(15.5, 19.3)
        p.lineTo(12.6, 13.4)
        p.lineTo(18, 13)
        p.closeSubpath()
        painter.setBrush(QColor(color))
        painter.drawPath(p)
    elif name == 'text':
        painter.drawLine(QPointF(5, 6), QPointF(19, 6))
        painter.drawLine(QPointF(12, 6), QPointF(12, 19))
        painter.drawLine(QPointF(9, 19), QPointF(15, 19))
    elif name == 'image':
        painter.drawRoundedRect(QRectF(4, 5, 16, 14), 2.5, 2.5)
        p.moveTo(5, 17)
        p.lineTo(10, 12)
        p.lineTo(13.5, 15.5)
        p.lineTo(16, 13)
        p.lineTo(19, 16)
        painter.drawPath(p)
        painter.drawEllipse(QPointF(15.5, 9), 1.4, 1.4)
    elif name == 'sign':
        p.moveTo(4, 16)
        p.cubicTo(6, 7, 9, 7, 9, 12)
        p.cubicTo(9, 16, 11, 16, 12, 12)
        p.cubicTo(13, 9, 14.5, 9, 14.5, 12)
        p.cubicTo(14.5, 15, 17, 15, 20, 10)
        painter.drawPath(p)
        painter.drawLine(QPointF(4, 20), QPointF(20, 20))
    elif name == 'highlight':
        p.moveTo(14.5, 4.5)
        p.lineTo(19.5, 9.5)
        p.lineTo(11, 18)
        p.lineTo(6, 13)
        p.closeSubpath()
        painter.drawPath(p)
        painter.drawLine(QPointF(6, 13), QPointF(4.5, 19.5))
        painter.drawLine(QPointF(4.5, 19.5), QPointF(11, 18))
        painter.setPen(_pen('#FFD60A', 2.4))
        painter.drawLine(QPointF(13, 21), QPointF(21, 21))
    elif name == 'underline':
        p.moveTo(7, 4.5)
        p.lineTo(7, 11)
        p.cubicTo(7, 16, 17, 16, 17, 11)
        p.lineTo(17, 4.5)
        painter.drawPath(p)
        painter.drawLine(QPointF(5, 20), QPointF(19, 20))
    elif name == 'strike':
        p.moveTo(16.5, 7)
        p.cubicTo(16, 3.5, 8, 3.5, 8, 8)
        p.cubicTo(8, 12, 17, 11, 17, 16)
        p.cubicTo(17, 20.5, 8, 20.5, 7, 17)
        painter.drawPath(p)
        painter.drawLine(QPointF(4, 12), QPointF(20, 12))
    elif name == 'note':
        p.moveTo(5, 6)
        p.lineTo(19, 6)
        p.lineTo(19, 16)
        p.lineTo(11, 16)
        p.lineTo(7, 20)
        p.lineTo(7, 16)
        p.lineTo(5, 16)
        p.closeSubpath()
        painter.drawPath(p)
        painter.drawLine(QPointF(8.5, 10), QPointF(15.5, 10))
        painter.drawLine(QPointF(8.5, 13), QPointF(13, 13))
    elif name == 'draw':
        p.moveTo(5, 19)
        p.lineTo(6, 14.5)
        p.lineTo(16, 4.5)
        p.lineTo(19.5, 8)
        p.lineTo(9.5, 18)
        p.closeSubpath()
        painter.drawPath(p)
        painter.drawLine(QPointF(14, 7), QPointF(17.5, 10.5))
    elif name == 'shape':
        painter.drawRoundedRect(QRectF(4, 10, 10, 10), 1.5, 1.5)
        painter.drawEllipse(QPointF(15, 9), 5, 5)
    elif name == 'redact':
        painter.drawRoundedRect(QRectF(4, 5, 16, 14), 2, 2)
        painter.setBrush(QColor(color))
        painter.drawRect(QRectF(7, 10.5, 10, 3.5))
    elif name == 'crop':
        painter.drawLine(QPointF(8, 3.5), QPointF(8, 16))
        painter.drawLine(QPointF(8, 16), QPointF(20.5, 16))
        painter.drawLine(QPointF(3.5, 8), QPointF(16, 8))
        painter.drawLine(QPointF(16, 8), QPointF(16, 20.5))
    elif name in ('bold', 'italic'):
        font = painter.font()
        font.setBold(True)
        font.setItalic(name == 'italic')
        font.setPixelSize(19)
        if name == 'italic':
            font.setFamily('Times New Roman')
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(QRectF(0, 0, 24, 24), Qt.AlignCenter, 'B' if name == 'bold' else 'I')
    elif name in ('align-left', 'align-center', 'align-right', 'align-justify'):
        widths = {'align-left': (14, 9, 14, 9), 'align-center': (14, 8, 14, 8), 'align-right': (14, 9, 14, 9), 'align-justify': (14, 14, 14, 14)}[name]
        for i, w in enumerate(widths):
            y = 6.5 + i * 3.7
            if name in ('align-left', 'align-justify'):
                x0 = 5
            elif name == 'align-center':
                x0 = 12 - w / 2
            else:
                x0 = 19 - w
            painter.drawLine(QPointF(x0, y), QPointF(x0 + w, y))
    elif name == 'check':
        p.moveTo(5, 12.5)
        p.lineTo(10, 17.5)
        p.lineTo(19, 7)
        painter.drawPath(p)
    elif name == 'close':
        painter.drawLine(QPointF(6, 6), QPointF(18, 18))
        painter.drawLine(QPointF(18, 6), QPointF(6, 18))
    elif name == 'grip':
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        for cx in (9, 15):
            for cy in (7, 12, 17):
                painter.drawEllipse(QPointF(cx, cy), 1.3, 1.3)
    elif name == 'trash':
        painter.drawLine(QPointF(5, 7), QPointF(19, 7))
        painter.drawRoundedRect(QRectF(7, 7, 10, 13), 1.5, 1.5)
        painter.drawLine(QPointF(10, 4.5), QPointF(14, 4.5))
        painter.drawLine(QPointF(10, 10.5), QPointF(10, 16.5))
        painter.drawLine(QPointF(14, 10.5), QPointF(14, 16.5))
    elif name == 'pages':
        painter.drawRoundedRect(QRectF(6, 4, 12, 16), 2, 2)
        painter.drawLine(QPointF(9, 9), QPointF(15, 9))
        painter.drawLine(QPointF(9, 12.5), QPointF(15, 12.5))
        painter.drawLine(QPointF(9, 16), QPointF(13, 16))
    elif name == 'outline':
        for i, (x, w) in enumerate(((5, 14), (9, 10), (9, 10), (5, 14))):
            y = 6 + i * 4
            painter.drawLine(QPointF(x, y), QPointF(x + w, y))
    elif name == 'comments':
        painter.drawRoundedRect(QRectF(4, 5, 16, 11), 3, 3)
        p.moveTo(9, 16)
        p.lineTo(8, 20)
        p.lineTo(13, 16)
        painter.drawPath(p)
    painter.restore()
