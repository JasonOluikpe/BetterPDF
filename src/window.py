from pathlib import Path
from typing import Optional

from PyQt5.QtCore import QPointF, QSettings, Qt, QTimer
from PyQt5.QtGui import QCloseEvent, QColor, QImage, QKeySequence, QPainter, QResizeEvent
from PyQt5.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLineEdit,
    QMainWindow, QMessageBox, QShortcut, QVBoxLayout, QWidget,
)

from src import animation as anim
from src import convert
from src.doc_area import DocArea
from src.overlays import Prompt, SignaturePad
from src.palette import Command, Palette
from src.pdfdoc import PDFDocument, PDFError
from src.status_bar import StatusBar
from src.typography import start_font_scan
from src.updater import UpdateChecker

MAX_RECENT = 12
IMAGE_FILTER = 'Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp)'


class MetadataDialog(QDialog):
    FIELDS = (('title', 'Title'), ('author', 'Author'), ('subject', 'Subject'), ('keywords', 'Keywords'))

    def __init__(self, parent, values):
        super().__init__(parent)
        self.setWindowTitle('Document Properties')
        self.setMinimumWidth(420)
        form = QFormLayout()
        self.edits = {}
        for key, label in self.FIELDS:
            edit = QLineEdit(values.get(key) or '')
            self.edits[key] = edit
            form.addRow(label, edit)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def values(self):
        return {key: edit.text() for key, edit in self.edits.items()}


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.resize(1200, 800)
        self.setWindowTitle('Better PDF')
        self.setAcceptDrops(True)
        self.settings = QSettings('BetterPDF', 'BetterPDF')
        self.shortcuts = []
        self.tabs = DocArea()
        self.status = StatusBar()
        self.prompt = Prompt(self)
        self.prompt.hide()
        self.signature_pad = SignaturePad(self)
        self.signature_pad.hide()
        self.palette_box = Palette(self)
        self._dark_pages = False
        self.close_confirmed = False
        self._build_ui()
        self._connect_signals()
        self._install_shortcuts()
        self._configure_palette()
        self._update_title()
        start_font_scan()
        self.updater = UpdateChecker(self)
        self.updater.statusChanged.connect(self.status.show_message)
        QTimer.singleShot(300, self.updater.start)

    def _build_ui(self):
        window = QWidget()
        window.setObjectName('Window')
        self.setCentralWidget(window)
        central = QVBoxLayout(window)
        central.setContentsMargins(3, 3, 3, 3)
        central.setSpacing(0)
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.tabs, 1)
        central.addWidget(container, 1)
        central.addWidget(self.status, 0)

    def _connect_signals(self):
        self.tabs.viewAdded.connect(self._on_view_added)
        self.tabs.currentChanged.connect(self._on_current_changed)
        welcome = self.tabs.homepage
        welcome.openFile.connect(self.open_dialog)
        welcome.newFile.connect(self.new_document)
        welcome.quickOpen.connect(self.show_palette)
        self.signature_pad.signatureReady.connect(self._signature_ready)

    def _install_shortcuts(self):
        bindings = (
            ('Ctrl+O', self.open_dialog), ('Ctrl+N', self.new_document), ('Ctrl+S', self.save), ('Ctrl+Shift+S', self.save_as),
            ('Ctrl+W', self.close_tab), ('Ctrl+P', self.show_palette), ('Ctrl+Shift+P', self.show_palette),
            ('Ctrl+F', self.find), ('Ctrl+Z', self.undo), ('Ctrl+Shift+Z', self.redo), ('Ctrl+Y', self.redo),
            ('Ctrl+E', self.toggle_sidebar), ('Ctrl+G', self.go_to_page), ('Ctrl+Shift+N', self.insert_blank),
            ('Ctrl+=', lambda: self.zoom(1.15)), ('Ctrl++', lambda: self.zoom(1.15)), ('Ctrl+-', lambda: self.zoom(1 / 1.15)),
            ('Ctrl+0', self.fit_page), ('Ctrl+1', lambda: self.tabs.focus(0)), ('Ctrl+2', lambda: self.tabs.focus(1)),
            ('Ctrl+Shift+R', lambda: self.rotate(90)), ('Ctrl+Shift+L', lambda: self.rotate(-90)),
            ('Ctrl+Shift+D', self.delete_current_pages), ('Ctrl+Shift+E', self.export_text),
            ('Ctrl+Shift+I', self.insert_image_file), ('Ctrl+Shift+M', self.merge_files),
            ('Ctrl+Alt+P', self.print_document), ('F11', self.toggle_fullscreen),
        )
        for sequence, slot in bindings:
            shortcut = QShortcut(QKeySequence(sequence), self)
            shortcut.activated.connect(slot)
            self.shortcuts.append(shortcut)

    def current(self):
        return self.tabs.current

    def _doc(self):
        view = self.current()
        return view.doc if view is not None else None

    def _on_view_added(self, view):
        view.messageRequested.connect(self._message)
        view.positionChanged.connect(self._update_status)
        view.modifiedChanged.connect(self._update_title)
        view.signatureRequested.connect(self.create_signature)
        view.imageRequested.connect(self._image_requested)
        view.sidebar.action.connect(self._sidebar_action)
        view.canvas.set_dark(self._dark_pages)
        self._update_status()

    def _on_current_changed(self, view):
        self._update_title()
        self._update_status()

    def _message(self, text, timeout=0):
        self.status.show_message(text, False, timeout)

    def _update_status(self):
        view = self.current()
        self.status.set_position(view.position_text() if view is not None else '')

    def _update_title(self):
        view = self.current()
        if view is None:
            self.setWindowTitle('Better PDF')
            return
        name = getattr(view.doc, 'suggested', None) or view.doc.name
        self.setWindowTitle(f'{name}{" •" if view.doc.modified else ""} - Better PDF')

    def _recent(self):
        raw = self.settings.value('recent', [])
        if isinstance(raw, str):
            raw = [raw]
        return [Path(p) for p in (raw or []) if Path(p).is_file()]

    def _touch_recent(self, path):
        paths = [str(p) for p in self._recent() if p != path]
        paths.insert(0, str(path))
        self.settings.setValue('recent', paths[:MAX_RECENT])

    def _warn(self, text, title='Better PDF'):
        QMessageBox.warning(self, title, text)

    def open_dialog(self):
        start = self.settings.value('last_dir', str(Path.home()))
        names, _f = QFileDialog.getOpenFileNames(self, 'Open', start, convert.OPEN_FILTER)
        for name in names:
            self.open_path(Path(name))

    def open_path(self, path, password=''):
        path = Path(path)
        if not path.is_file():
            self._warn(f'{path.name} could not be found')
            return
        existing = self.tabs.find_view(path)
        if existing is not None:
            self.tabs.current = existing
            existing.canvas.setFocus()
            self.tabs.currentChanged.emit(existing)
            return
        self.settings.setValue('last_dir', str(path.parent))
        doc = PDFDocument()
        suffix = path.suffix.lower()
        try:
            if suffix == '.pdf':
                doc.load(path, password)
            else:
                self._message(f'Converting {path.name}', 0)
                QApplication.setOverrideCursor(Qt.WaitCursor)
                QApplication.processEvents()
                try:
                    data = convert.to_pdf_bytes(path)
                finally:
                    QApplication.restoreOverrideCursor()
                doc.load_bytes(data, None)
                doc.suggested = path.stem + '.pdf'
                doc.modified = True
                self._message('', 0)
        except PDFError as error:
            if str(error) == 'password':
                label = 'Wrong password, try again' if password else f'{path.name} is password protected'
                self.prompt.ask(label, lambda text: self._open_with_password(path, text), 'Password', password=True)
                return
            self._warn(str(error))
            return
        except convert.ConvertError as error:
            self._message('', 0)
            self._warn(f'Could not open {path.name}: {error}')
            return
        if suffix == '.pdf':
            self._touch_recent(path)
        self.tabs.open_view(doc)

    def _open_with_password(self, path, text):
        if not text:
            return False
        self.open_path(path, text)
        return True

    def new_document(self):
        doc = PDFDocument()
        doc.new()
        self.tabs.open_view(doc)

    def save(self):
        view = self.current()
        if view is None:
            return False
        view.canvas.commit_overlays()
        doc = view.doc
        if doc.path is None:
            return self.save_as()
        try:
            doc.save()
        except PDFError as error:
            self._warn(f'Could not save: {error}')
            return False
        self._saved(view, 'Saved')
        return True

    def save_as(self):
        view = self.current()
        if view is None:
            return False
        view.canvas.commit_overlays()
        doc = view.doc
        start = str(doc.path) if doc.path else str(Path(self.settings.value('last_dir', str(Path.home()))) / (getattr(doc, 'suggested', None) or 'Untitled.pdf'))
        name, _f = QFileDialog.getSaveFileName(self, 'Save As', start, 'PDF Files (*.pdf)')
        if not name:
            return False
        if not name.lower().endswith('.pdf'):
            name += '.pdf'
        try:
            doc.save(name)
        except PDFError as error:
            self._warn(f'Could not save: {error}')
            return False
        doc.suggested = None
        self._touch_recent(Path(name))
        self._saved(view, 'Saved')
        return True

    def _saved(self, view, text):
        self._update_title()
        self._message(text, 2000)

    def _confirm_discard(self, view):
        if not view.doc.modified:
            return True
        box = QMessageBox(self)
        box.setWindowTitle('Better PDF')
        box.setText(f'Save changes to {getattr(view.doc, "suggested", None) or view.doc.name}?')
        box.setStandardButtons(QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Save)
        result = box.exec_()
        if result == QMessageBox.Cancel:
            return False
        if result == QMessageBox.Save:
            self.tabs.current = view
            return self.save()
        return True

    def close_tab(self):
        view = self.current()
        if view is None:
            return
        view.canvas.commit_overlays()
        if not self._confirm_discard(view):
            return
        self.tabs.close_current()
        view.doc.close()
        self._update_title()
        self._update_status()

    def prepare_to_quit(self):
        for view in list(self.tabs.views):
            view.canvas.commit_overlays()
            if not self._confirm_discard(view):
                return False
        return True

    def remember_open_files(self):
        paths = [str(view.doc.path) for view in self.tabs.views if view.doc.path]
        self.settings.setValue('reopen_after_update', paths)
        self.settings.sync()

    def reopen_after_update(self):
        raw = self.settings.value('reopen_after_update', [])
        self.settings.remove('reopen_after_update')
        if isinstance(raw, str):
            raw = [raw]
        for name in raw or []:
            if Path(name).is_file():
                self.open_path(Path(name))

    def closeEvent(self, event: Optional[QCloseEvent]):
        if not self.close_confirmed and not self.prepare_to_quit():
            event.ignore()
            return
        self.updater.stop()
        for view in self.tabs.views:
            view.doc.close()
        super().closeEvent(event)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            local = url.toLocalFile()
            if local and convert.supported(local):
                self.open_path(Path(local))

    def resizeEvent(self, event: Optional[QResizeEvent]):
        super().resizeEvent(event)
        for overlay in (self.palette_box, self.prompt, self.signature_pad):
            if overlay.isVisible():
                overlay.reposition()

    def toggle_fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def undo(self):
        view = self.current()
        if view is None:
            return
        canvas = view.canvas
        if canvas._session is not None:
            canvas._session.editor.undo()
            return
        focus = QApplication.focusWidget()
        if isinstance(focus, (QLineEdit,)) and focus is not canvas:
            focus.undo()
            return
        canvas.commit_overlays()
        if view.doc.undo():
            canvas.structure_changed()
        else:
            self._message('Nothing to undo', 1500)

    def redo(self):
        view = self.current()
        if view is None:
            return
        canvas = view.canvas
        if canvas._session is not None:
            canvas._session.editor.redo()
            return
        canvas.commit_overlays()
        if view.doc.redo():
            canvas.structure_changed()
        else:
            self._message('Nothing to redo', 1500)

    def find(self):
        view = self.current()
        if view is not None:
            view.toggle_find()

    def toggle_sidebar(self):
        view = self.current()
        if view is not None:
            view.toggle_sidebar()

    def show_sidebar_tab(self, index):
        view = self.current()
        if view is not None:
            view.show_sidebar_tab(index)

    def zoom(self, factor):
        view = self.current()
        if view is not None:
            view.canvas.zoom_by(factor)

    def fit_width(self):
        view = self.current()
        if view is not None:
            view.canvas.fit_width()

    def fit_page(self):
        view = self.current()
        if view is not None:
            view.canvas.fit_page()

    def actual_size(self):
        view = self.current()
        if view is not None:
            view.canvas.actual_size()

    def toggle_dark_pages(self):
        self._dark_pages = not self._dark_pages
        for view in self.tabs.views:
            view.canvas.set_dark(self._dark_pages)

    def set_tool(self, tool):
        view = self.current()
        if view is not None:
            view.canvas.set_tool(tool)
            view.canvas.setFocus()

    def go_to_page(self):
        view = self.current()
        if view is None:
            return
        count = view.doc.page_count()

        def apply(text):
            if not text.strip().isdigit():
                return False
            view.canvas.go_to(max(0, min(int(text) - 1, count - 1)))
            return True

        self.prompt.ask(f'Go to page (1 to {count})', apply, 'Page number')

    def _target_pages(self):
        view = self.current()
        if view is None:
            return []
        if view.sidebar.isVisible() and view.sidebar.stack.currentIndex() == 0:
            return view.sidebar.selected_pages()
        return [view.canvas.current_page]

    def _structural(self, view, change):
        view.canvas.commit_overlays()
        try:
            result = change()
        except PDFError as error:
            self._warn(str(error))
            return None
        view.canvas.structure_changed()
        return result

    def rotate(self, delta):
        view = self.current()
        if view is None:
            return
        pages = self._target_pages()
        self._structural(view, lambda: view.doc.rotate_pages(pages, delta))

    def delete_current_pages(self):
        view = self.current()
        if view is None:
            return
        pages = self._target_pages()
        if len(pages) >= view.doc.page_count():
            self._warn('A document needs at least one page')
            return
        self._structural(view, lambda: view.doc.delete_pages(pages))
        self._message(f'Deleted {len(pages)} page{"s" if len(pages) != 1 else ""}', 2000)

    def duplicate_current_pages(self):
        view = self.current()
        if view is not None:
            pages = self._target_pages()
            self._structural(view, lambda: view.doc.duplicate_pages(pages))

    def insert_blank(self):
        view = self.current()
        if view is None:
            return
        page = view.canvas.current_page
        index = self._structural(view, lambda: view.doc.insert_blank(page, like=page))
        if index is not None:
            view.canvas.go_to(index)

    def extract_pages(self, pages=None):
        view = self.current()
        if view is None:
            return
        pages = pages or self._target_pages()
        stem = view.doc.path.stem if view.doc.path else 'extract'
        name, _f = QFileDialog.getSaveFileName(self, 'Extract Pages', str(Path(self.settings.value('last_dir', str(Path.home()))) / f'{stem}-pages.pdf'), 'PDF Files (*.pdf)')
        if not name:
            return
        try:
            view.canvas.commit_overlays()
            view.doc.extract(pages, name)
        except Exception as error:
            self._warn(f'Could not extract pages: {error}')
            return
        self._message(f'Saved {len(pages)} page{"s" if len(pages) != 1 else ""} to {Path(name).name}', 3000)

    def _sidebar_action(self, name, pages):
        view = self.current()
        if view is None:
            return
        if name in ('rotate-right', 'rotate-left'):
            self._structural(view, lambda: view.doc.rotate_pages(pages, 90 if name == 'rotate-right' else -90))
        elif name == 'duplicate':
            self._structural(view, lambda: view.doc.duplicate_pages(pages))
        elif name == 'delete':
            if len(pages) >= view.doc.page_count():
                self._warn('A document needs at least one page')
                return
            self._structural(view, lambda: view.doc.delete_pages(pages))
        elif name == 'blank':
            self._structural(view, lambda: view.doc.insert_blank(pages[-1], like=pages[-1]))
        elif name == 'extract':
            self.extract_pages(pages)

    def merge_files(self):
        view = self.current()
        if view is None:
            return
        names, _f = QFileDialog.getOpenFileNames(self, 'Combine Files', self.settings.value('last_dir', str(Path.home())), convert.OPEN_FILTER)
        added = 0
        for name in names:
            try:
                data = convert.to_pdf_bytes(name)
                self._structural(view, lambda d=data: view.doc.merge(d))
                added += 1
            except (convert.ConvertError, PDFError) as error:
                self._warn(f'Could not add {Path(name).name}: {error}')
        if added:
            view.canvas.go_to(view.doc.page_count() - 1)
            self._message(f'Combined {added} file{"s" if added != 1 else ""}', 2500)

    def insert_pages_from_file(self):
        view = self.current()
        if view is None:
            return
        name, _f = QFileDialog.getOpenFileName(self, 'Insert Pages From', self.settings.value('last_dir', str(Path.home())), convert.OPEN_FILTER)
        if not name:
            return
        try:
            data = convert.to_pdf_bytes(name)
        except convert.ConvertError as error:
            self._warn(str(error))
            return
        at = view.canvas.current_page + 1
        result = self._structural(view, lambda: view.doc.merge(data, at=at))
        if result is not None:
            view.canvas.go_to(result[0])

    def insert_image_file(self):
        view = self.current()
        if view is not None:
            page = view.canvas.current_page
            w, h = view.doc.view_size(page)
            self._image_requested(page, QPointF(w / 2, h / 2))

    def _image_requested(self, page, point):
        view = self.current()
        if view is None:
            return
        name, _f = QFileDialog.getOpenFileName(self, 'Add Image', self.settings.value('last_dir', str(Path.home())), IMAGE_FILTER)
        if name:
            view.canvas.place_image_file(page, point, name)
        else:
            view.canvas.set_tool('select')

    def create_signature(self):
        self.signature_pad.open_pad()

    def _signature_ready(self, data):
        view = self.current()
        if view is None:
            return
        view.canvas.signature_png = data
        pending = view.canvas.pending_signature()
        if pending is not None:
            page, pt = pending
            view.canvas.place_png(page, QPointF(pt.x, pt.y), data, 150.0)
        else:
            self._message('Signature saved. Use the Sign tool to place it', 3000)

    def crop_page(self):
        self.set_tool('crop')
        self._message('Drag over the area to keep', 4000)

    def reset_crop(self):
        view = self.current()
        if view is not None:
            page = view.canvas.current_page
            self._structural(view, lambda: view.doc.reset_crop(page))

    def apply_redactions(self):
        view = self.current()
        if view is not None:
            view.canvas.commit_overlays()
            view.canvas.apply_redactions()

    def add_page_numbers(self):
        view = self.current()
        if view is None:
            return

        def apply(template):
            choices = ['bottom-center', 'bottom-right', 'bottom-left', 'top-center', 'top-right', 'top-left']
            position, ok = QInputDialog.getItem(self, 'Page Numbers', 'Position', choices, 0, False)
            if not ok:
                return True
            view.canvas.commit_overlays()
            self._structural(view, lambda: view.doc.add_page_numbers(template or '{n}', position))
            return True

        self.prompt.ask('Page number format ({n} is the page, {total} the count)', apply, 'Page {n} of {total}', default='{n}')

    def add_watermark(self):
        view = self.current()
        if view is None:
            return

        def apply(text):
            if not text.strip():
                return False
            view.canvas.commit_overlays()
            self._structural(view, lambda: view.doc.add_watermark(text.strip()))
            return True

        self.prompt.ask('Watermark text', apply, 'CONFIDENTIAL')

    def add_bookmark(self):
        view = self.current()
        if view is None:
            return
        page = view.canvas.current_page

        def apply(text):
            if not text.strip():
                return False
            view.doc.add_bookmark(text.strip(), page)
            view.sidebar.refresh_outline()
            view.show_sidebar_tab(1)
            self._update_title()
            return True

        self.prompt.ask(f'Bookmark for page {page + 1}', apply, 'Title')

    def edit_properties(self):
        view = self.current()
        if view is None:
            return
        dialog = MetadataDialog(self, view.doc.metadata())
        if dialog.exec_() == QDialog.Accepted:
            view.doc.set_metadata(**dialog.values())
            self._update_title()

    def set_password(self):
        view = self.current()
        if view is None:
            return

        def apply(text):
            view.doc.checkpoint()
            view.doc.password = text
            self._update_title()
            self._message('Password will be applied when you save' if text else 'Password removed. Save to apply', 3500)
            return True

        self.prompt.ask('Set a password (leave empty to remove protection)', apply, 'Password', password=True)

    def run_ocr(self):
        view = self.current()
        if view is None:
            return
        if not view.doc.ocr_available():
            self._warn('Text recognition needs Tesseract OCR installed on this computer.')
            return
        view.canvas.commit_overlays()

        def progress(done, total):
            self._message(f'Recognizing text {done} / {total}', 0)
            QApplication.processEvents()

        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            view.doc.ocr('eng', progress)
        except Exception as error:
            QApplication.restoreOverrideCursor()
            self._message('', 0)
            self._warn(f'Text recognition failed: {error}')
            return
        QApplication.restoreOverrideCursor()
        view.canvas.structure_changed()
        self._message('Text recognition finished', 3000)

    def compress(self):
        view = self.current()
        if view is None:
            return
        view.canvas.commit_overlays()
        stem = view.doc.path.stem if view.doc.path else 'document'
        name, _f = QFileDialog.getSaveFileName(self, 'Save Compressed Copy', str(Path(self.settings.value('last_dir', str(Path.home()))) / f'{stem}-small.pdf'), 'PDF Files (*.pdf)')
        if not name:
            return
        before = len(view.doc.to_bytes())
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            data = PDFDocument()
            data.load_bytes(view.doc.to_bytes(), None)
            after = data.optimize(name)
            data.close()
        except Exception as error:
            QApplication.restoreOverrideCursor()
            self._warn(f'Could not compress: {error}')
            return
        QApplication.restoreOverrideCursor()
        saved = max(0, 100 - int(after * 100 / max(1, before)))
        self._message(f'Saved {Path(name).name}, {saved}% smaller', 4000)

    def export_images(self):
        view = self.current()
        if view is None:
            return
        folder = QFileDialog.getExistingDirectory(self, 'Export Pages As Images', self.settings.value('last_dir', str(Path.home())))
        if not folder:
            return
        view.canvas.commit_overlays()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            count = view.doc.export_images(folder)
        except Exception as error:
            QApplication.restoreOverrideCursor()
            self._warn(f'Could not export: {error}')
            return
        QApplication.restoreOverrideCursor()
        self._message(f'Exported {count} image{"s" if count != 1 else ""}', 3000)

    def export_text(self):
        view = self.current()
        if view is None:
            return
        stem = view.doc.path.stem if view.doc.path else 'document'
        name, _f = QFileDialog.getSaveFileName(self, 'Export Text', str(Path(self.settings.value('last_dir', str(Path.home()))) / f'{stem}.txt'), 'Text Files (*.txt)')
        if name:
            view.canvas.commit_overlays()
            view.doc.export_text(name)
            self._message(f'Exported {Path(name).name}', 3000)

    def export_word(self):
        view = self.current()
        if view is None:
            return
        stem = view.doc.path.stem if view.doc.path else 'document'
        name, _f = QFileDialog.getSaveFileName(self, 'Export To Word', str(Path(self.settings.value('last_dir', str(Path.home()))) / f'{stem}.docx'), 'Word Documents (*.docx)')
        if not name:
            return
        view.canvas.commit_overlays()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            view.doc.export_docx(name)
        except Exception as error:
            QApplication.restoreOverrideCursor()
            self._warn(f'Could not export: {error}')
            return
        QApplication.restoreOverrideCursor()
        self._message(f'Exported {Path(name).name}', 3000)

    def print_document(self):
        view = self.current()
        if view is None:
            return
        try:
            from PyQt5.QtPrintSupport import QPrintDialog, QPrinter
        except ImportError:
            self._warn('Printing is not available on this system')
            return
        view.canvas.commit_overlays()
        printer = QPrinter(QPrinter.HighResolution)
        dialog = QPrintDialog(printer, self)
        dialog.setMinMax(1, view.doc.page_count())
        if dialog.exec_() != QDialog.Accepted:
            return
        first, last = 0, view.doc.page_count() - 1
        if printer.printRange() == QPrinter.PageRange:
            first, last = max(0, printer.fromPage() - 1), min(last, printer.toPage() - 1)
        painter = QPainter()
        if not painter.begin(printer):
            self._warn('Could not start printing')
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for i in range(first, last + 1):
                if i > first:
                    printer.newPage()
                pix = view.doc.pixmap(i, 300 / 72.0)
                image = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888)
                target = printer.pageRect()
                scaled = image.scaled(target.width(), target.height(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                painter.drawImage((target.width() - scaled.width()) // 2, (target.height() - scaled.height()) // 2, scaled)
        finally:
            painter.end()
            QApplication.restoreOverrideCursor()
        self._message('Sent to printer', 2500)

    def _has_view(self):
        return self.current() is not None

    def _configure_palette(self):
        has = self._has_view
        commands = [
            Command('Open PDF', self.open_dialog, 'Ctrl+O', 'File'),
            Command('New PDF', self.new_document, 'Ctrl+N', 'File'),
            Command('Save', self.save, 'Ctrl+S', 'File', has),
            Command('Save As', self.save_as, 'Ctrl+Shift+S', 'File', has),
            Command('Close', self.close_tab, 'Ctrl+W', 'File', has),
            Command('Print', self.print_document, 'Ctrl+Alt+P', 'File', has),
            Command('Document Properties', self.edit_properties, '', 'File', has),
            Command('Find', self.find, 'Ctrl+F', 'Edit', has),
            Command('Undo', self.undo, 'Ctrl+Z', 'Edit', has),
            Command('Redo', self.redo, 'Ctrl+Shift+Z', 'Edit', has),
            Command('Edit Text', lambda: self.set_tool('select'), 'V', 'Tools', has),
            Command('Add Text', lambda: self.set_tool('text'), 'T', 'Tools', has),
            Command('Add Image', self.insert_image_file, 'Ctrl+Shift+I', 'Tools', has),
            Command('Sign', lambda: self.set_tool('sign'), 'S', 'Tools', has),
            Command('Create Signature', self.create_signature, '', 'Tools', has),
            Command('Highlight', lambda: self.set_tool('highlight'), 'H', 'Comment', has),
            Command('Underline', lambda: self.set_tool('underline'), 'U', 'Comment', has),
            Command('Strikethrough', lambda: self.set_tool('strike'), 'K', 'Comment', has),
            Command('Add Comment', lambda: self.set_tool('note'), 'N', 'Comment', has),
            Command('Draw', lambda: self.set_tool('draw'), 'D', 'Comment', has),
            Command('Rectangle', lambda: self.set_tool('rect'), 'R', 'Comment', has),
            Command('Ellipse', lambda: self.set_tool('ellipse'), 'O', 'Comment', has),
            Command('Line', lambda: self.set_tool('line'), 'L', 'Comment', has),
            Command('Arrow', lambda: self.set_tool('arrow'), 'A', 'Comment', has),
            Command('Redact', lambda: self.set_tool('redact'), 'X', 'Protect', has),
            Command('Apply Redactions', self.apply_redactions, 'Enter', 'Protect', has),
            Command('Set Password', self.set_password, '', 'Protect', has),
            Command('Crop Page', self.crop_page, 'C', 'Pages', has),
            Command('Reset Crop', self.reset_crop, '', 'Pages', has),
            Command('Rotate Right', lambda: self.rotate(90), 'Ctrl+Shift+R', 'Pages', has),
            Command('Rotate Left', lambda: self.rotate(-90), 'Ctrl+Shift+L', 'Pages', has),
            Command('Delete Pages', self.delete_current_pages, 'Ctrl+Shift+D', 'Pages', has),
            Command('Duplicate Pages', self.duplicate_current_pages, '', 'Pages', has),
            Command('Insert Blank Page', self.insert_blank, 'Ctrl+Shift+N', 'Pages', has),
            Command('Insert Pages From File', self.insert_pages_from_file, '', 'Pages', has),
            Command('Extract Pages', self.extract_pages, '', 'Pages', has),
            Command('Combine Files', self.merge_files, 'Ctrl+Shift+M', 'Pages', has),
            Command('Add Page Numbers', self.add_page_numbers, '', 'Pages', has),
            Command('Add Watermark', self.add_watermark, '', 'Pages', has),
            Command('Add Bookmark', self.add_bookmark, '', 'Pages', has),
            Command('Recognize Text', self.run_ocr, '', 'Convert', has),
            Command('Compress', self.compress, '', 'Convert', has),
            Command('Export As Images', self.export_images, '', 'Convert', has),
            Command('Export As Text', self.export_text, 'Ctrl+Shift+E', 'Convert', has),
            Command('Export As Word', self.export_word, '', 'Convert', has),
            Command('Toggle Sidebar', self.toggle_sidebar, 'Ctrl+E', 'View', has),
            Command('Show Pages', lambda: self.show_sidebar_tab(0), '', 'View', has),
            Command('Show Bookmarks', lambda: self.show_sidebar_tab(1), '', 'View', has),
            Command('Show Comments', lambda: self.show_sidebar_tab(2), '', 'View', has),
            Command('Go To Page', self.go_to_page, 'Ctrl+G', 'View', has),
            Command('Zoom In', lambda: self.zoom(1.15), 'Ctrl+=', 'View', has),
            Command('Zoom Out', lambda: self.zoom(1 / 1.15), 'Ctrl+-', 'View', has),
            Command('Fit Width', self.fit_width, '', 'View', has),
            Command('Fit Page', self.fit_page, 'Ctrl+0', 'View', has),
            Command('Actual Size', self.actual_size, '', 'View', has),
            Command('Toggle Dark Pages', self.toggle_dark_pages, '', 'View', has),
            Command('Toggle Full Screen', self.toggle_fullscreen, 'F11', 'View'),
        ]
        self._commands = commands
        self.palette_box.configure(commands, [], self.open_path, lambda p: self.current() and self.current().canvas.go_to(p))

    def show_palette(self):
        view = self.current()
        if view is not None:
            view.canvas.commit_overlays()
        self.palette_box.configure(self._commands, self._recent(), self.open_path, lambda p: self.current() and self.current().canvas.go_to(p))
        self.palette_box.open_palette(view.doc.page_count() if view is not None else 0)
