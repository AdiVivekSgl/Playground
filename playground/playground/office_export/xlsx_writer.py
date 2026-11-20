# Copyright (c) 2026, Frontec and contributors
# For license information, please see license.txt

"""
Print-format HTML -> editable Excel (.xlsx), with openpyxl.

A print format is a page, not a grid, so this lays the page out top to bottom on
one sheet:

* each <table> becomes real cells: rowspan/colspan merges, borders, fills, bold /
  italic / colour / size, alignment and wrapping; amounts such as
  "₹ 1,23,456.50" or "12.5%" become numbers with a matching number format (Indian
  digit grouping kept), so totals can be re-summed; codes (HSN, GSTIN, phone)
  stay text,
* text outside tables (titles, addresses, terms) becomes rows in column A —
  centred / long text is merged across the used width and wrapped,
* Bootstrap rows / flex / grid containers put their columns side by side,
* images (letterhead, logo, QR) are placed at their position,
* page breaks become Excel page breaks; a page-number footer becomes
  "Page &P of &N". Gridlines are hidden so it reads like the printout.

A table that itself contains tables (a layout table) is unrolled: each cell's
content is laid out in turn.
"""

import math
from collections import defaultdict
from io import BytesIO

from bs4 import Tag
from openpyxl import Workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.pagebreak import Break

from playground.playground.office_export import html_source as hs
from playground.playground.office_export.css import (
	apply_text_transform,
	first_font_family,
	is_bold,
	parse_color,
)
from playground.playground.office_export.images import display_size_pt

PAPER_SIZES = {"Letter": 1, "Legal": 5, "A3": 8, "A4": 9, "A5": 11, "B5": 13}
ROW_HEIGHT_PT = 15.0
CHAR_WIDTH_PT = 5.6  # ~ one Excel width unit at 10-11pt
H_ALIGN = {"left": "left", "right": "right", "center": "center", "justify": "justify"}
V_ALIGN = {"top": "top", "middle": "center", "bottom": "bottom"}
INVALID_SHEET_CHARS = set('[]:*?/\\')


class _Content:
	"""Inline content collected from an element: lines of (text, computed-style) segments."""

	def __init__(self):
		self.lines = [[]]
		self.images = []
		self.pending_space = False
		self.has_page_field = False

	def add(self, raw, comp, preserve=False):
		if preserve:
			for i, part in enumerate(raw.split("\n")):
				if i:
					self.newline(force=True)
				if part:
					self.lines[-1].append((part, comp))
			return
		text = hs.collapse_ws(raw)
		if not text.strip():
			if text and self.lines[-1]:
				self.pending_space = True
			return
		if text[0] == " " and self.lines[-1]:
			self.pending_space = True
		trailing = text.endswith(" ")
		text = text.strip()
		if self.pending_space and self.lines[-1]:
			text = " " + text
		self.lines[-1].append((apply_text_transform(text, comp), comp))
		self.pending_space = trailing

	def separator(self):
		if self.lines[-1]:
			self.pending_space = True

	def newline(self, force=False):
		if self.lines[-1] or force:
			self.lines.append([])
		self.pending_space = False

	def clean_lines(self):
		lines = list(self.lines)
		while lines and not lines[-1]:
			lines.pop()
		while lines and not lines[0]:
			lines.pop(0)
		return lines

	def text(self):
		return "\n".join("".join(t for t, _ in line) for line in self.clean_lines())

	def is_empty(self):
		return not self.clean_lines()


class XlsxWriter:
	def __init__(self, prepared, image_loader=None, sheet_title="Sheet1", page_size="A4", landscape=False, margins_mm=(15, 15, 15, 15)):
		self.p = prepared
		self.styles = prepared.styles
		self.load_image = image_loader or (lambda src: None)
		self.sheet_title = _sheet_title(sheet_title)
		self.page_size = page_size
		self.landscape = landscape
		self.margins_mm = margins_mm
		self.row = 1
		self.max_col = 1
		self.col_chars = defaultdict(float)
		self.wide_rows = []  # (row, text length): paragraph rows merged across the final width
		self.has_page_field = False
		self.pending_break = False
		self.base_font = None

	# ------------------------------------------------------------------ public
	def render(self):
		wb = Workbook()
		ws = wb.active
		ws.title = self.sheet_title
		self.ws = ws
		root_style = self.styles.computed(self.p.root)
		self.base_font = (first_font_family(root_style) or "Arial", root_style.get("font-size", 10))

		if self.p.header is not None:
			self._blocks(self.p.header, in_body=False)
		self._blocks(self.p.root, in_body=True)
		self.pending_break = False
		if self.p.footer is not None:
			self._blocks(self.p.footer, in_body=False)

		self._finish()
		out = BytesIO()
		wb.save(out)
		return out.getvalue()

	# ------------------------------------------------------------------ block flow
	def _blocks(self, el, in_body):
		para = _Content()
		for child in el.children:
			if hs.is_text(child):
				self._add_text(para, str(child), el)
				continue
			if not isinstance(child, Tag) or hs.is_hidden(child, self.styles) or hs.is_header_footer(child):
				continue
			name = child.name
			if name == "br":
				para.newline(force=True)
				continue
			if name == "img":
				self._flush(para, el)
				para = _Content()
				self._image(child)
				continue
			if hs.page_field(child):
				self.has_page_field = True
				continue
			is_table = name == "table" or hs.display_of(child, self.styles) == "table"
			is_row = not is_table and hs.is_layout_row(child, self.styles)
			if is_table or is_row or name == "hr" or hs.is_block(child, self.styles):
				self._flush(para, el)
				para = _Content()
				if in_body and hs.page_break_before(child, self.styles):
					self._page_break()
				if is_table:
					self._table(child, in_body)
				elif is_row:
					self._layout_row(child, in_body)
				elif name != "hr":
					self._blocks(child, in_body)
				if in_body and hs.page_break_after(child, self.styles):
					self._page_break()
				continue
			self._collect(child, para)
		self._flush(para, el)

	def _add_text(self, content, raw, style_el):
		comp = self.styles.computed(style_el)
		ws = (comp.get("white-space") or "").lower()
		content.add(raw, comp, preserve=ws in ("pre", "pre-wrap", "break-spaces"))

	def _collect(self, el, content):
		"""Inline content of `el` (and anything nested) into `content`."""
		is_row = hs.is_layout_row(el, self.styles)
		for child in el.children:
			if hs.is_text(child):
				self._add_text(content, str(child), el)
				continue
			if not isinstance(child, Tag) or hs.is_hidden(child, self.styles) or hs.is_header_footer(child):
				continue
			name = child.name
			if name == "br":
				content.newline(force=True)
			elif name == "img":
				content.images.append(child)
			elif hs.page_field(child):
				content.has_page_field = True
				self.has_page_field = True
			elif name in ("td", "th"):
				content.separator()
				self._collect(child, content)
			elif name == "tr":
				content.newline()
				self._collect(child, content)
				content.newline()
			elif is_row:
				content.separator()  # columns of a row read as one line: "Label  Value"
				self._collect(child, content)
			elif name == "table" or hs.is_block(child, self.styles):
				content.newline()
				self._collect(child, content)
				content.newline()
			else:
				self._collect(child, content)

	def _flush(self, content, block_el):
		for image in content.images:
			self._image(image)
		content.images = []
		lines = content.clean_lines()
		if not lines:
			return
		self._start_block()
		align = hs.text_align(self.styles, block_el)
		for line in lines:
			if not line:
				self.row += 1
				continue
			cell = self.ws.cell(self.row, 1)
			self._set_value(cell, [line])
			cell.alignment = Alignment(horizontal=H_ALIGN.get(align), vertical="top")
			text_len = sum(len(t) for t, _ in line)
			if align in ("center", "right") or text_len > 60:
				self.wide_rows.append((self.row, text_len, align))
			self.row += 1

	# ------------------------------------------------------------------ cells
	def _font(self, comp, inline=False):
		name = first_font_family(comp) or self.base_font[0]
		size = round(comp.get("font-size", self.base_font[1]) * 2) / 2
		color = parse_color(comp.get("color"))
		deco = (comp.get("text-decoration") or "").lower()
		kwargs = {
			"b": is_bold(comp) or None,
			"i": (comp.get("font-style") or "").lower() in ("italic", "oblique") or None,
			"u": "single" if "underline" in deco else None,
			"strike": "line-through" in deco or None,
			"color": color if color and color != "000000" else None,
			"sz": size,
		}
		va = (comp.get("vertical-align") or "").lower()
		if va in ("super", "sub"):
			kwargs["vertAlign"] = "superscript" if va == "super" else "subscript"
		if inline:
			return InlineFont(rFont=name, **kwargs)
		return Font(
			name=name,
			size=kwargs["sz"],
			bold=kwargs["b"],
			italic=kwargs["i"],
			underline=kwargs["u"],
			strike=kwargs["strike"],
			color=kwargs["color"],
			vertAlign=kwargs.get("vertAlign"),
		)

	def _set_value(self, cell, lines, number_ok=False):
		"""Write lines of segments: number, plain text with one font, or rich text."""
		segments = []
		for i, line in enumerate(lines):
			if i:
				segments.append(("\n", segments[-1][1] if segments else None))
			segments.extend(line)
		text = "".join(t for t, _ in segments)
		if not text.strip():
			return ""
		comps = [c for t, c in segments if c is not None and t.strip()]
		first = comps[0] if comps else self.styles.computed(self.p.root)
		if number_ok and "\n" not in text.strip():
			parsed = hs.parse_number(text)
			if parsed is not None:
				cell.value = parsed.value
				cell.number_format = parsed.number_format
				cell.font = self._font(first)
				return text
		fonts = {self._font_key(c) for c in comps}
		if len(fonts) <= 1:
			cell.value = text
			cell.font = self._font(first)
		else:
			rich = CellRichText()
			last = first
			for t, comp in segments:
				comp = comp or last
				rich.append(TextBlock(self._font(comp, inline=True), t))
				last = comp
			cell.value = rich
			cell.font = self._font(first)
		return text

	def _font_key(self, comp):
		return (
			first_font_family(comp),
			round(comp.get("font-size", 10) * 2),
			is_bold(comp),
			(comp.get("font-style") or "").lower(),
			(comp.get("text-decoration") or "").lower(),
			parse_color(comp.get("color")),
			(comp.get("vertical-align") or "").lower() in ("super", "sub"),
		)

	# ------------------------------------------------------------------ tables
	def _table(self, table_el, in_body):
		grid = hs.build_grid(table_el, self.styles)
		if not grid.n_rows or not grid.n_cols:
			return
		if any(cell.el.find("table") is not None for cell in grid.cells):
			for r in range(grid.n_rows):
				for cell in grid.cells_in_row(r):
					self._blocks(cell.el, in_body)
			return

		self._start_block()
		start = self.row
		ws = self.ws
		for cell in grid.cells:
			row, col = start + cell.row, 1 + cell.col
			content = _Content()
			self._collect(cell.el, content)
			xl = ws.cell(row, col)
			text = self._set_value(xl, content.clean_lines(), number_ok=True)
			if xl.value is None:
				xl.font = self._font(self.styles.computed(cell.el))
			align = hs.text_align(self.styles, cell.el)
			lines = text.split("\n") if text else []
			wrap = len(lines) > 1 or len(text) > 50
			horizontal = H_ALIGN.get(align)
			if horizontal is None and isinstance(xl.value, (int, float)):
				horizontal = "right"
			xl.alignment = Alignment(
				horizontal=horizontal,
				vertical=V_ALIGN[hs.vertical_align(self.styles, cell)],
				wrap_text=wrap,
			)
			bg = hs.cell_background(self.styles, cell, grid)
			borders = hs.cell_borders(self.styles, cell, grid)
			last_row, last_col = row + cell.rowspan - 1, col + cell.colspan - 1
			if cell.rowspan > 1 or cell.colspan > 1:
				ws.merge_cells(start_row=row, start_column=col, end_row=last_row, end_column=last_col)
			for rr in range(row, last_row + 1):
				for cc in range(col, last_col + 1):
					target = ws.cell(rr, cc)
					target.border = Border(
						top=_side(borders.get("top")) if rr == row else Side(),
						bottom=_side(borders.get("bottom")) if rr == last_row else Side(),
						left=_side(borders.get("left")) if cc == col else Side(),
						right=_side(borders.get("right")) if cc == last_col else Side(),
					)
					if bg:
						target.fill = PatternFill("solid", fgColor=bg)
			if cell.colspan == 1 and lines:
				self.col_chars[col] = max(self.col_chars[col], min(max(len(line) for line in lines), 50))
			if len(lines) > 1 and cell.rowspan == 1:
				self._min_height(row, len(lines), xl.font)
			for image in content.images[:1]:
				self._image(image, anchor=xl.coordinate)
		self.max_col = max(self.max_col, grid.n_cols)
		self.row = start + grid.n_rows + 1  # blank row after a table

	def _layout_row(self, row_el, in_body):
		for line in hs.layout_lines(row_el, self.styles):
			cols = [el for el, _span in line if el is not None]
			if len(cols) == 1:
				self._blocks(cols[0], in_body)
				continue
			if any(c.find("table") is not None for c in cols):
				for c in cols:
					self._blocks(c, in_body)
				continue
			self._start_block()
			height_lines = 1
			for i, el in enumerate(cols):
				content = _Content()
				self._collect(el, content)
				if content.is_empty() and not content.images:
					continue
				xl = self.ws.cell(self.row, 1 + i)
				text = self._set_value(xl, content.clean_lines(), number_ok=True)
				lines = text.split("\n") if text else []
				xl.alignment = Alignment(
					horizontal=H_ALIGN.get(hs.text_align(self.styles, el)),
					vertical="top",
					wrap_text=len(lines) > 1,
				)
				bg = hs.background_of(self.styles, el)
				if bg:
					xl.fill = PatternFill("solid", fgColor=bg)
				if lines:
					self.col_chars[1 + i] = max(self.col_chars[1 + i], min(max(len(x) for x in lines), 50))
				height_lines = max(height_lines, len(lines))
				for image in content.images[:1]:
					self._image(image, anchor=xl.coordinate)
			self.max_col = max(self.max_col, len(cols))
			if height_lines > 1:
				self._min_height(self.row, height_lines, None)
			self.row += 1

	# ------------------------------------------------------------------ misc
	def _min_height(self, row, n_lines, font):
		size = (font.size if font is not None and font.size else self.base_font[1]) or 10
		height = n_lines * max(size * 1.35, 12)
		dim = self.ws.row_dimensions[row]
		dim.height = max(dim.height or 0, height)

	def _image(self, img_el, anchor=None):
		loaded = self.load_image(img_el.get("src"))
		if loaded is None:
			return
		width_pt, height_pt = display_size_pt(img_el, loaded, self.styles, 450)
		try:
			image = XLImage(BytesIO(loaded.data))
		except Exception:
			return
		image.width = int(width_pt / 0.75)
		image.height = int(height_pt / 0.75)
		if anchor:
			self.ws.add_image(image, anchor)
			return
		self._start_block()
		self.ws.add_image(image, f"A{self.row}")
		self.row += max(1, math.ceil(height_pt / ROW_HEIGHT_PT))

	def _page_break(self):
		self.pending_break = True  # emitted by the next block, so never a trailing break

	def _start_block(self):
		if self.pending_break and self.row > 1:
			self.ws.row_breaks.append(Break(id=self.row - 1))
		self.pending_break = False

	def _finish(self):
		ws = self.ws
		total_chars = 0.0
		for col in range(1, self.max_col + 1):
			chars = self.col_chars.get(col, 0)
			width = min(max(chars * 1.1 + 2, 8), 60) if chars else 10
			ws.column_dimensions[get_column_letter(col)].width = width
			total_chars += width
		last = get_column_letter(self.max_col)
		for row, length, align in self.wide_rows:
			if self.max_col > 1 and not any(ws.cell(row, c).value not in (None, "") for c in range(2, self.max_col + 1)):
				ws.merge_cells(f"A{row}:{last}{row}")
			cell = ws.cell(row, 1)
			if length > total_chars:
				cell.alignment = Alignment(horizontal=H_ALIGN.get(align), vertical="top", wrap_text=True)
				lines = math.ceil(length / max(total_chars, 1))
				self._min_height(row, lines, cell.font)
		ws.sheet_view.showGridLines = False
		ws.page_setup.paperSize = PAPER_SIZES.get(self.page_size, 9)
		ws.page_setup.orientation = "landscape" if self.landscape else "portrait"
		ws.page_setup.fitToWidth = 1
		ws.page_setup.fitToHeight = 0
		ws.sheet_properties.pageSetUpPr.fitToPage = True
		top, right, bottom, left = (m / 25.4 for m in self.margins_mm)
		ws.page_margins.top, ws.page_margins.right = top, right
		ws.page_margins.bottom, ws.page_margins.left = bottom, left
		if self.has_page_field:
			ws.oddFooter.center.text = "Page &P of &N"


def _side(border):
	if not border:
		return Side()
	width, color, style = border
	if style == "double":
		name = "double"
	elif style == "dashed":
		name = "mediumDashed" if width > 1.5 else "dashed"
	elif style == "dotted":
		name = "dotted"
	else:
		name = "thin" if width <= 1.2 else "medium" if width <= 2.5 else "thick"
	return Side(style=name, color=color)


def _sheet_title(title):
	cleaned = "".join("-" if ch in INVALID_SHEET_CHARS else ch for ch in (title or "Sheet1")).strip("'")
	return (cleaned or "Sheet1")[:31]
