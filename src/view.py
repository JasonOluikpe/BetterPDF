from typing import Optional

from PyQt5.QtCore import QEasingCurve, QPoint, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QKeySequence
from PyQt5.QtWidgets import QHBoxLayout, QLineEdit, QShortcut, QWidget

from src import animation as anim
from src.canvas import PageCanvas
from src.dock import ToolDock, ToolOptions
from src.pdfdoc import PDFDocument
from src.sidebar import Sidebar


class FindBar(QLineEdit):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.setObjectName('FindBar')
        self.setFixedSize(400, 40)
        self.setPlaceholderText('Find')
        self.pose = [0.0, 0.0]
        self.lift = anim.LiftEffect(self, radius=8)
        self.setGraphicsEffect(self.lift)
        self._shake = None
        self._closing = False
        self.returnPressed.connect(lambda: self.find(True))
        previous = QShortcut(QKeySequence('Shift+Return'), self)
        previous.setContext(Qt.WidgetWithChildrenShortcut)
        previous.activated.connect(lambda: self.find(False))
        escape = QShortcut(QKeySequence('Escape'), self)
        escape.setContext(Qt.WidgetWithChildrenShortcut)
        escape.activated.connect(self.dismiss)
        self.textChanged.connect(self._text_changed)
        self.place()
        self.show()
        self.raise_()
        self.setFocus()
        self._slide_in()

    def place(self):
        canvas = self.view.canvas
        x = max(8, canvas.x() + canvas.width() - self.width() - 16) + int(round(self.pose[0]))
        y = canvas.y() + 12 + int(round(self.pose[1]))
        if self.pos() != QPoint(x, y):
            self.move(x, y)

    def _glow(self, color, duration=anim.FIND_GLOW_MS):
        def frame(t):
            try:
                self.lift.set_glow(1.0 - anim.ease_out(t), color)
            except RuntimeError:
                pass

        anim.animate(self, 0.0, 1.0, duration, frame, None, QEasingCurve.Linear)

    def _slide_in(self):
        rise = anim.anticipate(pull=0.16, over=0.07)
        travel = anim.FIND_BAR_SLIDE_PX

        def frame(t):
            self.pose[0] = (1.0 - anim.ease_out(t)) * travel * 0.5
            self.pose[1] = -(1.0 - rise(t)) * travel
            self.lift.set_opacity(anim.ease_out(min(1.0, t * 2.2)))
            self.place()

        def done():
            self.pose[:] = [0.0, 0.0]
            self.lift.set_opacity(1.0)
            self.place()
            self._glow(anim.ACCENT)

        frame(0.0)
        anim.animate(self, 0.0, 1.0, anim.FIND_BAR_MS, frame, done, QEasingCurve.Linear)

    def dismiss(self):
        if self._closing:
            return
        self._closing = True
        self.setEnabled(False)
        self.view.find_bar = None
        self.view.canvas.clear_search()
        self.view.canvas.setFocus()

        def frame(t):
            self.pose[1] = -anim.ease_in(t) * anim.FIND_BAR_SLIDE_PX * 0.6
            self.lift.set_opacity(1.0 - anim.ease_in(t))
            self.place()

        def done():
            self.hide()
            self.deleteLater()

        anim.animate(self, 0.0, 1.0, anim.FIND_BAR_OUT_MS, frame, done, QEasingCurve.Linear)

    def _text_changed(self, text):
        self.view.canvas.set_search(text)
        if text:
            self.view.canvas.find(text, True)

    def find(self, forward=True):
        text = self.text()
        canvas = self.view.canvas
        if not text:
            canvas.clear_search()
            return
        if not canvas.find(text, forward):
            self._shake_head()

    def _shake_head(self):
        wiggle = anim.shake(3.0)
        anim.cancel(self._shake)

        def frame(t):
            self.pose[0] = wiggle(t) * anim.SHAKE_PX
            self.place()

        def done():
            self.pose[0] = 0.0
            self.place()

        self._glow(anim.DANGER, anim.SHAKE_MS)
        self._shake = anim.animate(self, 0.0, 1.0, anim.SHAKE_MS, frame, done, QEasingCurve.Linear)


class DocumentView(QWidget):
    focusIn = pyqtSignal(object)
    messageRequested = pyqtSignal(str, int)
    positionChanged = pyqtSignal()
    modifiedChanged = pyqtSignal()
    signatureRequested = pyqtSignal()
    imageRequested = pyqtSignal(int, object)

    def __init__(self, doc: PDFDocument, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.find_bar: Optional[FindBar] = None
        self.canvas = PageCanvas(doc, self)
        self.sidebar = Sidebar(doc, self)
        self.sidebar_slider = None
        self.dock = ToolDock(self)
        self.options = ToolOptions(self)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.sidebar, 0)
        layout.addWidget(self.canvas, 1)
        self.sidebar.hide()
        self.sidebar_slider = anim.PanelSlider(self.sidebar, horizontal=True)
        self.dock.toolPicked.connect(self.canvas.set_tool)
        self.canvas.toolChanged.connect(self._tool_changed)
        self.canvas.pageChanged.connect(self._page_changed)
        self.canvas.zoomChanged.connect(lambda _z: self.positionChanged.emit())
        self.canvas.message.connect(self.messageRequested)
        self.canvas.modified.connect(self._modified)
        self.canvas.structureChanged.connect(self._structure_changed)
        self.canvas.needSignature.connect(self.signatureRequested)
        self.canvas.needImage.connect(self.imageRequested)
        self.canvas.focused.connect(lambda: self.focusIn.emit(self))
        self.canvas.editingChanged.connect(lambda _e: self.positionChanged.emit())
        self.options.colorPicked.connect(self._color_picked)
        self.options.widthPicked.connect(self._width_picked)
        self.sidebar.pageActivated.connect(lambda p: self.canvas.go_to(p))
        self.sidebar.reordered.connect(self._reordered)
        self.sidebar.commentActivated.connect(self._comment_activated)
        self.sidebar.refresh()
        self._place_floating()

    def toggle_sidebar(self):
        if self.sidebar_slider.is_open:
            self.sidebar_slider.hide(self._after_sidebar)
        else:
            self.sidebar.refresh()
            self.sidebar_slider.show(Sidebar.WIDTH, self._after_sidebar)

    def show_sidebar_tab(self, index):
        self.sidebar.set_tab(index)
        if not self.sidebar_slider.is_open:
            self.sidebar_slider.show(Sidebar.WIDTH, self._after_sidebar)

    def _after_sidebar(self):
        self._place_floating()
        if self.canvas.fit_mode:
            self.canvas.reload()

    def _place_floating(self):
        canvas = self.canvas
        cx = canvas.x() + canvas.width() // 2
        bottom = canvas.y() + canvas.height()
        self.dock.move(cx - self.dock.width() // 2, bottom - self.dock.height() - 18)
        self.options.move(cx - self.options.width() // 2, self.dock.y() - self.options.height() - 10)
        self.dock.raise_()
        self.options.raise_()
        if self.find_bar is not None:
            self.find_bar.place()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_floating()

    def showEvent(self, event):
        super().showEvent(event)
        self._place_floating()

    def _tool_changed(self, tool):
        self.dock.set_tool(tool)
        self._refresh_options()
        self.positionChanged.emit()

    def _refresh_options(self):
        tool = self.canvas.tool
        if ToolOptions.wants(tool):
            self.options.configure(tool, QColor.fromRgbF(*self.canvas.tool_color(tool)), self.canvas.stroke_width)
            if not self.options.isVisible():
                self.options.show()
                self.options._lift.set_opacity(0.0)
                anim.animate(self.options, 0.0, 1.0, anim.QUICK_OPEN_MS, self.options._lift.set_opacity)
            self._place_floating()
        else:
            self.options.hide()

    def _color_picked(self, color):
        tool = self.canvas.tool
        self.canvas.set_tool_color(tool, color)
        self._refresh_options()

    def _width_picked(self, width):
        self.canvas.stroke_width = width
        self._refresh_options()

    def _page_changed(self, page):
        self.sidebar.select_page(page)
        self.positionChanged.emit()

    def _modified(self):
        for page in self.canvas.visible_pages():
            self.sidebar.refresh_page(page)
        if self.sidebar.stack.currentIndex() == 2:
            self.sidebar.refresh_comments()
        self.modifiedChanged.emit()

    def _structure_changed(self):
        self.sidebar.refresh()
        self.positionChanged.emit()
        self.modifiedChanged.emit()

    def _reordered(self, order):
        self.canvas.commit_overlays()
        self.doc.reorder(order)
        self.canvas.structure_changed()

    def _comment_activated(self, page, xref):
        for a in self.doc.annotations(page):
            if a['xref'] == xref:
                self.canvas.go_to_rect(page, a['rect'])
                self.canvas.flash(page, a['rect'])
                return

    def open_find(self):
        if self.find_bar is not None:
            self.find_bar.setFocus()
            self.find_bar.selectAll()
            return
        self.find_bar = FindBar(self)

    def toggle_find(self):
        if self.find_bar is not None:
            self.find_bar.dismiss()
        else:
            self.open_find()

    def position_text(self):
        count = self.doc.page_count()
        zoom = int(round(self.canvas.zoom * 100))
        return f'Page {self.canvas.current_page + 1} / {count}   {zoom}%'

    def grab_for_fade(self):
        return self.grab()
