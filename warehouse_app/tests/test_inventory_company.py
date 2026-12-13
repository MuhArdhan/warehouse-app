# Copyright (c) 2026, Muhammad Yusuf Tri Daryanto and contributors
# For license information, please see license.txt

"""Regression tests for Company filtering and permissions in inventory.py.

Verifies:
1. Explicit company filtering across all endpoints: stock_cards, movements,
   stock_balance, and export (cards + movements + balance).
2. Positional pagination backwards compatibility (page, page_len preserved when
   company is omitted or appended).
3. Permission enforcement:
   - filter_options respects Warehouse and Company user permissions without
     corrupting %(up_warehouse)s placeholders.
   - stock_balance and inventory_info respect Company user permissions via w.company.
4. filter_options response shape: retains warehouses array, adds companies array
   and warehouse_company mapping.
5. No-company backward compatibility for all endpoints.
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

# Locate apps directory and setup test stubs
_p = Path(__file__).resolve()
_apps = None
for parent in _p.parents:
    if (parent / "production_app" / "production_app" / "tests" / "frappe_stub.py").is_file():
        _apps = parent
        break
    if (parent / "apps" / "production_app" / "production_app" / "tests" / "frappe_stub.py").is_file():
        _apps = parent / "apps"
        break

if not _apps:
    raise RuntimeError("Cannot locate production_app frappe_stub")

sys.path.insert(0, str(_apps / "production_app" / "production_app" / "tests"))
sys.path.insert(0, str(_p.parents[2]))  # repo/worktree root containing warehouse_app package

import frappe_stub
import frappe

# Setup required frappe attributes if missing from stub
if not hasattr(frappe, "permissions"):
    frappe.permissions = MagicMock()
if not hasattr(frappe, "response"):
    frappe.response = {}
if not hasattr(frappe.db, "sql_list"):
    frappe.db.sql_list = MagicMock(return_value=[])

_fu = sys.modules.get("frappe.utils")
if _fu:
    _fu.getdate = lambda d: d
    _fu.add_days = lambda d, n: f"{d}+{n}d"
    if not hasattr(_fu, "nowdate"):
        _fu.nowdate = lambda: "2026-12-13"
    frappe.utils = _fu

# Stub csvutils and xlsxutils for export tests without third-party dependencies
_csvutils = frappe_stub.make_stub("frappe.utils.csvutils") if hasattr(frappe_stub, "make_stub") else MagicMock()
_csvutils.to_csv = MagicMock(return_value="csv,content")
sys.modules["frappe.utils.csvutils"] = _csvutils

_xlsxutils = frappe_stub.make_stub("frappe.utils.xlsxutils") if hasattr(frappe_stub, "make_stub") else MagicMock()
_xlsx_mock_io = MagicMock()
_xlsx_mock_io.getvalue.return_value = b"xlsx-content"
_xlsxutils.make_xlsx = MagicMock(return_value=_xlsx_mock_io)
sys.modules["frappe.utils.xlsxutils"] = _xlsxutils

from warehouse_app.warehouse_app import inventory as inv


class TestInventoryCompanyRegression(unittest.TestCase):
    def setUp(self):
        frappe.session = frappe._dict(user="test_user@example.com")
        frappe.has_permission = MagicMock(return_value=True)
        frappe.permissions.get_user_permissions = MagicMock(return_value={})
        frappe.db.get_value = MagicMock(return_value=None)
        frappe.response = {}

    def test_stock_cards_explicit_company(self):
        """stock_cards with company applies s.company filter in SQL."""
        captured_queries = []

        def mock_sql(query, values=None, as_dict=False):
            captured_queries.append((query, values or {}))
            if "count(*)" in query.lower():
                return [(1,)]
            return [
                frappe._dict(
                    name="SLE-001",
                    item_code="ITEM-01",
                    item_name="Item 1",
                    warehouse="Gudang A",
                    company="PT Juara Roti",
                    posting_datetime="2026-10-01 10:00:00",
                    voucher_type="Stock Entry",
                    voucher_no="STE-001",
                    voucher_detail_no="STED-001",
                    qty_after_transaction=10,
                    stock_value=100000,
                    stock_value_difference=10000,
                    qty_change=10,
                    factor=1,
                    uom="Pcs",
                )
            ]

        with patch.object(frappe.db, "sql", side_effect=mock_sql), \
             patch.object(inv, "_voucher_remarks", return_value={}), \
             patch.object(inv, "_counterparties", return_value={}):
            res = inv.stock_cards(company="PT Juara Roti")

        self.assertFalse(res["has_next"])
        self.assertIsNone(res["next_cursor"])
        self.assertEqual(res["rows"][0]["company"], "PT Juara Roti")
        self.assertTrue(len(captured_queries) >= 1)
        data_query, data_values = captured_queries[0]
        self.assertIn("s.company = %(company)s", data_query)
        self.assertEqual(data_values.get("company"), "PT Juara Roti")

    def test_stock_cards_positional_page_len(self):
        """Positional page_len=50 must not land in company; cursor pagination
        fetches limit+1 and carries no offset."""
        captured_queries = []

        def mock_sql(query, values=None, as_dict=False):
            captured_queries.append((query, values or {}))
            return []

        with patch.object(frappe.db, "sql", side_effect=mock_sql), \
             patch.object(inv, "_voucher_remarks", return_value={}), \
             patch.object(inv, "_counterparties", return_value={}):
            # Positional call: from_date, to_date, warehouse, item, item_group, item_code, search, search_by, page_len
            res = inv.stock_cards(None, None, None, None, None, None, None, "name", 50)

        self.assertTrue(len(captured_queries) >= 1)
        data_query, data_values = captured_queries[0]
        self.assertEqual(data_values.get("limit"), 51)
        self.assertNotIn("offset", data_values)
        self.assertNotIn("s.company = %(company)s", data_query)
        self.assertIsNone(data_values.get("company"))
        self.assertFalse(res["has_next"])

    def test_movements_explicit_company(self):
        """movements with company filters raw SLE records by company."""
        captured_queries = []

        def mock_sql(query, values=None, as_dict=False):
            captured_queries.append((query, values or {}))
            return []

        with patch.object(frappe.db, "sql", side_effect=mock_sql):
            inv.movements(company="PT Juara Roti")

        self.assertTrue(len(captured_queries) >= 1)
        q, vals = captured_queries[0]
        self.assertIn("s.company = %(company)s", q)
        self.assertEqual(vals.get("company"), "PT Juara Roti")
        self.assertIn("wh.company", q)

    def test_movements_positional_page_len(self):
        """Positional page_len=50 must not be treated as company."""
        captured_queries = []

        def mock_sql(query, values=None, as_dict=False):
            captured_queries.append((query, values or {}))
            return []

        with patch.object(frappe.db, "sql", side_effect=mock_sql):
            # Positional call: from_date, to_date, warehouse, item, item_group, item_code, search, search_by, page_len
            res = inv.movements(None, None, None, None, None, None, None, "name", 50)

        self.assertTrue(len(captured_queries) >= 1)
        q, vals = captured_queries[0]
        self.assertNotIn("s.company = %(company)s", q)
        self.assertIsNone(vals.get("company"))
        self.assertFalse(res["has_next"])

    def test_movement_rows_include_company(self):
        """Movements rows carry the warehouse company from the aggregate."""
        def mock_sql(query, values=None, as_dict=False):
            return [frappe._dict(item_code="ITEM-01", item_name="Item 1", uom="Pcs", factor=1)]

        chunk = [
            frappe._dict(
                item_code="ITEM-01", warehouse="Gudang A", company="PT Juara Roti",
                bq=0, bv=0, iq=10, iv=1000, oq=0, ov=0, eq=10, ev=1000,
            )
        ]
        with patch.object(frappe.db, "sql", side_effect=mock_sql):
            rows = inv._movement_rows(chunk)

        self.assertEqual(rows[0]["company"], "PT Juara Roti")

    def test_stock_balance_explicit_company(self):
        """stock_balance with company filters by w.company and joins tabWarehouse."""
        captured_queries = []

        def mock_sql(query, values=None, as_dict=False):
            captured_queries.append((query, values or {}))
            if "count(*)" in query.lower():
                return [(0, 0.0)]
            return []

        with patch.object(frappe.db, "sql", side_effect=mock_sql):
            inv.stock_balance(company="PT Juara Roti")

        self.assertTrue(len(captured_queries) >= 1)
        q, vals = captured_queries[0]
        self.assertIn("w.company = %(company)s", q)
        self.assertIn("`tabWarehouse` w", q)
        self.assertIn("`tabStock Ledger Entry`", q)  # zero-stock pairs stay listed
        self.assertEqual(vals.get("company"), "PT Juara Roti")

    def test_stock_balance_positional_page_len(self):
        """Positional page_len=50 must not be treated as company; data query
        fetches limit+1 with no offset (cursor pagination)."""
        captured_queries = []

        def mock_sql(query, values=None, as_dict=False):
            captured_queries.append((query, values or {}))
            if "count(*)" in query.lower():
                return [(10, 50000.0)]
            return []

        with patch.object(frappe.db, "sql", side_effect=mock_sql):
            # Positional: warehouse, item, item_group, search, search_by, page_len
            inv.stock_balance(None, None, None, None, "name", 50)

        self.assertTrue(len(captured_queries) >= 2)
        data_query, data_values = captured_queries[1]
        self.assertEqual(data_values.get("limit"), 51)
        self.assertNotIn("offset", data_values)
        self.assertNotIn("w.company = %(company)s", data_query)
        self.assertIsNone(data_values.get("company"))

    def test_stock_balance_user_permission_company(self):
        """stock_balance respects User Permissions on Company (w.company in %(up_company)s)."""
        frappe.permissions.get_user_permissions = MagicMock(
            return_value={"Company": [{"doc": "PT Juara Roti"}]}
        )
        captured_queries = []

        def mock_sql(query, values=None, as_dict=False):
            captured_queries.append((query, values or {}))
            if "count(*)" in query.lower():
                return [(0, 0.0)]
            return []

        with patch.object(frappe.db, "sql", side_effect=mock_sql):
            inv.stock_balance()

        self.assertTrue(len(captured_queries) >= 1)
        q, vals = captured_queries[0]
        self.assertIn("w.company in %(up_company)s", q)
        self.assertIn("`tabWarehouse` w", q)
        self.assertEqual(vals.get("up_company"), ("PT Juara Roti",))

    def test_inventory_info_user_permission_company(self):
        """inventory_info respects User Permissions on Company."""
        frappe.permissions.get_user_permissions = MagicMock(
            return_value={"Company": [{"doc": "PT Juara Roti"}]}
        )
        captured_queries = []

        def mock_sql(query, values=None, as_dict=False):
            captured_queries.append((query, values or {}))
            return []

        with patch.object(frappe.db, "sql", side_effect=mock_sql):
            res = inv.inventory_info("ITEM-01", "Gudang A")

        self.assertIsNone(res)
        self.assertTrue(len(captured_queries) >= 1)
        q, vals = captured_queries[0]
        self.assertIn("w.company in %(up_company)s", q)
        self.assertEqual(vals.get("up_company"), ("PT Juara Roti",))

    def test_filter_options_permission_and_placeholder_integrity(self):
        """filter_options must respect Warehouse + Company user permissions without
        corrupting %(up_warehouse)s or %(up_company)s placeholders with string replacement."""
        frappe.permissions.get_user_permissions = MagicMock(
            return_value={
                "Warehouse": [{"doc": "Gudang Barang Jadi - RR"}],
                "Company": [{"doc": "PT Juara Roti"}],
            }
        )
        captured_queries = []

        def mock_sql(query, values=None, as_dict=False):
            captured_queries.append((query, values or {}))
            # Test that executing SQL with values dict has matching placeholder keys
            for k in values:
                self.assertIn(f"%({k})s", query, f"Placeholder %({k})s missing from query")
            self.assertNotIn("%(up_b.warehouse)s", query, "Corrupted placeholder %(up_b.warehouse)s found!")
            return [
                frappe._dict(warehouse="Gudang Barang Jadi - RR", company="PT Juara Roti")
            ]

        with patch.object(frappe.db, "sql", side_effect=mock_sql), \
             patch.object(frappe.db, "sql_list", return_value=["Finished Goods"]):
            res = inv.filter_options()

        self.assertEqual(res["warehouses"], ["Gudang Barang Jadi - RR"])
        self.assertEqual(res["companies"], ["PT Juara Roti"])
        self.assertEqual(res["warehouse_company"], {"Gudang Barang Jadi - RR": "PT Juara Roti"})
        self.assertEqual(res["item_groups"], ["Finished Goods"])
        self.assertTrue(res["can_export"])

        q, vals = captured_queries[0]
        self.assertIn("b.warehouse in %(up_warehouse)s", q)
        self.assertIn("w.company in %(up_company)s", q)
        self.assertEqual(vals.get("up_warehouse"), ("Gudang Barang Jadi - RR",))
        self.assertEqual(vals.get("up_company"), ("PT Juara Roti",))

    def test_export_explicit_company(self):
        """export forwards company filter to stock_cards and movements."""
        for header in (inv.STOCK_CARD_HEADER, inv.MOVEMENT_HEADER, inv.BALANCE_HEADER):
            self.assertIn("Company", header)
        with patch.object(inv, "_stock_cards", return_value=([], 0)) as mock_cards, \
             patch.object(inv, "_movement_agg", return_value=[]) as mock_mov:

            inv.export(kind="cards", file_format="xlsx", company="PT Juara Roti")
            args_cards = mock_cards.call_args[0][0]
            # args_cards: (from_date, to_date, warehouse, item, item_group, item_code, search, search_by, company)
            self.assertEqual(args_cards[-1], "PT Juara Roti")
            self.assertEqual(frappe.response.get("type"), "binary")
            self.assertTrue(frappe.response.get("filename", "").endswith(".xlsx"))

            inv.export(kind="cards", file_format="csv", company="PT Juara Roti")
            self.assertEqual(frappe.response.get("type"), "binary")
            self.assertTrue(frappe.response.get("filename", "").endswith(".csv"))

            inv.export(kind="movements", company="PT Juara Roti")
            # _movement_agg(from_date, to_date, warehouse, item, item_group, item_code, search, search_by, company)
            self.assertEqual(mock_mov.call_args[0][-1], "PT Juara Roti")

    def test_export_balance(self):
        """export kind=balance forwards filters incl. to_date (as-of) and appends a Total row."""
        row = frappe._dict(
            item_code="ITEM-01", item_name="Item 1", item_group="Finished Goods",
            warehouse="Gudang A", company="PT Juara Roti", uom="Pcs",
            actual_qty=10, reserved_qty=1, projected_qty=9,
            valuation_rate=1000, stock_value=10000,
        )
        with patch.object(inv, "_stock_balance", return_value=([row], None, 1, 10000.0)) as mock_bal:
            inv.export(
                kind="balance", file_format="xlsx", from_date="2026-10-01",
                to_date="2026-10-31", company="PT Juara Roti",
            )

        args = mock_bal.call_args[0][0]
        # (warehouse, item, item_group, search, search_by, company, from_date, to_date)
        self.assertEqual(args[5], "PT Juara Roti")
        self.assertEqual(args[7], "2026-10-31")
        self.assertEqual(frappe.response.get("filename"), "Stock Balance as-of 2026-10-31.xlsx")
        data = _xlsxutils.make_xlsx.call_args[0][0]
        self.assertEqual(data[0], inv.BALANCE_HEADER)
        self.assertEqual(data[1][0], "ITEM-01")
        self.assertEqual(data[1][4], "PT Juara Roti")
        self.assertEqual(data[-1][0], "Total")
        self.assertEqual(data[-1][-1], 10000.0)

    def test_filter_options_no_permissions(self):
        """filter_options without user permissions returns all warehouses, distinct companies, and mapping."""
        frappe.permissions.get_user_permissions = MagicMock(return_value={})
        captured_queries = []

        def mock_sql(query, values=None, as_dict=False):
            captured_queries.append((query, values or {}))
            return [
                frappe._dict(warehouse="Gudang A", company="Company 1"),
                frappe._dict(warehouse="Gudang B", company="Company 1"),
                frappe._dict(warehouse="Gudang C", company="Company 2"),
            ]

        with patch.object(frappe.db, "sql", side_effect=mock_sql), \
             patch.object(frappe.db, "sql_list", return_value=["Group 1"]):
            res = inv.filter_options()

        self.assertEqual(res["warehouses"], ["Gudang A", "Gudang B", "Gudang C"])
        self.assertEqual(res["companies"], ["Company 1", "Company 2"])
        self.assertEqual(
            res["warehouse_company"],
            {"Gudang A": "Company 1", "Gudang B": "Company 1", "Gudang C": "Company 2"},
        )
        self.assertIn("where 1=1", captured_queries[0][0])

    def test_combined_positional_pagination_with_company(self):
        """Positional page_len AND company keyword: limit = page_len + 1, no offset."""
        captured_queries = []

        def mock_sql(query, values=None, as_dict=False):
            captured_queries.append((query, values or {}))
            if "count(*)" in query.lower():
                return [(100, 1000.0)]
            return []

        # stock_cards (no count query anymore: first query is the data query)
        with patch.object(frappe.db, "sql", side_effect=mock_sql), \
             patch.object(inv, "_voucher_remarks", return_value={}), \
             patch.object(inv, "_counterparties", return_value={}):
            inv.stock_cards(None, None, None, None, None, None, None, "name", 20, company="PT Juara Roti")

        self.assertTrue(len(captured_queries) >= 1)
        q, vals = captured_queries[0]
        self.assertEqual(vals.get("limit"), 21)
        self.assertNotIn("offset", vals)
        self.assertEqual(vals.get("company"), "PT Juara Roti")
        self.assertIn("s.company = %(company)s", q)

        # stock_balance
        captured_queries.clear()
        with patch.object(frappe.db, "sql", side_effect=mock_sql):
            inv.stock_balance(None, None, None, None, "name", 20, company="PT Juara Roti")

        self.assertTrue(len(captured_queries) >= 2)
        q, vals = captured_queries[1]
        self.assertEqual(vals.get("limit"), 21)
        self.assertNotIn("offset", vals)
        self.assertEqual(vals.get("company"), "PT Juara Roti")
        self.assertIn("w.company = %(company)s", q)

    def test_movements_cursor_slicing_no_overlap(self):
        """Cursor (item_code, warehouse) walks the aggregate without gaps/dupes,
        and totals/total stay over the whole aggregate."""
        agg = [
            frappe._dict(
                item_code=f"ITEM-{i:02d}", warehouse="Gudang A", company="PT Juara Roti",
                bq=0, bv=0, iq=1, iv=1, oq=0, ov=0, eq=1, ev=1,
            )
            for i in range(25)
        ]

        def fake_rows(chunk):
            return [{"item_code": r.item_code, "warehouse": r.warehouse} for r in chunk]

        with patch.object(inv, "_movement_agg", return_value=list(agg)), \
             patch.object(inv, "_movement_rows", side_effect=fake_rows), \
             patch.object(inv, "_movement_remarks", return_value={}):
            first = inv.movements(page_len=20)
            second = inv.movements(page_len=20, cursor=first["next_cursor"])

        self.assertTrue(first["has_next"])
        self.assertEqual(len(first["rows"]), 20)
        self.assertEqual(first["total"], 25)
        self.assertFalse(second["has_next"])
        self.assertEqual(len(second["rows"]), 5)
        codes = [r["item_code"] for r in first["rows"] + second["rows"]]
        self.assertEqual(codes, [r.item_code for r in agg])
        self.assertEqual(second["totals"]["end_value"], 25)

    def test_stock_cards_cursor_condition(self):
        """Cards cursor filters (posting_datetime, creation, name) < cursor."""
        captured_queries = []

        def mock_sql(query, values=None, as_dict=False):
            captured_queries.append((query, values or {}))
            return []

        cursor = inv._cursor_encode(["2026-12-01 10:00:00", "2026-12-01 10:00:01", "SLE-0001"])
        with patch.object(frappe.db, "sql", side_effect=mock_sql), \
             patch.object(inv, "_voucher_remarks", return_value={}), \
             patch.object(inv, "_counterparties", return_value={}):
            res = inv.stock_cards(cursor=cursor)

        q, vals = captured_queries[0]
        self.assertIn("(s.posting_datetime, s.creation, s.name) <", q)
        self.assertEqual(vals.get("cur_name"), "SLE-0001")
        self.assertEqual(res["rows"], [])
        self.assertIsNone(res["next_cursor"])

    def test_stock_balance_asof_historical(self):
        """Past to_date: qty/value come from the ledger ending; Reserved/
        Projected are null (no history) and valuation from the last SLE."""
        agg_row = frappe._dict(
            item_code="ITEM-01", warehouse="Gudang A", company="PT Juara Roti",
            bq=0, bv=0, iq=5, iv=50, oq=0, ov=0, eq=5, ev=50,
        )
        enriched = [{
            "item_code": "ITEM-01", "item_name": "Item 1", "item_group": "Products",
            "warehouse": "Gudang A", "company": "PT Juara Roti", "uom": "Pcs", "factor": 1,
            "end_qty": 5, "end_value": 50,
        }]
        rate_row = [frappe._dict(item_code="ITEM-01", warehouse="Gudang A", valuation_rate=10)]
        with patch.object(inv, "_movement_agg", return_value=[agg_row]), \
             patch.object(inv, "_movement_rows", return_value=enriched), \
             patch.object(frappe.db, "sql", return_value=rate_row):
            res = inv.stock_balance(to_date="2020-01-31")

        self.assertEqual(res["total"], 1)
        self.assertEqual(res["totals"]["stock_value"], 50)
        row = res["rows"][0]
        self.assertEqual(row["actual_qty"], 5)
        self.assertIsNone(row["reserved_qty"])
        self.assertIsNone(row["projected_qty"])
        self.assertEqual(row["valuation_rate"], 10)
        self.assertEqual(row["stock_value"], 50)
        self.assertFalse(res["has_next"])

    def test_invalid_cursor_rejected(self):
        """Malformed cursors are rejected instead of silently restarting."""
        with self.assertRaises(frappe.ValidationError):
            inv._cursor_decode("bukan-json", 2)
        with self.assertRaises(frappe.ValidationError):
            inv._cursor_decode('["ITEM-01"]', 2)
        # Right length but wrong element types must not reach tuple compares.
        with self.assertRaises(frappe.ValidationError):
            inv._cursor_decode("[null, null]", 2)
        with self.assertRaises(frappe.ValidationError):
            inv._cursor_decode('["ITEM-01", 2]', 2)

    def test_export_cards_over_limit_throws(self):
        """A continuation cursor from _stock_cards means > EXPORT_MAX rows."""
        with patch.object(inv, "_stock_cards", return_value=([], '["2026-01-01","x","SLE-1"]')):
            with self.assertRaises(frappe.ValidationError):
                inv.export(kind="cards", file_format="csv")

    def test_movement_agg_binary_order_and_include_zero(self):
        """Aggregate order is BINARY (matches Python cursor compare) and the
        HAVING filter is dropped only for include_zero (as-of balance)."""
        captured = []

        def mock_sql(query, values=None, as_dict=False):
            captured.append(query)
            return []

        with patch.object(frappe.db, "sql", side_effect=mock_sql):
            inv._movement_agg(None, None, None, None, None, None, None, "name", None)
            inv._movement_agg(None, None, None, None, None, None, None, "name", None, include_zero=True)

        self.assertIn("having bq or bv", captured[0])
        self.assertNotIn("having bq", captured[1])
        for q in captured:
            self.assertIn("order by binary item_code, binary warehouse", q)

    def test_inventory_info_returns_company(self):
        """inventory_info includes company field from tabWarehouse."""
        mock_row = frappe._dict(
            item_name="Roti Manis",
            item_group="Products",
            stock_uom="Pcs",
            description="Enak",
            factor=1.0,
            uom="Pcs",
            actual_qty=50.0,
            reserved_qty=5.0,
            projected_qty=45.0,
            valuation_rate=5000.0,
            stock_value=250000.0,
            company="PT Juara Roti",
        )
        with patch.object(frappe.db, "sql", return_value=[mock_row]):
            res = inv.inventory_info("ROTI-01", "Gudang A")

        self.assertIsNotNone(res)
        self.assertEqual(res["company"], "PT Juara Roti")
        self.assertEqual(res["actual_qty"], 50.0)


if __name__ == "__main__":
    unittest.main()
