# Copyright (c) 2026, Frontec and contributors
# For license information, please see license.txt

"""
A small CSS engine for print-format HTML.

It parses the <style> blocks a print format ships (Print Style, the format's own
CSS, Frappe's inline print settings CSS), matches the selectors print formats
actually use (tag, .class, #id, compound, descendant and child combinators) and
resolves a per-element computed style with inheritance.

It is deliberately not a browser: pseudo-classes, attribute selectors and
sibling combinators are ignored, and only the properties the Word/Excel writers
need are interpreted. No Frappe imports, so it is unit-testable on its own.
"""

import re

SIDES = ("top", "right", "bottom", "left")

INHERITED = {
	"color",
	"font-family",
	"font-size",
	"font-style",
	"font-weight",
	"text-align",
	"text-decoration",
	"text-transform",
	"visibility",
	"white-space",
}

# Browser defaults plus the Bootstrap / Frappe print classes print formats lean
# on. Frappe links print.bundle.css (not inlined), so its essentials live here.
UA_STYLESHEET = """
b, strong, th { font-weight: bold; }
i, em, cite, var, dfn { font-style: italic; }
u, ins { text-decoration: underline; }
s, strike, del { text-decoration: line-through; }
a { color: #1a5fb4; }
center { text-align: center; }
h1 { font-size: 2em; font-weight: bold; }
h2 { font-size: 1.5em; font-weight: bold; }
h3 { font-size: 1.17em; font-weight: bold; }
h4 { font-size: 1em; font-weight: bold; }
h5 { font-size: 0.83em; font-weight: bold; }
h6 { font-size: 0.67em; font-weight: bold; }
small, .small { font-size: 0.85em; }
sup { vertical-align: super; font-size: 0.8em; }
sub { vertical-align: sub; font-size: 0.8em; }
pre, code { font-family: Consolas, monospace; }
pre { white-space: pre; }
td, th { vertical-align: middle; }
.table td, .table th { vertical-align: top; border-top: 1px solid #d1d8dd; }
.table-bordered td, .table-bordered th { border: 1px solid #d1d8dd; }
.text-right, .text-end { text-align: right; }
.text-left, .text-start { text-align: left; }
.text-center { text-align: center; }
.text-justify { text-align: justify; }
.bold, .font-weight-bold, .fw-bold, .strong { font-weight: bold; }
.text-muted { color: #6c757d; }
.text-uppercase { text-transform: uppercase; }
.text-capitalize { text-transform: capitalize; }
.print-hide, .hidden-pdf, .hidden, .d-none, .no-print { display: none; }
.page-break { page-break-after: always; }
"""

NAMED_COLORS = {
	"black": "000000",
	"white": "FFFFFF",
	"red": "FF0000",
	"green": "008000",
	"blue": "0000FF",
	"gray": "808080",
	"grey": "808080",
	"silver": "C0C0C0",
	"maroon": "800000",
	"navy": "000080",
	"yellow": "FFFF00",
	"orange": "FFA500",
	"purple": "800080",
	"teal": "008080",
	"lime": "00FF00",
	"aqua": "00FFFF",
	"fuchsia": "FF00FF",
	"olive": "808000",
	"darkgray": "A9A9A9",
	"darkgrey": "A9A9A9",
	"lightgray": "D3D3D3",
	"lightgrey": "D3D3D3",
	"whitesmoke": "F5F5F5",
	"gainsboro": "DCDCDC",
	"darkblue": "00008B",
	"darkred": "8B0000",
	"darkgreen": "006400",
	"brown": "A52A2A",
}

BORDER_STYLES = {"none", "hidden", "solid", "dashed", "dotted", "double", "groove", "ridge", "inset", "outset"}
BORDER_WIDTH_KEYWORDS = {"thin": 0.75, "medium": 2.25, "thick": 3.75}
FONT_SIZE_KEYWORDS = {
	"xx-small": 7.0,
	"x-small": 7.5,
	"small": 10.0,
	"medium": 12.0,
	"large": 13.5,
	"x-large": 18.0,
	"xx-large": 24.0,
}
# <font size="1..7">
FONT_TAG_SIZES = {1: 7.5, 2: 10.0, 3: 12.0, 4: 13.5, 5: 18.0, 6: 24.0, 7: 36.0}

DEFAULT_FONT_PT = 10.0

_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
_COMPOUND_RE = re.compile(r"^([a-zA-Z][\w-]*)?((?:[.#][\w-]+)*)$")
_LENGTH_RE = re.compile(r"^(-?\d*\.?\d+)\s*(px|pt|em|rem|%|mm|cm|in|pc|ex|ch|vw|vh)?$")


# ---------------------------------------------------------------------------
# value helpers
# ---------------------------------------------------------------------------

def split_tokens(value):
	"""Split a CSS value on whitespace, keeping `rgb(1, 2, 3)` style groups whole."""
	tokens, buf, depth = [], [], 0
	for ch in value or "":
		if ch == "(":
			depth += 1
		elif ch == ")":
			depth = max(0, depth - 1)
		if ch.isspace() and depth == 0:
			if buf:
				tokens.append("".join(buf))
				buf = []
			continue
		buf.append(ch)
	if buf:
		tokens.append("".join(buf))
	return tokens


def parse_color(value):
	"""CSS colour -> 'RRGGBB', or None for transparent / unknown."""
	if not value:
		return None
	v = value.strip().lower()
	if v in NAMED_COLORS:
		return NAMED_COLORS[v]
	if v.startswith("#"):
		h = v[1:]
		if len(h) in (3, 4):
			h = "".join(c * 2 for c in h[:3])
		elif len(h) in (6, 8):
			h = h[:6]
		else:
			return None
		if re.fullmatch(r"[0-9a-f]{6}", h):
			return h.upper()
		return None
	m = re.match(r"rgba?\(([^)]*)\)", v)
	if m:
		parts = [p.strip() for p in re.split(r"[,\s/]+", m.group(1)) if p.strip()]
		if len(parts) < 3:
			return None
		if len(parts) >= 4:
			try:
				alpha = float(parts[3].rstrip("%")) / (100 if parts[3].endswith("%") else 1)
			except ValueError:
				alpha = 1
			if alpha == 0:
				return None
		try:
			rgb = [
				round(float(p.rstrip("%")) * 2.55) if p.endswith("%") else round(float(p))
				for p in parts[:3]
			]
		except ValueError:
			return None
		return "".join(f"{max(0, min(255, c)):02X}" for c in rgb)
	return None


def length_to_pt(value, font_pt=DEFAULT_FONT_PT, percent_of=None):
	"""CSS length -> points. Percentages need `percent_of` (in pt). None if unknown."""
	if value is None:
		return None
	v = str(value).strip().lower()
	if not v or v in ("auto", "none", "inherit", "initial", "normal"):
		return None
	if v in BORDER_WIDTH_KEYWORDS:
		return BORDER_WIDTH_KEYWORDS[v]
	m = _LENGTH_RE.match(v)
	if not m:
		return None
	n = float(m.group(1))
	unit = m.group(2) or "px"
	if unit == "px":
		return n * 0.75
	if unit == "pt":
		return n
	if unit in ("em", "rem"):
		return n * font_pt
	if unit in ("ex", "ch"):
		return n * font_pt * 0.5
	if unit == "%":
		return n * percent_of / 100 if percent_of is not None else None
	if unit == "mm":
		return n * 72 / 25.4
	if unit == "cm":
		return n * 72 / 2.54
	if unit == "in":
		return n * 72
	if unit == "pc":
		return n * 12
	return None


def parse_width(value):
	"""Width / height -> ('pct', n) | ('pt', n) | None. Bare numbers are px (HTML attrs)."""
	if value is None:
		return None
	v = str(value).strip().lower()
	if v.endswith("%"):
		try:
			return ("pct", float(v[:-1]))
		except ValueError:
			return None
	pt = length_to_pt(v)
	if pt is None or pt <= 0:
		return None
	return ("pt", pt)


def resolve_width(value, reference_pt):
	w = parse_width(value)
	if not w:
		return None
	kind, n = w
	return reference_pt * n / 100 if kind == "pct" else n


def is_bold(style):
	w = (style.get("font-weight") or "").strip().lower()
	if w in ("bold", "bolder"):
		return True
	try:
		return int(w) >= 600
	except ValueError:
		return False


def first_font_family(style):
	generic = {"serif", "sans-serif", "monospace", "cursive", "fantasy", "system-ui", "inherit", "initial"}
	for fam in (style.get("font-family") or "").split(","):
		fam = fam.strip().strip("'\"")
		if fam and fam.lower() not in generic and not fam.startswith("-") and not fam.lower().startswith("var("):
			return fam
	return None


def apply_text_transform(text, style):
	t = (style.get("text-transform") or "").lower()
	if t == "uppercase":
		return text.upper()
	if t == "lowercase":
		return text.lower()
	if t == "capitalize":
		return re.sub(r"(^|\s)(\S)", lambda m: m.group(1) + m.group(2).upper(), text)
	return text


# ---------------------------------------------------------------------------
# parsing
# ---------------------------------------------------------------------------

def parse_declarations(body):
	"""'a: b; c: d !important' -> {prop: (value, important)} with shorthands expanded."""
	out = {}
	parts, buf, depth, quote = [], [], 0, None
	for ch in body or "":
		if quote:
			buf.append(ch)
			if ch == quote:
				quote = None
			continue
		if ch in "'\"":
			quote = ch
		elif ch == "(":
			depth += 1
		elif ch == ")":
			depth = max(0, depth - 1)
		elif ch == ";" and depth == 0:
			parts.append("".join(buf))
			buf = []
			continue
		buf.append(ch)
	parts.append("".join(buf))

	for part in parts:
		if ":" not in part:
			continue
		prop, value = part.split(":", 1)
		prop = prop.strip().lower()
		value = value.strip()
		important = False
		if value.lower().endswith("!important"):
			important = True
			value = value[: -len("!important")].strip()
		if not prop or not value:
			continue
		for p, v in expand_shorthand(prop, value):
			out[p] = (v, important)
	return out


def _four(values):
	"""CSS 1-4 value box shorthand -> (top, right, bottom, left)."""
	if not values:
		return None
	if len(values) == 1:
		return values * 4
	if len(values) == 2:
		return [values[0], values[1], values[0], values[1]]
	if len(values) == 3:
		return [values[0], values[1], values[2], values[1]]
	return values[:4]


def _border_parts(value):
	width = style = color = None
	for tok in split_tokens(value):
		low = tok.lower()
		if low in BORDER_STYLES:
			style = low
		elif low in BORDER_WIDTH_KEYWORDS or _LENGTH_RE.match(low):
			width = low
		elif parse_color(low) or low in ("transparent", "currentcolor"):
			color = low
	if value.strip().lower() in ("0", "none"):
		style = "none"
	# Per CSS, an omitted border-style means `none`.
	return width or "medium", style or "none", color


def expand_shorthand(prop, value):
	low = value.lower()
	if prop == "background":
		for tok in split_tokens(value):
			if parse_color(tok) or tok.lower() == "transparent":
				return [("background-color", tok)]
		if low in ("none", "transparent"):
			return [("background-color", "transparent")]
		return []
	if prop in ("border", "border-top", "border-right", "border-bottom", "border-left"):
		sides = SIDES if prop == "border" else (prop.split("-", 1)[1],)
		width, style, color = _border_parts(value)
		out = []
		for side in sides:
			out.append((f"border-{side}-width", width))
			out.append((f"border-{side}-style", style))
			out.append((f"border-{side}-color", color or "currentcolor"))
		return out
	if prop in ("border-width", "border-style", "border-color"):
		kind = prop.split("-", 1)[1]
		vals = _four(split_tokens(value))
		return [(f"border-{side}-{kind}", v.lower() if kind == "style" else v) for side, v in zip(SIDES, vals)] if vals else []
	if prop == "text-decoration-line":
		return [("text-decoration", value)]
	if prop in ("break-before", "break-after"):
		which = prop.split("-", 1)[1]
		if low in ("page", "always", "left", "right", "recto", "verso"):
			return [(f"page-break-{which}", "always")]
		return []
	if prop == "font":
		out = []
		for tok in split_tokens(value):
			t = tok.lower()
			if t in ("bold", "bolder") or (t.isdigit() and len(t) == 3):
				out.append(("font-weight", t))
			elif t == "italic":
				out.append(("font-style", "italic"))
			elif "/" in t and _LENGTH_RE.match(t.split("/")[0]):
				out.append(("font-size", t.split("/")[0]))
			elif _LENGTH_RE.match(t) and t != "0":
				out.append(("font-size", t))
		return out
	return [(prop, value)]


def parse_stylesheet(text, origin=2, start_order=0):
	"""Return a list of Rule objects (origin: 0 = UA, 2 = author)."""
	rules = []
	_parse_block(_COMMENT_RE.sub("", text or ""), rules, origin, [start_order])
	return rules


def _parse_block(text, rules, origin, counter):
	i, n = 0, len(text)
	while i < n:
		brace = text.find("{", i)
		if brace == -1:
			break
		prelude = text[i:brace]
		if ";" in prelude:  # drop statements like @import / @charset
			prelude = prelude.rsplit(";", 1)[1]
		prelude = prelude.strip()
		depth, j = 1, brace + 1
		while j < n and depth:
			if text[j] == "{":
				depth += 1
			elif text[j] == "}":
				depth -= 1
			j += 1
		body = text[brace + 1 : j - 1]
		i = j
		if prelude.startswith("@"):
			low = prelude.lower()
			if low.startswith("@media"):
				query = low[len("@media") :]
				if "print" in query or ("screen" not in query and "width" not in query):
					_parse_block(body, rules, origin, counter)
			continue
		decls = parse_declarations(body)
		if not decls:
			continue
		for sel in prelude.split(","):
			compiled = compile_selector(sel.strip())
			if compiled:
				counter[0] += 1
				rules.append(Rule(compiled, origin, counter[0], decls))


class Rule:
	__slots__ = ("parts", "origin", "order", "decls", "specificity")

	def __init__(self, parts, origin, order, decls):
		self.parts = parts
		self.origin = origin
		self.order = order
		self.decls = decls
		ids = sum(1 for _, (_, id_, _) in parts if id_)
		classes = sum(len(c) for _, (_, _, c) in parts)
		tags = sum(1 for _, (t, _, _) in parts if t)
		self.specificity = (ids, classes, tags)

	@property
	def key(self):
		"""Index key for the rightmost compound: ('id', x) | ('class', x) | ('tag', x)."""
		tag, id_, classes = self.parts[-1][1]
		if id_:
			return ("id", id_)
		if classes:
			return ("class", classes[0])
		return ("tag", tag)


def compile_selector(selector):
	"""'div.a > .b td' -> [(None, ('div', None, ['a'])), ('>', (None, None, ['b'])), (' ', ('td', None, []))]."""
	if not selector or any(ch in selector for ch in ":[*+~"):
		return None
	tokens = selector.replace(">", " > ").split()
	parts, comb = [], " "
	for tok in tokens:
		if tok == ">":
			comb = ">"
			continue
		m = _COMPOUND_RE.match(tok)
		if not m or (not m.group(1) and not m.group(2)):
			return None
		tag = (m.group(1) or "").lower() or None
		id_ = None
		classes = []
		for piece in re.findall(r"[.#][\w-]+", m.group(2) or ""):
			if piece[0] == "#":
				id_ = piece[1:]
			else:
				classes.append(piece[1:])
		parts.append((comb if parts else None, (tag, id_, classes)))
		comb = " "
	return parts or None


# ---------------------------------------------------------------------------
# resolution
# ---------------------------------------------------------------------------

def _is_tag(node):
	return getattr(node, "name", None) is not None and node.name != "[document]" and hasattr(node, "attrs")


def _compound_match(el, compound):
	tag, id_, classes = compound
	if tag and el.name != tag:
		return False
	if id_ and el.get("id") != id_:
		return False
	if classes:
		el_classes = el.get("class") or []
		if isinstance(el_classes, str):
			el_classes = el_classes.split()
		for c in classes:
			if c not in el_classes:
				return False
	return True


def _matches(el, parts, idx):
	if not _compound_match(el, parts[idx][1]):
		return False
	if idx == 0:
		return True
	comb = parts[idx][0]
	parent = el.parent
	if comb == ">":
		return _is_tag(parent) and _matches(parent, parts, idx - 1)
	while _is_tag(parent):
		if _matches(parent, parts, idx - 1):
			return True
		parent = parent.parent
	return False


class StyleResolver:
	"""Computed styles for a parsed document, cached per element."""

	def __init__(self, css_texts=(), base_font_pt=DEFAULT_FONT_PT):
		self.base_font_pt = base_font_pt
		rules = parse_stylesheet(UA_STYLESHEET, origin=0)
		for text in css_texts:
			rules.extend(parse_stylesheet(text, origin=2, start_order=len(rules) + 100000))
		self.index = {}
		for rule in rules:
			self.index.setdefault(rule.key, []).append(rule)
		self._computed = {}

	def _candidates(self, el):
		out = list(self.index.get(("tag", el.name), ()))
		out.extend(self.index.get(("tag", None), ()))
		classes = el.get("class") or []
		if isinstance(classes, str):
			classes = classes.split()
		for c in classes:
			out.extend(self.index.get(("class", c), ()))
		if el.get("id"):
			out.extend(self.index.get(("id", el.get("id")), ()))
		return out

	def specified(self, el):
		"""Cascade: UA < presentational hints < author rules < inline; !important wins."""
		entries = []
		for rule in self._candidates(el):
			if _matches(el, rule.parts, len(rule.parts) - 1):
				for prop, (value, important) in rule.decls.items():
					entries.append(((important, rule.origin, rule.specificity, rule.order), prop, value))
		for prop, value in presentational_hints(el).items():
			entries.append(((False, 1, (0, 0, 0), 0), prop, value))
		inline = el.get("style")
		if inline:
			for prop, (value, important) in parse_declarations(inline).items():
				entries.append(((important, 3, (1, 0, 0), 0), prop, value))
		entries.sort(key=lambda e: e[0])
		out = {}
		for _, prop, value in entries:
			out[prop] = value
		return out

	def computed(self, el):
		if not _is_tag(el):
			return {"font-size": self.base_font_pt}
		key = id(el)
		cached = self._computed.get(key)
		if cached is not None:
			return cached
		parent = self.computed(el.parent) if _is_tag(el.parent) else {"font-size": self.base_font_pt}
		own = self.specified(el)
		out = {p: v for p, v in parent.items() if p in INHERITED}
		parent_pt = parent.get("font-size", self.base_font_pt)
		for prop, value in own.items():
			if value.strip().lower() == "inherit":
				if prop in parent:
					out[prop] = parent[prop]
				continue
			if prop == "font-size":
				out[prop] = self._font_size(value, parent_pt)
			else:
				out[prop] = value
		out.setdefault("font-size", parent_pt)
		for side in SIDES:
			if out.get(f"border-{side}-color", "").lower() == "currentcolor":
				out[f"border-{side}-color"] = out.get("color", "#000000")
		self._computed[key] = out
		return out

	def _font_size(self, value, parent_pt):
		v = value.strip().lower()
		if v in FONT_SIZE_KEYWORDS:
			# keywords are relative to `medium` (12pt in browsers) -> scale to our base
			return FONT_SIZE_KEYWORDS[v] * self.base_font_pt / 12.0
		if v == "smaller":
			return parent_pt / 1.2
		if v == "larger":
			return parent_pt * 1.2
		if v.endswith("rem"):
			pt = length_to_pt(v, self.base_font_pt)
		else:
			pt = length_to_pt(v, parent_pt, percent_of=parent_pt)
		return pt if pt and pt > 0 else parent_pt


def presentational_hints(el):
	"""Legacy HTML attributes (align, bgcolor, border, width, <font>) as CSS."""
	hints = {}
	name = el.name
	align = (el.get("align") or "").lower()
	if align in ("left", "right", "center", "justify") and name != "table" and name != "img":
		hints["text-align"] = align
	if el.get("bgcolor"):
		hints["background-color"] = el.get("bgcolor")
	valign = (el.get("valign") or "").lower()
	if valign in ("top", "middle", "bottom", "baseline"):
		hints["vertical-align"] = valign
	for attr in ("width", "height"):
		if el.get(attr) and name in ("table", "td", "th", "col", "img", "tr"):
			hints[attr] = el.get(attr) if str(el.get(attr)).strip().endswith("%") else f"{el.get(attr)}px".replace("pxpx", "px")
	if name == "font":
		if el.get("color"):
			hints["color"] = el.get("color")
		if el.get("face"):
			hints["font-family"] = el.get("face")
		size = str(el.get("size") or "").strip()
		if size:
			try:
				n = int(size) if not size[0] in "+-" else 3 + int(size)
				hints["font-size"] = f"{FONT_TAG_SIZES[max(1, min(7, n))]}pt"
			except (ValueError, KeyError):
				pass
	if name in ("td", "th"):
		table = el.find_parent("table")
		if table is not None and _table_border_attr(table):
			for side in SIDES:
				hints[f"border-{side}-width"] = "1px"
				hints[f"border-{side}-style"] = "solid"
				hints[f"border-{side}-color"] = table.get("bordercolor") or "#000000"
	if name == "table" and _table_border_attr(el):
		for side in SIDES:
			hints[f"border-{side}-width"] = "1px"
			hints[f"border-{side}-style"] = "solid"
			hints[f"border-{side}-color"] = el.get("bordercolor") or "#000000"
	return hints


def _table_border_attr(table):
	value = table.get("border")
	if value is None:
		return False
	value = str(value).strip()
	if value == "":
		return True
	try:
		return float(value.replace("px", "")) > 0
	except ValueError:
		return False
