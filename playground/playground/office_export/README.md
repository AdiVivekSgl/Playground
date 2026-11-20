# Print Format → Editable Word / Excel

Download any document as an editable **Word (.docx)** or **Excel (.xlsx)** file,
rendered from one of its existing **Print Formats**. Nothing to configure per
format or DocType: if it prints, it downloads.

## Using it

1. Open a document → **Print** (the print view).
2. Pick the print format, letterhead and language as you would for a PDF.
3. Click **Word** or **Excel** (next to **PDF**). The file downloads.

Permissions are the same as printing: anyone who can print the document can
download it.

## How it works

```
print view selection ──► frappe.get_print(...)   same HTML the PDF is made from
                         │                       (Jinja, fields, totals, letterhead)
                         ▼
                 html_source.prepare()   parse HTML + <style>, find header/footer
                         │
             ┌───────────┴───────────┐
             ▼                       ▼
      docx_writer (python-docx)  xlsx_writer (openpyxl)
```

| File | Responsibility |
| ---- | -------------- |
| `api.py` | Whitelisted `download` endpoint: permission check, render print HTML, page size/margins, stream file |
| `html_source.py` | Shared HTML model: hidden/block/row detection, table grid (rowspan/colspan), borders, number parsing |
| `css.py` | Small CSS engine: `<style>` parsing, selector matching, cascade, inheritance |
| `docx_writer.py` | HTML → Word |
| `xlsx_writer.py` | HTML → Excel |
| `images.py` | Safe image loading (data URIs, `/files`, permitted `/private/files`, `/assets`) |
| `public/js/print_office_export.js` | The **Word** / **Excel** buttons in the print view |

### What carries over

**Word**
- Text styling: bold, italic, underline, strike, colour, size, font, caps, super/subscript
- Paragraph alignment, headings, lists, horizontal rules
- Tables: merged cells (rowspan/colspan), per-cell borders and shading, vertical
  alignment, column widths, header rows that repeat on each page
- Bootstrap rows (`.row > .col-*`), flex and grid containers become borderless
  side-by-side tables (this is how Print Format Builder layouts render)
- Images: letterhead, logo, QR codes, signatures
- The letterhead header and footer (`#header-html` / `#footer-html`) go into the
  Word page header/footer; "Page X of Y" becomes live Word page-number fields
- Page breaks (multi-copy formats such as "3 Copies" keep one copy per page),
  page size, orientation and margins as the PDF uses them

**Excel** (one sheet, laid out top to bottom)
- Each table becomes cells, keeping merges, borders, fills, fonts and alignment
- Amounts such as `₹ 1,23,456.50`, `(150.00)`, `12.5%` become **numbers** with a
  matching format (Indian digit grouping kept), so you can re-sum them. Codes
  such as HSN, GSTIN, phone numbers and values with leading zeros stay text.
- Text outside tables becomes rows; centred or long text spans the used width
- Side-by-side columns stay side by side; images are placed where they appear
- Page breaks, A4/Letter, fit-to-width printing, "Page &P of &N" footer;
  gridlines hidden so it reads like the printout

### Limits

- It is a conversion, not a pixel copy. Absolute positioning, floats, CSS
  pseudo-classes (`:first-child`), attribute and sibling selectors, background
  images and SVG (e.g. inline SVG barcodes) are not reproduced.
- In Excel, a table that contains other tables (a layout table) is unrolled:
  its cells are laid out one after another rather than side by side.
- Images on other websites are not fetched (only this site's files).
- Raw printing formats cannot be exported.

## Installation

`python-docx` is the only new dependency (`openpyxl`, `beautifulsoup4` and
Pillow already ship with Frappe). On Frappe Cloud it installs from
`pyproject.toml` on deploy; on a self-hosted bench:

```bash
bench pip install python-docx
bench build --app playground
bench --site <your-site> clear-cache
```

## Server API

```python
from playground.playground.office_export import api

html = frappe.get_print("Sales Invoice", "SINV-0001", "My Format")
data = api.render(html, "docx")        # bytes, e.g. to attach to an email
```

HTTP: `/api/method/playground.playground.office_export.api.download?doctype=…&name=…&file_type=docx|xlsx&format=…&letterhead=…&no_letterhead=0|1&language=…`

## Tests

The converters are pure Python and run without a site:

```bash
python -m unittest discover -s playground/playground/office_export/tests -t .
```
