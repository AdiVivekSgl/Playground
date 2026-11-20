# Copyright (c) 2026, Frontec and contributors
# For license information, please see license.txt

"""
Shared HTML model for the Word and Excel writers.

`prepare(html)` takes the exact HTML Frappe renders for a print (the same string
`frappe.get_print` hands to the PDF generator) and returns the print-format root,
a style resolver, the wkhtmltopdf header/footer blocks and any `pdfkit-*` page
options. The helpers below answer the layout questions both writers share:
is this element hidden / a block / a Bootstrap-style row, what is a table's cell
grid, which borders does a cell have, what number is this text.
"""

import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup, Comment, NavigableString, Tag
from bs4.element import CData, Declaration, Doctype, ProcessingInstruction

from playground.playground.office_export.css import (
	SIDES,
	StyleResolver,
	length_to_pt,
	parse_color,
	parse_width,
)

SKIP_TAGS = {
	"script",
	"style",
	"head",
	"title",
	"meta",
	"link",
	"noscript",
	"template",
	"svg",
	"input",
	"select",
	"textarea",
	"button",
	"iframe",
	"object",
	"embed",
	"canvas",
	"map",
	"colgroup",
	"col",
}

BLOCK_TAGS = {
	"address",
	"article",
	"aside",
	"blockquote",
	"caption",
	"center",
	"dd",
	"details",
	"div",
	"dl",
	"dt",
	"fieldset",
	"figcaption",
	"figure",
	"footer",
	"form",
	"h1",
	"h2",
	"h3",
	"h4",
	"h5",
	"h6",
	"header",
	"hr",
	"legend",
	"li",
	"main",
	"nav",
	"ol",
	"p",
	"pre",
	"section",
	"summary",
	"table",
	"ul",
}

HEADER_ID = "header-html"
FOOTER_ID = "footer-html"
# wkhtmltopdf page-number placeholders used by Frappe footers
PAGE_FIELD_CLASSES = {"page": "PAGE", "frompage": "PAGE", "topage": "NUMPAGES", "sitepages": "NUMPAGES"}

_WS_RE = re.compile(r"[ \t\n\r\f\v]+")
_COL_RE = re.compile(r"^col-(?:(xs|sm|md|lg|xl|xxl)-)?(\d{1,2}|auto)$")
_OFFSET_RE = re.compile(r"^col-(?:(xs|sm|md|lg|xl|xxl)-)?offset-(\d{1,2})$")
_NON_TEXT = (Comment, Declaration, Doctype, ProcessingInstruction)


@dataclass
class PreparedHtml:
	root: Tag
	styles: StyleResolver
	header: Tag | None = None
	footer: Tag | None = None
	pdf_options: dict = field(default_factory=dict)


def prepare(html):
	soup = BeautifulSoup(html or "", "html.parser")
	css = [s.get_text() for s in soup.find_all("style")]
	pdf_options = {}
	for meta in soup.find_all("meta"):
		name = (meta.get("name") or "").lower()
		if name.startswith("pdfkit-") and meta.get("content"):
			pdf_options[name[len("pdfkit-") :]] = meta.get("content")
	for comment in soup.find_all(string=lambda t: isinstance(t, Comment)):
		comment.extract()
	root = soup.select_one(".print-format") or soup.body or soup
	header = root.find(id=HEADER_ID)
	footer = root.find(id=FOOTER_ID)
	return PreparedHtml(
		root=root,
		styles=StyleResolver(css),
		header=header,
		footer=footer,
		pdf_options=pdf_options,
	)


# ---------------------------------------------------------------------------
# node classification
# ---------------------------------------------------------------------------

def is_text(node):
	if isinstance(node, CData):
		return True
	return isinstance(node, NavigableString) and not isinstance(node, _NON_TEXT)


def classes_of(el):
	c = el.get("class") or []
	return c.split() if isinstance(c, str) else list(c)


def is_hidden(el, styles):
	if el.name in SKIP_TAGS or el.has_attr("hidden"):
		return True
	comp = styles.computed(el)
	if (comp.get("display") or "").strip().lower() == "none":
		return True
	return (comp.get("visibility") or "").strip().lower() in ("hidden", "collapse")


def is_header_footer(el):
	return el.get("id") in (HEADER_ID, FOOTER_ID)


def display_of(el, styles):
	d = (styles.computed(el).get("display") or "").strip().lower()
	if d:
		return d
	if el.name == "li":
		return "list-item"
	if el.name == "table":
		return "table"
	return "block" if el.name in BLOCK_TAGS else "inline"


def is_block(el, styles):
	return display_of(el, styles) not in ("inline", "inline-block", "inline-flex", "contents")


def page_break_before(el, styles):
	return (styles.computed(el).get("page-break-before") or "").lower() in ("always", "page", "left", "right")


def page_break_after(el, styles):
	return (styles.computed(el).get("page-break-after") or "").lower() in ("always", "page", "left", "right")


def page_field(el):
	"""'PAGE' / 'NUMPAGES' for an empty wkhtmltopdf placeholder span, else None."""
	if el.name != "span" or el.get_text(strip=True):
		return None
	for c in classes_of(el):
		if c in PAGE_FIELD_CLASSES:
			return PAGE_FIELD_CLASSES[c]
	return None


def collapse_ws(text):
	return _WS_RE.sub(" ", text or "")


def element_children(el, styles):
	"""Visible element children (text nodes dropped)."""
	return [c for c in el.children if isinstance(c, Tag) and not is_hidden(c, styles)]


# ---------------------------------------------------------------------------
# Bootstrap rows / flex / grid -> side-by-side columns
# ---------------------------------------------------------------------------

def _col_span(el):
	"""12-based span from Bootstrap classes, as a ~800px PDF page would apply them."""
	spans = {}
	for c in classes_of(el):
		m = _COL_RE.match(c)
		if m:
			spans[m.group(1) or ""] = None if m.group(2) == "auto" else int(m.group(2))
	if not spans:
		return "none"
	for bp in ("sm", "xs", ""):
		if bp in spans:
			return spans[bp]
	return 12  # only md/lg+ given: stacks full width at PDF page width


def _col_offset(el):
	for c in classes_of(el):
		m = _OFFSET_RE.match(c)
		if m and (m.group(1) or "") in ("", "xs", "sm"):
			return int(m.group(2))
	return 0


def is_layout_row(el, styles):
	comp = styles.computed(el)
	display = (comp.get("display") or "").strip().lower()
	if display in ("flex", "inline-flex"):
		direction = (comp.get("flex-direction") or "row").strip().lower()
		return direction.startswith("row") and len(element_children(el, styles)) > 0
	if display in ("grid", "inline-grid"):
		return _grid_track_count(comp) > 1
	if "row" in classes_of(el):
		return any(_col_span(c) != "none" for c in element_children(el, styles))
	return False


def _grid_track_count(comp):
	cols = (comp.get("grid-template-columns") or "").strip()
	if not cols:
		return 1
	m = re.match(r"repeat\(\s*(\d+)\s*,", cols)
	if m:
		return int(m.group(1))
	depth, count, token = 0, 0, False
	for ch in cols:
		if ch == "(":
			depth += 1
		elif ch == ")":
			depth -= 1
		if ch.isspace() and depth == 0:
			if token:
				count += 1
			token = False
		else:
			token = True
	return count + (1 if token else 0)


def layout_lines(el, styles):
	"""Split a row/flex/grid container into lines of (child_or_None, span_or_None).

	`span` is out of 12; None means "share what is left equally". A None child is
	an empty spacer (a Bootstrap offset).
	"""
	comp = styles.computed(el)
	display = (comp.get("display") or "").strip().lower()
	children = element_children(el, styles)
	if display in ("grid", "inline-grid"):
		n = max(1, _grid_track_count(comp))
		return [[(c, 12 / n) for c in children[i : i + n]] for i in range(0, len(children), n)]

	items = []
	for child in children:
		span = _col_span(child)
		if span == "none":
			if display in ("flex", "inline-flex"):
				w = parse_width(styles.computed(child).get("width"))
				span = w[1] * 12 / 100 if w and w[0] == "pct" else None
			else:
				span = 12
		offset = _col_offset(child)
		if offset:
			items.append((None, offset))
		items.append((child, span))

	wrap = display not in ("flex", "inline-flex") or "wrap" in (comp.get("flex-wrap") or "")
	lines, line, total = [], [], 0.0
	for item in items:
		span = item[1] or 0
		if line and wrap and total + span > 12.001:
			lines.append(line)
			line, total = [], 0.0
		line.append(item)
		total += span
	if line:
		lines.append(line)
	return lines


def line_widths(line, total_pt):
	"""Column widths (pt) for one layout line."""
	known = sum(span for _, span in line if span)
	unknown = [i for i, (_, span) in enumerate(line) if not span]
	if not unknown:
		scale = 1.0 if known <= 12 else 12 / known
		return [total_pt * span * scale / 12 for _, span in line]
	rest = max(total_pt * (12 - min(known, 12)) / 12, 0)
	each = rest / len(unknown) if rest else total_pt / (len(line) or 1)
	return [total_pt * span / 12 if span else each for _, span in line]


# ---------------------------------------------------------------------------
# tables
# ---------------------------------------------------------------------------

@dataclass
class GridCell:
	el: Tag
	row_el: Tag
	row: int
	col: int
	rowspan: int = 1
	colspan: int = 1


@dataclass
class Grid:
	table: Tag
	cells: list  # GridCell origins, in row-major order
	row_els: list  # the <tr> of each grid row
	header_rows: int = 0
	n_cols: int = 0

	@property
	def n_rows(self):
		return len(self.row_els)

	def cells_in_row(self, r):
		return [c for c in self.cells if c.row == r]


def _int_attr(el, name, default=1):
	try:
		return max(0, int(str(el.get(name, default)).strip() or default))
	except ValueError:
		return default


def table_rows(table, styles):
	"""(<tr>, is_header) in visual order: thead, body rows, tfoot. Nested tables excluded."""
	head, body, foot = [], [], []
	for child in table.children:
		if not isinstance(child, Tag) or is_hidden(child, styles):
			continue
		if child.name == "tr":
			body.append(child)
		elif child.name in ("thead", "tbody", "tfoot"):
			target = head if child.name == "thead" else foot if child.name == "tfoot" else body
			target.extend(
				tr for tr in child.children if isinstance(tr, Tag) and tr.name == "tr" and not is_hidden(tr, styles)
			)
	return [(tr, True) for tr in head] + [(tr, False) for tr in body + foot]


def build_grid(table, styles):
	rows = table_rows(table, styles)
	occupied = {}
	cells, row_els = [], []
	header_rows = 0
	n_rows = len(rows)
	for r, (tr, is_header) in enumerate(rows):
		row_els.append(tr)
		if is_header and r == header_rows:
			header_rows += 1
		c = 0
		for td in tr.children:
			if not isinstance(td, Tag) or td.name not in ("td", "th") or is_hidden(td, styles):
				continue
			while occupied.get((r, c)):
				c += 1
			colspan = min(max(_int_attr(td, "colspan"), 1), 100)
			rowspan = _int_attr(td, "rowspan")
			rowspan = n_rows - r if rowspan == 0 else min(max(rowspan, 1), n_rows - r)
			cells.append(GridCell(td, tr, r, c, rowspan, colspan))
			for rr in range(r, r + rowspan):
				for cc in range(c, c + colspan):
					occupied[(rr, cc)] = True
			c += colspan
	n_cols = max((cc + 1 for (_, cc) in occupied), default=0)
	return Grid(table=table, cells=cells, row_els=row_els, header_rows=header_rows, n_cols=n_cols)


def text_weight(el):
	"""Rough content width of a cell, for proportional column sizing."""
	text = collapse_ws(el.get_text(" ")).strip()
	longest_word = max((len(w) for w in text.split()), default=0)
	return max(min(len(text), 40), longest_word, 2)


def column_widths(grid, total_pt, styles):
	n = grid.n_cols
	if not n:
		return []
	explicit = [None] * n
	weights = [2.0] * n
	cols = [c for c in grid.table.find_all("col") if c.find_parent("table") is grid.table]
	for i, col in enumerate(cols[:n]):
		w = parse_width(col.get("width") or styles.computed(col).get("width"))
		if w:
			explicit[i] = total_pt * w[1] / 100 if w[0] == "pct" else w[1]
	for cell in grid.cells:
		w = parse_width(styles.computed(cell.el).get("width"))
		if cell.colspan == 1:
			weights[cell.col] = max(weights[cell.col], text_weight(cell.el))
			if w and explicit[cell.col] is None:
				explicit[cell.col] = total_pt * w[1] / 100 if w[0] == "pct" else w[1]
	fixed = sum(w for w in explicit if w)
	free = [i for i in range(n) if explicit[i] is None]
	if fixed > total_pt or not free:
		scale = total_pt / fixed if fixed else 1.0
		widths = [(w or 0) * scale for w in explicit]
		if free:  # explicit widths overflow: squeeze them to leave the free columns a share
			share = total_pt * 0.25 / len(free)
			widths = [w * 0.75 for w in widths]
			for i in free:
				widths[i] = share
		return widths
	remaining = total_pt - fixed
	weight_sum = sum(weights[i] for i in free) or 1
	widths = list(explicit)
	for i in free:
		widths[i] = remaining * weights[i] / weight_sum
	return widths


def _side_border(comp, side):
	style = (comp.get(f"border-{side}-style") or "").strip().lower()
	if not style or style in ("none", "hidden"):
		return None
	width = length_to_pt(comp.get(f"border-{side}-width") or "medium")
	if width is None:
		width = 2.25
	if width <= 0:
		return None
	color = parse_color(comp.get(f"border-{side}-color")) or parse_color(comp.get("color")) or "000000"
	return (width, color, style)


def cell_borders(styles, cell, grid):
	"""{side: (width_pt, 'RRGGBB', style)} for a grid cell (cell, row and table edges)."""
	comp = styles.computed(cell.el)
	row_comp = styles.computed(cell.row_el)
	table_comp = styles.computed(grid.table)
	edges = {
		"top": cell.row == 0,
		"bottom": cell.row + cell.rowspan >= grid.n_rows,
		"left": cell.col == 0,
		"right": cell.col + cell.colspan >= grid.n_cols,
	}
	out = {}
	for side in SIDES:
		b = _side_border(comp, side)
		if b is None and side in ("top", "bottom"):
			b = _side_border(row_comp, side)
		if b is None and edges[side]:
			b = _side_border(table_comp, side)
		if b is not None:
			out[side] = b
	return out


def background_of(styles, *els):
	for el in els:
		if el is None:
			continue
		color = parse_color(styles.computed(el).get("background-color"))
		if color:
			return color
	return None


def cell_background(styles, cell, grid):
	parent = cell.row_el.parent if cell.row_el.parent is not grid.table else None
	return background_of(styles, cell.el, cell.row_el, parent, grid.table)


def vertical_align(styles, cell):
	for el in (cell.el, cell.row_el):
		va = (styles.computed(el).get("vertical-align") or "").strip().lower()
		if va in ("top", "middle", "bottom"):
			return va
		if va in ("baseline", "text-top"):
			return "top"
		if va == "text-bottom":
			return "bottom"
	return "middle"


def text_align(styles, el):
	a = (styles.computed(el).get("text-align") or "").strip().lower()
	return {"start": "left", "end": "right", "-webkit-center": "center"}.get(a, a) or None


# ---------------------------------------------------------------------------
# numbers (Excel)
# ---------------------------------------------------------------------------

_CURRENCY = ("₹", "$", "€", "£", "¥", "Rs.", "Rs", "INR", "USD", "EUR")
_NUMBER_RE = re.compile(r"^\d{1,3}(?:,\d{2,3})+(?:\.\d+)?$|^\d+(?:\.\d+)?$|^\.\d+$")
INDIAN_FORMAT = '[>=10000000]##\\,##\\,##\\,##0{d};[>=100000]##\\,##\\,##0{d};##,##0{d}'


@dataclass
class ParsedNumber:
	value: float
	number_format: str


def parse_number(text):
	"""'₹ 1,23,456.50' -> ParsedNumber; ids like HSN / GSTIN / phone stay text."""
	if not text:
		return None
	t = text.strip().replace(" ", " ")
	if not t or len(t) > 30:
		return None
	negative = False
	if t.startswith("(") and t.endswith(")"):
		negative, t = True, t[1:-1].strip()
	if t[:1] in "-−":
		negative, t = True, t[1:].strip()
	percent = t.endswith("%")
	if percent:
		t = t[:-1].strip()
	symbol = ""
	for cur in _CURRENCY:
		if t.startswith(cur):
			symbol, t = cur, t[len(cur) :].strip()
			break
		if t.endswith(cur):
			symbol, t = cur, t[: -len(cur)].strip()
			break
	if t[:1] in "-−" and not negative:
		negative, t = True, t[1:].strip()
	if not _NUMBER_RE.match(t):
		return None
	plain = "," not in t and "." not in t
	if plain and not (symbol or percent):
		# bare digit strings: quantities yes; long codes / leading zeros no
		if len(t) > 7 or (len(t) > 1 and t.startswith("0")):
			return None
	value = float(t.replace(",", ""))
	if negative:
		value = -value
	decimals = len(t.split(".", 1)[1]) if "." in t else 0
	dec = ("." + "0" * decimals) if decimals else ""
	if percent:
		return ParsedNumber(value / 100, f"0{dec}%")
	# Indian grouping (1,23,45,678): the groups between the first and last are 2 digits.
	groups = t.split(".")[0].split(",")
	indian = any(len(g) == 2 for g in groups[1:-1])
	fmt = INDIAN_FORMAT.format(d=dec) if indian else f"#,##0{dec}"
	if symbol:
		sym = symbol if symbol in ("₹", "$", "€", "£", "¥") else symbol + " "
		parts = []
		for part in fmt.split(";"):
			m = re.match(r"^(\[[^\]]+\])(.*)$", part)
			parts.append(f'{m.group(1)}"{sym}"{m.group(2)}' if m else f'"{sym}"{part}')
		fmt = ";".join(parts)
	return ParsedNumber(value, fmt)
