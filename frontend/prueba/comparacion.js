// comparacion.js - Vista individual tipo index para una comparación

if (typeof BACKEND_URL === 'undefined') {
    window.BACKEND_URL = '/api';
}

// Overrides locales de precio (mismo comportamiento que el Buscador)
let ksCurrentProducto = null;
let sellerAccountName = null;
let userAmazonExtraCommission = false;
let ksCurrentHistorial = [];
let ksCurrentBsrHistorial = [];
let preciosProveedorActualizados = {};
let preciosAmazonActualizados = {};
let ksChartMiniInstance = null;
let ksChartFullInstance = null;
let ksCurrentTab = 'curva'; // 'curva' | 'historial'
let ksOverrideDebounce = null;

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

function qs(name) {
    return new URLSearchParams(window.location.search).get(name);
}

const _KS_RATES_C  = { uk: 1/1.17, pl: 1/0.233, se: 1/0.088, tr: 1/0.027 };
const _KS_MKT_KEY_C = { 'amazon.co.uk':'uk', 'amazon.pl':'pl', 'amazon.se':'se', 'amazon.com.tr':'tr' };
const _KS_SYM_C    = { uk:'£', pl:'zł', se:'kr', tr:'₺', default:'€' };
const _KS_DEC_C    = { se:0, tr:0 };
function fmtEUR(v) {
    const k = window._ksUserCurrKey || 'default';
    const rate = _KS_RATES_C[k];
    const val  = rate ? (Number(v) || 0) * rate : (Number(v) || 0);
    const sym  = _KS_SYM_C[k] || '€';
    const dec  = _KS_DEC_C[k] ?? 2;
    return `${sym}${val.toFixed(dec)}`;
}
function fmtMarketPriceC(precio, marketKey) {
    const srcKey = _KS_MKT_KEY_C[marketKey];
    const srcRate = srcKey ? _KS_RATES_C[srcKey] : null;
    const eur = srcRate ? (Number(precio) || 0) / srcRate : (Number(precio) || 0);
    return fmtEUR(eur);
}

function isAvailableFlag(v) {
    return v !== false;
}

function hasNumericOverride(map, id) {
    const v = map?.[id];
    return typeof v === 'number' && !Number.isNaN(v) && v > 0;
}

function getPrecioProveedorActual(producto) {
    if (!producto?.id) return 0;
    if (!isAvailableFlag(producto.proveedor_available)) return 0;
    if (hasNumericOverride(preciosProveedorActualizados, producto.id)) return Number(preciosProveedorActualizados[producto.id]) || 0;
    return Number(producto.precio_proveedor) || 0;
}

function getPrecioAmazonActual(producto) {
    if (!producto?.id) return 0;
    if (!isAvailableFlag(producto.amazon_available)) return 0;
    if (hasNumericOverride(preciosAmazonActualizados, producto.id)) return Number(preciosAmazonActualizados[producto.id]) || 0;
    return Number(producto.precio_amazon) || 0;
}

function getPrevHistEntry() {
    const hist = ksCurrentHistorial;
    return (Array.isArray(hist) && hist.length >= 2) ? hist[1] : null;
}

function renderPriceDisplays(producto) {
    if (!producto) return;

    const prevEntry = getPrevHistEntry();
    const amazonAvail = isAvailableFlag(producto.amazon_available);
    const provAvail = isAvailableFlag(producto.proveedor_available);

    const precioProvEl = document.getElementById('precio-proveedor-display');
    if (precioProvEl) {
        if (!provAvail) {
            precioProvEl.innerHTML = '<span style="color:#d32f2f;font-weight:bold">No disponible</span>';
        } else {
            const base = Number(producto.precio_proveedor) || 0;
            const cur = getPrecioProveedorActual(producto);
            let html = fmtEUR(cur);

            if (hasNumericOverride(preciosProveedorActualizados, producto.id) && base > 0 && Math.abs(cur - base) >= 0.01) {
                html += ` <span class="precio-anterior">${fmtEUR(base)}</span>`;
            } else if (prevEntry && prevEntry.precio_proveedor != null && prevEntry.proveedor_disponible !== false) {
                const prevPrice = Number(prevEntry.precio_proveedor) || 0;
                if (base > 0 && Math.abs(prevPrice - base) >= 0.01) {
                    html += ` <span class="precio-anterior">${fmtEUR(prevPrice)}</span>`;
                }
            }

            precioProvEl.innerHTML = html;
        }
    }

    const precioAzEl = document.getElementById('precio-amazon-display');
    if (precioAzEl) {
        if (!amazonAvail) {
            precioAzEl.innerHTML = '<span style="color:#d32f2f;font-weight:bold">No disponible</span>';
        } else {
            const base = Number(producto.precio_amazon) || 0;
            const cur = getPrecioAmazonActual(producto);
            let html = fmtEUR(cur);

            if (hasNumericOverride(preciosAmazonActualizados, producto.id) && base > 0 && Math.abs(cur - base) >= 0.01) {
                html += ` <span class="precio-anterior">${fmtEUR(base)}</span>`;
            } else if (prevEntry && prevEntry.precio_amazon != null && prevEntry.amazon_disponible !== false) {
                const prevPrice = Number(prevEntry.precio_amazon) || 0;
                if (base > 0 && Math.abs(prevPrice - base) >= 0.01) {
                    html += ` <span class="precio-anterior">${fmtEUR(prevPrice)}</span>`;
                }
            }

            precioAzEl.innerHTML = html;
        }
    }
}

function actualizarRentabilidad() {
    const producto = ksCurrentProducto;
    if (!producto?.id) return;

    const inputProveedor = document.getElementById('precio-proveedor-actualizado');
    const inputAmazon = document.getElementById('precio-amazon-actualizado');

    if (inputProveedor) {
        const raw = String(inputProveedor.value || '').trim().replace(',', '.');
        const value = raw ? Number(raw) : Number.NaN;
        if (!raw) preciosProveedorActualizados[producto.id] = null;
        else if (!Number.isNaN(value) && value > 0) preciosProveedorActualizados[producto.id] = value;
    }

    if (inputAmazon) {
        const raw = String(inputAmazon.value || '').trim().replace(',', '.');
        const value = raw ? Number(raw) : Number.NaN;
        if (!raw) preciosAmazonActualizados[producto.id] = null;
        else if (!Number.isNaN(value) && value > 0) preciosAmazonActualizados[producto.id] = value;
    }

    renderPriceDisplays(producto);
    renderRentabilidadDual(producto);
}

function extractAsin(url) {
    if (!url) return '';
    const m = String(url).match(/\b([A-Z0-9]{10})\b/);
    return m ? m[1] : '';
}

function showError(msg) {
    const box = document.getElementById('ks-error');
    if (!box) return;
    box.style.display = 'block';
    box.textContent = msg;
}

function fmtFechaHora(iso) {
    if (!iso) return '-';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '-';
    return d.toLocaleString('es-ES', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function setUltimaActualizacion(iso) {
    const el = document.getElementById('ks-ultima-actualizacion');
    if (!el) return;
    const txt = iso ? fmtFechaHora(iso) : 'Nunca';
    el.textContent = `Última actualización: ${txt}`;
}

function setButtonsLoading(isLoading) {
    const btn1 = document.getElementById('btn-comprobador');
    const btn2 = document.getElementById('btn-comprobador-venta');
    if (btn1) btn1.disabled = !!isLoading;
    if (btn2) btn2.disabled = !!isLoading;
}

function confirmEliminarProductoModal() {
    return new Promise((resolve) => {
        const overlay = document.createElement('div');
        overlay.className = 'ks-auth-overlay';
        overlay.setAttribute('role', 'dialog');
        overlay.setAttribute('aria-modal', 'true');

        overlay.innerHTML = `
            <div class="ks-auth-modal">
                <h2>¿Eliminar el producto?</h2>
                <p class="ks-muted">Se eliminará de esta vista y no debe quedar en Guardados, FBA ni FBM.</p>
                <div class="ks-actions">
                    <button type="button" class="btn btn-rechazar" data-ks-confirm="yes">Eliminar</button>
                    <button type="button" class="btn btn-nav" data-ks-confirm="no">Esperar</button>
                </div>
            </div>
        `;

        function onKey(e) {
            if (e.key === 'Escape') cleanup(false);
        }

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
            if (ev.target === overlay) return cleanup(false);
        });

        document.addEventListener('keydown', onKey);
        document.body.classList.add('ks-locked');
        document.body.appendChild(overlay);
    });
}

async function ksTryDeleteFromLista(dest, id) {
    try {
        const res = await fetch(`${BACKEND_URL}/listas/${encodeURIComponent(dest)}/${encodeURIComponent(id)}`, { method: 'DELETE' });
        return res.ok || res.status === 404;
    } catch {
        return false;
    }
}

const KS_ALL_MARKETPLACES = [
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

function ksSelectMarketplacesModal(destino) {
    return new Promise((resolve) => {
        // Detectar mercado principal del producto actual
        const urlAmazon = (ksCurrentProducto?.url_amazon || '').toLowerCase();
        let mainMkt = 'amazon.es';
        if (urlAmazon.includes('amazon.de')) mainMkt = 'amazon.de';
        else if (urlAmazon.includes('amazon.fr')) mainMkt = 'amazon.fr';
        else if (urlAmazon.includes('amazon.it')) mainMkt = 'amazon.it';
        else if (urlAmazon.includes('amazon.co.uk')) mainMkt = 'amazon.co.uk';
        else if (urlAmazon.includes('amazon.nl')) mainMkt = 'amazon.nl';
        else if (urlAmazon.includes('amazon.pl')) mainMkt = 'amazon.pl';
        else if (urlAmazon.includes('amazon.se')) mainMkt = 'amazon.se';
        else if (urlAmazon.includes('amazon.com.be')) mainMkt = 'amazon.com.be';
        else if (urlAmazon.includes('amazon.com.tr')) mainMkt = 'amazon.com.tr';

        const overlay = document.createElement('div');
        overlay.className = 'ks-auth-overlay';
        overlay.setAttribute('role', 'dialog');
        overlay.setAttribute('aria-modal', 'true');
        overlay.style.zIndex = '9998';

        overlay.innerHTML = `
            <div class="ks-auth-modal" style="max-width:400px;">
                <h2 style="margin:0 0 0.5rem;">¿En qué mercados subirás este producto?</h2>
                <p style="color:#6b7280;font-size:0.9rem;margin-bottom:1.25rem;">Selecciona uno o varios. Esto permite ver el beneficio y ROI por mercado.</p>
                <div style="display:flex;flex-direction:column;gap:0.6rem;margin-bottom:1.5rem;">
                    ${KS_ALL_MARKETPLACES.map(m => `
                        <label style="display:flex;align-items:center;gap:0.75rem;padding:0.6rem 0.75rem;border:1px solid #e5e7eb;border-radius:8px;cursor:pointer;transition:background 0.15s;" class="ks-mkt-label">
                            <input type="checkbox" name="mkt" value="${m.key}" ${m.key === mainMkt ? 'checked' : ''} style="width:16px;height:16px;accent-color:#7c3aed;">
                            <span style="font-size:1.1rem;">${m.flag}</span>
                            <span style="font-weight:500;">${m.label}</span>
                            <span style="color:#9ca3af;font-size:0.8rem;margin-left:auto;">${m.key}</span>
                        </label>
                    `).join('')}
                </div>
                <div style="display:flex;gap:0.75rem;justify-content:flex-end;">
                    <button type="button" class="btn btn-nav" id="ks-mkt-cancel">Cancelar</button>
                    <button type="button" class="btn btn-${destino}" id="ks-mkt-confirm">Añadir a ${destino.toUpperCase()}</button>
                </div>
            </div>
        `;

        function cleanup(result) {
            document.removeEventListener('keydown', onKey);
            overlay.remove();
            document.body.classList.remove('ks-locked');
            resolve(result);
        }

        overlay.querySelector('#ks-mkt-confirm').addEventListener('click', () => {
            const checked = Array.from(overlay.querySelectorAll('input[name="mkt"]:checked')).map(el => el.value);
            cleanup(checked.length > 0 ? checked : [mainMkt]);
        });
        overlay.querySelector('#ks-mkt-cancel').addEventListener('click', () => cleanup(null));
        overlay.addEventListener('click', (ev) => { if (ev.target === overlay) cleanup(null); });

        function onKey(e) { if (e.key === 'Escape') cleanup(null); }
        document.addEventListener('keydown', onKey);

        document.body.classList.add('ks-locked');
        document.body.appendChild(overlay);
    });
}

async function agregarComparacionALista(p, destino) {
    const id = p?.id;
    const precioTienda = getPrecioAmazonActual(p);
    if (!id) throw new Error('ID inválido');
    if (precioTienda <= 0) throw new Error('Precio Amazon inválido');

    const marketplacesSeleccionados = await ksSelectMarketplacesModal(destino);
    if (!marketplacesSeleccionados) return; // cancelado

    const metodo = (destino === 'fba') ? 'fba' : 'dropshipping';
    const redirectTo = (destino === 'fba') ? 'fba.html' : 'fbm.html';
    const mktParam = encodeURIComponent(JSON.stringify(marketplacesSeleccionados));
    const url = `${BACKEND_URL}/productos-rentables/agregar/${encodeURIComponent(id)}/${metodo}?precio_tienda=${encodeURIComponent(precioTienda)}&marketplaces=${mktParam}`;
    const res = await fetch(url, { method: 'POST' });
    if (!res.ok) throw new Error(`No se pudo agregar (HTTP ${res.status})`);
    window.location.href = redirectTo;
}

function syncBtnGuardado(producto) {
    const btn = document.getElementById('btn-guardar');
    if (!btn) return;
    const api = window.KS_GUARDADOS;
    const id = producto?.id;
    const can = !!api && (id != null);

    btn.disabled = !can;
    const label = btn.querySelector('.btn-texto') || btn;
    if (!can) {
        label.textContent = 'Guardar';
        return;
    }

    const saved = !!api.has(id);
    label.textContent = saved ? 'Quitar' : 'Guardar';
    btn.dataset.saved = saved ? '1' : '0';
}

// ====== Cálculo de rentabilidad (copiado del flujo del index) ======
function calcularRentabilidadLocal(precioAmazon, precioProveedor, fbaFeeFijo) {
    const TASA_AMAZON = 0.15;
    const TARIFA_PLAN_INDIVIDUAL = userAmazonExtraCommission ? 0.99 : 0.00;
    const envioCliente = 0.0;

    const ingresoTotal = (Number(precioAmazon) || 0) + envioCliente;
    const precioAmazonNum = Number(precioAmazon) || 0;
    const precioProveedorNum = Number(precioProveedor) || 0;
    const fbaFee = (Number(fbaFeeFijo) > 0 ? Number(fbaFeeFijo) : 4.50);

    const referralFeeFbm = Math.max(0.30, ingresoTotal * TASA_AMAZON);
    const amazonFeesFbm = referralFeeFbm + TARIFA_PLAN_INDIVIDUAL;
    const beneficioFbm = ingresoTotal - amazonFeesFbm - precioProveedorNum;
    const roiFbm = precioProveedorNum > 0 ? (beneficioFbm / precioProveedorNum) * 100 : 0;

    const referralFeeFba = Math.max(0.30, precioAmazonNum * TASA_AMAZON);
    const amazonFeesFba = referralFeeFba + TARIFA_PLAN_INDIVIDUAL + fbaFee;
    const beneficioFba = precioAmazonNum - amazonFeesFba - precioProveedorNum;
    const roiFba = precioProveedorNum > 0 ? (beneficioFba / precioProveedorNum) * 100 : 0;

    return {
        ingresoTotal,
        precioAmazon: precioAmazonNum,
        precioProveedor: precioProveedorNum,
        fbaFee,
        fbm: {
            referralFee: referralFeeFbm,
            planFee: TARIFA_PLAN_INDIVIDUAL,
            amazonFeesTotal: amazonFeesFbm,
            beneficio: beneficioFbm,
            roi: roiFbm,
        },
        fba: {
            referralFee: referralFeeFba,
            planFee: TARIFA_PLAN_INDIVIDUAL,
            fulfillmentFee: fbaFee,
            amazonFeesTotal: amazonFeesFba,
            beneficio: beneficioFba,
            roi: roiFba,
        }
    };
}

function renderRentabilidadDual(producto) {
    const contenedor = document.getElementById('rentabilidad-display');
    if (!contenedor) return;

    const precioProveedor = getPrecioProveedorActual(producto);
    const precioAmazon = getPrecioAmazonActual(producto);
    const fbaFee = Number(producto.fba_fee) || 0;

    const calc = calcularRentabilidadLocal(precioAmazon, precioProveedor, fbaFee);

    const fmtPct = (v) => `${(Number(v) || 0).toFixed(1)}%`;
    const clsBenef = (v) => (Number(v) >= 0 ? 'positivo' : 'negativo');
    const clsRoi = (v) => (Number(v) >= 25 ? 'positivo' : 'negativo');

    contenedor.innerHTML = `
        <div class="rentabilidad-tipo">
            <h3>Rentabilidad</h3>
            <div class="rentabilidad-detalles">
                <div class="detalle-item"><span class="label">Precio Proveedor:</span><span class="valor">${fmtEUR(calc.precioProveedor)}</span></div>
                <div class="detalle-item"><span class="label">Precio Venta Amazon:</span><span class="valor">${fmtEUR(calc.precioAmazon)}</span></div>
                <div class="detalle-item"><span class="label">Rentabilidad mensual estimada:</span><span class="valor" id="ks-rentab-mensual">—</span></div>
            </div>

            <div class="rentabilidad-comparativa">
                <div class="rentabilidad-col">
                    <h4>FBM</h4>
                    <div class="rentabilidad-detalles">
                        <div class="detalle-item"><span class="label">Tarifa por referencia (Amazon):</span><span class="valor">${fmtEUR(calc.fbm.referralFee)}</span></div>
                        ${userAmazonExtraCommission ? `<div class="detalle-item"><span class="label">Tarifa plan (individual):</span><span class="valor">${fmtEUR(calc.fbm.planFee)}</span></div>` : ''}
                        <div class="detalle-item"><span class="label">Fees Amazon (total):</span><span class="valor">${fmtEUR(calc.fbm.amazonFeesTotal)}</span></div>
                        <div class="detalle-item"><span class="label">Beneficio neto:</span><span class="valor ${clsBenef(calc.fbm.beneficio)}">${fmtEUR(calc.fbm.beneficio)}</span></div>
                        <div class="detalle-item"><span class="label">ROI:</span><span class="valor ${clsRoi(calc.fbm.roi)}">${fmtPct(calc.fbm.roi)}</span></div>
                    </div>
                </div>

                <div class="rentabilidad-col">
                    <h4>FBA</h4>
                    <div class="rentabilidad-detalles">
                        <div class="detalle-item"><span class="label">Tarifa por referencia (Amazon):</span><span class="valor">${fmtEUR(calc.fba.referralFee)}</span></div>
                        ${userAmazonExtraCommission ? `<div class="detalle-item"><span class="label">Tarifa plan (individual):</span><span class="valor">${fmtEUR(calc.fba.planFee)}</span></div>` : ''}
                        <div class="detalle-item"><span class="label">Fulfilment fee FBA (Amazon):</span><span class="valor">${fmtEUR(calc.fba.fulfillmentFee)}</span></div>
                        <div class="detalle-item"><span class="label">Fees Amazon (total):</span><span class="valor">${fmtEUR(calc.fba.amazonFeesTotal)}</span></div>
                        <div class="detalle-item"><span class="label">Beneficio neto:</span><span class="valor ${clsBenef(calc.fba.beneficio)}">${fmtEUR(calc.fba.beneficio)}</span></div>
                        <div class="detalle-item"><span class="label">ROI:</span><span class="valor ${clsRoi(calc.fba.roi)}">${fmtPct(calc.fba.roi)}</span></div>
                    </div>
                </div>
            </div>
        </div>
    `;
    recalcRentabilidadMensual();
}

function recalcRentabilidadMensual() {
    const el = document.getElementById('ks-rentab-mensual');
    if (!el || !ksCurrentProducto) return;
    const chks = document.querySelectorAll('.ks-ve-chk:checked');
    let totalVentas = 0;
    chks.forEach(c => totalVentas += Number(c.dataset.ventas || 0));
    if (totalVentas === 0) { el.textContent = '—'; el.className = 'valor'; return; }
    const calc = calcularRentabilidadLocal(
        getPrecioAmazonActual(ksCurrentProducto),
        getPrecioProveedorActual(ksCurrentProducto),
        Number(ksCurrentProducto.fba_fee) || 0
    );
    const rentabMensual = totalVentas * calc.fbm.beneficio;
    el.textContent = rentabMensual >= 0
        ? `+${fmtEUR(rentabMensual)}/mes`
        : `${fmtEUR(rentabMensual)}/mes`;
    el.className = `valor ${rentabMensual >= 0 ? 'positivo' : 'negativo'}`;
}

function actualizarColumnaAmazon(marketKey) {
    const p = ksCurrentProducto;
    if (!p) return;
    const asin = extractAsin(p.url_amazon);
    const domain = KS_MARKET_DOMAINS[marketKey];
    const link = asin ? `https://www.${domain}/dp/${asin}` : (p.url_amazon || '#');

    const urlAz = document.getElementById('amazon-link');
    if (urlAz) { urlAz.href = link; urlAz.style.pointerEvents = 'auto'; }

    const precioDisplay = document.getElementById('precio-amazon-display');
    if (!precioDisplay) return;

    if (marketKey === 'amazon.es') {
        precioDisplay.textContent = fmtEUR(p.precio_amazon || 0);
    } else {
        const precioReal = p.precios_mercados?.[marketKey];
        const dispMercado = p.disponibilidad_mercados?.[marketKey];
        if (dispMercado === false) {
            precioDisplay.innerHTML = '<span style="color:#d32f2f;font-weight:bold">No disponible</span>';
        } else if (precioReal != null && precioReal > 0) {
            precioDisplay.textContent = fmtEUR(precioReal);
        } else {
            precioDisplay.innerHTML = '<span style="color:#94a3b8">Sin datos</span>';
        }
    }
}

async function loadComparacion() {
    const idRaw = qs('id');
    const from = (qs('from') || '').trim().toLowerCase();
    const back = document.getElementById('ks-back');

    if (back) {
        if (from === 'fba') back.href = 'fba.html';
        else if (from === 'fbm') back.href = 'fbm.html';
        else if (from === 'guardados') back.href = 'guardados.html';
        else back.href = 'index.html';
    }

    const id = Number(idRaw);
    if (!idRaw || Number.isNaN(id)) {
        showError('Falta el parámetro ?id=');
        return;
    }

    const badge = document.getElementById('ks-comp-id');
    if (badge) badge.textContent = `ID: ${id}`;

    try {
        const res = await fetch(`${BACKEND_URL}/comparaciones/${id}`);
        if (!res.ok) {
            let errMsg = `HTTP ${res.status}`;
            try {
                const errData = await res.json();
                if (errData.detail) errMsg = errData.detail;
            } catch(e){}
            throw new Error(errMsg);
        }
        const p = await res.json();

        ksCurrentProducto = p;
        ksCurrentBsrHistorial = Array.isArray(p.bsr_historial) ? p.bsr_historial : [];

        // Registrar vista del producto
        const _afetchView = window.KS_AUTH?.authFetch ?? fetch;
        _afetchView(`${BACKEND_URL}/analytics/product-view`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ comparacion_id: id, proveedor: p.proveedor || null }),
        }).catch(() => {});

        setUltimaActualizacion(p.ultima_actualizacion_precios);

        // Proveedor
        const imgProv = document.getElementById('proveedor-imagen');
        if (imgProv) imgProv.src = p.imagen_proveedor || 'placeholder.png';
        const nomProv = document.getElementById('proveedor-nombre');
        if (nomProv) nomProv.textContent = p.nombre_proveedor || p.nombre_base || '-';
        
        // Mostrar proveedor en badge y lógica de Competencia
        const badgeProv = document.getElementById('proveedor-badge');
        const dropdownCompetencia = document.getElementById('competencia-dropdown');
        
        if (badgeProv) {
            badgeProv.textContent = p.proveedor || 'Desconocido';
            
            // Reset estilos previos
            badgeProv.style.cursor = 'default';
            badgeProv.onclick = null;
            if (dropdownCompetencia) dropdownCompetencia.style.display = 'none';

            if (p.competencia && p.competencia.length > 0) {
                badgeProv.textContent = `${p.proveedor} ▾ (${p.competencia.length} más)`;
                badgeProv.style.cursor = 'pointer';
                
                // Clic para abrir el desplegable
                badgeProv.onclick = (e) => {
                    e.stopPropagation();
                    const isVisible = dropdownCompetencia.style.display === 'block';
                    dropdownCompetencia.style.display = isVisible ? 'none' : 'block';
                };

                // Rellenar desplegable
                if (dropdownCompetencia) {
                    dropdownCompetencia.innerHTML = '';
                    p.competencia.forEach(comp => {
                        const row = document.createElement('div');
                        row.style.cssText = 'padding: 8px; border-bottom: 1px solid #eee; display: flex; align-items: center; cursor: pointer; justify-content: space-between;';
                        row.onmouseover = () => row.style.background = '#f5f5f5';
                        row.onmouseout = () => row.style.background = 'white';
                        
                        const img = comp.imagen_proveedor || 'placeholder.png';
                        const provName = comp.proveedor || 'Desconocido';
                        const price = Number(comp.precio_proveedor) || 0;
                        const benef = Number(comp.beneficio_fba) || 0;
                        const colorBenef = benef > 0 ? 'green' : 'red';
                        
                        row.innerHTML = `
                            <div style="display: flex; align-items: center; gap: 8px;">
                                <img src="${img}" style="width: 24px; height: 24px; object-fit: contain; border-radius: 4px;" />
                                <span style="font-size: 12px; font-weight: 500; color: #333;">${provName}</span>
                            </div>
                            <div style="text-align: right;">
                                <div style="font-size: 12px; font-weight: bold;">${price.toFixed(2)}€</div>
                                <div style="font-size: 10px; color: ${colorBenef};">ROI: ${benef.toFixed(2)}€</div>
                            </div>
                        `;
                        
                        // Lógica Hot Swap: si hace clic, cambiamos el producto actual por el competidor
                        row.onclick = (e) => {
                            e.stopPropagation();
                            dropdownCompetencia.style.display = 'none';
                            
                            // 1. Guardar una copia del producto ACTUAL (el que vamos a reemplazar)
                            const pViejo = { ...p };
                            delete pViejo.competencia;
                            
                            // 2. Extraer el array de competencia (sin el competidor que acabamos de clickear)
                            const nuevaCompetencia = (p.competencia || []).filter(c => c.id !== comp.id);
                            
                            // 3. Añadir el producto actual (viejo) a la lista de competidores disponibles
                            nuevaCompetencia.push(pViejo);
                            
                            // 4. Actualizar el producto principal con los datos del competidor clickeado
                            Object.assign(p, comp);
                            
                            // 5. Reasignar la nueva lista de competencia (para que la use tras recargar si se guardó, pero aquí recargamos la URL)
                            p.competencia = nuevaCompetencia;
                            
                            // En comparacion.js recargamos la página entera porque es vista individual
                            window.location.search = `?id=${comp.id}`;
                        };
                        
                        dropdownCompetencia.appendChild(row);
                    });
                }
            }
        }
        
        // Cerrar dropdown si se hace click fuera
        document.addEventListener('click', (e) => {
            if (dropdownCompetencia && dropdownCompetencia.style.display === 'block' && e.target !== badgeProv && !dropdownCompetencia.contains(e.target)) {
                dropdownCompetencia.style.display = 'none';
            }
        }, { once: false });
        
        const urlProv = document.getElementById('proveedor-url');
        if (urlProv) {
            urlProv.href = p.url_proveedor || '#';
            urlProv.style.pointerEvents = p.url_proveedor ? 'auto' : 'none';
        }
        // Historial (para tabla + para mostrar precio anterior)
        const hist = p.historial_precios || [];
        ksCurrentHistorial = Array.isArray(hist) ? hist : [];

        // Amazon
        const imgAz = document.getElementById('amazon-imagen');
        if (imgAz) imgAz.src = p.imagen || 'placeholder.png';
        const nomAz = document.getElementById('amazon-nombre');
        if (nomAz) nomAz.textContent = p.nombre || '-';
        const urlAz = document.getElementById('amazon-link');
        if (urlAz) {
            urlAz.href = p.url_amazon || '#';
            urlAz.style.pointerEvents = p.url_amazon ? 'auto' : 'none';
        }
        // Precios (con posible “precio anterior” o override)
        renderPriceDisplays(p);

        const asinEl = document.getElementById('producto-asin');
        const asin = extractAsin(p.url_amazon);
        if (asinEl) asinEl.textContent = `ASIN: ${asin || '-'}`;

        renderRentabilidadDual(p);

        // BSR + estimación de ventas
        renderVentasBlock(p, id);
        initCalibrarBtn(id);
        initCorregirEstimacionBtn(id, p);

        // Keepa — historial de precios
        const asinKeepa = extractAsin(p.url_amazon);
        const urlAmazon = (p.url_amazon || '').toLowerCase();
        let mercadoKeepa = 'amazon.es';
        for (const mk of Object.keys(KEEPA_DOMAIN_MAP)) { if (urlAmazon.includes(mk)) { mercadoKeepa = mk; break; } }
        const daysSel = parseInt(document.getElementById('ks-keepa-days')?.value || '180', 10);
        renderKeepa(asinKeepa, mercadoKeepa, daysSel);
        initKeepaControls(asinKeepa, mercadoKeepa);

        // Inputs editables (ajuste de precios → recalcular márgenes)
        const inputProv = document.getElementById('precio-proveedor-actualizado');
        if (inputProv) {
            const ok = isAvailableFlag(p.proveedor_available);
            const base = Number(p.precio_proveedor) || 0;
            inputProv.value = (ok && base > 0) ? base.toFixed(2) : '';
            inputProv.addEventListener('input', actualizarRentabilidad);
        }
        const inputAz = document.getElementById('precio-amazon-actualizado');
        if (inputAz) {
            const ok = isAvailableFlag(p.amazon_available);
            const base = Number(p.precio_amazon) || 0;
            inputAz.value = (ok && base > 0) ? base.toFixed(2) : '';
            inputAz.addEventListener('input', actualizarRentabilidad);
        }

        // Guardados
        syncBtnGuardado(p);
        document.getElementById('btn-guardar')?.addEventListener('click', () => {
            const api = window.KS_GUARDADOS;
            if (!api) {
                showError('No se pudo guardar (sin almacenamiento local)');
                return;
            }
            const resT = api.toggle(p);
            if (!resT.ok) {
                showError('No se pudo guardar (localStorage)');
                return;
            }
            syncBtnGuardado(p);
        });

        // Agregar a FBA/FBM
        document.getElementById('btn-agregar-fba')?.addEventListener('click', async () => {
            try {
                await agregarComparacionALista(p, 'fba');
            } catch (e) {
                showError(`Error: ${e.message}`);
            }
        });
        document.getElementById('btn-agregar-fbm')?.addEventListener('click', async () => {
            try {
                await agregarComparacionALista(p, 'fbm');
            } catch (e) {
                showError(`Error: ${e.message}`);
            }
        });

        // ====== Historial de precios ======
        renderPriceHistory(hist);

        // ====== Comprobadores ======
        document.getElementById('btn-comprobador')?.addEventListener('click', async () => {
            setButtonsLoading(true);
            try {
                const r = await fetch(`${BACKEND_URL}/comparaciones/${id}/comprobar-precios`, { method: 'POST' });
                if (!r.ok) {
            let errMsg = `HTTP ${r.status}`;
            try {
                const errData = await r.json();
                if (errData.detail) errMsg = errData.detail;
            } catch(e){}
            throw new Error(errMsg);
        }
                const data = await r.json();

                ksUiLog('revision', 'Verificación manual: ok', {
                    action: 'item',
                    ok: true,
                    manual: true,
                    comparacion_id: id,
                    page: 'comparacion',
                    amazon_available: data?.amazon?.available,
                    proveedor_available: data?.proveedor?.available,
                    changed_amazon: data?.amazon?.changed,
                    changed_supplier: data?.proveedor?.changed,
                    old_amazon: data?.amazon?.old,
                    new_amazon: data?.amazon?.new,
                    old_supplier: data?.proveedor?.old,
                    new_supplier: data?.proveedor?.new,
                }, 'INFO');

                // Construir mensaje de resultado
                const parts = [];
                if (data.amazon) {
                    if (!data.amazon.available) {
                        parts.push('Amazon: Producto NO DISPONIBLE — precio no actualizado');
                    } else if (data.amazon.changed) {
                        parts.push(`Amazon: ${data.amazon.old?.toFixed(2)}€ → ${data.amazon.new?.toFixed(2)}€`);
                    } else if (data.amazon.new != null) {
                        parts.push(`Amazon: sin cambios (${data.amazon.new?.toFixed(2)}€)`);
                    } else {
                        parts.push('Amazon: no se pudo obtener precio');
                    }
                }
                if (data.proveedor) {
                    if (!data.proveedor.available) {
                        parts.push('Proveedor: Producto NO DISPONIBLE — precio no actualizado');
                    } else if (data.proveedor.changed) {
                        parts.push(`Proveedor: ${data.proveedor.old?.toFixed(2)}€ → ${data.proveedor.new?.toFixed(2)}€`);
                    } else if (data.proveedor.new != null) {
                        parts.push(`Proveedor: sin cambios (${data.proveedor.new?.toFixed(2)}€)`);
                    } else {
                        parts.push('Proveedor: no se pudo obtener precio');
                    }
                }

                const unavailable = (data.amazon && !data.amazon.available) ||
                                    (data.proveedor && !data.proveedor.available);

                if (unavailable) {
                    const razon = (!data.amazon?.available && !data.proveedor?.available)
                        ? 'No disponible en Amazon ni proveedor'
                        : !data.amazon?.available ? 'No disponible en Amazon' : 'Proveedor no disponible';
                    showError(`⚠️ ${razon} — eliminando producto…`);
                    const del = await fetch(`${BACKEND_URL}/productos-rentables/rechazar/${id}`, { method: 'POST' });
                    if (del.ok) {
                        try { window.KS_GUARDADOS?.remove?.(id); } catch {}
                        await ksTryDeleteFromLista('fba', id);
                        await ksTryDeleteFromLista('fbm', id);
                        window.location.href = (document.getElementById('btn-volver')?.href || 'index.html');
                    } else {
                        showError('No disponible — no se pudo eliminar automáticamente');
                    }
                    return;
                }

                alert(parts.join('\n'));

                // Actualizar BSR block con datos frescos (sin reload completo)
                if (data.comparacion?.ventas_estimacion != null || data.comparacion?.bsr != null) {
                    const pActualizado = Object.assign({}, ksCurrentProducto, data.comparacion || {});
                    ksCurrentProducto = pActualizado;
                    renderVentasBlock(pActualizado, id);
                }

                // Refrescamos para mostrar precios y última actualización
                window.location.reload();
            } catch (e) {
                console.error(e);
                ksUiLog('revision', 'Verificación manual: error', {
                    action: 'item',
                    ok: false,
                    manual: true,
                    comparacion_id: id,
                    page: 'comparacion',
                    error: String(e?.message || e || 'Error'),
                }, 'WARN');
                showError(`Error en comprobador: ${e.message}`);
                setButtonsLoading(false);
            }
        });

        document.getElementById('btn-comprobador-venta')?.addEventListener('click', () => {
            const asinVal = extractAsin(p.url_amazon);
            if (!asinVal) {
                showError('No se pudo extraer el ASIN de la URL de Amazon.');
                return;
            }
            const url = sellerAccountName
                ? `https://www.amazon.es/gp/offer-listing/${asinVal}/ref=dp_olp_all_mbc`
                : `https://sellercentral-europe.amazon.com/product-search/search?query=${asinVal}&ref=xx_catadd_favb_xx`;
            window.open(url, '_blank');
        });

        document.getElementById('btn-eliminar')?.addEventListener('click', async () => {
            const ok = await confirmEliminarProductoModal();
            if (!ok) return;

            const del = await fetch(`${BACKEND_URL}/productos-rentables/rechazar/${id}`, { method: 'POST' });
            if (!del.ok) throw new Error(`No se pudo eliminar (HTTP ${del.status})`);

            // Limpieza cruzada: Guardados + listas
            try { window.KS_GUARDADOS?.remove?.(id); } catch {}
            await ksTryDeleteFromLista('fba', id);
            await ksTryDeleteFromLista('fbm', id);

            window.location.href = (back?.href || 'index.html');
        });

        // Dropdown de mercado Amazon: inicializar al mercado real del producto
        const mktSel = document.getElementById('ks-amazon-market-select');
        if (mktSel) {
            // Detectar mercado principal del producto por URL
            const urlAmazon = (p.url_amazon || '').toLowerCase();
            let mainMkt = 'amazon.es';
            if (urlAmazon.includes('amazon.de')) mainMkt = 'amazon.de';
            else if (urlAmazon.includes('amazon.fr')) mainMkt = 'amazon.fr';
            else if (urlAmazon.includes('amazon.it')) mainMkt = 'amazon.it';
            else if (urlAmazon.includes('amazon.co.uk')) mainMkt = 'amazon.co.uk';
            else if (urlAmazon.includes('amazon.nl')) mainMkt = 'amazon.nl';
            else if (urlAmazon.includes('amazon.pl')) mainMkt = 'amazon.pl';
            else if (urlAmazon.includes('amazon.se')) mainMkt = 'amazon.se';
            else if (urlAmazon.includes('amazon.com.be')) mainMkt = 'amazon.com.be';
            else if (urlAmazon.includes('amazon.com.tr')) mainMkt = 'amazon.com.tr';
            if (mktSel.value !== mainMkt && mktSel.querySelector(`option[value="${mainMkt}"]`)) {
                mktSel.value = mainMkt;
                actualizarColumnaAmazon(mainMkt);
            }
            mktSel.addEventListener('change', () => actualizarColumnaAmazon(mktSel.value));
        }
    } catch (e) {
        console.error(e);
        showError(`Error cargando comparación: ${e.message}`);
    }
}

document.addEventListener('DOMContentLoaded', () => {
    if (window.KS_AUTH && typeof window.KS_AUTH.me === 'function') {
        window.KS_AUTH.me().then(me => {
            if (me?.country) {
                const _CC = { uk:'uk', pl:'pl', se:'se', tr:'tr' };
                window._ksUserCurrKey = _CC[me.country.toLowerCase()] || 'default';
            }
            sellerAccountName = me?.seller_account_name || null;
            userAmazonExtraCommission = !!me?.amazon_extra_commission;
            const btnDisp = document.getElementById('btn-comprobador-venta');
            if (btnDisp && sellerAccountName) {
                btnDisp.title = `Ver vendedores en Amazon (busca tu tienda: "${sellerAccountName}")`;
            }
            if (ksCurrentProducto && typeof actualizarRentabilidad === 'function') {
                actualizarRentabilidad();
            }
        }).catch(() => {});
    }
    loadComparacion();
});


// ====== Renderizar historial de precios ======
function renderPriceHistory(hist) {
    const container = document.getElementById('ks-price-history');
    const tbody = document.getElementById('ks-history-body');
    if (!container || !tbody) return;
    if (!hist || hist.length === 0) {
        container.style.display = 'none';
        return;
    }
    container.style.display = '';
    tbody.innerHTML = '';

    function mkCell(disponible, precio, mktKey) {
        const td = document.createElement('td');
        if (disponible === false) {
            td.innerHTML = '<span class="no-disponible">No disp.</span>';
        } else if (precio != null) {
            td.textContent = mktKey ? fmtMarketPriceC(precio, mktKey) : fmtEUR(precio);
        } else {
            td.textContent = '-';
        }
        return td;
    }

    for (const entry of hist) {
        const tr = document.createElement('tr');

        const tdFecha = document.createElement('td');
        tdFecha.textContent = entry.fecha ? fmtFechaHora(entry.fecha) : '-';
        tr.appendChild(tdFecha);

        tr.appendChild(mkCell(entry.amazon_disponible === false ? false : null, entry.precio_amazon, null));
        tr.appendChild(mkCell(entry.available_de === false ? false : null, entry.precio_de, null));
        tr.appendChild(mkCell(entry.available_fr === false ? false : null, entry.precio_fr, null));
        tr.appendChild(mkCell(entry.available_it === false ? false : null, entry.precio_it, null));
        tr.appendChild(mkCell(entry.available_uk === false ? false : null, entry.precio_uk, 'amazon.co.uk'));
        tr.appendChild(mkCell(entry.proveedor_disponible === false ? false : null, entry.precio_proveedor, null));

        tbody.appendChild(tr);
    }
}

// ═══════════════════════════════════════════════════════
// BSR — Lookup table (espejo del backend para la gráfica)
// Calibrada para amazon.es. Puntos de referencia reales:
//   BSR 1→~400/mes, BSR 100→~200, BSR 500→~80, BSR 1000→~40,
//   BSR 5000→~15, BSR 10000→~8, BSR 50000→~3, BSR 100000→~2
// ═══════════════════════════════════════════════════════
const KS_LOOKUP = {
    "Hogar y cocina":        [[1,440],[100,220],[500,88],[1000,44],[5000,17],[10000,9],[50000,3],[100000,2],[500000,1]],
    "Deportes y aire libre": [[1,360],[100,180],[500,72],[1000,36],[5000,14],[10000,7],[50000,3],[100000,2],[500000,1]],
    "Electrónica":           [[1,280],[100,140],[500,56],[1000,28],[5000,11],[10000,6],[50000,2],[100000,1],[500000,1]],
    "Juguetes y juegos":     [[1,480],[100,240],[500,96],[1000,48],[5000,18],[10000,10],[50000,4],[100000,2],[500000,1]],
    "Belleza":               [[1,400],[100,200],[500,80],[1000,40],[5000,15],[10000,8],[50000,3],[100000,2],[500000,1]],
    "Mascotas":              [[1,400],[100,200],[500,80],[1000,40],[5000,15],[10000,8],[50000,3],[100000,2],[500000,1]],
    "Salud y hogar":         [[1,400],[100,200],[500,80],[1000,40],[5000,15],[10000,8],[50000,3],[100000,2],[500000,1]],
    "Herramientas":          [[1,340],[100,170],[500,68],[1000,34],[5000,13],[10000,7],[50000,3],[100000,2],[500000,1]],
    "Jardín":                [[1,400],[100,200],[500,80],[1000,40],[5000,15],[10000,8],[50000,3],[100000,2],[500000,1]],
    "Ropa":                  [[1,320],[100,160],[500,64],[1000,32],[5000,12],[10000,6],[50000,2],[100000,1],[500000,1]],
    "Alimentación":          [[1,520],[100,260],[500,104],[1000,52],[5000,20],[10000,10],[50000,4],[100000,2],[500000,1]],
    "Oficina":               [[1,400],[100,200],[500,80],[1000,40],[5000,15],[10000,8],[50000,3],[100000,2],[500000,1]],
    "Libros":                [[1,560],[100,280],[500,112],[1000,56],[5000,21],[10000,11],[50000,4],[100000,2],[500000,1]],
    "default":               [[1,400],[100,200],[500,80],[1000,40],[5000,15],[10000,8],[50000,3],[100000,2],[500000,1]],
};
const KS_MARKET_MULT = 1.00; // amazon.es = base

const KS_MARKET_MULTIPLIERS = {
    "amazon.es":     { mult: 1.00, flag: "🇪🇸", label: "España",       barClass: "ks-ve__bar--es" },
    "amazon.de":     { mult: 1.83, flag: "🇩🇪", label: "Alemania",     barClass: "ks-ve__bar--de" },
    "amazon.fr":     { mult: 1.33, flag: "🇫🇷", label: "Francia",      barClass: "ks-ve__bar--fr" },
    "amazon.it":     { mult: 1.17, flag: "🇮🇹", label: "Italia",       barClass: "ks-ve__bar--it" },
    "amazon.co.uk":  { mult: 2.17, flag: "🇬🇧", label: "Reino Unido",  barClass: "ks-ve__bar--uk" },
    "amazon.nl":     { mult: 0.67, flag: "🇳🇱", label: "Países Bajos", barClass: "ks-ve__bar--nl" },
    "amazon.pl":     { mult: 0.60, flag: "🇵🇱", label: "Polonia",      barClass: "ks-ve__bar--pl" },
    "amazon.se":     { mult: 0.50, flag: "🇸🇪", label: "Suecia",       barClass: "ks-ve__bar--se" },
    "amazon.com.be": { mult: 0.40, flag: "🇧🇪", label: "Bélgica",      barClass: "ks-ve__bar--be" },
    "amazon.com.tr": { mult: 0.33, flag: "🇹🇷", label: "Turquía",      barClass: "ks-ve__bar--tr" },
};
const KS_MARKET_DOMAINS = {
    "amazon.es": "amazon.es", "amazon.de": "amazon.de",
    "amazon.fr": "amazon.fr", "amazon.it": "amazon.it", "amazon.co.uk": "amazon.co.uk",
    "amazon.nl": "amazon.nl", "amazon.pl": "amazon.pl", "amazon.se": "amazon.se",
    "amazon.com.be": "amazon.com.be", "amazon.com.tr": "amazon.com.tr",
};
const KS_PRICE_RATIO = {
    "amazon.es": 1.00, "amazon.de": 1.05, "amazon.fr": 1.03, "amazon.it": 1.02,
    "amazon.co.uk": 1.08, "amazon.nl": 1.01, "amazon.pl": 0.95, "amazon.se": 1.04,
    "amazon.com.be": 1.01, "amazon.com.tr": 0.85,
};

const KS_CATEGORY_MAP = {
    "hogar y cocina": "Hogar y cocina", "hogar & cocina": "Hogar y cocina",
    "hogar, cocina y menaje": "Hogar y cocina",
    "deportes y aire libre": "Deportes y aire libre", "deporte y aire libre": "Deportes y aire libre",
    "electrónica": "Electrónica", "electronica": "Electrónica",
    "juguetes y juegos": "Juguetes y juegos",
    "belleza": "Belleza", "belleza y cuidado personal": "Belleza",
    "mascotas": "Mascotas", "productos para mascotas": "Mascotas",
    "salud y hogar": "Salud y hogar",
    "herramientas y mejoras del hogar": "Herramientas", "herramientas": "Herramientas",
    "jardín": "Jardín", "jardin": "Jardín",
    "ropa": "Ropa", "ropa y accesorios": "Ropa", "moda": "Ropa", "ropa, zapatos y joyería": "Ropa",
    "alimentación": "Alimentación", "alimentación y bebidas": "Alimentación", "alimentacion": "Alimentación",
    "oficina": "Oficina", "oficina y papelería": "Oficina", "papelería": "Oficina",
    "libros": "Libros", "libros en catalán": "Libros", "libros en catalan": "Libros",
    "literatura": "Libros", "novela": "Libros", "infantil y juvenil": "Libros", "comics": "Libros", "cómics": "Libros",
};

function ksNormalizarCategoria(raw) {
    if (!raw) return 'default';
    return KS_CATEGORY_MAP[raw.toLowerCase().trim()] || raw.trim();
}

function ksLogInterp(bsr, puntos, mult) {
    if (!puntos || !bsr || bsr <= 0) return 0;
    if (bsr <= puntos[0][0]) return puntos[0][1] * mult;
    if (bsr >= puntos[puntos.length - 1][0]) return puntos[puntos.length - 1][1] * mult * 0.5;
    for (let i = 0; i < puntos.length - 1; i++) {
        const [b0, s0] = puntos[i];
        const [b1, s1] = puntos[i + 1];
        if (b0 <= bsr && bsr <= b1) {
            const t = (Math.log(bsr) - Math.log(b0)) / (Math.log(b1) - Math.log(b0));
            return Math.exp(Math.log(s0) + t * (Math.log(s1) - Math.log(s0))) * mult;
        }
    }
    return 0;
}

function ksGenerateCurveData(catNorm, mult) {
    const tabla = KS_LOOKUP[catNorm] || KS_LOOKUP['default'];
    // 60 puntos en escala log entre BSR 100 y 500000
    const bsrMin = 100, bsrMax = 500000;
    const points = [];
    for (let i = 0; i <= 60; i++) {
        const t = i / 60;
        const bsr = Math.round(Math.exp(Math.log(bsrMin) + t * (Math.log(bsrMax) - Math.log(bsrMin))));
        const ventas = Math.round(ksLogInterp(bsr, tabla, mult));
        points.push({ x: bsr, y: ventas });
    }
    return points;
}

// ═══════════════════════════════════════════════════════
// Render bloque ventas
// ═══════════════════════════════════════════════════════
function renderVentasBlock(producto, compId) {
    const block = document.getElementById('ks-ventas-block');
    const calibBlock = document.getElementById('ks-calibracion-block');
    if (!block) return;

    const est = producto?.ventas_estimacion;
    const bsr = producto?.bsr;
    const bsrCat = producto?.bsr_categoria;
    const override = producto?.ventas_estimadas_override;

    // Siempre visible — muestra placeholder si no hay datos
    block.style.display = '';
    if (calibBlock) calibBlock.style.display = 'none'; // solo tras verificar

    const mainEl = document.getElementById('ks-ventas-main');
    const nivelBadge = document.getElementById('ks-ventas-nivel-badge');
    const miniContEl = document.getElementById('ks-chart-mini-container');

    if (!bsr && !est && override == null) {
        if (mainEl) mainEl.innerHTML = `<div class="ks-vc__empty">Pulsa <strong>Analizar</strong> para estimar ventas</div>`;
        if (nivelBadge) { nivelBadge.textContent = ''; nivelBadge.className = 'ks-vc__nivel ks-vc__nivel--muted'; }
        if (miniContEl) miniContEl.style.display = 'none';
        if (calibBlock) calibBlock.style.display = 'none';
        renderVentasEuropa(null, null, false);
        return;
    }

    if (miniContEl) miniContEl.style.display = '';
    if (calibBlock) calibBlock.style.display = '';

    if (override != null) {
        if (nivelBadge) { nivelBadge.textContent = 'Tu dato'; nivelBadge.className = 'ks-vc__nivel ks-vc__nivel--green'; }
        if (mainEl) mainEl.innerHTML = `
            <div class="ks-vc__num">${override.toLocaleString('es-ES')}<span>uds/mes</span></div>
            <div class="ks-vc__meta">
                <span class="ks-vc__conf ks-vc__conf--green">Valor personalizado</span>
                ${bsr ? `<span class="ks-vc__bsr-tag">BSR #${bsr.toLocaleString('es-ES')}${bsrCat ? ' · ' + bsrCat : ''}</span>` : ''}
            </div>`;
    } else if (est && est.ventas_estimadas === 0) {
        // Sin datos — el backend no pudo estimar nada
        if (nivelBadge) { nivelBadge.textContent = 'Sin datos'; nivelBadge.className = 'ks-vc__nivel ks-vc__nivel--muted'; }
        if (miniContEl) miniContEl.style.display = 'none';
        if (calibBlock) calibBlock.style.display = 'none';
        if (mainEl) mainEl.innerHTML = `<div class="ks-vc__empty">Pulsa <strong>Analizar</strong> para estimar ventas</div>`;
    } else if (est) {
        const col = est.color || 'red';
        // Etiqueta del nivel de confianza y texto largo del chip
        const nivelLabel = ['','Amazon badge','Historial BSR','Tabla BSR','Calibrado','Sin BSR'][est.nivel] || `Nivel ${est.nivel}`;
        const confChipTexto = col === 'green' ? 'Alta' : col === 'orange' ? 'Media' : 'Baja';
        if (nivelBadge) { nivelBadge.textContent = nivelLabel; nivelBadge.className = `ks-vc__nivel ks-vc__nivel--${col}`; }

        // Aplica factor de calibración personal (localStorage) si existe
        const estAjustado = ksAplicarCalibracionPersonal(est, bsr, bsrCat);

        const progresoHtml = (estAjustado.snapshots_needed > 0) ? `
            <div class="ks-vc__progress">
                Mejora en ${estAjustado.snapshots_needed} verificación${estAjustado.snapshots_needed !== 1 ? 'es' : ''} más (${estAjustado.snapshots_count}/20)
                <div class="ks-vc__progress-bar"><div class="ks-vc__progress-fill" style="width:${Math.round((estAjustado.snapshots_count/20)*100)}%"></div></div>
            </div>` : '';

        // Tooltip con la fuente de la estimación (si el backend la provee)
        const fuenteTooltip = estAjustado.fuente
            ? `<span class="ks-vc__fuente" title="${estAjustado.fuente}">ⓘ ${estAjustado.fuente}</span>`
            : '';

        // Desglose: cómo se ha calculado la estimación (visible al verificar)
        const desglose = estAjustado.desglose || est.desglose;
        const desgloseHtml = (Array.isArray(desglose) && desglose.length)
            ? `<details class="ks-vc__desglose" style="margin-top:6px;font-size:11px;">
                 <summary style="cursor:pointer;color:#6b7280;user-select:none;">Cómo se calcula esta estimación</summary>
                 <table style="width:100%;margin-top:4px;border-collapse:collapse;">
                   ${desglose.map(d => `
                     <tr style="border-top:1px solid #f0f0f0;">
                       <td style="padding:2px 4px;color:#374151;">${d['señal'] ?? ''}</td>
                       <td style="padding:2px 4px;text-align:right;font-weight:600;color:#111827;">${d.valor ?? ''}</td>
                       <td style="padding:2px 4px;text-align:right;color:#9ca3af;">${d.peso ?? ''}</td>
                     </tr>`).join('')}
                 </table>
               </details>`
            : '';

        // Aviso explícito cuando la confianza es baja (nivel 5)
        const avisosBajaConfianza = (estAjustado.nivel === 5)
            ? `<div class="ks-vc__aviso-baja">Estimación orientativa, sin datos suficientes</div>`
            : '';

        // Indicador de calibración personal activa
        const calibPersonalHtml = estAjustado.calibrado_usuario
            ? `<span class="ks-vc__calib-tag">Calibrado por ti</span>`
            : '';

        const numColor = col==='green'?'#1e7e34':col==='orange'?'#b45309':'#b91c1c';
        if (mainEl) mainEl.innerHTML = `
            <div class="ks-vc__rango-principal" style="color:${numColor}">
                Entre <strong>${estAjustado.rango_bajo.toLocaleString('es-ES')}</strong>
                y <strong>${estAjustado.rango_alto.toLocaleString('es-ES')}</strong>
                <span class="ks-vc__rango-unidad">ventas/mes</span>
            </div>
            <div class="ks-vc__num-secundario" style="color:${numColor}">
                ~${estAjustado.ventas_estimadas.toLocaleString('es-ES')}<span>uds/mes estimadas</span>
            </div>
            <div class="ks-vc__meta">
                <span class="ks-vc__conf-chip ks-vc__conf-chip--${col}">${confChipTexto}</span>
                ${calibPersonalHtml}
                ${bsr ? `<span class="ks-vc__bsr-tag">BSR #${bsr.toLocaleString('es-ES')}${bsrCat ? ' · ' + bsrCat : ''}</span>` : '<span class="ks-vc__bsr-tag" style="color:#a1a1aa">Sin BSR</span>'}
            </div>
            ${fuenteTooltip}
            ${avisosBajaConfianza}
            ${desgloseHtml}
            ${progresoHtml}`;
    } else if (bsr) {
        if (nivelBadge) { nivelBadge.textContent = 'BSR'; nivelBadge.className = 'ks-vc__nivel ks-vc__nivel--muted'; }
        if (mainEl) mainEl.innerHTML = `
            <div class="ks-vc__meta">
                <span class="ks-vc__bsr-tag">BSR #${bsr.toLocaleString('es-ES')}${bsrCat ? ' · ' + bsrCat : ''}</span>
            </div>
            <div class="ks-vc__empty">Pulsa <strong>Analizar</strong> para calcular estimación</div>`;
    }

    // Override input
    const overrideInput = document.getElementById('ks-ventas-override-input');
    if (overrideInput && override != null) overrideInput.value = override;
    if (overrideInput && !overrideInput._bsrEventSet) {
        overrideInput._bsrEventSet = true;
        overrideInput.addEventListener('input', () => {
            clearTimeout(ksOverrideDebounce);
            const statusEl = document.getElementById('ks-ventas-override-status');
            ksOverrideDebounce = setTimeout(async () => {
                const val = overrideInput.value.trim();
                const ventas = val === '' ? null : parseInt(val, 10);
                try {
                    const url = `${BACKEND_URL}/comparaciones/${compId}/ventas-estimadas${ventas != null ? '?ventas=' + ventas : ''}`;
                    const r = await fetch(url, { method: 'PUT' });
                    if (r.ok && statusEl) statusEl.textContent = 'Guardado';
                    setTimeout(() => { if (statusEl) statusEl.textContent = ''; }, 2000);
                } catch {}
            }, 800);
        });
    }

    // Mini chart
    const catNorm = ksNormalizarCategoria(bsrCat);
    renderChartMini(est, bsr, catNorm);

    // Click mini → modal
    const miniContainer = document.getElementById('ks-chart-mini-container');
    if (miniContainer && !miniContainer._bsrClickSet) {
        miniContainer._bsrClickSet = true;
        miniContainer.addEventListener('click', () => abrirChartModal('curva', est, bsr, catNorm));
    }

    // Tabla ventas por mercado europeo
    const hasEstimacion = !!(est && est.ventas_estimadas > 0) || override != null;
    const ventasEsBase = override != null ? override : (est?.ventas_estimadas ?? null);
    renderVentasEuropa(bsr, catNorm, hasEstimacion, ventasEsBase);
}

// ═══════════════════════════════════════════════════════
// Keepa — historial de precios por imagen pública
// URL: https://graph.keepa.com/pricehistory.png?asin=XXXX&domain=es&range=180&...
// No requiere API key. El navegador carga la imagen directamente desde keepa.com.
// NOTA: La API de imagen solo soporta: com,co.uk,de,fr,co.jp,ca,it,es,in,com.mx,com.br,com.au,nl
// pl, se, com.be, com.tr → NO tienen imagen pública, solo enlace a keepa.com
// ═══════════════════════════════════════════════════════

// Mapa de marketplace → código de dominio para la URL de imagen (solo mercados soportados)
const KEEPA_DOMAIN_MAP = {
    "amazon.es":     "es",
    "amazon.de":     "de",
    "amazon.fr":     "fr",
    "amazon.it":     "it",
    "amazon.co.uk":  "co.uk",
    "amazon.nl":     "nl",
    "amazon.com":    "com",
};

// Mercados sin soporte de imagen — solo enlace directo a keepa.com
const KEEPA_NO_IMG = new Set(["amazon.pl","amazon.se","amazon.com.be","amazon.com.tr"]);

function ksKeepaUrl(asin, domain, days, width, height) {
    return `https://graph.keepa.com/pricehistory.png?asin=${asin}&domain=${domain}&range=${days}&salesrank=1&amazon=1&new=1&width=${width}&height=${height}`;
}

// Mapeo dominio-texto → ID de producto en keepa.com (para el enlace ↗)
// Fuente: keepa.js getTldByDomain (IDs 1-14 oficiales) + IDs del widget para pl/se/be/tr
const KEEPA_DOMAIN_ID = {
    "com":1,"co.uk":2,"de":3,"fr":4,"co.jp":5,"ca":6,"it":8,"es":9,"in":10,
    "com.mx":11,"com.br":12,"com.au":13,"nl":14,
    "pl":13,"se":14,"com.be":15,"com.tr":12,
};

function ksKeepaLink(asin, mercado) {
    const tld = KEEPA_DOMAIN_MAP[mercado] || mercado.replace('amazon.','');
    const id = KEEPA_DOMAIN_ID[tld] ?? 1;
    return `https://keepa.com/#!product/${id}-${asin}`;
}

let _ksKeepaRenderToken = 0;
let _ksKeepaRetryTimer = null;


function renderKeepa(asin, mercado, days) {
    const block = document.getElementById('ks-keepa-block');
    const body = document.getElementById('ks-keepa-body');
    if (!block || !body) return;

    clearTimeout(_ksKeepaRetryTimer);
    _ksKeepaRenderToken++;
    const token = _ksKeepaRenderToken;

    if (!asin) {
        block.style.display = 'none';
        return;
    }

    // pl, se, com.be, com.tr no tienen imagen en la API pública de Keepa → ocultar bloque
    if (KEEPA_NO_IMG.has(mercado)) {
        block.style.display = 'none';
        return;
    }

    block.style.display = 'flex';

    const domain = KEEPA_DOMAIN_MAP[mercado] || 'es';
    const _days = days || 180;
    const imgUrl = ksKeepaUrl(asin, domain, _days, 800, 200);
    const linkUrl = ksKeepaLink(asin, mercado);

    body.innerHTML = `
        <div class="ks-keepa__img-wrap" title="Clic para ampliar">
            <a href="${linkUrl}" target="_blank" rel="noopener" class="ks-keepa__open-link" title="Ver en Keepa">↗</a>
            <img id="ks-keepa-img" src="${imgUrl}" alt="Historial de precios en Amazon"
                class="ks-keepa__img" data-token="${token}" data-attempt="0">
        </div>`;

    const img = body.querySelector('#ks-keepa-img');
    if (!img) return;

    img.addEventListener('load', () => {
        if (parseInt(img.dataset.token) !== token) return;
        if (img.naturalWidth > 0 && img.naturalWidth < 600) {
            body.innerHTML = '<div class="ks-keepa__no-data">No disponemos del gráfico para este mercado</div>';
        }
    });
    img.addEventListener('error', () => {
        if (parseInt(img.dataset.token) !== token) return;
        body.innerHTML = '<div class="ks-keepa__no-data">No disponemos del gráfico para este mercado</div>';
    });
    img.addEventListener('click', (e) => {
        e.preventDefault();
        ksAbrirKeepaLightbox(asin, domain, _days, linkUrl);
    });
}

function ksAbrirKeepaLightbox(asin, domain, days, linkUrl) {
    const lb = document.getElementById('ks-keepa-lightbox');
    const lbImg = document.getElementById('ks-keepa-lightbox-img');
    const lbLink = document.getElementById('ks-keepa-lightbox-link');
    if (!lb || !lbImg || !lbLink) return;

    // Imagen más grande para el lightbox (ancho hasta 1200px)
    lbImg.src = ksKeepaUrl(asin, domain, days, 1200, 400);
    lbLink.href = linkUrl;
    lb.style.display = 'flex';
    document.body.style.overflow = 'hidden';

    // Cerrar al hacer clic en backdrop o botón cierre
    const cerrar = () => {
        lb.style.display = 'none';
        document.body.style.overflow = '';
    };
    lb.querySelector('.ks-keepa-lightbox__backdrop').onclick = cerrar;
    lb.querySelector('.ks-keepa-lightbox__close').onclick = cerrar;

    // Evitar que el clic sobre el contenido cierre el lightbox
    lb.querySelector('.ks-keepa-lightbox__content').onclick = (e) => e.stopPropagation();

    // Cerrar con Escape
    const escHandler = (e) => { if (e.key === 'Escape') { cerrar(); document.removeEventListener('keydown', escHandler); } };
    document.addEventListener('keydown', escHandler);
}

// Inicializa el selector de período y recarga el gráfico al cambiarlo
function initKeepaControls(asin, mercado) {
    const sel = document.getElementById('ks-keepa-days');
    if (!sel) return;
    sel._keepaAsin = asin;
    sel._keepaMercado = mercado;
    if (sel._keepaSet) return;
    sel._keepaSet = true;
    sel.addEventListener('change', () => renderKeepa(sel._keepaAsin, sel._keepaMercado, parseInt(sel.value, 10)));
}

// ═══════════════════════════════════════════════════════
// Sistema de calibración personal (localStorage)
// Clave: op_calibration_data → [{bsr, categoria, ventas_reales, ventas_estimadas, ts}]
// Con 5+ puntos propios se aplica un factor de corrección por rango de BSR.
// ═══════════════════════════════════════════════════════

const OP_CALIB_KEY = 'op_calibration_data';
const OP_CALIB_MIN_PUNTOS = 5;

// Rangos de BSR para agrupar la calibración personal
const OP_BSR_RANGOS = [
    [1, 999],
    [1000, 4999],
    [5000, 19999],
    [20000, 99999],
    [100000, Infinity],
];

function ksGetCalibracionData() {
    try {
        return JSON.parse(localStorage.getItem(OP_CALIB_KEY) || '[]');
    } catch { return []; }
}

function ksGuardarPuntoCalibracion(bsr, categoria, ventasReales, ventasEstimadas) {
    const datos = ksGetCalibracionData();
    datos.push({ bsr, categoria: categoria || 'default', ventas_reales: ventasReales, ventas_estimadas: ventasEstimadas, ts: Date.now() });
    // Máximo 200 puntos para no saturar localStorage
    if (datos.length > 200) datos.splice(0, datos.length - 200);
    localStorage.setItem(OP_CALIB_KEY, JSON.stringify(datos));
}

function _ksBsrRango(bsr) {
    for (const [lo, hi] of OP_BSR_RANGOS) {
        if (bsr >= lo && bsr <= hi) return `${lo}-${hi}`;
    }
    return 'default';
}

// Devuelve el factor de corrección personal para un BSR dado (o 1.0 si no hay datos suficientes).
function ksFactorCalibracionPersonal(bsr) {
    const datos = ksGetCalibracionData();
    if (datos.length < OP_CALIB_MIN_PUNTOS) return { factor: 1.0, activo: false, n: datos.length };

    const rango = _ksBsrRango(bsr);
    const enRango = datos.filter(d => _ksBsrRango(d.bsr) === rango && d.ventas_estimadas > 0);

    if (enRango.length >= 2) {
        // Factor = promedio(ventas_reales / ventas_estimadas) para el rango
        const ratios = enRango.map(d => d.ventas_reales / d.ventas_estimadas);
        const factor = ratios.reduce((a, b) => a + b, 0) / ratios.length;
        return { factor, activo: true, n: enRango.length };
    }

    // Si no hay suficientes en el rango exacto, usar todos los datos con ≥5 puntos globales
    const ratiosGlobal = datos.filter(d => d.ventas_estimadas > 0).map(d => d.ventas_reales / d.ventas_estimadas);
    if (ratiosGlobal.length >= OP_CALIB_MIN_PUNTOS) {
        const factor = ratiosGlobal.reduce((a, b) => a + b, 0) / ratiosGlobal.length;
        return { factor, activo: true, n: ratiosGlobal.length };
    }

    return { factor: 1.0, activo: false, n: datos.length };
}

// Aplica el factor de calibración personal a un objeto estimación. Devuelve copia ajustada.
function ksAplicarCalibracionPersonal(est, bsr, categoria) {
    if (!est || !bsr) return est;
    const { factor, activo } = ksFactorCalibracionPersonal(bsr);
    if (!activo || Math.abs(factor - 1.0) < 0.05) return est; // sin ajuste significativo

    const ajustado = Object.assign({}, est);
    ajustado.ventas_estimadas = Math.max(1, Math.round(est.ventas_estimadas * factor));
    ajustado.rango_bajo = Math.max(1, Math.round(est.rango_bajo * factor));
    ajustado.rango_alto = Math.max(1, Math.round(est.rango_alto * factor));
    ajustado.calibrado_usuario = true;
    return ajustado;
}

// Inicializa el botón "Corregir estimación" del bloque de ventas.
// Guarda pares {BSR, categoria, ventas_reales} en localStorage.
function initCorregirEstimacionBtn(compId, producto) {
    const btn = document.getElementById('ks-corregir-est-btn');
    if (!btn || btn._corrSet) return;
    btn._corrSet = true;

    const panelEl = document.getElementById('ks-corregir-est-panel');
    btn.addEventListener('click', () => {
        if (panelEl) panelEl.style.display = panelEl.style.display === 'none' ? '' : 'none';
    });

    const guardarBtn = document.getElementById('ks-corregir-est-guardar');
    if (!guardarBtn) return;

    guardarBtn.addEventListener('click', () => {
        const inputEl = document.getElementById('ks-corregir-est-input');
        const msgEl = document.getElementById('ks-corregir-est-msg');
        const val = parseInt(inputEl?.value || '', 10);
        if (!val || val <= 0) {
            if (msgEl) { msgEl.textContent = 'Introduce un número válido'; msgEl.style.color = '#b91c1c'; }
            return;
        }

        const bsr = producto?.bsr || null;
        const cat = producto?.bsr_categoria || 'default';
        const est = producto?.ventas_estimacion;
        const ventasEst = est?.ventas_estimadas || 0;

        ksGuardarPuntoCalibracion(bsr, cat, val, ventasEst);

        const datos = ksGetCalibracionData();
        const faltanParaActivar = Math.max(0, OP_CALIB_MIN_PUNTOS - datos.length);
        if (msgEl) {
            msgEl.style.color = '#1e7e34';
            msgEl.textContent = faltanParaActivar > 0
                ? `Guardado (${datos.length}/${OP_CALIB_MIN_PUNTOS}). Añade ${faltanParaActivar} más para activar la calibración personal.`
                : `Guardado. Calibración personal activa con ${datos.length} punto${datos.length !== 1 ? 's' : ''}.`;
        }
        if (inputEl) inputEl.value = '';

        // Refresca el bloque de ventas con el factor actualizado
        renderVentasBlock(producto, compId);
    });
}

// ═══════════════════════════════════════════════════════
// Tabla ventas por mercado europeo — filas horizontales
// ═══════════════════════════════════════════════════════
function renderVentasEuropa(bsr, catNorm, hasEstimacion, ventasEsBase) {
    const bodyEl = document.getElementById('ks-ventas-europa-body');
    if (!bodyEl) return;

    // Sin BSR y sin estimación real → mostrar filas con 0 y nota de Analizar
    if (!bsr && (ventasEsBase == null || ventasEsBase <= 0)) {
        hasEstimacion = false;
    }

    const markets = Object.entries(KS_MARKET_MULTIPLIERS);
    let vals;
    if (bsr) {
        // Tenemos BSR: calcular con la curva logarítmica
        const tabla = KS_LOOKUP[catNorm] || KS_LOOKUP['default'];
        vals = markets.map(([, m]) => Math.round(ksLogInterp(bsr, tabla, m.mult)));
    } else if (hasEstimacion && ventasEsBase) {
        // ventasEsBase ya está en unidades amazon.es (mult=1.0), aplicar relativo directo
        vals = markets.map(([, m]) => Math.round(ventasEsBase * m.mult));
    } else {
        vals = markets.map(() => 0);
    }
    const maxV = Math.max(...vals, 1);

    let html = '<div class="ks-ve__rows">';
    markets.forEach(([key, m], i) => {
        const v = vals[i];
        const pct = Math.max(2, Math.round((v / maxV) * 100));
        const numHtml = `<span class="ks-ve__row-num">${v.toLocaleString('es-ES')}</span>`;
        html += `<div class="ks-ve__row">
            <span class="ks-ve__row-flag">${m.flag}</span>
            <label class="ks-ve__row-label">
                <input type="checkbox" class="ks-ve-chk" data-market="${key}" data-ventas="${v}" ${hasEstimacion ? 'checked' : ''}>
                ${m.label}
            </label>
            <div class="ks-ve__row-track"><div class="ks-ve__row-fill ${m.barClass}" style="width:${hasEstimacion ? pct : 0}%"></div></div>
            ${numHtml}
        </div>`;
    });
    html += '</div>';

    if (!hasEstimacion) {
        html += `<div class="ks-ve__empty-state" style="padding:6px 12px 10px;text-align:left;">Pulsa <strong>Analizar</strong> para calcular las ventas estimadas</div>`;
    }

    bodyEl.innerHTML = html;
    bodyEl.querySelectorAll('.ks-ve-chk').forEach(chk =>
        chk.addEventListener('change', () => recalcRentabilidadMensual()));
    recalcRentabilidadMensual();
}

// ═══════════════════════════════════════════════════════
// Mini gráfica
// ═══════════════════════════════════════════════════════
function renderChartMini(estimacion, bsr, catNorm) {
    const canvas = document.getElementById('ks-chart-mini');
    if (!canvas) return;

    if (ksChartMiniInstance) { ksChartMiniInstance.destroy(); ksChartMiniInstance = null; }

    const curveData = ksGenerateCurveData(catNorm, KS_MARKET_MULT);

    const datasets = [
        {
            data: curveData,
            borderColor: '#1976d2',
            borderWidth: 1.5,
            pointRadius: 0,
            fill: false,
            tension: 0.3,
        },
    ];

    if (bsr && estimacion) {
        datasets.push({
            data: [{ x: bsr, y: estimacion.ventas_estimadas }],
            borderColor: '#ff9800',
            backgroundColor: '#ff9800',
            pointRadius: 5,
            pointHoverRadius: 7,
            showLine: false,
        });
    }

    ksChartMiniInstance = new Chart(canvas, {
        type: 'line',
        data: { datasets },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            animation: false,
            plugins: { legend: { display: false }, tooltip: { enabled: false } },
            scales: {
                x: { type: 'logarithmic', display: false },
                y: { display: false },
            },
        },
    });
}

// ═══════════════════════════════════════════════════════
// Modal gráfica expandida
// ═══════════════════════════════════════════════════════
function abrirChartModal(tab, estimacion, bsr, catNorm) {
    const modal = document.getElementById('ks-chart-modal');
    if (!modal) return;
    modal.style.display = 'flex';
    ksCurrentTab = tab;
    renderChartFull(tab, estimacion, bsr, catNorm);

    // Tabs
    document.getElementById('tab-curva')?.addEventListener('click', () => {
        ksCurrentTab = 'curva';
        document.getElementById('tab-curva')?.classList.add('ks-tab-active');
        document.getElementById('tab-historial')?.classList.remove('ks-tab-active');
        renderChartFull('curva', estimacion, bsr, catNorm);
    }, { once: false });

    document.getElementById('tab-historial')?.addEventListener('click', () => {
        ksCurrentTab = 'historial';
        document.getElementById('tab-historial')?.classList.add('ks-tab-active');
        document.getElementById('tab-curva')?.classList.remove('ks-tab-active');
        renderChartFull('historial', estimacion, bsr, catNorm);
    }, { once: false });

    // Cerrar
    document.getElementById('ks-chart-close')?.addEventListener('click', () => {
        modal.style.display = 'none';
    }, { once: false });

    modal.addEventListener('click', (ev) => {
        if (ev.target === modal) modal.style.display = 'none';
    });
}

function renderChartFull(tab, estimacion, bsr, catNorm) {
    const canvas = document.getElementById('ks-chart-full');
    const infoEl = document.getElementById('ks-chart-modal-info');
    if (!canvas) return;

    if (ksChartFullInstance) { ksChartFullInstance.destroy(); ksChartFullInstance = null; }

    if (tab === 'curva') {
        const curveData = ksGenerateCurveData(catNorm, KS_MARKET_MULT);
        // Área ±25%
        const areaHigh = curveData.map(p => ({ x: p.x, y: Math.round(p.y * 1.25) }));
        const areaLow = curveData.map(p => ({ x: p.x, y: Math.round(p.y * 0.75) }));

        const datasets = [
            {
                label: 'Rango ±25%',
                data: areaHigh,
                borderColor: 'transparent',
                backgroundColor: 'rgba(25,118,210,0.1)',
                fill: '+1',
                pointRadius: 0,
                tension: 0.3,
            },
            {
                label: 'Rango bajo',
                data: areaLow,
                borderColor: 'transparent',
                backgroundColor: 'rgba(25,118,210,0.1)',
                fill: false,
                pointRadius: 0,
                tension: 0.3,
            },
            {
                label: `Curva ${catNorm}`,
                data: curveData,
                borderColor: '#1976d2',
                borderWidth: 2,
                pointRadius: 0,
                fill: false,
                tension: 0.3,
            },
        ];

        if (bsr && estimacion) {
            datasets.push({
                label: 'Este producto',
                data: [{ x: bsr, y: estimacion.ventas_estimadas }],
                borderColor: '#ff9800',
                backgroundColor: '#ff9800',
                pointRadius: 7,
                showLine: false,
            });
        }

        ksChartFullInstance = new Chart(canvas, {
            type: 'line',
            data: { datasets },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: { display: true, position: 'top', labels: { font: { size: 11 } } },
                    tooltip: {
                        callbacks: {
                            title: (items) => `BSR #${Math.round(items[0].parsed.x).toLocaleString('es-ES')}`,
                            label: (item) => ` ~${Math.round(item.parsed.y).toLocaleString('es-ES')} ventas/mes`,
                        },
                    },
                },
                scales: {
                    x: { type: 'logarithmic', title: { display: true, text: 'BSR' } },
                    y: { title: { display: true, text: 'Ventas/mes' } },
                },
            },
        });

        if (infoEl) infoEl.textContent = `Categoría: ${catNorm} · Mercado: amazon.es (×${KS_MARKET_MULT})`;

    } else {
        // Historial BSR
        const hist = ksCurrentBsrHistorial;
        if (!hist || hist.length < 2) {
            if (infoEl) infoEl.textContent = 'Sin suficientes snapshots (mínimo 2 verificaciones)';
            ksChartFullInstance = new Chart(canvas, {
                type: 'line',
                data: { datasets: [] },
                options: { responsive: true, maintainAspectRatio: false },
            });
            return;
        }

        const labels = hist.map(h => new Date(h.fecha).toLocaleDateString('es-ES'));
        const bsrValues = hist.map(h => h.bsr);

        const drops = bsrValues.map((v, i) => (i > 0 && v < bsrValues[i - 1] ? v : null));

        ksChartFullInstance = new Chart(canvas, {
            type: 'line',
            data: {
                labels,
                datasets: [
                    {
                        label: 'BSR',
                        data: bsrValues,
                        borderColor: '#1976d2',
                        backgroundColor: 'rgba(25,118,210,0.05)',
                        borderWidth: 2,
                        pointRadius: 3,
                        fill: true,
                        tension: 0.3,
                    },
                    {
                        label: 'Drops (venta)',
                        data: drops,
                        borderColor: '#f44336',
                        backgroundColor: '#f44336',
                        pointRadius: 6,
                        showLine: false,
                    },
                ],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                scales: {
                    y: {
                        reverse: true,
                        title: { display: true, text: 'BSR (menor = mejor)' },
                    },
                },
                plugins: {
                    tooltip: {
                        callbacks: {
                            label: (item) => ` BSR #${item.parsed.y?.toLocaleString('es-ES')}`,
                        },
                    },
                },
            },
        });

        const minBsr = Math.min(...bsrValues);
        if (infoEl) infoEl.textContent = `Mínimo BSR registrado: #${minBsr.toLocaleString('es-ES')} (${hist.length} observaciones)`;
    }
}

// ═══════════════════════════════════════════════════════
// Calibración
// ═══════════════════════════════════════════════════════
function initCalibrarBtn(compId) {
    const btn = document.getElementById('ks-calibrar-btn');
    if (!btn || btn._bsrCalSet) return;
    btn._bsrCalSet = true;

    btn.addEventListener('click', async () => {
        const input = document.getElementById('ks-ventas-reales-input');
        const fuente = document.getElementById('ks-ventas-fuente')?.value || 'usuario_manual';
        const resultEl = document.getElementById('ks-calibracion-resultado');
        const val = parseInt(input?.value || '', 10);
        if (!val || val <= 0) { showError('Introduce un número de ventas válido'); return; }

        try {
            const r = await fetch(`${BACKEND_URL}/comparaciones/${compId}/calibrar-ventas?ventas_reales=${val}&fuente=${fuente}`, { method: 'POST' });
            if (!r.ok) {
            let errMsg = `HTTP ${r.status}`;
            try {
                const errData = await r.json();
                if (errData.detail) errMsg = errData.detail;
            } catch(e){}
            throw new Error(errMsg);
        }
            const data = await r.json();
            if (resultEl) {
                resultEl.textContent = `Guardado. Con ${data.num_calibraciones} aportaciones, la estimación mejora progresivamente.`;
                resultEl.style.display = '';
            }
            if (input) input.value = '';
        } catch (e) {
            showError(`Error guardando calibración: ${e.message}`);
        }
    });
}
