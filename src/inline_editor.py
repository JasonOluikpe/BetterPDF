from typing import Optional

from PyQt5.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QFontDatabase, QPainter, QPen, QTextBlockFormat, QTextCharFormat, QTextCursor
from PyQt5.QtWidgets import QAbstractButton, QApplication, QComboBox, QDoubleSpinBox, QHBoxLayout, QTextEdit, QWidget

from src import animation as anim
from src import fontlib
from src.fonts import installed_families
from src.icons import draw_icon
from src.layout import Paragraph
from src.overlays import ColorPopup
from src.typography import Style, base14_family

STYLE_ID = 0x100001
ALIGNMENTS = {'left': Qt.AlignLeft, 'center': Qt.AlignHCenter, 'right': Qt.AlignRight, 'justify': Qt.AlignJustify}
SAFE_FAMILIES = {
    'cour': ('Courier New', 'Courier', 'Menlo', 'Consolas'),
    'tiro': ('Times New Roman', 'Times', 'Georgia'),
    'helv': ('Arial', 'Helvetica Neue', 'Helvetica', 'Segoe UI'),
}


def _norm(text):
    return ''.join(ch for ch in text.lower() if ch.isalnum())


QT_WEIGHTS = ((100, 0), (200, 12), (300, 25), (400, 50), (500, 57), (600, 63), (700, 75), (800, 81), (900, 87))


def css_to_qt(weight: int) -> int:
    return min(QT_WEIGHTS, key=lambda t: abs(t[0] - weight))[1]


class QtFonts:
    def __init__(self, pdf):
        self.pdf = pdf
        self.embedded = {}
        self.registered = {}
        self.unique = {}
        self.installed = {_norm(f): f for f in installed_families() if not f.startswith('BPDF ')}

    def register(self, face):
        if face.path in self.registered:
            return self.registered[face.path]
        family = None
        font_id = QFontDatabase.addApplicationFontFromData(fontlib.qt_bytes(face))
        if font_id != -1:
            families = QFontDatabase.applicationFontFamilies(font_id)
            if families and families[0] in set(QFontDatabase().families()):
                family = families[0]
                self.unique[family] = face
        self.registered[face.path] = family
        return family

    def embedded_family(self, xref):
        if xref in self.embedded:
            return self.embedded[xref]
        family = None
        choice = self.pdf.resolver.embedded(xref)
        if choice is not None and choice.buffer:
            font_id = QFontDatabase.addApplicationFontFromData(choice.buffer)
            if font_id != -1:
                families = QFontDatabase.applicationFontFamilies(font_id)
                if families:
                    family = families[0]
        self.embedded[xref] = family
        return family

    def spec(self, style: Style):
        weight = style.eff_weight
        face = fontlib.find(style.font, weight, style.italic)
        if face is not None and face.bundled:
            family = self.register(face)
            if family:
                return family, 50, False
        elif face is not None:
            installed = self.installed.get(_norm(face.family))
            if installed:
                return installed, css_to_qt(face.weight), face.italic
        if style.xref:
            choice = self.pdf.resolver.embedded(style.xref)
            family = self.embedded_family(style.xref)
            if family and choice is not None and abs(choice.weight - weight) < 100 and choice.italic == style.italic:
                return family, css_to_qt(choice.weight), choice.italic
        return self.match(style.font), css_to_qt(weight), style.italic

    def display_name(self, name: str) -> str:
        installed = self.installed.get(_norm(name))
        return installed or name

    def family_for(self, style: Style) -> str:
        return self.spec(style)[0]

    def match(self, name: str) -> str:
        key = _norm(name.split('+', 1)[-1])
        for suffix in ('bolditalic', 'boldoblique', 'bold', 'italic', 'oblique', 'regular', 'roman', 'psmt', 'mt', 'ps'):
            key = key.replace(suffix, '')
        if key in self.installed:
            return self.installed[key]
        best = None
        for norm, family in self.installed.items():
            if key and len(norm) >= 4 and (key.startswith(norm) or norm.startswith(key)):
                if best is None or len(norm) > len(best[0]):
                    best = (norm, family)
        if best:
            return best[1]
        for candidate in SAFE_FAMILIES[base14_family(name)] + SAFE_FAMILIES['helv']:
            if _norm(candidate) in self.installed:
                return self.installed[_norm(candidate)]
        return QApplication.font().family()

    def family_list(self, used):
        names = {}
        for name in used:
            names.setdefault(fontlib.family_key(name), name)
        for name in fontlib.families():
            names.setdefault(fontlib.family_key(name), name)
        for name in self.installed.values():
            names.setdefault(fontlib.family_key(name), name)
        head = [names[fontlib.family_key(n)] for n in used if fontlib.family_key(n) in names]
        seen = set()
        out = []
        for n in head:
            if n not in seen:
                seen.add(n)
                out.append(n)
        for n in sorted(names.values(), key=str.lower):
            if n not in seen:
                seen.add(n)
                out.append(n)
        return out


class ToggleButton(QAbstractButton):
    def __init__(self, icon: str, tip: str, parent=None):
        super().__init__(parent)
        self._icon = icon
        self._hover = 0.0
        self._anim = None
        self.setCheckable(True)
        self.setToolTip(tip)
        self.setFixedSize(28, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)

    def enterEvent(self, event):
        self._to(1.0)

    def leaveEvent(self, event):
        self._to(0.0)

    def _to(self, target):
        anim.cancel(self._anim)
        self._anim = anim.animate(self, self._hover, target, 70, self._set)

    def _set(self, v):
        self._hover = v
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.isChecked():
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor('#0078D7'))
            painter.drawRoundedRect(rect, 6, 6)
        elif self._hover > 0:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(255, 255, 255, int(24 * self._hover)))
            painter.drawRoundedRect(rect, 6, 6)
        draw_icon(painter, self._icon, QRectF(self.rect()).adjusted(5, 5, -5, -5), '#FFFFFF' if self.isChecked() else '#C8C8D0')


class Swatch(QAbstractButton):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._color = QColor('#000000')
        self.setFixedSize(28, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setToolTip('Text color')

    def set_color(self, color: QColor):
        self._color = QColor(color)
        self.update()

    def color(self):
        return QColor(self._color)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor(255, 255, 255, 80), 1))
        painter.setBrush(self._color)
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(4, 4, -4, -4), 6, 6)


class FormatBar(QWidget):
    familyPicked = pyqtSignal(str)
    sizePicked = pyqtSignal(float)
    boldToggled = pyqtSignal(bool)
    italicToggled = pyqtSignal(bool)
    underlineToggled = pyqtSignal(bool)
    strikeToggled = pyqtSignal(bool)
    colorPicked = pyqtSignal(QColor)
    alignPicked = pyqtSignal(str)

    def __init__(self, parent, families):
        super().__init__(parent)
        self.setObjectName('FormatBar')
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._lift = anim.LiftEffect(self, radius=8, blur=18, drop=6, strength=0.5)
        self.setGraphicsEffect(self._lift)
        self._silent = False
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(5)
        self.font_box = QComboBox()
        self.font_box.setFixedWidth(170)
        self.font_box.setMaxVisibleItems(14)
        self.font_box.addItems(families)
        self.font_box.setFocusPolicy(Qt.NoFocus)
        self.font_box.activated.connect(lambda _i: self.familyPicked.emit(self.font_box.currentText()))
        layout.addWidget(self.font_box)
        self.size_box = QDoubleSpinBox()
        self.size_box.setRange(4, 400)
        self.size_box.setDecimals(1)
        self.size_box.setFixedWidth(62)
        self.size_box.setKeyboardTracking(False)
        self.size_box.valueChanged.connect(self._size_changed)
        layout.addWidget(self.size_box)
        self.bold = ToggleButton('bold', 'Bold  Ctrl+B')
        self.italic = ToggleButton('italic', 'Italic  Ctrl+I')
        self.bold.clicked.connect(lambda: self.boldToggled.emit(self.bold.isChecked()))
        self.italic.clicked.connect(lambda: self.italicToggled.emit(self.italic.isChecked()))
        self.underline = ToggleButton('underline', 'Underline  Ctrl+U')
        self.strike = ToggleButton('strike', 'Strikethrough')
        self.underline.clicked.connect(lambda: self.underlineToggled.emit(self.underline.isChecked()))
        self.strike.clicked.connect(lambda: self.strikeToggled.emit(self.strike.isChecked()))
        layout.addWidget(self.bold)
        layout.addWidget(self.italic)
        layout.addWidget(self.underline)
        layout.addWidget(self.strike)
        self.swatch = Swatch()
        self.swatch.clicked.connect(self._pick_color)
        layout.addWidget(self.swatch)
        self.aligns = {}
        for name in ('left', 'center', 'right', 'justify'):
            button = ToggleButton(f'align-{name}', f'Align {name}')
            button.clicked.connect(lambda _c, n=name: self.alignPicked.emit(n))
            self.aligns[name] = button
            layout.addWidget(button)
        self.adjustSize()

    def _size_changed(self, value):
        if not self._silent:
            self.sizePicked.emit(float(value))

    def _pick_color(self):
        popup = ColorPopup(self.swatch.color(), self)
        popup.colorPicked.connect(self._color_chosen)
        popup.popup_at(self.swatch.mapToGlobal(QPoint(0, self.swatch.height() + 6)))

    def _color_chosen(self, color):
        self.swatch.set_color(color)
        self.colorPicked.emit(color)

    def sync(self, family: str, size: float, bold: bool, italic: bool, color: QColor, align: str, underline: bool = False, strike: bool = False):
        self._silent = True
        index = self.font_box.findText(family)
        if index < 0:
            self.font_box.insertItem(0, family)
            index = 0
        self.font_box.setCurrentIndex(index)
        self.size_box.setValue(size)
        self.bold.setChecked(bold)
        self.italic.setChecked(italic)
        self.underline.setChecked(underline)
        self.strike.setChecked(strike)
        self.swatch.set_color(color)
        for name, button in self.aligns.items():
            button.setChecked(name == align)
        self._silent = False


class InlineEditor(QTextEdit):
    finished = pyqtSignal()
    shortcut = pyqtSignal(str)

    def __init__(self, parent, background: QColor, pad: int):
        super().__init__(parent)
        self.setFrameShape(QTextEdit.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setLineWrapMode(QTextEdit.WidgetWidth)
        self.setAcceptRichText(False)
        self.document().setDocumentMargin(pad)
        self.setStyleSheet(f'QTextEdit {{ background: {QColor(background).name()}; border: none; selection-background-color: #0078D7; selection-color: white; }}')

    def insertFromMimeData(self, source):
        if source.hasText():
            self.insertPlainText(source.text())

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        painter.setPen(QPen(QColor('#0078D7'), 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(QRectF(self.viewport().rect()).adjusted(0.75, 0.75, -0.75, -0.75))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.finished.emit()
            return
        if event.modifiers() & (Qt.ControlModifier | Qt.MetaModifier) and not event.modifiers() & Qt.ShiftModifier:
            name = {Qt.Key_B: 'bold', Qt.Key_I: 'italic', Qt.Key_U: 'underline'}.get(event.key())
            if name:
                self.shortcut.emit(name)
                return
        super().keyPressEvent(event)


class Grip(QAbstractButton):
    dragged = pyqtSignal(QPointF)
    released = pyqtSignal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedSize(16, 28)
        self.setCursor(Qt.SizeAllCursor)
        self._last = None
        self.setToolTip('Drag to move')

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor('#0078D7'))
        painter.drawRoundedRect(QRectF(self.rect()), 4, 4)
        draw_icon(painter, 'grip', QRectF(self.rect()).adjusted(0, 2, 0, -2), '#FFFFFF')

    def mousePressEvent(self, event):
        self._last = QPointF(event.globalPos())

    def mouseMoveEvent(self, event):
        if self._last is not None:
            now = QPointF(event.globalPos())
            self.dragged.emit(now - self._last)
            self._last = now

    def mouseReleaseEvent(self, event):
        self._last = None
        self.released.emit()


class TextSession(QObject):
    done = pyqtSignal(object)

    def __init__(self, canvas, page: int, block=None, point: Optional[QPointF] = None, width: Optional[float] = None, click: Optional[QPointF] = None):
        super().__init__(canvas)
        self.canvas = canvas
        self.pdf = canvas.doc
        self.page = page
        self.block = block
        self.zoom = canvas.zoom
        self.fonts = canvas.qt_fonts
        self.styles = []
        self.finished = False
        self.offset = QPointF(0, 0)
        view_w, _view_h = self.pdf.view_size(page)
        self.margin = 18.0

        if block is not None:
            paragraphs = self.pdf.paragraphs(block)
            self.align = block.align
            self.leading = block.leading
            base = block.dominant
            self.first_baseline = block.lines[0].baseline
            x0, x1 = block.rect.x0, block.rect.x1
            if block.single_line:
                if self.align == 'center':
                    cx = (x0 + x1) / 2
                    half = max(x1 - x0, 2 * min(cx - self.margin, view_w - self.margin - cx)) / 2
                    x0, width = cx - half, 2 * half
                elif self.align == 'right':
                    width = max(x1 - x0, x1 - self.margin)
                    x0 = x1 - width
                else:
                    width = max(x1 - x0 + 4, view_w - self.margin - x0)
            else:
                width = max(width or 0, x1 - x0) + 1.0
            self.x0 = x0
            self.width = width
        else:
            base = self.pdf.auto_style(page, _fitz().Point(point.x(), point.y()))
            self.align = 'left'
            self.leading = base.size * 1.2
            self.first_baseline = point.y() + base.size * 0.95
            self.x0 = point.x()
            self.width = width or max(60.0, min(320.0, view_w - self.margin - point.x()))
            paragraphs = [Paragraph(runs=[('', base)], align='left')]
        self.base_style = base
        self.original = self._signature(paragraphs)

        probe = block.rect if block is not None else QRectF(self.x0, first_top(point), self.width, base.size * 1.5)
        self.bg = QColor(*self.pdf.background(page, _to_fitz(probe)))
        self.pad = 3
        self.editor = InlineEditor(canvas.viewport(), self.bg, self.pad)
        self.layout_ready = False
        self._build_document(paragraphs)
        self.editor.finished.connect(self.commit)
        used = []
        for st in self.styles:
            if st.font not in used:
                used.append(st.font)
        self.bar = FormatBar(canvas.viewport(), self.fonts.family_list(used))
        self.bar.familyPicked.connect(self._family)
        self.bar.sizePicked.connect(self._size)
        self.bar.boldToggled.connect(self._bold)
        self.bar.italicToggled.connect(self._italic)
        self.bar.underlineToggled.connect(self._underline)
        self.bar.strikeToggled.connect(self._strike)
        self.editor.shortcut.connect(self._shortcut)
        self.bar.colorPicked.connect(self._color)
        self.bar.alignPicked.connect(self._align)
        self.grip = Grip(canvas.viewport())
        self.grip.dragged.connect(self._drag)
        self.editor.cursorPositionChanged.connect(self._sync_bar)
        self.editor.currentCharFormatChanged.connect(lambda _f: self._sync_bar())
        self.editor.document().documentLayout().documentSizeChanged.connect(lambda _s: self._fit())
        self._apply_zoom()
        self.baseline_in_doc = self._first_line_offset()
        self.layout_ready = True
        self.editor.show()
        self.bar.show()
        self.grip.show()
        self.editor.raise_()
        self.bar.raise_()
        self.grip.raise_()
        self.editor.setFocus()
        if click is not None:
            self._caret_at(click)
        else:
            self.editor.moveCursor(QTextCursor.End)
        self._sync_bar()
        self._reposition()
        self.bar._lift.set_opacity(0.0)
        anim.animate(self, 0.0, 1.0, anim.EDITOR_FADE_IN_MS, self.bar._lift.set_opacity)
        self.editor.installEventFilter(self)

    def _signature(self, paragraphs):
        out = []
        for p in paragraphs:
            merged = []
            for text, style in p.runs:
                if not text:
                    continue
                if merged and merged[-1][1] == style:
                    merged[-1] = (merged[-1][0] + text, style)
                else:
                    merged.append((text, style))
            out.append((tuple(merged), p.align))
        return tuple(out)

    def _style_index(self, style: Style) -> int:
        if style in self.styles:
            return self.styles.index(style)
        self.styles.append(style)
        return len(self.styles) - 1

    def _pt(self, size: float) -> float:
        return size * self.zoom * 72.0 / self.editor.logicalDpiY()

    def _char_format(self, style: Style) -> QTextCharFormat:
        fmt = QTextCharFormat()
        family, weight, italic = self.fonts.spec(style)
        font = QFont(family)
        font.setPointSizeF(self._pt(style.size))
        font.setWeight(weight)
        font.setItalic(italic)
        font.setUnderline(style.underline)
        font.setStrikeOut(style.strike)
        font.setKerning(True)
        if style.spacing:
            font.setLetterSpacing(QFont.AbsoluteSpacing, style.spacing * self.zoom)
        font.setHintingPreference(QFont.PreferNoHinting)
        fmt.setFont(font)
        fmt.setForeground(QColor(*style.color))
        fmt.setProperty(STYLE_ID, self._style_index(style))
        return fmt

    def _build_document(self, paragraphs):
        doc = self.editor.document()
        doc.clear()
        cursor = QTextCursor(doc)
        for i, p in enumerate(paragraphs):
            if i:
                cursor.insertBlock()
            bf = QTextBlockFormat()
            bf.setAlignment(ALIGNMENTS.get(p.align, Qt.AlignLeft))
            bf.setLineHeight(self.leading * self.zoom, QTextBlockFormat.FixedHeight)
            cursor.setBlockFormat(bf)
            for text, style in p.runs:
                cursor.insertText(text, self._char_format(style))
        self.editor.setCurrentCharFormat(self._char_format(self.base_style))

    def _apply_zoom(self):
        self.editor.setFixedWidth(int(round(self.width * self.zoom)) + 2 * self.pad)
        self.editor.document().setTextWidth(self.width * self.zoom + 2 * self.pad)
        self._fit()

    def _fit(self):
        height = int(self.editor.document().size().height()) + 2
        self.editor.setFixedHeight(max(height, int(self.leading * self.zoom) + 2 * self.pad))
        if self.layout_ready:
            self._reposition()

    def _first_line_offset(self) -> float:
        layout = self.editor.document().firstBlock().layout()
        if layout.lineCount() == 0:
            return self.base_style.size * self.zoom * 0.9
        line = layout.lineAt(0)
        return layout.position().y() + line.y() + line.ascent()

    def _origin_pts(self):
        top_pts = self.first_baseline + self.offset.y() - self.baseline_in_doc / self.zoom
        return QPointF(self.x0 + self.offset.x() - self.pad / self.zoom, top_pts)

    def _reposition(self):
        if not self.layout_ready:
            return
        origin = self._origin_pts()
        top_left = self.canvas.pts_to_viewport(self.page, QRectF(origin.x(), origin.y(), 1, 1)).topLeft()
        self.editor.move(int(round(top_left.x())), int(round(top_left.y())))
        bar_y = self.editor.y() - self.bar.height() - 8
        if bar_y < 4:
            bar_y = self.editor.y() + self.editor.height() + 8
        view = self.canvas.viewport().rect()
        self.bar.move(max(24, min(self.editor.x(), view.width() - self.bar.width() - 6)), max(4, bar_y))
        self.grip.move(self.editor.x() - self.grip.width() - 3, self.editor.y())
        self.bar.raise_()
        self.grip.raise_()

    def reposition(self):
        self._reposition()

    def _drag(self, delta: QPointF):
        self.offset += QPointF(delta.x(), delta.y()) / self.zoom
        self._reposition()

    def _caret_at(self, pts: QPointF):
        origin = self._origin_pts()
        local = QPoint(int((pts.x() - origin.x()) * self.zoom + self.pad), int((pts.y() - origin.y()) * self.zoom))
        self.editor.setTextCursor(self.editor.cursorForPosition(local))

    def _sync_bar(self):
        style = self._style_of(self.editor.textCursor().charFormat())
        align = 'left'
        current = self.editor.alignment()
        for name, flag in ALIGNMENTS.items():
            if current & flag:
                align = name
                break
        self.bar.sync(self.fonts.display_name(style.font), round(style.size, 1), style.eff_weight >= 600, style.italic, QColor(*style.color), align,
                      style.underline, style.strike)

    def _restyle(self, change):
        cursor = self.editor.textCursor()
        doc = self.editor.document()
        if not cursor.hasSelection():
            style = self._style_of(cursor.charFormat())
            self.editor.mergeCurrentCharFormat(self._char_format(change(style)))
            self.editor.setFocus()
            self._sync_bar()
            return
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        jobs = []
        block = doc.findBlock(start)
        while block.isValid() and block.position() < end:
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                if fragment.isValid():
                    a = max(fragment.position(), start)
                    b = min(fragment.position() + fragment.length(), end)
                    if a < b:
                        jobs.append((a, b, change(self._style_of(fragment.charFormat()))))
                it += 1
            block = block.next()
        cursor.beginEditBlock()
        for a, b, style in jobs:
            edit = QTextCursor(doc)
            edit.setPosition(a)
            edit.setPosition(b, QTextCursor.KeepAnchor)
            edit.mergeCharFormat(self._char_format(style))
        cursor.endEditBlock()
        self.editor.setFocus()
        self._sync_bar()

    def _family(self, family: str):
        self._restyle(lambda s: s.with_(font=family, xref=0))

    def _size(self, value: float):
        self._restyle(lambda s: s.with_(size=round(value, 2)))

    def _bold(self, on: bool):
        self._restyle(lambda s: s.with_(weight=700 if on else 400))

    def _italic(self, on: bool):
        self._restyle(lambda s: s.with_(italic=on))

    def _underline(self, on: bool):
        self._restyle(lambda s: s.with_(underline=on))

    def _strike(self, on: bool):
        self._restyle(lambda s: s.with_(strike=on))

    def _shortcut(self, name: str):
        current = self._style_of(self.editor.textCursor().charFormat())
        if name == 'bold':
            self._bold(current.eff_weight < 600)
        elif name == 'italic':
            self._italic(not current.italic)
        elif name == 'underline':
            self._underline(not current.underline)

    def _color(self, color: QColor):
        rgb = (color.red(), color.green(), color.blue())
        self._restyle(lambda s: s.with_(color=rgb))

    def _align(self, name: str):
        self.editor.setAlignment(ALIGNMENTS[name])
        self.align = name
        self._sync_bar()
        self.editor.setFocus()

    def eventFilter(self, obj, event):
        if obj is self.editor and event.type() == QEvent.FocusOut and not self.finished:
            QTimer.singleShot(0, self._maybe_commit)
        return False

    def _maybe_commit(self):
        if self.finished:
            return
        probe = QApplication.focusWidget()
        owned = (self.editor, self.bar, self.grip)
        while probe is not None:
            if probe in owned:
                return
            probe = probe.parentWidget()
        if QApplication.activePopupWidget() is not None:
            return
        self.commit()

    def _read_paragraphs(self):
        paragraphs = []
        block = self.editor.document().begin()
        while block.isValid():
            alignment = block.blockFormat().alignment()
            align = 'left'
            for name, flag in ALIGNMENTS.items():
                if alignment & flag:
                    align = name
                    break
            para = Paragraph(align=align)
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                if fragment.isValid() and fragment.length():
                    para.runs.append((fragment.text().replace(' ', ' '), self._style_of(fragment.charFormat())))
                it += 1
            paragraphs.append(para)
            block = block.next()
        return paragraphs

    def _style_of(self, fmt: QTextCharFormat) -> Style:
        index = fmt.property(STYLE_ID)
        if isinstance(index, int) and 0 <= index < len(self.styles):
            return self.styles[index]
        return self.base_style

    def commit(self):
        if self.finished:
            return
        self.finished = True
        paragraphs = self._read_paragraphs()
        moved = abs(self.offset.x()) > 0.05 or abs(self.offset.y()) > 0.05
        changed = self._signature(paragraphs) != self.original or moved
        has_text = any(r[0].strip() for p in paragraphs for r in p.runs)
        self._close()
        result = None
        if changed:
            sizes = [s.size for p in paragraphs for t, s in p.runs if t.strip()] or [self.base_style.size]
            leading = self.leading
            if self.block is not None and self.block.dominant.size > 0:
                leading = self.leading * (max(sizes) / self.block.dominant.size)
            elif self.block is None:
                leading = max(sizes) * 1.2
            x0 = self.x0 + self.offset.x()
            baseline = self.first_baseline + self.offset.y()
            if self.block is not None and not has_text:
                result = ('delete', self.block)
            elif has_text and self.block is not None:
                result = ('edit', self.block, paragraphs, x0, baseline, self.width, leading)
            elif has_text:
                result = ('add', self.page, paragraphs, x0, baseline, self.width, leading)
        self.done.emit(result)

    def cancel(self):
        if self.finished:
            return
        self.finished = True
        self._close()
        self.done.emit(None)

    def _close(self):
        for widget in (self.editor, self.bar, self.grip):
            widget.hide()
            widget.deleteLater()


def first_top(point):
    return point.y() if point is not None else 0.0


def _fitz():
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    return fitz


def _to_fitz(rect):
    fitz = _fitz()
    if hasattr(rect, 'x0'):
        return fitz.Rect(rect)
    return fitz.Rect(rect.left(), rect.top(), rect.right(), rect.bottom())
