// guardados.js - Vista tipo tabla para Guardados (localStorage)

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

const PLAN_ESSENTIAL_PLUS = new Set(['essential', 'pro', 'enterprise', 'premium']);
const PLAN_PRO_PLUS = new Set(['pro', 'enterprise']);

function authFetch(url, opts = {}) {
    const token = window.KS_AUTH?.getToken?.() || '';
    const authHeader = token ? { 'Authorization': 'Bearer ' + token } : {};
    return fetch(url, { ...opts, headers: { ...authHeader, ...(opts.headers || {}) } });
}

function normalizeStr(v) { return String(v ?? '').trim().toLowerCase(); }

function parseNum(v) {
    if (v == null) return NaN;
    const s = String(v).trim().replace(',', '.');
    if (!s) return NaN;
    const n = Number(s);
    return Number.isFinite(n) ? n : NaN;
}

function safeText(v) { return String(v ?? '').replace(/[<>]/g, ''); }

function getAsinFromUrl(url) {
    if (!url) return '-';
    const m = String(url).match(/\b([A-Z0-9]{10})\b/);
    return m ? m[1] : '-';
}

const _KS_RATES_L = { uk: 1/1.17, pl: 1/0.233, se: 1/0.088, tr: 1/0.027 };
const _KS_SYM_L   = { uk:'£', pl:'zł', se:'kr', tr:'₺', default:'€' };
const _KS_DEC_L   = { se:0, tr:0 };
function fmtEUR(v) {
    const k = window._ksUserCurrKey || 'default';
    const rate = _KS_RATES_L[k];
    const val  = rate ? (Number(v) || 0) / rate : (Number(v) || 0);
    const sym  = _KS_SYM_L[k] || '€';
    const dec  = _KS_DEC_L[k] ?? 2;
    return `${sym}${val.toFixed(dec)}`;
}

function fmtPct(v) {
    const n = Number(v);
    if (!Number.isFinite(n)) return '-';
    return `${n.toFixed(1)}%`;
}

function getProfitForItem(p) {
    const fba = Number(p?.beneficio_fba);
    const fbm = Number(p?.beneficio_fbm);
    const a = Number.isFinite(fba) ? fba : NaN;
    const b = Number.isFinite(fbm) ? fbm : NaN;
    if (Number.isFinite(a) && Number.isFinite(b)) return Math.max(a, b);
    if (Number.isFinite(a)) return a;
    if (Number.isFinite(b)) return b;
    return NaN;
}

function getPrecioAmazon(p) {
    const v = Number(p?.precio_amazon);
    return Number.isFinite(v) ? v : NaN;
}

function getPrecioProveedor(p) {
    const v = Number(p?.precio_proveedor);
    return Number.isFinite(v) ? v : NaN;
}

function getRoiForItem(p) {
    const fba = Number(p?.beneficio_fba);
    const fbm = Number(p?.beneficio_fbm);
    const coste = getPrecioProveedor(p);
    if (!Number.isFinite(coste) || coste <= 0) return NaN;
    const a = Number.isFinite(fba) ? (fba / coste) * 100 : NaN;
    const b = Number.isFinite(fbm) ? (fbm / coste) * 100 : NaN;
    if (Number.isFinite(a) && Number.isFinite(b)) return Math.max(a, b);
    if (Number.isFinite(a)) return a;
    if (Number.isFinite(b)) return b;
    return NaN;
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

function getFiltroEls() {
    return {
        q: document.getElementById('ks-filter-q'),
        asin: document.getElementById('ks-filter-asin'),
        prov: document.getElementById('ks-buscador-prov'),
        profitMin: document.getElementById('ks-filter-profit-min'),
        profitMax: document.getElementById('ks-filter-profit-max'),
        roiMin: document.getElementById('ks-filter-roi-min'),
        roiMax: document.getElementById('ks-filter-roi-max'),
        priceMin: document.getElementById('ks-filter-price-min'),
        priceMax: document.getElementById('ks-filter-price-max'),
        provPriceMin: document.getElementById('ks-filter-provprice-min'),
        provPriceMax: document.getElementById('ks-filter-provprice-max'),
        clear: document.getElementById('ks-filter-clear'),
    };
}

function applyFiltros(items) {
    const els = getFiltroEls();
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

    return (items || []).filter((p) => {
        if (q) {
            const nombre = normalizeStr(p?.nombre);
            const asin = normalizeStr(getAsinFromUrl(p?.url_amazon));
            const prov = normalizeStr(p?.proveedor);
            if (!(nombre.includes(q) || asin.includes(q) || prov.includes(q))) return false;
        }
        if (asinQ) {
            if (!normalizeStr(getAsinFromUrl(p?.url_amazon)).includes(asinQ)) return false;
        }
        if (provQ && String(p?.proveedor || '') !== provQ) return false;

        const profit = getProfitForItem(p);
        if (Number.isFinite(profitMin) && (!Number.isFinite(profit) || profit < profitMin)) return false;
        if (Number.isFinite(profitMax) && (!Number.isFinite(profit) || profit > profitMax)) return false;

        const roi = getRoiForItem(p);
        if (Number.isFinite(roiMin) && (!Number.isFinite(roi) || roi < roiMin)) return false;
        if (Number.isFinite(roiMax) && (!Number.isFinite(roi) || roi > roiMax)) return false;

        const precio = getPrecioAmazon(p);
        if (Number.isFinite(priceMin) && (!Number.isFinite(precio) || precio < priceMin)) return false;
        if (Number.isFinite(priceMax) && (!Number.isFinite(precio) || precio > priceMax)) return false;

        const precioProv = getPrecioProveedor(p);
        if (Number.isFinite(provPriceMin) && (!Number.isFinite(precioProv) || precioProv < provPriceMin)) return false;
        if (Number.isFinite(provPriceMax) && (!Number.isFinite(precioProv) || precioProv > provPriceMax)) return false;

        return true;
    });
}

function syncProveedorOptions(items) {
    const sel = getFiltroEls().prov;
    if (!sel) return;
    const current = String(sel.value || '');
    const providers = Array.from(
        new Set((items || []).map(p => String(p?.proveedor || '').trim()).filter(Boolean))
    ).sort((a, b) => a.localeCompare(b, 'es'));
    sel.innerHTML = ['<option value="">– Proveedor –</option>', ...providers.map(p => `<option value="${safeText(p)}">${safeText(p)}</option>`)].join('');
    if (current && providers.includes(current)) sel.value = current;
}

function getActiveMkts(p) {
    return Array.isArray(p?.marketplaces) && p.marketplaces.length > 0
        ? KS_MKT_INFO.filter(m => p.marketplaces.includes(m.key))
        : [KS_MKT_INFO.find(m => m.key === 'amazon.es') || KS_MKT_INFO[0]];
}

function renderMktTr(p, mkt, isFirst, rowspan) {
    const preciosPorMercado = p?.precios_por_mercado || {};
    const mktPrecio = preciosPorMercado[mkt.key];
    const precioAmazonMkt = mktPrecio?.amazon ?? (Number(p?.precio_amazon) || null);
    const amazonStr = precioAmazonMkt != null ? fmtEUR(precioAmazonMkt) : '-';

    const coste = Number(p?.precio_proveedor) || 0;
    const bFba = Number(p?.beneficio_fba);
    const bFbm = Number(p?.beneficio_fbm);
    const bestProfit = (Number.isFinite(bFba) && Number.isFinite(bFbm))
        ? Math.max(bFba, bFbm)
        : (Number.isFinite(bFba) ? bFba : (Number.isFinite(bFbm) ? bFbm : NaN));
    const bestRoi = (coste > 0 && Number.isFinite(bestProfit)) ? (bestProfit / coste) * 100 : NaN;

    const profitCls = Number.isFinite(bestProfit) ? (bestProfit >= 0 ? 'positivo' : 'negativo') : 'ks-muted';
    const roiCls    = Number.isFinite(bestRoi)    ? (bestRoi >= 0    ? 'positivo' : 'negativo') : 'ks-muted';
    const profitStr = Number.isFinite(bestProfit) ? fmtEUR(bestProfit) : '-';
    const roiStr    = Number.isFinite(bestRoi)    ? fmtPct(bestRoi)   : '-';

    const rs = rowspan > 1 ? ` rowspan="${rowspan}"` : '';
    const asinTxt = getAsinFromUrl(p.url_amazon);
    const imgAz   = p.imagen           ? `<img src="${p.imagen}" alt="" class="ks-thumb" />` : '';
    const imgProv = p.imagen_proveedor ? `<img src="${p.imagen_proveedor}" alt="" class="ks-thumb" />` : '';
    const imgs    = (imgAz || imgProv)  ? `<div class="ks-thumbs">${imgAz}${imgProv}</div>` : '';
    const provAvail    = p.proveedor_available !== false;
    const precioProvStr = provAvail
        ? (p.precio_proveedor != null ? fmtEUR(p.precio_proveedor) : '-')
        : '<span class="no-disponible">No disp.</span>';

    const firstCells = isFirst ? `
            <td${rs} class="ks-td-producto">
                <div class="ks-prod">
                    ${imgs}
                    <div class="ks-prod-meta">
                        <div class="ks-prod-name">${safeText(p.nombre || '-')}</div>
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
                    <a class="btn btn-nav ks-btn-view" href="comparacion.html?id=${encodeURIComponent(p.id)}&from=guardados">Ver</a>
                    <div class="ks-more-menu-wrap">
                        <button class="ks-more-btn ks-btn-more" type="button" data-more="${p.id}" title="Más opciones">⋮</button>
                        <div class="ks-more-dropdown" id="ks-more-${p.id}">
                            <button class="ks-more-dropdown-item ks-btn-move" type="button" data-move="fba" data-id="${String(p.id)}">Mover a FBA</button>
                            <button class="ks-more-dropdown-item ks-btn-move" type="button" data-move="fbm" data-id="${String(p.id)}">Mover a FBM</button>
                            <hr class="ks-more-dropdown-sep">
                            <button class="ks-more-dropdown-item item-danger ks-btn-del" type="button" data-del="${p.id}">Eliminar</button>
                        </div>
                    </div>
                </div>
            </td>` : '';

    const trClass = isFirst ? 'ks-tr-first' : 'ks-tr-mkt';

    return `
        <tr class="${trClass}" data-id="${p.id}" data-mkt="${mkt.key}">
            ${firstCells}
            <td class="ks-td-mkt">
                <div class="ks-mkt-label">
                    <span class="ks-mkt-row-flag${(!Number.isFinite(bestProfit) || bestProfit <= 0) ? ' ks-mkt-row-flag--no-profit' : ''}">${mkt.flag}</span>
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
            ${firstAcciones}
        </tr>
    `;
}

function renderRow(p) {
    const mkts = getActiveMkts(p);
    return mkts.map((mkt, i) => renderMktTr(p, mkt, i === 0, mkts.length)).join('');
}

function renderTabla(items, totalAll) {
    const tbody = document.getElementById('ks-tbody');
    const totalEl = document.getElementById('ks-total');
    const countEl = document.getElementById('ks-count');
    const empty = document.getElementById('ks-empty');

    if (!tbody || !totalEl) return;

    const shown = Array.isArray(items) ? items.length : 0;
    const all = Number(totalAll) || shown;
    totalEl.textContent = (all === shown) ? `${shown} guardado(s)` : `${shown} de ${all}`;
    if (countEl) countEl.textContent = String(shown);

    if (all === 0) {
        tbody.innerHTML = `<tr><td colspan="8" class="ks-muted">Sin guardados</td></tr>`;
        if (empty) empty.style.display = 'block';
        return;
    }
    if (empty) empty.style.display = 'none';
    if (shown === 0) {
        tbody.innerHTML = `<tr><td colspan="8" class="ks-muted">Sin resultados</td></tr>`;
        return;
    }
    tbody.innerHTML = items.map(renderRow).join('');
}

function renderLista() {
    const itemsAll = window.KS_GUARDADOS?.list?.() || [];
    syncProveedorOptions(itemsAll);
    const items = applyFiltros(itemsAll);
    renderTabla(items, itemsAll.length);
}

function confirmEliminar() {
    return new Promise((resolve) => {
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
            </div>`;
        function cleanup(v) {
            document.removeEventListener('keydown', onKey);
            overlay.remove();
            document.body.classList.remove('ks-locked');
            resolve(v);
        }
        function onKey(e) { if (e.key === 'Escape') cleanup(false); }
        overlay.addEventListener('click', (ev) => {
            if (ev.target?.closest?.('[data-ks-confirm="yes"]')) return cleanup(true);
            if (ev.target?.closest?.('[data-ks-confirm="no"]') || ev.target === overlay) return cleanup(false);
        });
        document.addEventListener('keydown', onKey);
        document.body.classList.add('ks-locked');
        document.body.appendChild(overlay);
    });
}

async function tryDeleteFromLista(dest, id) {
    try {
        const res = await authFetch(`${BACKEND_URL}/listas/${encodeURIComponent(dest)}/${encodeURIComponent(id)}`, { method: 'DELETE' });
        return res.ok || res.status === 404;
    } catch { return false; }
}

async function moverALista(id, destino, btnEl) {
    if (btnEl) { btnEl.disabled = true; btnEl.textContent = 'Moviendo…'; }
    try {
        const items = window.KS_GUARDADOS?.list?.() || [];
        const item = items.find(it => String(it?.id) === String(id));
        let precioTienda = Number(item?.precio_amazon);
        if (!Number.isFinite(precioTienda) || precioTienda <= 0) {
            const res = await authFetch(`${BACKEND_URL}/comparaciones/${encodeURIComponent(id)}`);
            if (!res.ok) throw new Error(`No se pudo obtener el precio (HTTP ${res.status})`);
            const data = await res.json();
            precioTienda = Number(data?.precio_amazon);
            if (!Number.isFinite(precioTienda) || precioTienda <= 0) throw new Error('Precio Amazon inválido');
        }
        const metodo = destino === 'fba' ? 'fba' : 'dropshipping';
        const url = `${BACKEND_URL}/productos-rentables/agregar/${encodeURIComponent(id)}/${metodo}?precio_tienda=${encodeURIComponent(precioTienda)}`;
        const res = await authFetch(url, { method: 'POST' });
        if (!res.ok) throw new Error(`No se pudo mover (HTTP ${res.status})`);
        window.location.href = destino === 'fba' ? 'fba.html' : 'fbm.html';
    } catch (e) {
        ksToast(`Error: ${e.message}`, 'error');
        if (btnEl) { btnEl.disabled = false; btnEl.textContent = btnEl.dataset._oldText || btnEl.textContent; }
    }
}

async function verificarGuardado(compId, btnEl) {
    if (ksYaVerificadoHoy(compId)) {
        ksToast('Este producto ya fue analizado hoy.', 'info');
        return;
    }
    btnEl.disabled = true;
    btnEl.textContent = 'Analizando…';
    try {
        const res = await authFetch(`${BACKEND_URL}/comparaciones/${encodeURIComponent(compId)}/comprobar-precios`, { method: 'POST' });
        if (!res.ok) {
            let errMsg = `HTTP ${res.status}`;
            try { const d = await res.json(); if (d.detail) errMsg = d.detail; } catch {}
            throw new Error(errMsg);
        }
        const data = await res.json();

        window.KS_GUARDADOS?.update?.(compId, {
            precio_amazon: data?.comparacion?.precio_amazon ?? null,
            precio_proveedor: data?.comparacion?.precio_proveedor ?? null,
            amazon_available: data?.amazon?.available,
            proveedor_available: data?.proveedor?.available,
        });

        const parts = [];
        if (data?.amazon) {
            if (!data.amazon.available) parts.push('Amazon: No disponible');
            else if (data.amazon.changed) parts.push(`Amazon: ${data.amazon.old?.toFixed(2)}€ → ${data.amazon.new?.toFixed(2)}€`);
            else if (data.amazon.new != null) parts.push(`Amazon: sin cambios (${data.amazon.new?.toFixed(2)}€)`);
        }
        if (data?.proveedor) {
            if (!data.proveedor.available) parts.push('Proveedor: No disponible');
            else if (data.proveedor.changed) parts.push(`Prov: ${data.proveedor.old?.toFixed(2)}€ → ${data.proveedor.new?.toFixed(2)}€`);
            else if (data.proveedor.new != null) parts.push(`Prov: sin cambios (${data.proveedor.new?.toFixed(2)}€)`);
        }
        ksMarcarVerificado(compId);
        ksToast(parts.join(' · ') || 'Verificación completada', 'info');
        renderLista();
    } catch (e) {
        ksToast(`Error verificando: ${e.message}`, 'error');
    } finally {
        btnEl.disabled = false;
        btnEl.textContent = 'Analizar';
    }
}

async function applyPlanGateFilters() {
    const filterPanel = document.getElementById('ks-filter-panel');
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
                const _CC = { uk:'uk', pl:'pl', se:'se', tr:'tr' };
                window._ksUserCurrKey = _CC[me.country.toLowerCase()] || 'default';
            }
        }
    } catch {}
    window._ksPlan = plan;
    const isEssentialPlus = PLAN_ESSENTIAL_PLUS.has(plan) || plan === 'admin';
    const isProPlus = PLAN_PRO_PLUS.has(plan) || plan === 'admin';

    document.querySelectorAll('[data-plan-gate="pro"]:not(.ks-plan-locked)').forEach(el => {
        el.style.display = isProPlus ? '' : 'none';
    });

    const cta = document.getElementById('ks-filter-upgrade-cta');
    const filterContent = document.getElementById('ks-filter-content');
    if (cta) cta.style.display = isEssentialPlus ? 'none' : '';
    if (filterContent) filterContent.style.display = isEssentialPlus ? '' : 'none';
}

document.addEventListener('DOMContentLoaded', () => {
    applyPlanGateFilters().catch(() => {});

    const els = getFiltroEls();
    const onChange = () => renderLista();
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
    els.clear?.addEventListener('click', () => {
        ['q','asin','profitMin','profitMax','roiMin','roiMax','priceMin','priceMax','provPriceMin','provPriceMax'].forEach(k => {
            if (els[k]) els[k].value = '';
        });
        if (els.prov) els.prov.value = '';
        renderLista();
    });

    document.addEventListener('click', (ev) => {
        // Menú tres puntitos
        const btnMore = ev.target?.closest?.('[data-more]');
        if (btnMore) {
            const id = btnMore.getAttribute('data-more');
            const dropdown = document.getElementById('ks-more-' + id);
            if (dropdown) {
                const isOpen = dropdown.classList.contains('open');
                document.querySelectorAll('.ks-more-dropdown.open').forEach(d => {
                    d.classList.remove('open');
                    d.style.position = '';
                    d.style.top = '';
                    d.style.right = '';
                    d.style.left = '';
                    d.style.zIndex = '';
                });
                if (!isOpen) {
                    const rect = btnMore.getBoundingClientRect();
                    dropdown.style.position = 'fixed';
                    dropdown.style.top = (rect.bottom + 4) + 'px';
                    dropdown.style.left = 'auto';
                    dropdown.style.right = (window.innerWidth - rect.right) + 'px';
                    dropdown.style.zIndex = '9999';
                    dropdown.classList.add('open');
                }
            }
            ev.stopPropagation();
            return;
        }
        if (!ev.target?.closest?.('.ks-more-menu-wrap')) {
            document.querySelectorAll('.ks-more-dropdown.open').forEach(d => {
                d.classList.remove('open');
                d.style.position = '';
                d.style.top = '';
                d.style.right = '';
                d.style.left = '';
                d.style.zIndex = '';
            });
        }

        // Mover a FBA / FBM
        const btnMove = ev.target?.closest?.('[data-move]');
        if (btnMove) {
            document.querySelectorAll('.ks-more-dropdown.open').forEach(d => { d.classList.remove('open'); d.style.position=''; d.style.top=''; d.style.right=''; d.style.left=''; d.style.zIndex=''; });
            const destino = btnMove.getAttribute('data-move');
            const id = btnMove.getAttribute('data-id');
            if (destino && id) {
                btnMove.dataset._oldText = btnMove.textContent;
                moverALista(id, destino, btnMove);
            }
            return;
        }

        // Verificar
        const btnVer = ev.target?.closest?.('[data-verificar]');
        if (btnVer) {
            const id = btnVer.getAttribute('data-verificar');
            if (id) verificarGuardado(id, btnVer);
            return;
        }

        // Eliminar
        const btnDel = ev.target?.closest?.('[data-del]');
        if (!btnDel) return;
        document.querySelectorAll('.ks-more-dropdown.open').forEach(d => { d.classList.remove('open'); d.style.position=''; d.style.top=''; d.style.right=''; d.style.left=''; d.style.zIndex=''; });
        const id = btnDel.getAttribute('data-del');
        if (!id) return;

        const totalAll = (window.KS_GUARDADOS?.list?.() || []).length;
        const maybeConfirm = totalAll === 1 ? confirmEliminar() : Promise.resolve(true);
        maybeConfirm.then(async (ok) => {
            if (!ok) return;
            await tryDeleteFromLista('fba', id);
            await tryDeleteFromLista('fbm', id);
            window.KS_GUARDADOS?.remove?.(id);
            renderLista();
        });
    });

    renderLista();
});
