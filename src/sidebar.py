from typing import Optional

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QAbstractItemView, QAbstractButton, QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QMenu, QStackedWidget,
    QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from src import animation as anim
from src.fonts import editor_font_family
from src.icons import draw_icon

THUMB_WIDTH = 124
PAGE_ROLE = Qt.UserRole + 1
PIXMAP_ROLE = Qt.UserRole + 2


class _TabButton(QAbstractButton):
    def __init__(self, icon, tip, parent=None):
        super().__init__(parent)
        self._icon = icon
        self._hover = 0.0
        self._anim = None
        self.setCheckable(True)
        self.setToolTip(tip)
        self.setFixedSize(34, 30)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def enterEvent(self, event):
        self._to(1.0)

    def leaveEvent(self, event):
        self._to(0.0)

    def _to(self, target):
        anim.cancel(self._anim)
        self._anim = anim.animate(self, self._hover, target, 80, self._set)

    def _set(self, value):
        self._hover = value
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        if self.isChecked():
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor('#2D2D2D'))
            painter.drawRoundedRect(rect, 7, 7)
        elif self._hover > 0:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, int(20 * self._hover)))
            painter.drawRoundedRect(rect, 7, 7)
        draw_icon(painter, self._icon, QRectF(self.rect()).adjusted(7, 5, -7, -5), '#FFFFFF' if self.isChecked() else '#9A9AA4')


class _ThumbDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        pix = index.data(PIXMAP_ROLE)
        height = int(pix.height() / pix.devicePixelRatio()) if pix is not None else int(THUMB_WIDTH * 1.35)
        return QSize(option.rect.width(), height + 38)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        rect = option.rect.adjusted(8, 4, -8, -4)
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        if selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor('#2D2D2D'))
            painter.drawRoundedRect(QRectF(rect), 8, 8)
        elif hover:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor('#222222'))
            painter.drawRoundedRect(QRectF(rect), 8, 8)
        pix = index.data(PIXMAP_ROLE)
        page = index.data(PAGE_ROLE)
        top = rect.top() + 8
        if pix is not None:
            w = pix.width() / pix.devicePixelRatio()
            h = pix.height() / pix.devicePixelRatio()
            x = rect.left() + (rect.width() - w) / 2
            target = QRectF(x, top, w, h)
            painter.setPen(QPen(QColor('#0078D7' if selected else '#3C3C3C'), 2 if selected else 1))
            painter.setBrush(QColor('#FFFFFF'))
            painter.drawRect(target)
            painter.drawPixmap(target.toRect(), pix)
            top += h
        else:
            h = THUMB_WIDTH * 1.35
            painter.setPen(QPen(QColor('#3C3C3C'), 1))
            painter.setBrush(QColor('#202020'))
            painter.drawRect(QRectF(rect.left() + (rect.width() - THUMB_WIDTH) / 2, top, THUMB_WIDTH, h))
            top += h
        font = QFont(editor_font_family())
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(QColor('#FFFFFF' if selected else '#9A9AA4'))
        painter.drawText(QRectF(rect.left(), top + 4, rect.width(), 22), Qt.AlignCenter, str(page + 1))
        painter.restore()


class Sidebar(QFrame):
    pageActivated = pyqtSignal(int)
    reordered = pyqtSignal(list)
    action = pyqtSignal(str, list)
    commentActivated = pyqtSignal(int, int)

    WIDTH = 190

    def __init__(self, doc, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.setObjectName('Sidebar')
        self.setFixedWidth(self.WIDTH)
        self._pending = []
        self._epoch = -1
        self._current = 0
        self._silent = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 6, 4, 6)
        layout.setSpacing(4)
        head = QHBoxLayout()
        head.setContentsMargins(6, 0, 6, 0)
        head.setSpacing(2)
        self.tab_buttons = []
        for i, (icon, tip) in enumerate((('pages', 'Pages'), ('outline', 'Bookmarks'), ('comments', 'Comments'))):
            button = _TabButton(icon, tip)
            button.clicked.connect(lambda _c, n=i: self.set_tab(n))
            head.addWidget(button)
            self.tab_buttons.append(button)
        head.addStretch(1)
        layout.addLayout(head)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)

        self.thumbs = QListWidget()
        self.thumbs.setObjectName('Thumbnails')
        self.thumbs.setItemDelegate(_ThumbDelegate(self.thumbs))
        self.thumbs.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.thumbs.setDragDropMode(QAbstractItemView.InternalMove)
        self.thumbs.setDefaultDropAction(Qt.MoveAction)
        self.thumbs.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.thumbs.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.thumbs.setFrameShape(QFrame.NoFrame)
        self.thumbs.setMouseTracking(True)
        self.thumbs.setStyleSheet('QListWidget { background: transparent; border: none; outline: 0; }')
        self.thumbs.setContextMenuPolicy(Qt.CustomContextMenu)
        self.thumbs.customContextMenuRequested.connect(self._thumb_menu)
        self.thumbs.itemClicked.connect(lambda item: self.pageActivated.emit(item.data(PAGE_ROLE)))
        self.thumbs.model().rowsMoved.connect(self._rows_moved)
        self.stack.addWidget(self.thumbs)

        self.outline = QListWidget()
        self.outline.setObjectName('Outline')
        self.outline.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.outline.itemClicked.connect(lambda item: self.pageActivated.emit(item.data(PAGE_ROLE)))
        self.stack.addWidget(self.outline)

        self.comments = QListWidget()
        self.comments.setObjectName('Comments')
        self.comments.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.comments.itemClicked.connect(lambda item: self.commentActivated.emit(item.data(PAGE_ROLE), item.data(Qt.UserRole)))
        self.stack.addWidget(self.comments)

        self._timer = QTimer(self)
        self._timer.setInterval(8)
        self._timer.timeout.connect(self._render_batch)
        self.set_tab(0)

    def set_tab(self, index):
        for i, button in enumerate(self.tab_buttons):
            button.setChecked(i == index)
        self.stack.setCurrentIndex(index)
        if index == 1:
            self.refresh_outline()
        elif index == 2:
            self.refresh_comments()

    def refresh(self):
        self.refresh_thumbs()
        if self.stack.currentIndex() == 1:
            self.refresh_outline()
        elif self.stack.currentIndex() == 2:
            self.refresh_comments()

    def refresh_thumbs(self):
        self._silent = True
        self.thumbs.clear()
        self._pending = []
        for i in range(self.doc.page_count()):
            item = QListWidgetItem()
            item.setData(PAGE_ROLE, i)
            width, height = self.doc.view_size(i)
            item.setSizeHint(QSize(self.WIDTH - 20, int(THUMB_WIDTH * height / max(1, width)) + 38))
            self.thumbs.addItem(item)
            self._pending.append(i)
        self._silent = False
        self._epoch = self.doc.epoch
        self._timer.start()
        self.select_page(self._current, scroll=False)

    def refresh_page(self, index):
        if 0 <= index < self.thumbs.count() and index not in self._pending:
            self._pending.insert(0, index)
            self._timer.start()

    def _render_batch(self):
        for _ in range(3):
            if not self._pending:
                self._timer.stop()
                return
            index = self._pending.pop(0)
            if index >= self.thumbs.count():
                continue
            width, height = self.doc.view_size(index)
            scale = THUMB_WIDTH / max(1.0, width)
            dpr = self.devicePixelRatioF()
            try:
                pix = self.doc.pixmap(index, scale * dpr)
            except Exception:
                continue
            image = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
            pixmap = QPixmap.fromImage(image)
            pixmap.setDevicePixelRatio(dpr)
            item = self.thumbs.item(index)
            item.setData(PIXMAP_ROLE, pixmap)
        self.thumbs.viewport().update()

    def select_page(self, index, scroll=True):
        self._current = index
        if 0 <= index < self.thumbs.count():
            self._silent = True
            self.thumbs.clearSelection()
            item = self.thumbs.item(index)
            item.setSelected(True)
            self.thumbs.setCurrentItem(item)
            if scroll:
                self.thumbs.scrollToItem(item, QAbstractItemView.EnsureVisible)
            self._silent = False

    def selected_pages(self):
        pages = sorted(self.thumbs.row(i) for i in self.thumbs.selectedItems())
        return pages or [self._current]

    def _rows_moved(self, *_args):
        if self._silent:
            return
        order = [self.thumbs.item(i).data(PAGE_ROLE) for i in range(self.thumbs.count())]
        if order != list(range(len(order))):
            self.reordered.emit(order)

    def _thumb_menu(self, pos):
        item = self.thumbs.itemAt(pos)
        if item is not None and not item.isSelected():
            self.thumbs.clearSelection()
            item.setSelected(True)
        pages = self.selected_pages()
        menu = QMenu(self)
        for label, name in (('Rotate Right', 'rotate-right'), ('Rotate Left', 'rotate-left'), (None, None),
                            ('Duplicate', 'duplicate'), ('Insert Blank Page After', 'blank'), ('Extract Pages', 'extract'), (None, None),
                            ('Delete', 'delete')):
            if label is None:
                menu.addSeparator()
                continue
            act = menu.addAction(label)
            act.triggered.connect(lambda _c, n=name: self.action.emit(n, pages))
        menu.exec_(self.thumbs.viewport().mapToGlobal(pos))

    def refresh_outline(self):
        self.outline.clear()
        toc = self.doc.toc()
        if not toc:
            item = QListWidgetItem('No bookmarks')
            item.setFlags(Qt.NoItemFlags)
            self.outline.addItem(item)
            return
        for level, title, page in toc:
            item = QListWidgetItem(('    ' * (max(1, level) - 1)) + (title or 'Untitled'))
            item.setData(PAGE_ROLE, max(0, page - 1))
            item.setToolTip(f'Page {page}')
            self.outline.addItem(item)

    def refresh_comments(self):
        self.comments.clear()
        notes = self.doc.all_annotations()
        if not notes:
            item = QListWidgetItem('No comments or markup')
            item.setFlags(Qt.NoItemFlags)
            self.comments.addItem(item)
            return
        labels = {'Text': 'Comment', 'Highlight': 'Highlight', 'Underline': 'Underline', 'StrikeOut': 'Strikethrough', 'Ink': 'Drawing',
                  'Square': 'Rectangle', 'Circle': 'Ellipse', 'Line': 'Line', 'FreeText': 'Text', 'Squiggly': 'Squiggly'}
        for a in notes:
            text = a['content'].strip().replace('\n', ' ')
            title = labels.get(a['type'], a['type'])
            item = QListWidgetItem(f'{title} · p.{a["page"] + 1}' + (f'\n{text[:80]}' if text else ''))
            item.setData(PAGE_ROLE, a['page'])
            item.setData(Qt.UserRole, a['xref'])
            self.comments.addItem(item)
