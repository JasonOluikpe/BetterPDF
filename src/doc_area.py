from typing import Optional

from PyQt5.QtCore import QPoint, QRect, Qt, pyqtSignal
from PyQt5.QtGui import QResizeEvent
from PyQt5.QtWidgets import QSizePolicy, QSplitter, QVBoxLayout, QWidget

from src import animation as anim
from src.pdfdoc import PDFDocument
from src.view import DocumentView
from src.welcome import WelcomeScreen


class DocArea(QWidget):
    viewAdded = pyqtSignal(object)
    viewRemoved = pyqtSignal(object)
    currentChanged = pyqtSignal(object)
    geometryChanged = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('Display')
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.views: list = []
        self.current: Optional[DocumentView] = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(6)
        self.splitter.setVisible(False)
        self.splitter.splitterMoved.connect(lambda *_: self.geometryChanged.emit())
        self._layout.addWidget(self.splitter, 1)
        self.homepage = WelcomeScreen()
        self._layout.addWidget(self.homepage, 1)
        self._set_editing(False)

    def _fade_out(self, view):
        if anim.ms(anim.EDITOR_FADE_OUT_MS) <= 0 or not view.isVisible():
            return
        anim.Ghost(self, view.grab_for_fade(), QRect(view.mapTo(self, QPoint(0, 0)), view.size()), anim.EDITOR_FADE_OUT_MS)

    def open_view(self, doc: PDFDocument) -> DocumentView:
        view = DocumentView(doc)
        view.focusIn.connect(self._on_view_focus)
        if len(self.views) < 2:
            self.views.append(view)
            self.splitter.addWidget(view)
            if len(self.views) == 2:
                size = max(1, self.width() // 2)
                self.splitter.setSizes([size, size])
        else:
            index = self.views.index(self.current) if self.current in self.views else 0
            old = self.views[index]
            self.viewRemoved.emit(old)
            self._fade_out(old)
            self.splitter.replaceWidget(index, view)
            old.deleteLater()
            self.views[index] = view
        self.current = view
        self._show_views()
        anim.Veil(view, anim.WINDOW_BG, anim.EDITOR_FADE_IN_MS)
        view.canvas.setFocus()
        self.viewAdded.emit(view)
        self.currentChanged.emit(view)
        self.geometryChanged.emit()
        return view

    def close_current(self):
        view = self.current
        if view is None or view not in self.views:
            return
        index = self.views.index(view)
        self.viewRemoved.emit(view)
        self._fade_out(view)
        view.hide()
        view.setParent(None)
        view.deleteLater()
        self.views.pop(index)
        if self.views:
            nxt = self.views[min(index, len(self.views) - 1)]
            self.current = nxt
            self._show_views()
            if len(self.views) == 1:
                self.splitter.setSizes([1])
            nxt.canvas.setFocus()
        else:
            self.current = None
            self._show_homepage()
        self.currentChanged.emit(self.current)
        self.geometryChanged.emit()

    def focus(self, index):
        if 0 <= index < len(self.views):
            self.current = self.views[index]
            self.current.canvas.setFocus()
            self.currentChanged.emit(self.current)

    def find_view(self, path):
        for view in self.views:
            if view.doc.path == path:
                return view
        return None

    def _on_view_focus(self, view):
        if view in self.views and view is not self.current:
            self.current = view
            self.currentChanged.emit(view)

    def _show_homepage(self):
        self.splitter.hide()
        self.homepage.show()
        anim.Veil(self.homepage, anim.WINDOW_BG, anim.EDITOR_FADE_IN_MS)
        self._set_editing(False)

    def _show_views(self):
        self.homepage.hide()
        self.splitter.show()
        self._set_editing(True)

    def _set_editing(self, editing):
        if self.property('editing') == editing:
            return
        self.setProperty('editing', editing)
        style = self.style()
        if style is not None:
            style.unpolish(self)
            style.polish(self)
        self._layout.activate()
        self.update()

    def resizeEvent(self, event: Optional[QResizeEvent]):
        super().resizeEvent(event)
        self.geometryChanged.emit()
