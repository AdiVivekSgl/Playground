# Copyright (c) 2026, Frontec and contributors
# For license information, please see license.txt

"""Work Order Reason for Deviation + Required Items changelog.

	bench --site <site> run-tests --module playground.playground.tests.test_work_order_repack

No data is read - Work Orders are plain dicts with a mocked before-save version.
"""

import unittest
from datetime import datetime
from unittest.mock import patch

import frappe

from playground.playground import work_order_repack as w

MOD = "playground.playground.work_order_repack"
WHEN = datetime(2026, 12, 18, 14, 32)


def row(name, idx, item_code, qty, wh="Stores - FT", **kw):
	fields = dict(
		name=name, idx=idx, item_code=item_code, required_qty=qty, source_warehouse=wh,
		include_item_in_manufacturing=1, allow_alternative_item=0,
	)
	fields.update(kw)
	return frappe._dict(fields)


class FakeWO(frappe._dict):
	def is_new(self):
		return self.get("_new", False)

	def get_doc_before_save(self):
		return self.get("_before")


class TestDiff(unittest.TestCase):
	def test_no_change(self):
		rows = [row("a", 1, "RM-1", 5)]
		self.assertEqual(w.diff_required_items(rows, [row("a", 1, "RM-1", 5.0)]), [])

	def test_changed_qty_and_warehouse(self):
		lines = w.diff_required_items(
			[row("a", 1, "RM-1", 5)], [row("a", 1, "RM-1", 6.5, wh="WIP - FT")]
		)
		self.assertEqual(
			lines, ["Row 1 RM-1: Required Qty: 5 → 6.5; Source Warehouse: Stores - FT → WIP - FT"]
		)

	def test_item_swapped_on_same_row(self):
		lines = w.diff_required_items([row("a", 2, "RM-1", 5)], [row("a", 2, "RM-9", 5)])
		self.assertEqual(lines, ["Row 2 RM-9: Item: RM-1 → RM-9"])

	def test_added_and_removed(self):
		lines = w.diff_required_items(
			[row("a", 1, "RM-1", 5), row("b", 2, "RM-2", 3)],
			[row("a", 1, "RM-1", 5), row("new-1", 2, "RM-3", 4, wh=None)],
		)
		self.assertEqual(
			lines,
			[
				"Added RM-3 (Required Qty 4)",
				"Removed RM-2 (Required Qty 3, Source Warehouse Stores - FT)",
			],
		)

	def test_check_field_toggle(self):
		lines = w.diff_required_items(
			[row("a", 1, "RM-1", 5)], [row("a", 1, "RM-1", 5, allow_alternative_item=1)]
		)
		self.assertEqual(lines, ["Row 1 RM-1: Allow Alternative Item: No → Yes"])


class TestFormatEntry(unittest.TestCase):
	@patch(f"{MOD}.get_fullname", return_value="Asha Rao")
	def test_user_name_and_id(self, _):
		entry = w.format_entry(["Added RM-3 (Required Qty 4)"], "asha@frontec.in", WHEN)
		self.assertEqual(entry, "18-12-2026 14:32 · Asha Rao (asha@frontec.in)\n  • Added RM-3 (Required Qty 4)")

	@patch(f"{MOD}.get_fullname", return_value="Administrator")
	def test_user_without_full_name(self, _):
		self.assertTrue(w.format_entry(["x"], "Administrator", WHEN).startswith("18-12-2026 14:32 · Administrator\n"))


class TestReason(unittest.TestCase):
	def test_required_when_repack(self):
		for blank in (None, "", "   "):
			with self.assertRaises(frappe.MandatoryError):
				w.enforce_reason_for_deviation(FakeWO(ft_is_repack=1, custom_reason_for_deviation=blank))

	def test_given_when_repack(self):
		w.enforce_reason_for_deviation(FakeWO(ft_is_repack=1, custom_reason_for_deviation="Customer asked for loose pack"))

	def test_not_required_without_repack(self):
		w.enforce_reason_for_deviation(FakeWO(ft_is_repack=0))
		w.enforce_reason_for_deviation(FakeWO())  # frontec not installed


@patch(f"{MOD}.now_datetime", return_value=WHEN)
@patch(f"{MOD}.get_fullname", return_value="Asha Rao")
class TestChangelog(unittest.TestCase):
	def wo(self, old, new, log=None, is_new=False):
		before = FakeWO(required_items=old) if old is not None else None
		return FakeWO(required_items=new, custom_required_items_changelog=log, _before=before, _new=is_new)

	def run_log(self, doc):
		with patch.object(frappe, "session", frappe._dict(user="asha@frontec.in"), create=True):
			w.log_required_items_changes(doc)
		return doc.custom_required_items_changelog

	def test_first_entry(self, *_):
		doc = self.wo([row("a", 1, "RM-1", 5)], [row("a", 1, "RM-1", 6)])
		self.assertEqual(
			self.run_log(doc),
			"18-12-2026 14:32 · Asha Rao (asha@frontec.in)\n  • Row 1 RM-1: Required Qty: 5 → 6",
		)

	def test_appends_newest_last(self, *_):
		doc = self.wo([row("a", 1, "RM-1", 5)], [row("a", 1, "RM-1", 6)], log="older entry")
		self.assertTrue(self.run_log(doc).startswith("older entry\n\n18-12-2026 14:32"))

	def test_untouched_when_nothing_changed(self, *_):
		doc = self.wo([row("a", 1, "RM-1", 5)], [row("a", 1, "RM-1", 5)], log="older entry")
		self.assertEqual(self.run_log(doc), "older entry")

	def test_skips_new_document(self, *_):
		doc = self.wo(None, [row("a", 1, "RM-1", 5)], is_new=True)
		self.assertIsNone(self.run_log(doc))
