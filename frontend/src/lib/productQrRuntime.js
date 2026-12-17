// Optional runtime boundary for Product QR Pick List labels (no label logic in warehouse_app).
export async function loadProductQrRuntime() {
	try {
		const url = '/assets/product_qr/js/pick_list_label_runtime.js?v=20261217-3'
		const runtime = await import(/* @vite-ignore */ url)
		if (typeof runtime?.start === 'function') {
			runtime.start()
		}
	} catch {
		// Product QR is optional; missing runtime must not affect warehouse operations.
	}
}
