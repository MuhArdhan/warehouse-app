# Copyright (c) 2026, Muhammad Yusuf Tri Daryanto and contributors
# License: MIT

"""Executable architectural, security, hook, and domain invariants for warehouse_app.

Replaces unstructured prose rules previously scattered across AGENTS.md,
IMPLEMENTATION_PLAN.md, TASKS.md, HANDOFF_*.md, and docs/** with automated checks.
"""

from __future__ import annotations

import ast
import html
import inspect
import json
import re
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

REPO_ROOT = Path(__file__).resolve().parents[2]
APP_DIR = REPO_ROOT / "warehouse_app"
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"

_apps = None
for _parent in Path(__file__).resolve().parents:
	if (_parent / "production_app" / "production_app" / "tests" / "frappe_stub.py").is_file():
		_apps = _parent
		break
	if (_parent / "apps" / "production_app" / "production_app" / "tests" / "frappe_stub.py").is_file():
		_apps = _parent / "apps"
		break

if _apps:
	sys.path.insert(0, str(_apps / "production_app" / "production_app" / "tests"))
sys.path.insert(0, str(REPO_ROOT))

if not getattr(sys.modules.get("frappe"), "__file__", None):
	if _apps:
		import frappe_stub

		frappe_stub.setup_frappe_stub()
	else:
		_f = ModuleType("frappe")
		_f.__path__ = []
		_f._ = lambda s: s
		_f.bold = lambda s: f"<b>{s}</b>"
		_f.whitelist = lambda *a, **kw: (a[0] if a and callable(a[0]) else (lambda fn: fn))
		_f.ValidationError = type("ValidationError", (Exception,), {})
		_f.PermissionError = type("PermissionError", (Exception,), {})

		def _throw(msg, exc=None):
			raise (exc or _f.ValidationError)(msg)

		_f.throw = _throw

		class _Dict(dict):
			def __getattr__(self, k):
				return self.get(k)

			def __setattr__(self, k, v):
				self[k] = v

		_f._dict = _Dict
		_f.db = SimpleNamespace(exists=MagicMock(return_value=False), get_value=MagicMock(return_value=None))
		_f.get_all = MagicMock(return_value=[])
		_f.get_cached_value = MagicMock(return_value=None)
		_f.get_meta = MagicMock(return_value=SimpleNamespace(has_field=MagicMock(return_value=False)))
		_fu = ModuleType("frappe.utils")
		_fu.cint = lambda v: int(v or 0)
		_fu.flt = lambda v, p=None: round(float(v or 0), p) if p is not None else float(v or 0)
		_fu.cstr = lambda v: "" if v is None else str(v)
		_fu.escape_html = lambda v: html.escape("" if v is None else str(v))
		_fu.nowdate = lambda: "2026-12-17"
		_fu.nowtime = lambda: "10:00:00"
		_f.utils = _fu
		sys.modules["frappe"] = _f
		sys.modules["frappe.utils"] = _fu

import frappe

_fu = sys.modules.get("frappe.utils")
if _fu:
	if not hasattr(_fu, "cstr"):
		_fu.cstr = lambda v: "" if v is None else str(v)
	if not hasattr(_fu, "escape_html"):
		_fu.escape_html = lambda v: html.escape("" if v is None else str(v))
	if not hasattr(_fu, "nowdate"):
		_fu.nowdate = lambda: "2026-12-17"
	if not hasattr(_fu, "nowtime"):
		_fu.nowtime = lambda: "10:00:00"
	frappe.utils = _fu

for _mod_name in ("erpnext", "erpnext.stock", "erpnext.stock.stock_ledger"):
	if _mod_name not in sys.modules:
		_m = ModuleType(_mod_name)
		_m.__path__ = []
		sys.modules[_mod_name] = _m
if not hasattr(sys.modules["erpnext.stock.stock_ledger"], "get_previous_sle"):
	sys.modules["erpnext.stock.stock_ledger"].get_previous_sle = MagicMock(return_value=None)
if not hasattr(frappe, "get_cached_value"):
	frappe.get_cached_value = MagicMock(return_value=None)

from warehouse_app import hooks, inventory_uom, sr_uom
from warehouse_app.warehouse_app import gudang_request, gudang_settings, sr_import
from warehouse_app.www import gudang as www_gudang


def _iter_non_test_py_files():
	for path in sorted(APP_DIR.rglob("*.py")):
		if "tests" in path.parts or "__pycache__" in path.parts:
			continue
		yield path


def _iter_frontend_source_files():
	if not FRONTEND_SRC.is_dir():
		return
	for ext in ("*.vue", "*.js", "*.mjs", "*.ts", "*.css"):
		yield from sorted(FRONTEND_SRC.rglob(ext))


class TestHookAndBoundaryInvariants(unittest.TestCase):
	"""Enforce cross-app separation, Frappe hooks, and native-untouched rules."""

	def test_hooks_native_roles_and_no_production_dependency(self):
		self.assertEqual(getattr(hooks, "fixtures", []), [])
		req = getattr(hooks, "required_apps", []) or []
		self.assertNotIn("production_app", req)

	def test_hooks_sr_uses_extend_not_override(self):
		override_map = getattr(hooks, "override_doctype_class", {}) or {}
		self.assertNotIn(
			"Stock Reconciliation",
			override_map,
			"pos_next owns override_doctype_class for Stock Reconciliation; use extend_doctype_class",
		)
		extend_map = getattr(hooks, "extend_doctype_class", {}) or {}
		self.assertIn("Stock Reconciliation", extend_map)
		self.assertIn(
			"warehouse_app.overrides.stock_reconciliation.StockReconciliationUOM",
			extend_map["Stock Reconciliation"],
		)

	def test_hooks_forbidden_global_and_native_touchpoints(self):
		doc_events = getattr(hooks, "doc_events", {}) or {}
		self.assertNotIn("Material Request", doc_events, "R10: no doc_events on Material Request")
		sr_events = doc_events.get("Stock Reconciliation") or {}
		self.assertNotIn("apply_sr_inventory_uom", str(sr_events))
		self.assertFalse(hasattr(inventory_uom, "apply_sr_inventory_uom"))

		whitelisted = getattr(hooks, "override_whitelisted_methods", {}) or {}
		for key in whitelisted:
			self.assertNotIn("scan_barcode", key, "W31 R3: never override global scan_barcode")

	def test_no_unconditional_production_app_imports_outside_tests(self):
		"""Any import of production_app in non-test Python code must be guarded in try/except."""

		def _check_node(node, in_try: bool, path: Path, violations: list[str]):
			if isinstance(node, ast.Try):
				for child in node.body:
					_check_node(child, True, path, violations)
				for handler in node.handlers:
					for child in handler.body:
						_check_node(child, in_try, path, violations)
				for child in node.orelse + node.finalbody:
					_check_node(child, in_try, path, violations)
				return
			if isinstance(node, ast.Import):
				for alias in node.names:
					if alias.name == "production_app" or alias.name.startswith("production_app."):
						if not in_try:
							violations.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}: import {alias.name}")
			elif isinstance(node, ast.ImportFrom):
				mod = node.module or ""
				if mod == "production_app" or mod.startswith("production_app."):
					if not in_try:
						violations.append(f"{path.relative_to(REPO_ROOT)}:{node.lineno}: from {mod}")
			for child in ast.iter_child_nodes(node):
				_check_node(child, in_try, path, violations)

		violations: list[str] = []
		for path in _iter_non_test_py_files():
			tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
			_check_node(tree, False, path, violations)
		self.assertEqual(violations, [], f"Unconditional production_app imports found: {violations}")

	def test_upgrade_never_writes_custom_docperm(self):
		"""R7: never touch Custom DocPerm (replaces all standard DocPerms for a DocType)."""
		text = (APP_DIR / "upgrade.py").read_text(encoding="utf-8")
		self.assertNotRegex(text, r'["\']Custom DocPerm["\']')

	def test_no_retired_box_fields_in_app_or_frontend(self):
		"""W38/FU97: custom_box_1/2/3 were permanently dropped."""
		pattern = re.compile(r"\bcustom_box_[123](?:_qty)?\b")
		hits = []
		for path in list(_iter_non_test_py_files()) + list(_iter_frontend_source_files()):
			for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
				if line.lstrip().startswith(("#", "//")):
					continue
				if pattern.search(line):
					hits.append(f"{path.relative_to(REPO_ROOT)}:{lineno}")
		self.assertEqual(hits, [], f"Retired custom_box_* references found: {hits}")

	def test_no_hardcoded_tenant_identity_in_templates_or_frontend(self):
		"""W59: shipped templates & SPA must remain multi-tenant (no hardcoded company/phone/warehouse)."""
		forbidden = ("JUARA ROTI", "08114232789", "Gudang Barang Jadi - JURI")
		targets = [APP_DIR / "upgrade.py", *list(_iter_frontend_source_files())]
		hits = []
		for path in targets:
			text = path.read_text(encoding="utf-8")
			for needle in forbidden:
				if needle in text:
					hits.append(f"{path.relative_to(REPO_ROOT)} contains {needle!r}")
		self.assertEqual(hits, [], f"Hardcoded tenant identity found: {hits}")

	def test_report_filter_json_has_no_site_specific_default_warehouse(self):
		"""W24c: Serah Terima Gudang filter must not hardcode a site-specific company abbr default."""
		report_json = APP_DIR / "warehouse_app" / "report" / "serah_terima_gudang" / "serah_terima_gudang.json"
		data = json.loads(report_json.read_text(encoding="utf-8"))
		for flt_spec in data.get("filters") or []:
			default = str(flt_spec.get("default") or "")
			self.assertNotIn("- ROPI", default)
			self.assertNotIn("- JURI", default)
		roles = {r.get("role") for r in (data.get("roles") or [])}
		self.assertNotIn("Gudang Barang Jadi", roles)
		self.assertTrue({"Stock Manager", "Stock User"}.issubset(roles))


class TestPlatformTrapLints(unittest.TestCase):
	"""Static checks catching recurring Frappe v16, ERPNext, and frontend traps."""

	def test_no_table_exists_on_single_doctypes(self):
		"""W59: Single DocTypes live in tabSingles; frappe.db.table_exists() is always False."""
		singles = ("Manufacturing Settings", "Warehouse App Settings", "Stock Settings", "System Settings")
		hits = []
		for path in _iter_non_test_py_files():
			text = path.read_text(encoding="utf-8")
			for single in singles:
				if re.search(rf"table_exists\(\s*['\"]{re.escape(single)}['\"]", text):
					hits.append(f"{path.relative_to(REPO_ROOT)}: table_exists({single!r})")
		self.assertEqual(hits, [], f"table_exists() used on Single DocType: {hits}")

	def test_no_global_frappe_call_monkeypatch_in_public_js(self):
		"""W49 R4: use instance-local adapters, never reassign global frappe.call."""
		hits = []
		for path in sorted((APP_DIR / "public" / "js").glob("*.js")):
			text = path.read_text(encoding="utf-8")
			if re.search(r"\bfrappe\.call\s*=", text):
				hits.append(str(path.relative_to(REPO_ROOT)))
		self.assertEqual(hits, [], f"Global frappe.call reassignment found: {hits}")

	def test_no_get_list_on_child_uom_conversion_detail(self):
		"""W23: frappe.db.get_list('UOM Conversion Detail') returns 403 for non-Admin users."""
		hits = []
		for path in list(_iter_non_test_py_files()) + list(sorted((APP_DIR / "public" / "js").glob("*.js"))):
			text = path.read_text(encoding="utf-8")
			if re.search(r"get_list\(\s*['\"]UOM Conversion Detail['\"]", text):
				hits.append(str(path.relative_to(REPO_ROOT)))
		self.assertEqual(hits, [], f"Child istable get_list trap found: {hits}")

	def test_no_undefined_frappe_ui_tailwind_bg_classes(self):
		"""W36: bg-ink-* and bg-outline-* are undefined in frappe-ui preset and render transparent."""
		pattern = re.compile(r"\bbg-(?:ink|outline)-[a-z0-9-]+\b")
		hits = []
		for path in _iter_frontend_source_files():
			for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
				if pattern.search(line):
					hits.append(f"{path.relative_to(REPO_ROOT)}:{lineno}")
		self.assertEqual(hits, [], f"Undefined Tailwind bg-ink/bg-outline classes: {hits}")

	def test_settings_page_saves_single_doctype_sequentially(self):
		"""W59: parallel saves to Warehouse App Settings Single deadlock MariaDB."""
		src = (FRONTEND_SRC / "pages" / "SettingsPage.vue").read_text(encoding="utf-8")
		m = re.search(r"async function save\(\)\s*\{(.*?)\n\}", src, re.DOTALL)
		self.assertIsNotNone(m, "SettingsPage.vue must define async function save()")
		body = m.group(1)
		self.assertNotIn("Promise.all", body, "SettingsPage.save() must not run Single writes in Promise.all")
		self.assertIn("await saveGroupItems(", body)
		self.assertIn("await saveProductionBoms(", body)

	def test_no_unscoped_sql_wildcard_t_prefix_deletes_in_tests(self):
		"""W49: SQL LIKE '_T_%' treats '_' as single-char wildcard and deletes unrelated rows."""
		pattern = re.compile(r"LIKE\s+['\"]_T_%", re.IGNORECASE)
		hits = []
		for path in sorted((APP_DIR / "tests").glob("*.py")):
			if path.name == Path(__file__).name:
				continue
			if pattern.search(path.read_text(encoding="utf-8")):
				hits.append(str(path.relative_to(REPO_ROOT)))
		self.assertEqual(hits, [], f"Unsafe LIKE '_T_%' wildcard found: {hits}")

	def test_desk_redirect_covers_all_legacy_routes(self):
		"""W33/W34: desk-redirect.js must redirect all 6 legacy /app & /desk paths."""
		js = (APP_DIR / "public" / "js" / "desk-redirect.js").read_text(encoding="utf-8")
		for legacy in (
			"/desk/gudang",
			"/app/gudang",
			"/desk/gudang_request",
			"/app/gudang_request",
			"/desk/gudang_settings",
			"/app/gudang_settings",
		):
			self.assertIn(f'"{legacy}"', js, f"Missing legacy redirect route {legacy}")
		hook_sources = {r["source"] for r in (getattr(hooks, "website_redirects", []) or [])}
		for app_route in ("/app/gudang", "/app/gudang_request", "/app/gudang_settings"):
			self.assertIn(app_route, hook_sources)

	def test_spa_built_assets_match_www_gudang_html(self):
		"""Built SPA references in www/gudang.html must exist in public/gudang/assets/."""
		html = (APP_DIR / "www" / "gudang.html").read_text(encoding="utf-8")
		assets_dir = APP_DIR / "public" / "gudang" / "assets"
		refs = re.findall(r"/assets/warehouse_app/gudang/assets/([^\"'\s>]+)", html)
		self.assertGreaterEqual(len(refs), 2, "Expected at least index JS and CSS refs in www/gudang.html")
		for filename in refs:
			self.assertTrue(
				(assets_dir / filename).is_file(),
				f"www/gudang.html references missing asset {filename} (rebuild with frontend npm run build)",
			)


class TestExecutableBehaviorInvariants(unittest.TestCase):
	"""Host-side unit tests for core domain contracts previously documented only in prose."""

	def test_www_gudang_role_gate(self):
		class _Redirect(Exception):
			pass

		fake_frappe = SimpleNamespace(
			Redirect=_Redirect,
			session=SimpleNamespace(user="Guest"),
			request=SimpleNamespace(path="/gudang/inventory"),
			local=SimpleNamespace(flags=SimpleNamespace(redirect_location=None)),
			get_roles=MagicMock(return_value=[]),
		)
		fake_sessions = SimpleNamespace(get_csrf_token=MagicMock(return_value="tok-123"))

		with patch.object(www_gudang, "frappe", fake_frappe), patch.dict(
			sys.modules, {"frappe.sessions": fake_sessions}
		):
			# 1. Guest redirects to login preserving deep link
			with self.assertRaises(_Redirect):
				www_gudang.get_context(SimpleNamespace())
			self.assertEqual(
				fake_frappe.local.flags.redirect_location,
				"/login?redirect-to=%2Fgudang%2Finventory",
			)

			# 2. Non-warehouse user redirects to /app
			fake_frappe.session.user = "mfg@example.com"
			fake_frappe.get_roles.return_value = ["Manufacturing User"]
			with self.assertRaises(_Redirect):
				www_gudang.get_context(SimpleNamespace())
			self.assertEqual(fake_frappe.local.flags.redirect_location, "/app")

			# 3. Stock User allowed with csrf_token & no_cache
			fake_frappe.session.user = "wh@example.com"
			fake_frappe.get_roles.return_value = ["Stock User"]
			ctx = www_gudang.get_context(SimpleNamespace())
			self.assertEqual(ctx.csrf_token, "tok-123")
			self.assertEqual(ctx.no_cache, 1)

	def test_gudang_settings_degrades_cleanly_without_production_app(self):
		fake_db = SimpleNamespace(
			exists=MagicMock(return_value=True),
			get_single_value=MagicMock(return_value=""),
		)
		fake_meta = SimpleNamespace(has_field=MagicMock(return_value=False))
		with patch.object(gudang_settings.frappe, "db", fake_db), patch.object(
			gudang_settings.frappe, "get_meta", MagicMock(return_value=fake_meta)
		):
			self.assertFalse(gudang_settings._handover_fields_available())
			self.assertEqual(gudang_settings.get_handover_settings(), {"source": "", "target": ""})

	def test_inventory_uom_item_se_and_pick_list_invariants(self):
		# W21: Item validation allows empty, stock_uom, and listed UOM; rejects unlisted
		item_ok = frappe._dict(name="ITEM-1", stock_uom="Pcs", uoms=[frappe._dict(uom="Pack")])
		item_ok[inventory_uom.ITEM_UOM_FIELD] = ""
		inventory_uom.validate_inventory_uom(item_ok, "validate")
		item_ok[inventory_uom.ITEM_UOM_FIELD] = "Pack"
		inventory_uom.validate_inventory_uom(item_ok, "validate")
		item_ok[inventory_uom.ITEM_UOM_FIELD] = "Box"
		with self.assertRaises(Exception):
			inventory_uom.validate_inventory_uom(item_ok, "validate")

		# W32: SE asymmetric rate rule (custom > 0 & basic <= 0 drives basic; custom 0 never zeroes basic)
		def _row(**kw):
			r = frappe._dict(kw)
			r.precision = lambda _f: 2
			r.set = lambda k, v: r.__setitem__(k, v)
			return r

		r1 = _row(conversion_factor=6, basic_rate=0, **{inventory_uom.SE_RATE_FIELD: 6000})
		r2 = _row(conversion_factor=6, basic_rate=1000, **{inventory_uom.SE_RATE_FIELD: 0})
		r3 = _row(conversion_factor=6, basic_rate=1000, **{inventory_uom.SE_RATE_FIELD: 9999})
		inventory_uom.compute_rate_per_uom(frappe._dict(items=[r1, r2, r3]), "validate")
		self.assertEqual(r1.basic_rate, 1000)
		self.assertEqual(r2.basic_rate, 1000)
		self.assertEqual(r2[inventory_uom.SE_RATE_FIELD], 6000)
		self.assertEqual(r3.basic_rate, 1000)  # native wins when both set
		self.assertEqual(r3[inventory_uom.SE_RATE_FIELD], 6000)

		# W31: Pick List clamps custom <= qty ONLY when pick_manually == 0; allows > qty when pick_manually == 1
		pl_auto_row = _row(
			item_code="ITEM-1", stock_uom="Pcs", uom="Pack", conversion_factor=6, qty=5, picked_qty=0,
			**{inventory_uom.PL_PICKED_FIELD: 8},
		)
		inventory_uom.apply_pl_inventory_uom(
			frappe._dict(pick_manually=0, locations=[pl_auto_row]), "before_validate"
		)
		self.assertEqual(pl_auto_row[inventory_uom.PL_PICKED_FIELD], 5)
		self.assertEqual(pl_auto_row.picked_qty, 30)

		pl_manual_row = _row(
			item_code="ITEM-1", stock_uom="Pcs", uom="Pack", conversion_factor=6, qty=5, picked_qty=0,
			**{inventory_uom.PL_PICKED_FIELD: 8},
		)
		inventory_uom.apply_pl_inventory_uom(
			frappe._dict(pick_manually=1, locations=[pl_manual_row]), "before_validate"
		)
		self.assertEqual(pl_manual_row[inventory_uom.PL_PICKED_FIELD], 8)
		self.assertEqual(pl_manual_row.picked_qty, 48)

	def test_pos_next_sr_uom_public_contract_pinned(self):
		"""pos_next imports sr_uom.resolve_factors and sr_uom.confirm_count_rows."""
		sig_rf = inspect.signature(sr_uom.resolve_factors)
		self.assertEqual(list(sig_rf.parameters.keys()), ["pairs"])
		sig_ccr = inspect.signature(sr_uom.confirm_count_rows)
		self.assertEqual(list(sig_ccr.parameters.keys()), ["doc"])

	def test_gudang_request_parse_filters_whitelist_and_like_wrapping(self):
		from datetime import datetime

		with patch.object(gudang_request, "get_datetime", side_effect=datetime.fromisoformat):
			parsed = gudang_request._parse_filters(
				json.dumps([
					{"field": "name", "operator": "like", "value": "MFG-WO"},
					{"field": "creation", "operator": "between", "value": ["2026-12-01", "2026-12-02"]},
				])
			)
		self.assertIn(["name", "like", "%MFG-WO%"], parsed)
		self.assertIn(["creation", ">=", datetime(2026, 12, 1, 0, 0, 0)], parsed)
		self.assertIn(["creation", "<=", datetime(2026, 12, 2, 23, 59, 59)], parsed)
		with self.assertRaises(Exception):
			gudang_request._parse_filters(json.dumps([{"field": "evil_sql_field", "operator": "=", "value": "1"}]))

	def test_sr_import_escapes_html_in_errors(self):
		"""W25/W26: file-sourced strings must be HTML-escaped in error messages."""
		with patch.object(sr_import, "escape_html", side_effect=lambda v: html.escape("" if v is None else str(v))), patch.object(
			sr_import.frappe, "get_all", MagicMock(return_value=[])
		), patch.object(
			sr_import.frappe.db, "get_value", MagicMock(return_value=None)
		), patch.object(sr_import.frappe, "get_cached_value", MagicMock(return_value=None)):
			with self.assertRaises(Exception) as ctx:
				sr_import.validate_count_rows(
					{
						"rows": [
							{
								"row_no": 2,
								"item_code": "<script>alert(1)</script>",
								"warehouse": "<b>WH</b>",
								"uom": "Pcs",
								"qty_after": 1,
								"rate_per_uom": None,
								"batch_no": None,
							}
						]
					},
					company="Test Co",
				)
		err_text = str(ctx.exception)
		self.assertNotIn("<script>", err_text)
		self.assertIn("&lt;script&gt;", err_text)


if __name__ == "__main__":
	unittest.main()
