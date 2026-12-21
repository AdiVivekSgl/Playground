# Copyright (c) 2026, Frontec and contributors
# For license information, please see license.txt

"""
Purchase Price Matrix
=====================

Items down the side, Suppliers across the top. Each cell holds the **last price**
at which that item was bought from that supplier.

What "price" means
------------------
``base_net_rate / conversion_factor`` of the item line:

* **company currency** (``base_*``), so suppliers billing in USD / EUR / INR line up;
* **net rate**: after item and invoice-level discounts, **before taxes**;
* **per stock UOM**, so a supplier quoting per Box of 10 and one quoting per Nos
  are compared like for like.

The original transaction-currency rate and UOM are kept for the cell tooltip.

What "last" means
-----------------
For each (item, supplier) pair the latest line by document date, then posting
time, then creation, on submitted documents in the date range. One query finds
it with ``ROW_NUMBER() OVER (PARTITION BY item, supplier ...)``. The pivot to a
matrix is then done in Python.

Source document
---------------
``Based On`` chooses Purchase Invoice (default: the billed price), Purchase
Receipt or Purchase Order (the agreed price). Returns / debit notes are left out,
and so are zero-rate lines (free samples) unless the user asks for them.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

# Hard ceiling on supplier columns. Suppliers are ranked by how many distinct
# items they supplied, so the ones that matter most survive the cut.
MAX_SUPPLIERS = 150

SOURCES = {
	"Purchase Invoice": {
		"parent": "Purchase Invoice",
		"child": "Purchase Invoice Item",
		"date": "p.posting_date",
		"time": "p.posting_time",
		"is_return": True,
	},
	"Purchase Receipt": {
		"parent": "Purchase Receipt",
		"child": "Purchase Receipt Item",
		"date": "p.posting_date",
		"time": "p.posting_time",
		"is_return": True,
	},
	"Purchase Order": {
		"parent": "Purchase Order",
		"child": "Purchase Order Item",
		"date": "p.transaction_date",
		"time": None,
		"is_return": False,
	},
}


def execute(filters=None):
	return PurchasePriceMatrix(frappe._dict(filters or {})).run()


class PurchasePriceMatrix:
	def __init__(self, filters):
		self.filters = filters
		self.based_on = filters.get("based_on") or "Purchase Invoice"
		if self.based_on not in SOURCES:
			self.based_on = "Purchase Invoice"
		self.source = SOURCES[self.based_on]
		self.currency = (
			frappe.get_cached_value("Company", filters.company, "default_currency")
			if filters.get("company")
			else None
		)

	def run(self):
		if not self.filters.get("company"):
			frappe.msgprint(_("Please select a Company."), indicator="orange", alert=True)
			return self.base_columns(), []

		lines = self.get_last_prices()
		if not lines:
			return self.base_columns(), []

		suppliers = self.rank_suppliers(lines)
		rows = self.pivot(lines, suppliers)
		return self.build_columns(suppliers), rows

	# ------------------------------------------------------------------ #
	# Query: last line per (item, supplier)
	# ------------------------------------------------------------------ #

	def get_last_prices(self):
		f = self.filters
		src = self.source
		params = {"company": f.company}

		conditions = ["p.docstatus = 1", "p.company = %(company)s"]

		if f.get("from_date"):
			conditions.append(f"{src['date']} >= %(from_date)s")
			params["from_date"] = f.from_date
		if f.get("to_date"):
			conditions.append(f"{src['date']} <= %(to_date)s")
			params["to_date"] = f.to_date

		if src["is_return"]:
			conditions.append("p.is_return = 0")

		if cint(f.get("ignore_zero_rate", 1)):
			conditions.append("i.base_net_rate > 0")

		if f.get("item"):
			conditions.append("i.item_code = %(item)s")
			params["item"] = f.item
		if f.get("item_group"):
			# Include sub-groups of the chosen Item Group.
			lft, rgt = frappe.db.get_value("Item Group", f.item_group, ["lft", "rgt"]) or (0, 0)
			conditions.append(
				"i.item_group IN (SELECT name FROM `tabItem Group` WHERE lft >= %(ig_lft)s AND rgt <= %(ig_rgt)s)"
			)
			params["ig_lft"], params["ig_rgt"] = lft, rgt
		if f.get("supplier"):
			conditions.append("p.supplier = %(supplier)s")
			params["supplier"] = f.supplier
		if f.get("supplier_group"):
			conditions.append("sup.supplier_group = %(supplier_group)s")
			params["supplier_group"] = f.supplier_group

		order_by = [f"{src['date']} DESC"]
		if src["time"]:
			order_by.append(f"{src['time']} DESC")
		order_by += ["p.creation DESC", "i.idx DESC"]

		return frappe.db.sql(
			f"""
			SELECT * FROM (
				SELECT
					i.item_code,
					COALESCE(it.item_name, i.item_name) AS item_name,
					COALESCE(it.stock_uom, i.stock_uom) AS stock_uom,
					p.supplier,
					COALESCE(sup.supplier_name, p.supplier_name, p.supplier) AS supplier_name,
					p.name AS doc_name,
					{src['date']} AS doc_date,
					i.qty,
					i.uom,
					i.net_rate AS txn_rate,
					p.currency AS txn_currency,
					i.base_net_rate / COALESCE(NULLIF(i.conversion_factor, 0), 1) AS price,
					ROW_NUMBER() OVER (
						PARTITION BY i.item_code, p.supplier
						ORDER BY {", ".join(order_by)}
					) AS rn
				FROM `tab{src['parent']}` p
				INNER JOIN `tab{src['child']}` i ON i.parent = p.name AND i.parenttype = %(parenttype)s
				LEFT JOIN `tabSupplier` sup ON sup.name = p.supplier
				LEFT JOIN `tabItem` it ON it.name = i.item_code
				WHERE {" AND ".join(conditions)}
			) ranked
			WHERE ranked.rn = 1
			""",
			{**params, "parenttype": src["parent"]},
			as_dict=True,
		)

	# ------------------------------------------------------------------ #
	# Pivot
	# ------------------------------------------------------------------ #

	def rank_suppliers(self, lines):
		"""Supplier columns, most items supplied first, then by name."""
		stats = {}
		for d in lines:
			s = stats.setdefault(d.supplier, {"supplier": d.supplier, "name": d.supplier_name, "items": 0})
			s["items"] += 1
		ranked = sorted(stats.values(), key=lambda s: (-s["items"], (s["name"] or "").lower()))

		if len(ranked) > MAX_SUPPLIERS:
			frappe.msgprint(
				_("{0} suppliers match these filters; showing the {1} who supplied the most items. "
				  "Narrow the filters (Supplier Group, Item Group, dates) to see the rest.").format(
					len(ranked), MAX_SUPPLIERS
				),
				indicator="orange",
				alert=True,
			)
			ranked = ranked[:MAX_SUPPLIERS]
		return ranked

	def pivot(self, lines, suppliers):
		col_of = {s["supplier"]: f"s{idx}" for idx, s in enumerate(suppliers)}
		min_suppliers = cint(self.filters.get("min_suppliers")) or 1

		by_item = {}
		for d in lines:
			col = col_of.get(d.supplier)
			if not col:
				continue  # supplier cut by MAX_SUPPLIERS
			row = by_item.setdefault(
				d.item_code,
				{
					"item_code": d.item_code,
					"item_name": d.item_name,
					"stock_uom": d.stock_uom,
					"currency": self.currency,
					"_cells": {},
				},
			)
			row[col] = flt(d.price)
			# Per-cell detail for the tooltip and click-through.
			row["_cells"][col] = {
				"doc": d.doc_name,
				"date": str(d.doc_date) if d.doc_date else "",
				"qty": flt(d.qty),
				"uom": d.uom,
				"rate": flt(d.txn_rate),
				"currency": d.txn_currency,
			}

		rows = []
		for row in by_item.values():
			prices = [(row[c], c) for c in row["_cells"]]
			if len(prices) < min_suppliers:
				continue
			low, low_col = min(prices)
			high = max(p for p, _c in prices)
			row["supplier_count"] = len(prices)
			row["lowest_price"] = low
			row["lowest_supplier"] = next(s["name"] for s in suppliers if col_of[s["supplier"]] == low_col)
			row["highest_price"] = high
			row["spread_pct"] = ((high - low) / low * 100) if low and len(prices) > 1 else 0
			row["_low_col"] = low_col if len(prices) > 1 else None
			row["_high_col"] = None
			if len(prices) > 1 and high > low:
				row["_high_col"] = max(prices)[1]
			rows.append(row)

		rows.sort(key=lambda r: (r["item_code"] or "").lower())
		return rows

	# ------------------------------------------------------------------ #
	# Columns
	# ------------------------------------------------------------------ #

	def base_columns(self):
		return [
			{"label": _("Item Code"), "fieldname": "item_code", "fieldtype": "Link", "options": "Item", "width": 150},
			{"label": _("Item Name"), "fieldname": "item_name", "fieldtype": "Data", "width": 200},
			{"label": _("Stock UOM"), "fieldname": "stock_uom", "fieldtype": "Link", "options": "UOM", "width": 80},
		]

	def build_columns(self, suppliers):
		columns = self.base_columns()
		for idx, s in enumerate(suppliers):
			columns.append(
				{
					"label": s["name"] or s["supplier"],
					"fieldname": f"s{idx}",
					"fieldtype": "Currency",
					"options": "currency",
					"width": 120,
					"supplier": s["supplier"],
				}
			)
		columns += [
			{"label": _("Suppliers"), "fieldname": "supplier_count", "fieldtype": "Int", "width": 80},
			{"label": _("Lowest Price"), "fieldname": "lowest_price", "fieldtype": "Currency", "options": "currency", "width": 120},
			{"label": _("Lowest Supplier"), "fieldname": "lowest_supplier", "fieldtype": "Data", "width": 160},
			{"label": _("Highest Price"), "fieldname": "highest_price", "fieldtype": "Currency", "options": "currency", "width": 120},
			{"label": _("Spread %"), "fieldname": "spread_pct", "fieldtype": "Percent", "width": 90},
			{"label": _("Currency"), "fieldname": "currency", "fieldtype": "Link", "options": "Currency", "hidden": 1},
		]
		return columns
