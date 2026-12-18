# Copyright (c) 2026, Frontec and contributors
# For license information, please see license.txt

"""Sales Order Management Summary: custom-field resolution by label, pending
item totals and the customer's overdue / outstanding figures.

	bench --site <site> run-tests --module playground.playground.tests.test_sales_order_summary

No data is read - meta, documents and the Sales Invoice aggregate are mocked.
"""

import datetime
import unittest
from unittest.mock import patch

import frappe

from playground.playground import sales_order_summary as s

MOD = "playground.playground.sales_order_summary"


class FakeMeta:
	def __init__(self, fields):
		self.fields = [frappe._dict(f) for f in fields]

	def get_field(self, fieldname):
		return next((f for f in self.fields if f.fieldname == fieldname), None)


class FakeRow(frappe._dict):
	def precision(self, _field):
		return 2


SITE_FIELDS = [
	{"fieldname": "customer", "label": "Customer", "fieldtype": "Link"},
	{"fieldname": "custom_section_req", "label": "Requirements", "fieldtype": "Section Break"},
	{"fieldname": "custom_freight__type", "label": "Freight -Type", "fieldtype": "Select"},
	{"fieldname": "custom_freight__amount", "label": "Freight -Amount", "fieldtype": "Currency"},
	{"fieldname": "custom_insp", "label": "Inspection Reqd?", "fieldtype": "Check"},
	{"fieldname": "custom_gagtp_ref", "label": "GA / GTP Ref", "fieldtype": "Data"},
	{"fieldname": "reserve_stock", "label": "Reserve Stock", "fieldtype": "Check"},
	{"fieldname": "custom_special_instructions", "label": "Special Instructions", "fieldtype": "Small Text"},
]


class TestResolveField(unittest.TestCase):
	def setUp(self):
		self.meta = FakeMeta(SITE_FIELDS)

	def fieldname(self, key):
		df = s.resolve_field(self.meta, key)
		return df.fieldname if df else None

	def test_candidate_fieldnames_win(self):
		self.assertEqual(self.fieldname("freight_type"), "custom_freight__type")
		self.assertEqual(self.fieldname("freight_amount"), "custom_freight__amount")
		self.assertEqual(self.fieldname("special_instruction"), "custom_special_instructions")

	def test_label_fallback(self):
		self.assertEqual(self.fieldname("inspection_reqd"), "custom_insp")
		self.assertEqual(self.fieldname("ga_gtp_reference"), "custom_gagtp_ref")

	def test_reserve_stock_is_the_reservation_fallback(self):
		self.assertEqual(self.fieldname("reservation_reqd"), "reserve_stock")

	def test_freight_type_label_does_not_match_the_amount_field(self):
		meta = FakeMeta([{"fieldname": "custom_fa", "label": "Freight Amount", "fieldtype": "Currency"}])
		self.assertIsNone(s.resolve_field(meta, "freight_type"))
		self.assertEqual(s.resolve_field(meta, "freight_amount").fieldname, "custom_fa")

	def test_missing_field_is_none(self):
		self.assertIsNone(self.fieldname("target_date"))
		self.assertIsNone(self.fieldname("external_commission"))

	def test_layout_fields_never_match(self):
		meta = FakeMeta([{"fieldname": "custom_sb", "label": "Target Date", "fieldtype": "Section Break"}])
		self.assertIsNone(s.resolve_field(meta, "target_date"))


class TestPendingItems(unittest.TestCase):
	def test_pending_qty_amount_and_totals(self):
		doc = frappe._dict(
			items=[
				FakeRow(item_code="A", item_name="A", uom="Nos", qty=10, delivered_qty=4, rate=100),
				# Over-delivered: pending floors at 0, never negative.
				FakeRow(item_code="B", item_name="B", uom="Nos", qty=5, delivered_qty=6, rate=50),
			]
		)
		items, total_qty, total_amount = s.pending_items(doc)
		self.assertEqual([i["pending_qty"] for i in items], [6, 0])
		self.assertEqual([i["pending_amount"] for i in items], [600, 0])
		self.assertEqual((total_qty, total_amount), (6, 600))


class TestCustomerCredit(unittest.TestCase):
	@patch(f"{MOD}.frappe.has_permission", return_value=False)
	def test_hidden_without_invoice_permission(self, _perm):
		self.assertEqual(s.customer_credit("CUST", "CO"), {"credit_visible": False})

	@patch(f"{MOD}.nowdate", return_value="2026-11-06")
	@patch(f"{MOD}.frappe.db")
	@patch(f"{MOD}.frappe.has_permission", return_value=True)
	def test_overdue_figures(self, _perm, db, _now):
		db.sql.return_value = [
			frappe._dict(outstanding=1500, overdue=900, overdue_count=2, oldest_due=datetime.date(2026, 10, 7))
		]
		db.get_value.return_value = 5000
		out = s.customer_credit("CUST", "CO")
		self.assertEqual(out["overdue_amount"], 900)
		self.assertEqual(out["overdue_count"], 2)
		self.assertEqual(out["oldest_overdue_days"], 30)
		self.assertEqual(out["total_outstanding"], 1500)
		self.assertEqual(out["credit_limit"], 5000)

	@patch(f"{MOD}.nowdate", return_value="2026-11-06")
	@patch(f"{MOD}.frappe.db")
	@patch(f"{MOD}.frappe.has_permission", return_value=True)
	def test_nothing_overdue(self, _perm, db, _now):
		db.sql.return_value = [frappe._dict(outstanding=0, overdue=0, overdue_count=None, oldest_due=None)]
		db.get_value.return_value = None
		out = s.customer_credit("CUST", "CO")
		self.assertEqual((out["overdue_amount"], out["overdue_count"], out["oldest_overdue_days"]), (0, 0, 0))
		self.assertEqual(out["credit_limit"], 0)
