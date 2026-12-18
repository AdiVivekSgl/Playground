# Copyright (c) 2026, Frontec and contributors
# For license information, please see license.txt

"""
Sales Order — Management Summary
================================

One-screen review of a Sales Order for management approval, opened from the
"Management Summary" button on the Sales Order form (playground/public/js/
sales_order.js). The whitelisted `get_summary` returns everything the dialog
renders in one round trip:

  * customer   -> customer, payment terms, freight, and the customer's credit
                  position: overdue amount (submitted Sales Invoices past their
                  due date with a balance), total outstanding, credit limit.
  * order      -> target date, inspection required, special instruction, GA/GTP
                  reference, reservation required.
  * items      -> item, pending qty (qty - delivered qty), rate, pending amount,
                  plus totals.
  * sales      -> sales team (salesperson, allocation %, incentives) and external
                  commissions (sales partner, commission rate / amount, and any
                  site-specific "External Commission" field).

The order-level fields (Freight, Target Date, Inspection Reqd, Special
Instruction, GA/GTP Reference, Reservation Reqd, External Commission) are custom
fields built on the live site, so their fieldnames are not fixed. Each is
RESOLVED at runtime from the Sales Order meta: first a list of candidate
fieldnames, then a case-insensitive match on the field's LABEL (see
`resolve_field`). A field that does not exist on the site is simply omitted from
the summary instead of erroring.
"""

import re

import frappe
from frappe import _
from frappe.utils import flt, getdate, nowdate

# Order-level fields shown on the summary: key -> (label shown, candidate
# fieldnames, label regex). Candidates are tried first (standard / known
# fieldnames), then the regex against each field's label.
SUMMARY_FIELDS = {
	"freight_type": (
		"Freight",
		["custom_freight_type", "custom_freight__type", "custom_freight"],
		r"^freight\b(?!.*amount)",
	),
	"freight_amount": (
		"Freight Amount",
		["custom_freight_amount", "custom_freight__amount"],
		r"^freight\W*amount",
	),
	"target_date": (
		"Target Date",
		["custom_target_date", "target_date"],
		r"^target\W*date",
	),
	"inspection_reqd": (
		"Inspection Reqd",
		["custom_inspection_reqd", "custom_inspection_required", "inspection_required"],
		r"^inspection\W*(reqd|req|required)",
	),
	"special_instruction": (
		"Special Instruction",
		["custom_special_instruction", "custom_special_instructions"],
		r"^spec(i|ia)l\W*instructions?",
	),
	"ga_gtp_reference": (
		"GA/GTP Reference",
		["custom_gagtp_reference", "custom_ga_gtp_reference", "custom_gtp_reference"],
		r"\bga\W*/?\W*gtp\b|\bgtp\b",
	),
	"reservation_reqd": (
		"Reservation Reqd",
		# ERPNext's own "Reserve Stock" check is the fallback when no custom field
		# exists - it is exactly "reserve stock against this order".
		["custom_reservation_reqd", "custom_reservation_required", "reserve_stock"],
		r"^reservation\W*(reqd|req|required)",
	),
	"external_commission": (
		"External Commission",
		["custom_external_commission", "custom_external_commissions"],
		r"^external\W*commissions?",
	),
}

# Field types that hold no value of their own.
NO_VALUE_TYPES = {"Section Break", "Column Break", "Tab Break", "HTML", "Button", "Heading", "Fold"}


@frappe.whitelist()
def get_summary(sales_order):
	"""Everything the Management Summary dialog needs for one Sales Order."""
	doc = frappe.get_doc("Sales Order", sales_order)
	doc.check_permission("read")
	meta = frappe.get_meta("Sales Order")

	fields = {key: field_value(doc, meta, key) for key in SUMMARY_FIELDS}
	company_currency = frappe.get_cached_value("Company", doc.company, "default_currency")

	items, total_pending_qty, total_pending_amount = pending_items(doc)

	return {
		"name": doc.name,
		"status": doc.status,
		"docstatus": doc.docstatus,
		"workflow_state": doc.get("workflow_state"),
		"transaction_date": doc.transaction_date,
		"delivery_date": doc.delivery_date,
		"currency": doc.currency,
		"company_currency": company_currency,
		"party_account_currency": doc.get("party_account_currency") or company_currency,
		"grand_total": doc.grand_total,
		"customer": {
			"customer": doc.customer,
			"customer_name": doc.customer_name,
			"payment_terms_template": doc.payment_terms_template,
			"payment_schedule": [
				{
					"payment_term": row.payment_term,
					"description": row.description,
					"due_date": row.due_date,
					"invoice_portion": row.invoice_portion,
					"payment_amount": row.payment_amount,
				}
				for row in doc.get("payment_schedule") or []
			],
			"freight_type": fields["freight_type"],
			"freight_amount": fields["freight_amount"],
			**customer_credit(doc.customer, doc.company),
		},
		"order": {
			key: fields[key]
			for key in (
				"target_date",
				"inspection_reqd",
				"special_instruction",
				"ga_gtp_reference",
				"reservation_reqd",
			)
		},
		"items": items,
		"totals": {
			"pending_qty": total_pending_qty,
			"pending_amount": total_pending_amount,
		},
		"sales_team": [
			{
				"sales_person": row.sales_person,
				"allocated_percentage": row.allocated_percentage,
				"allocated_amount": row.allocated_amount,
				"incentives": row.incentives,
			}
			for row in doc.get("sales_team") or []
		],
		"commission": {
			"sales_partner": doc.get("sales_partner"),
			"commission_rate": doc.get("commission_rate"),
			"total_commission": doc.get("total_commission"),
			"external_commission": fields["external_commission"],
		},
	}


def resolve_field(meta, key):
	"""The Sales Order DocField for summary `key`, or None if the site has none.

	Candidates first (exact fieldnames), then a case-insensitive regex on the
	label - authoritative however Frappe scrubbed the label into a fieldname."""
	_label, candidates, label_regex = SUMMARY_FIELDS[key]
	for fieldname in candidates:
		df = meta.get_field(fieldname)
		if df and df.fieldtype not in NO_VALUE_TYPES:
			return df
	pattern = re.compile(label_regex, re.IGNORECASE)
	for df in meta.fields:
		if df.fieldtype in NO_VALUE_TYPES or not df.label:
			continue
		if pattern.search(df.label.strip()):
			return df
	return None


def field_value(doc, meta, key):
	"""{label, fieldtype, value} for summary `key`, or None if the field is absent.

	A Table field (e.g. an External Commissions child table) comes back as a list
	of rows, each the child's in-list-view columns as [{label, fieldtype, value}]."""
	df = resolve_field(meta, key)
	if not df:
		return None
	out = {"label": _(df.label), "fieldtype": df.fieldtype, "options": df.options}
	if df.fieldtype in ("Table", "Table MultiSelect"):
		out["value"] = table_rows(doc.get(df.fieldname) or [], df.options)
	else:
		out["value"] = doc.get(df.fieldname)
	return out


def table_rows(rows, child_doctype):
	"""Child rows as lists of {label, fieldtype, value} for the in-list-view
	columns (all value columns when none is flagged in-list-view)."""
	child_meta = frappe.get_meta(child_doctype)
	value_fields = [df for df in child_meta.fields if df.fieldtype not in NO_VALUE_TYPES]
	columns = [df for df in value_fields if df.in_list_view] or value_fields
	return [
		[
			{"label": _(df.label), "fieldtype": df.fieldtype, "options": df.options, "value": row.get(df.fieldname)}
			for df in columns
		]
		for row in rows
	]


def pending_items(doc):
	"""Item lines with pending qty (qty - delivered qty, floored at 0) and pending
	amount (pending qty x rate) - the same figures as the form's virtual Pending
	columns - plus the order totals."""
	items = []
	total_qty = total_amount = 0.0
	for row in doc.get("items") or []:
		pending_qty = max(flt(row.qty) - flt(row.delivered_qty), 0.0)
		pending_amount = flt(pending_qty * flt(row.rate), row.precision("amount"))
		items.append(
			{
				"item_code": row.item_code,
				"item_name": row.item_name,
				"uom": row.uom,
				"qty": row.qty,
				"pending_qty": flt(pending_qty, row.precision("qty")),
				"rate": row.rate,
				"pending_amount": pending_amount,
			}
		)
		total_qty += pending_qty
		total_amount += pending_amount
	return items, total_qty, total_amount


def customer_credit(customer, company):
	"""Customer's credit position with `company`: overdue amount + invoice count +
	oldest days overdue (submitted Sales Invoices past due with a balance), total
	outstanding, and the credit limit. Amounts are Sales Invoice outstanding_amount,
	which ERPNext keeps in the party account currency (the order's
	party_account_currency - the company currency for domestic customers).

	Returns {"credit_visible": False} when the user cannot read Sales Invoices, so
	the dialog can say why the figures are missing instead of showing zero."""
	if not frappe.has_permission("Sales Invoice", "read"):
		return {"credit_visible": False}

	today = getdate(nowdate())
	row = frappe.db.sql(
		"""
		SELECT
			COALESCE(SUM(outstanding_amount), 0) AS outstanding,
			COALESCE(SUM(CASE WHEN due_date < %(today)s THEN outstanding_amount ELSE 0 END), 0) AS overdue,
			SUM(CASE WHEN due_date < %(today)s THEN 1 ELSE 0 END) AS overdue_count,
			MIN(CASE WHEN due_date < %(today)s THEN due_date END) AS oldest_due
		FROM `tabSales Invoice`
		WHERE docstatus = 1 AND customer = %(customer)s AND company = %(company)s
			AND outstanding_amount > 0
		""",
		{"customer": customer, "company": company, "today": today},
		as_dict=True,
	)[0]

	credit_limit = frappe.db.get_value(
		"Customer Credit Limit",
		{"parenttype": "Customer", "parent": customer, "company": company},
		"credit_limit",
	)
	oldest_due = row.oldest_due
	return {
		"credit_visible": True,
		"overdue_amount": flt(row.overdue),
		"overdue_count": int(row.overdue_count or 0),
		"oldest_overdue_days": (today - getdate(oldest_due)).days if oldest_due else 0,
		"total_outstanding": flt(row.outstanding),
		"credit_limit": flt(credit_limit),
	}
