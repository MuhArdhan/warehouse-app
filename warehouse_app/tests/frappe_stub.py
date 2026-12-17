# Copyright (c) 2026, Muhammad Yusuf Tri Daryanto and contributors
# License: MIT

"""Self-contained in-process Frappe/ERPNext test stub for standalone host tests.

Owned by warehouse_app so `./scripts/check.sh` runs identically in local dev,
isolated git worktrees, and CI without requiring sibling `production_app`.
"""

import html
import sys
from datetime import date, datetime, timedelta
from types import ModuleType
from unittest.mock import MagicMock


def _parse_date(val) -> date:
	if isinstance(val, datetime):
		return val.date()
	if isinstance(val, date):
		return val
	return date.fromisoformat(str(val)[:10])


def setup_frappe_stub():
	if "frappe" in sys.modules and hasattr(sys.modules["frappe"], "_is_test_stub"):
		return sys.modules["frappe"]

	def make_stub(name):
		if name in sys.modules:
			return sys.modules[name]
		m = ModuleType(name)
		m.__path__ = []
		sys.modules[name] = m
		return m

	f = make_stub("frappe")
	f._is_test_stub = True

	class ValidationError(Exception):
		pass

	class PermissionError(Exception):
		pass

	class QueryDeadlockError(Exception):
		pass

	f.ValidationError = ValidationError
	f.PermissionError = PermissionError
	f.QueryDeadlockError = QueryDeadlockError

	class DictLike(dict):
		def __getattr__(self, k):
			return self.get(k)

		def __setattr__(self, k, v):
			self[k] = v

		def __getattribute__(self, k):
			if k != "__dict__" and dict.__contains__(self, k):
				return dict.__getitem__(self, k)
			return super().__getattribute__(k)

	f._dict = DictLike
	f._ = lambda msg, *args: msg if not args else msg.format(*args)
	f.bold = lambda msg: msg
	f.whitelist = lambda *args, **kwargs: (args[0] if args and callable(args[0]) else (lambda fn: fn))

	def _throw(msg, exc=ValidationError):
		raise exc(str(msg))

	f.throw = MagicMock(side_effect=_throw)
	f.logger = MagicMock()
	f.session = DictLike(user="Administrator")
	f.has_permission = MagicMock(return_value=True)
	f.get_roles = MagicMock(return_value=["Stock User", "Stock Manager", "Manufacturing User"])

	f.db = MagicMock()
	f.db.get_single_value = MagicMock(return_value=None)
	f.db.get_value = MagicMock(return_value=None)

	def _default_sql(query, values=None, as_dict=False, as_list=False):
		q = str(query)
		if "sum(" in q.lower() and not as_dict and not as_list and "group by" not in q.lower():
			return [(0.0,)]
		return []

	f.db.sql = MagicMock(side_effect=_default_sql)
	f.db.has_column = MagicMock(return_value=True)
	f.db.exists = MagicMock(return_value=True)
	f.db.set_value = MagicMock()
	f.db.commit = MagicMock()
	f.db.rollback = MagicMock()

	f.get_all = MagicMock(return_value=[])
	f.get_list = MagicMock(return_value=[])
	f.get_doc = MagicMock()
	f.new_doc = MagicMock()
	f.get_meta = MagicMock()
	f.get_cached_value = MagicMock(return_value=None)

	fu = make_stub("frappe.utils")
	fu.cint = lambda v, d=0: int(v) if v is not None and not isinstance(v, bool) and str(v).isdigit() else (int(v) if isinstance(v, bool) else d)
	fu.flt = lambda v, p=None: float(v or 0)
	fu.cstr = lambda v: "" if v is None else str(v)
	fu.escape_html = lambda v: html.escape("" if v is None else str(v))
	fu.getdate = _parse_date
	fu.get_datetime = MagicMock(side_effect=lambda v: datetime.fromisoformat(str(v)))
	fu.now_datetime = MagicMock()
	fu.nowdate = lambda: "2026-12-17"
	fu.nowtime = lambda: "10:00:00"
	fu.add_days = MagicMock(side_effect=lambda d, n: _parse_date(d) + timedelta(days=int(n)))
	fu.now = MagicMock()
	fu.get_link_to_form = MagicMock(return_value="")
	f.utils = fu

	fd = make_stub("frappe.defaults")
	fd.get_user_default = MagicMock(return_value=None)
	fd.set_user_default = MagicMock()

	make_stub("erpnext")
	make_stub("erpnext.stock")
	make_stub("erpnext.stock.doctype")

	make_stub("erpnext.stock.doctype.batch")
	ensdbb = make_stub("erpnext.stock.doctype.batch.batch")
	ensdbb.get_batch_qty = MagicMock(return_value=0)

	make_stub("erpnext.stock.doctype.serial_and_batch_bundle")
	ensd_sbbb = make_stub("erpnext.stock.doctype.serial_and_batch_bundle.serial_and_batch_bundle")
	ensd_sbbb.get_available_batches = MagicMock(return_value=[])
	ensd_sbbb.get_stock_ledgers_batches = MagicMock(return_value=[])
	ensd_sbbb.update_available_batches = MagicMock()

	make_stub("erpnext.stock.doctype.material_request")
	ensd_mrmr = make_stub("erpnext.stock.doctype.material_request.material_request")
	ensd_mrmr.make_stock_entry = MagicMock()

	return f


setup_frappe_stub()
