import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

# Same frappe stub bootstrap as the other host-side unit tests.
_p = Path(__file__).resolve()
sys.path.insert(0, str(_p.parent))
sys.path.insert(0, str(_p.parents[2]))

import frappe_stub

if not getattr(sys.modules.get("frappe"), "__file__", None):
    frappe_stub.setup_frappe_stub()

from warehouse_app import upgrade


class TestPrintFormatSeed(unittest.TestCase):
    def _run(self, ensure):
        existing = SimpleNamespace(
            html="user-edited print format",
            custom_format=1,
            print_format_type="Jinja",
            save=Mock(),
        )
        frappe_mock = SimpleNamespace(
            db=SimpleNamespace(exists=Mock(return_value=True), commit=Mock()),
            get_doc=Mock(return_value=existing),
        )

        with patch.object(upgrade, "frappe", frappe_mock):
            result = ensure()

        self.assertEqual(result, "unchanged")
        frappe_mock.get_doc.assert_not_called()
        existing.save.assert_not_called()
        self.assertEqual(existing.html, "user-edited print format")

    def test_existing_packing_slip_format_is_left_untouched(self):
        self._run(upgrade.ensure_format_print_packing_slip)


class TestPickListPrintFormat(unittest.TestCase):
    def _run(self, *, default_print_format=None, format_exists=True, pinned=False):
        sql = Mock()
        setter = Mock()
        inserted = []

        def exists(doctype, name=None):
            if doctype == "Print Format":
                return format_exists
            if doctype == "Warehouse Fulfillment Profile" and name is not None:
                return pinned
            return True

        def get_doc(payload):
            inserted.append(payload)
            return SimpleNamespace(insert=Mock())

        frappe_mock = SimpleNamespace(
            db=SimpleNamespace(exists=Mock(side_effect=exists), sql=sql, commit=Mock()),
            get_meta=Mock(
                return_value=SimpleNamespace(default_print_format=default_print_format)
            ),
            get_doc=Mock(side_effect=get_doc),
            make_property_setter=setter,
            clear_cache=Mock(),
        )

        with patch.object(upgrade, "frappe", frappe_mock):
            result = upgrade.ensure_pick_list_print_format()

        return SimpleNamespace(result=result, sql=sql, setter=setter, inserted=inserted, frappe=frappe_mock)

    def test_layout_keeps_picker_packer_checker_columns(self):
        html = upgrade.PICK_LIST_PRINT_TEMPLATE
        self.assertIn('class="pl-print-format"', html)
        for header in ("Picker", "Packer", "Checker", "PICKING LIST"):
            self.assertIn(header, html)
        self.assertIn("{{ doc.name }}", html)

    def test_existing_layout_is_never_overwritten(self):
        out = self._run(format_exists=True, default_print_format="Pick List Ropi")
        self.assertEqual(out.result, "unchanged")
        self.assertEqual(out.inserted, [])
        out.frappe.get_doc.assert_not_called()

    def test_layout_is_seeded_when_missing(self):
        out = self._run(format_exists=False)
        self.assertEqual(out.result, "created")
        self.assertEqual(len(out.inserted), 1)
        payload = out.inserted[0]
        self.assertEqual(payload["name"], "Format Print Pick List")
        self.assertEqual(payload["doc_type"], "Pick List")
        self.assertEqual(payload["html"], upgrade.PICK_LIST_PRINT_TEMPLATE)

    def test_layout_becomes_default_only_when_none(self):
        out = self._run(default_print_format=None)
        self.assertEqual(out.result, "created")
        args = out.setter.call_args.args[0]
        self.assertEqual(args["doctype"], "Pick List")
        self.assertEqual(args["property"], "default_print_format")
        self.assertEqual(args["value"], "Format Print Pick List")

    def test_default_chosen_in_desk_is_kept(self):
        out = self._run(default_print_format="Pick List Ropi")
        self.assertEqual(out.result, "unchanged")
        out.setter.assert_not_called()

    def test_profiles_pinning_the_layout_are_cleared(self):
        out = self._run(default_print_format="Pick List Ropi", pinned=True)
        self.assertEqual(out.result, "updated")
        self.assertEqual(out.sql.call_args.args[1], {"pinned": "Format Print Pick List"})
        out.setter.assert_not_called()
