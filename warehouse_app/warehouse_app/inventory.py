# Copyright (c) 2026, Muhammad Yusuf Tri Daryanto
# License: MIT

# W40 — halaman Inventory SPA (/gudang/inventory). Read-only atas ledger
# native: Stock Ledger Entry (SLE) + Bin; nol tabel baru.
#
# - Semua query server-side + cursor pagination (keyset, tanpa OFFSET);
#   halaman diambil dengan deferred join (pilih s.name dulu, baru join
#   detail utk <= page_len baris). Klien hanya menyimpan cursor terakhir
#   dan meminta halaman berikutnya (Load more).
# - Qty ditampilkan dalam Default Inventory UOM item (W21,
#   custom_default_inventory_unit_of_measure): qty / conversion_factor dari
#   tabel UOM Conversion item; tanpa default / tanpa faktor -> stock UOM, faktor 1.
#   Nilai Rp tidak dikonversi.
# - Perubahan qty per SLE: Stock Reconciliation non-batch menyimpan
#   actual_qty = 0 dengan qty_after_transaction absolut, jadi perubahannya =
#   qty_after - qty_after SLE sebelumnya (pola report Stock Ledger native).
# - Permission: read Stock Ledger Entry / Bin wajib; User Permission
#   Warehouse/Company user ditegakkan manual karena query memakai SQL mentah.

import json

import frappe
from frappe.utils import add_days, cint, flt, getdate

PAGE_SIZES = (20, 50, 100)

SLE = "`tabStock Ledger Entry`"

# UOM inventaris per item; dipakai sebagai potongan JOIN + kolom SELECT.
UOM_JOIN = """
	join `tabItem` i on i.name = s.item_code
	left join `tabUOM Conversion Detail` u
		on u.parent = i.name and u.uom = i.custom_default_inventory_unit_of_measure
		and i.custom_default_inventory_unit_of_measure != i.stock_uom
"""
UOM_COLS = """
	if(u.conversion_factor > 0, u.conversion_factor, 1) as factor,
	if(u.conversion_factor > 0, u.uom, i.stock_uom) as uom
"""

# Perubahan qty satu SLE (lihat catatan Stock Reconciliation di atas).
# ponytail: subquery berkorelasi — hanya dievaluasi utk baris halaman aktif
# (deferred join), memakai index item_code+warehouse+posting_datetime+creation.
QTY_CHANGE = f"""
	if(s.voucher_type = 'Stock Reconciliation' and s.actual_qty = 0,
		s.qty_after_transaction - ifnull((
			select p.qty_after_transaction from {SLE} p
			where p.item_code = s.item_code and p.warehouse = s.warehouse
				and p.is_cancelled = 0
				and (p.posting_datetime < s.posting_datetime
					or (p.posting_datetime = s.posting_datetime and p.creation < s.creation))
			order by p.posting_datetime desc, p.creation desc limit 1
		), 0),
		s.actual_qty)
"""

def _page_len(page_len):
	page_len = cint(page_len)
	return page_len if page_len in PAGE_SIZES else PAGE_SIZES[0]

def _cursor_encode(parts):
	return json.dumps(list(parts), separators=(",", ":"))

def _cursor_decode(cursor, expected):
	"""Cursor buram dari klien = JSON array kunci baris terakhir. Rusak ->
	ditolak eksplisit, bukan diam-diam mengulang dari awal."""
	try:
		parts = json.loads(cursor)
	except (TypeError, ValueError):
		frappe.throw("Invalid pagination cursor")
	if not isinstance(parts, list) or len(parts) != expected or not all(isinstance(p, str) for p in parts):
		frappe.throw("Invalid pagination cursor")
	return parts

def _sle_filters(
	from_date=None, to_date=None, warehouse=None, item=None, item_group=None, item_code=None,
	search=None, search_by="name", company=None,
):
	"""WHERE atas alias s (SLE) + i (Item). Kembali (sql, values, butuh_join_item).
	item = cari (like kode/nama); item_code = satu item persis (modal detail);
	search = kotak cari toolbar per kolom search_by (lihat SEARCH_BY)."""
	conds = ["s.is_cancelled = 0"]
	values = {}
	if item_code:
		conds.append("s.item_code = %(item_code)s")
		values["item_code"] = item_code
	if from_date:
		conds.append("s.posting_datetime >= %(from_dt)s")
		values["from_dt"] = str(getdate(from_date))
	if to_date:
		# batas atas eksklusif hari berikutnya: posting_time punya mikrodetik
		conds.append("s.posting_datetime < %(to_dt)s")
		values["to_dt"] = str(add_days(getdate(to_date), 1))
	if warehouse:
		conds.append("s.warehouse = %(warehouse)s")
		values["warehouse"] = warehouse
	if company:
		conds.append("s.company = %(company)s")
		values["company"] = company
	need_item = False
	if item and str(item).strip():
		conds.append("(s.item_code like %(item)s or i.item_name like %(item)s)")
		values["item"] = f"%{str(item).strip()}%"
		need_item = True
	if item_group:
		lft, rgt = frappe.db.get_value("Item Group", item_group, ["lft", "rgt"]) or (0, 0)
		conds.append(
			"i.item_group in (select name from `tabItem Group` where lft >= %(ig_lft)s and rgt <= %(ig_rgt)s)"
		)
		values.update(ig_lft=lft, ig_rgt=rgt)
		need_item = True
	if search and str(search).strip():
		conds.append(f"{SEARCH_BY.get(search_by, SEARCH_BY['name'])} like %(search)s")
		values["search"] = f"%{str(search).strip()}%"
		need_item = True
	_apply_user_permissions(conds, values, {"Warehouse": "s.warehouse", "Company": "s.company"})
	return " and ".join(conds), values, need_item

def _apply_user_permissions(conds, values, columns):
	user_perms = frappe.permissions.get_user_permissions(frappe.session.user)
	for doctype, column in columns.items():
		allowed = sorted({p.get("doc") for p in user_perms.get(doctype, []) if p.get("doc")})
		if allowed:
			key = "up_" + doctype.lower()
			conds.append(f"{column} in %({key})s")
			values[key] = tuple(allowed)

@frappe.whitelist()
def stock_cards(
	from_date=None,
	to_date=None,
	warehouse=None,
	item=None,
	item_group=None,
	item_code=None,
	search=None,
	search_by="name",
	page_len=20,
	company=None,
	cursor=None,
):
	"""Tab Stock Cards + tabel modal detail: satu baris = satu SLE, terbaru dulu.
	Cursor pagination: kirim cursor halaman sebelumnya utk halaman berikutnya;
	balasan membawa next_cursor (null bila habis)."""
	frappe.has_permission("Stock Ledger Entry", "read", throw=True)
	rows, next_cursor = _stock_cards(
		(from_date, to_date, warehouse, item, item_group, item_code, search, search_by, company),
		_page_len(page_len),
		_cursor_decode(cursor, 3) if cursor else None,
	)
	return {"rows": rows, "next_cursor": next_cursor, "has_next": next_cursor is not None}

def _stock_cards(filter_args, limit, cursor=None):
	where, values, need_item = _sle_filters(*filter_args)
	item_join = "join `tabItem` i on i.name = s.item_code" if need_item else ""

	if cursor:
		where += " and (s.posting_datetime, s.creation, s.name) < (%(cur_dt)s, %(cur_cr)s, %(cur_name)s)"
		values.update(cur_dt=cursor[0], cur_cr=cursor[1], cur_name=cursor[2])

	# +1 baris utk tahu masih ada halaman berikutnya tanpa COUNT(*).
	values.update(limit=limit + 1)
	rows = frappe.db.sql(
		f"""
		select s.name, s.item_code, i.item_name, s.warehouse, s.company, s.posting_datetime, s.creation,
			s.voucher_type, s.voucher_no, s.voucher_detail_no, s.qty_after_transaction, s.stock_value,
			s.stock_value_difference, {QTY_CHANGE} as qty_change, {UOM_COLS}
		from (
			select s.name from {SLE} s {item_join}
			where {where}
			order by s.posting_datetime desc, s.creation desc, s.name desc
			limit %(limit)s
		) pg
		join {SLE} s on s.name = pg.name
		{UOM_JOIN}
		order by s.posting_datetime desc, s.creation desc, s.name desc
		""",
		values,
		as_dict=True,
	)
	has_next = len(rows) > limit
	rows = rows[:limit]
	if not rows:
		return [], None
	remarks = _voucher_remarks(rows)
	parties = _counterparties(rows)
	out = []
	for r in rows:
		f = r.factor
		out.append(
			{
				"name": r.name,
				"item_code": r.item_code,
				"item_name": r.item_name,
				"warehouse": r.warehouse,
				"company": r.company,
				"posting_datetime": str(r.posting_datetime),
				"voucher_type": r.voucher_type,
				"voucher_no": r.voucher_no,
				"uom": r.uom,
				"qty_before": (r.qty_after_transaction - r.qty_change) / f,
				"qty_in": r.qty_change / f if r.qty_change > 0 else None,
				"qty_out": -r.qty_change / f if r.qty_change < 0 else None,
				"qty_after": r.qty_after_transaction / f,
				"value_before": r.stock_value - r.stock_value_difference,
				"value_change": r.stock_value_difference,
				"value_after": r.stock_value,
				"remarks": remarks.get((r.voucher_type, r.voucher_no)),
				"counterparty": parties.get(r.name),
			}
		)
	last = rows[-1]
	next_cursor = (
		_cursor_encode([str(last.posting_datetime), str(last.creation), last.name]) if has_next else None
	)
	return out, next_cursor

# voucher_type -> (child doctype, kolom gudang lawan, kolom nama pihak)
PARTY_SRC = {
	"Delivery Note": ("Delivery Note Item", "target_warehouse", "customer_name"),
	"Sales Invoice": ("Sales Invoice Item", "target_warehouse", "customer_name"),
	"POS Invoice": ("POS Invoice Item", "target_warehouse", "customer_name"),
	"Purchase Receipt": ("Purchase Receipt Item", "from_warehouse", "supplier_name"),
	"Purchase Invoice": ("Purchase Invoice Item", "from_warehouse", "supplier_name"),
}

def _counterparties(rows):
	"""Lawan transaksi per SLE: gudang tujuan/asal, customer/supplier, dan
	company lain (transfer antar-company). Satu query per voucher_type."""
	by_type = {}
	for r in rows:
		if r.voucher_detail_no:
			by_type.setdefault(r.voucher_type, []).append(r)
	out = {}
	for vt, sles in by_type.items():
		detail_nos = tuple({r.voucher_detail_no for r in sles})
		if vt == "Stock Entry":
			src = frappe.db.sql(
				"select name, s_warehouse, t_warehouse from `tabStock Entry Detail` where name in %(n)s",
				{"n": detail_nos},
				as_dict=True,
			)
			src = {d.name: d for d in src}
			for r in sles:
				d = src.get(r.voucher_detail_no)
				wh = d and (d.t_warehouse if r.qty_change < 0 else d.s_warehouse)
				if wh and wh != r.warehouse:
					out[r.name] = {"dir": "to" if r.qty_change < 0 else "from", "warehouse": wh}
			continue
		if vt not in PARTY_SRC:
			continue
		child, wh_col, party_col = PARTY_SRC[vt]
		cmeta, pmeta = frappe.get_meta(child), frappe.get_meta(vt)
		col = lambda meta, alias, f: f"{alias}.{f}" if meta.has_field(f) else "null"
		src = frappe.db.sql(
			f"""select d.name, d.warehouse, {col(cmeta, 'd', wh_col)} as other_wh,
				{col(pmeta, 'p', party_col)} as party, {col(pmeta, 'p', 'represents_company')} as company
			from `tab{child}` d join `tab{vt}` p on p.name = d.parent
			where d.name in %(n)s""",
			{"n": detail_nos},
			as_dict=True,
		)
		src = {d.name: d for d in src}
		for r in sles:
			d = src.get(r.voucher_detail_no)
			if not d:
				continue
			# transfer internal membuat SLE di dua gudang; sisi gudang lawan menunjuk balik ke gudang item
			wh = d.warehouse if d.other_wh == r.warehouse else d.other_wh
			out[r.name] = {
				"dir": "to" if r.qty_change < 0 else "from",
				"warehouse": wh,
				"party": d.party,
				# customer internal biasanya bernama sama dgn company yang diwakilinya
				"company": d.company if d.company != d.party else None,
			}
	return out

def _counterparty_text(cp):
	if not cp:
		return ""
	parts = [cp.get("warehouse"), cp.get("party"), cp.get("company")]
	return ("To: " if cp["dir"] == "to" else "From: ") + " · ".join(p for p in parts if p)

# Nama bulan Indonesia: remarks gudang dibaca operator, bukan UI ber-locale.
MONTHS_ID = (
	"Januari", "Februari", "Maret", "April", "Mei", "Juni",
	"Juli", "Agustus", "September", "Oktober", "November", "Desember",
)

def _adonan_text(values):
	"""Nomor adonan -> ringkas: 1,2,3,5 -> '1-3, 5' (0 = kosong, dibuang)."""
	nums = sorted({cint(v) for v in values if cint(v) > 0})
	if not nums:
		return ""
	parts, start, prev = [], nums[0], nums[0]
	for n in nums[1:]:
		if n == prev + 1:
			prev = n
			continue
		parts.append(str(start) if start == prev else f"{start}-{prev}")
		start = prev = n
	parts.append(str(start) if start == prev else f"{start}-{prev}")
	return ", ".join(parts)

def _production_remark_label(item_name, prod_date, adonan):
	"""'{item} Produksi {d Bulan yyyy} (Adon {n})' — contoh:
	'Dough Keju Produksi 1 Desember 2026 (Adon 2)'. Tanpa tanggal, kata
	'Produksi' dilepas; tanpa item, label dimulai dari tanggal."""
	date = getdate(prod_date) if prod_date else None
	label = item_name or ""
	if date:
		when = f"{date.day} {MONTHS_ID[date.month - 1]} {date.year}"
		label = f"{label} Produksi {when}".strip() if label else when
	adonan_text = _adonan_text(adonan)
	return f"{label} (Adon {adonan_text})" if adonan_text else label

def _production_rows(names):
	"""Baris Work Order di balik Stock Entry produksi/serah terima:
	(SE, item_code, item_name, tanggal produksi, adonan). Satu SE bisa memuat
	banyak WO."""
	if not names:
		return []
	return frappe.db.sql(
		"""
		select se.name, i.item_code, i.item_name,
			coalesce(date(wo.planned_start_date), date(se.posting_date)) prod_date,
			wo.custom_adonan_ke adonan
		from `tabStock Entry` se
		join `tabStock Entry Detail` sed on sed.parent = se.name
		join `tabMaterial Request Item` mri on mri.name = sed.material_request_item
		join `tabWork Order` wo on wo.name = mri.custom_work_order
		join `tabItem` i on i.name = wo.production_item
		where se.name in %(names)s and se.purpose = 'Material Transfer'
		union
		select se.name, i.item_code, i.item_name,
			coalesce(date(wo.planned_start_date), date(se.posting_date)),
			wo.custom_adonan_ke
		from `tabStock Entry` se
		join `tabWork Order` wo on wo.name = se.work_order
		join `tabItem` i on i.name = wo.production_item
		where se.name in %(names)s and se.purpose = 'Manufacture'
		""",
		{"names": tuple(names)},
		as_dict=True,
	)

def _production_remarks(names):
	"""Remarks turunan Work Order per Stock Entry: item + tanggal produksi +
	nomor adonan. Satu SE bisa berisi beberapa WO/adonan per item+tanggal."""
	groups = {}
	for r in _production_rows(names):
		groups.setdefault(r.name, {}).setdefault((r.prod_date, r.item_name), []).append(r.adonan)
	return {
		name: "; ".join(
			_production_remark_label(item, prod_date, adonan)
			for (prod_date, item), adonan in by_item.items()
		)
		for name, by_item in groups.items()
	}

def _voucher_remarks(rows):
	"""Remarks dokumen sumber, satu query per voucher_type di halaman ini.
	Stock Entry produksi/serah terima memakai remarks turunan Work Order
	(item + tanggal produksi + adonan) — dokumennya sendiri sering kosong."""
	by_type = {}
	for r in rows:
		by_type.setdefault(r.voucher_type, set()).add(r.voucher_no)
	out = {}
	for vt, names in by_type.items():
		if not frappe.get_meta(vt).has_field("remarks"):
			continue
		for d in frappe.get_all(vt, filters={"name": ("in", list(names))}, fields=["name", "remarks"]):
			# ERPNext mengisi "No Remarks" sebagai default di beberapa doctype
			if d.remarks and d.remarks.strip() != "No Remarks":
				out[(vt, d.name)] = d.remarks.strip()
	for name, remark in _production_remarks(by_type.get("Stock Entry") or set()).items():
		# Produksi/serah terima: label WO (item + tanggal + adonan) adalah
		# identitas yang dicari operator, jadi menang atas remarks dokumen.
		out[("Stock Entry", name)] = remark
	return out

SEARCH_BY = {"name": "i.item_name", "sku": "s.item_code", "item_group": "i.item_group"}

@frappe.whitelist()
def movements(
	from_date=None,
	to_date=None,
	warehouse=None,
	item=None,
	item_group=None,
	item_code=None,
	search=None,
	search_by="name",
	page_len=20,
	company=None,
	cursor=None,
):
	"""Tab Inventory Movements: satu baris = item+gudang dalam periode.

	Perubahan per SLE (dq/dv) = selisih qty_after_transaction/stock_value dari
	SLE sebelumnya pada item+gudang yang sama (window LAG) — otomatis benar
	utk Stock Reconciliation. Beginning = jumlah dq/dv sebelum from_date
	(= saldo SLE terakhir sebelum periode), IN/OUT = dq/dv positif/negatif
	dalam periode, Ending = jumlah semua (= saldo SLE terakhir periode).

	Cursor pagination atas urutan (item_code, warehouse) agregat; totals tetap
	dihitung atas semua baris agregat."""
	frappe.has_permission("Stock Ledger Entry", "read", throw=True)
	page_len = _page_len(page_len)
	agg = _movement_agg(from_date, to_date, warehouse, item, item_group, item_code, search, search_by, company)
	totals = {
		"begin_value": sum(r.bv for r in agg),
		"in_value": sum(r.iv for r in agg),
		"out_value": sum(r.ov for r in agg),
		"end_value": sum(r.ev for r in agg),
	}
	total = len(agg)
	key = _cursor_decode(cursor, 2) if cursor else None
	if key:
		agg = [r for r in agg if (r.item_code, r.warehouse) > (key[0], key[1])]
	chunk = agg[:page_len]
	next_cursor = (
		_cursor_encode([chunk[-1].item_code, chunk[-1].warehouse]) if len(agg) > page_len and chunk else None
	)
	rows = _movement_rows(chunk)
	remarks = _movement_remarks(rows, from_date, to_date)
	for row in rows:
		row["remarks"] = remarks.get((row["item_code"], row["warehouse"]))
	return {
		"rows": rows,
		"total": total,
		"totals": totals,
		"next_cursor": next_cursor,
		"has_next": next_cursor is not None,
	}

def _movement_remarks(chunk, from_date, to_date):
	"""Remarks produksi per item+gudang utk baris Movements yang tampil.
	Semua Stock Entry dalam periode digabung per item+tanggal produksi lalu
	nomor adonannya diringkas — satu adonan dihitung sekali walau item itu
	punya beberapa baris SLE."""
	if not chunk:
		return {}
	conds = ["s.is_cancelled = 0", "s.voucher_type = 'Stock Entry'"]
	values = {
		"codes": tuple({r["item_code"] for r in chunk}),
		"whs": tuple({r["warehouse"] for r in chunk}),
	}
	conds += ["s.item_code in %(codes)s", "s.warehouse in %(whs)s"]
	if from_date:
		conds.append("s.posting_datetime >= %(from_dt)s")
		values["from_dt"] = str(getdate(from_date))
	if to_date:
		conds.append("s.posting_datetime < %(to_dt)s")
		values["to_dt"] = str(add_days(getdate(to_date), 1))
	sles = frappe.db.sql(
		f"""select distinct s.item_code, s.warehouse, s.voucher_no
			from {SLE} s where {" and ".join(conds)}""",
		values,
		as_dict=True,
	)
	if not sles:
		return {}
	# satu SE bisa menyentuh beberapa item; pasangkan per (SE, item)
	targets = {(r.voucher_no, r.item_code): (r.item_code, r.warehouse) for r in sles}
	item_names = {r["item_code"]: r.get("item_name") for r in chunk}
	groups = {}
	for r in _production_rows({r.voucher_no for r in sles}):
		target = targets.get((r.name, r.item_code))
		if target:
			groups.setdefault(target, {}).setdefault(r.prod_date, []).append(r.adonan)
	out = {}
	for key, by_date in groups.items():
		# baris Movements adalah agregat periode: tandai asal terbaru saja,
		# sisanya sebagai hitungan supaya satu baris tidak menumpuk puluhan label
		ordered = sorted(by_date.items(), key=lambda kv: str(kv[0]), reverse=True)
		prod_date, adonan = ordered[0]
		label = _production_remark_label(item_names.get(key[0]), prod_date, adonan)
		if len(ordered) > 1:
			label += f" (+{len(ordered) - 1} tanggal lain)"
		out[key] = label
	return out

def _movement_agg(from_date, to_date, warehouse, item, item_group, item_code, search, search_by, company=None, include_zero=False):
	"""Agregat mentah per item+gudang (qty stock UOM), urut BINARY item_code,
	warehouse — urutan byte sama dengan perbandingan string Python utk cursor
	(kolasi SQL biasa case-insensitive bisa melompati baris). include_zero:
	pertahankan pasangan berdelta nol semua (kontrak Balance historis)."""
	from_dt = str(getdate(from_date)) if from_date else "1900-01-01"
	# history sebelum periode tetap discan (Beginning), jadi from_date tak masuk WHERE
	where, values, _ = _sle_filters(
		None, to_date, warehouse, item, item_group, item_code, search, search_by, company
	)
	values["from"] = from_dt

	is_in = "(dq > 0 or (dq = 0 and dv > 0))"
	is_out = "(dq < 0 or (dq = 0 and dv < 0))"
	having = "" if include_zero else "having bq or bv or iq or iv or oq or ov"
	# ponytail: hasil agregat (<= jumlah Bin, ~3rb) diurut+dipaging di Python agar
	# window ~1 dtk @100rb SLE cukup jalan sekali utk rows+count+total; pindah ke
	# tabel ringkasan per periode bila Bin menembus ratusan ribu.
	return frappe.db.sql(
		f"""
		select item_code, warehouse, company,
			sum(if(pdt < %(from)s, dq, 0)) bq, sum(if(pdt < %(from)s, dv, 0)) bv,
			sum(if(pdt >= %(from)s and {is_in}, dq, 0)) iq,
			sum(if(pdt >= %(from)s and {is_in}, dv, 0)) iv,
			sum(if(pdt >= %(from)s and {is_out}, -dq, 0)) oq,
			sum(if(pdt >= %(from)s and {is_out}, -dv, 0)) ov,
			sum(dq) eq, sum(dv) ev
		from (
			select s.item_code, s.warehouse, wh.company, s.posting_datetime pdt,
				s.qty_after_transaction - ifnull(lag(s.qty_after_transaction) over w, 0) dq,
				s.stock_value - ifnull(lag(s.stock_value) over w, 0) dv
			from {SLE} s join `tabItem` i on i.name = s.item_code
			join `tabWarehouse` wh on wh.name = s.warehouse
			where {where}
			window w as (partition by s.item_code, s.warehouse order by s.posting_datetime, s.creation)
		) x
		group by item_code, warehouse, company
		{having}
		order by binary item_code, binary warehouse
		""",
		values,
		as_dict=True,
	)

def _movement_rows(chunk):
	"""Agregat -> baris tampilan (nama item + qty dalam UOM inventaris)."""
	info = {}
	if chunk:
		info = {
			r.item_code: r
			for r in frappe.db.sql(
				f"""
				select i.name as item_code, i.item_name, i.item_group, {UOM_COLS}
				from `tabItem` i
				left join `tabUOM Conversion Detail` u
					on u.parent = i.name and u.uom = i.custom_default_inventory_unit_of_measure
					and i.custom_default_inventory_unit_of_measure != i.stock_uom
				where i.name in %(codes)s
				""",
				{"codes": tuple({r.item_code for r in chunk})},
				as_dict=True,
			)
		}
	rows = []
	for r in chunk:
		meta = info.get(r.item_code) or frappe._dict(item_name=r.item_code, uom="", factor=1)
		f = meta.factor
		rows.append(
			{
				"item_code": r.item_code,
				"item_name": meta.item_name,
				"item_group": meta.get("item_group"),
				"factor": f,
				"warehouse": r.warehouse,
				"company": r.company,
				"uom": meta.uom,
				"begin_qty": r.bq / f,
				"begin_value": r.bv,
				"in_qty": r.iq / f,
				"in_value": r.iv,
				"out_qty": r.oq / f,
				"out_value": r.ov,
				"end_qty": r.eq / f,
				"end_value": r.ev,
			}
		)
	return rows

BALANCE_QTY = ("actual_qty", "reserved_qty", "projected_qty")

@frappe.whitelist()
def stock_balance(
	warehouse=None, item=None, item_group=None, search=None, search_by="name", page_len=20,
	company=None, from_date=None, to_date=None, cursor=None,
):
	"""Tab Stock Balance: saldo per item+gudang dalam Default Inventory UOM
	(fallback stock UOM), termasuk pasangan yang saldonya 0 tapi pernah punya
	ledger (default report native). Tanpa to_date lampau = saldo Bin sekarang;
	to_date < hari ini = saldo per tanggal dari ledger (qty/nilai = saldo SLE
	terakhir s.d. akhir to_date; from_date diabaikan di tab ini, Reserved/
	Projected tak punya riwayat -> null). Cursor pagination (item_code,
	warehouse)."""
	frappe.has_permission("Bin", "read", throw=True)
	rows, next_cursor, total, total_value = _stock_balance(
		(warehouse, item, item_group, search, search_by, company, from_date, to_date),
		_page_len(page_len),
		_cursor_decode(cursor, 2) if cursor else None,
	)
	return {
		"rows": rows,
		"total": total,
		"totals": {"stock_value": total_value},
		"next_cursor": next_cursor,
		"has_next": next_cursor is not None,
	}

def _stock_balance(filter_args, limit, cursor=None):
	warehouse, item, item_group, search, search_by, company = filter_args[:6]
	# from_date sengaja tak dipakai di tab ini: saldo per tanggal hanya butuh
	# batas atas (to_date). Diterima agar kontrak filter seragam antar-tab.
	from_date = filter_args[6] if len(filter_args) > 6 else None
	to_date = filter_args[7] if len(filter_args) > 7 else None
	if to_date and getdate(to_date) < getdate(frappe.utils.nowdate()):
		return _stock_balance_asof(
			warehouse, item, item_group, search, search_by, company, to_date, limit, cursor
		)
	# Sertakan pasangan item+gudang yang pernah punya ledger walau saldonya
	# kini 0 — default "Include Zero Stock Items" report Stock Balance native,
	# supaya item tidak "hilang" begitu stok habis. Bin menyimpan ribuan baris
	# 0 tanpa riwayat ledger (sisa restore), jadi syaratnya EXISTS ke SLE.
	conds, values = [
		"""(b.actual_qty != 0 or exists (
			select 1 from `tabStock Ledger Entry` s
			where s.item_code = b.item_code and s.warehouse = b.warehouse and s.is_cancelled = 0
		))"""
	], {}
	if warehouse:
		conds.append("b.warehouse = %(warehouse)s")
		values["warehouse"] = warehouse
	if company:
		conds.append("w.company = %(company)s")
		values["company"] = company
	if item and str(item).strip():
		conds.append("(b.item_code like %(item)s or i.item_name like %(item)s)")
		values["item"] = f"%{str(item).strip()}%"
	if item_group:
		lft, rgt = frappe.db.get_value("Item Group", item_group, ["lft", "rgt"]) or (0, 0)
		conds.append(
			"i.item_group in (select name from `tabItem Group` where lft >= %(ig_lft)s and rgt <= %(ig_rgt)s)"
		)
		values.update(ig_lft=lft, ig_rgt=rgt)
	if search and str(search).strip():
		col = SEARCH_BY.get(search_by, SEARCH_BY["name"]).replace("s.", "b.")
		conds.append(f"{col} like %(search)s")
		values["search"] = f"%{str(search).strip()}%"
	_apply_user_permissions(conds, values, {"Warehouse": "b.warehouse", "Company": "w.company"})
	where = " and ".join(conds)
	frm = f"""from `tabBin` b join `tabWarehouse` w on w.name = b.warehouse {UOM_JOIN.replace("s.item_code", "b.item_code")}"""

	# Total atas semua baris terfilter — dihitung sebelum kondisi cursor.
	total, total_value = frappe.db.sql(
		f"select count(*), ifnull(sum(b.stock_value), 0) {frm} where {where}", values
	)[0]
	if cursor:
		conds.append("(b.item_code, b.warehouse) > (%(cur_item)s, %(cur_wh)s)")
		values.update(cur_item=cursor[0], cur_wh=cursor[1])
		where = " and ".join(conds)
	# +1 baris utk has_next tanpa mengubah total di atas.
	values.update(limit=limit + 1)
	rows = frappe.db.sql(
		f"""select b.item_code, i.item_name, i.item_group, b.warehouse, w.company, {UOM_COLS},
			b.actual_qty, b.reserved_qty, b.projected_qty, b.valuation_rate, b.stock_value
		{frm} where {where} order by b.item_code, b.warehouse limit %(limit)s""",
		values,
		as_dict=True,
	)
	has_next = len(rows) > limit
	rows = rows[:limit]
	for r in rows:
		for k in BALANCE_QTY:
			r[k] = flt(r[k]) / flt(r.factor)
		r.valuation_rate = flt(r.valuation_rate) * flt(r.factor)
	next_cursor = _cursor_encode([rows[-1].item_code, rows[-1].warehouse]) if has_next and rows else None
	return rows, next_cursor, total, total_value

def _last_valuation_rates(rows, to_date):
	"""valuation_rate (per stock UOM) dari SLE terakhir <= to_date per pasangan
	item+gudang, utk baris halaman aktif saja.
	ponytail: scan SLE item+gudang di halaman (≤ page_len pasangan, terindeks
	item_code); bila berat, ganti window per pasangan."""
	if not rows:
		return {}
	pairs = {(r["item_code"], r["warehouse"]) for r in rows}
	found = frappe.db.sql(
		f"""select s.item_code, s.warehouse, s.valuation_rate from {SLE} s
		where s.is_cancelled = 0 and s.posting_datetime < %(cutoff)s
			and s.item_code in %(codes)s and s.warehouse in %(whs)s
		order by s.posting_datetime desc, s.creation desc""",
		{
			"cutoff": str(add_days(getdate(to_date), 1)),
			"codes": tuple({p[0] for p in pairs}),
			"whs": tuple({p[1] for p in pairs}),
		},
		as_dict=True,
	)
	out = {}
	for r in found:
		key = (r.item_code, r.warehouse)
		if key in pairs:
			out.setdefault(key, r.valuation_rate)
	return out

def _stock_balance_asof(warehouse, item, item_group, search, search_by, company, to_date, limit, cursor):
	"""Saldo per tanggal: Ending agregat movements (from_date = awal sejarah)
	s.d. akhir to_date; Reserved/Projected tak punya riwayat -> None.
	Jalur ini membaca ledger, jadi wajib izin baca SLE di samping izin Bin
	(endpoint) — role pembaca Bin saja tidak boleh melihat riwayat saldo."""
	frappe.has_permission("Stock Ledger Entry", "read", throw=True)
	agg = _movement_agg(
		None, to_date, warehouse, item, item_group, None, search, search_by, company, include_zero=True
	)
	total, total_value = len(agg), sum(r.ev for r in agg)
	if cursor:
		agg = [r for r in agg if (r.item_code, r.warehouse) > (cursor[0], cursor[1])]
	chunk = agg[:limit]
	next_cursor = (
		_cursor_encode([chunk[-1].item_code, chunk[-1].warehouse]) if len(agg) > limit and chunk else None
	)
	rows = _movement_rows(chunk)
	rates = _last_valuation_rates(rows, to_date)
	out = [
		{
			"item_code": r["item_code"],
			"item_name": r["item_name"],
			"item_group": r.get("item_group"),
			"warehouse": r["warehouse"],
			"company": r["company"],
			"uom": r["uom"],
			"factor": r["factor"],
			"actual_qty": r["end_qty"],
			"reserved_qty": None,
			"projected_qty": None,
			"valuation_rate": flt(rates.get((r["item_code"], r["warehouse"]))) * flt(r["factor"]),
			"stock_value": r["end_value"],
		}
		for r in rows
	]
	return out, next_cursor, total, total_value

@frappe.whitelist()
def inventory_info(item_code, warehouse):
	"""Accordion "Inventory Information" di modal detail: master item + Bin saat ini."""
	frappe.has_permission("Stock Ledger Entry", "read", throw=True)
	conds, values = ["b.item_code = %(item)s", "b.warehouse = %(wh)s"], {"item": item_code, "wh": warehouse}
	_apply_user_permissions(conds, values, {"Warehouse": "b.warehouse", "Company": "w.company"})
	info = frappe.db.sql(
		f"""
		select i.item_name, i.item_group, i.stock_uom, i.description, {UOM_COLS},
			b.actual_qty, b.reserved_qty, b.projected_qty, b.valuation_rate, b.stock_value,
			w.company
		from `tabBin` b
		join `tabItem` i on i.name = b.item_code
		join `tabWarehouse` w on w.name = b.warehouse
		left join `tabUOM Conversion Detail` u
			on u.parent = i.name and u.uom = i.custom_default_inventory_unit_of_measure
			and i.custom_default_inventory_unit_of_measure != i.stock_uom
		where {" and ".join(conds)}
		""",
		values,
		as_dict=True,
	)
	if not info:
		return None
	r = info[0]
	f = r.factor
	return {
		"item_name": r.item_name,
		"item_group": r.item_group,
		"description": r.description,
		"company": r.company,
		"stock_uom": r.stock_uom,
		"uom": r.uom,
		"factor": f,
		"actual_qty": r.actual_qty / f,
		"reserved_qty": r.reserved_qty / f,
		"projected_qty": r.projected_qty / f,
		"valuation_rate": r.valuation_rate * f,
		"stock_value": r.stock_value,
	}

@frappe.whitelist()
def filter_options():
	"""Opsi dropdown Company + Warehouse + Item Group. Sengaja tidak lewat get_list
	Warehouse/Item Group: Custom DocPerm pos_next di Warehouse menimpa perm
	standar sehingga Stock User kena 403 — yang dibutuhkan di sini hanya read
	ledger. Warehouse = yang punya Bin (pernah bertransaksi), bukan 800+ gudang."""
	frappe.has_permission("Stock Ledger Entry", "read", throw=True)
	conds, values = ["1=1"], {}
	_apply_user_permissions(conds, values, {"Warehouse": "b.warehouse", "Company": "w.company"})
	warehouses = frappe.db.sql(
		f"""select distinct b.warehouse as warehouse, w.company as company
		from `tabBin` b join `tabWarehouse` w on w.name = b.warehouse
		where {' and '.join(conds)}
		order by b.warehouse""",
		values,
		as_dict=True,
	)
	companies = sorted({r.company for r in warehouses if r.company})
	groups = frappe.db.sql_list("select name from `tabItem Group` order by name")
	return {
		"warehouses": [r.warehouse for r in warehouses],
		"warehouse_company": {r.warehouse: r.company for r in warehouses},
		"companies": companies,
		"item_groups": groups,
		"can_export": bool(frappe.has_permission("Stock Ledger Entry", "export")),
	}

# ---------------------------------------------------------------- W40-6 ----
# Export (Excel/CSV) mengikuti filter aktif.

EXPORT_MAX = 100_000
STOCK_CARD_HEADER = [
	"Item Code", "Item Name", "Warehouse", "Company", "Date", "Voucher Type", "Voucher No", "UOM",
	"Stock Before", "In", "Out", "Stock After",
	"Balance Before", "Value Change", "Balance After", "Counterparty", "Remarks",
]
MOVEMENT_HEADER = [
	"Item Code", "Item Name", "Warehouse", "Company", "UOM",
	"Beginning Qty", "Beginning Value", "In Qty", "In Value",
	"Out Qty", "Out Value", "Ending Qty", "Ending Value", "Remarks",
]
BALANCE_HEADER = [
	"Item Code", "Item Name", "Item Group", "Warehouse", "Company", "UOM",
	"Actual Qty", "Reserved Qty", "Projected Qty", "Valuation Rate", "Stock Value",
]

@frappe.whitelist()
def export(
	kind="cards",
	file_format="xlsx",
	from_date=None,
	to_date=None,
	warehouse=None,
	item=None,
	item_group=None,
	item_code=None,
	search=None,
	search_by="name",
	company=None,
):
	"""Unduh tab Stock Cards / Inventory Movements / Stock Balance (atau Stock
	Cards modal bila item_code+warehouse) sesuai filter — kolom sama dgn layar,
	qty UOM inventaris. Stock Balance mengikuti to_date (saldo per tanggal)."""
	frappe.has_permission("Stock Ledger Entry", "export", throw=True)
	if kind == "movements":
		agg = _movement_agg(from_date, to_date, warehouse, item, item_group, item_code, search, search_by, company)
		rows = _movement_rows(agg)
		remarks = _movement_remarks(rows, from_date, to_date)
		data = [MOVEMENT_HEADER] + [
			[
				r["item_code"], r["item_name"], r["warehouse"], r["company"], r["uom"],
				r["begin_qty"], r["begin_value"], r["in_qty"], r["in_value"],
				r["out_qty"], r["out_value"], r["end_qty"], r["end_value"],
				remarks.get((r["item_code"], r["warehouse"])) or "",
			]
			for r in rows
		]
		data.append(
			["Total", "", "", "", "", "", sum(r.bv for r in agg), "", sum(r.iv for r in agg),
			 "", sum(r.ov for r in agg), "", sum(r.ev for r in agg), ""]
		)
		name = "Inventory Movements"
	elif kind == "balance":
		frappe.has_permission("Bin", "read", throw=True)
		rows, _next, total, total_value = _stock_balance(
			(warehouse, item, item_group, search, search_by, company, from_date, to_date), EXPORT_MAX, None
		)
		if total > EXPORT_MAX:
			frappe.throw(
				f"{total:,} rows match — export is limited to {EXPORT_MAX:,}. Narrow the filters."
			)
		data = [BALANCE_HEADER] + [
			[
				r["item_code"], r["item_name"], r["item_group"], r["warehouse"], r["company"], r["uom"],
				r["actual_qty"], r["reserved_qty"], r["projected_qty"],
				r["valuation_rate"], r["stock_value"],
			]
			for r in rows
		]
		data.append(["Total", "", "", "", "", "", "", "", "", "", total_value])
		name = "Stock Balance"
	else:
		# ponytail: satu file dibangun di memori; batas EXPORT_MAX baris —
		# perlu export bertahap (background + File) bila periode melebihi itu.
		rows, next_cursor = _stock_cards(
			(from_date, to_date, warehouse, item, item_group, item_code, search, search_by, company), EXPORT_MAX, None
		)
		if next_cursor:
			frappe.throw(
				f"More than {EXPORT_MAX:,} rows match — export is limited to {EXPORT_MAX:,}. "
				"Narrow the time range or filters."
			)
		data = [STOCK_CARD_HEADER] + [
			[
				r["item_code"], r["item_name"], r["warehouse"], r["company"], r["posting_datetime"][:19],
				r["voucher_type"], r["voucher_no"], r["uom"],
				r["qty_before"], r["qty_in"] or 0, r["qty_out"] or 0, r["qty_after"],
				r["value_before"], r["value_change"], r["value_after"],
				_counterparty_text(r["counterparty"]), r["remarks"] or "",
			]
			for r in rows
		]
		name = "Stock Cards" + (f" {item_code}" if item_code else "")
	filename = (
		f"{name} as-of {to_date}" if kind == "balance" and to_date
		else name if kind == "balance"
		else f"{name} {from_date or ''}_{to_date or ''}".strip()
	)
	if file_format == "csv":
		from frappe.utils.csvutils import to_csv

		frappe.response.update(
			type="binary", filename=filename + ".csv", filecontent=to_csv(data).encode("utf-8-sig")
		)
	else:
		from frappe.utils.xlsxutils import make_xlsx

		# nama sheet Excel maks 31 karakter -> pakai nama tab, bukan nama file
		frappe.response.update(
			type="binary", filename=filename + ".xlsx", filecontent=make_xlsx(data, name[:31]).getvalue()
		)
