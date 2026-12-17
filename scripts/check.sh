#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

echo "==> 1. Ruff fatal & redefinition checks"
ruff check warehouse_app/ --select F811,F821,E9

echo "==> 2. Node syntax check on public JS"
for js in warehouse_app/public/js/*.js; do
	node --check "$js"
done

echo "==> 3. Standalone Python unit & invariant tests"
python3 -m pytest \
	warehouse_app/tests/test_repo_invariants.py \
	warehouse_app/tests/test_sr_client_script.py \
	warehouse_app/tests/test_sr_uom.py \
	warehouse_app/tests/test_sr_endpoints.py \
	warehouse_app/tests/test_sr_import_uom.py \
	warehouse_app/tests/test_sr_access.py \
	warehouse_app/tests/test_sr_class.py \
	warehouse_app/tests/test_sr_install.py \
	warehouse_app/tests/test_inventory_company.py \
	warehouse_app/tests/test_inventory_remarks.py \
	warehouse_app/tests/test_fulfillment_classification.py \
	warehouse_app/tests/test_fulfillment_generation.py \
	warehouse_app/tests/test_fulfillment_queue.py \
	warehouse_app/tests/test_fulfillment_short_pick.py \
	warehouse_app/tests/test_partial_picker.py \
	warehouse_app/tests/test_print_format_seed.py \
	-q

echo "==> 4. Frontend unit & regression tests"
node --test frontend/tests/*.test.mjs

echo "ALL CHECKS PASSED"
