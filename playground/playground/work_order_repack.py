# Copyright (c) 2026, Frontec and contributors
# For license information, please see license.txt

"""
Work Order — Reason for Deviation + Required Items changelog
=============================================================

Two custom fields on Work Order, alongside frontec's "Is Repack" checkbox
(`ft_is_repack`, which unlocks the Required Items table for editing):

* **Reason for Deviation** (`custom_reason_for_deviation`, Small Text) — shown and
  mandatory whenever Is Repack is checked. Enforced in the form
  (mandatory_depends_on) and again on the server in `validate`, so an API / import
  save cannot skip it.

* **Changelog** (`custom_required_items_changelog`, read-only Text) — every save
  that changes the Required Items table appends one entry: a timestamp, the user who
  saved, and one line per added / removed / changed row. It is diffed on the server
  against the version before the save, so it records what was actually stored
  (after ERPNext's own validate has run), whoever or whatever made the change.
  Newest entries are at the bottom. no_copy, so a duplicated Work Order starts with
  a clean log.

Only saves through the document (validate / update-after-submit) are logged.
ERPNext bumps transferred / consumed qty on the rows with direct db updates when
Stock Entries post — those are stock movements, not edits, and are not logged.

The fields are created idempotently in after_migrate (create_custom_fields upserts).
If frontec is not installed there is no `ft_is_repack`, so the reason is never
required; the changelog still works.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt, get_fullname, now_datetime

REPACK_FIELD = "ft_is_repack"  # owned by the frontec app
REASON_FIELD = "custom_reason_for_deviation"
CHANGELOG_FIELD = "custom_required_items_changelog"

# Required Items columns a user can edit, with the label used in the changelog.
TRACKED_FIELDS = (
	("item_code", "Item"),
	("required_qty", "Required Qty"),
	("source_warehouse", "Source Warehouse"),
	("include_item_in_manufacturing", "Include Item In Manufacturing"),
	("allow_alternative_item", "Allow Alternative Item"),
)
NUMERIC_FIELDS = {"required_qty"}
CHECK_FIELDS = {"include_item_in_manufacturing", "allow_alternative_item"}


# ── Setup ────────────────────────────────────────────────────────────────────


def setup_work_order_repack_fields():
	"""after_migrate hook — create/refresh the Work Order custom fields."""
	try:
		_create_fields()
	except Exception:
		# Never abort migrate (on Frappe Cloud a failed migrate rolls the DB back);
		# this re-runs on the next migrate.
		frappe.log_error(frappe.get_traceback(), "setup_work_order_repack_fields failed")


def _create_fields():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	repack = f"eval:doc.{REPACK_FIELD}"
	fields = [
		{
			"fieldname": REASON_FIELD,
			"label": "Reason for Deviation",
			"fieldtype": "Small Text",
			"insert_after": REPACK_FIELD,
			"depends_on": repack,
			"mandatory_depends_on": repack,
			"description": "Why this Work Order deviates from its BOM. Required when Is Repack is checked.",
		},
		{
			"fieldname": "custom_required_items_changelog_section",
			"label": "Required Items Changelog",
			"fieldtype": "Section Break",
			"insert_after": "required_items",
			"collapsible": 1,
		},
		{
			"fieldname": CHANGELOG_FIELD,
			"label": "Changelog",
			"fieldtype": "Text",
			"insert_after": "custom_required_items_changelog_section",
			"read_only": 1,
			"no_copy": 1,
			# Written by the server whenever the table is saved, also after submit.
			"allow_on_submit": 1,
			"description": "Every change made to the Required Items table, with who made it and when.",
		},
	]
	create_custom_fields({"Work Order": fields}, ignore_validate=True)


# ── doc_events ───────────────────────────────────────────────────────────────


def validate_work_order(doc, method=None):
	"""Work Order.validate — require the reason on repacks, log Required Items edits."""
	enforce_reason_for_deviation(doc)
	log_required_items_changes(doc)


def before_update_after_submit(doc, method=None):
	"""Work Order.before_update_after_submit — log edits made after submit."""
	log_required_items_changes(doc)


def enforce_reason_for_deviation(doc):
	if cint(doc.get(REPACK_FIELD)) and not (doc.get(REASON_FIELD) or "").strip():
		frappe.throw(
			_("Reason for Deviation is mandatory when Is Repack is checked."),
			frappe.MandatoryError,
			title=_("Missing Reason for Deviation"),
		)


def log_required_items_changes(doc):
	if doc.is_new():
		return  # the initial table is the BOM's, not an edit
	before = doc.get_doc_before_save()
	if not before:
		return

	lines = diff_required_items(before.get("required_items") or [], doc.get("required_items") or [])
	if not lines:
		return

	entry = format_entry(lines, frappe.session.user, now_datetime())
	existing = (doc.get(CHANGELOG_FIELD) or "").rstrip()
	doc.set(CHANGELOG_FIELD, f"{existing}\n\n{entry}" if existing else entry)


# ── Pure helpers (no DB) ─────────────────────────────────────────────────────


def diff_required_items(old_rows, new_rows):
	"""One human-readable line per added / removed / changed Required Items row.

	Rows are matched by their row id (`name`); a row whose id did not exist before
	the save is "added", one that is gone is "removed".
	"""
	old_by_name = {r.get("name"): r for r in old_rows if r.get("name")}
	seen = set()
	lines = []

	for row in new_rows:
		name = row.get("name")
		old = old_by_name.get(name)
		if old is None:
			lines.append(_("Added {0}").format(_describe(row)))
			continue
		seen.add(name)
		changes = [
			f"{label}: {_fmt(field, old.get(field))} → {_fmt(field, row.get(field))}"
			for field, label in TRACKED_FIELDS
			if not _same(field, old.get(field), row.get(field))
		]
		if changes:
			lines.append(
				_("Row {0} {1}: {2}").format(row.get("idx"), row.get("item_code") or old.get("item_code"), "; ".join(changes))
			)

	for name, old in old_by_name.items():
		if name not in seen:
			lines.append(_("Removed {0}").format(_describe(old)))

	return lines


def format_entry(lines, user, when):
	full_name = get_fullname(user)
	who = full_name if full_name == user else f"{full_name} ({user})"
	header = f"{when.strftime('%d-%m-%Y %H:%M')} · {who}"
	return "\n".join([header, *(f"  • {line}" for line in lines)])


def _describe(row):
	details = [f"Required Qty {_fmt('required_qty', row.get('required_qty'))}"]
	if row.get("source_warehouse"):
		details.append(f"Source Warehouse {row.get('source_warehouse')}")
	return f"{row.get('item_code')} ({', '.join(details)})"


def _same(field, a, b):
	if field in NUMERIC_FIELDS:
		return flt(a, 6) == flt(b, 6)
	if field in CHECK_FIELDS:
		return cint(a) == cint(b)
	return (a or "") == (b or "")


def _fmt(field, value):
	if field in NUMERIC_FIELDS:
		return f"{flt(value, 6):g}"
	if field in CHECK_FIELDS:
		return _("Yes") if cint(value) else _("No")
	return value or "—"
