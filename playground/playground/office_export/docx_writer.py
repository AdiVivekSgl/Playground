# Copyright (c) 2026, Frontec and contributors
# For license information, please see license.txt

"""
Print-format HTML -> editable Word (.docx), with python-docx.

Walks the rendered print HTML in document order:

* text and inline tags become styled runs (bold / italic / underline / colour /
  size / font / caps / super- and subscript),
* block tags become paragraphs (alignment, page breaks, lists, rules),
* <table> becomes a real Word table: rowspan/colspan merges, per-cell borders and
  shading, vertical alignment, column widths, repeating header rows,
* Bootstrap rows (`.row > .col-*`), flex and grid containers become borderless
  layout tables so side-by-side blocks stay side by side,
* <img> is embedded (letterheads, logos, QR codes, signatures),
* wkhtmltopdf's `#header-html` / `#footer-html` go into the Word page header /
  footer, with `<span class="page|topage">` turned into live PAGE / NUMPAGES fields.
"""

from io import BytesIO

from bs4 import Tag
from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from docx.table import _Cell

from playground.playground.office_export import html_source as hs
from playground.playground.office_export.css import (
	apply_text_transform,
	first_font_family,
	is_bold,
	parse_color,
	resolve_width,
)
from playground.playground.office_export.images import display_size_pt

PAGE_SIZES_MM = {
	"A3": (297, 420),
	"A4": (210, 297),
	"A5": (148, 210),
	"B5": (176, 250),
	"Letter": (215.9, 279.4),
	"Legal": (215.9, 355.6),
}
ALIGN = {
	"left": WD_ALIGN_PARAGRAPH.LEFT,
	"right": WD_ALIGN_PARAGRAPH.RIGHT,
	"center": WD_ALIGN_PARAGRAPH.CENTER,
	"justify": WD_ALIGN_PARAGRAPH.JUSTIFY,
}
VALIGN = {
	"top": WD_CELL_VERTICAL_ALIGNMENT.TOP,
	"middle": WD_CELL_VERTICAL_ALIGNMENT.CENTER,
	"bottom": WD_CELL_VERTICAL_ALIGNMENT.BOTTOM,
}
BORDER_VAL = {"solid": "single", "dashed": "dashed", "dotted": "dotted", "double": "double"}
CELL_PAD_PT = 2.5  # left/right cell padding written into each table


class _Flow:
	"""Where content is going: a body / header / cell, its width, the open paragraph."""

	def __init__(self, container, width_pt, reuse=None, in_body=False):
		self.container = container
		self.width = max(width_pt, 18.0)
		self.para = None
		self.reuse = reuse  # an existing empty paragraph to fill first (cells, headers)
		self.in_body = in_body
		self.pending_space = False


class DocxWriter:
	def __init__(self, prepared, image_loader=None, page_size="A4", landscape=False, margins_mm=(15, 15, 15, 15), page_mm=None):
		self.p = prepared
		self.styles = prepared.styles
		self.load_image = image_loader or (lambda src: None)
		self.page_mm = page_mm or PAGE_SIZES_MM.get(page_size, PAGE_SIZES_MM["A4"])
		self.landscape = landscape
		self.margins_mm = margins_mm  # top, right, bottom, left
		self.pending_break = False
		self.body_has_content = False
		self._bulleted = set()

	# ------------------------------------------------------------------ public
	def render(self):
		doc = Document()
		self.doc = doc
		section = doc.sections[0]
		w, h = self.page_mm
		if self.landscape:
			w, h = max(w, h), min(w, h)
			section.orientation = WD_ORIENT.LANDSCAPE
		section.page_width, section.page_height = Mm(w), Mm(h)
		top, right, bottom, left = self.margins_mm
		section.top_margin, section.right_margin = Mm(top), Mm(right)
		section.bottom_margin, section.left_margin = Mm(bottom), Mm(left)
		section.header_distance = section.footer_distance = Mm(min(top, bottom, 8))
		content_width = (w - left - right) * 72 / 25.4

		root_style = self.styles.computed(self.p.root)
		normal = doc.styles["Normal"]
		normal.font.size = Pt(round(root_style.get("font-size", 10) * 2) / 2)
		normal.font.name = first_font_family(root_style) or "Arial"
		normal.paragraph_format.space_before = Pt(0)
		normal.paragraph_format.space_after = Pt(0)
		normal.paragraph_format.line_spacing = 1.0

		if self.p.header is not None:
			header = section.header
			header.is_linked_to_previous = False
			self._walk(self.p.header, _Flow(header, content_width, reuse=header.paragraphs[0]), self.p.header)
		if self.p.footer is not None:
			footer = section.footer
			footer.is_linked_to_previous = False
			self._walk(self.p.footer, _Flow(footer, content_width, reuse=footer.paragraphs[0]), self.p.footer)

		self._walk(self.p.root, _Flow(doc, content_width, in_body=True), self.p.root)
		if not self.body_has_content:
			doc.add_paragraph("")

		_fix_element_order(doc.element.body)
		_fix_element_order(section.header._element)
		_fix_element_order(section.footer._element)
		out = BytesIO()
		doc.save(out)
		return out.getvalue()

	# ------------------------------------------------------------------ walking
	def _walk(self, el, flow, block_el):
		for child in el.children:
			if hs.is_text(child):
				self._text(flow, str(child), el, block_el)
				continue
			if not isinstance(child, Tag) or hs.is_hidden(child, self.styles) or hs.is_header_footer(child):
				continue
			name = child.name
			if name == "br":
				self._ensure_para(flow, block_el).add_run().add_break()
				flow.pending_space = False
				continue
			if name == "img":
				self._image(flow, child, block_el)
				continue
			field = hs.page_field(child)
			if field:
				self._field(self._ensure_para(flow, block_el), field, self.styles.computed(child))
				continue
			if name == "table" or hs.display_of(child, self.styles) == "table":
				self._end_para(flow)
				self._break_before(child, flow)
				self._table(child, flow)
				self._break_after(child, flow)
				continue
			if name == "hr":
				self._end_para(flow)
				self._rule(flow, child)
				continue
			if hs.is_layout_row(child, self.styles):
				self._end_para(flow)
				self._break_before(child, flow)
				self._layout_row(child, flow)
				self._break_after(child, flow)
				continue
			if hs.is_block(child, self.styles):
				self._end_para(flow)
				self._break_before(child, flow)
				self._walk(child, flow, child)
				self._end_para(flow)
				self._break_after(child, flow)
				continue
			self._walk(child, flow, block_el)  # inline

	def _break_before(self, el, flow):
		if flow.in_body and hs.page_break_before(el, self.styles):
			self.pending_break = True

	def _break_after(self, el, flow):
		if flow.in_body and hs.page_break_after(el, self.styles):
			self.pending_break = True

	def _take_break(self, flow):
		"""Consume a pending page break for the next body-level block (never a trailing one)."""
		if not flow.in_body or not self.pending_break:
			return False
		self.pending_break = False
		return self.body_has_content

	# ------------------------------------------------------------------ paragraphs
	def _new_para(self, flow, block_el):
		if flow.reuse is not None:
			para, flow.reuse = flow.reuse, None
		else:
			para = flow.container.add_paragraph()
		fmt = para.paragraph_format
		if self._take_break(flow):
			fmt.page_break_before = True
		if flow.in_body:
			self.body_has_content = True
		align = hs.text_align(self.styles, block_el)
		if align in ALIGN:
			para.alignment = ALIGN[align]
		in_cell = isinstance(flow.container, _Cell)
		if block_el.name in ("h1", "h2", "h3", "h4", "h5", "h6"):
			fmt.space_before = Pt(0 if in_cell else 4)
			fmt.space_after = Pt(2 if in_cell else 4)
			fmt.keep_with_next = True
		elif block_el.name == "p" and not in_cell:
			fmt.space_after = Pt(4)
		li = block_el if block_el.name == "li" else block_el.find_parent("li")
		if li is not None and id(li) not in self._bulleted:
			self._bulleted.add(id(li))
			self._bullet(para, li)
		return para

	def _bullet(self, para, li):
		level = len([p for p in li.find_parents(["ul", "ol"])])
		fmt = para.paragraph_format
		fmt.left_indent = Pt(14 * level + 4)
		fmt.first_line_indent = Pt(-12)
		parent = li.find_parent(["ul", "ol"])
		if parent is not None and parent.name == "ol":
			siblings = [c for c in parent.children if isinstance(c, Tag) and c.name == "li"]
			try:
				start = int(parent.get("start", 1))
			except ValueError:
				start = 1
			marker = f"{start + siblings.index(li)}." if li in siblings else "•"
		else:
			marker = "•"
		para.add_run(marker + "\t")

	def _ensure_para(self, flow, block_el):
		if flow.para is None:
			flow.para = self._new_para(flow, block_el)
			flow.pending_space = False
		return flow.para

	def _end_para(self, flow):
		flow.para = None
		flow.pending_space = False

	def _rule(self, flow, hr):
		para = self._new_para(flow, hr)
		p_pr = para._p.get_or_add_pPr()
		bdr = OxmlElement("w:pBdr")
		bottom = OxmlElement("w:bottom")
		bottom.set(qn("w:val"), "single")
		bottom.set(qn("w:sz"), "6")
		bottom.set(qn("w:space"), "1")
		bottom.set(qn("w:color"), parse_color(self.styles.computed(hr).get("border-top-color")) or "999999")
		bdr.append(bottom)
		p_pr.append(bdr)

	# ------------------------------------------------------------------ text
	def _text(self, flow, raw, style_el, block_el):
		comp = self.styles.computed(style_el)
		ws = (comp.get("white-space") or "normal").lower()
		if ws in ("pre", "pre-wrap", "break-spaces", "pre-line"):
			lines = raw.split("\n")
			for i, line in enumerate(lines):
				if ws == "pre-line":
					line = hs.collapse_ws(line)
				para = self._ensure_para(flow, block_el)
				if i:
					para.add_run().add_break()
				if line:
					self._run(para, line, comp, style_el, block_el)
			return
		text = hs.collapse_ws(raw)
		if not text.strip():
			if text and flow.para is not None:
				flow.pending_space = True
			return
		if text[0] == " " and flow.para is not None:
			flow.pending_space = True
		trailing = text.endswith(" ")
		text = text.strip()
		para = self._ensure_para(flow, block_el)
		if flow.pending_space and para.runs:
			text = " " + text
		self._run(para, text, comp, style_el, block_el)
		flow.pending_space = trailing

	def _run(self, para, text, comp, style_el, block_el):
		transform = (comp.get("text-transform") or "").lower()
		run = para.add_run(text if transform == "uppercase" else apply_text_transform(text, comp))
		font = run.font
		if transform == "uppercase":
			font.all_caps = True
		if is_bold(comp):
			font.bold = True
		if (comp.get("font-style") or "").lower() in ("italic", "oblique"):
			font.italic = True
		deco = (comp.get("text-decoration") or "").lower()
		if "underline" in deco:
			font.underline = True
		if "line-through" in deco:
			font.strike = True
		size = comp.get("font-size")
		if size:
			font.size = Pt(max(1.0, round(size * 2) / 2))
		color = parse_color(comp.get("color"))
		if color and color != "000000":
			font.color.rgb = RGBColor.from_string(color)
		family = first_font_family(comp)
		if family:
			font.name = family
		position = self._vertical_position(style_el, block_el)
		if position == "super":
			font.superscript = True
		elif position == "sub":
			font.subscript = True
		bg = parse_color(self.styles.computed(style_el).get("background-color")) if style_el is not block_el else None
		if bg:
			_shade(run._r.get_or_add_rPr(), bg)
		return run

	def _vertical_position(self, el, block_el):
		node = el
		while isinstance(node, Tag) and node is not block_el:
			va = (self.styles.computed(node).get("vertical-align") or "").lower()
			if va in ("super", "sub"):
				return va
			node = node.parent
		return None

	def _field(self, para, instr, comp):
		fld = OxmlElement("w:fldSimple")
		fld.set(qn("w:instr"), f" {instr} ")
		r = OxmlElement("w:r")
		r_pr = OxmlElement("w:rPr")
		size = comp.get("font-size")
		if size:
			sz = OxmlElement("w:sz")
			sz.set(qn("w:val"), str(int(round(size * 2))))
			r_pr.append(sz)
		r.append(r_pr)
		t = OxmlElement("w:t")
		t.text = "1"
		r.append(t)
		fld.append(r)
		para._p.append(fld)

	# ------------------------------------------------------------------ images
	def _image(self, flow, img, block_el):
		loaded = self.load_image(img.get("src"))
		if loaded is None:
			alt = (img.get("alt") or "").strip()
			if alt:
				self._text(flow, alt, img.parent if isinstance(img.parent, Tag) else block_el, block_el)
			return
		width, height = display_size_pt(img, loaded, self.styles, flow.width - 2)
		para = self._ensure_para(flow, block_el)
		try:
			para.add_run().add_picture(BytesIO(loaded.data), width=Pt(width), height=Pt(height))
		except Exception:
			pass

	# ------------------------------------------------------------------ tables
	def _add_table(self, flow, rows, cols, width_pt):
		container = flow.container
		if isinstance(container, _Cell) or container is self.doc:
			table = container.add_table(rows, cols)
		else:  # header / footer
			table = container.add_table(rows, cols, Pt(width_pt))
		if flow.in_body:
			self.body_has_content = True
		table.autofit = False  # writes <w:tblLayout w:type="fixed"/>
		tbl_pr = table._tbl.tblPr
		tbl_w = tbl_pr.find(qn("w:tblW"))
		if tbl_w is None:
			tbl_w = OxmlElement("w:tblW")
			tbl_pr.append(tbl_w)
		tbl_w.set(qn("w:type"), "dxa")
		tbl_w.set(qn("w:w"), str(int(width_pt * 20)))
		mar = OxmlElement("w:tblCellMar")
		for side, val in (("top", 0), ("left", CELL_PAD_PT), ("bottom", 0), ("right", CELL_PAD_PT)):
			node = OxmlElement(f"w:{side}")
			node.set(qn("w:w"), str(int(val * 20)))
			node.set(qn("w:type"), "dxa")
			mar.append(node)
		tbl_pr.append(mar)
		return table

	def _table(self, table_el, flow):
		grid = hs.build_grid(table_el, self.styles)
		if not grid.n_rows or not grid.n_cols:
			return
		took_break = self._take_break(flow)
		comp = self.styles.computed(table_el)
		width = resolve_width(comp.get("width"), flow.width) or flow.width
		width = min(width, flow.width)
		widths = hs.column_widths(grid, width, self.styles)
		table = self._add_table(flow, grid.n_rows, grid.n_cols, width)
		if (table_el.get("align") or "").lower() == "center" or (
			(comp.get("margin-left") or "").lower() == "auto" and (comp.get("margin-right") or "").lower() == "auto"
		):
			table.alignment = WD_TABLE_ALIGNMENT.CENTER
		for i, col in enumerate(table.columns):
			col.width = Pt(widths[i])
		for r in range(grid.header_rows):
			tr_pr = table.rows[r]._tr.get_or_add_trPr()
			tr_pr.append(OxmlElement("w:tblHeader"))
		self._row_heights(table, grid)

		for cell in grid.cells:
			docx_cell = table.cell(cell.row, cell.col)
			if cell.rowspan > 1 or cell.colspan > 1:
				docx_cell = docx_cell.merge(table.cell(cell.row + cell.rowspan - 1, cell.col + cell.colspan - 1))
			cell_width = sum(widths[cell.col : cell.col + cell.colspan])
			docx_cell.width = Pt(cell_width)
			docx_cell.vertical_alignment = VALIGN[hs.vertical_align(self.styles, cell)]
			borders = hs.cell_borders(self.styles, cell, grid)
			bg = hs.cell_background(self.styles, cell, grid)
			for rr in range(cell.row, cell.row + cell.rowspan):
				tc = table.cell(rr, cell.col)._tc
				sides = {
					side: b
					for side, b in borders.items()
					if side in ("left", "right")
					or (side == "top" and rr == cell.row)
					or (side == "bottom" and rr == cell.row + cell.rowspan - 1)
				}
				_cell_borders(tc, sides)
				if bg:
					_shade(tc.get_or_add_tcPr(), bg)
			inner = _Flow(docx_cell, cell_width - 2 * CELL_PAD_PT, reuse=docx_cell.paragraphs[0])
			self._walk(cell.el, inner, cell.el)

		if took_break:
			table.cell(0, 0).paragraphs[0].paragraph_format.page_break_before = True

	def _row_heights(self, table, grid):
		for r, tr in enumerate(grid.row_els):
			height = resolve_width(self.styles.computed(tr).get("height"), None) if not str(
				self.styles.computed(tr).get("height") or ""
			).endswith("%") else None
			for cell in grid.cells_in_row(r):
				h = self.styles.computed(cell.el).get("height")
				if h and not str(h).endswith("%") and cell.rowspan == 1:
					height = max(height or 0, resolve_width(h, None) or 0) or None
			if height:
				table.rows[r].height = Pt(height)

	def _layout_row(self, row_el, flow):
		for line in hs.layout_lines(row_el, self.styles):
			cols = [(el, span) for el, span in line]
			if len(cols) == 1 and cols[0][0] is not None:
				el = cols[0][0]
				self._walk(el, flow, el)
				self._end_para(flow)
				continue
			widths = hs.line_widths(cols, flow.width)
			total = sum(widths) or flow.width
			took_break = self._take_break(flow)
			table = self._add_table(flow, 1, len(cols), total)
			for i, col in enumerate(table.columns):
				col.width = Pt(widths[i])
			for i, (el, _span) in enumerate(cols):
				docx_cell = table.cell(0, i)
				docx_cell.width = Pt(widths[i])
				if el is None:
					continue
				bg = hs.background_of(self.styles, el)
				if bg:
					_shade(docx_cell._tc.get_or_add_tcPr(), bg)
				inner = _Flow(docx_cell, widths[i] - 2 * CELL_PAD_PT, reuse=docx_cell.paragraphs[0])
				self._walk(el, inner, el)
			if took_break:
				table.cell(0, 0).paragraphs[0].paragraph_format.page_break_before = True
			self._end_para(flow)


# ---------------------------------------------------------------------- xml helpers

def _shade(pr, color):
	shd = OxmlElement("w:shd")
	shd.set(qn("w:val"), "clear")
	shd.set(qn("w:color"), "auto")
	shd.set(qn("w:fill"), color)
	pr.append(shd)


# WordprocessingML is a strict xsd:sequence: children of these property elements
# must appear in schema order or Word reports the file as damaged. We append
# freely while building and sort once before saving.
_SCHEMA_ORDER = {
	"pPr": "pStyle keepNext keepLines pageBreakBefore framePr widowControl numPr suppressLineNumbers pBdr shd "
	"tabs suppressAutoHyphens kinsoku wordWrap overflowPunct topLinePunct autoSpaceDE autoSpaceDN bidi "
	"adjustRightInd snapToGrid spacing ind contextualSpacing mirrorIndents suppressOverlap jc textDirection "
	"textAlignment textboxTightWrap outlineLvl divId cnfStyle rPr sectPr pPrChange",
	"rPr": "rStyle rFonts b bCs i iCs caps smallCaps strike dstrike outline shadow emboss imprint noProof "
	"snapToGrid vanish webHidden color spacing w kern position sz szCs highlight u effect bdr shd fitText "
	"vertAlign rtl cs em lang eastAsianLayout specVanish oMath",
	"tcPr": "cnfStyle tcW gridSpan hMerge vMerge tcBorders shd noWrap tcMar textDirection tcFitText vAlign "
	"hideMark headers cellIns cellDel cellMerge tcPrChange",
	"tblPr": "tblStyle tblpPr tblOverlap bidiVisual tblStyleRowBandSize tblStyleColBandSize tblW jc "
	"tblCellSpacing tblInd tblBorders shd tblLayout tblCellMar tblLook tblCaption tblDescription tblPrChange",
}
_SCHEMA_INDEX = {
	qn(f"w:{parent}"): {qn(f"w:{child}"): i for i, child in enumerate(order.split())}
	for parent, order in _SCHEMA_ORDER.items()
}


def _fix_element_order(root):
	for parent_tag, index in _SCHEMA_INDEX.items():
		for pr in root.iter(parent_tag):
			children = list(pr)
			ordered = sorted(children, key=lambda c: index.get(c.tag, len(index)))
			if ordered != children:
				for child in children:
					pr.remove(child)
				for child in ordered:
					pr.append(child)


def _cell_borders(tc, sides):
	tc_pr = tc.get_or_add_tcPr()
	existing = tc_pr.find(qn("w:tcBorders"))
	if existing is not None:
		tc_pr.remove(existing)
	borders = OxmlElement("w:tcBorders")
	for side in ("top", "left", "bottom", "right"):
		node = OxmlElement(f"w:{side}")
		b = sides.get(side)
		if b:
			width, color, style = b
			node.set(qn("w:val"), BORDER_VAL.get(style, "single"))
			node.set(qn("w:sz"), str(max(2, min(96, int(round(width * 8))))))
			node.set(qn("w:space"), "0")
			node.set(qn("w:color"), color)
		else:
			node.set(qn("w:val"), "nil")
		borders.append(node)
	tc_pr.append(borders)
