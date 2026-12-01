(() => {
    'use strict';

    // Legacy localStorage (antes de persistir en BD). Se mantiene solo para reset local.
    const LEGACY_STORAGE_KEY = 'ks_contabilidad_movimientos_v1'; // gitleaks:allow (nombre de clave de localStorage)
    const LEGACY_LIQUIDATIONS_KEY = 'ks_contabilidad_liquidaciones_v1'; // gitleaks:allow

    const DEFAULT_AMAZON_CYCLE_DAYS = 14;
    const DEFAULT_BANK_DELAY_DAYS = 5;

    function resetIfRequested() {
        try {
            const url = new URL(window.location.href);
            const reset = url.searchParams.get('reset') === '1' || url.hash === '#reset';
            if (!reset) return false;

            localStorage.removeItem(LEGACY_STORAGE_KEY);
            localStorage.removeItem(LEGACY_LIQUIDATIONS_KEY);

            url.searchParams.delete('reset');
            if (url.hash === '#reset') url.hash = '';
            history.replaceState(null, '', url.toString());
            return true;
        } catch {
            return false;
        }
    }

    resetIfRequested();

    const EXPENSE_CATEGORIES = [
        'Tarifa FBA',
        'Tarifa de referencia',
        'Publicidad Sponsored',
        'Almacenamiento FBA',
        'Devoluciones',
        'Reembolso Amazon',
        'Compra de stock',
        'Envío FBM',
        'Herramientas/Software',
        'Otro',
    ];

    const INCOME_CATEGORIES = [
        'Liquidación Amazon FBA',
        'Liquidación Amazon FBM',
        'Reembolso Amazon',
        'Otro ingreso',
    ];

    const IVA_OPTIONS = [
        { label: 'Sin IVA (0%)', pct: 0, nota: '' },
        { label: '4%',           pct: 4, nota: '' },
        { label: '10%',          pct: 10, nota: '' },
        { label: '21%',          pct: 21, nota: '' },
        { label: 'Intracomunitario (0% + nota)', pct: 0, nota: 'Operación intracomunitaria exenta' },
    ];

    function pad2(n) {
        return String(n).padStart(2, '0');
    }

    function toISODate(date) {
        const d = new Date(date);
        return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
    }

    function getYesterdayISO() {
        const d = new Date();
        d.setDate(d.getDate() - 1);
        return toISODate(d);
    }

    function parseISODate(iso) {
        // Force local date (avoid timezone shifts)
        const [y, m, d] = String(iso).split('-').map(Number);
        return new Date(y, (m || 1) - 1, d || 1);
    }

    function addDays(date, days) {
        const d = new Date(date);
        d.setDate(d.getDate() + days);
        return d;
    }

    function daysInMonth(year, monthIndex0) {
        return new Date(year, monthIndex0 + 1, 0).getDate();
    }

    function addMonthsClamped(date, months) {
        const d = new Date(date);
        const originalDay = d.getDate();
        const targetMonth = d.getMonth() + months;

        // Move to first day to avoid overflow, then clamp.
        d.setDate(1);
        d.setMonth(targetMonth);

        const maxDay = daysInMonth(d.getFullYear(), d.getMonth());
        d.setDate(Math.min(originalDay, maxDay));
        return d;
    }

    function addInterval(date, amount, unit) {
        if (unit === 'weeks') return addDays(date, amount * 7);
        if (unit === 'months') return addMonthsClamped(date, amount);
        return addDays(date, amount);
    }

    function diffDays(a, b) {
        const ms = (a.getTime() - b.getTime());
        return Math.floor(ms / (1000 * 60 * 60 * 24));
    }

    const _KS_RATES_CT = { uk: 1/1.17, pl: 1/0.233, se: 1/0.088, tr: 1/0.027 };
    const _KS_SYM_CT   = { uk:'£', pl:'zł', se:'kr', tr:'₺', default:'€' };
    const _KS_DEC_CT   = { se:0, tr:0 };
    function eur(amount) {
        const k = window._ksUserCurrKey || 'default';
        const rate = _KS_RATES_CT[k];
        const val  = rate ? (Number(amount) || 0) * rate : (Number(amount) || 0);
        const sym  = _KS_SYM_CT[k] || '€';
        const dec  = _KS_DEC_CT[k] ?? 2;
        return `${sym}${val.toFixed(dec)}`;
    }

    function confirmAction(message) {
        try {
            return window.confirm(String(message));
        } catch {
            // If confirm is unavailable, default to allowing the action.
            return true;
        }
    }

    function movementTypeLabel(type) {
        return type === 'expense' ? 'Gasto' : 'Ingreso';
    }

    function movementSignedAmount(movement) {
        const amount = Number(movement?.amount) || 0;
        const isIncome = movement?.type === 'liquidation';
        return isIncome ? amount : -Math.abs(amount);
    }

    function pct(amount) {
        const n = Number(amount) || 0;
        return `${n.toLocaleString('es-ES', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}%`;
    }

    function uid() {
        return `${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 9)}`;
    }

    function buildLiquidationsSeed() {
        // Fixed anchors provided by user
        const liquidations = [
            { id: 1, start: '2025-01-07', end: null, status: 'open' },
            { id: 2, start: '2024-12-10', end: '2025-01-07', status: 'paid' },
            { id: 3, start: '2024-11-12', end: '2024-12-10', status: 'paid' },
        ];

        // Generate remaining paid liquidations up to 10 total
        let nextId = 4;
        let cursorStart = parseISODate('2024-11-12');
        for (; nextId <= 10; nextId++) {
            const end = toISODate(cursorStart);
            const startDate = addDays(cursorStart, -28);
            const start = toISODate(startDate);
            liquidations.push({ id: nextId, start, end, status: 'paid' });
            cursorStart = startDate;
        }

        return liquidations;
    }

    function loadLiquidations() {
        try {
            const raw = localStorage.getItem(LEGACY_LIQUIDATIONS_KEY);
            if (!raw) return buildLiquidationsSeed();
            const arr = JSON.parse(raw);
            if (!Array.isArray(arr) || arr.length === 0) return buildLiquidationsSeed();
            return arr;
        } catch {
            return buildLiquidationsSeed();
        }
    }

    function saveLiquidations(liqs) {
        localStorage.setItem(LEGACY_LIQUIDATIONS_KEY, JSON.stringify(liqs));
    }

    // Estado actual viene de API (BD)
    let liquidations = [];

    function liquidationLabel(liq) {
        if (!liq) return '—';
        const end = liq.end ? liq.end : '…';
        const n = (liq.number != null ? liq.number : liq.id);
        return `#${n} · ${liq.start} → ${end}`;
    }

    function getLiquidationById(id) {
        const key = String(id);
        return liquidations.find(p => String(p.id) === key) || null;
    }

    function isAmazonAligned(movement) {
        // Default true for backwards compatibility
        return movement.amazonAligned !== false;
    }

    function loadMovements() {
        try {
            const raw = localStorage.getItem(LEGACY_STORAGE_KEY);
            if (!raw) return [];
            const arr = JSON.parse(raw);
            return Array.isArray(arr) ? arr : [];
        } catch {
            return [];
        }
    }

    function saveMovements(movs) {
        localStorage.setItem(LEGACY_STORAGE_KEY, JSON.stringify(movs));
    }

    function sumBy(list, predicate) {
        return list.reduce((acc, item) => acc + (predicate(item) ? (Number(item.amount) || 0) : 0), 0);
    }

    function authFetch(url, options = {}) {
        const api = window.KS_AUTH;
        if (api && typeof api.authFetch === 'function') return api.authFetch(url, options);
        
        const token = api?.getToken?.() || '';
        const authHeader = token ? { 'Authorization': 'Bearer ' + token } : {};
        const mergedHeaders = { ...authHeader, ...(options.headers || {}) };
        return fetch(url, { ...options, headers: mergedHeaders });
    }

    function apiBase() {
        const base = (typeof window.BACKEND_URL !== 'undefined' ? window.BACKEND_URL : '/api');
        return String(base || '/api').replace(/\/$/, '');
    }

    function apiUrl(path) {
        const p = String(path || '');
        if (!p.startsWith('/')) return `${apiBase()}/${p}`;
        return `${apiBase()}${p}`;
    }

    async function apiGetState(marketplace = null) {
        const base = '/contabilidad/state';
        const url = marketplace
            ? apiUrl(`${base}?marketplace=${encodeURIComponent(marketplace)}`)
            : apiUrl(base);
        const res = await authFetch(url, { method: 'GET' });
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error cargando contabilidad (${res.status})`);
        }
        return await res.json();
    }

    async function apiLiquidate(marketplace = null) {
        const base = '/contabilidad/liquidations/liquidate';
        const url = marketplace
            ? apiUrl(`${base}?marketplace=${encodeURIComponent(marketplace)}`)
            : apiUrl(base);
        const res = await authFetch(url, { method: 'POST' });
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error liquidando (${res.status})`);
        }
        return await res.json();
    }

    async function apiCreateLiquidation({ start, end, marketplace = null }) {
        const res = await authFetch(apiUrl('/contabilidad/liquidations'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ start, end: end || null, marketplace }),
        });
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error creando liquidación (${res.status})`);
        }
        return await res.json();
    }

    async function apiCreateLiquidationV2({ start, end, status, marketplace = null }) {
        const res = await authFetch(apiUrl('/contabilidad/liquidations'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ start, end: end || null, status, marketplace }),
        });
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error creando liquidación (${res.status})`);
        }
        return await res.json();
    }

    async function apiCreateMovementsBulk(movs) {
        const res = await authFetch(apiUrl('/contabilidad/movements/bulk'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ movements: movs || [] }),
        });
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error guardando (${res.status})`);
        }
        return await res.json();
    }

    async function apiDeleteMovement(id) {
        const res = await authFetch(apiUrl(`/contabilidad/movements/${encodeURIComponent(String(id))}`), { method: 'DELETE' });
        if (res.status === 204) return true;
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error eliminando (${res.status})`);
        }
        return true;
    }

    async function apiUploadAttachment(movementId, file) {
        const fd = new FormData();
        fd.append('file', file);
        const res = await authFetch(apiUrl(`/contabilidad/movements/${encodeURIComponent(movementId)}/attachment`), {
            method: 'POST',
            body: fd,
        });
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error subiendo adjunto (${res.status})`);
        }
        return await res.json();
    }

    async function apiDeleteAttachment(movementId) {
        const res = await authFetch(apiUrl(`/contabilidad/movements/${encodeURIComponent(movementId)}/attachment`), { method: 'DELETE' });
        if (res.status === 204) return true;
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error eliminando adjunto (${res.status})`);
        }
        return true;
    }

    async function openAttachment(movementId) {
        try {
            const res = await authFetch(apiUrl(`/contabilidad/movements/${encodeURIComponent(movementId)}/attachment`));
            if (!res.ok) { alert('No se pudo obtener el adjunto.'); return; }
            const blob = await res.blob();
            const blobUrl = URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = blobUrl;
            link.target = '_blank';
            link.rel = 'noopener';
            // Intentamos abrir inline (PDF/imagen); el navegador decidirá
            link.click();
            setTimeout(() => URL.revokeObjectURL(blobUrl), 30000);
        } catch (err) {
            alert('Error al abrir el adjunto: ' + (err?.message || err));
        }
    }

    async function apiListSnapshots() {
        const res = await authFetch(apiUrl('/contabilidad/snapshots'), { method: 'GET' });
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error listando backups (${res.status})`);
        }
        return await res.json();
    }

    async function apiGetSnapshot(dateStr) {
        const res = await authFetch(apiUrl(`/contabilidad/snapshots/${encodeURIComponent(String(dateStr))}`), { method: 'GET' });
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error cargando backup (${res.status})`);
        }
        return await res.json();
    }

    async function apiRestoreSnapshot(dateStr) {
        const res = await authFetch(apiUrl(`/contabilidad/snapshots/${encodeURIComponent(String(dateStr))}/restore`), { method: 'POST' });
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error restaurando backup (${res.status})`);
        }
        return await res.json();
    }

    async function loadBillingConfig() {
        try {
            const res = await authFetch(apiUrl('/billing/config'));
            if (res.ok) billingConfig = await res.json();
        } catch (_) {}
    }

    async function apiCreateInvoice(payload) {
        const res = await authFetch(apiUrl('/invoices'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error creando factura (${res.status})`);
        }
        return await res.json();
    }

    async function apiGetInvoiceByMovement(movementId) {
        const res = await authFetch(apiUrl(`/invoices/${encodeURIComponent(String(movementId))}`));
        if (res.status === 404) return null;
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error cargando factura (${res.status})`);
        }
        return await res.json();
    }

    async function apiUpdateInvoice(invoiceId, payload) {
        const res = await authFetch(apiUrl(`/invoices/${encodeURIComponent(String(invoiceId))}`), {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            throw new Error(txt || `Error actualizando factura (${res.status})`);
        }
        return await res.json();
    }

    async function reloadState({ keepSelection = true } = {}) {
        const mktParam = (activeMkt && activeMkt !== 'all') ? activeMkt : null;
        const data = (viewMode === 'snapshot' && snapshotDate)
            ? await apiGetSnapshot(snapshotDate)
            : await apiGetState(mktParam);
        liquidations = Array.isArray(data?.liquidations) ? data.liquidations : [];
        movements = Array.isArray(data?.movements) ? data.movements : [];

        if (viewMode === 'live' && liquidations.length === 0) {
            selectedPeriodId = null;
            setTab('resumen');
            showForm('liquidation');
            rerender();
            return;
        }

        const hasSelected = keepSelection && selectedPeriodId && getLiquidationById(selectedPeriodId);
        if (!hasSelected) {
            const open = liquidations.find(p => p.status === 'open') || null;
            selectedPeriodId = open ? String(open.id) : (liquidations[0] ? String(liquidations[0].id) : null);
        }

        rerender();
    }

    function computeTotals(movs) {
        const amazonPaid = sumBy(movs, m => m.type === 'liquidation' && isAmazonAligned(m) && getLiquidationById(m.periodId)?.status === 'paid');
        const amazonOpen = sumBy(movs, m => m.type === 'liquidation' && isAmazonAligned(m) && getLiquidationById(m.periodId)?.status === 'open');
        const otherIncomeBank = sumBy(movs, m => m.type === 'liquidation' && !isAmazonAligned(m));
        const expensesAll = sumBy(movs, m => m.type === 'expense');

        const saldoBanco = amazonPaid + otherIncomeBank - expensesAll;
        const pendiente = amazonOpen;
        const saldoTotal = saldoBanco + pendiente;

        return {
            amazonPaid,
            amazonOpen,
            otherIncomeBank,
            expensesAll,
            saldoBanco,
            pendiente,
            saldoTotal,
        };
    }

    function computePeriodPL(movs, periodId) {
        const ingresos = sumBy(movs, m => m.periodId === periodId && m.type === 'liquidation');
        const gastos = sumBy(movs, m => m.periodId === periodId && m.type === 'expense');
        return { ingresos, gastos, neto: ingresos - gastos };
    }

    function getOpenAndLastPaid() {
        const open = liquidations.find(p => p.status === 'open') || null;
        const paid = liquidations.filter(p => p.status === 'paid' && p.end);
        let lastPaid = null;
        for (const p of paid) {
            if (!lastPaid) {
                lastPaid = p;
                continue;
            }
            if (parseISODate(p.end).getTime() > parseISODate(lastPaid.end).getTime()) lastPaid = p;
        }
        return { open, lastPaid };
    }

    function getSidebarLiquidations() {
        return liquidations
            .slice()
            .sort((a, b) => parseISODate(b.start).getTime() - parseISODate(a.start).getTime())
            .slice(0, 10);
    }

    function byDateAsc(a, b) {
        return parseISODate(a.date).getTime() - parseISODate(b.date).getTime();
    }

    function byDateDesc(a, b) {
        return parseISODate(b.date).getTime() - parseISODate(a.date).getTime();
    }

    function inRange(isoDate, fromIso, toIso) {
        if (!isoDate) return false;
        if (fromIso && isoDate < fromIso) return false;
        if (toIso && isoDate > toIso) return false;
        return true;
    }

    function getFilteredMovementsForCharts() {
        const fromIso = chartRange.from;
        const toIso = chartRange.to;
        const base = (!fromIso && !toIso)
            ? movements.slice()
            : movements.filter(m => inRange(String(m.date || ''), fromIso, toIso));

        return base.filter((m) => {
            if (m.type === 'expense') return chartFilters.includeExpenses;
            if (m.type === 'liquidation') {
                const isAligned = isAmazonAligned(m);
                return isAligned ? chartFilters.includeAmazonAligned : chartFilters.includeBankIncome;
            }
            return true;
        });
    }

    function cssVar(name, fallback) {
        try {
            const v = getComputedStyle(document.documentElement).getPropertyValue(name);
            const s = String(v || '').trim();
            return s || fallback;
        } catch {
            return fallback;
        }
    }

    function hexToRgba(color, alpha) {
        const s = String(color || '').trim();
        if (!s) return `rgba(255,255,255,${alpha})`;

        const m = s.match(/^rgba?\(([^)]+)\)$/i);
        if (m) {
            const parts = m[1].split(',').map(x => String(x).trim());
            const r = Number(parts[0]);
            const g = Number(parts[1]);
            const b = Number(parts[2]);
            if (Number.isFinite(r) && Number.isFinite(g) && Number.isFinite(b)) {
                return `rgba(${r},${g},${b},${alpha})`;
            }
            return `rgba(255,255,255,${alpha})`;
        }

        const h0 = s.startsWith('#') ? s.slice(1) : s;
        const h = String(h0).trim();
        if (h.length === 3) {
            const r = parseInt(h[0] + h[0], 16);
            const g = parseInt(h[1] + h[1], 16);
            const b = parseInt(h[2] + h[2], 16);
            return `rgba(${r},${g},${b},${alpha})`;
        }
        if (h.length === 6) {
            const r = parseInt(h.slice(0, 2), 16);
            const g = parseInt(h.slice(2, 4), 16);
            const b = parseInt(h.slice(4, 6), 16);
            return `rgba(${r},${g},${b},${alpha})`;
        }

        return `rgba(255,255,255,${alpha})`;
    }

    function groupSumByDate(movs, predicate) {
        const map = new Map();
        for (const m of movs) {
            if (!predicate(m)) continue;
            const d = String(m.date || '');
            if (!d) continue;
            const prev = map.get(d) || 0;
            map.set(d, prev + (Number(m.amount) || 0));
        }
        const labels = Array.from(map.keys()).sort();
        return { labels, values: labels.map(l => map.get(l) || 0) };
    }

    function groupAvgTicketByDate(movs) {
        const map = new Map();
        for (const m of movs) {
            if (!m?.meta?.sale) continue;
            const d = String(m.date || '');
            if (!d) continue;
            const units = Number(m.meta?.units) || 0;
            const revenue = Number(m.amount) || 0;
            const prev = map.get(d) || { units: 0, revenue: 0 };
            map.set(d, { units: prev.units + units, revenue: prev.revenue + revenue });
        }
        const labels = Array.from(map.keys()).sort();
        const unitsSeries = labels.map(l => (map.get(l)?.units || 0));
        const avgTicket = labels.map(l => {
            const x = map.get(l) || { units: 0, revenue: 0 };
            return x.units > 0 ? (x.revenue / x.units) : 0;
        });
        return { labels, unitsSeries, avgTicket };
    }

    function topProductsByUnits(movs, limit = 10) {
        const map = new Map();
        for (const m of movs) {
            if (!m?.meta?.sale) continue;
            const asin = String(m.meta?.asin || '').trim();
            if (!asin) continue;
            const units = Number(m.meta?.units) || 0;
            map.set(asin, (map.get(asin) || 0) + units);
        }
        const arr = Array.from(map.entries()).sort((a, b) => (b[1] || 0) - (a[1] || 0)).slice(0, limit);
        return { labels: arr.map(x => x[0]), values: arr.map(x => x[1]) };
    }

    function topProductsByProfit(movs, limit = 10) {
        const revenueByAsin = new Map();
        const costByAsin = new Map();

        for (const m of movs) {
            if (m?.meta?.sale) {
                const asin = String(m.meta?.asin || '').trim();
                if (!asin) continue;
                const rev = Number(m.amount) || 0;
                revenueByAsin.set(asin, (revenueByAsin.get(asin) || 0) + rev);
                continue;
            }

            if (m?.meta?.supplier) {
                const asin = String(m.meta?.asin || '').trim();
                if (!asin) continue;
                const cost = Math.abs(Number(m.amount) || 0);
                costByAsin.set(asin, (costByAsin.get(asin) || 0) + cost);
            }
        }

        const asins = new Set([...revenueByAsin.keys(), ...costByAsin.keys()]);
        const arr = [];
        for (const asin of asins) {
            const rev = revenueByAsin.get(asin) || 0;
            const cost = costByAsin.get(asin) || 0;
            if (rev <= 0 && cost <= 0) continue;
            const profit = rev - cost;
            arr.push({ asin, profit, rev, cost });
        }

        arr.sort((a, b) => (b.profit || 0) - (a.profit || 0));
        const top = arr.slice(0, limit);
        return {
            labels: top.map(x => x.asin),
            values: top.map(x => x.profit),
        };
    }

    function expensesByCategory(movs) {
        const map = new Map();
        for (const m of movs) {
            if (m.type !== 'expense') continue;
            const cat = String(m.category || 'Sin categoría');
            const amt = Math.abs(Number(m.amount) || 0);
            map.set(cat, (map.get(cat) || 0) + amt);
        }
        const arr = Array.from(map.entries()).sort((a, b) => (b[1] || 0) - (a[1] || 0)).slice(0, 12);
        return { labels: arr.map(x => x[0]), values: arr.map(x => x[1]) };
    }

    function plByPeriod(movs) {
        const items = getSidebarLiquidations().map(p => {
            const pl = computePeriodPL(movs, String(p.id));
            const label = `#${p.number != null ? p.number : p.id}`;
            return { label, value: pl.neto || 0 };
        });
        items.sort((a, b) => (b.value || 0) - (a.value || 0));
        return {
            labels: items.map(x => x.label),
            values: items.map(x => x.value),
        };
    }

    function computeBalancesOverTime(movs) {
        // Evolución por día: ingresos alineados a Amazon se consideran pendiente
        // hasta que la liquidación esté pagada.
        const labels = Array.from(new Set(movs.map(m => String(m.date || '')))).filter(Boolean).sort();
        let bank = 0;
        let pending = 0;

        const byDate = new Map();
        for (const m of movs) {
            const d = String(m.date || '');
            if (!d) continue;
            const arr = byDate.get(d) || [];
            arr.push(m);
            byDate.set(d, arr);
        }

        const bankSeries = [];
        const pendingSeries = [];
        const totalSeries = [];

        for (const d of labels) {
            const dayMovs = byDate.get(d) || [];
            for (const m of dayMovs) {
                const amt = Number(m.amount) || 0;
                if (m.type === 'expense') {
                    bank -= Math.abs(amt);
                    continue;
                }
                // income
                if (!isAmazonAligned(m)) {
                    bank += amt;
                    continue;
                }
                const liq = getLiquidationById(m.periodId);
                if (liq?.status === 'paid') {
                    bank += amt;
                } else {
                    pending += amt;
                }
            }

            // Cuando una liquidación pasa de open->paid, los movimientos del periodo
            // seguirán estando marcados como 'open' en fechas anteriores; no re-procesamos histórico.
            // (Es una estimación por día basada en el estado actual.)
            bankSeries.push(bank);
            pendingSeries.push(pending);
            totalSeries.push(bank + pending);
        }

        return { labels, bankSeries, pendingSeries, totalSeries };
    }

    function renderCharts() {
        const ChartLib = window.Chart;
        if (!ChartLib) return;

        const panel = el('ks-ct-tab-graficos');
        if (!panel || panel.hidden) return;

        const movs = getFilteredMovementsForCharts();

        const colorText = cssVar('--ct-text', 'rgba(255,255,255,0.92)');
        const colorMuted = cssVar('--ct-muted', 'rgba(255,255,255,0.68)');
        const colorPurple = cssVar('--ct-purple', '#9678ff');
        const colorRed = cssVar('--ct-red', '#ff5050');
        const colorGreen = cssVar('--ct-green', '#50dc82');
        const colorYellow = cssVar('--ct-yellow', '#f0b429');

        const axis = {
            x: { ticks: { color: colorMuted } },
            y: { ticks: { color: colorMuted } },
        };
        const legend = { labels: { color: colorText } };

        // Ingresos vs Gastos
        const inc = groupSumByDate(movs, m => m.type === 'liquidation');
        const exp = groupSumByDate(movs, m => m.type === 'expense');
        const labelsIE = Array.from(new Set([...inc.labels, ...exp.labels])).sort();
        const incVals = labelsIE.map(d => (inc.labels.includes(d) ? (inc.values[inc.labels.indexOf(d)] || 0) : 0));
        const expVals = labelsIE.map(d => (exp.labels.includes(d) ? (exp.values[exp.labels.indexOf(d)] || 0) : 0));

        charts.incomeExpense?.destroy?.();
        const ctxIE = el('ks-ct-chart-income-expense')?.getContext?.('2d');
        if (ctxIE) {
            charts.incomeExpense = new ChartLib(ctxIE, {
                type: 'line',
                data: {
                    labels: labelsIE,
                    datasets: [
                        { label: 'Ingresos', data: incVals, borderColor: hexToRgba(colorPurple, 0.9), backgroundColor: hexToRgba(colorPurple, 0.2), tension: 0.25 },
                        { label: 'Gastos', data: expVals.map(x => Math.abs(x)), borderColor: hexToRgba(colorRed, 0.9), backgroundColor: hexToRgba(colorRed, 0.2), tension: 0.25 },
                    ],
                },
                options: { responsive: true, maintainAspectRatio: false, plugins: { legend }, scales: axis },
            });
        }

        // Banco / Pendiente / Total
        const bal = computeBalancesOverTime(movs);
        charts.balance?.destroy?.();
        const ctxB = el('ks-ct-chart-balance')?.getContext?.('2d');
        if (ctxB) {
            charts.balance = new ChartLib(ctxB, {
                type: 'line',
                data: {
                    labels: bal.labels,
                    datasets: [
                        { label: 'Saldo disponible', data: bal.bankSeries, borderColor: hexToRgba(colorGreen, 0.9), tension: 0.25 },
                        { label: 'Pendiente Amazon', data: bal.pendingSeries, borderColor: hexToRgba(colorYellow, 0.9), tension: 0.25 },
                        { label: 'Total', data: bal.totalSeries, borderColor: hexToRgba(colorPurple, 0.9), tension: 0.25 },
                    ],
                },
                options: { responsive: true, maintainAspectRatio: false, plugins: { legend }, scales: axis },
            });
        }

        // Neto por liquidación
        const pl = plByPeriod(movs);
        charts.plByPeriod?.destroy?.();
        const ctxPL = el('ks-ct-chart-pl-by-period')?.getContext?.('2d');
        if (ctxPL) {
            charts.plByPeriod = new ChartLib(ctxPL, {
                type: 'bar',
                data: { labels: pl.labels, datasets: [{ label: 'Neto', data: pl.values, backgroundColor: hexToRgba(colorPurple, 0.35) }] },
                options: { responsive: true, maintainAspectRatio: false, plugins: { legend }, scales: axis },
            });
        }

        // Gastos por categoría
        const expCat = expensesByCategory(movs);
        charts.expensesByCat?.destroy?.();
        const ctxEC = el('ks-ct-chart-expenses-by-cat')?.getContext?.('2d');
        if (ctxEC) {
            charts.expensesByCat = new ChartLib(ctxEC, {
                type: 'bar',
                data: { labels: expCat.labels, datasets: [{ label: 'Gasto', data: expCat.values, backgroundColor: hexToRgba(colorRed, 0.35) }] },
                options: { responsive: true, maintainAspectRatio: false, plugins: { legend }, scales: axis },
            });
        }

        // Ventas: unidades + ticket medio
        const sales = groupAvgTicketByDate(movs);
        charts.sales?.destroy?.();
        const ctxS = el('ks-ct-chart-sales')?.getContext?.('2d');
        if (ctxS) {
            charts.sales = new ChartLib(ctxS, {
                data: {
                    labels: sales.labels,
                    datasets: [
                        { type: 'bar', label: 'Unidades', data: sales.unitsSeries, backgroundColor: hexToRgba(colorGreen, 0.35), yAxisID: 'y' },
                        { type: 'line', label: 'Ticket medio (€)', data: sales.avgTicket, borderColor: hexToRgba(colorYellow, 0.9), tension: 0.25, yAxisID: 'y1' },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: { legend },
                    scales: {
                        x: { ticks: { color: colorMuted } },
                        y: { position: 'left', ticks: { color: colorMuted } },
                        y1: { position: 'right', grid: { drawOnChartArea: false }, ticks: { color: colorMuted } },
                    },
                },
            });
        }

        // Top productos más rentables
        const top = topProductsByProfit(movs, 10);
        charts.topProducts?.destroy?.();
        const ctxTP = el('ks-ct-chart-top-products')?.getContext?.('2d');
        if (ctxTP) {
            charts.topProducts = new ChartLib(ctxTP, {
                type: 'bar',
                data: { labels: top.labels, datasets: [{ label: 'Beneficio', data: top.values, backgroundColor: hexToRgba(colorPurple, 0.35) }] },
                options: { responsive: true, maintainAspectRatio: false, plugins: { legend }, scales: axis },
            });
        }
    }

    function el(id) {
        return document.getElementById(id);
    }

    function initRecurringControls(formEl) {
        const toggle = formEl.querySelector('input[name="recurring"]');
        if (!toggle) return;

        const fieldHosts = Array.from(formEl.querySelectorAll('[data-recurring-field]'));

        const startTodayToggle = formEl.querySelector('input[name="recurringStartToday"]');
        const dateInput = formEl.querySelector('input[name="date"]');
        const todayIso = toISODate(new Date());

        function setRequired(host, required) {
            const input = host.querySelector('input, select, textarea');
            if (!input) return;
            input.required = required;
        }

        function sync() {
            const enabled = toggle.checked;
            fieldHosts.forEach(h => {
                if (enabled) {
                    h.removeAttribute('hidden');
                    // Check if it's a check or a field to set the right display
                    if (h.classList.contains('ks-ct-check')) {
                        h.style.display = 'flex';
                    } else {
                        h.style.display = 'grid'; // .ks-ct-field uses display: grid
                    }
                } else {
                    h.setAttribute('hidden', 'true');
                    h.style.display = 'none';
                }
                setRequired(h, enabled);
            });

            if (startTodayToggle) {
                startTodayToggle.disabled = !enabled;
                if (!enabled) {
                    startTodayToggle.checked = false;
                }
            }

            if (dateInput) {
                if (enabled && startTodayToggle?.checked) {
                    dateInput.value = todayIso;
                    dateInput.disabled = true;
                } else {
                    dateInput.disabled = false;
                }
            }
        }

        toggle.addEventListener('change', sync);
        if (startTodayToggle) startTodayToggle.addEventListener('change', sync);
        sync();
    }

    function setTab(tab) {
        currentTab = tab;
        const tabButtons = document.querySelectorAll('.ks-ct-tab');
        tabButtons.forEach(b => {
            const active = b.dataset.tab === tab;
            b.classList.toggle('active', active);
            b.setAttribute('aria-selected', active ? 'true' : 'false');
        });

        el('ks-ct-tab-resumen').hidden = tab !== 'resumen';
        el('ks-ct-tab-historial').hidden = tab !== 'historial';
        el('ks-ct-tab-metricas').hidden = tab !== 'metricas';
        const gfx = el('ks-ct-tab-graficos');
        if (gfx) gfx.hidden = tab !== 'graficos';

        if (tab === 'graficos') {
            renderCharts();
        }
    }

    function renderPeriods(movs, selectedPeriodId, onSelect) {
        const host = el('ks-ct-periods');
        host.innerHTML = '';

        for (const p of getSidebarLiquidations()) {
            const pl = computePeriodPL(movs, p.id);
            const item = document.createElement('button');
            item.type = 'button';
            item.className = 'ks-ct-period';
            if (String(p.id) === String(selectedPeriodId)) item.classList.add('active');

            const badgeClass = p.status === 'open' ? 'ks-ct-badge-open' : 'ks-ct-badge-paid';
            const badgeText = p.status === 'open' ? 'ABIERTO' : 'PAGADO';

            item.innerHTML = `
                <div class="ks-ct-period-top">
                    <div class="ks-ct-period-id">Liquidación #${p.number != null ? p.number : p.id}</div>
                    <span class="ks-ct-badge ${badgeClass}">${badgeText}</span>
                </div>
                <div class="ks-ct-period-dates">${p.start} → ${p.end ? p.end : '…'}</div>
                <div class="ks-ct-period-net">
                    <span class="ks-ct-period-net-k">Neto</span>
                    <span class="ks-ct-period-net-v ${pl.neto >= 0 ? 'ks-ct-pos' : 'ks-ct-neg'}">${eur(pl.neto)}</span>
                </div>
            `;

            item.addEventListener('click', () => onSelect(String(p.id)));
            host.appendChild(item);
        }
    }

    function renderResumen(movs, selectedPeriodId) {
        const totals = computeTotals(movs);

        el('ks-ct-saldo-banco').textContent = eur(totals.saldoBanco);
        el('ks-ct-pendiente').textContent = eur(totals.pendiente);
        el('ks-ct-saldo-total').textContent = eur(totals.saldoTotal);

        const { open, lastPaid } = getOpenAndLastPaid();
        const today = new Date();
        let meta = '—';
        if (open) {
            let cycleDays = DEFAULT_AMAZON_CYCLE_DAYS;
            if (lastPaid && lastPaid.start && lastPaid.end) {
                const inferred = Math.abs(diffDays(parseISODate(lastPaid.end), parseISODate(lastPaid.start)));
                if (inferred >= 7 && inferred <= 45) cycleDays = inferred;
            }

            const settle = addDays(parseISODate(open.start), cycleDays);
            const deposit = addDays(settle, DEFAULT_BANK_DELAY_DAYS);
            const remaining = Math.max(0, Math.ceil((deposit.getTime() - today.getTime()) / (1000 * 60 * 60 * 24)));
            const openDays = Math.max(0, diffDays(today, parseISODate(open.start)));
            meta = `${remaining} días aprox. para cobro · ciclo ~${cycleDays}d · +${DEFAULT_BANK_DELAY_DAYS}d banco · abierto ${openDays}d`;
        }
        el('ks-ct-pendiente-meta').textContent = meta;

        const selectedLiq = getLiquidationById(selectedPeriodId);
        el('ks-ct-period-label').textContent = liquidationLabel(selectedLiq);

        const pl = computePeriodPL(movs, selectedPeriodId);
        el('ks-ct-pl-ingresos').textContent = eur(pl.ingresos);
        el('ks-ct-pl-gastos').textContent = eur(pl.gastos);
        el('ks-ct-pl-neto').textContent = eur(pl.neto);
        el('ks-ct-pl-neto').classList.toggle('ks-ct-pos', pl.neto >= 0);
        el('ks-ct-pl-neto').classList.toggle('ks-ct-neg', pl.neto < 0);

        // IVA resumen de liquidación
        const periodMovs2 = movs.filter(m => m.periodId === selectedPeriodId);
        const ivaRep = periodMovs2.filter(m => m.type === 'liquidation').reduce((s, m) => s + (Number(m.iva_amount) || 0), 0);
        const ivaSop = periodMovs2.filter(m => m.type === 'expense').reduce((s, m) => s + (Number(m.iva_amount) || 0), 0);
        let ivaRep_el = el('ks-ct-pl-iva-rep');
        let ivaSop_el = el('ks-ct-pl-iva-sop');
        if (!ivaRep_el) {
            const plGrid = el('ks-ct-pl-neto').closest('.ks-ct-pl');
            ivaRep_el = document.createElement('div');
            ivaRep_el.id = 'ks-ct-pl-iva-rep';
            ivaRep_el.className = 'ks-ct-pl-item ks-ct-pl-iva-item';
            plGrid?.appendChild(ivaRep_el);
            ivaSop_el = document.createElement('div');
            ivaSop_el.id = 'ks-ct-pl-iva-sop';
            ivaSop_el.className = 'ks-ct-pl-item ks-ct-pl-iva-item';
            plGrid?.appendChild(ivaSop_el);
        }
        if (ivaRep > 0 || ivaSop > 0) {
            ivaRep_el.innerHTML = `<div class="ks-ct-pl-k">IVA repercutido</div><div class="ks-ct-pl-v">${eur(ivaRep)}</div>`;
            ivaSop_el.innerHTML = `<div class="ks-ct-pl-k">IVA soportado</div><div class="ks-ct-pl-v">${eur(ivaSop)}</div>`;
            ivaRep_el.hidden = false;
            ivaSop_el.hidden = false;
        } else {
            ivaRep_el.hidden = true;
            ivaSop_el.hidden = true;
        }

        const tbody = el('ks-ct-period-movs');
        tbody.innerHTML = '';

        const periodMovs = movs
            .filter(m => m.periodId === selectedPeriodId)
            .slice()
            .sort(byDateAsc);

        for (const m of periodMovs) {
            const tr = document.createElement('tr');
            const amount = Number(m.amount) || 0;
            const isIncome = m.type === 'liquidation';
            const displayAmount = isIncome ? amount : -Math.abs(amount);
            const isSale = !!(m.meta?.sale);
            if (isSale) tr.style.cursor = 'pointer';
            const delDisabled = isReadOnlyMode() ? 'disabled' : '';

            const catBadgeR = m.category
                ? `<span class="ks-ct-cat-badge">${escapeHtml(m.category)}</span>`
                : '—';
            const attachBtn = m.has_attachment
                ? `<button class="ks-ct-iconbtn ks-ct-btn-attach" type="button" data-attach="${m.id}" aria-label="Ver adjunto" title="Ver factura adjunta">📎</button>`
                : '';
            tr.innerHTML = `
                <td class="ks-ct-td-date">${m.date}</td>
                <td class="ks-ct-td-desc">${escapeHtml(m.description || '')}${isSale ? ' <span style="font-size:0.7rem;color:#7c3aed;">📄</span>' : ''}</td>
                <td class="ks-ct-td-cat">${catBadgeR}</td>
                <td class="ks-ct-td-channel">${escapeHtml(m.channel || '')}</td>
                <td class="ks-ct-td-amount ${isIncome ? 'ks-ct-pos' : 'ks-ct-neg'}">${eur(displayAmount)}</td>
                <td class="ks-ct-td-actions">${attachBtn}<button class="ks-ct-iconbtn ks-ct-btn-delete" type="button" data-del="${m.id}" aria-label="Eliminar" ${delDisabled}>✕</button></td>
            `;

            if (isSale) {
                tr.addEventListener('click', (e) => {
                    if (!e.target.closest('button')) {
                        openInvoicePanel(m);
                    }
                });
            }

            tbody.appendChild(tr);
        }

        tbody.querySelectorAll('button[data-del]').forEach(btn => {
            btn.addEventListener('click', () => {
                if (isReadOnlyMode()) return;
                const id = btn.getAttribute('data-del');
                deleteMovement(id).catch(() => {});
            });
        });
        tbody.querySelectorAll('button[data-attach]').forEach(btn => {
            btn.addEventListener('click', () => {
                openAttachment(btn.getAttribute('data-attach'));
            });
        });
    }

    function renderHistorial(movs) {
        const tbody = el('ks-ct-all-movs');
        tbody.innerHTML = '';

        const all = movs.slice().sort(byDateDesc);
        for (const m of all) {
            const p = getLiquidationById(m.periodId);
            const tr = document.createElement('tr');
            const amount = Number(m.amount) || 0;
            const isIncome = m.type === 'liquidation';
            const displayAmount = isIncome ? amount : -Math.abs(amount);
            const isSale = !!(m.meta?.sale);
            if (isSale) tr.style.cursor = 'pointer';
            const catBadge = m.category
                ? `<span class="ks-ct-cat-badge">${escapeHtml(m.category)}</span>`
                : '—';
            const ivaTag = m.iva_pct > 0
                ? `<span style="font-size:0.68rem;color:#6b7280;"> IVA ${m.iva_pct}%</span>`
                : '';
            const attachIcon = m.has_attachment
                ? ` <button class="ks-ct-iconbtn ks-ct-btn-attach" type="button" data-attach="${m.id}" aria-label="Ver adjunto" title="Ver factura adjunta" style="font-size:0.75rem;padding:0.1rem 0.25rem;">📎</button>`
                : '';
            tr.innerHTML = `
                <td class="ks-ct-td-date">${m.date}</td>
                <td class="ks-ct-td-desc">${escapeHtml(m.description || '')}${isSale ? ' <span style="font-size:0.7rem;color:#7c3aed;">📄</span>' : ''}${attachIcon}</td>
                <td class="ks-ct-td-cat">${catBadge}</td>
                <td class="ks-ct-td-channel">${escapeHtml(m.channel || '')}</td>
                <td class="ks-ct-td-period">${p ? `#${p.id}` : '—'}</td>
                <td class="ks-ct-td-amount ${isIncome ? 'ks-ct-pos' : 'ks-ct-neg'}">${eur(displayAmount)}${ivaTag}</td>
            `;
            if (isSale) {
                tr.addEventListener('click', (e) => {
                    if (!e.target.closest('button')) openInvoicePanel(m);
                });
            }
            tbody.appendChild(tr);
        }
        tbody.querySelectorAll('button[data-attach]').forEach(btn => {
            btn.addEventListener('click', () => openAttachment(btn.getAttribute('data-attach')));
        });
    }

    function exportHistorialCSV(movs) {
        const filterLiqSel = el('ks-ct-hist-filter-liq');
        const filterLiq = filterLiqSel ? filterLiqSel.value : '';
        let rows = movs.slice().sort(byDateDesc);
        if (filterLiq) rows = rows.filter(m => String(m.periodId) === filterLiq);
        const header = ['Fecha', 'Descripción', 'Categoría', 'Canal', 'Importe', 'IVA%', 'Base imponible', 'IVA importe', 'Liquidación'];
        const lines = rows.map(m => {
            const p = getLiquidationById(m.periodId);
            const isIncome = m.type === 'liquidation';
            const signed = isIncome ? Math.abs(Number(m.amount) || 0) : -(Math.abs(Number(m.amount) || 0));
            return [
                m.date,
                m.description || '',
                m.category || '',
                m.channel || '',
                signed.toFixed(2),
                m.iva_pct != null ? m.iva_pct : 0,
                m.iva_base != null ? m.iva_base.toFixed(2) : Math.abs(Number(m.amount) || 0).toFixed(2),
                m.iva_amount != null ? m.iva_amount.toFixed(2) : '0.00',
                p ? `#${p.number != null ? p.number : p.id}` : '',
            ].map(v => '"' + String(v).replace(/"/g, '""') + '"').join(',');
        });
        const csv = [header.map(h => `"${h}"`).join(','), ...lines].join('\n');
        const d = new Date();
        const ym = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
        const a = document.createElement('a');
        a.href = 'data:text/csv;charset=utf-8,﻿' + encodeURIComponent(csv);
        a.download = `openprofit-historial-${ym}.csv`;
        a.click();
    }

    function renderMetricas(movs) {
        const ingresosTotales = sumBy(movs, m => m.type === 'liquidation');
        const gastosTotales = sumBy(movs, m => m.type === 'expense');
        const beneficio = ingresosTotales - gastosTotales;
        const margen = ingresosTotales > 0 ? ((beneficio / ingresosTotales) * 100) : 0;

        el('ks-ct-kpi-ingresos').textContent = eur(ingresosTotales);
        el('ks-ct-kpi-gastos').textContent = eur(gastosTotales);
        el('ks-ct-kpi-neto').textContent = eur(beneficio);
        el('ks-ct-kpi-neto').classList.toggle('ks-ct-pos', beneficio >= 0);
        el('ks-ct-kpi-neto').classList.toggle('ks-ct-neg', beneficio < 0);
        el('ks-ct-kpi-margen').textContent = pct(margen);

        const totals = computeTotals(movs);
        const cashflow = el('ks-ct-cashflow');
        cashflow.innerHTML = '';

        const cfRows = [
            { k: 'Cobrado (Amazon)', v: eur(totals.amazonPaid), cls: 'ks-ct-pos' },
            { k: 'Pendiente (Amazon)', v: eur(totals.amazonOpen), cls: 'ks-ct-warn' },
            { k: 'Total Amazon', v: eur(totals.amazonPaid + totals.amazonOpen), cls: '' },
            { k: 'Gastos', v: eur(-Math.abs(totals.expensesAll)), cls: 'ks-ct-neg' },
            { k: 'Saldo Disponible', v: eur(totals.saldoBanco), cls: totals.saldoBanco >= 0 ? 'ks-ct-pos' : 'ks-ct-neg' },
            { k: 'Saldo Total', v: eur(totals.saldoTotal), cls: '' },
        ];

        for (const r of cfRows) {
            const row = document.createElement('div');
            row.className = 'ks-ct-cf-row';
            row.innerHTML = `
                <div class="ks-ct-cf-k">${escapeHtml(r.k)}</div>
                <div class="ks-ct-cf-v ${r.cls}">${escapeHtml(r.v)}</div>
            `;
            cashflow.appendChild(row);
        }

        const byCat = new Map();
        for (const m of movs) {
            if (m.type !== 'expense') continue;
            const cat = m.category || 'Otros';
            byCat.set(cat, (byCat.get(cat) || 0) + (Number(m.amount) || 0));
        }

        const barsHost = el('ks-ct-expenses-by-cat');
        barsHost.innerHTML = '';
        const totalExpenses = Math.max(0, gastosTotales);
        const categories = Array.from(byCat.entries())
            .sort((a, b) => (b[1] || 0) - (a[1] || 0));

        if (categories.length === 0) {
            barsHost.innerHTML = '<div class="ks-ct-empty">Sin gastos todavía.</div>';
        } else {
            for (const [cat, amt] of categories) {
                const pctWidth = totalExpenses > 0 ? Math.max(0, Math.min(100, (amt / totalExpenses) * 100)) : 0;
                const row = document.createElement('div');
                row.className = 'ks-ct-barrow';
                row.innerHTML = `
                    <div class="ks-ct-barhead">
                        <div class="ks-ct-barlabel">${escapeHtml(cat)}</div>
                        <div class="ks-ct-barvalue ks-ct-neg">${eur(-Math.abs(amt))}</div>
                    </div>
                    <div class="ks-ct-bartrack"><div class="ks-ct-barfill" style="width:${pctWidth}%;"></div></div>
                `;
                barsHost.appendChild(row);
            }
        }

        const resultsHost = el('ks-ct-period-results');
        resultsHost.innerHTML = '';
        const plByPeriodList = getSidebarLiquidations().map(p => ({ p, ...computePeriodPL(movs, p.id) }));
        const maxAbs = Math.max(1, ...plByPeriodList.map(x => Math.abs(x.neto || 0)));
        for (const x of plByPeriodList) {
            const width = Math.round((Math.abs(x.neto) / maxAbs) * 100);
            const row = document.createElement('div');
            row.className = 'ks-ct-pr-row';
            row.innerHTML = `
                <div class="ks-ct-pr-k">#${x.p.id}</div>
                <div class="ks-ct-pr-bar">
                    <div class="ks-ct-pr-fill ${x.neto >= 0 ? 'ks-ct-fill-pos' : 'ks-ct-fill-neg'}" style="width:${width}%;"></div>
                </div>
                <div class="ks-ct-pr-v ${x.neto >= 0 ? 'ks-ct-pos' : 'ks-ct-neg'}">${eur(x.neto)}</div>
            `;
            resultsHost.appendChild(row);
        }

        // ── Comparativa de liquidaciones ──────────────────────────────
        renderComparativa(movs);
    }

    function renderComparativa(movs) {
        const liqList = getSidebarLiquidations();
        let compHost = el('ks-ct-comparativa');
        if (!compHost) {
            const metricas = el('ks-ct-tab-metricas');
            if (!metricas) return;
            const section = document.createElement('div');
            section.className = 'ks-ct-panel';
            section.style.marginTop = '1rem';
            section.innerHTML = `
                <div class="ks-ct-panel-header"><div class="ks-ct-panel-title">Comparar liquidaciones</div></div>
                <div style="display:flex;gap:1rem;flex-wrap:wrap;align-items:flex-end;margin-bottom:0.75rem">
                    <label class="ks-ct-field" style="min-width:160px">Liquidación A
                        <select id="ks-ct-comp-a"></select>
                    </label>
                    <label class="ks-ct-field" style="min-width:160px">Liquidación B
                        <select id="ks-ct-comp-b"></select>
                    </label>
                </div>
                <div id="ks-ct-comparativa"></div>
            `;
            metricas.appendChild(section);
            compHost = el('ks-ct-comparativa');
        }

        const selA = el('ks-ct-comp-a');
        const selB = el('ks-ct-comp-b');
        if (!selA || !selB) return;

        function buildOptions(exclude) {
            return liqList.map(p => {
                const n = p.number != null ? p.number : p.id;
                const label = `#${n} · ${p.start}${p.end ? ' → ' + p.end : ''}`;
                return `<option value="${escapeHtml(String(p.id))}">${escapeHtml(label)}</option>`;
            }).join('');
        }
        selA.innerHTML = `<option value="">— Seleccionar —</option>` + buildOptions('');
        selB.innerHTML = `<option value="">— Seleccionar —</option>` + buildOptions('');

        function drawTable() {
            const idA = selA.value;
            const idB = selB.value;
            if (!idA || !idB || idA === idB) {
                compHost.innerHTML = '<p style="color:#6b7280;font-size:0.82rem;">Selecciona dos liquidaciones distintas.</p>';
                return;
            }
            const sA = computePeriodPL(movs, idA);
            const sB = computePeriodPL(movs, idB);
            const cntA = movs.filter(m => String(m.periodId) === idA).length;
            const cntB = movs.filter(m => String(m.periodId) === idB).length;
            const liqA = getLiquidationById(idA);
            const liqB = getLiquidationById(idB);
            const lblA = liqA ? `#${liqA.number != null ? liqA.number : liqA.id}` : idA;
            const lblB = liqB ? `#${liqB.number != null ? liqB.number : liqB.id}` : idB;

            function diffStr(a, b, isMoney = true) {
                const d = b - a;
                const pct = a !== 0 ? (d / Math.abs(a) * 100) : null;
                const sign = d >= 0 ? '+' : '';
                const valStr = isMoney ? sign + eur(d) : sign + d.toFixed(1) + '%';
                const pctStr = pct !== null ? ` (${d >= 0 ? '+' : ''}${pct.toFixed(1)}%)` : '';
                return valStr + pctStr;
            }

            const betterNeto = sA.neto >= sB.neto ? 'A' : 'B';

            function cellStyle(valA, valB, isA, higherBetter = true) {
                if (valA === valB) return '';
                const aWins = higherBetter ? valA > valB : valA < valB;
                if (isA && aWins) return 'background:#dcfce7;font-weight:700';
                if (!isA && !aWins) return 'background:#dcfce7;font-weight:700';
                return 'background:#fee2e2';
            }

            const rows = [
                { label: 'Ingresos', a: sA.ingresos, b: sB.ingresos, higherBetter: true, money: true },
                { label: 'Gastos', a: sA.gastos, b: sB.gastos, higherBetter: false, money: true },
                { label: 'Neto', a: sA.neto, b: sB.neto, higherBetter: true, money: true },
                { label: 'Margen %', a: sA.ingresos > 0 ? sA.neto / sA.ingresos * 100 : 0, b: sB.ingresos > 0 ? sB.neto / sB.ingresos * 100 : 0, higherBetter: true, money: false },
                { label: 'Movimientos', a: cntA, b: cntB, higherBetter: true, money: false, isCount: true },
            ];

            compHost.innerHTML = `
                <div class="ks-ct-table-wrap"><table class="ks-ct-table">
                    <thead><tr>
                        <th>Métrica</th>
                        <th style="${betterNeto === 'A' ? 'background:#dcfce7' : ''}">${escapeHtml(lblA)}${betterNeto === 'A' ? ' 🏆' : ''}</th>
                        <th style="${betterNeto === 'B' ? 'background:#dcfce7' : ''}">${escapeHtml(lblB)}${betterNeto === 'B' ? ' 🏆' : ''}</th>
                        <th>Variación (B−A)</th>
                    </tr></thead>
                    <tbody>
                        ${rows.map(r => {
                            const fmtA = r.isCount ? r.a : (r.money ? eur(r.a) : r.a.toFixed(1) + '%');
                            const fmtB = r.isCount ? r.b : (r.money ? eur(r.b) : r.b.toFixed(1) + '%');
                            const dStr = r.isCount
                                ? (r.b - r.a >= 0 ? '+' : '') + (r.b - r.a)
                                : diffStr(r.a, r.b, r.money);
                            return `<tr>
                                <td style="font-weight:600">${escapeHtml(r.label)}</td>
                                <td style="${cellStyle(r.a, r.b, true, r.higherBetter)}">${fmtA}</td>
                                <td style="${cellStyle(r.a, r.b, false, r.higherBetter)}">${fmtB}</td>
                                <td style="${r.b - r.a > 0 ? 'color:#16a34a' : r.b - r.a < 0 ? 'color:#dc2626' : ''}">${dStr}</td>
                            </tr>`;
                        }).join('')}
                    </tbody>
                </table></div>`;
        }

        selA.addEventListener('change', drawTable);
        selB.addEventListener('change', drawTable);
        drawTable();
    }

    function escapeHtml(s) {
        return String(s)
            .replaceAll('&', '&amp;')
            .replaceAll('<', '&lt;')
            .replaceAll('>', '&gt;')
            .replaceAll('"', '&quot;')
            .replaceAll("'", '&#039;');
    }

    let selectedPeriodId = null;
    let movements = [];
    let billingConfig = null;
    let viewMode = 'live'; // live | snapshot
    let snapshotDate = null;
    let currentTab = 'resumen';

    const charts = {
        incomeExpense: null,
        balance: null,
        plByPeriod: null,
        expensesByCat: null,
        sales: null,
        topProducts: null,
    };

    const chartRange = {
        from: null,
        to: null,
    };

    const chartFilters = {
        includeAmazonAligned: true,
        includeBankIncome: true,
        includeExpenses: true,
    };

    function isReadOnlyMode() {
        return viewMode === 'snapshot';
    }

    function applyReadOnlyUI() {
        const ro = isReadOnlyMode();
        const noLiq = liquidations.length === 0;

        const ids = ['ks-ct-add-income', 'ks-ct-add-expense', 'ks-ct-add-sale', 'ks-ct-liquidar', 'ks-ct-create-liquidation'];
        for (const id of ids) {
            const node = el(id);
            if (node) node.disabled = ro || (noLiq && id !== 'ks-ct-create-liquidation');
        }

        if (ro) {
            hideForm();
        }
    }

    function updateSnapshotModeLabel() {
        const host = el('ks-ct-snapshot-mode');
        if (!host) return;
        if (viewMode === 'snapshot' && snapshotDate) {
            host.textContent = `Modo lectura: ${snapshotDate}`;
        } else {
            host.textContent = '';
        }
    }

    async function loadSnapshotsIntoSelect({ preferYesterday = true } = {}) {
        const select = el('ks-ct-snapshot-select');
        if (!select) return;

        select.innerHTML = '';
        const placeholder = document.createElement('option');
        placeholder.value = '';
        placeholder.textContent = 'Selecciona un día…';
        select.appendChild(placeholder);

        let dates = [];
        try {
            const data = await apiListSnapshots();
            dates = Array.isArray(data?.dates) ? data.dates : [];
        } catch {
            dates = [];
        }

        if (!dates.length) {
            dates = [getYesterdayISO()];
        }

        for (const d of dates) {
            const opt = document.createElement('option');
            opt.value = String(d);
            opt.textContent = String(d);
            select.appendChild(opt);
        }

        if (preferYesterday) {
            const y = getYesterdayISO();
            const hasYesterday = dates.some(d => String(d) === y);
            if (hasYesterday) select.value = y;
        }
    }

    // ── Selector de marketplace ──────────────────────────────────────────────
    let activeMkt = 'all'; // 'all' | 'amazon.es' | 'amazon.fr' | ...

    function getFilteredMovements() {
        // Cuando activeMkt !== 'all', el backend ya filtró por marketplace —
        // devolvemos todos los movimientos cargados.
        // En "Todos" también devolvemos todo (suma de todos los marketplaces).
        return movements;
    }

    // En "Todos" se oculta sidebar (liquidaciones), se muestran gastos sin liquidación
    function isMktAll() { return activeMkt === 'all'; }

    function applyMktLayout() {
        const sidebar = document.querySelector('.ks-ct-sidebar');
        const layout = document.getElementById('ks-ct-layout');
        if (isMktAll()) {
            if (sidebar) sidebar.style.display = 'none';
            if (layout) layout.classList.add('ks-ct-layout--no-sidebar');
        } else {
            if (sidebar) sidebar.style.display = '';
            if (layout) layout.classList.remove('ks-ct-layout--no-sidebar');
        }
        // Actualizar título del sidebar con el marketplace activo
        const subtitle = document.querySelector('.ks-ct-subtitle');
        if (subtitle) {
            const labels = {
                'all': 'Todos los marketplaces',
                'amazon.es': '🇪🇸 Amazon España',
                'amazon.fr': '🇫🇷 Amazon Francia',
                'amazon.de': '🇩🇪 Amazon Alemania',
                'amazon.it': '🇮🇹 Amazon Italia',
                'amazon.co.uk': '🇬🇧 Amazon Reino Unido',
                'amazon.nl': '🇳🇱 Amazon Países Bajos',
                'amazon.pl': '🇵🇱 Amazon Polonia',
                'amazon.se': '🇸🇪 Amazon Suecia',
                'amazon.com.be': '🇧🇪 Amazon Bélgica',
                'amazon.com.tr': '🇹🇷 Amazon Turquía',
            };
            subtitle.textContent = labels[activeMkt] || activeMkt;
        }
    }

    function initMktSelector() {
        const container = document.getElementById('ks-ct-mkt-selector');
        if (!container) return;
        container.addEventListener('click', (ev) => {
            const btn = ev.target.closest('[data-mkt]');
            if (!btn) return;
            const mkt = btn.dataset.mkt;
            if (mkt === activeMkt) return;
            activeMkt = mkt;
            // Actualizar botones activos
            container.querySelectorAll('.ks-ct-mkt-btn').forEach(b => {
                b.classList.toggle('active', b.dataset.mkt === activeMkt);
            });
            // Si cambia de mercado, recargar datos del backend con el marketplace correcto
            selectedPeriodId = null;
            applyMktLayout();
            reloadState({ keepSelection: false }).catch(err => {
                alert(String(err?.message || err || 'Error cargando marketplace'));
            });
        });
    }
    // ─────────────────────────────────────────────────────────────────────────

    function rerender() {
        const filteredMovs = getFilteredMovements();
        applyReadOnlyUI();
        updateSnapshotModeLabel();
        applyMktLayout();
        if (!isMktAll()) {
            renderPeriods(filteredMovs, selectedPeriodId, (id) => {
                selectedPeriodId = id;
                rerender();
            });
        }
        renderResumen(filteredMovs, selectedPeriodId);
        initHistorialExtras();
        renderHistorial(filteredMovs);
        renderMetricas(filteredMovs);

        if (currentTab === 'graficos') {
            renderCharts();
        }
    }

    async function deleteMovement(id) {
        if (isReadOnlyMode()) return;
        const movement = movements.find(m => m.id === id) || null;
        if (!movement) return;

        const signed = movementSignedAmount(movement);
        const msg = `¿Eliminar ${movementTypeLabel(movement.type)}?\n\n` +
            `Fecha: ${movement.date}\n` +
            `Importe: ${eur(signed)}\n` +
            `Descripción: ${movement.description || '—'}\n\n` +
            `Esta acción no se puede deshacer.`;

        if (!confirmAction(msg)) return;

        try {
            await apiDeleteMovement(id);
            movements = movements.filter(m => m.id !== id);
            rerender();
        } catch (err) {
            alert(String(err?.message || err || 'Error eliminando'));
        }
    }

    function currentFormHidden() {
        const host = el('ks-ct-form');
        return host.hasAttribute('hidden') || host.style.display === 'none';
    }

    function hideForm() {
        const host = el('ks-ct-form');
        host.setAttribute('hidden', 'true');
        host.style.display = 'none';
        host.innerHTML = '';
    }

    function showForm(kind) {
        const host = el('ks-ct-form');
        host.removeAttribute('hidden');
        host.style.display = 'block';

        if (kind === 'liquidation') {
            const today = toISODate(new Date());
            host.innerHTML = `
                <form class="ks-ct-form-inner" id="ks-ct-liquidation-form">
                    <div class="ks-ct-form-title">Crear liquidación Amazon</div>
                    <div class="ks-ct-form-grid">
                        <label class="ks-ct-field ks-ct-field-col2">Inicio<input name="start" type="date" required value="${today}"></label>
                        <label class="ks-ct-field ks-ct-field-col2">Estado<select name="status" required><option value="open" selected>Abierta</option><option value="paid">Pagada</option></select></label>
                        <label class="ks-ct-field ks-ct-field-col2" id="ks-ct-liquidation-end">Fin<input name="end" type="date"></label>
                    </div>
                    <div class="ks-ct-form-actions">
                        <button class="ks-ct-btn ks-ct-btn-primary" type="submit">Crear</button>
                        <button class="ks-ct-btn" type="button" id="ks-ct-cancel">Cancelar</button>
                    </div>
                </form>
            `;

            const form = host.querySelector('#ks-ct-liquidation-form');
            const statusSel = form.querySelector('select[name="status"]');
            const endHost = host.querySelector('#ks-ct-liquidation-end');
            const endInput = form.querySelector('input[name="end"]');

            function syncLiqStatus() {
                const isPaid = statusSel.value === 'paid';
                endHost.hidden = !isPaid;
                endInput.required = isPaid;
                if (!isPaid) endInput.value = '';
            }
            statusSel.addEventListener('change', syncLiqStatus);
            syncLiqStatus();

            host.querySelector('#ks-ct-cancel').addEventListener('click', () => {
                // Si no hay liquidaciones, no permitimos cerrar el formulario.
                if (liquidations.length === 0) return;
                hideForm();
            });

            form.addEventListener('submit', async (e) => {
                e.preventDefault();
                const fd = new FormData(e.target);
                const start = String(fd.get('start') || '');
                const end = String(fd.get('end') || '');
                const status = String(fd.get('status') || 'open');
                if (!start) return;

                if (status === 'paid' && !end) {
                    alert('Si la liquidación está Pagada, debes poner fecha Fin.');
                    return;
                }

                const msg = `¿Crear liquidación?\n\nInicio: ${start}\nEstado: ${status === 'paid' ? 'Pagada' : 'Abierta'}\nFin: ${end || '—'}`;
                if (!confirmAction(msg)) return;

                try {
                    const data = await apiCreateLiquidationV2({ start, end: end || null, status, marketplace: activeMkt !== 'all' ? activeMkt : null });
                    liquidations = Array.isArray(data?.liquidations) ? data.liquidations : [];
                    movements = Array.isArray(data?.movements) ? data.movements : [];
                    const open = liquidations.find(p => p.status === 'open') || null;
                    selectedPeriodId = open ? String(open.id) : (liquidations[0] ? String(liquidations[0].id) : null);
                    hideForm();
                    rerender();
                } catch (err) {
                    alert(String(err?.message || err || 'Error creando liquidación'));
                }
            });
            return;
        }

        const liquidationOptions = getSidebarLiquidations().map(p => {
            const n = (p.number != null ? p.number : p.id);
            const label = `${n} · ${p.start} → ${p.end ? p.end : '…'}${p.status === 'open' ? ' (ABIERTO)' : ''}`;
            return `<option value="${p.id}" ${String(p.id) === String(selectedPeriodId) ? 'selected' : ''}>${escapeHtml(label)}</option>`;
        }).join('');

        const today = toISODate(new Date());

        if (kind === 'income') {
            const incCatOptions = INCOME_CATEGORIES.map(c => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join('');
            const ivaOpts = IVA_OPTIONS.map((o, i) => `<option value="${i}">${escapeHtml(o.label)}</option>`).join('');
            host.innerHTML = `
                <form class="ks-ct-form-inner" id="ks-ct-income-form">
                    <div class="ks-ct-form-title">Añadir Ingreso</div>
                    <div class="ks-ct-form-grid">
                        <label class="ks-ct-field">Liquidación<select name="periodId" required>${liquidationOptions}</select></label>
                        <label class="ks-ct-field">Fecha<input name="date" type="date" required value="${today}"></label>
                        <label class="ks-ct-field">Importe bruto (€)<input name="amount" type="number" step="0.01" required id="ks-ct-inc-amount"></label>
                        <label class="ks-ct-field">Categoría<select name="category" required>${incCatOptions}</select></label>
                        <label class="ks-ct-field">Canal<select name="channel" required><option>FBA</option><option>FBM</option></select></label>
                        <label class="ks-ct-field">IVA<select name="iva_idx" id="ks-ct-inc-iva">${ivaOpts}</select></label>
                        <div class="ks-ct-field ks-ct-field-span" id="ks-ct-inc-iva-preview" style="font-size:0.78rem;color:#6b7280;align-self:center;"></div>
                        <label class="ks-ct-field ks-ct-field-span">Descripción<input name="description" type="text" required placeholder="Ej: Liquidación Amazon"></label>
                        <label class="ks-ct-check"><input type="checkbox" name="amazonAligned" checked> Se ajusta a liquidación Amazon</label>
                        <label class="ks-ct-check"><input type="checkbox" name="recurring"> Recurrente</label>
                        <label class="ks-ct-check" data-recurring-field hidden><input type="checkbox" name="recurringStartToday"> Empieza hoy</label>
                        <label class="ks-ct-field ks-ct-field-col2" data-recurring-field hidden>Cada<input name="recurringEvery" type="number" step="1" min="1" value="1"></label>
                        <label class="ks-ct-field ks-ct-field-col2" data-recurring-field hidden>Unidad<select name="recurringUnit"><option value="days">Días</option><option value="weeks">Semanas</option><option value="months" selected>Meses</option></select></label>
                        <label class="ks-ct-field ks-ct-field-col2" data-recurring-field hidden>Repeticiones<input name="recurringCount" type="number" step="1" min="2" max="60" value="2"></label>
                    </div>
                    <div class="ks-ct-form-actions">
                        <button class="ks-ct-btn ks-ct-btn-primary" type="submit">Guardar</button>
                        <button class="ks-ct-btn" type="button" id="ks-ct-cancel">Cancelar</button>
                    </div>
                </form>
            `;
            function syncIncIva() {
                const amt = parseFloat(host.querySelector('#ks-ct-inc-amount').value) || 0;
                const idx = parseInt(host.querySelector('#ks-ct-inc-iva').value) || 0;
                const opt = IVA_OPTIONS[idx] || IVA_OPTIONS[0];
                const preview = host.querySelector('#ks-ct-inc-iva-preview');
                if (!preview) return;
                if (amt <= 0) { preview.textContent = ''; return; }
                const base = opt.pct > 0 ? amt / (1 + opt.pct / 100) : amt;
                const ivaAmt = amt - base;
                preview.textContent = `Base: ${base.toFixed(2)} €  ·  IVA: ${ivaAmt.toFixed(2)} €${opt.nota ? '  ·  ' + opt.nota : ''}`;
            }
            host.querySelector('#ks-ct-inc-amount').addEventListener('input', syncIncIva);
            host.querySelector('#ks-ct-inc-iva').addEventListener('change', syncIncIva);

            host.querySelector('#ks-ct-cancel').addEventListener('click', hideForm);
            initRecurringControls(host.querySelector('#ks-ct-income-form'));
            host.querySelector('#ks-ct-income-form').addEventListener('submit', async (e) => {
                e.preventDefault();
                const fd = new FormData(e.target);
                const rawAmount = Number(fd.get('amount'));
                const ivaIdx = parseInt(fd.get('iva_idx') || '0');
                const ivaOpt = IVA_OPTIONS[ivaIdx] || IVA_OPTIONS[0];
                const ivaBase = ivaOpt.pct > 0 ? rawAmount / (1 + ivaOpt.pct / 100) : rawAmount;
                const ivaAmt = rawAmount - ivaBase;
                const base = {
                    type: 'liquidation',
                    periodId: String(fd.get('periodId')),
                    date: String(fd.get('date')),
                    amount: rawAmount,
                    category: String(fd.get('category')),
                    channel: String(fd.get('channel')),
                    description: String(fd.get('description')),
                    amazonAligned: fd.get('amazonAligned') === 'on',
                    iva_pct: ivaOpt.pct,
                    iva_amount: parseFloat(ivaAmt.toFixed(2)),
                    iva_base: parseFloat(ivaBase.toFixed(2)),
                    iva_nota: ivaOpt.nota,
                    marketplace: activeMkt !== 'all' ? activeMkt : null,
                };

                const recurring = fd.get('recurring') === 'on';
                if (!recurring) {
                    const msg = `¿Guardar ${movementTypeLabel(base.type)}?\n\n` +
                        `Fecha: ${base.date}\n` +
                        `Importe: ${eur(base.amount)}\n` +
                        `Canal: ${base.channel}\n` +
                        `Descripción: ${base.description || '—'}`;
                    if (!confirmAction(msg)) return;
                } else {
                    const every = Math.max(1, Number(fd.get('recurringEvery')) || 1);
                    const unit = String(fd.get('recurringUnit') || 'months');
                    const count = Math.max(2, Math.min(60, Number(fd.get('recurringCount')) || 2));
                    const msg = `¿Guardar ${movementTypeLabel(base.type)} recurrente?\n\n` +
                        `Empieza: ${base.date}\n` +
                        `Importe: ${eur(base.amount)}\n` +
                        `Cada: ${every} ${unit}\n` +
                        `Repeticiones: ${count}\n\n` +
                        `Se crearán ${count} movimientos.`;
                    if (!confirmAction(msg)) return;
                }

                try {
                    let payloads = [];
                    if (!recurring) {
                        payloads = [base];
                    } else {
                        const every = Math.max(1, Number(fd.get('recurringEvery')) || 1);
                        const unit = String(fd.get('recurringUnit') || 'months');
                        const count = Math.max(2, Math.min(60, Number(fd.get('recurringCount')) || 2));
                        const recurringKey = uid();
                        const start = parseISODate(base.date);
                        for (let i = 0; i < count; i++) {
                            const dt = addInterval(start, i * every, unit);
                            payloads.push({
                                ...base,
                                date: toISODate(dt),
                                meta: {
                                    recurring: { key: recurringKey, index: i + 1, count, every, unit },
                                },
                            });
                        }
                    }

                    const created = await apiCreateMovementsBulk(payloads);
                    if (Array.isArray(created) && created.length) movements = movements.concat(created);
                    hideForm();
                    rerender();
                } catch (err) {
                    alert(String(err?.message || err || 'Error guardando'));
                }
            });
            return;
        }

        if (kind === 'expense') {
            const catOptions = EXPENSE_CATEGORIES.map(c => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join('');
            const ivaOpts = IVA_OPTIONS.map((o, i) => `<option value="${i}">${escapeHtml(o.label)}</option>`).join('');
            host.innerHTML = `
                <form class="ks-ct-form-inner" id="ks-ct-expense-form">
                    <div class="ks-ct-form-title">Añadir Gasto</div>
                    <div class="ks-ct-form-grid">
                        <label class="ks-ct-field">Liquidación<select name="periodId" required>${liquidationOptions}</select></label>
                        <label class="ks-ct-field">Fecha<input name="date" type="date" required value="${today}"></label>
                        <label class="ks-ct-field">Importe bruto (€)<input name="amount" type="number" step="0.01" required id="ks-ct-exp-amount"></label>
                        <label class="ks-ct-field">Categoría<select name="category" required>${catOptions}</select></label>
                        <label class="ks-ct-field">Canal<select name="channel" required><option>FBA</option><option>FBM</option></select></label>
                        <label class="ks-ct-field">IVA<select name="iva_idx" id="ks-ct-exp-iva">${ivaOpts}</select></label>
                        <div class="ks-ct-field ks-ct-field-span" id="ks-ct-exp-iva-preview" style="font-size:0.78rem;color:#6b7280;align-self:center;"></div>
                        <label class="ks-ct-field ks-ct-field-span">Descripción<input name="description" type="text" required placeholder="Ej: Publicidad PPC"></label>
                        <label class="ks-ct-field ks-ct-field-span">Factura / Justificante (PDF o imagen, máx. 10 MB)<input name="attachment" type="file" accept="application/pdf,image/*" id="ks-ct-exp-attachment"></label>
                        <label class="ks-ct-check"><input type="checkbox" name="recurring"> Recurrente</label>
                        <label class="ks-ct-check" data-recurring-field hidden><input type="checkbox" name="recurringStartToday"> Empieza hoy</label>
                        <label class="ks-ct-field ks-ct-field-col2" data-recurring-field hidden>Cada<input name="recurringEvery" type="number" step="1" min="1" value="1"></label>
                        <label class="ks-ct-field ks-ct-field-col2" data-recurring-field hidden>Unidad<select name="recurringUnit"><option value="days">Días</option><option value="weeks">Semanas</option><option value="months" selected>Meses</option></select></label>
                        <label class="ks-ct-field ks-ct-field-col2" data-recurring-field hidden>Repeticiones<input name="recurringCount" type="number" step="1" min="2" max="60" value="2"></label>
                    </div>
                    <div class="ks-ct-form-actions">
                        <button class="ks-ct-btn ks-ct-btn-primary" type="submit">Guardar</button>
                        <button class="ks-ct-btn" type="button" id="ks-ct-cancel">Cancelar</button>
                    </div>
                </form>
            `;
            function syncExpIva() {
                const amt = parseFloat(host.querySelector('#ks-ct-exp-amount').value) || 0;
                const idx = parseInt(host.querySelector('#ks-ct-exp-iva').value) || 0;
                const opt = IVA_OPTIONS[idx] || IVA_OPTIONS[0];
                const preview = host.querySelector('#ks-ct-exp-iva-preview');
                if (!preview) return;
                if (amt <= 0) { preview.textContent = ''; return; }
                const base = opt.pct > 0 ? amt / (1 + opt.pct / 100) : amt;
                const ivaAmt = amt - base;
                preview.textContent = `Base: ${base.toFixed(2)} €  ·  IVA: ${ivaAmt.toFixed(2)} €${opt.nota ? '  ·  ' + opt.nota : ''}`;
            }
            host.querySelector('#ks-ct-exp-amount').addEventListener('input', syncExpIva);
            host.querySelector('#ks-ct-exp-iva').addEventListener('change', syncExpIva);

            host.querySelector('#ks-ct-cancel').addEventListener('click', hideForm);
            initRecurringControls(host.querySelector('#ks-ct-expense-form'));
            host.querySelector('#ks-ct-expense-form').addEventListener('submit', async (e) => {
                e.preventDefault();
                const fd = new FormData(e.target);
                const rawAmount = Number(fd.get('amount'));
                const ivaIdx = parseInt(fd.get('iva_idx') || '0');
                const ivaOpt = IVA_OPTIONS[ivaIdx] || IVA_OPTIONS[0];
                const ivaBase = ivaOpt.pct > 0 ? rawAmount / (1 + ivaOpt.pct / 100) : rawAmount;
                const ivaAmt = rawAmount - ivaBase;
                const base = {
                    type: 'expense',
                    periodId: String(fd.get('periodId')),
                    date: String(fd.get('date')),
                    amount: rawAmount,
                    category: String(fd.get('category')),
                    channel: String(fd.get('channel')),
                    description: String(fd.get('description')),
                    iva_pct: ivaOpt.pct,
                    iva_amount: parseFloat(ivaAmt.toFixed(2)),
                    iva_base: parseFloat(ivaBase.toFixed(2)),
                    iva_nota: ivaOpt.nota,
                    marketplace: activeMkt !== 'all' ? activeMkt : null,
                };

                const recurring = fd.get('recurring') === 'on';
                if (!recurring) {
                    const msg = `¿Guardar ${movementTypeLabel(base.type)}?\n\n` +
                        `Fecha: ${base.date}\n` +
                        `Importe: ${eur(-Math.abs(base.amount))}\n` +
                        `Categoría: ${base.category}\n` +
                        `Canal: ${base.channel}\n` +
                        `Descripción: ${base.description || '—'}`;
                    if (!confirmAction(msg)) return;
                } else {
                    const every = Math.max(1, Number(fd.get('recurringEvery')) || 1);
                    const unit = String(fd.get('recurringUnit') || 'months');
                    const count = Math.max(2, Math.min(60, Number(fd.get('recurringCount')) || 2));
                    const msg = `¿Guardar ${movementTypeLabel(base.type)} recurrente?\n\n` +
                        `Empieza: ${base.date}\n` +
                        `Importe: ${eur(-Math.abs(base.amount))}\n` +
                        `Cada: ${every} ${unit}\n` +
                        `Repeticiones: ${count}\n\n` +
                        `Se crearán ${count} movimientos.`;
                    if (!confirmAction(msg)) return;
                }

                try {
                    let payloads = [];
                    if (!recurring) {
                        payloads = [base];
                    } else {
                        const every = Math.max(1, Number(fd.get('recurringEvery')) || 1);
                        const unit = String(fd.get('recurringUnit') || 'months');
                        const count = Math.max(2, Math.min(60, Number(fd.get('recurringCount')) || 2));
                        const recurringKey = uid();
                        const start = parseISODate(base.date);
                        for (let i = 0; i < count; i++) {
                            const dt = addInterval(start, i * every, unit);
                            payloads.push({
                                ...base,
                                date: toISODate(dt),
                                meta: {
                                    recurring: { key: recurringKey, index: i + 1, count, every, unit },
                                },
                            });
                        }
                    }

                    const created = await apiCreateMovementsBulk(payloads);
                    if (Array.isArray(created) && created.length) movements = movements.concat(created);

                    // Subir adjunto al primer movimiento creado (si se seleccionó archivo)
                    const attachFile = host.querySelector('#ks-ct-exp-attachment')?.files?.[0];
                    if (attachFile && Array.isArray(created) && created.length) {
                        try {
                            await apiUploadAttachment(created[0].id, attachFile);
                            const idx = movements.findIndex(m => m.id === created[0].id);
                            if (idx >= 0) movements[idx] = { ...movements[idx], has_attachment: true };
                        } catch (uploadErr) {
                            // No bloqueamos — el gasto ya está guardado
                            alert('Gasto guardado, pero falló la subida del adjunto: ' + (uploadErr?.message || uploadErr));
                        }
                    }

                    hideForm();
                    rerender();
                } catch (err) {
                    alert(String(err?.message || err || 'Error guardando'));
                }
            });
            return;
        }

        if (kind === 'sale') {
            const billingFields = billingConfig?.enabled ? `
                <div class="ks-ct-form-section-title">Información del Producto (Factura)</div>
                <label class="ks-ct-field ks-ct-field-span">Descripción del producto<input name="product_description" type="text" maxlength="500" placeholder="Ej: Auriculares Bluetooth modelo X"></label>
                <label class="ks-ct-field">Cantidad<input name="quantity" type="number" step="0.01" min="0.01" value="1"></label>
                <label class="ks-ct-field">Precio unitario (€)<input name="unit_price" type="number" step="0.01" min="0"></label>
                <label class="ks-ct-field">Descuento (%)<input name="discount_pct" type="number" step="0.01" min="0" max="100" placeholder="0"></label>

                <div class="ks-ct-form-section-title">Impuestos</div>
                <label class="ks-ct-field">Tipo IVA (%)<select name="iva_pct">
                    ${[0, 4, 10, 21].map(v => `<option value="${v}" ${Number(billingConfig.iva_default) === v ? 'selected' : ''}>${v}%</option>`).join('')}
                </select></label>
                <label class="ks-ct-field">IRPF (%) <span style="font-size:0.7rem;color:#6b7280;">opcional</span><input name="irpf_pct" type="number" step="0.01" min="0" max="100" placeholder="—"></label>
                <label class="ks-ct-check"><input type="checkbox" name="iva_exento"> Operación exenta de IVA</label>

                <div class="ks-ct-form-section-title">Datos del Pedido</div>
                <label class="ks-ct-field">Fecha del pedido<input name="order_date" type="date"></label>
                <label class="ks-ct-field">Nº Pedido Amazon<input name="amazon_order_id" type="text" pattern="\\d{3}-\\d{7}-\\d{7}" placeholder="123-4567890-1234567"></label>


            ` : '';

            host.innerHTML = `
                <form class="ks-ct-form-inner" id="ks-ct-sale-form">
                    <div class="ks-ct-form-title">Añadir Venta</div>
                    <div class="ks-ct-form-grid">
                        <label class="ks-ct-field">Liquidación<select name="periodId" required>${liquidationOptions}</select></label>
                        <label class="ks-ct-field">Fecha<input name="date" type="date" required value="${today}"></label>
                        <label class="ks-ct-field">Canal<select name="channel" id="ks-ct-sale-channel" required><option>FBA</option><option>FBM</option></select></label>
                        <label class="ks-ct-field">Mercado<select name="marketplace" id="ks-ct-sale-marketplace" required>
                            <option value="amazon.es">🇪🇸 España</option>
                            <option value="amazon.de">🇩🇪 Alemania</option>
                            <option value="amazon.fr">🇫🇷 Francia</option>
                            <option value="amazon.it">🇮🇹 Italia</option>
                            <option value="amazon.co.uk">🇬🇧 Reino Unido</option>
                            <option value="amazon.nl">🇳🇱 Países Bajos</option>
                            <option value="amazon.pl">🇵🇱 Polonia</option>
                            <option value="amazon.se">🇸🇪 Suecia</option>
                            <option value="amazon.com.be">🇧🇪 Bélgica</option>
                            <option value="amazon.com.tr">🇹🇷 Turquía</option>
                        </select></label>
                        <label class="ks-ct-field ks-ct-field-span">ASIN / Producto<input name="asin" type="text" id="ks-ct-sale-asin-input" required placeholder="Ej: B0... / Nombre"></label>
                        <label class="ks-ct-field">Unidades<input name="units" type="number" step="1" min="1" required value="1"></label>
                        <label class="ks-ct-field">Precio venta (€)<input name="price" type="number" step="0.01" required></label>
                        <label class="ks-ct-field" id="ks-ct-supplier-cost-field" hidden>Coste proveedor (€)<input name="supplierCost" type="number" step="0.01"></label>
                        ${billingFields}
                    </div>
                    <div class="ks-ct-form-actions">
                        <button class="ks-ct-btn ks-ct-btn-primary" type="submit">Guardar</button>
                        <button class="ks-ct-btn" type="button" id="ks-ct-cancel">Cancelar</button>
                    </div>
                    <div class="ks-ct-form-help">Si canal = FBM, se registrará automáticamente un gasto de proveedor (Proveedor Stock).</div>
                </form>
            `;

            const channelSel = host.querySelector('#ks-ct-sale-channel');
            const supplierField = host.querySelector('#ks-ct-supplier-cost-field');
            const supplierInput = supplierField.querySelector('input');

            // Pre-seleccionar el marketplace activo si no es "Todos"
            if (activeMkt && activeMkt !== 'all') {
                const mktSel = host.querySelector('#ks-ct-sale-marketplace');
                if (mktSel) mktSel.value = activeMkt;
            }

            function syncSupplier() {
                const isFBM = channelSel.value === 'FBM';
                if (isFBM) {
                    supplierField.removeAttribute('hidden');
                    supplierField.style.display = 'grid'; // as it is a .ks-ct-field
                } else {
                    supplierField.setAttribute('hidden', 'true');
                    supplierField.style.display = 'none';
                    supplierInput.value = '';
                }
                supplierInput.required = isFBM;
            }

            channelSel.addEventListener('change', syncSupplier);
            syncSupplier();

            host.querySelector('#ks-ct-cancel').addEventListener('click', hideForm);
            host.querySelector('#ks-ct-sale-form').addEventListener('submit', async (e) => {
                e.preventDefault();
                const fd = new FormData(e.target);
                const periodId = String(fd.get('periodId'));
                const date = String(fd.get('date'));
                const channel = String(fd.get('channel'));
                const marketplace = String(fd.get('marketplace') || 'amazon.es');
                const asin = String(fd.get('asin'));
                const units = Math.max(1, Number(fd.get('units')) || 1);
                const price = Number(fd.get('price')) || 0;

                const ingresoAmount = price * units;
                let msg = `¿Guardar Venta?\n\n` +
                    `Fecha: ${date}\n` +
                    `Canal: ${channel}\n` +
                    `Mercado: ${marketplace}\n` +
                    `Producto: ${asin}\n` +
                    `Unidades: ${units}\n` +
                    `Ingreso: ${eur(ingresoAmount)}`;

                if (channel === 'FBM') {
                    const supplierCost = Number(fd.get('supplierCost')) || 0;
                    const expenseAmount = supplierCost * units;
                    msg += `\nGasto proveedor: ${eur(-Math.abs(expenseAmount))}`;
                }

                if (!confirmAction(msg)) return;

                try {
                    const descProductoFactura = String(fd.get('product_description') || '').trim();
                    const descLabel = descProductoFactura ? descProductoFactura : asin;

                    const payloads = [
                        {
                            type: 'liquidation',
                            periodId,
                            date,
                            amount: ingresoAmount,
                            channel,
                            description: `Venta ${channel} · ${marketplace} · ${descLabel} · ${units} uds`,
                            amazonAligned: true,
                            marketplace,
                            meta: { sale: true, asin, units, unitPrice: price, marketplace },
                        },
                    ];

                    if (channel === 'FBM') {
                        const supplierCost = Number(fd.get('supplierCost')) || 0;
                        const expenseAmount = supplierCost * units;
                        payloads.push({
                            type: 'expense',
                            periodId,
                            date,
                            amount: expenseAmount,
                            category: 'Proveedor Stock',
                            channel,
                            description: `Coste proveedor · ${asin} · ${units} uds`,
                            amazonAligned: true,
                            meta: { supplier: true, asin, units, unitCost: supplierCost },
                        });
                    }

                    const created = await apiCreateMovementsBulk(payloads);
                    if (Array.isArray(created) && created.length) movements = movements.concat(created);

                    // Create invoice if billing enabled
                    if (billingConfig?.enabled) {
                        const saleMovement = Array.isArray(created) ? created.find(m => m.meta?.sale) : null;
                        if (saleMovement) {
                            try {
                                const invPayload = {
                                    movement_id: saleMovement.id,
                                    invoice_date: date,
                                    product_description: String(fd.get('product_description') || `${asin}`),
                                    quantity: Number(fd.get('quantity')) || units,
                                    unit_price: Number(fd.get('unit_price')) || price,
                                    discount_pct: fd.get('discount_pct') ? Number(fd.get('discount_pct')) : null,
                                    iva_pct: Number(fd.get('iva_pct')) || billingConfig.iva_default || 21,
                                    irpf_pct: fd.get('irpf_pct') ? Number(fd.get('irpf_pct')) : null,
                                    iva_exento: fd.get('iva_exento') === 'on',
                                    order_date: fd.get('order_date') || null,
                                    amazon_order_id: fd.get('amazon_order_id') || null,
                                    payment_method: 'Amazon Pay',
                                    shipping_cost: 0,
                                };
                                await apiCreateInvoice(invPayload);
                            } catch (e) {
                                console.warn('Factura no creada:', e);
                            }
                        }
                    }

                    hideForm();
                    rerender();
                } catch (err) {
                    alert(String(err?.message || err || 'Error guardando'));
                }
            });
            return;
        }
    }

    function openProductPickerModal(fbaList, fbmList, onSelect) {
        const overlay = document.createElement('div');
        overlay.className = 'ks-auth-overlay';
        overlay.style.zIndex = '9999';
        
        function renderList(list, channelStr) {
            if (list.length === 0) return `<div style="padding:2rem;color:#6b7280;font-size:0.9rem;text-align:center;">No hay productos en ${channelStr}</div>`;
            return list.map(p => {
                const m = String(p.url_amazon || '').match(/([A-Z0-9]{10})/);
                const asin = m ? m[1] : 'Sin ASIN';
                return `
                    <div class="ks-ct-picker-item" data-id="${p.id}" data-channel="${channelStr.toLowerCase()}" style="display:flex;align-items:center;padding:0.75rem;border-bottom:1px solid #e5e7eb;cursor:pointer;transition:background 0.2s;">
                        <img src="${p.imagen || 'placeholder.png'}" style="width:48px;height:48px;object-fit:contain;margin-right:1rem;border-radius:6px;border:1px solid #e5e7eb;background:#fff;">
                        <div style="flex:1;overflow:hidden;">
                            <div style="font-size:0.9rem;font-weight:600;color:#111827;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-bottom:0.25rem;">${escapeHtml(p.nombre || 'Producto')}</div>
                            <div style="font-size:0.8rem;color:#6b7280;display:flex;gap:1rem;">
                                <span><strong style="color:#374151;">ASIN:</strong> ${asin}</span>
                                <span><strong style="color:#374151;">Amazon:</strong> ${eur(p.precio_amazon)}</span>
                                <span><strong style="color:#374151;">Prov:</strong> ${eur(p.precio_proveedor)}</span>
                            </div>
                        </div>
                    </div>
                `;
            }).join('');
        }

        overlay.innerHTML = `
            <div class="ks-auth-modal" style="max-width:650px; width:90%; height:80vh; max-height:800px; display:flex; flex-direction:column; padding:0; overflow:hidden; border-radius:12px;">
                <div style="padding:1.25rem;border-bottom:1px solid #e5e7eb;display:flex;justify-content:space-between;align-items:center;background:#fff;">
                    <h2 style="margin:0;font-size:1.25rem;color:#111827;">Selecciona el producto a vender</h2>
                    <button id="ks-ct-picker-close" style="background:none;border:none;font-size:1.5rem;color:#6b7280;cursor:pointer;padding:0;line-height:1;">&times;</button>
                </div>
                <div style="display:flex; border-bottom:1px solid #e5e7eb; background:#f9fafb;">
                    <button class="ks-ct-picker-tab active" data-target="tab-fba" style="flex:1; padding:1rem; font-weight:bold; border:none; background:#fff; border-bottom:2px solid #7c3aed; color:#7c3aed; cursor:pointer;">FBA (${fbaList.length})</button>
                    <button class="ks-ct-picker-tab" data-target="tab-fbm" style="flex:1; padding:1rem; font-weight:bold; border:none; background:#f9fafb; border-bottom:2px solid transparent; color:#6b7280; cursor:pointer;">FBM (${fbmList.length})</button>
                    <button class="ks-ct-picker-tab" data-target="tab-none" style="flex:1; padding:1rem; font-weight:bold; border:none; background:#f9fafb; border-bottom:2px solid transparent; color:#6b7280; cursor:pointer;">No Registrado</button>
                </div>
                <div style="flex:1; overflow-y:auto; padding:0; background:#fff; position:relative;">
                    <div id="tab-fba" class="ks-ct-picker-content" style="display:block;">${renderList(fbaList, 'FBA')}</div>
                    <div id="tab-fbm" class="ks-ct-picker-content" style="display:none;">${renderList(fbmList, 'FBM')}</div>
                    <div id="tab-none" class="ks-ct-picker-content" style="display:none; padding:3rem 2rem; text-align:center;">
                        <h3 style="margin-bottom:1rem; color:#374151;">Venta manual</h3>
                        <p style="color:#6b7280; margin-bottom:2rem;">Selecciona esta opción si el producto no está en tus listas o quieres introducir los datos a mano.</p>
                        <button id="btn-manual-sale" class="ks-ct-btn ks-ct-btn-primary" style="margin:0 auto;">Ir al formulario en blanco</button>
                    </div>
                </div>
            </div>
        `;

        document.body.appendChild(overlay);

        overlay.querySelector('#ks-ct-picker-close').addEventListener('click', () => {
            overlay.remove();
        });
        
        overlay.querySelector('#btn-manual-sale').addEventListener('click', () => {
            onSelect(null, null);
            overlay.remove();
        });

        const tabs = overlay.querySelectorAll('.ks-ct-picker-tab');
        const contents = overlay.querySelectorAll('.ks-ct-picker-content');

        tabs.forEach(t => {
            t.addEventListener('click', () => {
                tabs.forEach(btn => {
                    btn.style.background = '#f9fafb';
                    btn.style.borderBottomColor = 'transparent';
                    btn.style.color = '#6b7280';
                });
                t.style.background = '#fff';
                t.style.borderBottomColor = '#7c3aed';
                t.style.color = '#7c3aed';
                
                contents.forEach(c => c.style.display = 'none');
                overlay.querySelector('#' + t.dataset.target).style.display = 'block';
            });
        });

        const items = overlay.querySelectorAll('.ks-ct-picker-item');
        items.forEach(el => {
            el.addEventListener('click', () => {
                const id = el.getAttribute('data-id');
                const channel = el.getAttribute('data-channel');
                let product = null;
                if (channel === 'fba') {
                    product = fbaList.find(p => String(p.id) === id);
                } else {
                    product = fbmList.find(p => String(p.id) === id);
                }
                if (product) {
                    onSelect(product, channel);
                }
                overlay.remove();
            });
            el.addEventListener('mouseover', () => el.style.background = '#f3f4f6');
            el.addEventListener('mouseout', () => el.style.background = 'transparent');
        });
    }

    function initTabs() {
        document.querySelectorAll('.ks-ct-tab').forEach(btn => {
            btn.addEventListener('click', () => {
                setTab(btn.dataset.tab);
            });
        });
    }

    function initChartsUI() {
        const fromEl = el('ks-ct-chart-from');
        const toEl = el('ks-ct-chart-to');
        const applyEl = el('ks-ct-chart-apply');
        if (!fromEl || !toEl || !applyEl) return;

        const cbAmzEl = el('ks-ct-chart-inc-amz');
        const cbBankEl = el('ks-ct-chart-inc-bank');
        const cbExpEl = el('ks-ct-chart-inc-exp');

        const today = new Date();
        const defaultFrom = addDays(today, -30);
        const defaultTo = today;

        if (!fromEl.value) fromEl.value = toISODate(defaultFrom);
        if (!toEl.value) toEl.value = toISODate(defaultTo);

        chartRange.from = String(fromEl.value || '') || null;
        chartRange.to = String(toEl.value || '') || null;

        function syncFiltersFromUI() {
            if (cbAmzEl) chartFilters.includeAmazonAligned = !!cbAmzEl.checked;
            if (cbBankEl) chartFilters.includeBankIncome = !!cbBankEl.checked;
            if (cbExpEl) chartFilters.includeExpenses = !!cbExpEl.checked;
        }

        syncFiltersFromUI();

        applyEl.addEventListener('click', () => {
            chartRange.from = String(fromEl.value || '') || null;
            chartRange.to = String(toEl.value || '') || null;
            syncFiltersFromUI();
            renderCharts();
        });

        cbAmzEl?.addEventListener?.('change', () => { syncFiltersFromUI(); renderCharts(); });
        cbBankEl?.addEventListener?.('change', () => { syncFiltersFromUI(); renderCharts(); });
        cbExpEl?.addEventListener?.('change', () => { syncFiltersFromUI(); renderCharts(); });
    }

    function initHistorialExtras() {
        // Populamos selector de liquidaciones del filtro de historial
        const filterSel = el('ks-ct-hist-filter-liq');
        if (filterSel) {
            filterSel.innerHTML = '<option value="">Todas las liquidaciones</option>';
            for (const p of getSidebarLiquidations()) {
                const n = p.number != null ? p.number : p.id;
                const opt = document.createElement('option');
                opt.value = String(p.id);
                opt.textContent = `#${n} · ${p.start}${p.end ? ' → ' + p.end : ''}`;
                filterSel.appendChild(opt);
            }
            filterSel.addEventListener('change', () => renderHistorial(movements));
        }
        // Botón exportar CSV
        const csvBtn = el('ks-ct-export-csv');
        if (csvBtn) {
            csvBtn.addEventListener('click', () => exportHistorialCSV(movements));
        }
    }

    function initActions() {
        const createLiqBtn = el('ks-ct-create-liquidation');
        if (createLiqBtn) {
            createLiqBtn.addEventListener('click', () => {
                if (isReadOnlyMode()) return;
                if (!currentFormHidden()) hideForm();
                showForm('liquidation');
            });
        }

        el('ks-ct-add-income').addEventListener('click', () => {
            if (isReadOnlyMode()) return;
            if (!currentFormHidden()) hideForm();
            showForm('income');
        });
        el('ks-ct-add-expense').addEventListener('click', () => {
            if (isReadOnlyMode()) return;
            if (!currentFormHidden()) hideForm();
            showForm('expense');
        });
        el('ks-ct-add-sale').addEventListener('click', async () => {
            if (isReadOnlyMode()) return;
            
            const btn = el('ks-ct-add-sale');
            const oldText = btn.textContent;
            btn.disabled = true;
            btn.textContent = 'Cargando...';

            try {
                const [resFba, resFbm] = await Promise.all([
                    authFetch(apiUrl('/listas/fba?limite=200')),
                    authFetch(apiUrl('/listas/fbm?limite=200'))
                ]);
                
                const fbaData = resFba.ok ? await resFba.json() : { productos: [] };
                const fbmData = resFbm.ok ? await resFbm.json() : { productos: [] };
                
                const fbaList = fbaData.productos || [];
                const fbmList = fbmData.productos || [];

                openProductPickerModal(fbaList, fbmList, (selectedProduct, channel) => {
                    if (!currentFormHidden()) hideForm();
                    showForm('sale');

                    if (selectedProduct) {
                        const host = el('ks-ct-form');
                        const asinInput = host.querySelector('#ks-ct-sale-asin-input');
                        const priceInput = host.querySelector('input[name="price"]');
                        const descInput = host.querySelector('input[name="product_description"]');
                        const channelSel = host.querySelector('#ks-ct-sale-channel');
                        const marketplaceSel = host.querySelector('#ks-ct-sale-marketplace');
                        const supplierField = host.querySelector('#ks-ct-supplier-cost-field');
                        const supplierInput = supplierField?.querySelector('input');

                        const asinMatch = String(selectedProduct.url_amazon || '').match(/\b([A-Z0-9]{10})\b/);
                        const asin = asinMatch ? asinMatch[1] : '';

                        if (asinInput) {
                            const name = selectedProduct.nombre || '';
                            asinInput.value = asin ? `${asin} - ${name}`.substring(0, 100) : name;
                        }
                        if (priceInput) priceInput.value = Number(selectedProduct.precio_amazon || 0).toFixed(2);
                        if (channelSel) {
                            channelSel.value = channel.toUpperCase();
                            channelSel.dispatchEvent(new Event('change'));
                        }

                        // Autocompletar mercado: si el producto tiene mercados configurados, usar el primero;
                        // si sólo tiene uno, seleccionarlo directamente; si tiene varios, dejarlo seleccionable
                        if (marketplaceSel) {
                            const mkts = Array.isArray(selectedProduct.marketplaces) ? selectedProduct.marketplaces : [];
                            const urlAmazon = String(selectedProduct.url_amazon || '').toLowerCase();
                            let autoMkt = 'amazon.es';
                            if (mkts.length === 1) {
                                autoMkt = mkts[0];
                            } else if (mkts.length > 1) {
                                // Detectar por URL como sugerencia
                                if (urlAmazon.includes('amazon.de')) autoMkt = 'amazon.de';
                                else if (urlAmazon.includes('amazon.fr')) autoMkt = 'amazon.fr';
                                else if (urlAmazon.includes('amazon.it')) autoMkt = 'amazon.it';
                                else if (urlAmazon.includes('amazon.co.uk')) autoMkt = 'amazon.co.uk';
                                else autoMkt = mkts[0];

                                // Si el producto tiene múltiples mercados, resaltar el select para que el usuario lo confirme
                                marketplaceSel.style.outline = '2px solid #7c3aed';
                                marketplaceSel.title = `Este producto está en: ${mkts.join(', ')}. Selecciona el mercado de esta venta.`;
                            } else {
                                // Sin marketplaces configurados: detectar por URL
                                if (urlAmazon.includes('amazon.de')) autoMkt = 'amazon.de';
                                else if (urlAmazon.includes('amazon.fr')) autoMkt = 'amazon.fr';
                                else if (urlAmazon.includes('amazon.it')) autoMkt = 'amazon.it';
                                else if (urlAmazon.includes('amazon.co.uk')) autoMkt = 'amazon.co.uk';
                            }
                            if (marketplaceSel.querySelector(`option[value="${autoMkt}"]`)) {
                                marketplaceSel.value = autoMkt;
                            }
                        }

                        if (channel.toLowerCase() === 'fbm' && supplierInput) {
                            supplierInput.value = Number(selectedProduct.precio_proveedor || 0).toFixed(2);
                        }
                        if (descInput) {
                            descInput.value = selectedProduct.nombre || '';
                        }

                        // Scroll to the form so the user notices it
                        setTimeout(() => {
                            host.scrollIntoView({ behavior: 'smooth', block: 'center' });
                            host.style.boxShadow = '0 0 0 4px #7c3aed';
                            setTimeout(() => { host.style.boxShadow = ''; }, 2000);
                        }, 50);
                    }
                });
            } catch (e) {
                alert('Error cargando listas: ' + e.message);
                if (!currentFormHidden()) hideForm();
                showForm('sale');
            } finally {
                btn.disabled = false;
                btn.textContent = oldText;
            }
        });

        const liquidarBtn = el('ks-ct-liquidar');
        if (liquidarBtn) {
            liquidarBtn.addEventListener('click', async () => {
                if (isReadOnlyMode()) return;
                const { open } = getOpenAndLastPaid();
                if (!open) return;

                const msg = `¿Cerrar (liquidar) la liquidación abierta?\n\n` +
                    `Liquidación: #${open.number != null ? open.number : open.id}\n` +
                    `Inicio: ${open.start}\n\n` +
                    `Se marcará como pagada y se abrirá una nueva.`;
                if (!confirmAction(msg)) return;

                try {
                    const data = await apiLiquidate(activeMkt !== 'all' ? activeMkt : null);
                    liquidations = Array.isArray(data?.liquidations) ? data.liquidations : [];
                    movements = Array.isArray(data?.movements) ? data.movements : [];
                    const newOpen = liquidations.find(p => p.status === 'open') || null;
                    selectedPeriodId = newOpen ? String(newOpen.id) : (liquidations[0] ? String(liquidations[0].id) : null);
                    hideForm();
                    rerender();
                } catch (err) {
                    alert(String(err?.message || err || 'Error liquidando'));
                }
            });
        }
    }

    function initSnapshotToggle() {
        const toggle = el('ks-ct-snapshot-toggle');
        const body = el('ks-ct-snapshot-body');
        if (!toggle || !body) return;
        function activate(e) {
            if (e.type === 'keydown' && e.key !== 'Enter' && e.key !== ' ') return;
            e.preventDefault();
            const expanded = toggle.getAttribute('aria-expanded') === 'true';
            toggle.setAttribute('aria-expanded', String(!expanded));
            body.hidden = expanded;
        }
        toggle.addEventListener('click', activate);
        toggle.addEventListener('keydown', activate);
    }

    function initSnapshotsMenu() {
        const select = el('ks-ct-snapshot-select');
        const viewBtn = el('ks-ct-view-snapshot');
        const backBtn = el('ks-ct-back-live');
        const restoreBtn = el('ks-ct-restore-snapshot');

        if (!select || !viewBtn || !backBtn || !restoreBtn) return;

        viewBtn.addEventListener('click', async () => {
            const d = String(select.value || '');
            if (!d) return;
            viewMode = 'snapshot';
            snapshotDate = d;
            try {
                await reloadState({ keepSelection: false });
            } catch (err) {
                viewMode = 'live';
                snapshotDate = null;
                alert(String(err?.message || err || 'Error cargando backup'));
                await reloadState({ keepSelection: false });
            }
        });

        backBtn.addEventListener('click', async () => {
            viewMode = 'live';
            snapshotDate = null;
            await reloadState({ keepSelection: true });
        });

        restoreBtn.addEventListener('click', async () => {
            const d = String(select.value || '');
            if (!d) return;
            const ok = confirmAction(`¿Restaurar el backup del ${d}?\n\nSe sobrescribirá TODO tu estado actual.`);
            if (!ok) return;

            try {
                const data = await apiRestoreSnapshot(d);
                viewMode = 'live';
                snapshotDate = null;

                liquidations = Array.isArray(data?.liquidations) ? data.liquidations : [];
                movements = Array.isArray(data?.movements) ? data.movements : [];
                const open = liquidations.find(p => p.status === 'open') || null;
                selectedPeriodId = open ? String(open.id) : (liquidations[0] ? String(liquidations[0].id) : null);
                hideForm();
                rerender();
            } catch (err) {
                alert(String(err?.message || err || 'Error restaurando backup'));
            }
        });

        loadSnapshotsIntoSelect().catch(() => {});
    }

    function renderInvoiceInPanel(container, inv) {
        function fmt(v) { return eur(v); }

        const discountRow = inv.discount_pct
            ? `<tr><td>Descuento</td><td></td><td></td><td>${Number(inv.discount_pct).toFixed(1)}%</td><td></td></tr>`
            : '';
        const irpfRow = inv.irpf_pct && inv.irpf_amount != null
            ? `<div class="ks-ct-inv-tax-row"><span>IRPF (${Number(inv.irpf_pct).toFixed(1)}%)</span><span class="ks-ct-neg">− ${fmt(inv.irpf_amount)}</span></div>`
            : '';
        const ivaNote = inv.iva_exento
            ? 'Operación exenta de IVA'
            : `IVA ${Number(inv.iva_pct).toFixed(0)}%`;
        const orderRows = [
            inv.amazon_order_id ? `<div class="ks-ct-inv-meta-row"><span>Nº Pedido Amazon</span><span>${escapeHtml(inv.amazon_order_id)}</span></div>` : '',
            inv.order_date ? `<div class="ks-ct-inv-meta-row"><span>Fecha Pedido</span><span>${inv.order_date}</span></div>` : '',
        ].join('');

        container.innerHTML = `
            <div class="ks-ct-inv-header">
                <div>
                    <div class="ks-ct-inv-number">${escapeHtml(inv.invoice_number)}</div>
                    <div class="ks-ct-inv-date">Fecha: ${inv.invoice_date}</div>
                </div>
                <div class="ks-ct-inv-seller">
                    <div class="ks-ct-inv-seller-name">${escapeHtml(inv.seller_legal_name || '')}</div>
                    <div class="ks-ct-inv-seller-nif">${escapeHtml(inv.seller_nif_cif || '')}</div>
                    <div class="ks-ct-inv-seller-addr">${escapeHtml(inv.seller_address || '')}</div>
                </div>
            </div>

            <table class="ks-ct-inv-table">
                <thead>
                    <tr><th>Descripción</th><th>Cant.</th><th>P. Unit.</th><th>Dto.</th><th>Subtotal</th></tr>
                </thead>
                <tbody>
                    <tr>
                        <td>${escapeHtml(inv.product_description)}</td>
                        <td>${Number(inv.quantity)}</td>
                        <td>${fmt(inv.unit_price)}</td>
                        <td>${inv.discount_pct ? Number(inv.discount_pct).toFixed(1) + '%' : '—'}</td>
                        <td>${fmt(inv.quantity * inv.unit_price)}</td>
                    </tr>
                    ${discountRow}
                </tbody>
            </table>

            <div class="ks-ct-inv-taxes">
                <div class="ks-ct-inv-tax-row"><span>Base imponible + envío</span><span>${fmt(inv.subtotal)}</span></div>
                <div class="ks-ct-inv-tax-row"><span>${ivaNote}</span><span>${fmt(inv.iva_amount)}</span></div>
                ${irpfRow}
                ${inv.iva_exento ? '<div class="ks-ct-inv-tax-row ks-ct-inv-exento"><span>Operación exenta de IVA</span></div>' : ''}
            </div>

            <div class="ks-ct-inv-total">
                <span>TOTAL</span>
                <span>${fmt(inv.total)}</span>
            </div>

            <div class="ks-ct-inv-meta">
                ${orderRows}
            </div>
        `;
    }

    async function downloadInvoicePdf(invoiceId, invoiceNumber) {
        try {
            const res = await authFetch(apiUrl(`/invoices/${encodeURIComponent(String(invoiceId))}/pdf`));
            if (!res.ok) throw new Error(`Error ${res.status}`);
            const blob = await res.blob();
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = `factura-${invoiceNumber}.pdf`;
            document.body.appendChild(a);
            a.click();
            setTimeout(() => { URL.revokeObjectURL(url); a.remove(); }, 1000);
        } catch (e) {
            alert(`No se pudo descargar el PDF: ${e.message}`);
        }
    }

    async function openInvoicePanel(movement) {
        const panel = document.getElementById('ks-ct-invoice-panel');
        const contentEl = document.getElementById('ks-ct-invoice-content');
        
        if (!panel || !contentEl) {
            alert('Error: No se encontró el panel de facturas en el HTML.');
            return;
        }

        panel.removeAttribute('hidden');
        panel.style.display = 'flex';
        contentEl.innerHTML = '<div style="padding:1rem;color:#6b7280;">Cargando factura…</div>';

        // Reset button handlers
        const editBtn = document.getElementById('ks-ct-invoice-edit');
        const pdfBtn = document.getElementById('ks-ct-invoice-pdf');
        const closeBtn = document.getElementById('ks-ct-invoice-close');

        if (closeBtn) closeBtn.onclick = () => { 
            panel.setAttribute('hidden', 'true');
            panel.style.display = 'none'; 
        };

        try {
            const inv = await apiGetInvoiceByMovement(movement.id);
            if (!inv) {
                contentEl.innerHTML = `
                    <div style="padding:1.5rem;text-align:center;">
                        <p style="color:#6b7280;margin-bottom:1rem;">No existe factura para esta venta.</p>
                        ${billingConfig?.enabled ? `<button id="ks-ct-inv-create-now" class="ks-ct-btn ks-ct-btn-primary" type="button">Generar factura ahora</button>` : '<p style="color:#6b7280;font-size:0.82rem;">Activa la facturación en Mi Cuenta para generar facturas.</p>'}
                    </div>
                `;
                const createBtn = document.getElementById('ks-ct-inv-create-now');
                if (createBtn) {
                    createBtn.addEventListener('click', async () => {
                        createBtn.disabled = true;
                        createBtn.textContent = 'Creando…';
                        try {
                            const amount = Number(movement.amount) || 0;
                            const units = Number(movement.meta?.units) || 1;
                            const unitPrice = Number(movement.meta?.unitPrice) || (amount / units);
                            const newInv = await apiCreateInvoice({
                                movement_id: movement.id,
                                invoice_date: movement.date,
                                product_description: movement.description || '',
                                quantity: units,
                                unit_price: unitPrice,
                                iva_pct: billingConfig?.iva_default || 21,
                                payment_method: 'Transferencia',
                                shipping_cost: 0,
                            });
                            renderInvoiceInPanel(contentEl, newInv);
                            if (editBtn) editBtn.onclick = () => alert('Edición no implementada en esta vista.');
                            if (pdfBtn) pdfBtn.onclick = () => downloadInvoicePdf(newInv.id, newInv.invoice_number);
                        } catch (e) {
                            contentEl.innerHTML = `<div style="padding:1rem;color:#dc2626;">Error: ${escapeHtml(e.message)}</div>`;
                        }
                    });
                }
                if (editBtn) editBtn.style.display = 'none';
                if (pdfBtn) pdfBtn.style.display = 'none';
                return;
            }

            renderInvoiceInPanel(contentEl, inv);
            if (editBtn) {
                editBtn.style.display = '';
                editBtn.onclick = () => alert('Edición de factura: modifique directamente los campos en el panel.');
            }
            if (pdfBtn) {
                pdfBtn.style.display = '';
                pdfBtn.onclick = () => downloadInvoicePdf(inv.id, inv.invoice_number);
            }
        } catch (e) {
            contentEl.innerHTML = `<div style="padding:1rem;color:#dc2626;">Error cargando factura: ${escapeHtml(e.message)}</div>`;
        }
    }

    async function init() {
        if (window.KS_AUTH && typeof window.KS_AUTH.me === 'function') {
            try {
                const me = await window.KS_AUTH.me();
                if (me?.country) {
                    const _CC = { uk:'uk', pl:'pl', se:'se', tr:'tr' };
                    window._ksUserCurrKey = _CC[me.country.toLowerCase()] || 'default';
                }
            } catch {}
        }
        initMktSelector();
        initTabs();
        initActions();
        initSnapshotToggle();
        initSnapshotsMenu();
        initChartsUI();
        setTab('resumen');
        applyMktLayout();
        await loadBillingConfig();
        await reloadState({ keepSelection: false });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', () => {
            init().catch(err => {
                console.error(err);
                alert(String(err?.message || err || 'Error cargando contabilidad'));
            });
        });
    } else {
        init().catch(err => {
            console.error(err);
            alert(String(err?.message || err || 'Error cargando contabilidad'));
        });
    }
})();
