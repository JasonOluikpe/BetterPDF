from dataclasses import dataclass, field
from typing import List

try:
    import pymupdf as fitz
except ImportError:
    import fitz

from src.typography import FontResolver, Style


@dataclass
class Piece:
    x: float
    y: float
    text: str
    choice: object
    style: Style
    width: float


@dataclass
class Paragraph:
    runs: List[tuple] = field(default_factory=list)
    align: str = 'left'


def _tokens(paragraph):
    tokens = []
    for text, style in paragraph.runs:
        buf = ''
        for ch in text:
            if ch == ' ':
                if buf:
                    tokens.append((buf, style, False))
                    buf = ''
                tokens.append((' ', style, True))
            else:
                buf += ch
        if buf:
            tokens.append((buf, style, False))
    return tokens


def _split_long(token_text, style, resolver, width):
    parts, current = [], ''
    for ch in token_text:
        if current and resolver.width(current + ch, style) > width:
            parts.append(current)
            current = ch
        else:
            current += ch
    if current:
        parts.append(current)
    return parts


def wrap(paragraph, resolver, width):
    lines, line, line_w = [], [], 0.0
    for text, style, is_space in _tokens(paragraph):
        w = resolver.width(text, style)
        if is_space:
            if line:
                line.append((text, style, w, True))
                line_w += w
            continue
        if line and line_w + w > width + 0.01:
            while line and line[-1][3]:
                line_w -= line[-1][2]
                line.pop()
            lines.append((line, line_w))
            line, line_w = [], 0.0
        if w > width and not line:
            pieces = _split_long(text, style, resolver, width)
            for part in pieces[:-1]:
                pw = resolver.width(part, style)
                lines.append(([(part, style, pw, False)], pw))
            text = pieces[-1]
            w = resolver.width(text, style)
        line.append((text, style, w, False))
        line_w += w
    while line and line[-1][3]:
        line_w -= line[-1][2]
        line.pop()
    lines.append((line, line_w))
    return lines


def layout(paragraphs, resolver: FontResolver, x0: float, width: float, baseline: float, leading: float, para_gap: float = 0.0):
    pieces = []
    y = baseline
    last_bottom = baseline
    for paragraph in paragraphs:
        lines = wrap(paragraph, resolver, width)
        for l_index, (line, line_w) in enumerate(lines):
            is_last = l_index == len(lines) - 1
            if paragraph.align == 'center':
                x = x0 + (width - line_w) / 2
            elif paragraph.align == 'right':
                x = x0 + width - line_w
            else:
                x = x0
            spaces = [i for i, item in enumerate(line) if item[3]]
            extra = 0.0
            if paragraph.align == 'justify' and not is_last and spaces:
                extra = (width - line_w) / len(spaces)
            cx = x
            merged = None
            cx_start = x
            for text, style, w, is_space in line:
                piece_w = w + (extra if is_space else 0.0)
                if extra == 0.0 and merged is not None and merged[1] == style:
                    merged[0] += text
                    merged[2] += piece_w
                else:
                    if merged is not None:
                        pieces.append((merged, cx_start, y))
                    merged = [text, style, piece_w]
                    cx_start = cx
                cx += piece_w
            if merged is not None:
                pieces.append((merged, cx_start, y))
            last_bottom = y
            y += leading
        y += para_gap
    result = []
    for (text, style, _w), px, py in pieces:
        for segment, choice in resolver.segments(text, style):
            if style.spacing:
                for ch, shift in zip(segment, choice.kern_offsets(segment, style.size)):
                    px += shift
                    sw = choice.font.text_length(ch, fontsize=style.size)
                    result.append(Piece(px, py, ch, choice, style, sw))
                    px += sw + style.spacing
                continue
            for chunk, shift in choice.chunks(segment, style.size):
                px += shift
                sw = choice.font.text_length(chunk, fontsize=style.size)
                result.append(Piece(px, py, chunk, choice, style, sw))
                px += sw
    return result, last_bottom


def write_pieces(page, pieces, resolver: FontResolver):
    for piece in pieces:
        if not piece.text.strip():
            continue
        name = resolver.register(page, piece.choice)
        color = tuple(c / 255.0 for c in piece.style.color)
        kwargs = dict(fontname=name, fontsize=piece.style.size, color=color)
        point = fitz.Point(piece.x, piece.y)
        if piece.style.bold and not piece.choice.real_bold:
            kwargs.update(render_mode=2, border_width=0.028, fill=color)
        if piece.style.italic and not piece.choice.real_italic:
            kwargs['morph'] = (point, fitz.Matrix(1, 0, -0.2, 1, 0, 0))
        page.insert_text(point, piece.text, **kwargs)
    draw_decorations(page, pieces)


def draw_decorations(page, pieces):
    runs = []
    for piece in pieces:
        style = piece.style
        if not (style.underline or style.strike):
            continue
        for kind in ('underline', 'strike'):
            if not getattr(style, kind):
                continue
            key = (kind, round(piece.y, 2), style.size, style.color)
            if runs and runs[-1][0] == key and piece.x - runs[-1][2] < style.size * 0.6:
                runs[-1][2] = piece.x + piece.width
            else:
                runs.append([key, piece.x, piece.x + piece.width])
    for (kind, y, size, rgb), x0, x1 in runs:
        thickness = max(0.4, size * 0.055)
        color = tuple(c / 255.0 for c in rgb)
        line_y = y + size * 0.13 if kind == 'underline' else y - size * 0.29
        page.draw_rect(fitz.Rect(x0, line_y - thickness / 2, x1, line_y + thickness / 2), color=None, fill=color)
