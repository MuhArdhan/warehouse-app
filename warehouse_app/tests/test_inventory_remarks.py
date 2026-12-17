# Copyright (c) 2026, Muhammad Yusuf Tri Daryanto and contributors
# For license information, please see license.txt

"""Unit tests for the production remarks derived in inventory.py.

The remarks shown on Inventory Movements / Stock Cards come from the Work
Order (item + production date + Adonan ke), because handover Stock Entries
carry no remarks of their own.

Verifies:
1. Adonan numbers are condensed (runs, gaps, duplicates, zeros dropped).
2. The label matches the warehouse wording: "<item> Produksi <d Month yyyy> (Adon n)".
3. A single Stock Entry spanning several adonan/items renders every group.
4. Entries without a Work Order link produce no remark.
"""

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

_p = Path(__file__).resolve()
sys.path.insert(0, str(_p.parent))
sys.path.insert(0, str(_p.parents[2]))

import frappe_stub
import frappe

if not getattr(sys.modules.get("frappe"), "__file__", None):
    frappe_stub.setup_frappe_stub()

_fu = sys.modules["frappe.utils"]
_fu.add_days = lambda d, n: f"{d}+{n}d"

from datetime import date as _date

# Stub belum punya getdate; pasang SEBELUM inventory diimpor. Nilai per-test
# dipatch pada modul inv agar tidak bergantung urutan file test lain.
_fu.getdate = lambda d: d

from warehouse_app.warehouse_app import inventory as inv

_iso_date = lambda d: _date.fromisoformat(str(d)[:10]) if d else None


class TestAdonanText(unittest.TestCase):
    def test_runs_are_condensed(self):
        self.assertEqual(inv._adonan_text([1, 2, 3, 5]), "1-3, 5")

    def test_single_value(self):
        self.assertEqual(inv._adonan_text([2]), "2")

    def test_duplicates_and_gaps(self):
        self.assertEqual(inv._adonan_text([1, 1, 4, 5, 6, 9]), "1, 4-6, 9")

    def test_zero_means_empty(self):
        self.assertEqual(inv._adonan_text([0, None]), "")


class TestRemarkLabel(unittest.TestCase):
    def setUp(self):
        self._patch = patch.object(inv, "getdate", side_effect=_iso_date)
        self._patch.start()
        self.addCleanup(self._patch.stop)

    def test_label_matches_warehouse_wording(self):
        label = inv._production_remark_label("Dough Keju", "2026-12-01", [2])
        self.assertEqual(label, "Dough Keju Produksi 1 Desember 2026 (Adon 2)")

    def test_without_adonan_drops_the_suffix(self):
        label = inv._production_remark_label("Krim Kopi", "2026-12-01", [0])
        self.assertEqual(label, "Krim Kopi Produksi 1 Desember 2026")

    def test_missing_date_keeps_item_and_adonan(self):
        label = inv._production_remark_label("Krim Kopi", None, [3])
        self.assertEqual(label, "Krim Kopi (Adon 3)")


class TestProductionRemarks(unittest.TestCase):
    def setUp(self):
        self._patch = patch.object(inv, "getdate", side_effect=_iso_date)
        self._patch.start()
        self.addCleanup(self._patch.stop)

    def _run(self, rows):
        with patch.object(frappe.db, "sql", MagicMock(return_value=rows)):
            return inv._production_remarks({"SE-1", "SE-2"})

    def test_multiple_adonan_of_one_item_stay_in_one_label(self):
        out = self._run(
            [
                frappe._dict(name="SE-1", item_name="Dough Keju", prod_date="2026-12-01", adonan=1),
                frappe._dict(name="SE-1", item_name="Dough Keju", prod_date="2026-12-01", adonan=2),
                frappe._dict(name="SE-1", item_name="Dough Keju", prod_date="2026-12-01", adonan=3),
            ]
        )
        self.assertEqual(out["SE-1"], "Dough Keju Produksi 1 Desember 2026 (Adon 1-3)")

    def test_one_entry_can_carry_several_items(self):
        out = self._run(
            [
                frappe._dict(name="SE-2", item_name="Dough Keju", prod_date="2026-12-01", adonan=2),
                frappe._dict(name="SE-2", item_name="Dough Coklat", prod_date="2026-12-01", adonan=5),
            ]
        )
        self.assertEqual(
            out["SE-2"],
            "Dough Keju Produksi 1 Desember 2026 (Adon 2); Dough Coklat Produksi 1 Desember 2026 (Adon 5)",
        )

    def test_entry_without_work_order_has_no_remark(self):
        self.assertEqual(self._run([]), {})

    def test_names_argument_guards_empty_input(self):
        self.assertEqual(inv._production_remarks(set()), {})


class TestMovementRemarks(unittest.TestCase):
    """Baris Movements: satu baris per item+gudang, jadi adonan lintas Stock
    Entry pada tanggal produksi yang sama digabung, bukan diulang."""

    def setUp(self):
        self._patch = patch.object(inv, "getdate", side_effect=_iso_date)
        self._patch.start()
        self.addCleanup(self._patch.stop)

    def _run(self, sles, production_rows):
        chunk = [{"item_code": "PJ1", "warehouse": "FG", "item_name": "Dough Keju"}]
        with patch.object(frappe.db, "sql", MagicMock(return_value=sles)), patch.object(
            inv, "_production_rows", MagicMock(return_value=production_rows)
        ):
            return inv._movement_remarks(chunk, "2026-12-01", "2026-12-01")

    def test_adonan_from_several_entries_is_merged_per_date(self):
        out = self._run(
            [
                frappe._dict(name="SLE-1", item_code="PJ1", warehouse="FG", voucher_no="SE-1"),
                frappe._dict(name="SLE-2", item_code="PJ1", warehouse="FG", voucher_no="SE-2"),
            ],
            [
                frappe._dict(name="SE-1", item_code="PJ1", item_name="Dough Keju", prod_date="2026-12-01", adonan=7),
                frappe._dict(name="SE-2", item_code="PJ1", item_name="Dough Keju", prod_date="2026-12-01", adonan=8),
                frappe._dict(name="SE-2", item_code="PJ1", item_name="Dough Keju", prod_date="2026-12-01", adonan=8),
            ],
        )
        self.assertEqual(out[("PJ1", "FG")], "Dough Keju Produksi 1 Desember 2026 (Adon 7-8)")

    def test_different_dates_stay_separate(self):
        out = self._run(
            [
                frappe._dict(name="SLE-1", item_code="PJ1", warehouse="FG", voucher_no="SE-1"),
                frappe._dict(name="SLE-2", item_code="PJ1", warehouse="FG", voucher_no="SE-2"),
            ],
            [
                frappe._dict(name="SE-1", item_code="PJ1", item_name="Dough Keju", prod_date="2026-12-01", adonan=2),
                frappe._dict(name="SE-2", item_code="PJ1", item_name="Dough Keju", prod_date="2026-12-02", adonan=3),
            ],
        )
        self.assertEqual(
            out[("PJ1", "FG")],
            "Dough Keju Produksi 2 Desember 2026 (Adon 3) (+1 tanggal lain)",
        )

    def test_entries_outside_the_page_items_are_ignored(self):
        out = self._run(
            [frappe._dict(name="SLE-1", item_code="PJ1", warehouse="FG", voucher_no="SE-1")],
            [frappe._dict(name="SE-9", item_code="PJ9", item_name="Other", prod_date="2026-12-01", adonan=1)],
        )
        self.assertEqual(out, {})

    def test_long_period_keeps_the_newest_date_and_counts_the_rest(self):
        out = self._run(
            [
                frappe._dict(name="SLE-1", item_code="PJ1", warehouse="FG", voucher_no="SE-1"),
                frappe._dict(name="SLE-2", item_code="PJ1", warehouse="FG", voucher_no="SE-2"),
                frappe._dict(name="SLE-3", item_code="PJ1", warehouse="FG", voucher_no="SE-3"),
                frappe._dict(name="SLE-4", item_code="PJ1", warehouse="FG", voucher_no="SE-4"),
                frappe._dict(name="SLE-5", item_code="PJ1", warehouse="FG", voucher_no="SE-5"),
            ],
            [
                frappe._dict(name="SE-1", item_code="PJ1", item_name="Dough Keju", prod_date="2026-12-01", adonan=1),
                frappe._dict(name="SE-2", item_code="PJ1", item_name="Dough Keju", prod_date="2026-12-02", adonan=2),
                frappe._dict(name="SE-3", item_code="PJ1", item_name="Dough Keju", prod_date="2026-12-03", adonan=3),
                frappe._dict(name="SE-4", item_code="PJ1", item_name="Dough Keju", prod_date="2026-12-04", adonan=4),
                frappe._dict(name="SE-5", item_code="PJ1", item_name="Dough Keju", prod_date="2026-12-05", adonan=5),
            ],
        )
        self.assertEqual(
            out[("PJ1", "FG")],
            "Dough Keju Produksi 5 Desember 2026 (Adon 5) (+4 tanggal lain)",
        )


class TestVoucherRemarksPrecedence(unittest.TestCase):
    def test_derived_remark_wins_over_document_remarks(self):
        meta = SimpleNamespace(has_field=lambda f: True)
        with patch.object(frappe, "get_meta", MagicMock(return_value=meta)), patch.object(
            frappe,
            "get_all",
            MagicMock(return_value=[frappe._dict(name="SE-1", remarks="Migrasi Site Lama")]),
        ), patch.object(
            inv,
            "_production_remarks",
            MagicMock(return_value={"SE-1": "Dough Keju Produksi 1 Desember 2026 (Adon 2)"}),
        ):
            out = inv._voucher_remarks(
                [SimpleNamespace(voucher_type="Stock Entry", voucher_no="SE-1")]
            )
        self.assertEqual(out[("Stock Entry", "SE-1")], "Dough Keju Produksi 1 Desember 2026 (Adon 2)")

    def test_non_production_entries_keep_document_remarks(self):
        meta = SimpleNamespace(has_field=lambda f: True)
        with patch.object(frappe, "get_meta", MagicMock(return_value=meta)), patch.object(
            frappe,
            "get_all",
            MagicMock(return_value=[frappe._dict(name="SE-9", remarks="From outlet")]),
        ), patch.object(inv, "_production_remarks", MagicMock(return_value={})):
            out = inv._voucher_remarks(
                [SimpleNamespace(voucher_type="Stock Entry", voucher_no="SE-9")]
            )
        self.assertEqual(out[("Stock Entry", "SE-9")], "From outlet")
