import math
from typing import Callable, Optional, Sequence, Union

from PyQt5.QtCore import QEasingCurve, QEvent, QObject, QPointF, QRect, QRectF, QVariantAnimation
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QPainter, QPixmap, QTransform
from PyQt5.QtWidgets import QGraphicsEffect, QGraphicsOpacityEffect, QWidget


TIME_SCALE = 1.0
FRAME_MS = 16
UI_MAX_MS = 300


PANEL_SLIDE_MS = 220
PANEL_HIDE_MS = 160
PANEL_OVERSHOOT = 0.045
EDITOR_FADE_IN_MS = 90
EDITOR_FADE_OUT_MS = 80
FIND_BAR_MS = 240
FIND_BAR_OUT_MS = 120
FIND_BAR_SLIDE_PX = 22
FIND_GLOW_MS = 280
SHAKE_MS = 280
SHAKE_PX = 9
QUICK_OPEN_MS = 110
QUICK_OPEN_SLIDE_PX = 8


PRESS_IN_MS = 55
PRESS_OUT_MS = 220
PRESS_SQUASH = 0.07
PRESS_BULGE = 0.035


WELCOME_STAGE_GAP_MS = 70
WELCOME_FADE_MS = 150
CARD_HOVER_MS = 90
CARD_LIFT_SCALE = 0.04


STATUS_FADE_MS = 140
STARTUP_FADE_MS = 200
TOOLTIP_FADE_MS = 120
WINDOW_BG = '#222222'
ACCENT = '#0078D7'
DANGER = '#E5534B'


Easing = Union[QEasingCurve.Type, Callable[[float], float]]


def ms(value: float) -> int:
    return max(0, int(round(min(value, UI_MAX_MS) * TIME_SCALE)))


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def ease_out(t: float) -> float:
    return 1 - (1 - t) ** 3


def ease_in(t: float) -> float:
    return t ** 3


def ease_in_out(t: float) -> float:
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


_SEGMENT_EASES = {'out': ease_out, 'in': ease_in, 'inout': ease_in_out, 'linear': lambda t: t}


def pose_to_pose(*poses: Sequence) -> Callable[[float], float]:
    keys = [(float(p[0]), float(p[1]), p[2] if len(p) > 2 else 'out') for p in poses]

    def curve(t: float) -> float:
        if t <= keys[0][0]:
            return keys[0][1]
        for (t0, v0, _), (t1, v1, ease) in zip(keys, keys[1:]):
            if t <= t1:
                return v0 + (v1 - v0) * _SEGMENT_EASES[ease]((t - t0) / (t1 - t0))
        return keys[-1][1]

    return curve


def overshoot(amount: float = 0.08) -> Callable[[float], float]:
    return pose_to_pose((0.0, 0.0), (0.62, 1.0 + amount), (1.0, 1.0))


def anticipate(pull: float = 0.14, over: float = 0.06) -> Callable[[float], float]:
    return pose_to_pose((0.0, 0.0), (0.2, -pull, 'inout'), (0.68, 1.0 + over, 'inout'), (1.0, 1.0))


def spring(damping: float = 7.0, wobbles: float = 2.0) -> Callable[[float], float]:
    def curve(t: float) -> float:
        if t >= 1.0:
            return 1.0
        return 1.0 - math.exp(-damping * t) * math.cos(2 * math.pi * wobbles * t)
    return curve


def shake(wobbles: float = 3.0) -> Callable[[float], float]:
    return lambda t: math.sin(2 * math.pi * wobbles * t) * (1.0 - t) ** 1.5


def squash_transform(rect: QRectF, squash: float, anchor: str = 'center') -> QTransform:
    sy = 1.0 - squash
    sx = 1.0 + squash * (PRESS_BULGE / PRESS_SQUASH)
    cx = rect.center().x()
    cy = rect.bottom() if anchor == 'bottom' else rect.center().y()
    t = QTransform()
    t.translate(cx, cy)
    t.scale(sx, sy)
    t.translate(-cx, -cy)
    return t


def animate(owner: QObject, start: float, end: float, duration: float, update: Callable[[float], None], finished: Optional[Callable[[], None]] = None, easing: Easing = QEasingCurve.OutCubic) ->  Optional[QVariantAnimation]:
    duration = ms(duration)
    if duration <= 0:
        update(float(end))
        if finished is not None:
            finished()
        return None

    animation = QVariantAnimation(owner)
    animation.setDuration(duration)
    if callable(easing):


        origin, span = float(start), float(end) - float(start)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve(QEasingCurve.Linear))
        animation.valueChanged.connect(lambda t: update(origin + span * easing(float(t))))
    else:
        animation.setStartValue(float(start))
        animation.setEndValue(float(end))
        animation.setEasingCurve(QEasingCurve(easing))
        animation.valueChanged.connect(lambda value: update(float(value)))
    if finished is not None:
        animation.finished.connect(finished)
    animation.start(QVariantAnimation.DeleteWhenStopped)
    return animation


def cancel(animation: Optional[QVariantAnimation]) -> None:
    if animation is None:
        return
    try:
        animation.blockSignals(True)
        animation.stop()
    except RuntimeError:
        pass


class LiftEffect(QGraphicsEffect):

    def __init__(self, parent: QObject, radius: float = 8.0, blur: float = 20.0, drop: float = 7.0, strength: float = 0.55) -> None:
        super().__init__(parent)
        self._radius = radius
        self._blur = blur
        self._drop = drop
        self._strength = strength
        self._opacity = 1.0
        self._glow = 0.0
        self._glow_color = QColor(ACCENT)

    def set_opacity(self, value: float) -> None:
        self._opacity = clamp(value)
        self.update()

    def set_glow(self, value: float, color: Optional[str] = None) -> None:
        self._glow = clamp(value)
        if color is not None:
            self._glow_color = QColor(color)
        self.update()

    def boundingRectFor(self, rect: QRectF) -> QRectF:
        room = self._blur + 3
        return rect.adjusted(-room, -room, room, room + self._drop)

    def draw(self, painter: QPainter) -> None:
        source = self.sourceBoundingRect(Qt.DeviceCoordinates)
        logical = self.sourceBoundingRect(Qt.LogicalCoordinates)
        pixmap, offset = self.sourcePixmap(Qt.DeviceCoordinates, QGraphicsEffect.PadToEffectiveBoundingRect)
        if pixmap.isNull():
            return
        k = source.width() / logical.width() if logical.width() else 1.0

        painter.save()
        painter.setWorldTransform(QTransform())
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setOpacity(self._opacity)


        layers = 8
        for i in range(layers):
            f = i / (layers - 1)
            grow = self._blur * k * (1.0 - f)
            rect = source.adjusted(-grow, -grow, grow, grow).translated(0, self._drop * k * (0.4 + 0.6 * f))
            painter.setBrush(QColor(0, 0, 0, int(255 * self._strength / layers * (0.55 + f))))
            painter.drawRoundedRect(rect, self._radius * k + grow, self._radius * k + grow)

        if self._glow > 0:
            rings = 5
            for i in range(rings):
                f = i / (rings - 1)
                grow = (1.0 + 5.0 * f) * k
                color = QColor(self._glow_color)
                color.setAlphaF(clamp(self._glow * 0.5 * (1.0 - f)))
                painter.setBrush(Qt.NoBrush)
                painter.setPen(color)
                painter.drawRoundedRect(source.adjusted(-grow, -grow, grow, grow), self._radius * k + grow, self._radius * k + grow)
            painter.setPen(Qt.NoPen)

        painter.drawPixmap(offset, pixmap)


        painter.setPen(QColor(255, 255, 255, 22))
        painter.drawLine(QPointF(source.left() + self._radius * k, source.top() + 0.5), QPointF(source.right() - self._radius * k, source.top() + 0.5))
        painter.restore()


class _FollowSize(QObject):

    def __init__(self, overlay: QWidget, target: QWidget) -> None:
        super().__init__(overlay)
        self._overlay = overlay
        target.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Resize:
            self._overlay.setGeometry(obj.rect())
        return False


class Veil(QWidget):

    def __init__(self, target: QWidget, color: str = WINDOW_BG, duration: float = EDITOR_FADE_IN_MS) -> None:
        super().__init__(target)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._color = QColor(color)
        self._alpha = 1.0
        self.setGeometry(target.rect())
        _FollowSize(self, target)

        if ms(duration) <= 0:
            self.deleteLater()
            return
        self.show()
        self.raise_()
        animate(self, 1.0, 0.0, duration, self._set_alpha, self.deleteLater)

    def _set_alpha(self, value: float) -> None:
        self._alpha = value
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        color = QColor(self._color)
        color.setAlphaF(max(0.0, min(1.0, self._alpha)))
        painter.fillRect(self.rect(), color)


class Ghost(QWidget):

    def __init__(self, host: QWidget, pixmap: QPixmap, rect: QRect, duration: float = EDITOR_FADE_OUT_MS) -> None:
        super().__init__(host)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._pixmap = pixmap
        self._opacity = 1.0
        self.setGeometry(rect)

        if ms(duration) <= 0:
            self.deleteLater()
            return
        self.show()
        self.raise_()
        animate(self, 1.0, 0.0, duration, self._set_opacity, self.deleteLater, QEasingCurve.InCubic)

    def _set_opacity(self, value: float) -> None:
        self._opacity = value
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setOpacity(max(0.0, min(1.0, self._opacity)))
        painter.drawPixmap(0, 0, self._pixmap)


class PanelSlider:

    def __init__(self, widget: QWidget, horizontal: bool, splitter=None) -> None:
        self.widget = widget
        self.horizontal = horizontal
        self.splitter = splitter
        self.is_open = widget.isVisible()
        self._animation: Optional[QVariantAnimation] = None
        self._effect: Optional[QGraphicsOpacityEffect] = None
        if horizontal:
            self._limits = (widget.minimumWidth(), widget.maximumWidth())
        else:
            self._limits = (widget.minimumHeight(), widget.maximumHeight())

    @property
    def sliding(self) -> bool:
        return self._animation is not None

    def _size(self) -> int:
        return self.widget.width() if self.horizontal else self.widget.height()

    def _apply(self, size: float) -> None:
        size = max(1, int(round(size)))
        if self.horizontal:
            self.widget.setFixedWidth(size)
            return
        self.widget.setFixedHeight(size)
        if self.splitter is not None and self.splitter.count() == 2:
            index = self.splitter.indexOf(self.widget)
            total = sum(self.splitter.sizes())
            sizes = [0, 0]
            sizes[index] = size
            sizes[1 - index] = max(0, total - size)
            self.splitter.setSizes(sizes)

    def _restore(self) -> None:
        low, high = self._limits
        if self.horizontal:
            self.widget.setMinimumWidth(low)
            self.widget.setMaximumWidth(high)
        else:
            self.widget.setMinimumHeight(low)
            self.widget.setMaximumHeight(high)

    def _set_fade(self, amount: float) -> None:
        if self._effect is None:
            self._effect = QGraphicsOpacityEffect(self.widget)
            self.widget.setGraphicsEffect(self._effect)
        self._effect.setOpacity(max(0.0, min(1.0, amount)))

    def _clear_fade(self) -> None:
        if self._effect is not None:
            self.widget.setGraphicsEffect(None)
            self._effect = None

    def show(self, full: int, on_done: Optional[Callable[[], None]] = None) -> None:
        self.is_open = True
        cancel(self._animation)
        self._animation = None

        start = self._size() if self.widget.isVisible() else 1
        if not self.widget.isVisible():
            self._apply(1)
            self._set_fade(0.0)
            self.widget.show()

        def frame(p: float) -> None:
            self._apply(start + (full - start) * p)
            self._set_fade(p)

        def done() -> None:
            self._animation = None
            self._restore()
            if self.splitter is not None and not self.horizontal:
                total = sum(self.splitter.sizes())
                index = self.splitter.indexOf(self.widget)
                sizes = [0, 0]
                sizes[index] = full
                sizes[1 - index] = max(0, total - full)
                self.splitter.setSizes(sizes)
            self._clear_fade()
            if on_done is not None:
                on_done()

        self._animation = animate(self.widget, 0.0, 1.0, PANEL_SLIDE_MS, frame, done, overshoot(PANEL_OVERSHOOT))

    def hide(self, on_done: Optional[Callable[[], None]] = None) -> None:
        self.is_open = False
        cancel(self._animation)
        self._animation = None
        if not self.widget.isVisible():
            return

        start = self._size()

        def frame(p: float) -> None:
            self._apply(start + (1 - start) * p)
            self._set_fade(1.0 - p)

        def done() -> None:
            self._animation = None
            self.widget.hide()
            self._restore()
            self._clear_fade()
            if on_done is not None:
                on_done()

        self._animation = animate(self.widget, 0.0, 1.0, PANEL_HIDE_MS, frame, done, ease_in_out)
