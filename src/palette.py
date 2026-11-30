from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from PyQt5.QtCore import QEasingCurve, QEvent, QObject, QRect, QSize, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt5.QtWidgets import (
    QApplication, QFrame, QLineEdit, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QVBoxLayout,
)

from src import animation as anim
from src.fonts import editor_font_family

ROW_HEIGHT = 32
VISIBLE_ROWS = 8
MAX_ROWS = 200


@dataclass
class Command:
    name: str
    action: Callable
    shortcut: str = ''
    category: str = ''
    enabled: Callable = field(default=lambda: True)


@dataclass
class Row:
    name: str
    folder: str = ''
    label: str = ''
    action: Optional[Callable] = None
    name_hits: frozenset = frozenset()
    folder_hits: frozenset = frozenset()
    separator: bool = False
    path: Optional[Path] = None


def fuzzy_match(query: str, text: str) -> Optional[tuple]:
    q = query.lower().replace(' ', '')
    if not q:
        return 0, []
    lowered = text.lower()
    best = None
    start = lowered.find(q[0])
    while start != -1:
        positions, cursor = [], start
        for ch in q:
            found = lowered.find(ch, cursor)
            if found == -1:
                positions = []
                break
            positions.append(found)
            cursor = found + 1
        if not positions:
            break
        score, previous = 0, -2
        for pos in positions:
            score += 10
            if pos == previous + 1:
                score += 15
            if pos == 0 or text[pos - 1] in '/._- ' or (text[pos - 1].islower() and text[pos].isupper()):
                score += 12
            if pos == 0:
                score += 10
            if previous >= 0 and pos > previous + 1:
                score -= min(pos - previous - 1, 6)
            previous = pos
        if best is None or score > best[0]:
            best = (score, positions)
        start = lowered.find(q[0], start + 1)
    return best


class _RowDelegate(QStyledItemDelegate):
    BG_SELECTED = QColor('#04395E')
    BG_HOVER = QColor('#2A2D2E')

    def sizeHint(self, option, index) -> QSize:
        row = index.data(Qt.UserRole)
        return QSize(option.rect.width(), ROW_HEIGHT + (1 if row.separator else 0))

    @staticmethod
    def _runs(text, hits):
        runs = []
        for i, ch in enumerate(text):
            hit = i in hits
            if runs and runs[-1][1] == hit:
                runs[-1][0] += ch
            else:
                runs.append([ch, hit])
        return runs

    def paint(self, painter: QPainter, option, index) -> None:
        row: Row = index.data(Qt.UserRole)
        rect: QRect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        if row.separator:
            painter.setPen(QColor('#454545'))
            painter.drawLine(rect.left(), rect.top(), rect.right(), rect.top())
            rect = rect.adjusted(0, 1, 0, 0)
        if option.state & QStyle.State_Selected:
            painter.fillRect(rect, self.BG_SELECTED)
        elif option.state & QStyle.State_MouseOver:
            painter.fillRect(rect, self.BG_HOVER)
        normal = QFont(option.font)
        bold = QFont(option.font)
        bold.setBold(True)
        small = QFont(option.font)
        small.setPointSizeF(max(8.0, option.font.pointSizeF() - 1.5))
        fm = QFontMetrics(normal)
        baseline = rect.top() + (rect.height() + fm.ascent() - fm.descent()) // 2
        x = rect.left() + 14
        right = rect.right() - 12
        if row.label:
            painter.setFont(small)
            painter.setPen(QColor('#9D9D9D'))
            width = QFontMetrics(small).horizontalAdvance(row.label)
            painter.drawText(right - width, baseline, row.label)
            right -= width + 12
        painter.setClipRect(QRect(rect.left(), rect.top(), max(0, right - rect.left()), rect.height()))
        text, hit = QColor('#CCCCCC'), QColor('#4FA3FF')
        for chunk, is_hit in self._runs(row.name, row.name_hits):
            font = bold if is_hit else normal
            painter.setFont(font)
            painter.setPen(hit if is_hit else text)
            painter.drawText(x, baseline, chunk)
            x += QFontMetrics(font).horizontalAdvance(chunk)
        if row.folder:
            x += 10
            dim = QColor('#8B8B8B')
            for chunk, is_hit in self._runs(row.folder, row.folder_hits):
                font = bold if is_hit else small
                painter.setFont(font)
                painter.setPen(hit if is_hit else dim)
                painter.drawText(x, baseline, chunk)
                x += QFontMetrics(font).horizontalAdvance(chunk)
        painter.restore()


class Palette(QFrame):
    def __init__(self, window) -> None:
        super().__init__(window)
        self._window = window
        self._commands: list = []
        self._recent: list = []
        self._open_recent: Optional[Callable] = None
        self._goto: Optional[Callable] = None
        self._page_count = 0
        self._page_target = None
        self._closing = False
        self._slide = 1.0
        self._slide_anim = None
        self.setObjectName('QuickOpen')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(
            '#QuickOpen { background: #252526; border: 1px solid #454545; border-radius: 8px; }'
            '#QuickOpen QLineEdit { background: #3C3C3C; color: #CCCCCC; border: 1px solid #0078D7;'
            ' border-radius: 4px; padding: 5px 8px; selection-background-color: #0078D7; }'
            '#QuickOpen QListWidget { background: transparent; border: none; outline: 0; }'
        )
        font = QFont(editor_font_family())
        font.setPixelSize(14)
        self._lift = anim.LiftEffect(self, radius=8, blur=24, drop=9, strength=0.7)
        self.setGraphicsEffect(self._lift)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)
        self.input = QLineEdit()
        self.input.setFont(font)
        self.input.setPlaceholderText('Search actions and recent files (add :12 to jump to a page)')
        self.input.textChanged.connect(self._refresh)
        self.input.installEventFilter(self)
        layout.addWidget(self.input)
        self.list = QListWidget()
        self.list.setFont(font)
        self.list.setItemDelegate(_RowDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.itemClicked.connect(lambda _item: self._choose())
        layout.addWidget(self.list)
        self.hide()

    def configure(self, commands, recent, open_recent, goto):
        self._commands = commands
        self._recent = recent
        self._open_recent = open_recent
        self._goto = goto

    def open_palette(self, page_count: int, prefill: str = '') -> None:
        self._page_count = page_count
        self.reposition()
        self.input.blockSignals(True)
        self.input.setText(prefill)
        self.input.blockSignals(False)
        self._refresh()
        self._slide = 0.0
        self._place()
        self.show()
        self.raise_()
        self.input.setFocus()
        self._animate(True)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def close_palette(self, restore_focus: bool = True) -> None:
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self._animate(False)
        if restore_focus:
            view = getattr(self._window.tabs, 'current', None)
            if view is not None:
                view.canvas.setFocus()

    def reposition(self) -> None:
        width = max(420, min(640, int(self._window.width() * 0.55)))
        self.setFixedWidth(min(width, max(200, self._window.width() - 24)))
        self.adjustSize()
        self._place()

    def _place(self) -> None:
        drop = int(round((1.0 - self._slide) * anim.QUICK_OPEN_SLIDE_PX))
        self.move((self._window.width() - self.width()) // 2, 16 - drop)

    def _animate(self, show: bool) -> None:
        anim.cancel(self._slide_anim)
        self._closing = not show
        start = self._slide

        def frame(p: float) -> None:
            self._slide = p
            self._lift.set_opacity(p)
            self._place()

        def done() -> None:
            self._slide_anim = None
            self._lift.set_opacity(1.0 if show else 0.0)
            if not show:
                self._closing = False
                self.hide()

        self._slide_anim = anim.animate(
            self, start, 1.0 if show else 0.0,
            anim.QUICK_OPEN_MS if show else anim.QUICK_OPEN_MS * 0.7, frame, done,
            QEasingCurve.OutCubic if show else QEasingCurve.InCubic,
        )

    def _rank(self, query: str) -> list:
        rows = []
        if not query.strip():
            for path in self._recent[:4]:
                rows.append(Row(path.name, str(path.parent), 'recent', (lambda p=path: self._open_recent(p)), path=path))
            first = True
            for cmd in self._commands:
                if not cmd.enabled():
                    continue
                rows.append(Row(cmd.name, cmd.category, cmd.shortcut, cmd.action, separator=first and bool(rows)))
                first = False
            return rows[:MAX_ROWS]
        scored = []
        for cmd in self._commands:
            if not cmd.enabled():
                continue
            name = fuzzy_match(query, cmd.name)
            cat = fuzzy_match(query, cmd.category) if cmd.category else None
            if name is None and cat is None:
                continue
            score = (name[0] if name else 0) * 2 + (cat[0] if cat else 0) // 2
            scored.append((score, Row(cmd.name, cmd.category, cmd.shortcut, cmd.action,
                                      frozenset(name[1]) if name else frozenset(), frozenset(cat[1]) if cat else frozenset())))
        for path in self._recent:
            m = fuzzy_match(query, path.name)
            if m is not None:
                scored.append((m[0] * 2 - 4, Row(path.name, str(path.parent), 'recent', (lambda p=path: self._open_recent(p)), frozenset(m[1]), path=path)))
        scored.sort(key=lambda item: -item[0])
        return [r for _s, r in scored[:MAX_ROWS]]

    def _refresh(self, *_args) -> None:
        text = self.input.text().strip()
        self._page_target = None
        if text.startswith(':'):
            digits = text[1:].strip()
            if digits.isdigit() and self._page_count:
                target = max(1, min(int(digits), self._page_count))
                self._page_target = target
                rows = [Row(f'Go to page {target}', f'of {self._page_count}')]
            else:
                rows = [Row('Type a page number to go to')]
        else:
            rows = self._rank(text)
        self.list.clear()
        for row in rows:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, row)
            item.setSizeHint(QSize(0, ROW_HEIGHT + (1 if row.separator else 0)))
            self.list.addItem(item)
        if rows:
            self.list.setCurrentRow(0)
        else:
            empty = QListWidgetItem()
            empty.setData(Qt.UserRole, Row('No matching actions'))
            empty.setFlags(Qt.NoItemFlags)
            self.list.addItem(empty)
        shown = min(max(self.list.count(), 1), VISIBLE_ROWS)
        self.list.setFixedHeight(shown * ROW_HEIGHT + 2)
        self.adjustSize()

    def _move(self, step: int) -> None:
        count = self.list.count()
        if count == 0 or not (self.list.item(0).flags() & Qt.ItemIsSelectable):
            return
        row = self.list.currentRow()
        row = (row + step) % count if abs(step) == 1 else max(0, min(count - 1, row + step))
        self.list.setCurrentRow(row)
        self.list.scrollToItem(self.list.currentItem())

    def _choose(self) -> None:
        item = self.list.currentItem()
        if item is None or not (item.flags() & Qt.ItemIsSelectable):
            return
        row: Row = item.data(Qt.UserRole)
        target = self._page_target
        self.close_palette(restore_focus=False)
        if target is not None and self._goto is not None:
            self._goto(target - 1)
        elif row.action is not None:
            row.action()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        kind = event.type()
        if watched is self.input and kind == QEvent.KeyPress:
            key = event.key()
            if key == Qt.Key_Escape:
                self.close_palette()
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                self._choose()
                return True
            if key == Qt.Key_Down:
                self._move(1)
                return True
            if key == Qt.Key_Up:
                self._move(-1)
                return True
            if key == Qt.Key_PageDown:
                self._move(VISIBLE_ROWS)
                return True
            if key == Qt.Key_PageUp:
                self._move(-VISIBLE_ROWS)
                return True
            if key == Qt.Key_P and event.modifiers() & Qt.ControlModifier:
                self._move(1)
                return True
        elif kind == QEvent.MouseButtonPress and self.isVisible() and not self._closing:
            target = watched if isinstance(watched, QObject) else None
            while target is not None:
                if target is self:
                    return False
                target = target.parent()
            self.close_palette(restore_focus=False)
        return False
