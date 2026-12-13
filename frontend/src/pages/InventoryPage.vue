<script setup>
// Halaman Inventory Report (W40, redesign W41). Tiga tab di atas ledger
// native: Stock Cards (satu baris per SLE), Inventory Movements
// (Beginning/IN/OUT/Ending per item+gudang) dan Stock Balance (saldo Bin
// sekarang / saldo per tanggal). Semua tabel cursor (Load more) — filter,
// agregasi di server
// (warehouse_app.warehouse_app.inventory). Qty dalam Default Inventory UOM
// item, nilai dalam Rupiah. Chrome (toolbar/filter/tab) pakai class native
// gudang.css + ikon lucide; tabel & Select tetap PrimeVue. Tanpa Tailwind —
// styling via gudang.css + <style> lokal ber-prefix .inv-.
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import DataTable from 'primevue/datatable'
import Column from 'primevue/column'
import ColumnGroup from 'primevue/columngroup'
import Row from 'primevue/row'
import Select from 'primevue/select'
import dayjs from 'dayjs'
import DateRangeField from '@/components/DateRangeField.vue'
import InventoryDetailDialog from '@/components/InventoryDetailDialog.vue'
import {
	fetchStockCards,
	fetchMovements,
	fetchStockBalance,
	fetchFilterOptions,
	downloadExport,
} from '@/data/inventory'
import { fmtQty, fmtRp, fmtDateTime } from '@/lib/format'
import { toast } from '@/lib/toast'

import {
	Search as SearchIcon,
	Filter as FilterIcon,
	RefreshCw as RefreshIcon,
	Download as DownloadIcon,
	FileSpreadsheet as FileSpreadsheetIcon,
	FileText as FileTextIcon,
	Layers as LayersIcon,
} from 'lucide-vue-next'

const tabs = [
	{ label: 'Stock Balance', value: 'balance' },
	{ label: 'Stock Cards', value: 'cards' },
	{ label: 'Inventory Movements', value: 'movements' },
]
const tab = ref('balance')

// ---- filter bersama ----
const company = ref(null)
const companyOptions = ref([])
const warehouse = ref(null)
const warehouseOptions = ref([])
const warehouseCompany = ref({})
const itemGroupOptions = ref([])
const can = ref({ export: false })
const item = ref('')
const itemGroup = ref(null)
const showFilters = ref(false)
const exportOpen = ref(false)

const RANGES = ['Today', 'Yesterday', 'This Week', 'This Month', 'Custom']
const range = ref('This Month')
const customFrom = ref('')
const customTo = ref('')

// kotak cari toolbar (semua tab): cari per nama item; kode/group lewat Filters
const search = ref('')

const period = computed(() => {
	const d = dayjs()
	const iso = (x) => x.format('YYYY-MM-DD')
	switch (range.value) {
		case 'Today':
			return { from_date: iso(d), to_date: iso(d) }
		case 'Yesterday':
			return { from_date: iso(d.subtract(1, 'day')), to_date: iso(d.subtract(1, 'day')) }
		case 'This Week':
			return { from_date: iso(d.startOf('week')), to_date: iso(d) }
		case 'This Month':
			return { from_date: iso(d.startOf('month')), to_date: iso(d) }
		default:
			return { from_date: customFrom.value, to_date: customTo.value || customFrom.value }
	}
})

const periodLabel = computed(() => {
	const { from_date, to_date } = period.value
	const f = (x) => dayjs(x).format('DD MMM YYYY')
	// Balance = saldo per tanggal: hanya to_date yang dipakai server.
	if (tab.value === 'balance') return to_date ? `as of ${f(to_date)}` : ''
	if (!from_date) return ''
	return from_date === to_date ? f(from_date) : `${f(from_date)} – ${f(to_date)}`
})

const activeFilterCount = computed(
	() => [item.value.trim(), itemGroup.value, company.value, warehouse.value].filter(Boolean).length,
)

// Gudang mengikuti company terpilih (reset saat company berubah)
const filteredWarehouseOptions = computed(() =>
	company.value
		? warehouseOptions.value.filter((w) => warehouseCompany.value?.[w] === company.value)
		: warehouseOptions.value,
)

const filters = computed(() => ({
	...period.value,
	warehouse: warehouse.value || '',
	company: company.value || '',
	item: item.value.trim(),
	item_group: itemGroup.value || '',
}))

// Kunci cache per tab: hasil tab hanya dipakai ulang bila kunci ini sama persis
// dengan saat tab terakhir dimuat. Pindah tab bolak-balik tanpa mengubah
// filter = instan dari cache; mengubah filter/search = tab itu di-refetch
// saat dikunjungi (lazy), tab aktif langsung lewat watch di bawah.
const filterKey = computed(() => JSON.stringify({ f: filters.value, s: search.value.trim() }))

function clearFilters() {
	item.value = ''
	itemGroup.value = null
	company.value = null
	warehouse.value = null
	range.value = 'This Month'
	customFrom.value = ''
	customTo.value = ''
}

watch(company, () => {
	if (restoring) return
	warehouse.value = null
})

// ---- tabel cursor per tab (Load more: baris menumpuk, tanpa nomor halaman) ----
function cursorTable(fetcher, extra = () => ({})) {
	const t = reactive({
		rows: [], total: 0, totals: null, loading: false, loadingMore: false, pageLen: 20, nextCursor: null, hasNext: false,
		loaded: false, cacheKey: null,
	})
	let seq = 0
	// silent = revalidasi background (pas refresh dari cache): tanpa loading terlihat.
	const load = async (append, silent = false) => {
		const mine = ++seq
		const myKey = append ? t.cacheKey : filterKey.value
		if (!silent) {
			t.loading = true
			t.loadingMore = append
		}
		try {
			const res = await fetcher({
				...filters.value,
				...extra(),
				page_len: t.pageLen,
				cursor: append ? t.nextCursor || '' : '',
			})
			if (mine !== seq) return // respons basi dari filter sebelumnya
			t.rows = append ? [...t.rows, ...(res?.rows || [])] : res?.rows || []
			t.total = res?.total || 0
			t.totals = res?.totals || null
			t.nextCursor = res?.next_cursor || null
			t.hasNext = !!res?.next_cursor
			if (!append) {
				t.loaded = true
				t.cacheKey = myKey
			}
			persistNow()
		} catch (e) {
			if (mine === seq) toast.error(e.message)
		} finally {
			if (mine === seq && !silent) {
				t.loading = false
				t.loadingMore = false
			}
		}
	}
	t.load = (silent = false) => load(false, silent)
	t.loadMore = () => {
		if (t.hasNext && !t.loading) load(true)
	}
	t.reset = () => {
		t.nextCursor = null
		t.hasNext = false
		t.loaded = false
		t.cacheKey = null
		load(false)
	}
	return t
}

const searchArgs = () => ({ search: search.value.trim(), search_by: 'name' })
const cards = cursorTable(fetchStockCards, searchArgs)
const moves = cursorTable(fetchMovements, searchArgs)
const balance = cursorTable(fetchStockBalance, searchArgs)
const tables = { cards, movements: moves, balance }
const active = computed(() => tables[tab.value])

// ---- cache persisten (localStorage): refresh halaman tampilkan data terakhir
// seketika tanpa loading; onMounted me-revalidasi diam-diam (silent) tab aktif.
// TTL 12 jam; tombol Refresh tetap memaksa muat ulang terlihat.
const PERSIST_KEY = 'warehouse-inventory-cache-v1'
const PERSIST_TTL = 12 * 60 * 60 * 1000
let restoring = false

function loadPersisted() {
	try {
		const raw = JSON.parse(localStorage.getItem(PERSIST_KEY))
		if (!raw || raw.v !== 1 || Date.now() - (raw.savedAt || 0) > PERSIST_TTL) return null
		return raw
	} catch {
		return null
	}
}

function persistNow() {
	try {
		const snap = (t) => (t.loaded
			? {
					rows: t.rows, total: t.total, totals: t.totals, nextCursor: t.nextCursor,
					hasNext: t.hasNext, pageLen: t.pageLen, key: t.cacheKey,
			  }
			: null)
		localStorage.setItem(PERSIST_KEY, JSON.stringify({
			v: 1,
			savedAt: Date.now(),
			tab: tab.value,
			range: range.value,
			customFrom: customFrom.value,
			customTo: customTo.value,
			company: company.value,
			warehouse: warehouse.value,
			item: item.value,
			itemGroup: itemGroup.value,
			search: search.value,
			tables: { cards: snap(cards), movements: snap(moves), balance: snap(balance) },
		}))
	} catch {
		// Kuota penuh / mode privat: cache dilewati, halaman tetap jalan normal.
	}
}

const persisted = loadPersisted()
if (persisted) {
	restoring = true
	if (tabs.some((t) => t.value === persisted.tab)) tab.value = persisted.tab
	if (RANGES.includes(persisted.range)) range.value = persisted.range
	customFrom.value = persisted.customFrom || ''
	customTo.value = persisted.customTo || ''
	company.value = persisted.company ?? null
	warehouse.value = persisted.warehouse ?? null
	item.value = persisted.item || ''
	itemGroup.value = persisted.itemGroup ?? null
	search.value = persisted.search || ''
	for (const name of Object.keys(tables)) {
		const s = persisted.tables?.[name]
		const t = tables[name]
		if (s && Array.isArray(s.rows)) {
			t.rows = s.rows
			t.total = s.total || 0
			t.totals = s.totals || null
			t.nextCursor = s.nextCursor || null
			t.hasNext = !!s.nextCursor
			t.pageLen = s.pageLen || 20
			t.loaded = true
			t.cacheKey = s.key || null
		}
	}
	nextTick(() => {
		restoring = false
	})
}

// filter berubah -> tab aktif dimuat ulang sekarang; tab lain tetap bawa
// cacheKey lamanya (beda dari filterKey kini) sehingga di-refetch lazy saat
// dikunjungi — bukan ditandai basi semua lalu query ulang tanpa perlu.
let typing = null
watch([filters, () => search.value.trim()], ([now, s], [before, sBefore] = []) => {
	if (restoring) return
	clearTimeout(typing)
	const reload = () => {
		active.value.reset()
	}
	const typed = before && (now.item !== before.item || s !== sBefore)
	if (typed) {
		typing = setTimeout(reload, 350)
	} else {
		reload()
	}
}, { deep: true })
watch(tab, () => {
	const t = active.value
	// Cache hit (kunci sama) = tampilkan baris lama seketika, tanpa query.
	if (!t.loaded || t.cacheKey !== filterKey.value) {
		t.reset()
	}
})

// Simpan keadaan UI + snapshot tab ke localStorage (terdebounce) agar refresh
// halaman bisa dirender seketika dari cache.
let saveTimer = null
watch([tab, filters, () => search.value], () => {
	if (restoring) return
	clearTimeout(saveTimer)
	saveTimer = setTimeout(persistNow, 300)
}, { deep: true })

onMounted(async () => {
	const t = active.value
	if (t.loaded && t.cacheKey === filterKey.value) {
		// Dari cache persisten: tampilkan seketika, segarkan diam-diam di background.
		t.load(true)
	} else {
		t.load()
	}
	try {
		const opts = await fetchFilterOptions()
		companyOptions.value = opts?.companies || []
		warehouseOptions.value = opts?.warehouses || []
		warehouseCompany.value = opts?.warehouse_company || {}
		itemGroupOptions.value = opts?.item_groups || []
		can.value = { export: !!opts?.can_export }
	} catch (e) {
		toast.error(e.message)
	}
})

const desk = (doctype, name) =>
	`/app/${doctype.toLowerCase().replace(/ /g, '-')}/${encodeURIComponent(name)}`

const MOVE_COLS = [
	{ key: 'begin', label: 'Beginning' },
	{ key: 'in', label: 'IN (+)' },
	{ key: 'out', label: 'OUT (-)' },
	{ key: 'end', label: 'Ending' },
]
const BALANCE_QTY = [
	{ key: 'actual_qty', label: 'On Hand' },
	{ key: 'reserved_qty', label: 'Reserved' },
	{ key: 'projected_qty', label: 'Projected' },
]
const isEmpty = (r, k) => !r[k + '_qty'] && !r[k + '_value']
const isNegative = (r) => r.end_qty < 0 || r.end_value < 0

// klik baris Movements -> modal detail (periode dibekukan saat dibuka)
const detail = ref({ show: false, row: null, period: {} })
function openDetail({ data }) {
	detail.value = { show: true, row: data, period: { ...period.value } }
}

// ---- Export (W40-6) ----
const exporting = ref(false)
async function exportAs(file_format) {
	exportOpen.value = false
	exporting.value = true
	try {
		await downloadExport({ kind: tab.value, file_format, ...filters.value, ...searchArgs() })
	} catch (e) {
		toast.error(e.message)
	} finally {
		exporting.value = false
	}
}

</script>

<template>
	<div class="inv-page">
		<!-- page-head -->
		<div class="page-head">
			<div class="ph-left">
				<h1>Inventory Report</h1>
				<p class="sub">
					Stock ledger movements and balances per item and warehouse
					<span v-if="periodLabel">· {{ periodLabel }}</span>
				</p>
			</div>
			<div class="ph-filters">
				<label class="ph-filter ph-company">
					<span>Company</span>
					<Select
						v-model="company"
						:options="companyOptions"
						placeholder="All"
						class="pv-select inv-filter-select inv-company-select"
						showClear
						filter
						auto-filter-focus
						filterPlaceholder="Search company..."
					/>
				</label>
				<label class="ph-filter ph-warehouse">
					<span>Warehouse</span>
					<Select
						v-model="warehouse"
						:options="filteredWarehouseOptions"
						placeholder="All"
						class="pv-select inv-filter-select inv-warehouse-select"
						showClear
						filter
						auto-filter-focus
						filterPlaceholder="Search warehouse..."
					/>
				</label>
			</div>
		</div>

		<div class="panel">
			<div
				v-if="active.loading && !active.loadingMore && active.rows.length"
				class="inv-loading-overlay"
				role="status"
				aria-label="Loading"
			>
				<span class="inv-spinner inv-spinner-lg"></span>
			</div>
			<!-- toolbar -->
			<div class="toolbar inv-toolbar">
				<div class="dseg" role="tablist" aria-label="Report type">
					<button
						v-for="t in tabs"
						:key="t.value"
						type="button"
						class="dseg-btn"
						:class="{ on: tab === t.value }"
						role="tab"
						:aria-selected="tab === t.value ? 'true' : 'false'"
						@click="tab = t.value"
					>
						{{ t.label }}
					</button>
				</div>
				<div class="searchbox">
					<span class="search-ico"><SearchIcon :size="15" :stroke-width="2" /></span>
					<input v-model="search" type="search" class="input" placeholder="Find Inventory.." aria-label="Find Inventory" />
				</div>

				<!-- filter popover -->
				<div class="filterwrap">
					<button
						type="button"
						class="btn filterbtn"
						:class="{ active: showFilters }"
						:aria-expanded="showFilters ? 'true' : 'false'"
						@click="showFilters = !showFilters"
					>
						<FilterIcon :size="14" :stroke-width="2" />
						<span>Filters</span>
						<span v-if="activeFilterCount" class="filtercount">{{ activeFilterCount }}</span>
					</button>
					<div v-if="showFilters" class="popoverlay" @click="showFilters = false"></div>
					<Transition name="pop">
						<div v-if="showFilters" class="filterpanel">
							<!-- rentang waktu semua tab; Stock Balance memakai to_date
							     (saldo per tanggal, from_date diabaikan server) -->
							<div class="ffield">
								<label>Time Range</label>
								<select v-model="range" class="select" aria-label="Time range">
									<option v-for="r in RANGES" :key="r" :value="r">{{ r }}</option>
								</select>
								<DateRangeField
									v-if="range === 'Custom'"
									v-model:from="customFrom"
									v-model:to="customTo"
									placeholder="Select date range"
								/>
							</div>
							<div class="ffield">
								<label>Item</label>
								<input v-model="item" type="text" class="input" placeholder="Item code or name..." />
							</div>
							<div class="ffield">
								<label>Item Group</label>
								<Select
									v-model="itemGroup"
									:options="itemGroupOptions"
									placeholder="All item groups"
									class="pv-select inv-wfull"
									showClear
									filter
									auto-filter-focus
								/>
							</div>
							<button type="button" class="btn filter-clear" :disabled="!activeFilterCount" @click="clearFilters">
								Clear
							</button>
						</div>
					</Transition>
				</div>

				<!-- export popover -->
				<div v-if="can.export" class="filterwrap">
					<button type="button" class="btn filterbtn" :disabled="exporting" @click="exportOpen = !exportOpen">
						<DownloadIcon :size="14" :stroke-width="2" />
						<span>Export</span>
					</button>
					<div v-if="exportOpen" class="popoverlay" @click="exportOpen = false"></div>
					<Transition name="pop">
						<div v-if="exportOpen" class="filterpanel pop-right inv-exportpanel">
							<button type="button" class="btn" @click="exportAs('xlsx')">
								<FileSpreadsheetIcon :size="14" :stroke-width="2" /> Excel (.xlsx)
							</button>
							<button type="button" class="btn" @click="exportAs('csv')">
								<FileTextIcon :size="14" :stroke-width="2" /> CSV (.csv)
							</button>
						</div>
					</Transition>
				</div>

				<button
					type="button"
					class="btn"
					:disabled="active.loading"
					aria-label="Refresh"
					title="Refresh"
					@click="active.load()"
				>
					<RefreshIcon :size="15" :stroke-width="2" />
				</button>
			</div>

			<!-- Stock Cards -->
			<div v-if="tab === 'cards'" class="inv-pane" :class="{ dim: cards.loading }">
				<DataTable :value="cards.rows" dataKey="name" class="pv-table pv-table-fit">
					<template #empty>
						<div class="empty-inset">
							<div class="eico">
								<span v-if="cards.loading" class="inv-spinner"></span>
								<LayersIcon v-else :size="18" />
							</div>
							<p class="etitle">{{ cards.loading ? 'Loading…' : 'No stock transactions in this period' }}</p>
							<p v-if="!cards.loading" class="ehint">Try a different time range or clear the filters.</p>
						</div>
					</template>

					<Column header="Item Code">
						<template #body="{ data }">
							<span class="inv-code">{{ data.item_code }}</span>
						</template>
					</Column>
					<Column header="Item Name">
						<template #body="{ data }">
							<span class="inv-ink">{{ data.item_name }}</span>
						</template>
					</Column>
					<Column header="Warehouse">
						<template #body="{ data }">
							<span class="inv-nw inv-muted">{{ data.warehouse }}</span>
						</template>
					</Column>
					<Column header="Company">
						<template #body="{ data }">
							<span class="inv-nw inv-muted">{{ data.company }}</span>
						</template>
					</Column>
					<Column header="Date">
						<template #body="{ data }">
							<span class="inv-nw inv-muted">{{ fmtDateTime(data.posting_datetime) }}</span>
						</template>
					</Column>
					<Column header="Reference">
						<template #body="{ data }">
							<div class="inv-nw">
								<div class="inv-ink">{{ data.voucher_type }}</div>
								<a :href="desk(data.voucher_type, data.voucher_no)" target="_blank" class="inv-link">{{ data.voucher_no }}</a>
								<div v-if="data.counterparty" class="inv-xs inv-muted">
									<span class="inv-med">{{ data.counterparty.dir === 'to' ? 'To' : 'From' }}:</span>
									{{ [data.counterparty.warehouse, data.counterparty.party, data.counterparty.company].filter(Boolean).join(' · ') }}
								</div>
								<div v-if="data.remarks" class="inv-remarks">{{ data.remarks }}</div>
							</div>
						</template>
					</Column>
					<Column header="Stock Before" headerClass="num" bodyClass="num">
						<template #body="{ data }">
							<div class="inv-num" :class="data.qty_before < 0 ? 'inv-bad' : 'inv-ink'">
								{{ fmtQty(data.qty_before) }}
								<div class="inv-xs inv-faint">{{ data.uom }}</div>
							</div>
						</template>
					</Column>
					<Column header="Balance Before" headerClass="num" bodyClass="num">
						<template #body="{ data }">
							<span class="inv-num inv-muted">{{ fmtRp(data.value_before) }}</span>
						</template>
					</Column>
					<Column header="In" headerClass="num" bodyClass="num">
						<template #body="{ data }">
							<span v-if="data.qty_in != null" class="inv-num inv-ok">{{ fmtQty(data.qty_in) }}</span>
							<span v-else class="inv-faint">-</span>
						</template>
					</Column>
					<Column header="Out" headerClass="num" bodyClass="num">
						<template #body="{ data }">
							<span v-if="data.qty_out != null" class="inv-num inv-bad">{{ fmtQty(data.qty_out) }}</span>
							<span v-else class="inv-faint">-</span>
						</template>
					</Column>
					<Column header="Stock After" headerClass="num" bodyClass="num">
						<template #body="{ data }">
							<div class="inv-num inv-med" :class="data.qty_after < 0 ? 'inv-bad' : 'inv-ink'">
								{{ fmtQty(data.qty_after) }}
								<div class="inv-xs inv-faint">{{ data.uom }}</div>
							</div>
						</template>
					</Column>
					<Column header="Balance After" headerClass="num" bodyClass="num">
						<template #body="{ data }">
							<span class="inv-num inv-ink">{{ fmtRp(data.value_after) }}</span>
						</template>
					</Column>
				</DataTable>
				<div v-if="cards.hasNext" class="inv-loadmore">
					<button type="button" class="btn" :disabled="cards.loading" @click="cards.loadMore()">
						<span v-if="cards.loadingMore" class="inv-spinner"></span>
						{{ cards.loadingMore ? 'Loading…' : 'Load more' }}
					</button>
				</div>
			</div>

			<!-- Stock Balance -->
			<div v-else-if="tab === 'balance'" class="inv-pane" :class="{ dim: balance.loading }">
				<DataTable
					:value="balance.rows"
					:dataKey="(r) => r.item_code + '|' + r.warehouse"
					class="pv-table pv-table-fit"
				>
					<template #empty>
						<div class="empty-inset">
							<div class="eico">
								<span v-if="balance.loading" class="inv-spinner"></span>
								<LayersIcon v-else :size="18" />
							</div>
							<p class="etitle">{{ balance.loading ? 'Loading…' : 'No stock on hand' }}</p>
							<p v-if="!balance.loading" class="ehint">Try clearing the filters.</p>
						</div>
					</template>

					<Column header="Item Code">
						<template #body="{ data }">
							<span class="inv-code">{{ data.item_code }}</span>
						</template>
					</Column>
					<Column header="Item Name">
						<template #body="{ data }">
							<div class="inv-ink">{{ data.item_name }}</div>
							<div class="inv-xs inv-muted">{{ data.item_group }}</div>
						</template>
					</Column>
					<Column header="Warehouse">
						<template #body="{ data }">
							<span class="inv-nw inv-muted">{{ data.warehouse }}</span>
						</template>
					</Column>
					<Column header="Company">
						<template #body="{ data }">
							<span class="inv-nw inv-muted">{{ data.company }}</span>
						</template>
					</Column>
					<Column header="UOM">
						<template #body="{ data }">
							<span class="inv-muted">{{ data.uom }}</span>
						</template>
					</Column>
					<Column v-for="c in BALANCE_QTY" :key="c.key" :header="c.label" headerClass="num" bodyClass="num">
						<template #body="{ data }">
							<!-- null = tidak ada riwayatnya pd saldo per tanggal (Reserved/Projected) -->
							<span v-if="data[c.key] == null" class="inv-faint">-</span>
							<span v-else class="inv-num" :class="[data[c.key] < 0 ? 'inv-bad' : 'inv-ink', c.key === 'actual_qty' ? 'inv-med' : '']">
								{{ fmtQty(data[c.key]) }}
							</span>
						</template>
					</Column>
					<Column header="Valuation Rate" headerClass="num" bodyClass="num">
						<template #body="{ data }">
							<span class="inv-num inv-muted">{{ fmtRp(data.valuation_rate) }}</span>
						</template>
					</Column>
					<Column header="Stock Value" headerClass="num" bodyClass="num">
						<template #body="{ data }">
							<span class="inv-num" :class="data.stock_value < 0 ? 'inv-bad' : 'inv-ink'">{{ fmtRp(data.stock_value) }}</span>
						</template>
					</Column>

					<ColumnGroup v-if="balance.total" type="footer">
						<Row>
							<Column :colspan="9">
								<template #footer>
									<div class="inv-foot-title">Total</div>
									<div class="inv-foot-sub">all {{ balance.total }} results</div>
								</template>
							</Column>
							<Column footerClass="num">
								<template #footer>
									<div class="inv-num" :class="balance.totals?.stock_value < 0 ? 'inv-bad' : 'inv-ink'">
										{{ fmtRp(balance.totals?.stock_value) }}
									</div>
								</template>
							</Column>
						</Row>
					</ColumnGroup>
				</DataTable>
				<div v-if="balance.hasNext" class="inv-loadmore">
					<button type="button" class="btn" :disabled="balance.loading" @click="balance.loadMore()">
						<span v-if="balance.loadingMore" class="inv-spinner"></span>
						{{ balance.loadingMore ? 'Loading…' : 'Load more' }}
					</button>
				</div>
			</div>

			<!-- Inventory Movements -->
			<div v-else class="inv-pane" :class="{ dim: moves.loading }">
				<DataTable
					:value="moves.rows"
					:dataKey="(r) => r.item_code + '|' + r.warehouse"
					class="pv-table pv-table-fit pv-table-click"
					@row-click="openDetail"
				>
					<template #empty>
						<div class="empty-inset">
							<div class="eico">
								<span v-if="moves.loading" class="inv-spinner"></span>
								<LayersIcon v-else :size="18" />
							</div>
							<p class="etitle">{{ moves.loading ? 'Loading…' : 'No inventory found for this period' }}</p>
							<p v-if="!moves.loading" class="ehint">Try a different time range or clear the filters.</p>
						</div>
					</template>

					<Column header="Item Code">
						<template #body="{ data }">
							<span class="inv-code">{{ data.item_code }}</span>
						</template>
					</Column>
					<Column header="Item Name" :style="{ width: '18%', minWidth: '170px' }">
						<template #body="{ data }">
							<div class="inv-ink">{{ data.item_name }}</div>
							<div v-if="data.remarks" class="inv-remarks">{{ data.remarks }}</div>
						</template>
					</Column>
					<Column header="Warehouse" :style="{ minWidth: '180px' }">
						<template #body="{ data }">
							<span class="inv-nw inv-muted">{{ data.warehouse }}</span>
						</template>
					</Column>
					<Column header="Company" :style="{ minWidth: '200px' }">
						<template #body="{ data }">
							<span class="inv-nw inv-muted">{{ data.company }}</span>
						</template>
					</Column>
					<Column
						v-for="c in MOVE_COLS"
						:key="c.key"
						:header="c.label"
						headerClass="num"
						bodyClass="num"
					>
						<template #body="{ data }">
							<div class="inv-num" :class="{ 'inv-neg-block': c.key === 'end' && isNegative(data) }">
								<template v-if="isEmpty(data, c.key)">
									<div class="inv-faint">-</div>
									<div class="inv-xs inv-faint">-N/A-</div>
								</template>
								<template v-else>
									<div :class="c.key === 'end' ? 'inv-med' : ''">
										{{ fmtQty(data[c.key + '_qty']) }}
										<span
											class="inv-xs"
											:class="c.key === 'end' && isNegative(data) ? 'inv-neg-uom' : 'inv-faint'"
											>{{ data.uom }}</span
										>
									</div>
									<div class="inv-xs" :class="c.key === 'end' && isNegative(data) ? 'inv-neg-val' : 'inv-muted'">
										{{ fmtRp(data[c.key + '_value']) }}
									</div>
								</template>
							</div>
						</template>
					</Column>

					<ColumnGroup v-if="moves.total" type="footer">
						<Row>
							<Column :colspan="4">
								<template #footer>
									<div class="inv-foot-title">Total</div>
									<div class="inv-foot-sub">all {{ moves.total }} results</div>
								</template>
							</Column>
							<Column v-for="c in MOVE_COLS" :key="c.key" footerClass="num">
								<template #footer>
									<div class="inv-num" :class="moves.totals?.[c.key + '_value'] < 0 ? 'inv-bad' : 'inv-ink'">
										{{ fmtRp(moves.totals?.[c.key + '_value']) }}
									</div>
									<div class="inv-foot-sub">value</div>
								</template>
							</Column>
						</Row>
					</ColumnGroup>
				</DataTable>
				<div v-if="moves.hasNext" class="inv-loadmore">
					<button type="button" class="btn" :disabled="moves.loading" @click="moves.loadMore()">
						<span v-if="moves.loadingMore" class="inv-spinner"></span>
						{{ moves.loadingMore ? 'Loading…' : 'Load more' }}
					</button>
				</div>
			</div>
		</div>

		<InventoryDetailDialog
			v-model="detail.show"
			:row="detail.row"
			:period="detail.period"
			:can="can"
		/>
	</div>
</template>

<style>
/* ===== Skin lokal Inventory (W41): tabel PrimeVue + modal detail mengikuti
   token gudang.css. Non-scoped karena juga membungkus tabel di
   InventoryDetailDialog (dialog hanya dibuka dari halaman ini). Pengganti
   skin abu primevue.css yang dibuang oleh fondasi. Tanpa Tailwind. ===== */

/* -- utilitas teks ber-prefix .inv- (dipakai juga oleh dialog) -- */
.inv-ink { color: var(--ink); }
.inv-muted { color: var(--muted); }
.inv-faint { color: var(--faint); }
.inv-bad { color: var(--bad-ink); }
.inv-ok { color: var(--ok-strong); }
.inv-med { font-weight: 500; }
.inv-xs { font-size: 12px; }
.inv-nw { white-space: nowrap; }
.inv-num { white-space: nowrap; font-variant-numeric: tabular-nums; }
.inv-wfull { width: 100%; }
.inv-code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: var(--muted); white-space: nowrap; }
.inv-link {
	font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
	font-size: 12px; color: var(--muted);
	text-decoration: underline; text-decoration-color: transparent; text-underline-offset: 2px;
}
.inv-link:hover { text-decoration-color: currentColor; }
.inv-foot-title { font-weight: 600; color: var(--ink); }
.inv-foot-sub { font-size: 12px; font-weight: 400; color: var(--muted); }
/* remarks produksi (diturunkan dari WO): kalimat operator, bukan badge status */
.inv-remarks {
	max-width: 20rem; margin-top: 6px; padding: 6px 10px; border-radius: 8px;
	background: var(--warn-bg, #f7ecd2); font-size: 12px; font-style: italic; color: var(--warn-ink, #7a5a14);
}
/* ending negatif: blok merah solid menempel ke tepi sel (bg bad + teks putih) */
.inv-neg-block { margin: -12px; padding: 12px; background: var(--bad-ink, #9c4736); color: #fff; }
.inv-neg-uom { color: rgba(255, 255, 255, 0.8); }
.inv-neg-val { color: rgba(255, 255, 255, 0.9); }

/* -- pane tab: redup saat loading -- */
.inv-pane { transition: opacity 0.15s ease; }
.inv-pane.dim { opacity: 0.5; }

/* -- footer Load more (cursor pagination): tombol saja, rata kanan -- */
.inv-loadmore {
	display: flex; justify-content: flex-end;
	padding: 10px 12px; border-top: 1px solid var(--line);
}
.inv-loadmore .btn { display: inline-flex; align-items: center; gap: 8px; }

/* -- indikator loading: spinner berputar (badge panel + tombol + tabel modal) -- */
.inv-spinner {
	display: inline-block; flex: none;
	width: 16px; height: 16px; border-radius: 50%;
	border: 2px solid var(--line2, #d1d5db); border-top-color: var(--brand, #1b7bd5);
	animation: inv-spin 0.7s linear infinite; vertical-align: -3px;
}
@keyframes inv-spin { to { transform: rotate(360deg); } }
.inv-loading-overlay {
	position: absolute; inset: 0; z-index: 6;
	display: flex; align-items: center; justify-content: center;
	pointer-events: none;
}
.inv-spinner-lg { width: 30px; height: 30px; border-width: 3px; }

/* -- popover filter/export (pola styles.css production; fallback ringan
   bila gudang.css belum memuatnya, duplikat tidak konflik) -- */
.inv-page .popoverlay { position: fixed; inset: 0; z-index: 20; }
.inv-page .pop-enter-active { transition: opacity 0.18s ease, transform 0.18s cubic-bezier(0.32, 0.72, 0, 1); }
.inv-page .pop-leave-active { transition: opacity 0.12s ease; }
.inv-page .pop-enter-from { opacity: 0; transform: scale(0.96) translateY(-4px); }
.inv-page .pop-leave-to { opacity: 0; }
.inv-page .ffield { display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.inv-page .ffield > label { font-size: 12px; font-weight: 600; color: var(--muted); }
.inv-page .filter-clear { margin-top: 4px; color: var(--bad-ink); }
.inv-page .filter-clear:disabled { opacity: 0.45; cursor: not-allowed; }
.pop-right { left: auto; right: 0; transform-origin: top right; }
.inv-exportpanel { width: 200px; }
.inv-exportpanel .btn { justify-content: flex-start; width: 100%; }
.inv-page .panel {
	position: relative;
	background: #fff;
	border-radius: 8px;
	box-shadow: none;
	-webkit-backdrop-filter: none;
	backdrop-filter: none;
}
.inv-toolbar { margin-bottom: 0; padding: 10px 12px; border-bottom: 1px solid var(--line); }
.inv-page .dseg { border-radius: 6px; background: #f3f4f6; }
.inv-page .dseg-btn.on { background: #fff; color: #111827; box-shadow: 0 1px 2px rgba(36, 48, 58, 0.12); }
.inv-page .pv-table .p-datatable-tbody > tr:hover > td { background: #f9fafb; }
.ph-filters { display: flex; flex-wrap: wrap; align-items: flex-end; gap: 12px; margin-top: 4px; }
.ph-filter,
.ph-warehouse { display: flex; flex-direction: column; align-items: flex-start; gap: 4px; font-size: 12.5px; font-weight: 500; color: var(--muted); white-space: nowrap; }
.ph-filter .inv-filter-select,
.ph-warehouse .inv-warehouse-select { min-width: 14rem; }

/* -- mobile ≤820px: kepala tumpuk, tab geser menyamping -- */
@media (max-width: 820px) {
  .inv-page .page-head { flex-direction: column; align-items: stretch; gap: 10px; }
  .inv-page .ph-filters { width: 100%; flex-direction: column; align-items: stretch; gap: 8px; margin-top: 0; }
  .inv-page .ph-filter,
  .inv-page .ph-warehouse { width: 100%; align-items: stretch; }
  .inv-page .ph-filter .inv-filter-select,
  .inv-page .ph-warehouse .inv-warehouse-select { width: 100%; min-width: 0; }
  .inv-page .inv-toolbar { flex-wrap: wrap; gap: 8px; }
  /* tab ledger: baris sendiri, geser menyamping sendiri — jangan potong label */
  .inv-page .dseg { flex: 1 1 100%; min-width: 0; max-width: 100%; overflow-x: auto; scrollbar-width: none; }
  .inv-page .dseg::-webkit-scrollbar { display: none; }
  .inv-page .dseg-btn { flex: none; }
  .inv-page .inv-toolbar .searchbox { flex: 1 1 100%; max-width: none; min-width: 0; }
  /* tabel ledger tetap geser menyamping di dalam kartu (sengaja) — sel dirapatkan */
  .inv-page .pv-table .p-datatable-thead > tr > th,
  .inv-page .pv-table .p-datatable-tbody > tr > td { padding: 0.5rem 0.6rem; }
  /* popover mobile: sheet selebar kartu, di bawah toolbar (anchor toolbar —
     jangan ke tombol: posisinya geser saat toolbar wrap; .panel berkaca
     dengan backdrop-filter tak bisa jadi anchor fixed) */
  .inv-page .inv-toolbar { position: relative; }
  .inv-page .filterwrap { position: static; }
  .inv-page .filterpanel { position: absolute; top: calc(100% + 6px); left: 0; right: 0; width: auto; min-width: 0; }
}

/* -- DataTable: header uppercase 10.5px muted, pemisah 1px var(--line),
   hover brand-softer, angka tabular-nums kanan -- */
.pv-table .p-datatable-table {
	min-width: 1500px;
	width: 100%;
	border-collapse: collapse;
}

.pv-table .p-datatable-thead > tr > th {
	background: transparent;
	color: var(--faint);
	border: 0;
	border-bottom: 1px solid var(--line);
	padding: 0.5rem 0.75rem;
	font-size: 10.5px;
	font-weight: 650;
	letter-spacing: 0.05em;
	text-transform: uppercase;
	text-align: left;
	white-space: nowrap;
	vertical-align: middle;
}

.pv-table .p-datatable-tbody > tr > td {
	background: transparent;
	border: 0;
	border-bottom: 1px solid var(--line);
	padding: 0.7rem 0.75rem;
	font-size: 0.875rem;
	text-align: left;
	vertical-align: middle;
}

.pv-table .p-datatable-tbody > tr:last-child > td {
	border-bottom: 0;
}

.pv-table .p-datatable-tbody > tr:hover > td {
	background: var(--brand-softer);
}

.pv-table .p-datatable-tbody > tr.p-datatable-row-selected > td {
	background: var(--brand-soft);
}

.pv-table .p-datatable-empty-message > td {
	padding: 0;
	border: 0;
}

.pv-table .p-datatable-sort-icon {
	color: var(--faint);
}

.pv-table .p-datatable-tfoot > tr > td {
	background: var(--grey-bg, rgba(0, 0, 0, 0.04));
	border: 0;
	border-top: 1px solid var(--line);
	padding: 0.625rem 0.75rem;
	font-size: 0.875rem;
	font-weight: 600;
	font-variant-numeric: tabular-nums;
}

/* -- kolom angka rata kanan -- */
.pv-table .p-datatable-thead > tr > th.num,
.pv-table .p-datatable-tbody > tr > td.num,
.pv-table .p-datatable-tfoot > tr > td.num {
	text-align: right;
}
.pv-table .p-datatable-thead > tr > th.num .p-datatable-column-header-content {
	justify-content: flex-end;
}
.pv-table-fit .p-datatable-table {
	min-width: 1100px;
}
.pv-table-fit.pv-table-click .p-datatable-table {
	min-width: 900px;
}
/* layar sempit: tabel di-scroll di dalam card, halaman tidak ikut melebar */
.pv-table-fit .p-datatable-table-container,
.pv-table-modal .p-datatable-table-container {
	overflow-x: auto;
}

/* baris bisa diklik (Movements -> modal detail) */
.pv-table-click .p-datatable-tbody > tr {
	cursor: pointer;
}

/* tabel di dalam modal: tanpa min-width halaman */
.pv-table-modal .p-datatable-table {
	min-width: 760px;
}

/* -- Select (toolbar & filter) -- */
.pv-select.p-select {
	height: 2rem;
	border-radius: var(--radius, 8px);
	border-color: var(--line2);
	background: var(--surface);
	font: inherit;
	font-size: 0.875rem;
	box-shadow: none;
}

.pv-select.p-select:not(.p-disabled):hover {
	border-color: var(--faint);
}

.pv-select.p-select:not(.p-disabled).p-focus {
	border-color: var(--brand);
	outline: none;
	box-shadow: none;
}

.pv-select .p-select-label {
	display: flex;
	align-items: center;
	padding: 0 1.75rem 0 0.625rem;
	color: var(--ink);
	white-space: nowrap;
	overflow: hidden;
	text-overflow: ellipsis;
}

.pv-select.p-select .p-select-label.p-placeholder {
	color: var(--faint);
}

.pv-select .p-select-dropdown {
	width: 1.75rem;
	color: var(--muted);
}

/* -- modal detail Inventory: tinggi mengikuti isi, scroll di body -- */
.inv-dialog.p-dialog {
	max-height: 92vh;
	overflow: hidden;
	background: var(--surface, #ffffff);
	border-radius: 12px;
}

.inv-dialog-max.p-dialog {
	max-height: 100vh;
	border-radius: 0;
}
</style>
