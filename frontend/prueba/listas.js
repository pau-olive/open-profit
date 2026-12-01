// listas.js - Vista tipo tabla para FBA/FBM

if (typeof BACKEND_URL === 'undefined') {
    window.BACKEND_URL = '/api';
}

function ksToast(mensaje, tipo = 'info') {
    document.querySelectorAll('.mensaje').forEach(el => el.remove());
    const div = document.createElement('div');
    div.className = `mensaje mensaje-${tipo}`;
    div.innerHTML = mensaje.split(' · ').join('<br>');
    document.body.appendChild(div);
    const ms = Math.max(4000, 4000 + Math.floor(mensaje.length / 40) * 1000);
    setTimeout(() => div.remove(), ms);
}

const KS_VERIFICADO_KEY = 'ks_verificado_hoy';
function ksGetVerificadosHoy() {
    try { return JSON.parse(localStorage.getItem(KS_VERIFICADO_KEY) || '{}'); } catch { return {}; }
}
function ksMarcarVerificado(compId) {
    const data = ksGetVerificadosHoy();
    data[String(compId)] = new Date().toDateString();
    localStorage.setItem(KS_VERIFICADO_KEY, JSON.stringify(data));
}
function ksYaVerificadoHoy(compId) {
    const data = ksGetVerificadosHoy();
    return data[String(compId)] === new Date().toDateString();
}

const destino = (document.body?.dataset?.lista || '').trim().toLowerCase();

// Logs UI (Settings → Logs). Usamos el mismo storage que monitor.js.
const KS_UI_LOGS_KEY = 'ks_ui_logs_v1';

function ksSafeReadUiLogs() {
    try {
        const raw = localStorage.getItem(KS_UI_LOGS_KEY);
        if (!raw) return [];
        const parsed = JSON.parse(raw);
        return Array.isArray(parsed) ? parsed.filter(x => x && typeof x === 'object') : [];
    } catch {
        return [];
    }
}

function ksAppendUiLog(entry, maxItems = 4000) {
    try {
        const items = ksSafeReadUiLogs();
        items.push(entry);
        const trimmed = items.length > maxItems ? items.slice(items.length - maxItems) : items;
        localStorage.setItem(KS_UI_LOGS_KEY, JSON.stringify(trimmed));
    } catch {
        // no-op
    }
}

function ksUiLog(category, message, fields = {}, level = 'INFO') {
    ksAppendUiLog({
        ts: new Date().toISOString(),
        level,
        category,
        message,
        source: 'frontend',
        ...(fields && typeof fields === 'object' ? fields : {}),
    });
}

function authFetch(url, opts = {}) {
    const token = window.KS_AUTH?.getToken?.() || '';
    const authHeader = token ? { 'Authorization': 'Bearer ' + token } : {};
    const mergedHeaders = { ...authHeader, ...(opts.headers || {}) };
    return fetch(url, { ...opts, headers: mergedHeaders });
}

function normalizeStr(v) {
    return String(v ?? '').trim().toLowerCase();
}

function parseNum(v) {
    if (v == null) return NaN;
    const s = String(v).trim().replace(',', '.');
    if (!s) return NaN;
    const n = Number(s);
    return Number.isFinite(n) ? n : NaN;
}

function getAsinFromUrl(url) {
    if (!url) return '-';
    const m = String(url).match(/\b([A-Z0-9]{10})\b/);
    return m ? m[1] : '-';
}

function getProfitForItem(p) {
    const key = (destino === 'fba') ? 'beneficio_fba' : 'beneficio_fbm';
    const v = Number(p?.[key]);
    return Number.isFinite(v) ? v : NaN;
}

function getPrecioAmazon(p) {
    const v = Number(p?.precio_amazon);
    return Number.isFinite(v) ? v : NaN;
}

function getPrecioProveedor(p) {
    const v = Number(p?.precio_proveedor);
    return Number.isFinite(v) ? v : NaN;
}

function fmtPct(v) {
    const n = Number(v);
    if (!Number.isFinite(n)) return '-';
    return `${n.toFixed(1)}%`;
}

function getRoiForItem(p) {
    const profit = getProfitForItem(p);
    const coste = getPrecioProveedor(p);
    if (!Number.isFinite(profit) || !Number.isFinite(coste) || coste <= 0) return NaN;
    return (profit / coste) * 100;
}

function getFiltroEls() {
    return {
        q: document.getElementById('ks-filter-q'),
        asin: document.getElementById('ks-filter-asin'),
        prov: document.getElementById('ks-filter-prov'),
        profitMin: document.getElementById('ks-filter-profit-min'),
        profitMax: document.getElementById('ks-filter-profit-max'),
        roiMin: document.getElementById('ks-filter-roi-min'),
        roiMax: document.getElementById('ks-filter-roi-max'),
        priceMin: document.getElementById('ks-filter-price-min'),
        priceMax: document.getElementById('ks-filter-price-max'),
        provPriceMin: document.getElementById('ks-filter-provprice-min'),
        provPriceMax: document.getElementById('ks-filter-provprice-max'),
        ventasMin: document.getElementById('ks-filter-ventas-min'),
        ventasMax: document.getElementById('ks-filter-ventas-max'),
        clear: document.getElementById('ks-filter-clear'),
    };
}

function applyFiltros(productos) {
    const els = getFiltroEls();
    if (!els.q && !els.asin && !els.prov && !els.profitMin && !els.profitMax && !els.roiMin && !els.roiMax && !els.priceMin && !els.priceMax && !els.provPriceMin && !els.provPriceMax && !els.ventasMin && !els.ventasMax) return productos;

    const q = normalizeStr(els.q?.value);
    const asinQ = normalizeStr(els.asin?.value);
    const provQ = String(els.prov?.value || '');
    const profitMin = parseNum(els.profitMin?.value);
    const profitMax = parseNum(els.profitMax?.value);
    const roiMin = parseNum(els.roiMin?.value);
    const roiMax = parseNum(els.roiMax?.value);
    const priceMin = parseNum(els.priceMin?.value);
    const priceMax = parseNum(els.priceMax?.value);
    const provPriceMin = parseNum(els.provPriceMin?.value);
    const provPriceMax = parseNum(els.provPriceMax?.value);
    const ventasMin = parseNum(els.ventasMin?.value);
    const ventasMax = parseNum(els.ventasMax?.value);

    return productos.filter((p) => {
        // Buscador general (nombre / asin / proveedor)
        if (q) {
            const nombre = normalizeStr(p?.nombre);
            const asin = normalizeStr(getAsinFromUrl(p?.url_amazon));
            const prov = normalizeStr(p?.proveedor);
            if (!(nombre.includes(q) || asin.includes(q) || prov.includes(q))) return false;
        }

        // ASIN
        if (asinQ) {
            const asin = normalizeStr(getAsinFromUrl(p?.url_amazon));
            if (!asin.includes(asinQ)) return false;
        }

        // Proveedor
        if (provQ) {
            const prov = String(p?.proveedor || '');
            if (prov !== provQ) return false;
        }

        // Profit (€)
        const profit = getProfitForItem(p);
        if (Number.isFinite(profitMin)) {
            if (!Number.isFinite(profit) || profit < profitMin) return false;
        }
        if (Number.isFinite(profitMax)) {
            if (!Number.isFinite(profit) || profit > profitMax) return false;
        }

        // ROI (%)
        const roi = getRoiForItem(p);
        if (Number.isFinite(roiMin)) {
            if (!Number.isFinite(roi) || roi < roiMin) return false;
        }
        if (Number.isFinite(roiMax)) {
            if (!Number.isFinite(roi) || roi > roiMax) return false;
        }

        // Precio Amazon
        const precio = getPrecioAmazon(p);
        if (Number.isFinite(priceMin)) {
            if (!Number.isFinite(precio) || precio < priceMin) return false;
        }
        if (Number.isFinite(priceMax)) {
            if (!Number.isFinite(precio) || precio > priceMax) return false;
        }

        // Precio Proveedor
        const precioProv = getPrecioProveedor(p);
        if (Number.isFinite(provPriceMin)) {
            if (!Number.isFinite(precioProv) || precioProv < provPriceMin) return false;
        }
        if (Number.isFinite(provPriceMax)) {
            if (!Number.isFinite(precioProv) || precioProv > provPriceMax) return false;
        }

        // Ventas/mes estimadas
        if (Number.isFinite(ventasMin) || Number.isFinite(ventasMax)) {
            const ventas = p.ventas_estimacion?.ventas_estimadas ?? 0;
            if (Number.isFinite(ventasMin) && ventas < ventasMin) return false;
            if (Number.isFinite(ventasMax) && ventas > ventasMax) return false;
        }

        return true;
    });
}

function syncProveedorOptions(productos) {
    const els = getFiltroEls();
    const sel = els.prov;
    if (!sel) return;

    const current = String(sel.value || '');
    const allProviders = Array.from(
        new Set((productos || []).map(p => String(p?.proveedor || '').trim()).filter(Boolean))
    ).sort((a, b) => a.localeCompare(b, 'es'));

    const plan = (window._ksPlan || 'starter').toLowerCase();
    const isAdmin = window._ksIsSuperuser || (window._ksRole || '') === 'admin';
    const isEssentialPlus = isAdmin || PLAN_ESSENTIAL_PLUS.has(plan) || plan === 'admin';
    const providers = isEssentialPlus ? allProviders : allProviders.slice(0, 3);

    const opts = [
        '<option value="">– Proveedor –</option>',
        ...providers.map(p => `<option value="${safeText(p)}">${safeText(p)}</option>`),
    ];
    sel.innerHTML = opts.join('');

    // restaurar selección si sigue existiendo
    if (current && providers.includes(current)) sel.value = current;
}

function renderTabla(productos, totalAll) {
    const tbody = document.getElementById('ks-tbody');
    const totalEl = document.getElementById('ks-total');
    const beneficioEl = document.getElementById('ks-beneficio');
    const countEl = document.getElementById('ks-count');

    if (!tbody || !totalEl) return;

    const shown = Array.isArray(productos) ? productos.length : 0;
    const all = Number(totalAll) || shown;
    totalEl.textContent = (all === shown) ? `${shown} en lista` : `${shown} de ${all}`;

    // Beneficio de ventas: profit × ventas/mes por producto
    const key = (destino === 'fba') ? 'beneficio_fba' : 'beneficio_fbm';
    const totalBeneficio = (Array.isArray(productos) ? productos : []).reduce((acc, it) => {
        const b = Number(it?.[key]) || 0;
        if (b <= 0) return acc;
        const ventas = Number(it?.ventas_estimadas_override ?? it?.ventas_estimacion?.ventas_estimadas ?? 0);
        return acc + b * Math.max(0, ventas);
    }, 0);
    if (beneficioEl) beneficioEl.textContent = fmtEUR(totalBeneficio);
    if (countEl) countEl.textContent = String(shown);

    if (!productos || productos.length === 0) {
        tbody.innerHTML = `<tr><td colspan="10" class="ks-muted">Sin resultados</td></tr>`;
        return;
    }

    tbody.innerHTML = productos.map(renderRow).join('');
}

const _KS_RATES_L  = { uk: 1/1.17, pl: 1/0.233, se: 1/0.088, tr: 1/0.027 };
const _KS_SYM_L    = { uk:'£', pl:'zł', se:'kr', tr:'₺', default:'€' };
const _KS_DEC_L    = { se:0, tr:0 };
function fmtEUR(v) {
    const k = window._ksUserCurrKey || 'default';
    const rate = _KS_RATES_L[k];
    const val  = rate ? (Number(v) || 0) * rate : (Number(v) || 0);
    const sym  = _KS_SYM_L[k] || '€';
    const dec  = _KS_DEC_L[k] ?? 2;
    return `${sym}${val.toFixed(dec)}`;
}

function safeText(v) {
    return String(v ?? '').replace(/[<>]/g, '');
}

function renderPrecio(label, precio, available) {
    if (available === false) {
        return `<div class="ks-kv"><span class="ks-k">${label}:</span> <span class="no-disponible">No disponible</span></div>`;
    }
    return `<div class="ks-kv"><span class="ks-k">${label}:</span> <span>${fmtEUR(precio)}</span></div>`;
}

const KS_MKT_INFO = [
    { key: 'amazon.es',     flag: '🇪🇸', label: 'ES', fbaFee: 4.50 },
    { key: 'amazon.de',     flag: '🇩🇪', label: 'DE', fbaFee: 4.50 },
    { key: 'amazon.fr',     flag: '🇫🇷', label: 'FR', fbaFee: 4.50 },
    { key: 'amazon.it',     flag: '🇮🇹', label: 'IT', fbaFee: 4.50 },
    { key: 'amazon.co.uk',  flag: '🇬🇧', label: 'UK', fbaFee: 4.50 },
    { key: 'amazon.nl',     flag: '🇳🇱', label: 'NL', fbaFee: 4.50 },
    { key: 'amazon.pl',     flag: '🇵🇱', label: 'PL', fbaFee: 4.50 },
    { key: 'amazon.se',     flag: '🇸🇪', label: 'SE', fbaFee: 4.50 },
    { key: 'amazon.com.be', flag: '🇧🇪', label: 'BE', fbaFee: 4.50 },
    { key: 'amazon.com.tr', flag: '🇹🇷', label: 'TR', fbaFee: 4.50 },
];

function ksCalcProfit(precioVenta, precioProveedor, fbaFee, isFba) {
    const TASA = 0.15;
    const precio = Number(precioVenta) || 0;
    const coste = Number(precioProveedor) || 0;
    if (precio <= 0 || coste <= 0) return { beneficio: NaN, roi: NaN };
    const referral = Math.max(0.30, precio * TASA);
    const fees = isFba ? referral + (Number(fbaFee) || 4.50) : referral;
    const beneficio = precio - fees - coste;
    const roi = coste > 0 ? (beneficio / coste) * 100 : NaN;
    return { beneficio, roi };
}

function renderPreciosVenta(p) {
    const mkts = Array.isArray(p?.marketplaces) && p.marketplaces.length > 0 ? p.marketplaces : null;
    const preciosPorMercado = p?.precios_por_mercado || {};
    const hasData = p?.precio_subida != null || p?.precio_min != null || p?.precio_max != null;
    const isFba = destino === 'fba';
    const coste = Number(p?.precio_proveedor) || 0;

    let preciosBadges = '';
    if (mkts && mkts.length > 0) {
        const activeMkts = KS_MKT_INFO.filter(m => mkts.includes(m.key));
        preciosBadges = activeMkts.map(m => {
            const mktPrecio = preciosPorMercado[m.key];
            const precioSubida = mktPrecio?.subida ?? p?.precio_subida;
            const _fbaFee = (window.getFbaFeeByPeso && (p?.peso_g || p?.largo_cm))
                ? window.getFbaFeeByPeso(Number(p.peso_g) || 0, Number(p.largo_cm) || 0, Number(p.ancho_cm) || 0, Number(p.alto_cm) || 0)
                : (Number(p?.fba_fee) || m.fbaFee);
            const { beneficio, roi } = coste > 0 && precioSubida ? ksCalcProfit(precioSubida, coste, _fbaFee, isFba) : { beneficio: NaN, roi: NaN };
            const roiStr = Number.isFinite(roi) ? `ROI: ${roi.toFixed(0)}%` : '';
            const bStr = Number.isFinite(beneficio) ? fmtEUR(beneficio) : '';
            const pStr = precioSubida != null ? fmtEUR(precioSubida) : '-';
            const cls = Number.isFinite(beneficio) ? (beneficio >= 0 ? 'positivo' : 'negativo') : '';
            return `<div class="ks-mkt-badge">
                <span class="ks-mkt-flag${(!Number.isFinite(beneficio) || beneficio <= 0) ? ' ks-mkt-flag--no-profit' : ''}">${m.flag}</span>
                <span class="ks-mkt-price">${pStr}</span>
                ${bStr ? `<span class="ks-mkt-profit ${cls}">${bStr}</span>` : ''}
                ${roiStr ? `<span class="ks-mkt-roi ${cls}">${roiStr}</span>` : ''}
            </div>`;
        }).join('');
    } else {
        const subida = p?.precio_subida != null ? fmtEUR(p.precio_subida) : '-';
        const min = p?.precio_min != null ? fmtEUR(p.precio_min) : '-';
        const max = p?.precio_max != null ? fmtEUR(p.precio_max) : '-';
        preciosBadges = `
            <div class="ks-kv"><span class="ks-k">Subida:</span> <span>${subida}</span></div>
            <div class="ks-kv"><span class="ks-k">Mín:</span> <span>${min}</span></div>
            <div class="ks-kv"><span class="ks-k">Máx:</span> <span>${max}</span></div>`;
    }

    const mktDataJson = encodeURIComponent(JSON.stringify({
        precio_subida: p?.precio_subida ?? null,
        precio_min: p?.precio_min ?? null,
        precio_max: p?.precio_max ?? null,
        marketplaces: p?.marketplaces ?? [],
        precios_por_mercado: p?.precios_por_mercado ?? {},
    }));

    return `
        <div class="ks-precios-venta">
            ${preciosBadges}
            <button class="btn btn-nav ks-btn-edit-precios" type="button"
                data-edit-precios="${p.id}"
                data-precios-json="${mktDataJson}">
                ${hasData || (mkts && mkts.length > 0) ? 'Editar' : 'Configurar'}
            </button>
        </div>
    `;
}

function renderGuardarBtn(p) {
    const api = window.KS_GUARDADOS;
    if (!api || !p || p.id == null) return '';
    const saved = !!api.has(p.id);
    // En listas FBA/FBM evitamos el texto "Quitar" para no confundirlo con "Eliminar".
    const texto = saved ? 'Guardado' : 'Guardar';
    return `<button class="btn ks-btn-save" type="button" data-save="${String(p.id)}">${texto}</button>`;
}

function renderMoverBtn(p) {
    if (!p || p.id == null) return '';
    if (destino === 'fba') {
        return `<button class="btn btn-fbm ks-btn-move" type="button" data-move="fbm" data-id="${String(p.id)}">FBM</button>`;
    }
    if (destino === 'fbm') {
        return `<button class="btn btn-fba ks-btn-move" type="button" data-move="fba" data-id="${String(p.id)}">FBA</button>`;
    }
    return '';
}

function renderMoverBtnMenu(p) {
    if (!p || p.id == null) return '';
    if (destino === 'fba') {
        return `<button class="ks-more-dropdown-item ks-btn-move" type="button" data-move="fbm" data-id="${String(p.id)}">Mover a FBM</button>`;
    }
    if (destino === 'fbm') {
        return `<button class="ks-more-dropdown-item ks-btn-move" type="button" data-move="fba" data-id="${String(p.id)}">Mover a FBA</button>`;
    }
    return '';
}

// Tablas y lógica de estimación de ventas — misma fuente que comparacion.js
const _KS_LOOKUP_LISTAS = {
    "Hogar y cocina":        [[100,8500],[500,4200],[1000,2800],[5000,900],[10000,450],[50000,120],[100000,38],[500000,5]],
    "Deportes y aire libre": [[100,6200],[500,3100],[1000,1950],[5000,650],[10000,320],[50000,85],[100000,25],[500000,3]],
    "Electrónica":           [[100,4800],[500,2400],[1000,1500],[5000,500],[10000,240],[50000,60],[100000,18],[500000,2]],
    "Juguetes y juegos":     [[100,7000],[500,3500],[1000,2200],[5000,720],[10000,360],[50000,95],[100000,30],[500000,4]],
    "Belleza":               [[100,5500],[500,2750],[1000,1700],[5000,560],[10000,280],[50000,75],[100000,22],[500000,3]],
    "Mascotas":              [[100,6000],[500,3000],[1000,1900],[5000,620],[10000,310],[50000,82],[100000,24],[500000,3]],
    "Salud y hogar":         [[100,5800],[500,2900],[1000,1800],[5000,600],[10000,300],[50000,80],[100000,24],[500000,3]],
    "Herramientas":          [[100,4200],[500,2100],[1000,1300],[5000,430],[10000,210],[50000,55],[100000,16],[500000,2]],
    "Jardín":                [[100,4500],[500,2250],[1000,1400],[5000,460],[10000,230],[50000,60],[100000,18],[500000,2]],
    "default":               [[100,6000],[500,3000],[1000,1900],[5000,630],[10000,315],[50000,84],[100000,26],[500000,3]],
};
const _KS_CATEGORY_MAP = {
    "hogar y cocina":"Hogar y cocina","hogar & cocina":"Hogar y cocina","hogar, cocina y menaje":"Hogar y cocina",
    "deportes y aire libre":"Deportes y aire libre","deporte y aire libre":"Deportes y aire libre",
    "electrónica":"Electrónica","electronica":"Electrónica",
    "juguetes y juegos":"Juguetes y juegos",
    "belleza":"Belleza","belleza y cuidado personal":"Belleza",
    "mascotas":"Mascotas","productos para mascotas":"Mascotas",
    "salud y hogar":"Salud y hogar",
    "herramientas y mejoras del hogar":"Herramientas","herramientas":"Herramientas",
    "jardín":"Jardín","jardin":"Jardín",
};
const _KS_MARKETS = [
    { key: 'amazon.es',     flag: '🇪🇸', mult: 1.00 },
    { key: 'amazon.de',     flag: '🇩🇪', mult: 1.83 },
    { key: 'amazon.fr',     flag: '🇫🇷', mult: 1.33 },
    { key: 'amazon.it',     flag: '🇮🇹', mult: 1.17 },
    { key: 'amazon.co.uk',  flag: '🇬🇧', mult: 2.17 },
    { key: 'amazon.nl',     flag: '🇳🇱', mult: 0.67 },
    { key: 'amazon.pl',     flag: '🇵🇱', mult: 0.60 },
    { key: 'amazon.se',     flag: '🇸🇪', mult: 0.50 },
    { key: 'amazon.com.be', flag: '🇧🇪', mult: 0.40 },
    { key: 'amazon.com.tr', flag: '🇹🇷', mult: 0.33 },
];

function _ksNormCat(raw) {
    if (!raw) return 'default';
    return _KS_CATEGORY_MAP[raw.toLowerCase().trim()] || raw.trim();
}

function _ksLogInterp(bsr, puntos, mult) {
    if (!puntos || !bsr || bsr <= 0) return 0;
    if (bsr <= puntos[0][0]) return Math.round(puntos[0][1] * mult);
    if (bsr >= puntos[puntos.length - 1][0]) return Math.round(puntos[puntos.length - 1][1] * mult * 0.5);
    for (let i = 0; i < puntos.length - 1; i++) {
        const [x0, y0] = puntos[i], [x1, y1] = puntos[i + 1];
        if (bsr >= x0 && bsr <= x1) {
            const t = (Math.log(bsr) - Math.log(x0)) / (Math.log(x1) - Math.log(x0));
            return Math.round((y0 + t * (y1 - y0)) * mult);
        }
    }
    return 0;
}

function renderVentasBadge(p) {
    const bsr = p?.bsr;
    const est = p?.ventas_estimacion;
    const override = p?.ventas_estimadas_override;

    // Sin ningún dato
    if (!bsr && !est && override == null) {
        return `<span class="ks-ventas-mini-empty">—</span>`;
    }

    const catNorm = _ksNormCat(p?.bsr_categoria);
    const tabla = _KS_LOOKUP_LISTAS[catNorm] || _KS_LOOKUP_LISTAS['default'];
    let vals;

    if (bsr) {
        // Cálculo real con BSR + curva logarítmica (igual que comparacion.js)
        vals = _KS_MARKETS.map(m => _ksLogInterp(bsr, tabla, m.mult));
    } else {
        // Sin BSR: escalar desde ventas_estimadas de ES
        const ventasEs = override != null ? override : (est?.ventas_estimadas ?? 0);
        if (!ventasEs) return `<span class="ks-ventas-mini-empty">—</span>`;
        const esMult = 0.30;
        const base = ventasEs / esMult;
        vals = _KS_MARKETS.map(m => Math.round(base * m.mult));
    }

    const rows = _KS_MARKETS.map((m, i) =>
        `<div class="ks-vm-row"><span class="ks-vm-flag">${m.flag}</span><span class="ks-vm-num">${vals[i].toLocaleString('es-ES')}</span></div>`
    ).join('');
    return `<div class="ks-vm-grid">${rows}</div>`;
}

function getActiveMkts(p) {
    return Array.isArray(p?.marketplaces) && p.marketplaces.length > 0
        ? KS_MKT_INFO.filter(m => p.marketplaces.includes(m.key))
        : [KS_MKT_INFO.find(m => m.key === 'amazon.es') || KS_MKT_INFO[0]];
}

function renderMktTr(p, mkt, isFirst, rowspan) {
    const preciosPorMercado = p?.precios_por_mercado || {};
    const mktPrecio = preciosPorMercado[mkt.key];
    const coste = Number(p?.precio_proveedor) || 0;
    const isFba = destino === 'fba';

    const precioAmazonMkt = mktPrecio?.amazon ?? (Number(p?.precio_amazon) || null);
    const precioSubida = mktPrecio?.subida ?? p?.precio_subida ?? null;

    const _fbaFee = (window.getFbaFeeByPeso && (p?.peso_g || p?.largo_cm))
        ? window.getFbaFeeByPeso(Number(p.peso_g) || 0, Number(p.largo_cm) || 0, Number(p.ancho_cm) || 0, Number(p.alto_cm) || 0)
        : (Number(p?.fba_fee) || mkt.fbaFee);
    const { beneficio, roi } = (coste > 0 && precioSubida)
        ? ksCalcProfit(precioSubida, coste, _fbaFee, isFba)
        : { beneficio: NaN, roi: NaN };

    const profitCls = Number.isFinite(beneficio) ? (beneficio >= 0 ? 'positivo' : 'negativo') : 'ks-muted';
    const roiCls    = Number.isFinite(roi)        ? (roi >= 0        ? 'positivo' : 'negativo') : 'ks-muted';

    const amazonStr = precioAmazonMkt != null ? fmtEUR(precioAmazonMkt) : '-';
    const profitStr = Number.isFinite(beneficio) ? fmtEUR(beneficio) : '-';
    const roiStr    = Number.isFinite(roi)       ? fmtPct(roi)       : '-';

    const ventasReales = p?.ventas_reales_por_mercado?.[mkt.key] ?? null;
    const ventasVal    = ventasReales != null ? String(ventasReales) : '';

    // Celdas que solo aparecen en la primera fila del grupo (rowspan)
    const asin    = (p.url_amazon || '').match(/\b([A-Z0-9]{10})\b/);
    const asinTxt = asin ? asin[1] : '-';
    const imgAz   = p.imagen          ? `<img src="${p.imagen}" alt="" class="ks-thumb" />` : '';
    const imgProv = p.imagen_proveedor ? `<img src="${p.imagen_proveedor}" alt="" class="ks-thumb" />` : '';
    const imgs    = (imgAz || imgProv) ? `<div class="ks-thumbs">${imgAz}${imgProv}</div>` : '';
    const provAvail   = p.proveedor_available !== false;
    const precioProvStr = provAvail
        ? (p.precio_proveedor != null ? fmtEUR(p.precio_proveedor) : '-')
        : '<span class="no-disponible">No disp.</span>';

    const rs = rowspan > 1 ? ` rowspan="${rowspan}"` : '';

    const _hazmatLista = (window.getHazmatProducto && isFirst) ? window.getHazmatProducto(p) : null;
    const _hazmatBadgesHtml = (_hazmatLista && window.renderHazmatBadges && _hazmatLista.flags.length > 0)
        ? `<div class="hz-badges-row hz-badges-row--tabla">${window.renderHazmatBadges(_hazmatLista, !_hazmatLista.confirmado)}</div>` : '';

    const firstCells = isFirst ? `
            <td${rs} class="ks-td-producto">
                <div class="ks-prod">
                    ${imgs}
                    <div class="ks-prod-meta">
                        <div class="ks-prod-name">${safeText(p.nombre || '-')}</div>
                        ${_hazmatBadgesHtml}
                        <div class="ks-prod-links">
                            ${p.url_amazon   ? `<a href="${p.url_amazon}"   target="_blank" rel="noopener">Amazon</a>`    : ''}
                            ${p.url_proveedor ? `<a href="${p.url_proveedor}" target="_blank" rel="noopener">Proveedor</a>` : ''}
                        </div>
                    </div>
                </div>
            </td>
            <td${rs}>
                <div class="ks-asin-txt">${safeText(asinTxt)}</div>
            </td>
            <td${rs}>
                <div class="ks-prov-cell">
                    <div class="ks-prov-name">${safeText(p.proveedor || '-')}</div>
                    <div class="ks-prov-price">${precioProvStr}</div>
                </div>
            </td>` : '';

    const firstAcciones = isFirst ? `
            <td${rs} class="ks-td-acciones">
                <div class="ks-table-acciones-cell">
                    <button class="btn btn-nav ks-btn-verificar" type="button" data-verificar="${p.id}" ${ksYaVerificadoHoy(p.id) ? 'disabled title="Ya analizado hoy"' : ''}>
                        ${ksYaVerificadoHoy(p.id) ? 'Analizado' : 'Analizar'}
                    </button>
                    <a class="btn btn-nav ks-btn-view" href="comparacion.html?id=${encodeURIComponent(p.id)}&from=${encodeURIComponent(destino)}">Ver</a>
                    <div class="ks-more-menu-wrap">
                        <button class="ks-more-btn ks-btn-more" type="button" data-more="${p.id}" title="Más opciones">⋮</button>
                        <div class="ks-more-dropdown" id="ks-more-${p.id}">
                            ${renderMoverBtnMenu(p)}
                            <button class="ks-more-dropdown-item ks-btn-save" type="button" data-save="${String(p.id)}">${(window.KS_GUARDADOS && window.KS_GUARDADOS.has(p.id)) ? 'Guardado' : 'Guardar'}</button>
                            <hr class="ks-more-dropdown-sep">
                            <button class="ks-more-dropdown-item item-danger ks-btn-del" type="button" data-del="${p.id}">Eliminar</button>
                        </div>
                    </div>
                </div>
            </td>
            <td${rs} class="ks-autorevisar-cell">
                <label>
                    <input type="checkbox" class="ks-revision-diaria" data-id="${p.id}" ${p.en_revision_diaria ? 'checked' : ''}>
                    Vigilancia
                </label>
            </td>` : '';

    const trClass = isFirst ? 'ks-tr-first' : 'ks-tr-mkt';

    return `
        <tr class="${trClass}" data-id="${p.id}" data-mkt="${mkt.key}">
            ${firstCells}
            <td class="ks-td-mkt">
                <div class="ks-mkt-label">
                    <span class="ks-mkt-row-flag${(!Number.isFinite(beneficio) || beneficio <= 0) ? ' ks-mkt-row-flag--no-profit' : ''}">${mkt.flag}</span>
                    <span class="ks-mkt-row-domain">${mkt.key}</span>
                </div>
            </td>
            <td class="ks-td-amazon-price">
                <span class="ks-amazon-price-cell">${amazonStr}</span>
            </td>
            <td class="ks-td-profit">
                <span class="${profitCls}">${profitStr}</span>
            </td>
            <td class="ks-td-roi">
                <span class="${roiCls}">${roiStr}</span>
            </td>
            <td class="ks-td-ventas">
                <input class="ks-ventas-input" type="number" min="0" step="1"
                    placeholder="0"
                    value="${safeText(ventasVal)}"
                    data-ventas-id="${p.id}"
                    data-ventas-mkt="${mkt.key}"
                    title="Ventas reales en ${mkt.key}">
            </td>
            ${firstAcciones}
        </tr>
    `;
}

function renderRow(p) {
    const mkts = getActiveMkts(p);
    return mkts.map((mkt, i) => renderMktTr(p, mkt, i === 0, mkts.length)).join('');
}

function confirmEliminarUltimoEnTabla() {
    return new Promise((resolve) => {
        // Reutilizamos los estilos del overlay de auth para mantener consistencia.
        const overlay = document.createElement('div');
        overlay.className = 'ks-auth-overlay';
        overlay.setAttribute('role', 'dialog');
        overlay.setAttribute('aria-modal', 'true');

        overlay.innerHTML = `
            <div class="ks-auth-modal">
                <h2>¿Eliminar el último producto?</h2>
                <p class="ks-muted">Solo quedaba 1 en esta tabla. ¿Seguro que quieres eliminarlo?</p>
                <div class="ks-actions">
                    <button type="button" class="btn btn-rechazar" data-ks-confirm="yes">Eliminar</button>
                    <button type="button" class="btn btn-nav" data-ks-confirm="no">Esperar</button>
                </div>
            </div>
        `;

        function cleanup(v) {
            document.removeEventListener('keydown', onKey);
            overlay.remove();
            document.body.classList.remove('ks-locked');
            resolve(v);
        }

        overlay.addEventListener('click', (ev) => {
            const yes = ev.target?.closest?.('[data-ks-confirm="yes"]');
            const no = ev.target?.closest?.('[data-ks-confirm="no"]');
            if (yes) return cleanup(true);
            if (no) return cleanup(false);
            // click fuera = Esperar
            if (ev.target === overlay) return cleanup(false);
        });

        function onKey(e) {
            if (e.key === 'Escape') {
                cleanup(false);
            }
        }

        document.addEventListener('keydown', onKey);

        document.body.classList.add('ks-locked');
        document.body.appendChild(overlay);
    });
}

async function moverItem(id, destinoNuevo, btnEl) {
    const btn = btnEl;
    if (btn) {
        btn.disabled = true;
        btn.dataset._oldText = btn.textContent || '';
        btn.textContent = 'Moviendo…';
    }
    try {
        const url = `${BACKEND_URL}/listas/${encodeURIComponent(destino)}/${encodeURIComponent(id)}/mover/${encodeURIComponent(destinoNuevo)}`;
        const res = await authFetch(url, { method: 'POST' });
        if (!res.ok) {
            let errMsg = `HTTP ${res.status}`;
            try {
                const errData = await res.json();
                if (errData.detail) errMsg = errData.detail;
            } catch(e){}
            throw new Error(errMsg);
        }
        await loadLista();
    } catch (e) {
        console.error('Error moviendo:', e);
        alert(`No se pudo mover: ${e.message}`);
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.textContent = btn.dataset._oldText || btn.textContent;
            delete btn.dataset._oldText;
        }
    }
}

async function loadLista() {
    const tbody = document.getElementById('ks-tbody');
    const totalEl = document.getElementById('ks-total');
    const beneficioEl = document.getElementById('ks-beneficio');
    const countEl = document.getElementById('ks-count');

    if (!tbody || !totalEl) return;

    if (!['fba', 'fbm'].includes(destino)) {
        tbody.innerHTML = `<tr><td colspan="10" class="ks-muted">Destino inválido</td></tr>`;
        return;
    }

    tbody.innerHTML = `<tr><td colspan="10" class="ks-muted">Cargando…</td></tr>`;

    try {
        const res = await authFetch(`${BACKEND_URL}/listas/${destino}?limite=200&offset=0`);
        if (!res.ok) {
            let errMsg = `HTTP ${res.status}`;
            try {
                const errData = await res.json();
                if (errData.detail) errMsg = errData.detail;
            } catch(e){}
            throw new Error(errMsg);
        }
        const data = await res.json();
        const productos = Array.isArray(data.productos) ? data.productos : [];

        // Exponer en memoria para acciones como Guardar/Quitar sin re-fetch.
        window.__ks_lista_productos = productos;

        // Filtros
        syncProveedorOptions(productos);
        const filtrados = applyFiltros(productos);

        // Render (y resumen) según filtros
        renderTabla(filtrados, productos.length);
    } catch (e) {
        console.error('Error cargando lista:', e);
        tbody.innerHTML = `<tr><td colspan="10" class="ks-muted">Error cargando: ${safeText(e.message)}</td></tr>`;
        if (beneficioEl) beneficioEl.textContent = '-';
        if (countEl) countEl.textContent = '-';
    }
}

function renderConFiltros() {
    const arr = Array.isArray(window.__ks_lista_productos) ? window.__ks_lista_productos : [];
    const filtrados = applyFiltros(arr);
    renderTabla(filtrados, arr.length);
}

async function eliminarItem(id) {
    const tbody = document.getElementById('ks-tbody');
    if (!tbody) return;

    // Si es el último elemento real de la lista, pedir confirmación (alerta centrada).
    const totalAll = Array.isArray(window.__ks_lista_productos) ? window.__ks_lista_productos.length : NaN;
    if (totalAll === 1) {
        const ok = await confirmEliminarUltimoEnTabla();
        if (!ok) return;
    }

    try {
        const res = await authFetch(`${BACKEND_URL}/listas/${destino}/${id}`, { method: 'DELETE' });
        if (!res.ok) {
            let errMsg = `HTTP ${res.status}`;
            try {
                const errData = await res.json();
                if (errData.detail) errMsg = errData.detail;
            } catch(e){}
            throw new Error(errMsg);
        }

        // quitar de UI
        const tr = tbody.querySelector(`tr[data-id="${CSS.escape(String(id))}"]`);
        tr?.remove();

        // Limpieza cruzada: que no salga en ninguna de las 3 secciones.
        try {
            // Quitar de Guardados (si estaba guardado)
            window.KS_GUARDADOS?.remove?.(id);
        } catch {}

        try {
            // Si estaba también en la otra lista (no debería), lo quitamos best-effort.
            const other = (destino === 'fba') ? 'fbm' : 'fba';
            const resOther = await authFetch(`${BACKEND_URL}/listas/${other}/${encodeURIComponent(id)}`, { method: 'DELETE' });
            // Ignorar 404 (no estaba en esa lista)
            if (resOther.ok) {
                // ok
            }
        } catch {}

        // refrescar contador/estado
        await loadLista();
    } catch (e) {
        console.error('Error eliminando:', e);
        alert(`No se pudo eliminar: ${e.message}`);
    }
}

function mostrarAlertaKingstar(data) {
    const kingstar = data?.kingstar;
    if (!kingstar) return;

    if (!kingstar.tiene_buybox) {
        const sellerActual = kingstar.seller_actual || 'desconocido';
        const puedeBajar = kingstar.puede_bajar;
        const precioMin = kingstar.precio_min != null ? fmtEUR(kingstar.precio_min) : 'no configurado';
        let msg = `Te han quitado el puesto en este producto.\nVendedor actual: ${sellerActual}\n`;
        if (puedeBajar === true) {
            msg += `Precio recomendado: puedes bajar hasta ${precioMin}`;
        } else if (puedeBajar === false) {
            msg += `Ya estás en el precio mínimo (${precioMin}). No puedes bajar más.`;
        } else {
            msg += `Precio mínimo no configurado. Configura tus precios para ver recomendaciones.`;
        }
        alert(msg);
    }
}

const KS_ALL_MKTS = [
    { key: 'amazon.es',     flag: '🇪🇸', label: 'España' },
    { key: 'amazon.de',     flag: '🇩🇪', label: 'Alemania' },
    { key: 'amazon.fr',     flag: '🇫🇷', label: 'Francia' },
    { key: 'amazon.it',     flag: '🇮🇹', label: 'Italia' },
    { key: 'amazon.co.uk',  flag: '🇬🇧', label: 'Reino Unido' },
    { key: 'amazon.nl',     flag: '🇳🇱', label: 'Países Bajos' },
    { key: 'amazon.pl',     flag: '🇵🇱', label: 'Polonia' },
    { key: 'amazon.se',     flag: '🇸🇪', label: 'Suecia' },
    { key: 'amazon.com.be', flag: '🇧🇪', label: 'Bélgica' },
    { key: 'amazon.com.tr', flag: '🇹🇷', label: 'Turquía' },
];

function renderMktPrecioFields(mkt, datos) {
    const pp = datos.precios_por_mercado?.[mkt.key] || {};
    const subida = pp.subida ?? datos.precio_subida ?? '';
    const min = pp.min ?? datos.precio_min ?? '';
    const max = pp.max ?? datos.precio_max ?? '';
    return `
        <div class="ks-mkt-precio-group">
            <div class="ks-mkt-precio-header">
                <span class="ks-mkt-precio-flag">${mkt.flag}</span>
                <span class="ks-mkt-precio-name">${mkt.label}</span>
                <span class="ks-mkt-precio-domain">${mkt.key}</span>
                <span class="ks-mkt-roi-preview" id="roi-prev-${mkt.key.replace(/\./g, '-')}"></span>
            </div>
            <div class="ks-precio-row-3">
                <label class="ks-precio-label-sm">Subida (€)
                    <input class="ks-precio-input" type="number" name="subida_${mkt.key}" step="0.01" min="0"
                        placeholder="Ej: 19.99" value="${subida}"
                        data-mkt="${mkt.key}" data-role="subida">
                </label>
                <label class="ks-precio-label-sm">Mín (€)
                    <input class="ks-precio-input" type="number" name="min_${mkt.key}" step="0.01" min="0"
                        placeholder="Ej: 15.99" value="${min}">
                </label>
                <label class="ks-precio-label-sm">Máx (€)
                    <input class="ks-precio-input" type="number" name="max_${mkt.key}" step="0.01" min="0"
                        placeholder="Ej: 29.99" value="${max}">
                </label>
            </div>
        </div>
    `;
}

async function editarPreciosItem(compId, datos) {
    const activeMkts = Array.isArray(datos.marketplaces) && datos.marketplaces.length > 0
        ? KS_ALL_MKTS.filter(m => datos.marketplaces.includes(m.key))
        : null;
    const isFba = destino === 'fba';
    const prod = (window.__ks_lista_productos || []).find(p => String(p.id) === String(compId));
    const coste = Number(prod?.precio_proveedor) || 0;

    const overlay = document.createElement('div');
    overlay.className = 'ks-precio-panel';

    let formContent;
    if (activeMkts && activeMkts.length > 0) {
        formContent = `
            <p class="ks-precio-panel-desc">Configura precio de subida, mínimo y máximo para cada mercado activo.</p>
            <div class="ks-mkts-list">
                ${activeMkts.map(m => renderMktPrecioFields(m, datos)).join('')}
            </div>
        `;
    } else {
        // Fallback: sin marketplaces configurados → formulario clásico + selector de mercados
        formContent = `
            <p class="ks-precio-panel-desc">No hay mercados configurados. Selecciona los mercados donde vendes:</p>
            <div class="ks-mkt-checkboxes" style="display:flex;flex-wrap:wrap;gap:0.5rem;margin-bottom:1rem;">
                ${KS_ALL_MKTS.map(m => `
                    <label class="ks-mkt-chk-label">
                        <input type="checkbox" name="mkt_sel" value="${m.key}" checked>
                        ${m.flag} ${m.label}
                    </label>
                `).join('')}
            </div>
            <div class="ks-precio-row-3">
                <label class="ks-precio-label-sm">Subida (€)
                    <input class="ks-precio-input" type="number" name="precio_subida" step="0.01" min="0"
                        placeholder="Ej: 19.99" value="${datos.precio_subida ?? ''}">
                </label>
                <label class="ks-precio-label-sm">Mín (€)
                    <input class="ks-precio-input" type="number" name="precio_min" step="0.01" min="0"
                        placeholder="Ej: 15.99" value="${datos.precio_min ?? ''}">
                </label>
                <label class="ks-precio-label-sm">Máx (€)
                    <input class="ks-precio-input" type="number" name="precio_max" step="0.01" min="0"
                        placeholder="Ej: 29.99" value="${datos.precio_max ?? ''}">
                </label>
            </div>
        `;
    }

    const formClass = activeMkts ? 'ks-precio-form ks-precio-form--block' : 'ks-precio-form';
    overlay.innerHTML = `
        <div class="ks-precio-panel-inner">
            <button class="ks-precio-panel-close" type="button" aria-label="Cerrar">&times;</button>
            <h3 class="ks-precio-panel-title" style="padding:1.25rem 1.5rem 0.75rem;">Configurar precios de venta</h3>
            <form class="${formClass}" id="ks-edit-precios-form">
                ${formContent}
                <div class="ks-precio-form-actions" style="${activeMkts ? 'padding:0 1.5rem 1.5rem;margin-top:0.5rem;' : ''}">
                    <button type="submit" class="btn btn-fba">Guardar</button>
                </div>
            </form>
        </div>
    `;

    function close() {
        overlay.classList.remove('ks-precio-panel--visible');
        setTimeout(() => { overlay.remove(); document.body.classList.remove('ks-locked'); }, 220);
    }

    overlay.querySelector('.ks-precio-panel-close').addEventListener('click', close);
    overlay.addEventListener('click', (ev) => { if (ev.target === overlay) close(); });

    // Actualizar preview de ROI en tiempo real (solo modo multi-mercado)
    function updateRoiPreview(mktKey, precioSubida) {
        const id = `roi-prev-${mktKey.replace(/\./g, '-')}`;
        const el = overlay.querySelector(`#${id}`);
        if (!el) return;
        const precio = parseFloat(precioSubida);
        if (!isFinite(precio) || precio <= 0 || coste <= 0) { el.textContent = ''; return; }
        const _fbaFeePreview = (window.getFbaFeeByPeso && (prod?.peso_g || prod?.largo_cm))
            ? window.getFbaFeeByPeso(Number(prod.peso_g) || 0, Number(prod.largo_cm) || 0, Number(prod.ancho_cm) || 0, Number(prod.alto_cm) || 0)
            : (Number(prod?.fba_fee) || 4.50);
        const { beneficio, roi } = ksCalcProfit(precio, coste, _fbaFeePreview, isFba);
        if (!Number.isFinite(roi)) { el.textContent = ''; return; }
        const cls = roi >= 0 ? 'positivo' : 'negativo';
        el.innerHTML = `<span class="${cls}">${fmtEUR(beneficio)} · ROI ${roi.toFixed(0)}%</span>`;
    }

    if (activeMkts) {
        activeMkts.forEach(m => {
            const inp = overlay.querySelector(`input[name="subida_${m.key}"]`);
            if (inp) {
                updateRoiPreview(m.key, inp.value);
                inp.addEventListener('input', () => updateRoiPreview(m.key, inp.value));
            }
        });
    }

    overlay.querySelector('#ks-edit-precios-form').addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const fd = new FormData(ev.target);

        let body;
        if (activeMkts && activeMkts.length > 0) {
            const precios_por_mercado = {};
            activeMkts.forEach(m => {
                precios_por_mercado[m.key] = {
                    subida: fd.get(`subida_${m.key}`) ? parseFloat(fd.get(`subida_${m.key}`)) : null,
                    min: fd.get(`min_${m.key}`) ? parseFloat(fd.get(`min_${m.key}`)) : null,
                    max: fd.get(`max_${m.key}`) ? parseFloat(fd.get(`max_${m.key}`)) : null,
                };
            });
            // precio_subida global = primer mercado disponible (compatibilidad)
            const firstMkt = activeMkts[0];
            body = {
                precio_subida: precios_por_mercado[firstMkt.key]?.subida ?? null,
                precio_min: precios_por_mercado[firstMkt.key]?.min ?? null,
                precio_max: precios_por_mercado[firstMkt.key]?.max ?? null,
                marketplaces: activeMkts.map(m => m.key),
                precios_por_mercado,
            };
        } else {
            // Modo sin mercados: guardar selección + precios globales
            const mktSel = Array.from(fd.getAll('mkt_sel'));
            body = {
                precio_subida: fd.get('precio_subida') ? parseFloat(fd.get('precio_subida')) : null,
                precio_min: fd.get('precio_min') ? parseFloat(fd.get('precio_min')) : null,
                precio_max: fd.get('precio_max') ? parseFloat(fd.get('precio_max')) : null,
                marketplaces: mktSel.length > 0 ? mktSel : null,
            };
        }

        try {
            const res = await authFetch(`${BACKEND_URL}/listas/${destino}/${encodeURIComponent(compId)}/precios`, {
                method: 'PUT',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body),
            });
            if (!res.ok) {
                let errMsg = `HTTP ${res.status}`;
                try {
                    const errData = await res.json();
                    if (errData.detail) errMsg = errData.detail;
                } catch(e){}
                throw new Error(errMsg);
            }
            close();
            await loadLista();
        } catch (e) {
            alert(`Error guardando precios: ${e.message}`);
        }
    });

    document.body.classList.add('ks-locked');
    document.body.appendChild(overlay);
    requestAnimationFrame(() => overlay.classList.add('ks-precio-panel--visible'));
}

async function verificarItem(compId, btnEl) {
    if (ksYaVerificadoHoy(compId)) {
        ksToast('Este producto ya fue analizado hoy. Se actualiza automáticamente cada 24h.', 'info');
        return;
    }
    btnEl.disabled = true;
    btnEl.textContent = 'Analizando…';
    try {
        const res = await authFetch(`${BACKEND_URL}/comparaciones/${compId}/comprobar-precios`, { method: 'POST' });
        if (!res.ok) {
            let errMsg = `HTTP ${res.status}`;
            try {
                const errData = await res.json();
                if (errData.detail) errMsg = errData.detail;
            } catch(e){}
            throw new Error(errMsg);
        }
        const data = await res.json();

        // Log para el apartado Revisión
        ksUiLog('revision', 'Verificación manual: ok', {
            action: 'item',
            ok: true,
            manual: true,
            destino,
            comparacion_id: compId,
            amazon_available: data?.amazon?.available,
            proveedor_available: data?.proveedor?.available,
            changed_amazon: data?.amazon?.changed,
            changed_supplier: data?.proveedor?.changed,
            old_amazon: data?.amazon?.old,
            new_amazon: data?.amazon?.new,
            old_supplier: data?.proveedor?.old,
            new_supplier: data?.proveedor?.new,
        }, 'INFO');

        // Construir mensaje
        const parts = [];
        if (data.amazon) {
            if (!data.amazon.available) parts.push('Amazon: No disponible');
            else if (data.amazon.changed) parts.push(`Amazon: ${data.amazon.old?.toFixed(2)}€ → ${data.amazon.new?.toFixed(2)}€`);
            else if (data.amazon.new != null) parts.push(`Amazon: sin cambios (${data.amazon.new?.toFixed(2)}€)`);
            else parts.push('Amazon: no se pudo obtener precio');
        }
        if (data.proveedor) {
            if (!data.proveedor.available) parts.push('Proveedor: No disponible');
            else if (data.proveedor.changed) parts.push(`Prov: ${data.proveedor.old?.toFixed(2)}€ → ${data.proveedor.new?.toFixed(2)}€`);
            else if (data.proveedor.new != null) parts.push(`Prov: sin cambios (${data.proveedor.new?.toFixed(2)}€)`);
            else parts.push('Proveedor: no se pudo obtener precio');
        }

        ksMarcarVerificado(compId);
        ksToast(parts.join(' · ') || 'Verificación completada', 'info');

        // Alerta KingstarStore si corresponde
        mostrarAlertaKingstar(data);

        // Actualizar la fila in-place
        const tr = document.querySelector(`tr[data-id="${CSS.escape(String(compId))}"]`);
        if (tr) {
            // Actualizar precio proveedor (celda con rowspan en primera fila)
            const tdProv = tr.querySelector('.ks-prov-price');
            if (tdProv && data.comparacion?.precio_proveedor != null) {
                const prAvail = data.proveedor ? data.proveedor.available : true;
                tdProv.innerHTML = prAvail
                    ? fmtEUR(data.comparacion.precio_proveedor)
                    : '<span class="no-disponible">No disp.</span>';
            }
            // Actualizar precio Amazon y profit/ROI en cada fila de marketplace
            const tbody = document.getElementById('ks-tbody');
            if (tbody && data.comparacion) {
                const updated = {
                    ...((window.__ks_lista_productos || []).find(it => String(it?.id) === String(compId)) || {}),
                    ...data.comparacion,
                };
                tbody.querySelectorAll(`tr[data-id="${CSS.escape(String(compId))}"]`).forEach(row => {
                    const mktKey = row.dataset.mkt;
                    if (!mktKey) return;
                    const mkt = KS_MKT_INFO.find(m => m.key === mktKey);
                    if (!mkt) return;
                    const preciosPorMercado = updated.precios_por_mercado || {};
                    const mktPrecio = preciosPorMercado[mkt.key];
                    const precioAmazonMkt = mktPrecio?.amazon ?? (Number(updated.precio_amazon) || null);
                    const precioSubida = mktPrecio?.subida ?? updated.precio_subida ?? null;
                    const coste = Number(updated.precio_proveedor) || 0;
                    const isFba = destino === 'fba';
                    const _fbaFeeUpd = (window.getFbaFeeByPeso && (updated?.peso_g || updated?.largo_cm))
                        ? window.getFbaFeeByPeso(Number(updated.peso_g) || 0, Number(updated.largo_cm) || 0, Number(updated.ancho_cm) || 0, Number(updated.alto_cm) || 0)
                        : (Number(updated?.fba_fee) || mkt.fbaFee);
                    const { beneficio, roi } = (coste > 0 && precioSubida) ? ksCalcProfit(precioSubida, coste, _fbaFeeUpd, isFba) : { beneficio: NaN, roi: NaN };

                    const tdAz = row.querySelector('.ks-td-amazon-price');
                    if (tdAz) tdAz.innerHTML = `<span class="ks-amazon-price-cell">${precioAmazonMkt != null ? fmtEUR(precioAmazonMkt) : '-'}</span>`;

                    const tdProfit = row.querySelector('.ks-td-profit');
                    if (tdProfit) {
                        const cls = Number.isFinite(beneficio) ? (beneficio >= 0 ? 'positivo' : 'negativo') : 'ks-muted';
                        tdProfit.innerHTML = `<span class="${cls}">${Number.isFinite(beneficio) ? fmtEUR(beneficio) : '-'}</span>`;
                    }
                    const tdRoi = row.querySelector('.ks-td-roi');
                    if (tdRoi) {
                        const cls = Number.isFinite(roi) ? (roi >= 0 ? 'positivo' : 'negativo') : 'ks-muted';
                        tdRoi.innerHTML = `<span class="${cls}">${Number.isFinite(roi) ? fmtPct(roi) : '-'}</span>`;
                    }
                });
            }
        }
    } catch (e) {
        console.error('Error verificando:', e);
        ksUiLog('revision', 'Verificación manual: error', {
            action: 'item',
            ok: false,
            manual: true,
            destino,
            comparacion_id: compId,
            error: String(e?.message || e || 'Error'),
        }, 'WARN');
        ksToast(`Error verificando: ${e.message}`, 'error');
    } finally {
        btnEl.disabled = false;
        btnEl.textContent = 'Analizar';
    }
}

// Plan constants
const PLAN_ESSENTIAL_PLUS = new Set(['essential', 'pro', 'enterprise', 'premium']);
const PLAN_PRO_PLUS = new Set(['pro', 'enterprise']);
const PLAN_ENTERPRISE = new Set(['enterprise']);

async function applyPlanGateFilters() {
    const filterPanel = document.getElementById('ks-filter-panel') || document.getElementById('ks-filtros');
    if (!filterPanel) return;

    const api = window.KS_AUTH;
    let plan = 'starter';
    try {
        if (api && typeof api.me === 'function') {
            const me = await api.me();
            plan = (me?.plan || 'starter').toLowerCase();
            window._ksRole = (me?.role || '').toLowerCase();
            window._ksIsSuperuser = !!(me?.is_superuser);
            if (me?.country) {
                const _COUNTRY_CURR = { uk:'uk', pl:'pl', se:'se', tr:'tr' };
                window._ksUserCurrKey = _COUNTRY_CURR[me.country.toLowerCase()] || 'default';
            }
        }
    } catch {}

    window._ksPlan = plan;

    const isEssentialPlus = PLAN_ESSENTIAL_PLUS.has(plan) || plan === 'admin';
    const isProPlus = PLAN_PRO_PLUS.has(plan) || plan === 'admin';
    const isEnterprise = PLAN_ENTERPRISE.has(plan) || plan === 'admin';

    // Feature sections (unlocked) — shown for required plan+
    document.querySelectorAll('[data-plan-gate="pro"]:not(.ks-plan-locked)').forEach(el => {
        el.style.display = isProPlus ? '' : 'none';
    });
    document.querySelectorAll('[data-plan-gate="essential"]:not(.ks-plan-locked)').forEach(el => {
        el.style.display = isEssentialPlus ? '' : 'none';
    });
    document.querySelectorAll('[data-plan-gate="enterprise"]:not(.ks-plan-locked)').forEach(el => {
        el.style.display = isEnterprise ? '' : 'none';
    });
    document.querySelectorAll('[data-plan-gate="not-enterprise"]:not(.ks-plan-locked)').forEach(el => {
        el.style.display = (!isEnterprise) ? '' : 'none';
    });

    // Locked messages — inverted: shown when user LACKS the required plan
    document.querySelectorAll('.ks-plan-locked[data-plan-gate="pro"]').forEach(el => {
        el.style.display = isProPlus ? 'none' : '';
    });
    document.querySelectorAll('.ks-plan-locked[data-plan-gate="essential"]').forEach(el => {
        el.style.display = isEssentialPlus ? 'none' : '';
    });
    document.querySelectorAll('.ks-plan-locked[data-plan-gate="enterprise"]').forEach(el => {
        el.style.display = isEnterprise ? 'none' : '';
    });
    document.querySelectorAll('.ks-plan-locked[data-plan-gate="not-enterprise"]').forEach(el => {
        el.style.display = (!isEnterprise) ? 'none' : '';
    });

    // If starter: show upgrade CTA, hide filter panel content
    const cta = document.getElementById('ks-filter-upgrade-cta');
    const filterContent = document.getElementById('ks-filter-content');
    if (cta) cta.style.display = isEssentialPlus ? 'none' : '';
    if (filterContent) filterContent.style.display = isEssentialPlus ? '' : 'none';

    // Catalog upload: show "Analizar" button for Pro+
    const analyzeWrap = document.getElementById('ks-catalog-analyze-wrap');
    if (analyzeWrap) analyzeWrap.style.display = isProPlus ? '' : 'none';

    // Re-sync provider dropdown now that plan is known (FBA/FBM pages)
    const prods = Array.isArray(window.__ks_lista_productos) ? window.__ks_lista_productos : [];
    if (prods.length > 0) syncProveedorOptions(prods);

    // Notify products.js (buscador) that plan is ready
    if (typeof window.__ks_on_plan_loaded === 'function') {
        window.__ks_on_plan_loaded(plan);
    }
}

function initCatalogUpload() {
    const btn = document.getElementById('ks-catalog-btn');
    if (!btn) return;
    btn.addEventListener('click', () => {
        const fileInput = document.getElementById('ks-catalog-file');
        const statusEl = document.getElementById('ks-catalog-status');
        const tableEl = document.getElementById('ks-catalog-table');
        if (!fileInput?.files?.length) {
            if (statusEl) { statusEl.textContent = 'Selecciona un archivo CSV primero.'; statusEl.style.display = ''; }
            return;
        }
        const file = fileInput.files[0];
        const reader = new FileReader();
        reader.onload = (e) => {
            const text = e.target.result;
            const rows = text.split('\n').filter(r => r.trim());
            if (!rows.length) {
                if (statusEl) { statusEl.textContent = 'El archivo está vacío.'; statusEl.style.display = ''; }
                return;
            }
            const sep = rows[0].includes(';') ? ';' : ',';
            const parsed = rows.map(r => r.split(sep).map(c => c.trim().replace(/^"|"$/g, '')));
            const headers = parsed[0];
            const data = parsed.slice(1).filter(r => r.some(c => c));

            const isProPlus = PLAN_PRO_PLUS.has((window._ksPlan || 'starter').toLowerCase()) || (window._ksPlan || '').toLowerCase() === 'admin';
            let html = '<div style="overflow-x:auto"><table class="ks-table" style="font-size:0.82em;min-width:400px">';
            html += '<thead><tr>' + headers.map(h => `<th>${h}</th>`).join('') + '</tr></thead>';
            html += '<tbody>' + data.slice(0, 200).map(r => '<tr>' + headers.map((_, i) => `<td>${r[i] ?? ''}</td>`).join('') + '</tr>').join('') + '</tbody>';
            html += '</table></div>';
            if (isProPlus) {
                html += `<div id="ks-catalog-analyze-wrap" style="margin-top:10px;">
                    <button class="btn btn-success" id="ks-catalog-analyze">Analizar rentabilidad</button>
                </div>`;
            }
            if (tableEl) tableEl.innerHTML = html;
            if (statusEl) { statusEl.textContent = `${data.length} filas cargadas${data.length > 200 ? ' (mostrando primeras 200)' : ''}.`; statusEl.style.display = ''; }

            document.getElementById('ks-catalog-analyze')?.addEventListener('click', () => {
                if (statusEl) statusEl.textContent = 'Analizando rentabilidad contra precios Amazon en memoria…';
            });
        };
        reader.onerror = () => {
            if (statusEl) { statusEl.textContent = 'Error al leer el archivo.'; statusEl.style.display = ''; }
        };
        reader.readAsText(file, 'UTF-8');
    });
}

document.addEventListener('DOMContentLoaded', () => {
    document.getElementById('ks-btn-recargar')?.addEventListener('click', loadLista);
    applyPlanGateFilters().catch(() => {});
    initCatalogUpload();

    // Eventos de filtro
    const els = getFiltroEls();
    const onChange = () => renderConFiltros();
    els.q?.addEventListener('input', onChange);
    els.asin?.addEventListener('input', onChange);
    els.prov?.addEventListener('change', onChange);
    els.profitMin?.addEventListener('input', onChange);
    els.profitMax?.addEventListener('input', onChange);
    els.roiMin?.addEventListener('input', onChange);
    els.roiMax?.addEventListener('input', onChange);
    els.priceMin?.addEventListener('input', onChange);
    els.priceMax?.addEventListener('input', onChange);
    els.provPriceMin?.addEventListener('input', onChange);
    els.provPriceMax?.addEventListener('input', onChange);
    els.ventasMin?.addEventListener('input', onChange);
    els.ventasMax?.addEventListener('input', onChange);
    els.clear?.addEventListener('click', () => {
        if (els.q) els.q.value = '';
        if (els.asin) els.asin.value = '';
        if (els.prov) els.prov.value = '';
        if (els.profitMin) els.profitMin.value = '';
        if (els.profitMax) els.profitMax.value = '';
        if (els.roiMin) els.roiMin.value = '';
        if (els.roiMax) els.roiMax.value = '';
        if (els.priceMin) els.priceMin.value = '';
        if (els.priceMax) els.priceMax.value = '';
        if (els.provPriceMin) els.provPriceMin.value = '';
        if (els.provPriceMax) els.provPriceMax.value = '';
        if (els.ventasMin) els.ventasMin.value = '';
        if (els.ventasMax) els.ventasMax.value = '';
        renderConFiltros();
    });

    // Guardar ventas reales al cambiar el input (debounce 600ms)
    let _ventasDebounce = null;
    document.addEventListener('input', (ev) => {
        if (!ev.target?.classList?.contains('ks-ventas-input')) return;
        const inp = ev.target;
        const id = inp.dataset.ventasId;
        const mkt = inp.dataset.ventasMkt;
        const val = inp.value.trim();
        clearTimeout(_ventasDebounce);
        _ventasDebounce = setTimeout(async () => {
            const ventas = val === '' ? null : Math.max(0, parseInt(val, 10) || 0);
            try {
                const res = await authFetch(`${BACKEND_URL}/listas/${destino}/${encodeURIComponent(id)}/ventas-reales`, {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ mercado: mkt, ventas }),
                });
                if (!res.ok) {
                    const err = await res.json().catch(() => ({}));
                    ksToast(`Error guardando ventas: ${err.detail || res.status}`, 'error');
                    return;
                }
                // Actualizar cache local
                const arr = Array.isArray(window.__ks_lista_productos) ? window.__ks_lista_productos : [];
                const item = arr.find(it => String(it?.id) === String(id));
                if (item) {
                    if (!item.ventas_reales_por_mercado) item.ventas_reales_por_mercado = {};
                    item.ventas_reales_por_mercado[mkt] = ventas;
                }
            } catch (e) {
                ksToast(`Error guardando ventas: ${e.message}`, 'error');
            }
        }, 600);
    });

    document.addEventListener('change', async (ev) => {
        if (ev.target && ev.target.classList.contains('ks-revision-diaria')) {
            const cb = ev.target;
            const id = cb.getAttribute('data-id');
            const isChecked = cb.checked;
            cb.disabled = true;
            try {
                const res = await authFetch(`${BACKEND_URL}/listas/${destino}/${encodeURIComponent(id)}/revision-diaria`, {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ en_revision_diaria: isChecked })
                });
                const data = await res.json();
                if (!res.ok) {
                    cb.checked = !isChecked; // revert
                    throw new Error(data.detail || `HTTP ${res.status}`);
                }
                // Actualizar cache local
                const arr = Array.isArray(window.__ks_lista_productos) ? window.__ks_lista_productos : [];
                const item = arr.find(it => String(it?.id) === String(id));
                if (item) item.en_revision_diaria = isChecked;
            } catch (e) {
                alert(e.message);
            } finally {
                cb.disabled = false;
            }
        }
    });

    document.addEventListener('click', (ev) => {
        // Menú tres puntitos
        const btnMore = ev.target?.closest?.('[data-more]');
        if (btnMore) {
            const id = btnMore.getAttribute('data-more');
            const dropdown = document.getElementById('ks-more-' + id);
            if (dropdown) {
                const isOpen = dropdown.classList.contains('open');
                // Cerrar todos los dropdowns abiertos
                document.querySelectorAll('.ks-more-dropdown.open').forEach(d => d.classList.remove('open'));
                if (!isOpen) dropdown.classList.add('open');
            }
            ev.stopPropagation();
            return;
        }
        // Cerrar dropdown al hacer click fuera
        if (!ev.target?.closest?.('.ks-more-menu-wrap')) {
            document.querySelectorAll('.ks-more-dropdown.open').forEach(d => d.classList.remove('open'));
        }

        // Mover entre FBA/FBM
        const btnMove = ev.target?.closest?.('[data-move]');
        if (btnMove) {
            document.querySelectorAll('.ks-more-dropdown.open').forEach(d => d.classList.remove('open'));
            const to = btnMove.getAttribute('data-move');
            const id = btnMove.getAttribute('data-id');
            if (to && id) moverItem(id, to, btnMove);
            return;
        }

        // Eliminar
        const btnDel = ev.target?.closest?.('[data-del]');
        if (btnDel) {
            document.querySelectorAll('.ks-more-dropdown.open').forEach(d => d.classList.remove('open'));
            const id = btnDel.getAttribute('data-del');
            if (id) eliminarItem(id);
            return;
        }
        // Verificar
        const btnVer = ev.target?.closest?.('[data-verificar]');
        if (btnVer) {
            const id = btnVer.getAttribute('data-verificar');
            if (id) verificarItem(id, btnVer);
            return;
        }

        // Editar precios de venta
        const btnEditPrecios = ev.target?.closest?.('[data-edit-precios]');
        if (btnEditPrecios) {
            const id = btnEditPrecios.getAttribute('data-edit-precios');
            if (id) {
                let datos = { precio_subida: null, precio_min: null, precio_max: null, marketplaces: [], precios_por_mercado: {} };
                try {
                    const raw = btnEditPrecios.dataset.preciosJson;
                    if (raw) datos = JSON.parse(decodeURIComponent(raw));
                } catch (_) {}
                editarPreciosItem(id, datos);
            }
            return;
        }

        // Guardar/Quitar
        const btnSave = ev.target?.closest?.('[data-save]');
        if (btnSave) {
            document.querySelectorAll('.ks-more-dropdown.open').forEach(d => d.classList.remove('open'));
            const id = btnSave.getAttribute('data-save');
            if (!id) return;

            const api = window.KS_GUARDADOS;
            if (!api) return;

            const arr = Array.isArray(window.__ks_lista_productos) ? window.__ks_lista_productos : [];
            const item = arr.find(it => String(it?.id) === String(id));

            const res = api.toggle(item || { id: Number.isFinite(Number(id)) ? Number(id) : id });
            if (res.ok) {
                btnSave.textContent = res.saved ? 'Guardado' : 'Guardar';
            }
            return;
        }
    });

    loadLista();
    setInterval(loadLista, 60000);
});
