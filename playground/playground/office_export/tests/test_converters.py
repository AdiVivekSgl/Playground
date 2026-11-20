# Copyright (c) 2026, Frontec and contributors
# For license information, please see license.txt

"""
Converter tests: print-format HTML -> .docx / .xlsx. Pure python (bs4,
python-docx, openpyxl, Pillow) — no site or Frappe needed:

    python -m unittest discover -s playground/playground/office_export/tests -t .
"""

import base64
import unittest
import zipfile
from io import BytesIO

from docx import Document
from openpyxl import load_workbook
from PIL import Image

from playground.playground.office_export import css, html_source
from playground.playground.office_export.docx_writer import DocxWriter
from playground.playground.office_export.images import LoadedImage, decode_data_uri, normalize
from playground.playground.office_export.xlsx_writer import XlsxWriter


def _png_data_uri(w=40, h=20, color=(200, 30, 30)):
	buf = BytesIO()
	Image.new("RGB", (w, h), color).save(buf, format="PNG")
	return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _loader(src):
	return normalize(decode_data_uri(src)) if src and src.startswith("data:") else None


# Shaped like Frappe's /printview output: print style in <style>, the body under
# .print-format, wkhtmltopdf header/footer blocks, Bootstrap rows, an items table.
SAMPLE = f"""<!DOCTYPE html>
<html><head><meta name="pdfkit-orientation" content="Landscape">
<link href="/assets/frappe/dist/css/print.bundle.css" rel="stylesheet">
<style>
.print-format {{ font-size: 9pt; font-family: "Inter", sans-serif; }}
.print-format .doc-title {{ font-size: 14pt; text-align: center; color: #1f4e79; }}
.items th {{ background-color: #eeeeee; }}
.items td.amount {{ text-align: right; }}
@media screen {{ .print-format .doc-title {{ color: red; }} }}
@media print {{ .print-only-red {{ color: #ff0000; }} }}
</style></head>
<body>
<div class="action-banner print-hide"><a>Print</a><a>Get PDF</a></div>
<div class="print-format-gutter"><div class="print-format">
<div class="page-break">
	<div id="header-html" class="hidden-pdf">
		<div class="letter-head"><img src="{_png_data_uri()}" style="width: 120px"> FRONTEC LETTERHEAD</div>
	</div>
	<div class="doc-title">TAX INVOICE</div>
	<div class="row section-break">
		<div class="col-xs-6 column-break"><b>Customer:</b> ACME Pvt Ltd<br>Bengaluru</div>
		<div class="col-xs-6 column-break text-right">Invoice No: <strong>SINV-0001</strong></div>
	</div>
	<table class="table table-bordered items">
		<thead><tr><th>Sr</th><th>Item</th><th>HSN</th><th>Qty</th><th>Amount</th></tr></thead>
		<tbody>
			<tr><td>1</td><td>Panel <i>Type A</i></td><td>85371000</td><td>10</td><td class="amount">₹ 1,23,456.50</td></tr>
			<tr><td rowspan="2">2</td><td colspan="2">Cable</td><td>5</td><td class="amount">2,500.00</td></tr>
			<tr><td colspan="2">Lugs</td><td>3</td><td class="amount">(150.00)</td></tr>
			<tr style="display:none"><td>hidden</td></tr>
		</tbody>
	</table>
	<p class="print-only-red">Terms &amp; Conditions apply.</p>
	<p class="hidden-pdf">browser only</p>
	<div id="footer-html" class="visible-pdf">
		<p class="text-center small page-number visible-pdf">Page <span class="page"></span> of <span class="topage"></span></p>
	</div>
</div>
<div class="page-break"><h3>Annexure</h3><ul><li>First point</li><li>Second point</li></ul></div>
</div></div></body></html>"""


class TestCss(unittest.TestCase):
	def test_descendant_and_child_selectors(self):
		prepared = html_source.prepare(
			'<style>.a .b { color: #00ff00 } .a > i { font-style: normal } p.x { text-align: right }</style>'
			'<div class="a"><span><em class="b">t</em></span><i id="i1">i</i><span><i id="i2">j</i></span><p class="x">p</p></div>'
		)
		s = prepared.styles
		self.assertEqual(css.parse_color(s.computed(prepared.root.find(class_="b"))["color"]), "00FF00")
		self.assertEqual(s.computed(prepared.root.find(id="i1"))["font-style"], "normal")
		self.assertEqual(s.computed(prepared.root.find(id="i2"))["font-style"], "italic")  # UA, not a child of .a
		self.assertEqual(s.computed(prepared.root.find("p"))["text-align"], "right")

	def test_cascade_inline_important_and_inheritance(self):
		prepared = html_source.prepare(
			'<style>#t { color: blue } .c { color: red !important; font-size: 12pt }</style>'
			'<div id="t" class="c" style="color: green; text-align: center"><span>x</span></div>'
		)
		span = prepared.root.find("span")
		comp = prepared.styles.computed(span)
		self.assertEqual(css.parse_color(comp["color"]), "FF0000")  # !important beats inline
		self.assertEqual(comp["text-align"], "center")  # inherited
		self.assertAlmostEqual(comp["font-size"], 12.0)

	def test_border_shorthand_without_style_is_none(self):
		decls = css.parse_declarations("border: 1px #000; border-bottom: 2px dashed red")
		self.assertEqual(decls["border-top-style"][0], "none")
		self.assertEqual(decls["border-bottom-style"][0], "dashed")

	def test_colors(self):
		self.assertEqual(css.parse_color("#abc"), "AABBCC")
		self.assertEqual(css.parse_color("rgb(255, 0, 10)"), "FF000A")
		self.assertIsNone(css.parse_color("rgba(0,0,0,0)"))
		self.assertIsNone(css.parse_color("transparent"))


class TestHtmlSource(unittest.TestCase):
	def test_numbers(self):
		n = html_source.parse_number("₹ 1,23,456.50")
		self.assertEqual(n.value, 123456.5)
		self.assertIn("₹", n.number_format)
		self.assertIn("[>=100000]", n.number_format)  # Indian grouping kept
		self.assertEqual(html_source.parse_number("(150.00)").value, -150.0)
		self.assertEqual(html_source.parse_number("12.5%").value, 0.125)
		self.assertEqual(html_source.parse_number("10").value, 10)
		self.assertIsNone(html_source.parse_number("85371000"))  # HSN stays text
		self.assertIsNone(html_source.parse_number("007"))
		self.assertIsNone(html_source.parse_number("29ABCDE1234F1Z5"))

	def test_grid_spans(self):
		prepared = html_source.prepare(SAMPLE)
		table = prepared.root.find("table")
		grid = html_source.build_grid(table, prepared.styles)
		self.assertEqual(grid.n_cols, 5)
		self.assertEqual(grid.n_rows, 4)  # hidden row dropped
		self.assertEqual(grid.header_rows, 1)
		lugs = [c for c in grid.cells if c.el.get_text() == "Lugs"][0]
		self.assertEqual((lugs.row, lugs.col, lugs.colspan), (3, 1, 2))

	def test_layout_lines(self):
		prepared = html_source.prepare(SAMPLE)
		row = prepared.root.find(class_="section-break")
		self.assertTrue(html_source.is_layout_row(row, prepared.styles))
		lines = html_source.layout_lines(row, prepared.styles)
		self.assertEqual(len(lines), 1)
		self.assertEqual([span for _, span in lines[0]], [6, 6])

	def test_header_footer_and_pdf_options(self):
		prepared = html_source.prepare(SAMPLE)
		self.assertIsNotNone(prepared.header)
		self.assertIsNotNone(prepared.footer)
		self.assertEqual(prepared.pdf_options["orientation"], "Landscape")


class TestDocx(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.data = DocxWriter(html_source.prepare(SAMPLE), image_loader=_loader, landscape=True).render()
		cls.doc = Document(BytesIO(cls.data))

	def test_body_text_and_hidden_content(self):
		text = "\n".join(p.text for p in self.doc.paragraphs)
		self.assertIn("TAX INVOICE", text)
		self.assertIn("Terms & Conditions apply.", text)
		self.assertNotIn("browser only", text)
		self.assertNotIn("Get PDF", text)
		self.assertNotIn("FRONTEC LETTERHEAD", text)  # went to the page header

	def test_header_footer(self):
		section = self.doc.sections[0]
		self.assertIn("FRONTEC LETTERHEAD", "".join(p.text for p in section.header.paragraphs))
		footer_xml = section.footer._element.xml
		self.assertIn("PAGE", footer_xml)
		self.assertIn("NUMPAGES", footer_xml)
		self.assertIn("graphicData", section.header._element.xml)  # the logo image

	def test_landscape(self):
		section = self.doc.sections[0]
		self.assertGreater(section.page_width, section.page_height)

	def test_items_table(self):
		items = [t for t in self.doc.tables if "Item" in t.rows[0].cells[1].text][0]
		self.assertEqual(len(items.rows), 4)
		self.assertEqual(len(items.columns), 5)
		self.assertEqual(items.cell(2, 1).text, "Cable")
		self.assertIs(items.cell(2, 1)._tc, items.cell(2, 2)._tc)  # colspan merged
		self.assertEqual(items.cell(3, 0).text, "2")  # rowspan merged
		xml = items._tbl.xml
		self.assertIn("w:tblHeader", xml)
		self.assertIn('w:fill="EEEEEE"', xml)
		self.assertIn("w:tcBorders", xml)
		amount = items.cell(1, 4).paragraphs[0]
		self.assertEqual(amount.alignment, 2)  # RIGHT

	def test_layout_row_is_side_by_side(self):
		layout = [t for t in self.doc.tables if "Customer" in t.rows[0].cells[0].text][0]
		self.assertEqual(len(layout.columns), 2)
		self.assertIn("SINV-0001", layout.cell(0, 1).text)
		runs = layout.cell(0, 0).paragraphs[0].runs
		self.assertTrue(runs[0].bold)

	def test_page_break_between_pages_only(self):
		breaks = [p for p in self.doc.paragraphs if p.paragraph_format.page_break_before]
		self.assertEqual([p.text for p in breaks], ["Annexure"])

	def test_list_and_title_style(self):
		texts = [p.text for p in self.doc.paragraphs]
		self.assertIn("•\tFirst point", texts)
		title = [p for p in self.doc.paragraphs if p.text == "TAX INVOICE"][0]
		self.assertEqual(title.alignment, 1)  # CENTER
		self.assertEqual(str(title.runs[0].font.color.rgb), "1F4E79")  # @media screen ignored
		terms = [p for p in self.doc.paragraphs if p.text.startswith("Terms")][0]
		self.assertEqual(str(terms.runs[0].font.color.rgb), "FF0000")  # @media print applied

	def test_valid_ooxml_order(self):
		# Word reports the file as damaged if property children are out of schema order.
		from lxml import etree

		from playground.playground.office_export.docx_writer import _SCHEMA_INDEX

		with zipfile.ZipFile(BytesIO(self.data)) as z:
			parts = [etree.fromstring(z.read(n)) for n in z.namelist() if n.startswith("word/") and n.endswith(".xml")]
		checked = 0
		for root in parts:
			for parent_tag, index in _SCHEMA_INDEX.items():
				for pr in root.iter(parent_tag):
					positions = [index.get(c.tag, len(index)) for c in pr]
					self.assertEqual(positions, sorted(positions), etree.tostring(pr)[:300])
					checked += 1
		self.assertGreater(checked, 20)


class TestXlsx(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		data = XlsxWriter(html_source.prepare(SAMPLE), image_loader=_loader, sheet_title="SINV/0001").render()
		cls.wb = load_workbook(BytesIO(data), rich_text=True)
		cls.ws = cls.wb.active

	def _find(self, text):
		for row in self.ws.iter_rows():
			for cell in row:
				if cell.value is not None and text in str(cell.value):
					return cell
		self.fail(f"{text!r} not found")

	def test_sheet_title_sanitised(self):
		self.assertEqual(self.ws.title, "SINV-0001")

	def test_numbers_and_text_codes(self):
		amount = self._find("123456.5")
		self.assertEqual(amount.value, 123456.5)
		self.assertIn("₹", amount.number_format)
		self.assertEqual(self._find("85371000").value, "85371000")
		qty = self.ws.cell(amount.row, amount.column - 1)
		self.assertEqual(qty.value, 10)
		neg = [c for row in self.ws.iter_rows() for c in row if c.value == -150.0]
		self.assertEqual(len(neg), 1)

	def test_merges_borders_fill(self):
		ranges = {str(r) for r in self.ws.merged_cells.ranges}
		cable = self._find("Cable")
		self.assertIn(f"{cable.coordinate}:{self.ws.cell(cable.row, cable.column + 1).coordinate}", ranges)
		header = self._find("Item")
		self.assertTrue(header.font.b)
		self.assertEqual(header.fill.fgColor.rgb[-6:], "EEEEEE")
		self.assertEqual(header.border.top.style, "thin")

	def test_paragraphs_and_layout(self):
		title = self._find("TAX INVOICE")
		self.assertEqual(title.alignment.horizontal, "center")
		customer = self._find("ACME")
		self.assertIn("Bengaluru", str(customer.value))
		invoice = self.ws.cell(customer.row, customer.column + 1)
		self.assertIn("SINV-0001", str(invoice.value))
		self._find("FRONTEC LETTERHEAD")
		self._find("First point")
		with self.assertRaises(AssertionError):
			self._find("browser only")

	def test_page_setup(self):
		self.assertEqual(len(self.ws.row_breaks.brk), 1)
		self.assertEqual(self.ws.oddFooter.center.text, "Page &P of &N")
		self.assertFalse(self.ws.sheet_view.showGridLines)
		self.assertEqual(len(self.ws._images), 1)


# What Frappe's standard template renders for Print Format Builder formats:
# a section with two columns, each holding label/value `.row.data-field` rows.
BUILDER = """<style>.print-format { font-size: 9pt; }</style><div class="print-format"><div class="page-break">
<div class="row section-break">
	<div class="col-xs-6 column-break">
		<div class="row data-field"><div class="col-xs-5"><label>Customer</label></div><div class="col-xs-7 value">ACME Pvt Ltd</div></div>
		<div class="row data-field"><div class="col-xs-5"><label>Date</label></div><div class="col-xs-7 value">20-11-2026</div></div>
	</div>
	<div class="col-xs-6 column-break">
		<div class="row data-field"><div class="col-xs-5"><label>Grand Total</label></div><div class="col-xs-7 value">₹ 9,999.00</div></div>
	</div>
</div></div></div>"""


class TestBuilderFormats(unittest.TestCase):
	def test_docx_nested_label_value_tables(self):
		doc = Document(BytesIO(DocxWriter(html_source.prepare(BUILDER)).render()))
		section = doc.tables[0]
		self.assertEqual(len(section.columns), 2)
		left = section.cell(0, 0)
		self.assertEqual(len(left.tables), 2)  # one 2-col table per label/value row
		self.assertEqual(left.tables[0].cell(0, 0).text, "Customer")
		self.assertEqual(left.tables[0].cell(0, 1).text, "ACME Pvt Ltd")

	def test_xlsx_label_value_lines_side_by_side(self):
		ws = load_workbook(BytesIO(XlsxWriter(html_source.prepare(BUILDER)).render())).active
		self.assertEqual(ws["A1"].value, "Customer ACME Pvt Ltd\nDate 20-11-2026")
		self.assertEqual(ws["B1"].value, "Grand Total ₹ 9,999.00")
		self.assertTrue(ws["A1"].alignment.wrap_text)


class TestImages(unittest.TestCase):
	def test_webp_converted_to_png(self):
		buf = BytesIO()
		Image.new("RGB", (8, 4)).save(buf, format="WEBP")
		loaded = normalize(buf.getvalue())
		self.assertIsInstance(loaded, LoadedImage)
		self.assertEqual((loaded.width_px, loaded.height_px), (8, 4))
		self.assertTrue(loaded.data.startswith(b"\x89PNG"))

	def test_not_an_image(self):
		self.assertIsNone(normalize(b"<svg></svg>"))


if __name__ == "__main__":
	unittest.main()
