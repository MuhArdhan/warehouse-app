# PROJECT_STATE — warehouse_app

Compressed 2026-11-06. Prior history: `git show 810dacc:PROJECT_STATE.md`, TASKS.md (W1–W46); W49
evidence: docs/proofs/2026-11-05-sr-counted-input-protection.md.

## W64 (2026-12-13) — Inventory date range + cursor pagination — committed bf28060, installed dev.localhost
- Decision (user): all tabs (Balance/Cards/Movements) + detail dialog use the active date
  range; Load-more append UX (no page numbers); Stock Balance date = as-of `to_date`.
- Backend `inventory.py`: OFFSET page → opaque JSON cursor (cards: posting+creation+name
  desc; balance/movements: item_code+warehouse), `next_cursor`/`has_next`, fetch limit+1.
  Balance historical (`to_date` < today) derives qty/value from `_movement_agg` ending +
  last-SLE valuation rate, requires SLE read (Bin path unchanged); Reserved/Projected
  = null then; `include_zero` keeps all-zero-delta pairs; agg order BINARY (matches Python
  cursor compare); cursor elements validated as strings.
- Frontend: cursor tables + Load more footers, Time Range visible on Balance ("as of …"),
  dialog gets its own DateRangeField + summary refetch, "Invalid Date" guard ("All dates"),
  dialog summary zeroes instead of showing parent-period numbers, `auto-filter-focus` ×3.
- Evidence: pytest company+remarks 38/38; node inventory+handover 14/14; `npm run build` OK;
  cursor SQL shapes executed on bia MariaDB (no overlap).
- Install dev.localhost (2026-12-13): dev container's `pos_next` package was an empty dir in
  the image (web unhealthy) — repaired by copying host `pos_next/pos_next` package into the
  container (container-local; image rebuild would need the same fix at build). Then
  `bench --site dev.localhost migrate` SUCCESS, clear-cache, restarted backend/queues/
  scheduler/websocket/frontend (backend healthy again). warehouse_app is bind-mounted, so
  commit bf28060 code + committed SPA assets went live with the restart; no `bench build`.
  Evidence: ping pong; `/gudang/inventory` 301→login (unauth); endpoints as Administrator —
  cards cursor 0 overlap, movements total 5,668, balance now total 5,113 (reserved present),
  as-of 2026-12-12 total 5,668 (reserved null), as-of qty cross-check vs movements ending OK.
  Browser click-through still unchecked (login as a real user needed).
- Follow-up same day (user): loadmore footer simplified to the button only (count text +
  Rows selector removed, all tabs + dialog); loading spinner added — panel badge while
  loading, button spinner + "Loading…" on append, dialog table overlay + summary dim.
  Rebuilt + frontend restarted on dev; ping OK; bundle verified (no "loaded of" footer text).
- Follow-up 2 (user): loading not visible on tab switch (small badge + #empty text claimed
  no data) and every tab switch re-queried. Fixed: centered loading overlay over the panel
  (suppressed during append, button spinner covers that) + empty-state shows "Loading…";
  per-tab cache keyed by `filterKey` (filters+search JSON) replaces mark-all-stale — repeat
  visits with unchanged filters are instant, changed filters refetch only the visited tab.
  Data was already lazy per tab (first visit fetches; chunk code-split). Rebuilt+restarted.
- Follow-up 3 (user): overlay spinner overlapped the empty-state icon/text (ugly double
  indicator). Overlay now only over non-empty tables; empty state shows the spinner inside
  its icon circle instead. Movements Item Name no longer appends "/ <uom>" (qty cells
  already carry UOM). Rebuilt, snapshot `docker/dev-deploy/20261213-main` re-synced,
  backend cache cleared + restarted; ping OK.
- Follow-up 4 (user): refresh must not load again. localStorage cache (`warehouse-inventory-
  cache-v1`, TTL 12h): tab/filter state + per-tab first snapshot restored instantly on
  reload, active tab silently revalidated in background (no spinner/dim); manual Refresh
  still force-loads visibly. Node test mock gained `nextTick`. Rebuilt+snapshot synced.
- Follow-up 5 (user): Movements warehouse was an "at <wh>" subtext under Item Name — now a
  dedicated Warehouse column (order Item Code/Name/Warehouse/Company like Balance/Cards);
  footer colspan 3→4. Rebuilt+snapshot synced+restarted; ping OK.
- Follow-up 6 (user): Movements proportions — numeric columns forced 15% each squeezed
  Item Name. Removed forced widths; Item Name 18%/min 170px, Warehouse min 180px, Company
  min 200px, numbers content-sized. Node regression regex updated for styled Company column.
  (Load-more button briefly centered per user, then reverted to right-aligned.)

## W63 (2026-12-10) — Inventory Report: Company column + header filters + zero-stock rows — deployed dev, not committed
- `inventory.py`: `company` ikut di baris Stock Cards (`s.company`), Movements (`tabWarehouse.wh.company`
  di agregat) dan Stock Balance (`w.company`); export xlsx/csv mendapat kolom Company (urutan sama dgn layar).
- Stock Balance kini menyertakan pasangan item+gudang yang pernah punya SLE walau `actual_qty = 0`
  (EXISTS ke SLE, bukan `actual_qty = 0` polos — Bin punya 6.189 baris 0 tanpa ledger sisa restore).
  Ini meniru default report native "Include Zero Stock Items = 1"; item yang stoknya habis tidak hilang.
- `InventoryPage.vue`: kolom Company di ketiga tab; dropdown Company/Warehouse hanya di kepala halaman,
  label di ATAS combobox (hemat tempat), duplikat di popover Filters dihapus. Clear tetap mereset keduanya;
  Company menyempitkan opsi Warehouse.
- Evidence: pytest `test_inventory_company` 15/15 + `test_inventory_remarks` 17/17; node
  `inventory-regression` 5/5; `npm run build` OK. Live dev (overlay `compose.dev.appmount.yaml`):
  total Stock Balance 2.110 = 1.989 Bin ber-stok + 121 pasangan nol ber-ledger; native report (include
  zero) 2.110 baris utk rentang setahun; BB260058/BB260022@Gudang Produksi kini muncul (0). Browser
  Administrator: tabel 2.110 baris, label Company/Warehouse di atas, screenshot ok.
- Deploy dev: `docker compose -f docker/compose.dev.yaml -f docker/compose.dev.appmount.yaml up -d
  --no-deps backend websocket scheduler queue-short queue-long` + restart backend/queue/scheduler.
  Catatan: `1oktober2026` sedang mati; stack aktif `erpnext-dev`/`erpnext-prod` (baked image).

## W62 (2026-12-08) — Order Queue: sort JADWAL newest ⇄ oldest — PR #8, merge + deploy pending
- Header JADWAL is a button; `sort_dir=asc|desc` goes to `get_order_queue`. UI default `desc` (newest
  first); server default stays `asc`, so other callers (workspace sidebar) are unchanged.
- Ordered after `stage` is known (`sort_queue_rows`, pure): active first, undated next, completed last —
  the date direction flips, the bucket order never does.
- Deep E2E found and fixed: the "Rentang Tanggal Pengiriman" filter narrowed `transaction_date`, not
  `delivery_date` — it now filters the same date the column shows and the list sorts by.
- Also fixed: `.ff-body` had no horizontal scroll, so on a phone the JADWAL column (and its sort button)
  was unreachable; the table now scrolls sideways instead of clipping.
- Evidence: 30 unit tests (6 new); live HTTP 50/50 (all stages × both directions, search, page size, whole
  614-row sweep: no gaps/dupes, completed block last, range filter, invalid direction → 417); Chrome deep
  22/22 (default, toggle, page size, stage tab, empty state, 390px viewport) + screenshots.
- Deploy after merge: `git pull` + `bench restart`; no `bench migrate`, no `bench build` (built assets are
  committed and `sites/assets/warehouse_app` symlinks to `warehouse_app/warehouse_app/public`).

## W61 (2026-12-07) — Pick List print: warehouse layout, Desk-editable — merged, deploy pending
- Root cause: the app pinned its `Format Print Pick List` in the profile, so `format=<it>` bypassed
  whatever was chosen in Desk.
- Fix: `ensure_pick_list_print_format()` seeds that layout once (create-only), clears the profile pins, and
  makes it the DocType default only while none is chosen. Desk edits apply at once; an admin default is
  never overwritten. Evidence: 7 unit tests; live HTTP 28/28; Chrome 11/11 + SPA path 7/7.
- Known gaps: `api.py:273` still hardcodes `Format Print Packing Slip`; `PickingPanel.onPrint` is dead
  code; `print_paper_size`/`*_print_copies` are validated but never read.

## W60/W59/W58/W57 (2026-11-30 → 12-04) — done
- W60: remarks derived read-time from the WO behind each Stock Entry (`<item> Produksi <d Month yyyy>
  (Adon <n>)`, several WOs merged per item+date); export has a Remarks column; 17 unit tests + browser.
- W59: merged PR #4/#5 + production-app #9 (`4d26a76`, `5625791`, `6b988d9`, `51554f9`); fixed after
  review: Packing Slip overwrite, hardcoded company/phone, BOM stock UOM, Settings unsavable
  (`table_exists` on a Single), parallel Single deadlock. Open: push + image rebuild.
- W58: Stock Balance export (same filters as the screen, xlsx/csv, Total row, 100k cap) — deployed.
- W57: Desk posting-time balance refresh keeps counted qty and serials; rules unchanged.

## CURRENT (2026-11-06) — W49 SR count protection: committed 810dacc (not pushed/deployed), NOT production-ready
- H1/H2/M4/M5 fixes are DONE and committed after 810dacc: stock UOM from Item master only; reject
  `custom_qty_after` not exactly storable; Undo keeps a stale snapshot so Save is blocked; qty/rate lock
  reapplied after import and custom->serial change.
- Open: H3 POSNext incompatible (adapter needed — HANDOFF_POS_NEXT_SR_COUNT_PROTECTION.md rev 3 vs
  d171a3b, 5 call sites incl. import, edge case 4b). dev.localhost runs d171a3b WITHOUT the adapter, so
  outlet custom-UOM SR saves fail there; RECO-OTPameran-261009001 (Draft) and RECO-TRNG-261105001
  (Approval Pending) are tokenless. Decision: POSNext re-confirms in submit_opname initial state after
  stamping posting; HQ approval never re-confirms.
- Blockers before deploy: POSNext adapter + paired release, cloud recheck (cloud 16.55.2/16.53.0 vs
  srcount 16.52.0/16.51.1), SR Client/Server Script backup (migrate disables W23/W26), approval.
- Rollback rehearsal on srcount (cc0634b <-> 810dacc): clean, idempotent, no stock doc mutated; drafts
  made while rolled back need re-confirm after roll-forward. Not rehearsed: image, browser cache, cloud.
- Evidence: pytest 120 + 41 subtests; node 81/81; srcount integration 18/18, residue 0; browser M4/M5
  PASS. Open low: Desk Float control rounds typed After to field precision before the server check.

## Runtime and fixtures (srcount)
- erpnext-srcount: srcount.localhost:8003, DB :3310, image erpnext16:local; only warehouse_app bind-mounted
  (docker/compose.srcount.mount.yaml) -> git switch + migrate + restart = live code. POSNext 2.16.0 baked.
  MRO: ExtendedCustomStockReconciliation -> warehouse_app StockReconciliationUOM -> pos_next -> ERPNext.
- Fixtures: company `_Test SR Count Co`, items W49E2E-PACK (Pcs, Pack=6)/-SER, MAT-STE-2026-00185,
  MAT-RECO-186/187/197/198, 00235-00244, 00254, 00264-00272, warehouse "W49 Repro - _SCC"; Bin
  W49E2E-PACK @ Stores = 6336. DB backup 20261106_043819. Untouchable: 00268/00272 (no ledger) and drafts
  00267/00269-00271 (POSNext guard). Never assert stock via `bench execute` on raising functions.

## Test commands
- Node: `SR_SCRIPT=warehouse_app/public/js/stock_reconciliation.js NATIVE_SR_SCRIPT=warehouse_app/tests/fixtures/native_stock_reconciliation.js node --test warehouse_app/tests/sr_client_script.test.mjs`
- Unit: `python3 -m pytest warehouse_app/tests/test_sr_client_script.py warehouse_app/tests/test_sr_uom.py warehouse_app/tests/test_sr_endpoints.py warehouse_app/tests/test_sr_import_uom.py warehouse_app/tests/test_sr_access.py warehouse_app/tests/test_sr_class.py warehouse_app/tests/test_sr_install.py warehouse_app/tests/test_inventory_company.py -q`
- Integration: `docker exec -w /home/frappe/frappe-bench/sites erpnext-srcount-backend-1 bash -lc 'bench --site srcount.localhost run-tests --lightmode --module warehouse_app.tests.test_sr_count_integration'`

## W49 history (condensed; details in proof)
- Rounds 1-6 (2026-11-05): node 72/72, pytest 112, integration 16/16, browser 1056 Pack -> 6336 Pcs.
  Commit 810dacc; review: 0 critical, H1/H2/H3, M4/M5. Spec rev3.1: fingerprint posting ctx = "now" when
  set_posting_time=0, exact datetime when 1.

## Earlier work (all DONE; details in TASKS.md / git history)
- W48/W47: SPA Requests dialog close fix, floatbar sizing. W42-W46: Inventory/Requests responsive +
  filters (1oktober2026 stack went BLANK — not production data). W41: SPA /gudang redesign (server-side
  pagination); W40: Inventory page (Stock Cards, Movements, export, recalculate). W39: grid edit-row
  dark-screen fix. W38-W36: Box columns removed. W33-W35: SPA /gudang live, W34 retired classic Desk UI
  (rollback: `git revert 2032bc2` + migrate). W21-W32: Default Inventory UOM, SE rate per UOM, SR in
  inventory UOM, Import Stock Count, Pick List + batch UOM, native roles SM/SU. W9-W20: handover
  request board, settings, group requests, sidebar/logo/FC readiness.
- Parked: Item Custom DocPerm only "POSNext Cashier" (Stock User/Manager 403 on Item) — user decision;
  403 Stock Settings modal for pure Stock User on SE.

## Operational lessons (keep)
- Changing hooks.py needs `bench clear-cache`; restart web workers after Python changes (`bench execute`
  runs a fresh process and misleads).
- `bench execute` swallows/retries exceptions and commits — use run-tests or try/rollback for stock tests.
- Frappe saves 0.0 for never-filled custom Float: custom row marker = custom_uom set, not custom_qty_after.
- Cleanup must be scoped by exact fixture names (no LIKE wildcards). PROJECT_STATE.md is tracked in git.
