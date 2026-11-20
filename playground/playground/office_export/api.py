# Copyright (c) 2026, Frontec and contributors
# For license information, please see license.txt

"""
Download any document as an editable Word (.docx) or Excel (.xlsx) file, rendered
from one of its existing Print Formats.

The HTML is produced exactly like the PDF download (`frappe.get_print` with the
same print format, letterhead, language and print settings), so the format's
Jinja logic, fields and totals carry over; only the final step differs — the
HTML is converted to an Office file instead of a PDF.

Called from the "Word" / "Excel" buttons in the print view
(playground/public/js/print_office_export.js), or directly:

    /api/method/playground.playground.office_export.api.download
        ?doctype=Sales Invoice&name=SINV-0001&file_type=docx&format=My Format
"""

import re

import frappe
from frappe import _
from frappe.translate import print_language
from frappe.utils import cint, flt
from frappe.www.printview import validate_print_permission

from playground.playground.office_export.docx_writer import PAGE_SIZES_MM, DocxWriter
from playground.playground.office_export.html_source import prepare
from playground.playground.office_export.images import make_loader
from playground.playground.office_export.xlsx_writer import XlsxWriter

FILE_TYPES = ("docx", "xlsx")
DEFAULT_MARGIN_MM = 15.0


@frappe.whitelist()
def download(
	doctype,
	name,
	file_type="docx",
	format=None,
	no_letterhead=0,
	letterhead=None,
	language=None,
	settings=None,
):
	"""Stream the document as .docx / .xlsx. `settings` is read by the print view
	renderer from the request (same as the PDF endpoint)."""
	file_type = (file_type or "docx").lower()
	if file_type not in FILE_TYPES:
		frappe.throw(_("Unsupported file type {0}. Use docx or xlsx.").format(file_type))

	doc = frappe.get_doc(doctype, name)
	validate_print_permission(doc)

	# Pass "Standard" through as chosen: None would fall back to the DocType's default format.
	print_format = format or None
	pf = None
	if print_format and print_format != "Standard" and frappe.db.exists("Print Format", print_format):
		pf = frappe.get_cached_doc("Print Format", print_format)
	if pf and cint(pf.get("raw_printing")):
		frappe.throw(_("Raw printing formats cannot be exported to Word or Excel."))

	no_letterhead = cint(no_letterhead)
	if letterhead in ("No Letterhead", _("No Letterhead")):  # the print view's "none" choice
		letterhead, no_letterhead = None, 1
	elif not letterhead:
		letterhead = None

	with print_language(language):
		html = frappe.get_print(
			doctype,
			name,
			print_format,
			doc=doc,
			no_letterhead=no_letterhead,
			letterhead=letterhead,
		)

	content = render(html, file_type, pf=pf, title=name)
	frappe.local.response.filename = f"{_safe_filename(name)}.{file_type}"
	frappe.local.response.filecontent = content
	frappe.local.response.type = "binary"


def render(html, file_type, pf=None, title=None, image_loader=None):
	"""Print HTML -> file bytes. Reusable from server code (e.g. email attachments)."""
	prepared = prepare(html)
	options = page_options(pf, prepared.pdf_options)
	loader = image_loader or make_loader()
	if file_type == "docx":
		return DocxWriter(prepared, image_loader=loader, **options).render()
	options.pop("page_mm", None)
	return XlsxWriter(prepared, image_loader=loader, sheet_title=title or "Sheet1", **options).render()


def page_options(pf=None, pdf_options=None):
	"""Page size / orientation / margins as the PDF would use them."""
	pdf_options = pdf_options or {}
	settings = frappe.get_cached_doc("Print Settings")
	page_size = settings.get("pdf_page_size") or "A4"
	page_mm = None
	if page_size == "Custom":
		width, height = flt(settings.get("pdf_page_width")), flt(settings.get("pdf_page_height"))
		page_mm = (width, height) if width and height else None
		page_size = "A4"
	page_size = pdf_options.get("page-size") or page_size
	if page_mm is None:
		page_mm = PAGE_SIZES_MM.get(page_size, PAGE_SIZES_MM["A4"])

	margins = []
	for side in ("top", "right", "bottom", "left"):
		value = _mm(pdf_options.get(f"margin-{side}"))
		if value is None and pf is not None:
			value = flt(pf.get(f"margin_{side}")) or None
		margins.append(value if value is not None else DEFAULT_MARGIN_MM)

	return {
		"page_size": page_size,
		"page_mm": page_mm,
		"landscape": (pdf_options.get("orientation") or "").lower() == "landscape",
		"margins_mm": tuple(margins),
	}


def _mm(value):
	if not value:
		return None
	m = re.match(r"^\s*(\d*\.?\d+)\s*(mm|cm|in|px|pt)?\s*$", str(value).lower())
	if not m:
		return None
	n, unit = float(m.group(1)), m.group(2) or "mm"
	return {"mm": n, "cm": n * 10, "in": n * 25.4, "px": n * 25.4 / 96, "pt": n * 25.4 / 72}[unit]


def _safe_filename(name):
	return re.sub(r'[\\/:*?"<>|\s]+', "-", str(name)).strip("-") or "document"
