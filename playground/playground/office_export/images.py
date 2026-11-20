# Copyright (c) 2026, Frontec and contributors
# For license information, please see license.txt

"""
Images for the exported files.

`make_loader()` returns a callable that resolves an <img src> to bytes the same
way the PDF would see it, but safely: data: URIs, this site's /files/ and
/assets/, and /private/files/ only when the user may read that File. External
URLs are never fetched (no server-side requests to arbitrary hosts).

`normalize()` (pure Pillow) converts anything Word/Excel cannot embed (WebP,
ICO, ...) to PNG and reports the pixel size.
"""

import base64
import os
from dataclasses import dataclass
from io import BytesIO
from urllib.parse import unquote, urlparse

MAX_IMAGE_BYTES = 15 * 1024 * 1024
EMBEDDABLE = {"PNG", "JPEG", "GIF", "BMP", "TIFF"}


@dataclass
class LoadedImage:
	data: bytes
	width_px: int
	height_px: int


def decode_data_uri(src):
	try:
		header, payload = src.split(",", 1)
	except ValueError:
		return None
	try:
		if ";base64" in header.lower():
			return base64.b64decode(payload)
		return unquote(payload).encode("latin-1")
	except Exception:
		return None


def normalize(data):
	"""bytes -> LoadedImage (PNG/JPEG/GIF/BMP/TIFF), or None if not a raster image."""
	if not data:
		return None
	try:
		from PIL import Image

		with Image.open(BytesIO(data)) as img:
			img.load()
			width, height = img.size
			if img.format in EMBEDDABLE and not (img.format == "GIF" and getattr(img, "n_frames", 1) > 1):
				return LoadedImage(data, width, height)
			out = BytesIO()
			converted = img.convert("RGBA") if img.mode not in ("RGB", "RGBA", "L", "LA") else img
			converted.save(out, format="PNG")
			return LoadedImage(out.getvalue(), width, height)
	except Exception:
		return None


def make_loader():
	import frappe

	site_hosts = set()
	try:
		site_hosts.add(urlparse(frappe.utils.get_url()).netloc.lower())
	except Exception:
		pass
	request = getattr(frappe.local, "request", None)
	if request is not None and getattr(request, "host", None):
		site_hosts.add(request.host.lower())

	def _read(base, relative):
		base = os.path.realpath(base)
		path = os.path.realpath(os.path.join(base, relative))
		if not path.startswith(base + os.sep) or not os.path.isfile(path):
			return None
		if os.path.getsize(path) > MAX_IMAGE_BYTES:
			return None
		with open(path, "rb") as f:
			return f.read()

	def _private(url_path):
		name = frappe.db.get_value("File", {"file_url": url_path}, "name")
		if not name:
			return None
		file_doc = frappe.get_doc("File", name)
		if not frappe.has_permission("File", "read", doc=file_doc):
			return None
		return _read(frappe.get_site_path("private", "files"), url_path[len("/private/files/") :])

	def load(src):
		if not src:
			return None
		src = src.strip()
		try:
			if src.lower().startswith("data:"):
				return normalize(decode_data_uri(src))
			parsed = urlparse(src)
			if parsed.scheme in ("http", "https"):
				if parsed.netloc.lower() not in site_hosts:
					return None  # never fetch external URLs
			elif parsed.scheme:
				return None
			path = unquote(parsed.path)
			if path.startswith("/files/"):
				data = _read(frappe.get_site_path("public", "files"), path[len("/files/") :])
			elif path.startswith("/private/files/"):
				data = _private(path)
			elif path.startswith("/assets/"):
				data = _read(os.path.join(frappe.local.sites_path, "assets"), path[len("/assets/") :])
			else:
				data = None
			return normalize(data)
		except Exception:
			frappe.log_error(frappe.get_traceback(), "Office export: image load failed")
			return None

	return load


def display_size_pt(img_el, loaded, styles, max_width_pt):
	"""(width_pt, height_pt) honouring width/height attrs and CSS, capped to the box."""
	from playground.playground.office_export.css import resolve_width

	comp = styles.computed(img_el)
	natural_w = loaded.width_px * 0.75
	natural_h = loaded.height_px * 0.75
	w = resolve_width(comp.get("width"), max_width_pt)
	h = resolve_width(comp.get("height"), None) if not str(comp.get("height") or "").endswith("%") else None
	if w and not h:
		h = natural_h * w / natural_w if natural_w else w
	elif h and not w:
		w = natural_w * h / natural_h if natural_h else h
	elif not w and not h:
		w, h = natural_w, natural_h
	max_w = resolve_width(comp.get("max-width"), max_width_pt)
	limit = min(max_width_pt, max_w) if max_w else max_width_pt
	if w > limit > 0:
		h = h * limit / w
		w = limit
	return max(w, 1.0), max(h, 1.0)
