import math
from typing import Optional

from PyQt5.QtCore import QElapsedTimer, QPointF, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QPainter, QPaintEvent
from PyQt5.QtWidgets import QSizePolicy, QWidget

from src import animation as anim
from src.fonts import editor_font_family


class StatusBar(QWidget):
    HEIGHT = 26
    PADDING = 12
    FONT_PIXELS = 13

    DOT_COUNT = 3
    DOT_RADIUS = 1.8
    DOT_SPACING = 6.5
    WAVE_HEIGHT = 5.5
    WAVE_PERIOD_MS = 1100
    WAVE_DELAY = 0.16

    TEXT_COLOR = '#9AA0AA'

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName('StatusBar')
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._text = ''
        self._position = ''
        self._animated = False
        self._fade = 1.0
        self._fade_animation = None
        self._leaving = ''
        self._leaving_opacity = 0.0
        self._leave_animation = None
        self._clock = QElapsedTimer()

        self._frame_timer = QTimer(self)
        self._frame_timer.setInterval(33)
        self._frame_timer.timeout.connect(self.update)

        self._clear_timer = QTimer(self)
        self._clear_timer.setSingleShot(True)
        self._clear_timer.timeout.connect(self.clear)

    def _set_fade(self, value: float) -> None:
        self._fade = value
        self.update()

    def _set_leaving(self, value: float) -> None:
        self._leaving_opacity = value
        self.update()

    def _clear_leaving(self) -> None:
        self._leaving = ''
        self._leave_animation = None
        self.update()

    def show_message(self, text: str, animated: bool = False, timeout: int = 0) -> None:
        animated = animated and bool(text)
        previous, was_animated = self._text, self._animated


        anim.cancel(self._fade_animation)
        self._fade_animation = None
        if text and (not previous or animated != was_animated):
            self._fade = 0.0
            self._fade_animation = anim.animate(self, 0.0, 1.0, anim.STATUS_FADE_MS, self._set_fade)
        else:
            self._fade = 1.0


        anim.cancel(self._leave_animation)
        self._leave_animation = None
        self._leaving = ''
        if previous and (not text or animated != was_animated):
            self._leaving = previous
            self._leaving_opacity = 1.0
            self._leave_animation = anim.animate(
                self, 1.0, 0.0, anim.STATUS_FADE_MS, self._set_leaving, self._clear_leaving,
            )

        self._text = text
        self._animated = animated

        self._clear_timer.stop()
        if timeout > 0 and text:
            self._clear_timer.start(timeout)

        if self._animated:
            self._clock.restart()
            self._frame_timer.start()
        else:
            self._frame_timer.stop()
        self.update()

    def clear(self) -> None:
        self.show_message('')

    def set_position(self, text: str) -> None:
        if text != self._position:
            self._position = text
            self.update()

    def paintEvent(self, a0: Optional[QPaintEvent]) -> None:
        if not self._text and not self._position and not self._leaving:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        font = QFont(editor_font_family())
        font.setPixelSize(self.FONT_PIXELS)
        painter.setFont(font)
        color = QColor(self.TEXT_COLOR)
        painter.setPen(color)

        metrics = painter.fontMetrics()
        baseline = (self.height() + metrics.ascent() - metrics.descent()) // 2

        if self._position:
            right = self.width() - self.PADDING - metrics.horizontalAdvance(self._position)
            painter.drawText(right, baseline, self._position)

        if self._leaving:
            painter.setOpacity(self._leaving_opacity)
            painter.drawText(self.PADDING, baseline, self._leaving)

        if not self._text:
            return
        painter.setOpacity(self._fade)
        painter.drawText(self.PADDING, baseline, self._text)

        if self._animated:
            self._paint_dots(painter, color, self.PADDING + metrics.horizontalAdvance(self._text) + 7, baseline)

    def _paint_dots(self, painter: QPainter, color: QColor, left: int, baseline: int) -> None:
        elapsed = self._clock.elapsed() / self.WAVE_PERIOD_MS
        painter.setPen(Qt.PenStyle.NoPen)

        for i in range(self.DOT_COUNT):

            lift = (math.sin(2 * math.pi * (elapsed - i * self.WAVE_DELAY)) + 1) / 2
            dot = QColor(color)
            dot.setAlpha(int(110 + 145 * lift))
            painter.setBrush(dot)
            center = QPointF(
                left + i * self.DOT_SPACING,
                baseline - self.DOT_RADIUS - lift * self.WAVE_HEIGHT,
            )
            painter.drawEllipse(center, self.DOT_RADIUS, self.DOT_RADIUS)
