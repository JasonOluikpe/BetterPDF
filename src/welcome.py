import math
import random
from typing import Optional

from PyQt5.QtCore import QElapsedTimer, QEasingCurve, QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QCursor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PyQt5.QtWidgets import QGraphicsOpacityEffect, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from src import animation as anim
from src.fonts import display_font_family, editor_font_family


class ActionCard(QWidget):

    clicked = pyqtSignal()

    INSET = 20


    def __init__(self, title: str, keys: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._title = title
        self._keys = keys
        self._hover = 0.0
        self._squash = 0.0
        self._hover_animation = None
        self._press_animation = None
        self._pressed = False
        self._ring = False
        self.setMinimumSize(210, 56 + 2 * self.INSET)
        self.setMaximumWidth(270)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAttribute(Qt.WA_Hover, True)


    def _set_hover(self, value: float) -> None:
        self._hover = value
        self.update()

    def _set_squash(self, value: float) -> None:
        self._squash = value
        self.update()

    def _hover_to(self, target: float) -> None:
        anim.cancel(self._hover_animation)
        self._hover_animation = anim.animate(
            self, self._hover, target, anim.CARD_HOVER_MS, self._set_hover, None, QEasingCurve.OutCubic,
        )

    def enterEvent(self, event) -> None:
        self._hover_to(1.0)

    def leaveEvent(self, event) -> None:
        self._hover_to(0.0)

    def focusInEvent(self, event) -> None:
        super().focusInEvent(event)

        self._ring = event.reason() in (Qt.TabFocusReason, Qt.BacktabFocusReason, Qt.ShortcutFocusReason)
        self.update()

    def focusOutEvent(self, event) -> None:
        super().focusOutEvent(event)
        self.update()

    def _press(self) -> None:
        anim.cancel(self._press_animation)
        self._press_animation = anim.animate(
            self, self._squash, anim.PRESS_SQUASH * 1.2, anim.PRESS_IN_MS, self._set_squash, None, QEasingCurve.OutQuad,
        )

    def _release(self) -> None:
        anim.cancel(self._press_animation)
        start = self._squash
        wobble = anim.spring(damping=8.0, wobbles=1.5)
        self._press_animation = anim.animate(
            self, 0.0, 1.0, anim.PRESS_OUT_MS, lambda t: self._set_squash(start * (1.0 - wobble(t))),
            None, QEasingCurve.Linear,
        )


    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._pressed = True
            self.setFocus(Qt.MouseFocusReason)
            self._press()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self._pressed:
            self._pressed = False
            self._release()
            if self.rect().contains(event.pos()):
                self.clicked.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and not event.isAutoRepeat():
            self._press()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and not event.isAutoRepeat():
            self._release()
            self.clicked.emit()
            return
        super().keyReleaseEvent(event)


    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        card = QRectF(self.rect()).adjusted(self.INSET, self.INSET, -self.INSET, -self.INSET)
        painter.setTransform(anim.squash_transform(card, self._squash))
        lift = anim.ease_out(self._hover)
        if lift > 0:
            grow = card.width() * anim.CARD_LIFT_SCALE * lift / 2
            card = card.adjusted(-grow, -grow, grow, grow).translated(0, -2.0 * lift)


        painter.setPen(Qt.NoPen)
        for i in range(5):
            spread = 7.0 * (1 - i / 4)
            painter.setBrush(QColor(0, 0, 0, int(14 + 12 * lift)))
            painter.drawRoundedRect(card.adjusted(-spread, -spread, spread, spread).translated(0, 3 + 2 * lift), 12 + spread, 12 + spread)

        base, top = QColor('#26262B'), QColor('#303037')
        fill = QColor(*(int(b + (t - b) * lift) for b, t in zip(base.getRgb(), top.getRgb())))
        path = QPainterPath()
        path.addRoundedRect(card, 12, 12)
        painter.fillPath(path, fill)

        ring = self.hasFocus() and self._ring
        border = QColor('#FFFFFF') if ring else QColor(255, 255, 255, int(40 + 70 * lift))
        painter.setPen(QPen(border, 1.5 if ring else 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

        title_font = QFont(editor_font_family())
        title_font.setPixelSize(15)
        title_font.setBold(True)
        painter.setFont(title_font)
        painter.setPen(QColor('#FFFFFF'))
        painter.drawText(card.adjusted(0, 10, 0, -card.height() / 2 + 4), Qt.AlignHCenter | Qt.AlignVCenter, self._title)

        keys_font = QFont(editor_font_family())
        keys_font.setPixelSize(12)
        painter.setFont(keys_font)
        painter.setPen(QColor('#8B8B96'))
        painter.drawText(card.adjusted(0, card.height() / 2 - 2, 0, -8), Qt.AlignHCenter | Qt.AlignVCenter, self._keys)


class WelcomeScreen(QWidget):

    openFile = pyqtSignal()
    newFile = pyqtSignal()
    quickOpen = pyqtSignal()


    BG_CENTER = '#1C1C1F'
    BG_EDGE = '#0D0D0F'
    POOL_COLOR = '#E8EAF0'
    RAMP = ' .,:;+='
    FRAME_INTERVAL_MS = 33
    MOUSE_FRAME_INTERVAL_MS = 8
    SPEED = 1.0


    FIELD_W = 1000
    FIELD_H = 640
    CHAR_PX = 14
    TITLE_PX = 80
    PATTERN_PX = 700.0

    MOUSE_RADIUS_PX = 70
    MOUSE_PUSH_PX = 12

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('WelcomeScreen')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._shown_before = False
        self._run = 0
        self._pool_opacity = 1.0


        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setInterval(self.FRAME_INTERVAL_MS)
        self._timer.timeout.connect(self.update)
        self._grid_key = None
        self._cell_w = 10.0
        self._cell_h = 18.0
        self._cols = self._rows = 0
        self._bg_key = None
        self._bg = QPixmap()
        self._noise = QPixmap()
        self._origin = QPointF(0, 0)
        self._envelope: list = []
        self._font = QFont(editor_font_family())
        self._mouse = QPointF(-1000, -1000)
        self._mouse_velocity = QPointF(0, 0)


        self.title = QLabel('Better PDF')
        self.title.setObjectName('WelcomeTitle')
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title.setAttribute(Qt.WA_TransparentForMouseEvents)
        title_font = QFont(display_font_family())
        title_font.setPixelSize(self.TITLE_PX)
        title_font.setBold(True)
        title_font.setLetterSpacing(QFont.PercentageSpacing, 97)
        self.title.setFont(title_font)


        self.cards = [
            ActionCard('Open PDF', 'Ctrl+O'),
            ActionCard('New PDF', 'Ctrl+N'),
            ActionCard('Search Actions', 'Ctrl+P'),
        ]
        self.cards[0].clicked.connect(self.openFile)
        self.cards[1].clicked.connect(self.newFile)
        self.cards[2].clicked.connect(self.quickOpen)

        row = QHBoxLayout()
        row.setSpacing(0)
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        for card in self.cards:
            row.addWidget(card)
        row.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(40, 40, 40, 40)
        layout.setSpacing(0)
        layout.addStretch(1)
        layout.addWidget(self.title, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(-16)
        layout.addLayout(row)
        layout.addStretch(1)


        self._effects: list = []
        for widget in (self.title, *self.cards):
            effect = QGraphicsOpacityEffect(widget)
            effect.setOpacity(1.0)
            widget.setGraphicsEffect(effect)
            self._effects.append(effect)


    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._clock.restart()
        self._timer.start()
        if event.spontaneous():
            self._settle()
            return


        veil = anim.ms(anim.EDITOR_FADE_IN_MS) if self._shown_before else 0
        self._shown_before = True
        self._play_entrance(veil)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._timer.stop()
        self._run += 1

    def _settle(self) -> None:
        self._run += 1
        self._pool_opacity = 1.0
        for effect in self._effects:
            effect.setOpacity(1.0)

    def _play_entrance(self, start_delay: int = 0) -> None:
        self._run += 1
        run = self._run
        if anim.ms(anim.WELCOME_FADE_MS) <= 0:
            self._settle()
            return
        self._pool_opacity = 0.0
        for effect in self._effects:
            effect.setOpacity(0.0)


        QTimer.singleShot(start_delay, lambda: self._start_pool(run))
        for i, effect in enumerate(self._effects):
            delay = start_delay + anim.ms(anim.WELCOME_STAGE_GAP_MS) * (i + 1)
            QTimer.singleShot(delay, lambda e=effect: self._fade_in(e, run))

    def _start_pool(self, run: int) -> None:
        if run == self._run:
            anim.animate(self, 0.0, 1.0, anim.UI_MAX_MS, self._set_pool_opacity, None, QEasingCurve.OutCubic)

    def _set_pool_opacity(self, value: float) -> None:
        self._pool_opacity = value

    def _fade_in(self, effect: QGraphicsOpacityEffect, run: int) -> None:
        if run != self._run:
            return
        anim.animate(effect, 0.0, 1.0, anim.WELCOME_FADE_MS, effect.setOpacity, None, QEasingCurve.OutCubic)


    def _build_grid(self) -> None:
        w, h = self.width(), self.height()
        self._font = QFont(editor_font_family())
        self._font.setPixelSize(self.CHAR_PX)
        self._font.setStyleHint(QFont.StyleHint.Monospace)
        metrics = QFontMetricsF(self._font)
        self._cell_w = metrics.horizontalAdvance('M')
        self._cell_h = metrics.height() * 0.9


        rx = min(self.FIELD_W / 2, w * 0.46)
        ry = min(self.FIELD_H / 2, h * 0.5)
        pad = self.MOUSE_RADIUS_PX
        self._cols = int(2 * (rx + pad) / self._cell_w) + 1
        self._rows = int(2 * (ry + pad) / self._cell_h) + 1
        grid_w, grid_h = self._cols * self._cell_w, self._rows * self._cell_h
        self._origin = QPointF(w / 2 - grid_w / 2, h / 2 - grid_h / 2)

        cx, cy = grid_w / 2, grid_h / 2
        self._envelope = []
        for r in range(self._rows):
            dy = ((r + 0.5) * self._cell_h - cy) / ry
            row = []
            for c in range(self._cols):
                dx = ((c + 0.5) * self._cell_w - cx) / rx
                edge = 1.0 - (dx * dx + dy * dy)
                row.append(edge ** 0.7 if edge > 0 else 0.0)
            self._envelope.append(row)

    def _step_mouse(self) -> bool:
        local = self.mapFromGlobal(QCursor.pos())
        inside = self.rect().contains(local) and self.isVisible()
        self._set_frame_rate(inside)
        if not inside:
            self._mouse = QPointF(-1000, -1000)
            self._mouse_velocity = QPointF(0, 0)
            return False
        target = QPointF(local)
        if self._mouse.x() < -500:
            self._mouse_velocity = QPointF(0, 0)
        else:
            moved = target - self._mouse
            self._mouse_velocity = self._mouse_velocity * 0.5 + moved * 0.5
        self._mouse = target
        return True

    def _set_frame_rate(self, mouse_here: bool) -> None:
        interval = self.MOUSE_FRAME_INTERVAL_MS if mouse_here else self.FRAME_INTERVAL_MS
        if self._timer.interval() != interval:
            self._timer.setInterval(interval)


    def _rows_of_text(self, t: float, mouse_active: bool) -> list:
        cols, rows = self._cols, self._rows
        cw, ch = self._cell_w, self._cell_h
        ref = self.PATTERN_PX
        ramp = self.RAMP
        top = len(ramp) - 1
        sin, cos = math.sin, math.cos


        pa, pb, pc = t * 0.8, t * 0.55, t * 1.1
        pd, pe, pf = t * 0.6, t * 0.9, t * 0.7
        xs = [c * cw / ref for c in range(cols)]
        ys = [r * ch / ref for r in range(rows)]
        ax = [sin(4.6 * x + pa) for x in xs]
        bx = [sin(7.4 * x - pb + 1.3) for x in xs]
        cx_ = [cos(11.0 * x + pc) for x in xs]
        ay = [cos(5.4 * y - pd) for y in ys]
        by = [sin(6.6 * y + pe) for y in ys]
        cy_ = [cos(9.6 * y - pf) for y in ys]

        mx, my = self._mouse.x() - self._origin.x(), self._mouse.y() - self._origin.y()
        vx, vy = self._mouse_velocity.x(), self._mouse_velocity.y()
        radius = self.MOUSE_RADIUS_PX
        sigma2 = 2.0 * (radius * 0.5) ** 2
        push = self.MOUSE_PUSH_PX
        c_lo = max(0, int((mx - radius) / cw)) if mouse_active else 0
        c_hi = min(cols, int((mx + radius) / cw) + 1) if mouse_active else 0
        r_lo = max(0, int((my - radius) / ch)) if mouse_active else 0
        r_hi = min(rows, int((my + radius) / ch) + 1) if mouse_active else 0

        lines = []
        for r in range(rows):
            env_row = self._envelope[r]
            ayr, byr, cyr = ay[r], by[r], cy_[r]
            chars = []
            near_row = r_lo <= r < r_hi
            for c in range(cols):
                value = None
                env = env_row[c]
                if near_row and c_lo <= c < c_hi:
                    px_, py_ = c * cw, r * ch
                    dx, dy = px_ - mx, py_ - my
                    d2 = dx * dx + dy * dy
                    f = math.exp(-d2 / sigma2)
                    if f > 0.02:
                        d = math.sqrt(d2) + 1e-6


                        sx = (px_ + dx / d * f * push - vx * f * 2.2) / ref
                        sy = (py_ + dy / d * f * push - vy * f * 2.2) / ref
                        v = (sin(4.6 * sx + pa) * cos(5.4 * sy - pd)
                             + 0.7 * sin(7.4 * sx - pb + 1.3) * sin(6.6 * sy + pe)
                             + 0.45 * cos(11.0 * sx + pc) * cos(9.6 * sy - pf)) / 2.15
                        v += 0.3 * f * sin(d * 0.2 - t * 7.0)
                        env = max(env, f * 0.6)
                        value = v
                if value is None:
                    value = (ax[c] * ayr + 0.7 * bx[c] * byr + 0.45 * cx_[c] * cyr) / 2.15
                level = env * (0.45 + 0.75 * (0.5 + 0.5 * value))
                index = int(level * top)
                chars.append(ramp[index if index < top else top])
            lines.append(''.join(chars))
        return lines

    def _outside_patch(self, t: float, active: bool, ascent: float) -> list:
        if not active:
            return []
        cw, ch, cols, rows = self._cell_w, self._cell_h, self._cols, self._rows
        ox, oy = self._origin.x(), self._origin.y()
        mx, my = self._mouse.x() - ox, self._mouse.y() - oy
        vx, vy = self._mouse_velocity.x(), self._mouse_velocity.y()
        radius = self.MOUSE_RADIUS_PX
        sigma2 = 2.0 * (radius * 0.5) ** 2
        push = self.MOUSE_PUSH_PX
        ref = self.PATTERN_PX
        ramp, top = self.RAMP, len(self.RAMP) - 1
        pa, pb, pc = t * 0.8, t * 0.55, t * 1.1
        pd, pe, pf = t * 0.6, t * 0.9, t * 0.7
        sin, cos = math.sin, math.cos

        c_lo, c_hi = math.floor((mx - radius) / cw), math.floor((mx + radius) / cw) + 1
        r_lo, r_hi = math.floor((my - radius) / ch), math.floor((my + radius) / ch) + 1
        out = []
        for r in range(r_lo, r_hi):
            row_inside = 0 <= r < rows
            chars, drew = [], False
            for c in range(c_lo, c_hi):
                if row_inside and 0 <= c < cols:
                    chars.append(' ')
                    continue
                px_, py_ = c * cw, r * ch
                dx, dy = px_ - mx, py_ - my
                d2 = dx * dx + dy * dy
                f = math.exp(-d2 / sigma2)
                if f <= 0.02:
                    chars.append(' ')
                    continue
                d = math.sqrt(d2) + 1e-6
                sx = (px_ + dx / d * f * push - vx * f * 2.2) / ref
                sy = (py_ + dy / d * f * push - vy * f * 2.2) / ref
                v = (sin(4.6 * sx + pa) * cos(5.4 * sy - pd)
                     + 0.7 * sin(7.4 * sx - pb + 1.3) * sin(6.6 * sy + pe)
                     + 0.45 * cos(11.0 * sx + pc) * cos(9.6 * sy - pf)) / 2.15
                v += 0.3 * f * sin(d * 0.2 - t * 7.0)
                index = int(f * 0.6 * (0.45 + 0.75 * (0.5 + 0.5 * v)) * top)
                char = ramp[index if index < top else top]
                drew = drew or char != ' '
                chars.append(char)
            if drew:
                out.append((ox + c_lo * cw, oy + r * ch + ascent, ''.join(chars)))
        return out


    def _background(self) -> QPixmap:
        w, h = self.width(), self.height()
        dpr = self.devicePixelRatioF()
        key = (w, h, dpr)
        if key == self._bg_key:
            return self._bg
        self._bg_key = key

        pixmap = QPixmap(max(1, int(w * dpr)), max(1, int(h * dpr)))
        pixmap.setDevicePixelRatio(dpr)
        painter = QPainter(pixmap)
        gradient = QRadialGradient(w * 0.5, h * 0.5, math.hypot(w, h) * 0.5)
        gradient.setColorAt(0.0, QColor(self.BG_CENTER))
        gradient.setColorAt(1.0, QColor(self.BG_EDGE))
        painter.fillRect(QRect(0, 0, w, h), gradient)

        if self._noise.isNull() or self._noise.devicePixelRatio() != dpr:
            rng = random.Random(7)
            tile = QImage(128, 128, QImage.Format_ARGB32)
            for y in range(128):
                for x in range(128):
                    tile.setPixel(x, y, (rng.randint(0, 3) << 24) | 0xFFFFFF)
            self._noise = QPixmap.fromImage(tile)
            self._noise.setDevicePixelRatio(dpr)
        painter.drawTiledPixmap(QRect(0, 0, w, h), self._noise)
        painter.end()
        self._bg = pixmap
        return pixmap

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()

        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), 10, 10)
        painter.setClipPath(clip)

        painter.drawPixmap(0, 0, self._background())

        if self._pool_opacity <= 0.0 or w < 20 or h < 20:
            return
        key = (w, h)
        if key != self._grid_key:
            self._grid_key = key
            self._build_grid()

        t = self._clock.elapsed() / 1000.0 * self.SPEED
        mouse_active = self._step_mouse()
        lines = self._rows_of_text(t, mouse_active)

        painter.setFont(self._font)
        color = QColor(self.POOL_COLOR)
        color.setAlphaF(0.5 * self._pool_opacity)
        painter.setPen(color)
        metrics = QFontMetricsF(self._font)
        for r, line in enumerate(lines):
            painter.drawText(QPointF(self._origin.x(), self._origin.y() + r * self._cell_h + metrics.ascent()), line)
        for x, baseline, text in self._outside_patch(t, mouse_active, metrics.ascent()):
            painter.drawText(QPointF(x, baseline), text)
