import io
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

try:
    import pymupdf as fitz
except ImportError:
    import fitz


OFFICE_SUFFIXES = {'.docx', '.doc', '.odt', '.rtf', '.pptx', '.ppt', '.odp', '.xlsx', '.xls', '.ods'}
IMAGE_SUFFIXES = {'.png', '.jpg', '.jpeg', '.bmp', '.gif', '.tif', '.tiff', '.webp'}
TEXT_SUFFIXES = {'.txt', '.md', '.log', '.csv'}
OPEN_FILTER = 'Documents (*.pdf *.docx *.pptx *.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff *.webp *.txt);;PDF Files (*.pdf);;All Files (*)'


class ConvertError(Exception):
    pass


def supported(path) -> bool:
    suffix = Path(path).suffix.lower()
    return suffix == '.pdf' or suffix in OFFICE_SUFFIXES or suffix in IMAGE_SUFFIXES or suffix in TEXT_SUFFIXES


def soffice_path():
    for name in ('soffice', 'libreoffice'):
        found = shutil.which(name)
        if found:
            return found
    candidates = []
    if sys.platform == 'win32':
        for base in (os.environ.get('PROGRAMFILES'), os.environ.get('PROGRAMFILES(X86)')):
            if base:
                candidates.append(Path(base) / 'LibreOffice' / 'program' / 'soffice.exe')
    elif sys.platform == 'darwin':
        candidates.append(Path('/Applications/LibreOffice.app/Contents/MacOS/soffice'))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


def office_to_pdf(path) -> bytes:
    exe = soffice_path()
    if exe is None:
        raise ConvertError('LibreOffice not found')
    with tempfile.TemporaryDirectory() as work:
        profile = Path(work) / 'profile'
        command = [exe, f'-env:UserInstallation={profile.as_uri()}', '--headless', '--convert-to', 'pdf', '--outdir', work, str(path)]
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=180)
        except (subprocess.SubprocessError, OSError) as error:
            raise ConvertError(str(error))
        produced = Path(work) / (Path(path).stem + '.pdf')
        if not produced.is_file():
            raise ConvertError('Conversion produced no file')
        return produced.read_bytes()


def image_to_pdf(path) -> bytes:
    try:
        image = fitz.open(str(path))
        data = image.convert_to_pdf()
        image.close()
        return data
    except Exception as error:
        raise ConvertError(str(error))


def text_to_pdf(path) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import Preformatted, SimpleDocTemplate
    text = Path(path).read_text(encoding='utf-8', errors='replace')
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=inch, rightMargin=inch, topMargin=inch, bottomMargin=inch)
    style = ParagraphStyle('mono', fontName='Courier', fontSize=10, leading=13)
    doc.build([Preformatted(text, style, maxLineLength=90)])
    return buffer.getvalue()


def _family(name, bold, italic):
    lowered = (name or '').lower()
    key = (int(bool(bold)), int(bool(italic)))
    if any(k in lowered for k in ('courier', 'consolas', 'mono', 'menlo', 'code')):
        return {(0, 0): 'Courier', (1, 0): 'Courier-Bold', (0, 1): 'Courier-Oblique', (1, 1): 'Courier-BoldOblique'}[key]
    if any(k in lowered for k in ('times', 'georgia', 'garamond', 'cambria', 'palatino', 'serif', 'book', 'minion')) and 'sans' not in lowered:
        return {(0, 0): 'Times-Roman', (1, 0): 'Times-Bold', (0, 1): 'Times-Italic', (1, 1): 'Times-BoldItalic'}[key]
    return {(0, 0): 'Helvetica', (1, 0): 'Helvetica-Bold', (0, 1): 'Helvetica-Oblique', (1, 1): 'Helvetica-BoldOblique'}[key]


def _hex(color, default='#000000'):
    try:
        return '#%02X%02X%02X' % (color[0], color[1], color[2])
    except Exception:
        return default


def _run_style(run, paragraph, document):
    size = None
    for source in (run.font, getattr(run.style, 'font', None) if run.style is not None else None, paragraph.style.font if paragraph.style is not None else None):
        if source is not None and source.size:
            size = source.size.pt
            break
    name = run.font.name or (paragraph.style.font.name if paragraph.style is not None and paragraph.style.font.name else None) or document.styles['Normal'].font.name
    bold = run.bold if run.bold is not None else (paragraph.style.font.bold if paragraph.style is not None else None)
    italic = run.italic if run.italic is not None else (paragraph.style.font.italic if paragraph.style is not None else None)
    color = None
    try:
        if run.font.color is not None and run.font.color.rgb is not None:
            color = _hex(run.font.color.rgb)
    except Exception:
        color = None
    return size, name, bold, italic, color


def docx_to_pdf(path) -> bytes:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph as DocxParagraph
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table as RLTable, TableStyle

    document = Document(str(path))
    section = document.sections[0]
    page = (section.page_width.pt, section.page_height.pt) if section.page_width and section.page_height else (595.3, 841.9)
    margins = [(m.pt if m is not None else 72) for m in (section.left_margin, section.right_margin, section.top_margin, section.bottom_margin)]
    available = page[0] - margins[0] - margins[1]
    buffer = io.BytesIO()
    template = SimpleDocTemplate(buffer, pagesize=page, leftMargin=margins[0], rightMargin=margins[1], topMargin=margins[2], bottomMargin=margins[3])
    default_size = document.styles['Normal'].font.size.pt if document.styles['Normal'].font.size else 11
    alignments = {None: TA_LEFT, 0: TA_LEFT, 1: TA_CENTER, 2: TA_RIGHT, 3: TA_JUSTIFY}
    heading_sizes = {'title': 26, 'heading 1': 20, 'heading 2': 16, 'heading 3': 14, 'heading 4': 12}
    story, counters = [], {}

    def blobs_for(run):
        out = []
        for blip in run._element.iter('{http://schemas.openxmlformats.org/drawingml/2006/main}blip'):
            rid = blip.get('{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed')
            if rid and rid in document.part.related_parts:
                out.append(document.part.related_parts[rid].blob)
        return out

    def build_paragraph(par, width):
        style_name = (par.style.name if par.style is not None else '').lower()
        parts, images, max_size = [], [], 0
        for run in par.runs:
            images.extend(blobs_for(run))
            text = run.text
            if not text:
                continue
            size, name, bold, italic, color = _run_style(run, par, document)
            if style_name in heading_sizes:
                size = size or heading_sizes[style_name]
                bold = True if bold is None else bold
            size = size or default_size
            max_size = max(max_size, size)
            font = _family(name, bold, italic)
            chunk = escape(text).replace('\n', '<br/>').replace('\t', '    ')
            attrs = f'name="{font}" size="{size}"' + (f' color="{color}"' if color else '')
            chunk = f'<font {attrs}>{chunk}</font>'
            if run.underline:
                chunk = f'<u>{chunk}</u>'
            parts.append(chunk)
        text = ''.join(parts)
        if 'list bullet' in style_name:
            text = '&bull;&nbsp;&nbsp;' + text
        elif 'list number' in style_name:
            counters[style_name] = counters.get(style_name, 0) + 1
            text = f'{counters[style_name]}.&nbsp;&nbsp;' + text
        else:
            counters.clear()
        pf = par.paragraph_format
        align = par.alignment if par.alignment is not None else (par.style.paragraph_format.alignment if par.style is not None else None)
        size = max_size or default_size
        indent = pf.left_indent.pt if pf.left_indent is not None else (28 if 'list' in style_name else 0)
        first = pf.first_line_indent.pt if pf.first_line_indent is not None else 0
        before = pf.space_before.pt if pf.space_before is not None else (10 if style_name in heading_sizes else 0)
        after = pf.space_after.pt if pf.space_after is not None else 6
        rl_style = ParagraphStyle('p', fontName='Helvetica', fontSize=size, leading=size * 1.25, alignment=alignments.get(int(align) if align is not None else None, TA_LEFT),
                                  leftIndent=indent, firstLineIndent=first, spaceBefore=before, spaceAfter=after)
        flow = []
        if text.strip():
            flow.append(Paragraph(text, rl_style))
        elif not images:
            flow.append(Spacer(1, size * 1.1))
        for blob in images:
            try:
                reader = fitz.Pixmap(blob)
                w, h = reader.width * 0.75, reader.height * 0.75
                scale = min(1.0, width / w) if w else 1.0
                flow.append(Image(io.BytesIO(blob), width=w * scale, height=h * scale))
            except Exception:
                continue
        return flow

    for child in document.element.body.iterchildren():
        tag = child.tag.split('}')[-1]
        if tag == 'p':
            par = DocxParagraph(child, document)
            if 'w:br w:type="page"' in child.xml:
                story.append(PageBreak())
            story.extend(build_paragraph(par, available))
        elif tag == 'tbl':
            table = Table(child, document)
            rows = []
            cols = max((len(r.cells) for r in table.rows), default=1)
            cell_w = available / max(1, cols)
            for row in table.rows:
                cells, seen = [], set()
                for cell in row.cells:
                    if id(cell._tc) in seen:
                        cells.append('')
                        continue
                    seen.add(id(cell._tc))
                    flows = []
                    for par in cell.paragraphs:
                        flows.extend(build_paragraph(par, cell_w - 12))
                    cells.append(flows or '')
                rows.append(cells)
            if rows:
                rl = RLTable(rows, colWidths=[cell_w] * cols, repeatRows=1)
                rl.setStyle(TableStyle([('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#888888')), ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                        ('LEFTPADDING', (0, 0), (-1, -1), 5), ('RIGHTPADDING', (0, 0), (-1, -1), 5)]))
                story.append(rl)
                story.append(Spacer(1, 8))
    if not story:
        story.append(Spacer(1, 12))
    try:
        template.build(story)
    except Exception as error:
        raise ConvertError(str(error))
    return buffer.getvalue()


def pptx_to_pdf(path) -> bytes:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas as rl_canvas
    from reportlab.platypus import Frame, KeepInFrame, Paragraph

    presentation = Presentation(str(path))
    width, height = presentation.slide_width / 12700.0, presentation.slide_height / 12700.0
    buffer = io.BytesIO()
    pdf = rl_canvas.Canvas(buffer, pagesize=(width, height))
    alignments = {1: TA_LEFT, 2: TA_CENTER, 3: TA_RIGHT, 4: TA_JUSTIFY}

    def rgb_of(fill_color):
        try:
            return _hex(fill_color.rgb)
        except Exception:
            return None

    def solid(fill):
        try:
            if fill.type == 1:
                return rgb_of(fill.fore_color)
        except Exception:
            pass
        return None

    def draw_text(frame_source, x, y, w, h):
        flows = []
        for par in frame_source.paragraphs:
            parts, size = [], 0
            for run in par.runs:
                if not run.text:
                    continue
                font = run.font
                run_size = font.size.pt if font.size else 18
                size = max(size, run_size)
                color = None
                try:
                    if font.color is not None and font.color.type is not None:
                        color = rgb_of(font.color)
                except Exception:
                    color = None
                name = _family(font.name, font.bold, font.italic)
                attrs = f'name="{name}" size="{run_size}" color="{color or "#000000"}"'
                chunk = f'<font {attrs}>{escape(run.text)}</font>'
                if font.underline:
                    chunk = f'<u>{chunk}</u>'
                parts.append(chunk)
            if not parts:
                flows.append(Paragraph('&nbsp;', ParagraphStyle('e', fontName='Helvetica', fontSize=size or 14, leading=(size or 14) * 1.2)))
                continue
            align = alignments.get(int(par.alignment) if par.alignment is not None else 1, TA_LEFT)
            flows.append(Paragraph(''.join(parts), ParagraphStyle('p', fontName='Helvetica', fontSize=size or 18, leading=(size or 18) * 1.2,
                                                                  alignment=align, leftIndent=par.level * 18, spaceAfter=4)))
        if flows:
            holder = KeepInFrame(w, h, flows, mode='shrink')
            Frame(x, y, w, h, leftPadding=7, rightPadding=7, topPadding=4, bottomPadding=4, showBoundary=0).addFromList([holder], pdf)

    def draw_shape(shape):
        try:
            x = shape.left / 12700.0
            w = shape.width / 12700.0
            h = shape.height / 12700.0
            y = height - shape.top / 12700.0 - h
        except Exception:
            return
        kind = shape.shape_type
        if kind == MSO_SHAPE_TYPE.GROUP:
            for child in shape.shapes:
                draw_shape(child)
            return
        if kind == MSO_SHAPE_TYPE.PICTURE:
            try:
                pdf.drawImage(ImageReader(io.BytesIO(shape.image.blob)), x, y, w, h, mask='auto')
            except Exception:
                pass
            return
        if getattr(shape, 'has_table', False) and shape.has_table:
            table = shape.table
            cy = height - shape.top / 12700.0
            for row in table.rows:
                rh = row.height / 12700.0
                cx = x
                for ci, cell in enumerate(row.cells):
                    cw = table.columns[ci].width / 12700.0
                    pdf.setStrokeColorRGB(0.6, 0.6, 0.6)
                    pdf.rect(cx, cy - rh, cw, rh, stroke=1, fill=0)
                    draw_text(cell.text_frame, cx, cy - rh, cw, rh)
                    cx += cw
                cy -= rh
            return
        try:
            fill = solid(shape.fill)
        except Exception:
            fill = None
        try:
            line = solid(shape.line.fill)
        except Exception:
            line = None
        if fill or line:
            if fill:
                pdf.setFillColor(fill)
            if line:
                pdf.setStrokeColor(line)
            try:
                ellipse = 'OVAL' in str(shape.auto_shape_type)
            except Exception:
                ellipse = False
            if ellipse:
                pdf.ellipse(x, y, x + w, y + h, stroke=1 if line else 0, fill=1 if fill else 0)
            else:
                pdf.rect(x, y, w, h, stroke=1 if line else 0, fill=1 if fill else 0)
        if getattr(shape, 'has_text_frame', False) and shape.has_text_frame and shape.text_frame.text.strip():
            draw_text(shape.text_frame, x, y, w, h)

    for slide in presentation.slides:
        try:
            background = solid(slide.background.fill)
        except Exception:
            background = None
        pdf.setFillColor(background or '#FFFFFF')
        pdf.rect(0, 0, width, height, stroke=0, fill=1)
        for shape in slide.shapes:
            draw_shape(shape)
        pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def to_pdf_bytes(path) -> bytes:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == '.pdf':
        return path.read_bytes()
    if suffix in IMAGE_SUFFIXES:
        return image_to_pdf(path)
    if suffix in TEXT_SUFFIXES:
        return text_to_pdf(path)
    if suffix in OFFICE_SUFFIXES:
        if soffice_path() is not None:
            try:
                return office_to_pdf(path)
            except ConvertError:
                pass
        if suffix == '.docx':
            return docx_to_pdf(path)
        if suffix == '.pptx':
            return pptx_to_pdf(path)
        raise ConvertError(f'{suffix} files need LibreOffice installed')
    raise ConvertError(f'Cannot open {suffix} files')
