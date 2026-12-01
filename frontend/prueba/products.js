// products.js - Gestión de productos rentables con datos reales

// Usar BACKEND_URL global si existe, si no, declarar aquí
if (typeof BACKEND_URL === 'undefined') {
    // Por defecto, usar el proxy del frontend (Nginx) hacia el backend
    window.BACKEND_URL = '/api';
}

console.log('Backend URL (Products):', BACKEND_URL);
let productosRentables = [];
let todosProductosRentables = []; // backup completo para filtrado
let proveedorActivoBuscador = '';
let filtroPaisProveedor = 'todos';
let sellerAccountName = null;
let userAmazonExtraCommission = false;
let filtroAsin = '';
let filtroIsbn = '';
let filtroMercados = new Set(); // Set de mercados EXCLUIDOS — vacío = sin exclusiones
let filtroPrecioMin = null;
let filtroPrecioMax = null;
let filtroRoiMin = null;
let filtroRoiMax = null;
let filtroProfitMin = null;
let filtroProfitMax = null;
let filtroVentasMin = null;
let filtroVentasMax = null;
let filtroNombre = '';
let buscadorIniciado = false;
let indiceActual = 0;

// Último estado conocido del backend (para detectar nuevos productos)
let totalRentablesBackend = 0;
let ultimoIdRentable = null;

// Paginación / carga incremental
const PAGE_SIZE = 100;
let offsetSiguiente = 0;
let hayMasProductos = true;
let cargandoMas = false;

// Proveedores conocidos global (ahora almacena objetos con información rica)
const proveedoresConocidos = new Map();
proveedoresConocidos.set('carrefour.es', { dominio: 'carrefour.es', nombre: 'Carrefour' });
proveedoresConocidos.set('pccomponentes.com', { dominio: 'pccomponentes.com', nombre: 'PcComponentes' });

// Estructura para almacenar cambios de precio (editados manualmente por el usuario)
let preciosProveedorActualizados = {};
let preciosAmazonActualizados = {};

// Mercado activo en las banderas (afecta al precio mostrado para rentabilidad)
let mercadoActivoKey = 'amazon.es';

// Cache de historial de precios por comparación (para el Buscador)
const ksHistorialCache = {};
let ksHistorialReqSeq = 0;

// Polling para productos nuevos sin datos de price-check todavía
let _ksPollTimer = null;
let _ksPollProductId = null;

// ─── Persistencia de estado entre páginas ─────────────────────────────────────
const _KS_STATE_KEY = 'ks_buscador_estado';

function _guardarEstado() {
    if (!buscadorIniciado || todosProductosRentables.length === 0) return;
    try {
        sessionStorage.setItem(_KS_STATE_KEY, JSON.stringify({
            productos: todosProductosRentables,
            indice: indiceActual,
            offset: offsetSiguiente,
            hayMas: hayMasProductos,
            total: totalRentablesBackend,
            ultimoId: ultimoIdRentable,
            proveedor: proveedorActivoBuscador,
            pais: filtroPaisProveedor,
            nombre: filtroNombre,
            asin: filtroAsin,
            isbn: filtroIsbn,
            mercados: [...filtroMercados],
            precioMin: filtroPrecioMin,
            precioMax: filtroPrecioMax,
            roiMin: filtroRoiMin,
            roiMax: filtroRoiMax,
            profitMin: filtroProfitMin,
            profitMax: filtroProfitMax,
            ventasMin: filtroVentasMin,
            ventasMax: filtroVentasMax,
            mercado: mercadoActivoKey,
        }));
    } catch (_) {}
}

function _restaurarEstado() {
    try {
        const raw = sessionStorage.getItem(_KS_STATE_KEY);
        if (!raw) return false;
        const s = JSON.parse(raw);
        if (!Array.isArray(s.productos) || s.productos.length === 0) return false;

        todosProductosRentables = s.productos;
        indiceActual            = typeof s.indice === 'number' ? s.indice : 0;
        offsetSiguiente         = typeof s.offset === 'number' ? s.offset : s.productos.length;
        hayMasProductos         = !!s.hayMas;
        totalRentablesBackend   = typeof s.total === 'number' ? s.total : s.productos.length;
        ultimoIdRentable        = s.ultimoId ?? null;
        proveedorActivoBuscador = s.proveedor || '';
        filtroPaisProveedor     = s.pais || 'todos';
        filtroNombre            = s.nombre || '';
        filtroAsin              = s.asin || '';
        filtroIsbn              = s.isbn || '';
        filtroMercados          = new Set(Array.isArray(s.mercados) ? s.mercados : []);
        filtroPrecioMin         = s.precioMin ?? null;
        filtroPrecioMax         = s.precioMax ?? null;
        filtroRoiMin            = s.roiMin ?? null;
        filtroRoiMax            = s.roiMax ?? null;
        filtroProfitMin         = s.profitMin ?? null;
        filtroProfitMax         = s.profitMax ?? null;
        filtroVentasMin         = s.ventasMin ?? null;
        filtroVentasMax         = s.ventasMax ?? null;
        mercadoActivoKey        = s.mercado || 'amazon.es';

        buscadorIniciado = true;
        productosRentables = aplicarFiltrosArray(todosProductosRentables);

        // Restaurar campos del formulario de filtros
        const _set = (id, val) => { const el = document.getElementById(id); if (el && val != null) el.value = val; };
        _set('ks-buscador-prov',       proveedorActivoBuscador);
        _set('ks-buscador-pais',       filtroPaisProveedor);
        _set('ks-buscador-nombre',     filtroNombre);
        _set('ks-buscador-asin',       filtroAsin);
        _set('ks-buscador-isbn',       filtroIsbn);
        _syncVentaEnCheckboxes();
        _set('ks-precio-min',          filtroNombre !== '' ? filtroPrecioMin : (filtroPrecioMin ?? ''));
        _set('ks-precio-max',          filtroPrecioMax ?? '');
        _set('ks-buscador-roi',        filtroRoiMin ?? '');
        _set('ks-buscador-roi-max',    filtroRoiMax ?? '');
        _set('ks-buscador-profit',     filtroProfitMin ?? '');
        _set('ks-buscador-profit-max', filtroProfitMax ?? '');
        _set('ks-buscador-ventas',     filtroVentasMin ?? '');
        _set('ks-buscador-ventas-max', filtroVentasMax ?? '');

        return true;
    } catch (_) { return false; }
}

// Guardar estado justo antes de abandonar la página
document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') _guardarEstado(); });
window.addEventListener('pagehide', _guardarEstado);
// ──────────────────────────────────────────────────────────────────────────────

document.addEventListener('DOMContentLoaded', function() {
    mostrarMensajeInicial();
    initNavMoveTabs();

    // Cargar datos del usuario: seller, plan, role — luego cargar proveedores con contexto de auth
    if (window.KS_AUTH && typeof window.KS_AUTH.me === 'function') {
        window.KS_AUTH.me().then(me => {
            sellerAccountName = me?.seller_account_name || null;
            userAmazonExtraCommission = !!me?.amazon_extra_commission;
            const btnDisp = document.getElementById('btn-comprobador-venta');
            if (btnDisp && sellerAccountName) {
                btnDisp.title = `Ver vendedores en Amazon (busca tu tienda: "${sellerAccountName}")`;
            }
            if (!window._ksPlan) window._ksPlan = (me?.plan || 'starter').toLowerCase();
            if (!window._ksRole) window._ksRole = (me?.role || '').toLowerCase();
            if (window._ksIsSuperuser === undefined) window._ksIsSuperuser = !!(me?.is_superuser);
            // Moneda y mercado por defecto según región del perfil
            if (me?.country) {
                const _c = me.country.toLowerCase();
                const _COUNTRY_MARKET = { es:'amazon.es', de:'amazon.de', fr:'amazon.fr', it:'amazon.it', uk:'amazon.co.uk', nl:'amazon.nl', pl:'amazon.pl', se:'amazon.se', be:'amazon.com.be', tr:'amazon.com.tr', pt:'amazon.es' };
                const _COUNTRY_CURR = { uk:'uk', pl:'pl', se:'se', tr:'tr' };
                window._ksUserCurrKey = _COUNTRY_CURR[_c] || 'default';
                if (!sessionStorage.getItem('ks_mercado_activo')) {
                    const _mktPerfil = _COUNTRY_MARKET[_c];
                    if (_mktPerfil) mercadoActivoKey = _mktPerfil;
                }
            }
            _cargarProveedores();
        }).catch(() => { _cargarProveedores(); });
    } else {
        _cargarProveedores();
    }

    function _cargarProveedores() {
        const api = window.KS_AUTH;
        const fetchFn = (api && typeof api.authFetch === 'function')
            ? (url) => api.authFetch(url)
            : (url) => fetch(url);

        fetchFn(`${BACKEND_URL}/links/proveedores`)
            .then(res => res.json())
            .then(data => {
                if (data.proveedores && Array.isArray(data.proveedores)) {
                    data.proveedores.forEach(p => {
                        if (typeof p === 'string') {
                            if (!proveedoresConocidos.has(p)) {
                                proveedoresConocidos.set(p, { dominio: p, nombre: p });
                            }
                        } else if (p && p.dominio) {
                            proveedoresConocidos.set(p.dominio, {
                                dominio: p.dominio,
                                nombre: p.nombre || p.dominio,
                                logo_url: p.logo_url,
                                region: p.region || ''
                            });
                        }
                    });
                    window._ksProveedoresTodos = data.country_filter === 'todos';
                    // Pre-seleccionar país del perfil si el usuario no ha cambiado el selector
                    if (data.country_filter && data.country_filter !== 'todos' && filtroPaisProveedor === 'todos') {
                        filtroPaisProveedor = data.country_filter;
                        const paisSel = document.getElementById('ks-buscador-pais');
                        if (paisSel) paisSel.value = data.country_filter;
                    }
                    syncBuscadorProveedorOptions();
                }
                // Intentar restaurar estado después de poblar proveedores
                if (_restaurarEstado()) {
                    syncBuscadorProveedorOptions();
                    mostrarProductoActual();
                    actualizarIndicador();
                    actualizarEstadoBotones();
                    actualizarBadgeFiltros();
                }
            })
            .catch(e => console.warn('No se pudo cargar la lista de proveedores:', e));
    }

    // Filtros del buscador — solo actualizan la variable, no disparan búsqueda
    document.getElementById('ks-buscador-pais')?.addEventListener('change', (e) => {
        filtroPaisProveedor = e.target.value || 'todos';
        // Al cambiar país, resetear proveedor y repoblar el selector
        proveedorActivoBuscador = '';
        syncBuscadorProveedorOptions();
    });
    document.getElementById('ks-buscador-prov')?.addEventListener('change', (e) => {
        e.preventDefault();
        proveedorActivoBuscador = e.target.value;
        // El filtro se aplica al pulsar Buscar; cambiar el dropdown no recarga
    });
    document.getElementById('ks-buscador-nombre')?.addEventListener('input', (e) => {
        filtroNombre = e.target.value.trim().toLowerCase();
    });
    document.getElementById('ks-buscador-asin')?.addEventListener('input', (e) => {
        filtroAsin = e.target.value.trim().toUpperCase();
    });
    document.getElementById('ks-buscador-isbn')?.addEventListener('input', (e) => {
        filtroIsbn = e.target.value.trim();
    });
    // Venta en: dropdown en body con position:fixed para escapar overflow:hidden
    const _ventaenBtn = document.getElementById('ks-ventaen-btn');
    const _ventaenDrop = document.getElementById('ks-ventaen-dropdown');
    if (_ventaenBtn && _ventaenDrop) {
        let _ventaenOpen = false;

        function _abrirVentaen() {
            const r = _ventaenBtn.getBoundingClientRect();
            _ventaenDrop.style.top  = (r.bottom + 4) + 'px';
            _ventaenDrop.style.left = r.left + 'px';
            _ventaenDrop.style.display = 'block';
            _ventaenOpen = true;
        }
        function _cerrarVentaen() {
            _ventaenDrop.style.display = 'none';
            _ventaenOpen = false;
        }

        // mousedown para abrir: se ejecuta antes del click de document
        _ventaenBtn.addEventListener('mousedown', (e) => {
            e.preventDefault(); // evita blur en inputs
            if (_ventaenOpen) {
                _cerrarVentaen();
            } else {
                _abrirVentaen();
            }
        });

        _ventaenDrop.addEventListener('change', () => {
            filtroMercados = new Set(
                [..._ventaenDrop.querySelectorAll('input[name="ventaen"]:checked')].map(el => el.value)
            );
            _syncVentaEnBtn();
        });

        // Cerrar al hacer click fuera
        document.addEventListener('click', (e) => {
            if (_ventaenOpen && !_ventaenBtn.contains(e.target) && !_ventaenDrop.contains(e.target)) {
                _cerrarVentaen();
            }
        });

        // Reposicionar si se hace scroll o resize mientras está abierto
        const _reposVentaen = () => {
            if (!_ventaenOpen) return;
            const r = _ventaenBtn.getBoundingClientRect();
            _ventaenDrop.style.top  = (r.bottom + 4) + 'px';
            _ventaenDrop.style.left = r.left + 'px';
        };
        window.addEventListener('scroll', _reposVentaen, true);
        window.addEventListener('resize', _reposVentaen);
    }
    document.getElementById('ks-precio-min')?.addEventListener('input', (e) => {
        filtroPrecioMin = e.target.value !== '' ? Number(e.target.value) : null;
    });
    document.getElementById('ks-precio-max')?.addEventListener('input', (e) => {
        filtroPrecioMax = e.target.value !== '' ? Number(e.target.value) : null;
    });
    document.getElementById('ks-buscador-roi')?.addEventListener('input', (e) => {
        filtroRoiMin = e.target.value !== '' ? Number(e.target.value) : null;
    });
    document.getElementById('ks-buscador-roi-max')?.addEventListener('input', (e) => {
        filtroRoiMax = e.target.value !== '' ? Number(e.target.value) : null;
    });
    document.getElementById('ks-buscador-profit')?.addEventListener('input', (e) => {
        filtroProfitMin = e.target.value !== '' ? Number(e.target.value) : null;
    });
    document.getElementById('ks-buscador-profit-max')?.addEventListener('input', (e) => {
        filtroProfitMax = e.target.value !== '' ? Number(e.target.value) : null;
    });
    document.getElementById('ks-buscador-ventas')?.addEventListener('input', (e) => {
        filtroVentasMin = e.target.value !== '' ? Number(e.target.value) : null;
    });
    document.getElementById('ks-buscador-ventas-max')?.addEventListener('input', (e) => {
        filtroVentasMax = e.target.value !== '' ? Number(e.target.value) : null;
    });
    document.getElementById('ks-btn-buscar')?.addEventListener('click', buscarProductos);
    
    // Event listeners para botones
    document.getElementById('btn-siguiente')?.addEventListener('click', mostrarSiguiente);
    document.getElementById('btn-anterior')?.addEventListener('click', mostrarAnterior);
    document.getElementById('btn-eliminar')?.addEventListener('click', rechazarProducto);
    document.getElementById('btn-agregar-fba')?.addEventListener('click', () => mostrarModalPrecioVenta('fba'));
    document.getElementById('btn-agregar-fbm')?.addEventListener('click', () => mostrarModalPrecioVenta('dropshipping'));
    document.getElementById('btn-guardar')?.addEventListener('click', toggleGuardadoActual);
    document.getElementById('btn-verificar')?.addEventListener('click', verificarProductoActual);
    document.getElementById('btn-comprobador-venta')?.addEventListener('click', abrirDisponibilidadSellerCentral);
    // Las banderas se renderizan dinámicamente en mostrarProductoActual; no hay select fijo
    
    // Event listeners para actualización de precios (proveedor y amazon)
    document.getElementById('precio-proveedor-actualizado')?.addEventListener('input', actualizarRentabilidad);
    document.getElementById('precio-amazon-actualizado')?.addEventListener('input', actualizarRentabilidad);
    
});

// ── Moneda del usuario ────────────────────────────────────────────────────────
// Tasas: 1 EUR = X moneda local.  uk≈0.855  pl≈4.29  se≈11.36  tr≈37
const _KS_RATES = { uk: 1/1.17, pl: 1/0.233, se: 1/0.088, tr: 1/0.027 };
// Mercados con moneda distinta al EUR y su clave de tasa
const _KS_MKT_RATE_KEY = { 'amazon.co.uk':'uk', 'amazon.pl':'pl', 'amazon.se':'se', 'amazon.com.tr':'tr' };
const _KS_CURRENCY_SYM = { uk:'£', pl:'zł', se:'kr', tr:'₺', default:'€' };
const _KS_CURRENCY_DECIMALS = { se:0, tr:0 };

function _userCurrKey() { return window._ksUserCurrKey || 'default'; }

// EUR → moneda del usuario (multiplica por la tasa)
function eurToUser(v) {
    const k = _userCurrKey();
    const rate = _KS_RATES[k];
    return rate ? (Number(v) || 0) * rate : (Number(v) || 0);
}

// Formatea un valor en EUR a la moneda del usuario con símbolo
function fmtEUR(v) {
    const k = _userCurrKey();
    const sym = _KS_CURRENCY_SYM[k] || '€';
    const dec = _KS_CURRENCY_DECIMALS[k] ?? 2;
    return `${sym}${eurToUser(v).toFixed(dec)}`;
}

// Precio en moneda local de un mercado → EUR → moneda del usuario
function fmtMarketPrice(precio, marketKey) {
    const srcKey = _KS_MKT_RATE_KEY[marketKey];
    const srcRate = srcKey ? _KS_RATES[srcKey] : null;
    // local → EUR: divide por la tasa (rate = 1EUR en moneda local)
    const eur = srcRate ? (Number(precio) || 0) / srcRate : (Number(precio) || 0);
    return fmtEUR(eur);
}

function fmtFechaHora(iso) {
    if (!iso) return '-';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '-';
    return d.toLocaleString('es-ES', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function extractAsin(url) {
    if (!url) return '';
    const m = String(url).match(/\b([A-Z0-9]{10})\b/);
    return m ? m[1] : '';
}

function abrirDisponibilidadSellerCentral() {
    if (!Array.isArray(productosRentables) || productosRentables.length === 0) return;
    const producto = productosRentables[indiceActual];
    const asinVal = extractAsin(producto?.url_amazon);
    if (!asinVal) {
        alert('No se pudo extraer el ASIN de la URL de Amazon.');
        return;
    }
    const url = sellerAccountName
        ? `https://www.amazon.es/gp/offer-listing/${asinVal}/ref=dp_olp_all_mbc`
        : `https://sellercentral-europe.amazon.com/product-search/search?query=${asinVal}&ref=xx_catadd_favb_xx`;
    window.open(url, '_blank');
}

function renderPriceHistory(hist) {
    const container = document.getElementById('ks-price-history');
    const tbody = document.getElementById('ks-history-body');
    if (!container || !tbody) return;

    if (!hist || !Array.isArray(hist) || hist.length === 0) {
        container.style.display = 'none';
        tbody.innerHTML = '';
        return;
    }

    container.style.display = '';
    tbody.innerHTML = '';

    function mkCell(disponible, mktKey, precio) {
        const td = document.createElement('td');
        if (disponible === false) {
            td.innerHTML = '<span class="no-disponible">No disp.</span>';
        } else if (precio != null) {
            td.textContent = fmtMarketPrice(precio, mktKey);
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

        tr.appendChild(mkCell(entry.amazon_disponible === false ? false : null, 'amazon.es',     entry.precio_amazon));
        tr.appendChild(mkCell(entry.available_de    === false ? false : null, 'amazon.de',     entry.precio_de));
        tr.appendChild(mkCell(entry.available_fr    === false ? false : null, 'amazon.fr',     entry.precio_fr));
        tr.appendChild(mkCell(entry.available_it    === false ? false : null, 'amazon.it',     entry.precio_it));
        tr.appendChild(mkCell(entry.available_uk    === false ? false : null, 'amazon.co.uk',  entry.precio_uk));
        tr.appendChild(mkCell(entry.available_nl    === false ? false : null, 'amazon.nl',     entry.precio_nl));
        tr.appendChild(mkCell(entry.available_pl    === false ? false : null, 'amazon.pl',     entry.precio_pl));
        tr.appendChild(mkCell(entry.available_se    === false ? false : null, 'amazon.se',     entry.precio_se));
        tr.appendChild(mkCell(entry.available_be    === false ? false : null, 'amazon.com.be', entry.precio_be));
        tr.appendChild(mkCell(entry.available_tr    === false ? false : null, 'amazon.com.tr', entry.precio_tr));

        tbody.appendChild(tr);
    }
}

function clearPriceHistory() {
    renderPriceHistory(null);
}

async function loadAndRenderPriceHistory(producto) {
    const id = producto?.id;
    if (id == null) {
        clearPriceHistory();
        return;
    }

    // Cancelar cualquier fetch en vuelo de otro producto
    const reqId = ++ksHistorialReqSeq;

    // Si ya vino con el payload (por si en el futuro se añade), úsalo.
    if (Array.isArray(producto.historial_precios) && producto.historial_precios.length > 0) {
        renderPriceHistory(producto.historial_precios);
        return;
    }

    // Cache
    if (Array.isArray(ksHistorialCache[id]) && ksHistorialCache[id].length > 0) {
        renderPriceHistory(ksHistorialCache[id]);
        return;
    }

    // Limpiar historial anterior mientras carga el del nuevo producto
    clearPriceHistory();

    try {
        const res = await fetch(`${BACKEND_URL}/comparaciones/${encodeURIComponent(id)}`);
        if (!res.ok) {
            let errMsg = `HTTP ${res.status}`;
            try {
                const errData = await res.json();
                if (errData.detail) errMsg = errData.detail;
            } catch(e){}
            throw new Error(errMsg);
        }
        const data = await res.json();

        const hist = Array.isArray(data?.historial_precios) ? data.historial_precios : [];

        // Siempre guardar en cache aunque el reqId ya no sea el activo —
        // el dato es válido para este producto y evita un fetch extra la próxima vez.
        if (hist.length > 0) ksHistorialCache[id] = hist;

        // Solo renderizar si este request sigue siendo el más reciente
        if (reqId !== ksHistorialReqSeq) return;

        renderPriceHistory(hist);

        // Actualizar banderas de mercado con los datos persistidos del último análisis
        if (data?.precios_mercados || data?.disponibilidad_mercados) {
            if (data.precios_mercados) producto.precios_mercados = data.precios_mercados;
            if (data.disponibilidad_mercados) producto.disponibilidad_mercados = data.disponibilidad_mercados;
            _renderMktFlags(producto, _getProductMainMarket(producto));
        }
    } catch (e) {
        if (reqId !== ksHistorialReqSeq) return;
        console.warn('No se pudo cargar historial de precios:', e);
        clearPriceHistory();
    }
}

function isAvailableFlag(v) {
    return v !== false;
}

function setDisponibilidadUI({ amazonAvail, provAvail }) {
    const az = document.getElementById('amazon-disponibilidad');
    if (az) az.textContent = amazonAvail ? 'Disponible' : 'No disponible';

    const pr = document.getElementById('proveedor-disponibilidad');
    if (pr) pr.textContent = provAvail ? 'Disponible' : 'No disponible';
}

function confirmEliminarUltimoEnTabla() {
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

async function cleanupCrossSections(comparacionId) {
    try {
        window.KS_GUARDADOS?.remove?.(comparacionId);
    } catch {}

    // Best-effort: si estaba en FBA/FBM, quitarlo.
    await ksTryDeleteFromLista('fba', comparacionId);
    await ksTryDeleteFromLista('fbm', comparacionId);
}

async function verificarProductoActual() {
    if (!Array.isArray(productosRentables) || productosRentables.length === 0) return;
    const producto = productosRentables[indiceActual];
    if (!producto?.id) return;

    const btn = document.getElementById('btn-verificar');
    const label = btn?.querySelector?.('.btn-texto') || btn;

    if (btn) btn.disabled = true;
    if (label) label.textContent = "Analizando…";
    mostrarMensaje('Analizando producto…', 'info');

    try {
        const _afetch = window.KS_AUTH?.authFetch ?? fetch;
        const res = await _afetch(`${BACKEND_URL}/comparaciones/${encodeURIComponent(producto.id)}/comprobar-precios`, {
            method: 'POST'
        });
        if (!res.ok) {
            let errMsg = `HTTP ${res.status}`;
            try {
                const errData = await res.json();
                if (errData.detail) errMsg = errData.detail;
            } catch(e){}
            if (res.status === 429) {
                mostrarMensaje('Ya se analizó este producto hoy. Inténtalo mañana (o pide acceso admin).', 'warning');
                return;
            }
            throw new Error(errMsg);
        }
        const data = await res.json();

        // Actualizar modelo local con lo que venga del backend
        const comp = data?.comparacion || {};

        const amazonAvail = data?.amazon ? isAvailableFlag(data.amazon.available) : isAvailableFlag(comp.amazon_available ?? producto.amazon_available);
        const provAvail = data?.proveedor ? isAvailableFlag(data.proveedor.available) : isAvailableFlag(comp.proveedor_available ?? producto.proveedor_available);

        const next = {
            ...producto,
            ...comp,
            amazon_available: amazonAvail,
            proveedor_available: provAvail,
        };

        // Si vino precio nuevo, actualizar
        if (data?.amazon?.new != null) next.precio_amazon = Number(data.amazon.new) || 0;
        if (data?.proveedor?.new != null) next.precio_proveedor = Number(data.proveedor.new) || 0;

        // Guardar precios reales y disponibilidad por mercado (vienen del scrape en paralelo)
        if (data?.precios_mercados) next.precios_mercados = data.precios_mercados;
        if (data?.disponibilidad_mercados) next.disponibilidad_mercados = data.disponibilidad_mercados;

        // Actualizar nombre e imagen si el scrape trajo datos nuevos
        if (data?.amazon?.nombre) next.nombre = data.amazon.nombre;
        if (data?.amazon?.imagen) next.imagen = data.amazon.imagen;

        // Si no está disponible, por coherencia dejar precio 0
        if (!amazonAvail) next.precio_amazon = 0;
        if (!provAvail) next.precio_proveedor = 0;

        productosRentables[indiceActual] = next;

        // Reset de overrides si el producto quedó no disponible
        if (!amazonAvail) preciosAmazonActualizados[next.id] = null;
        if (!provAvail) preciosProveedorActualizados[next.id] = null;

        // Mensaje (similar a listas.js)
        const parts = [];
        if (data?.amazon) {
            if (!amazonAvail) parts.push('Amazon: No disponible');
            else if (data.amazon.changed) parts.push(`Amazon: ${(data.amazon.old ?? 0).toFixed(2)}€ → ${(data.amazon.new ?? 0).toFixed(2)}€`);
            else if (data.amazon.new != null) parts.push(`Amazon: sin cambios (${(data.amazon.new ?? 0).toFixed(2)}€)`);
            else parts.push('Amazon: no se pudo obtener precio');
        }
        if (data?.proveedor) {
            if (!provAvail) parts.push('Proveedor: No disponible');
            else if (data.proveedor.changed) parts.push(`Prov: ${(data.proveedor.old ?? 0).toFixed(2)}€ → ${(data.proveedor.new ?? 0).toFixed(2)}€`);
            else if (data.proveedor.new != null) parts.push(`Prov: sin cambios (${(data.proveedor.new ?? 0).toFixed(2)}€)`);
            else parts.push('Proveedor: no se pudo obtener precio');
        }
        // Eliminación automática si Amazon o proveedor no están disponibles
        if (!amazonAvail || !provAvail) {
            const razon = !amazonAvail && !provAvail
                ? 'No disponible en Amazon ni proveedor'
                : !amazonAvail ? 'No disponible en Amazon' : 'Proveedor no disponible';
            mostrarMensaje(`⚠️ ${razon} — eliminando…`, 'warning');
            await rechazarProductoSinPrompt(razon);
            return;
        }

        if (parts.length) mostrarMensaje(parts.join(' · '), 'info');

        // Poblar cache con el historial fresco que viene en la respuesta.
        // Si viene con entradas, actualizamos. Si viene vacío, invalidamos para
        // forzar un refetch — el backend con sesión fresca siempre devuelve la
        // entrada recién creada, así que vacío significa que no hay datos en BD.
        if (Array.isArray(data?.historial_precios)) {
            if (data.historial_precios.length > 0) {
                ksHistorialCache[next.id] = data.historial_precios;
            } else {
                delete ksHistorialCache[next.id];
            }
        }

        clearTimeout(_ksPollTimer);

        // Re-render
        mostrarProductoActual();

        // Si hay mercado activo distinto de ES, re-renderizar con precios frescos
        if (mercadoActivoKey && mercadoActivoKey !== 'amazon.es') {
            actualizarColumnaAmazonIndex(mercadoActivoKey);
        }

        // Solo mostrar éxito si se obtuvo al menos un precio real
        const hayPrecioAmazon = data?.amazon?.new != null;
        const hayPrecioProveedor = data?.proveedor?.new != null;
        if (hayPrecioAmazon || hayPrecioProveedor) {
            mostrarExito('Analizado');
        } else {
            mostrarMensaje('No se pudo obtener el precio — reintenta más tarde', 'warning');
        }
    } catch (e) {
        console.error('Error verificando:', e);
        mostrarError(`Error verificando: ${e.message}`);
    } finally {
        if (btn) btn.disabled = false;
        if (label) label.textContent = "Analizar";
    }
}

function syncBtnGuardado(producto) {
    const btn = document.getElementById('btn-guardar');
    if (!btn) return;

    const api = window.KS_GUARDADOS;
    const id = producto?.id;
    const can = !!api && (id != null);

    btn.disabled = !can;
    if (!can) {
        const label = btn.querySelector('.btn-texto');
        if (label) label.textContent = 'Guardar';
        return;
    }

    const saved = !!api.has(id);
    const texto = saved ? 'Quitar' : 'Guardar';
    const label = btn.querySelector('.btn-texto');
    if (label) label.textContent = texto;
    btn.dataset.saved = saved ? '1' : '0';
}

function toggleGuardadoActual() {
    if (!Array.isArray(productosRentables) || productosRentables.length === 0) return;
    const producto = productosRentables[indiceActual];
    const api = window.KS_GUARDADOS;
    if (!api || !producto?.id) {
        mostrarError('No se pudo guardar (sin almacenamiento local)');
        return;
    }

    const res = api.toggle(producto);
    if (!res.ok) {
        mostrarError('No se pudo guardar (localStorage)');
        return;
    }
    syncBtnGuardado(producto);
    mostrarExito(res.saved ? 'Guardado' : 'Quitado de guardados');
}

// Devuelve la fulfillment fee FBA real calculada por dimensiones+peso de Amazon
// Si hay dimensiones usa la talla correcta; si solo hay peso, estima por peso; si nada, usa BD o default
function getFbaFeeProducto(producto) {
    const peso  = Number(producto.peso_g)   || 0;
    const largo = Number(producto.largo_cm) || 0;
    const ancho = Number(producto.ancho_cm) || 0;
    const alto  = Number(producto.alto_cm)  || 0;
    if ((peso > 0 || largo > 0) && window.getFbaFeeByPeso) {
        return window.getFbaFeeByPeso(peso, largo, ancho, alto);
    }
    const feeBD = Number(producto.fba_fee) || 0;
    return feeBD > 0 ? feeBD : 4.50;
}

// ====== Cálculo de rentabilidad (mismo modelo que backend/app/rentabilidad_calculator.py) ======
function calcularRentabilidadLocal(precioAmazon, precioProveedor, fbaFeeFijo, hazmat) {
    // Referencia: https://sell.amazon.es/precios
    // - Tarifa plan individual: €0.99 por unidad
    // - Tarifa por referencia: depende de categoría (muchas 8%-15%); aquí usamos 15% por defecto
    // - FBA: añade tarifa de gestión logística (fulfilment fee) adicional
    const TASA_AMAZON = 0.15;
    const TARIFA_PLAN_INDIVIDUAL = userAmazonExtraCommission ? 0.99 : 0.00;
    const COSTO_ENVIO_FBM = 0.0;
    const EMPAQUETADO = 0.0;
    const envioCliente = 0.0;

    const ingresoTotal = (Number(precioAmazon) || 0) + envioCliente;
    const precioAmazonNum = Number(precioAmazon) || 0;
    const precioProveedorNum = Number(precioProveedor) || 0;
    const fbaFee = (Number(fbaFeeFijo) > 0 ? Number(fbaFeeFijo) : 4.50);

    const surchargeFba = Number(hazmat?.surcharge_fba) || 0;
    const embalajeExtra = Number(hazmat?.embalaje_extra) || 0;

    // FBM (gestionado por vendedor): Amazon cobra referencia + tarifa del plan.
    const referralFeeFbm = Math.max(0.30, ingresoTotal * TASA_AMAZON);
    const amazonFeesFbm = referralFeeFbm + TARIFA_PLAN_INDIVIDUAL;
    const beneficioFbm = ingresoTotal - amazonFeesFbm - precioProveedorNum - embalajeExtra;
    const roiFbm = precioProveedorNum > 0 ? (beneficioFbm / precioProveedorNum) * 100 : 0;

    // FBA (logística Amazon): Amazon cobra referencia + tarifa del plan + fulfilment fee.
    const referralFeeFba = Math.max(0.30, precioAmazonNum * TASA_AMAZON);
    const amazonFeesFba = referralFeeFba + TARIFA_PLAN_INDIVIDUAL + fbaFee;
    const beneficioFba = precioAmazonNum - amazonFeesFba - precioProveedorNum - surchargeFba - embalajeExtra;
    const roiFba = precioProveedorNum > 0 ? (beneficioFba / precioProveedorNum) * 100 : 0;

    return {
        ingresoTotal,
        precioAmazon: precioAmazonNum,
        precioProveedor: precioProveedorNum,
        fbaFee,
        surchargeFba,
        embalajeExtra,
        fbm: {
            referralFee: referralFeeFbm,
            planFee: TARIFA_PLAN_INDIVIDUAL,
            amazonFeesTotal: amazonFeesFbm,
            embalajeExtra,
            beneficio: beneficioFbm,
            roi: roiFbm,
        },
        fba: {
            referralFee: referralFeeFba,
            planFee: TARIFA_PLAN_INDIVIDUAL,
            fulfillmentFee: fbaFee,
            amazonFeesTotal: amazonFeesFba,
            surchargeFba,
            embalajeExtra,
            beneficio: beneficioFba,
            roi: roiFba,
        }
    };
}

function getPrecioProveedorActual(producto) {
    const override = preciosProveedorActualizados[producto.id];
    if (typeof override === 'number' && !isNaN(override) && override > 0) return override;
    return Number(producto.precio_proveedor) || 0;
}

function getPrecioAmazonActual(producto) {
    // 1. Override manual del usuario (campo editable)
    const override = preciosAmazonActualizados[producto.id];
    if (typeof override === 'number' && !isNaN(override) && override > 0) return override;
    // 2. Precio del mercado activo si está disponible
    if (mercadoActivoKey && mercadoActivoKey !== 'amazon.es') {
        const precioMercado = producto.precios_mercados?.[mercadoActivoKey];
        if (typeof precioMercado === 'number' && precioMercado > 0) return precioMercado;
    }
    // 3. Precio base España
    return Number(producto.precio_amazon) || 0;
}

function renderRentabilidadDual(producto) {
    const contenedor = document.getElementById('rentabilidad-display');
    if (!contenedor) return;

    const precioProveedor = getPrecioProveedorActual(producto);
    const precioAmazon = getPrecioAmazonActual(producto);
    const fbaFee = getFbaFeeProducto(producto);
    const hazmat = window.getHazmatProducto ? window.getHazmatProducto(producto) : null;

    const calc = calcularRentabilidadLocal(precioAmazon, precioProveedor, fbaFee, hazmat);

    // usa la fmtEUR global que ya convierte a moneda del usuario
    const fmtPct = (v) => `${(Number(v) || 0).toFixed(1)}%`;
    const clsBenef = (v) => (Number(v) >= 0 ? 'positivo' : 'negativo');
    const clsRoi = (v) => (Number(v) >= 0 ? 'positivo' : 'negativo');

    const lineaSurchargeFba = calc.fba.surchargeFba > 0
        ? `<div class="detalle-item detalle-item--hazmat"><span class="label">Supl. Hazmat/DG:</span><span class="valor">-${fmtEUR(calc.fba.surchargeFba)}</span></div>` : '';
    const lineaEmbalajeFba = calc.fba.embalajeExtra > 0
        ? `<div class="detalle-item detalle-item--hazmat"><span class="label">Embalaje especial:</span><span class="valor">-${fmtEUR(calc.fba.embalajeExtra)}</span></div>` : '';
    const lineaEmbalajeFbm = calc.fbm.embalajeExtra > 0
        ? `<div class="detalle-item detalle-item--hazmat"><span class="label">Embalaje especial:</span><span class="valor">-${fmtEUR(calc.fbm.embalajeExtra)}</span></div>` : '';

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
                        ${lineaEmbalajeFbm}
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
                        ${lineaSurchargeFba}
                        ${lineaEmbalajeFba}
                        <div class="detalle-item"><span class="label">Beneficio neto:</span><span class="valor ${clsBenef(calc.fba.beneficio)}">${fmtEUR(calc.fba.beneficio)}</span></div>
                        <div class="detalle-item"><span class="label">ROI:</span><span class="valor ${clsRoi(calc.fba.roi)}">${fmtPct(calc.fba.roi)}</span></div>
                    </div>
                </div>
            </div>
        </div>
    `;

    contenedor.dataset.tipo = 'dual';
}

async function rechazarProductoSinPrompt(razon) {
    const producto = productosRentables[indiceActual];
    try {
        const _afetch = window.KS_AUTH?.authFetch ?? fetch;
        const response = await _afetch(`${BACKEND_URL}/productos-rentables/rechazar/${producto.id}`, {
            method: 'POST'
        });

        if (response.ok) {
            // Limpieza cruzada para que no aparezca en ninguna sección.
            await cleanupCrossSections(producto.id);

            productosRentables.splice(indiceActual, 1);
            if (indiceActual >= productosRentables.length && indiceActual > 0) indiceActual--;
            if (productosRentables.length > 0) mostrarProductoActual();
            else mostrarMensajeVacio();

            mostrarExito(razon ? `Eliminado: ${razon}` : 'Producto eliminado');
        } else {
            mostrarError('Error al eliminar el producto');
        }
    } catch (error) {
        console.error('Error eliminando producto:', error);
        mostrarError(`No se pudo eliminar: ${error.message}`);
    }
}

function eliminarProductoNoMismo() {
    // Caso típico: no es el mismo producto (match incorrecto)
    // Sin confirmación: 1 clic.
    rechazarProductoSinPrompt('No es el mismo producto');
}

/**
 * Verifica si hay nuevos productos rentables
 */
async function verificarNuevosProductos() {
    try {
        const response = await fetch(`${BACKEND_URL}/comparaciones-rentables?limite=1`);
        if (!response.ok) return null;
        const data = await response.json();

        const total = typeof data.total === 'number' ? data.total : null;
        const topId = data.productos && data.productos.length > 0 ? data.productos[0].id : null;

        return { total, topId };
    } catch {
        return null;
    }
}

/**
 * Recarga la lista de productos
 */
async function recargarProductos() {
    await cargarProductosRentables();
}

/**
 * Carga los productos rentables desde el backend
 * Usa ComparacionAmazon con rentable != 'no' (datos en tiempo real)
 */
async function cargarProductosRentables() {
    try {
        // Reset de estado de paginación
        offsetSiguiente = 0;
        hayMasProductos = true;
        cargandoMas = false;

        // Cargar primera página (más grande que 20)
        const provParam = (buscadorIniciado && proveedorActivoBuscador && proveedorActivoBuscador !== '__todos__') ? `&proveedor=${encodeURIComponent(proveedorActivoBuscador)}` : '';
        const response = await fetch(`${BACKEND_URL}/comparaciones-rentables?limite=${PAGE_SIZE}&offset=0${provParam}`);
        if (!response.ok) throw new Error(`Error ${response.status}`);
        
        const data = await response.json();
        
        if (data.productos && data.productos.length > 0) {
            // Guardar índice actual por id, para mantener posición tras recargar
            const idActual = productosRentables[indiceActual]?.id;

            todosProductosRentables = [...data.productos];
            productosRentables = buscadorIniciado ? aplicarFiltrosArray(todosProductosRentables) : [...todosProductosRentables];

            offsetSiguiente = data.productos.length;
            totalRentablesBackend = typeof data.total === 'number' ? data.total : data.productos.length;
            hayMasProductos = data.productos.length < totalRentablesBackend;

            syncBuscadorProveedorOptions();

            ultimoIdRentable = data.productos[0]?.id ?? ultimoIdRentable;

            if (productosRentables.length > 0) {
                const _idRestaurar = idActual ?? Number(sessionStorage.getItem('ks_producto_id'));
                if (_idRestaurar) {
                    const nuevoIndice = productosRentables.findIndex(p => p.id === _idRestaurar);
                    indiceActual = nuevoIndice >= 0 ? nuevoIndice : 0;
                } else {
                    indiceActual = 0;
                }

                mostrarProductoActual();
                actualizarIndicador();
            } else {
                mostrarMensajeVacio();
            }
        } else {
            mostrarMensajeVacio();
        }
    } catch (error) {
        console.error('Error cargando productos:', error);
        mostrarError(`No se pudo conectar con el servidor: ${error.message}`);
    }
}

/**
 * Carga la siguiente página y la agrega a la lista actual.
 */
async function cargarMasProductos() {
    if (cargandoMas || !hayMasProductos) return false;
    cargandoMas = true;
    try {
        const provParam = (buscadorIniciado && proveedorActivoBuscador && proveedorActivoBuscador !== '__todos__') ? `&proveedor=${encodeURIComponent(proveedorActivoBuscador)}` : '';
        const response = await fetch(`${BACKEND_URL}/comparaciones-rentables?limite=${PAGE_SIZE}&offset=${offsetSiguiente}${provParam}`);
        if (!response.ok) return false;

        const data = await response.json();
        const nuevos = Array.isArray(data.productos) ? data.productos : [];
        const total = typeof data.total === 'number' ? data.total : null;

        if (total != null) totalRentablesBackend = total;

        if (nuevos.length === 0) {
            hayMasProductos = false;
            return false;
        }

        // Dedupe por id por si el backend cambia mientras tanto
        const ids = new Set(todosProductosRentables.map(p => p.id));
        const filtrados = nuevos.filter(p => !ids.has(p.id));

        todosProductosRentables = todosProductosRentables.concat(filtrados);
        productosRentables = buscadorIniciado ? aplicarFiltrosArray(todosProductosRentables) : [...todosProductosRentables];
        offsetSiguiente += nuevos.length;
        hayMasProductos = todosProductosRentables.length < totalRentablesBackend;

        syncBuscadorProveedorOptions();

        actualizarIndicador();
        actualizarEstadoBotones();
        return filtrados.length > 0;
    } catch (e) {
        console.error('Error cargando más productos:', e);
        return false;
    } finally {
        cargandoMas = false;
    }
}

/**
 * Muestra el producto actual en la interfaz
 */

function _renderHazmatIconProveedor(producto) {
    const container = document.getElementById('hz-icono-amazon');
    if (!container) return;

    const hazmat = window.getHazmatProducto ? window.getHazmatProducto(producto) : null;
    if (!hazmat || hazmat.flags.length === 0) {
        container.innerHTML = '';
        return;
    }

    // Icono y descripción por tipo de flag
    const FLAG_ICON = {
        BATERIA:          { emoji: '🔋', label: 'Batería de litio' },
        HAZMAT_GAS:       { emoji: '💨', label: 'Gas / Aerosol' },
        HAZMAT_LIQUIDO:   { emoji: '🧪', label: 'Líquido inflamable' },
        HAZMAT_CORROSIVO: { emoji: '⚗️', label: 'Corrosivo' },
        EMBALAJE_ESPECIAL:{ emoji: '📦', label: 'Embalaje especial' },
    };

    const surcharges = window.HAZMAT_SURCHARGES || {};

    let html = '';
    for (const flag of hazmat.flags) {
        const ico = FLAG_ICON[flag];
        const cfg = surcharges[flag];
        if (!ico || !cfg) continue;
        html += `<div class="hz-flag-wrap">
            <button type="button" class="hz-flag-btn" data-flag="${flag}" title="${ico.label}">${ico.emoji}</button>
            <div class="hz-popup" style="display:none;">
                <div class="hz-popup-header">
                    <span>${ico.emoji} ${ico.label}</span>
                    <button type="button" class="hz-popup-close">✕</button>
                </div>
                <div class="hz-popup-body">${cfg.info}</div>
                <div class="hz-popup-footer">El profit ya incluye este coste descontado.</div>
            </div>
        </div>`;
    }
    container.innerHTML = `<div class="hz-flags-row-amazon">${html}</div>`;

    container.querySelectorAll('.hz-flag-wrap').forEach(wrap => {
        const btn = wrap.querySelector('.hz-flag-btn');
        const popup = wrap.querySelector('.hz-popup');
        const closeBtn = wrap.querySelector('.hz-popup-close');

        btn.addEventListener('click', (e) => {
            e.stopPropagation();
            // Cerrar otros popups abiertos
            container.querySelectorAll('.hz-popup').forEach(p => {
                if (p !== popup) p.style.display = 'none';
            });
            popup.style.display = popup.style.display === 'none' ? 'block' : 'none';
        });
        closeBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            popup.style.display = 'none';
        });
    });

    document.addEventListener('click', (e) => {
        if (!container.contains(e.target)) {
            container.querySelectorAll('.hz-popup').forEach(p => p.style.display = 'none');
        }
    });
}

function mostrarProductoActual() {
    if (productosRentables.length === 0) {
        mostrarMensajeVacio();
        return;
    }

    const _productoActual = productosRentables[indiceActual];
    const _mercadoPrincipal = _getProductMainMarket(_productoActual);
    // Solo resetear el mercado si cambió de producto; si es el mismo, preservar la bandera activa
    const _idGuardado = sessionStorage.getItem('ks_producto_id');
    const _mercadoGuardado = sessionStorage.getItem('ks_mercado_activo');
    if (_idGuardado && _idGuardado === String(_productoActual?.id) && _mercadoGuardado) {
        mercadoActivoKey = _mercadoGuardado;
    } else {
        mercadoActivoKey = _mercadoPrincipal;
        // Producto nuevo: registrar vista
        if (_productoActual?.id) {
            const _afetchView = window.KS_AUTH?.authFetch ?? fetch;
            _afetchView(`${BACKEND_URL}/analytics/product-view`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ comparacion_id: _productoActual.id, proveedor: _productoActual.proveedor || null }),
            }).catch(() => {});
        }
    }
    sessionStorage.setItem('ks_producto_id', String(_productoActual?.id));
    sessionStorage.setItem('ks_mercado_activo', mercadoActivoKey);

    const card = document.getElementById('ks-producto-card');
    const msg = document.getElementById('ks-mensaje-vacio');
    const msgInicial = document.getElementById('ks-mensaje-inicial');
    if (card) card.style.display = '';
    if (msg) msg.style.display = 'none';
    if (msgInicial) msgInicial.style.display = 'none';

    const producto = productosRentables[indiceActual];

    const precioProveedor = getPrecioProveedorActual(producto);
    const precioAmazon = getPrecioAmazonActual(producto);

    // Proveedor
    const proveedorImg = document.getElementById('proveedor-imagen');
    if (proveedorImg) {
        proveedorImg.src = producto.imagen_proveedor || 'placeholder.png';
        proveedorImg.alt = producto.nombre_proveedor || producto.nombre_base || 'Proveedor';
        proveedorImg.onerror = () => { proveedorImg.src = 'placeholder.png'; proveedorImg.onerror = null; };
    }

    const proveedorNombre = document.getElementById('proveedor-nombre');
    if (proveedorNombre) proveedorNombre.textContent = producto.nombre_proveedor || producto.nombre_base || '-';
    
    // Mostrar proveedor en badge y lógica de Competencia
    const proveedorBadge = document.getElementById('proveedor-badge');
    const dropdownCompetencia = document.getElementById('competencia-dropdown');
    const mpcContainer = document.getElementById('mejor-precio-competencia-container');
    const mpcSpan = document.getElementById('mejor-precio-competencia');
    
    if (proveedorBadge) {
        const provNameBase = proveedoresConocidos.get(producto.proveedor)?.nombre || producto.proveedor || 'Desconocido';
        proveedorBadge.textContent = provNameBase;
        
        // Reset estilos previos
        proveedorBadge.style.cursor = 'default';
        proveedorBadge.onclick = null;
        if (dropdownCompetencia) dropdownCompetencia.style.display = 'none';
        if (mpcContainer) mpcContainer.style.display = 'none';

        if (producto.competencia && producto.competencia.length > 0) {
            proveedorBadge.textContent = `${provNameBase} ▾ (${producto.competencia.length} más)`;
            proveedorBadge.style.cursor = 'pointer';
            
            // Clic para abrir el desplegable
            proveedorBadge.onclick = (e) => {
                e.stopPropagation();
                const isVisible = dropdownCompetencia.style.display === 'block';
                dropdownCompetencia.style.display = isVisible ? 'none' : 'block';
            };

            // Rellenar desplegable
            if (dropdownCompetencia) {
                dropdownCompetencia.innerHTML = '';
                producto.competencia.forEach(comp => {
                    const row = document.createElement('div');
                    row.style.cssText = 'padding: 8px; border-bottom: 1px solid #eee; display: flex; align-items: center; cursor: pointer; justify-content: space-between;';
                    row.onmouseover = () => row.style.background = '#f5f5f5';
                    row.onmouseout = () => row.style.background = 'white';
                    
                    const provDataLocal = proveedoresConocidos.get(comp.proveedor) || {};
                    const img = provDataLocal.logo_url || comp.imagen_proveedor || 'placeholder.png';
                    const provName = provDataLocal.nombre || comp.proveedor || 'Desconocido';
                    const price = Number(comp.precio_proveedor) || 0;
                    const benef = Number(comp.beneficio_fba) || 0;
                    const colorBenef = benef > 0 ? 'green' : '#333';
                    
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
                        const productoViejo = { ...producto };
                        delete productoViejo.competencia; // No queremos anidar arrays recursivamente
                        
                        // 2. Extraer el array de competencia (sin el competidor que acabamos de clickear)
                        const nuevaCompetencia = (producto.competencia || []).filter(c => c.id !== comp.id);
                        
                        // 3. Añadir el producto actual (viejo) a la lista de competidores disponibles
                        nuevaCompetencia.push(productoViejo);
                        
                        // 4. Actualizar el producto principal con los datos del competidor clickeado
                        Object.assign(producto, comp);
                        
                        // 5. Reasignar la nueva lista de competencia y repintar
                        producto.competencia = nuevaCompetencia;
                        
                        // Re-ordenar la competencia por precio (opcional pero recomendado)
                        producto.competencia.sort((a, b) => (Number(a.precio_proveedor) || 0) - (Number(b.precio_proveedor) || 0));

                        mostrarProductoActual();
                    };                    
                    dropdownCompetencia.appendChild(row);
                });
            }

            // Mostrar etiqueta de Mejor precio competencia
            if (producto.mejor_precio_competencia != null && mpcContainer && mpcSpan) {
                const mejorPrecioNum = Number(producto.mejor_precio_competencia);
                if (mejorPrecioNum > 0 && mejorPrecioNum < getPrecioProveedorActual(producto)) {
                    mpcContainer.style.display = 'block';
                    mpcSpan.textContent = `Mejor precio competencia: ${mejorPrecioNum.toFixed(2)}€`;
                }
            }
        }
    }
    
    // Cerrar dropdown si se hace click fuera
    document.addEventListener('click', (e) => {
        if (dropdownCompetencia && dropdownCompetencia.style.display === 'block' && e.target !== proveedorBadge && !dropdownCompetencia.contains(e.target)) {
            dropdownCompetencia.style.display = 'none';
        }
    }, { once: false });

    const proveedorUrl = document.getElementById('proveedor-url');
    if (proveedorUrl) {
        proveedorUrl.href = producto.url_proveedor || '#';
        proveedorUrl.textContent = 'Ver en proveedor';
    }

    // Amazon
    const amazonImg = document.getElementById('amazon-imagen');
    if (amazonImg) {
        amazonImg.src = producto.imagen || 'placeholder.png';
        amazonImg.alt = producto.nombre || 'Amazon';
        amazonImg.onerror = () => { amazonImg.src = 'placeholder.png'; amazonImg.onerror = null; };
    }

    const amazonNombre = document.getElementById('amazon-nombre');
    if (amazonNombre) amazonNombre.textContent = producto.nombre || '-';

    const amazonLink = document.getElementById('amazon-link');
    if (amazonLink) {
        amazonLink.href = producto.url_amazon || '#';
        amazonLink.textContent = 'Ver en Amazon';
    }

    // Renderizar banderas de mercado (solo los que tienen precio real o es el mercado principal)
    _renderMktFlags(producto, _getProductMainMarket(producto));

    const amazonAvail = isAvailableFlag(producto.amazon_available);
    const provAvail = isAvailableFlag(producto.proveedor_available);

    // Precios (display) + Disponibilidad
    const precioProveedorDisplay = document.getElementById('precio-proveedor-display');
    if (precioProveedorDisplay) {
        if (!provAvail) precioProveedorDisplay.innerHTML = '<span style="color:#d32f2f;font-weight:bold">No disponible</span>';
        else precioProveedorDisplay.textContent = fmtEUR(precioProveedor);
    }

    const precioAmazonDisplay = document.getElementById('precio-amazon-display');
    if (precioAmazonDisplay) {
        if (!amazonAvail) precioAmazonDisplay.innerHTML = '<span style="color:#d32f2f;font-weight:bold">No disponible</span>';
        else precioAmazonDisplay.textContent = fmtEUR(precioAmazon);
    }

    setDisponibilidadUI({ amazonAvail, provAvail });

    // Icono de restricciones hazmat en la sección proveedor
    _renderHazmatIconProveedor(producto);

    // ASIN o ISBN según el identificador extraído de la URL
    const asinElement = document.getElementById('producto-asin');
    if (asinElement) {
        const id = extractAsin(producto.url_amazon) || '-';
        const label = /^[B]/i.test(id) ? 'ASIN' : (id !== '-' ? 'ISBN' : 'ASIN');
        asinElement.textContent = `${label}: ${id}`;
    }

    // Eliminar badge de ventas si existía de antes
    document.getElementById('ks-bsr-badge-products')?.remove();

    // Inputs editables: setear valores actuales
    const inputProveedor = document.getElementById('precio-proveedor-actualizado');
    if (inputProveedor) inputProveedor.value = (provAvail && precioProveedor > 0) ? precioProveedor.toFixed(2) : '';

    const inputAmazon = document.getElementById('precio-amazon-actualizado');
    if (inputAmazon) inputAmazon.value = (amazonAvail && precioAmazon > 0) ? precioAmazon.toFixed(2) : '';

    // Mostrar rentabilidad (FBA + FBM)
    renderRentabilidadDual(producto);

    // Historial de precios (tabla debajo)
    loadAndRenderPriceHistory(producto);

    // Guardados
    syncBtnGuardado(producto);

    // Actualizar botones
    actualizarEstadoBotones();
    actualizarIndicador();

    // Ventas por mercado europeo
    const _bsr = producto?.bsr;
    const _catNorm = _ksNormCat(producto?.bsr_categoria);
    const _override = producto?.ventas_estimadas_override;
    const _est = producto?.ventas_estimacion;
    const _hasEst = !!(_est?.ventas_estimadas > 0) || _override != null;
    const _ventasEsBase = _override != null ? _override : (_est?.ventas_estimadas ?? null);
    renderVentasEuropa(_bsr, _catNorm, _hasEst, _ventasEsBase);

    // Keepa miniatura — izquierda de la tabla de ventas
    const _asinKeepa = extractAsin(producto?.url_amazon);
    const _mercadoKeepa = _getProductMainMarket(producto);
    const _daysSel = parseInt(document.getElementById('ks-keepa-days-idx')?.value || '180', 10);
    _renderKeepa(_asinKeepa, _mercadoKeepa, _daysSel);
    _initKeepaControlsIdx(_asinKeepa, _mercadoKeepa);

    _ksPollProductId = producto.id;
    clearTimeout(_ksPollTimer);
}

async function _ksPollDatosProducto(productoId, intento) {
    if (intento > 5 || _ksPollProductId !== productoId) return;
    const delay = intento === 1 ? 8000 : 12000;
    _ksPollTimer = setTimeout(async () => {
        if (_ksPollProductId !== productoId) return;
        try {
            const res = await fetch(`${BACKEND_URL}/comparaciones/${encodeURIComponent(productoId)}`);
            if (!res.ok) return;
            const data = await res.json();
            if (_ksPollProductId !== productoId) return;

            const hasMkt = data?.bsr || data?.ventas_estimacion?.ventas_estimadas > 0
                || Object.values(data?.precios_mercados || {}).some(v => v != null);
            if (!hasMkt) {
                _ksPollDatosProducto(productoId, intento + 1);
                return;
            }

            // Datos llegaron — actualizar el objeto en memoria y repintar
            const idx = productosRentables.findIndex(p => p.id === productoId);
            if (idx < 0) return;
            const p = productosRentables[idx];
            if (data.bsr != null) p.bsr = data.bsr;
            if (data.bsr_categoria) p.bsr_categoria = data.bsr_categoria;
            if (data.peso_g != null) p.peso_g = data.peso_g;
            if (data.ventas_estimacion) p.ventas_estimacion = data.ventas_estimacion;
            if (data.precios_mercados && Object.keys(data.precios_mercados).length) p.precios_mercados = data.precios_mercados;
            if (data.disponibilidad_mercados && Object.keys(data.disponibilidad_mercados).length) p.disponibilidad_mercados = data.disponibilidad_mercados;
            if (data.amazon_available !== undefined) p.amazon_available = data.amazon_available;
            if (data.proveedor_available !== undefined) p.proveedor_available = data.proveedor_available;

            // Solo repintar si sigue siendo el producto visible
            if (idx === indiceActual) mostrarProductoActual();
        } catch (_) {
            _ksPollDatosProducto(productoId, intento + 1);
        }
    }, delay);
}

/**
 * Actualiza la rentabilidad cuando cambia el precio (OPCIONAL en este sistema)
 */
function actualizarRentabilidad() {
    if (productosRentables.length === 0) return;
    
    const producto = productosRentables[indiceActual];

    const inputProveedor = document.getElementById('precio-proveedor-actualizado');
    const inputAmazon = document.getElementById('precio-amazon-actualizado');

    if (inputProveedor) {
        const raw = String(inputProveedor.value || '').trim().replace(',', '.');
        const value = raw ? Number(raw) : NaN;
        if (!raw) {
            preciosProveedorActualizados[producto.id] = null;
        } else if (!Number.isNaN(value) && value > 0) {
            preciosProveedorActualizados[producto.id] = value;
        }
    }

    if (inputAmazon) {
        const raw = String(inputAmazon.value || '').trim().replace(',', '.');
        const value = raw ? Number(raw) : NaN;
        if (!raw) {
            preciosAmazonActualizados[producto.id] = null;
        } else if (!Number.isNaN(value) && value > 0) {
            preciosAmazonActualizados[producto.id] = value;
        }
    }

    const amazonAvail = isAvailableFlag(producto.amazon_available);
    const provAvail = isAvailableFlag(producto.proveedor_available);

    // Actualizar displays de precio + disponibilidad
    const precioProveedorDisplay = document.getElementById('precio-proveedor-display');
    if (precioProveedorDisplay) {
        if (!provAvail) precioProveedorDisplay.innerHTML = '<span style="color:#d32f2f;font-weight:bold">No disponible</span>';
        else precioProveedorDisplay.textContent = fmtEUR(getPrecioProveedorActual(producto));
    }

    const precioAmazonDisplay = document.getElementById('precio-amazon-display');
    if (precioAmazonDisplay) {
        if (!amazonAvail) precioAmazonDisplay.innerHTML = '<span style="color:#d32f2f;font-weight:bold">No disponible</span>';
        else precioAmazonDisplay.textContent = fmtEUR(getPrecioAmazonActual(producto));
    }

    setDisponibilidadUI({ amazonAvail, provAvail });

    // Recalcular y renderizar rentabilidad (local)
    renderRentabilidadDual(producto);
}

/**
 * Muestra el siguiente producto
 */
async function mostrarSiguiente() {
    if (indiceActual < productosRentables.length - 1) {
        indiceActual++;
        mostrarProductoActual();
        return;
    }

    // Estamos en el último cargado: intentar traer más
    if (hayMasProductos) {
        const btnSiguiente = document.getElementById('btn-siguiente');
        if (btnSiguiente) btnSiguiente.disabled = true;

        const ok = await cargarMasProductos();
        if (ok && indiceActual < productosRentables.length - 1) {
            indiceActual++;
            mostrarProductoActual();
        } else {
            actualizarEstadoBotones();
        }
    }
}

/**
 * Muestra el anterior producto
 */
function mostrarAnterior() {
    if (indiceActual > 0) {
        indiceActual--;
        mostrarProductoActual();
    }
}

/**
 * Rechaza el producto actual
 */
async function rechazarProducto() {
    // Si es el último producto en la tabla del buscador: confirmación centrada.
    if (Array.isArray(productosRentables) && productosRentables.length === 1) {
        const ok = await confirmEliminarUltimoEnTabla();
        if (!ok) return;
    }

    // 1 clic: eliminar sin preguntar motivo
    await rechazarProductoSinPrompt('');
}

/**
/**
 * Muestra el panel lateral de configuración de precio de venta antes de añadir a FBA/FBM
 */
function mostrarModalPrecioVenta(metodo, options = {}) {
    if (!Array.isArray(productosRentables) || productosRentables.length === 0) {
        if (options.redirectTo) { window.location.href = options.redirectTo; return; }
        mostrarError('No hay productos para mover');
        return;
    }

    const producto = productosRentables[indiceActual];
    if (!producto) return;

    const precioAmazon = getPrecioAmazonActual(producto);
    const precioProveedor = getPrecioProveedorActual(producto);
    const fbaFee = getFbaFeeProducto(producto);
    // Recalcular con precios actuales (no usar valores guardados que pueden estar desfasados)
    const hazmatModal = window.getHazmatProducto ? window.getHazmatProducto(producto) : null;
    const calcModal = calcularRentabilidadLocal(precioAmazon, precioProveedor, fbaFee, hazmatModal);
    const beneficio = metodo === 'fba' ? calcModal.fba.beneficio : calcModal.fbm.beneficio;
    const roiPct = metodo === 'fba' ? calcModal.fba.roi : calcModal.fbm.roi;
    const tipoLabel = metodo === 'fba' ? 'FBA' : 'FBM';

    const recSubida = precioAmazon > 0 ? precioAmazon.toFixed(2) : '';
    const recMin = precioProveedor > 0 ? (precioProveedor * 1.10 + fbaFee).toFixed(2) : '';
    const recMax = precioAmazon > 0 ? precioAmazon.toFixed(2) : '';

    const clsB = (v) => Number(v) >= 0 ? 'positivo' : 'negativo';

    const panel = document.createElement('div');
    panel.id = 'ks-precio-panel';
    panel.className = 'ks-precio-panel';
    panel.setAttribute('role', 'dialog');
    panel.setAttribute('aria-modal', 'true');

    // Detectar mercado principal del producto
    const urlAmazon = (producto.url_amazon || producto.url || '').toLowerCase();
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

    const _MKTS_INDEX = [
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

    panel.innerHTML = `
        <div class="ks-precio-panel-inner">
            <div class="ks-precio-panel-header">
                <h3 class="ks-precio-panel-title">Configurar precio <span class="ks-badge-tipo">${tipoLabel}</span></h3>
                <button class="ks-precio-panel-close" type="button" aria-label="Cerrar">&times;</button>
            </div>
            <div class="ks-precio-panel-body">
                <div class="ks-precio-recomendado">
                    <div class="ks-precio-rec-row">
                        <span class="ks-precio-rec-label">Precio Amazon</span>
                        <span class="ks-precio-rec-val">€${precioAmazon.toFixed(2)}</span>
                    </div>
                    <div class="ks-precio-hint">
                        Beneficio ${tipoLabel}: <strong class="${clsB(beneficio)}">€${beneficio.toFixed(2)}</strong>
                        &nbsp;·&nbsp; ROI: <strong class="${clsB(roiPct)}">${roiPct.toFixed(1)}%</strong>
                    </div>
                </div>

                <div style="padding:0.75rem 0 0.5rem;">
                    <p style="font-size:0.82rem;color:#6b7280;margin:0 0 0.5rem;">¿En qué mercados subirás este producto?</p>
                    <div class="ks-mkt-checkboxes" style="display:flex;flex-wrap:wrap;gap:0.4rem;">
                        ${_MKTS_INDEX.map(m => `
                            <label class="ks-mkt-chk-label">
                                <input type="checkbox" name="mkt_sel" value="${m.key}" ${m.key === mainMkt ? 'checked' : ''}>
                                ${m.flag} ${m.label}
                            </label>
                        `).join('')}
                    </div>
                </div>

                <div class="ks-precio-form">
                    <label class="ks-precio-label">
                        Precio de subida
                        <small class="ks-precio-hint">Rec: €${recSubida}</small>
                        <div class="ks-precio-input-wrap">
                            <span>€</span>
                            <input id="ks-precio-subida" class="ks-precio-input" type="number"
                                step="0.01" min="0" placeholder="${recSubida}" value="${recSubida}" />
                        </div>
                    </label>
                    <label class="ks-precio-label">
                        Precio mínimo
                        <small class="ks-precio-hint">Rec: €${recMin}</small>
                        <div class="ks-precio-input-wrap">
                            <span>€</span>
                            <input id="ks-precio-min" class="ks-precio-input" type="number"
                                step="0.01" min="0" placeholder="${recMin}" />
                        </div>
                    </label>
                    <label class="ks-precio-label">
                        Precio máximo
                        <small class="ks-precio-hint">Rec: €${recMax}</small>
                        <div class="ks-precio-input-wrap">
                            <span>€</span>
                            <input id="ks-precio-max" class="ks-precio-input" type="number"
                                step="0.01" min="0" placeholder="${recMax}" value="${recMax}" />
                        </div>
                    </label>
                </div>

                <div class="ks-precio-actions">
                    <button id="ks-precio-guardar" class="btn btn-fba" type="button">
                        Guardar y añadir a ${tipoLabel}
                    </button>
                </div>
            </div>
        </div>
    `;

    document.body.appendChild(panel);
    document.body.classList.add('ks-locked');
    requestAnimationFrame(() => panel.classList.add('ks-precio-panel--visible'));

    function cerrar() {
        panel.classList.remove('ks-precio-panel--visible');
        setTimeout(() => { panel.remove(); document.body.classList.remove('ks-locked'); }, 220);
    }

    panel.querySelectorAll('.ks-precio-panel-close').forEach(btn => btn.addEventListener('click', cerrar));

    document.getElementById('ks-precio-guardar').addEventListener('click', async () => {
        const ps = parseFloat(String(document.getElementById('ks-precio-subida')?.value || '').replace(',', '.')) || null;
        const pm = parseFloat(String(document.getElementById('ks-precio-min')?.value || '').replace(',', '.')) || null;
        const px = parseFloat(String(document.getElementById('ks-precio-max')?.value || '').replace(',', '.')) || null;
        const mktSel = Array.from(panel.querySelectorAll('input[name="mkt_sel"]:checked')).map(el => el.value);
        const mktList = mktSel.length > 0 ? mktSel : [mainMkt];
        cerrar();
        await agregarProducto(metodo, { ...options, precioSubida: ps, precioMin: pm, precioMax: px, marketplaces: mktList });
    });

    const onKey = (e) => { if (e.key === 'Escape') { cerrar(); document.removeEventListener('keydown', onKey); } };
    document.addEventListener('keydown', onKey);
}

/**
 * Agrega el producto a la lista de aprobados
 */
async function agregarProducto(metodo, options = {}) {
    // Asegurar índice válido
    if (!Array.isArray(productosRentables) || productosRentables.length === 0) {
        const redirectTo = (options && typeof options.redirectTo === 'string') ? options.redirectTo : null;
        if (redirectTo) {
            window.location.href = redirectTo;
            return;
        }
        mostrarError('No hay productos para mover');
        return;
    }

    if (indiceActual < 0) indiceActual = 0;
    if (indiceActual >= productosRentables.length) indiceActual = productosRentables.length - 1;

    const producto = productosRentables[indiceActual];
    const precioTienda = getPrecioAmazonActual(producto);
    const redirectTo = (options && typeof options.redirectTo === 'string') ? options.redirectTo : null;
    const precioSubida = (typeof options.precioSubida === 'number' && options.precioSubida > 0) ? options.precioSubida : null;
    const precioMin = (typeof options.precioMin === 'number' && options.precioMin > 0) ? options.precioMin : null;
    const precioMax = (typeof options.precioMax === 'number' && options.precioMax > 0) ? options.precioMax : null;
    const marketplaces = Array.isArray(options.marketplaces) && options.marketplaces.length > 0 ? options.marketplaces : null;

    if (!producto || !producto.id) {
        if (redirectTo) {
            window.location.href = redirectTo;
            return;
        }
        mostrarError('No hay producto actual');
        return;
    }

    if (precioTienda <= 0) {
        mostrarError('Precio inválido');
        return;
    }

    // Validación crítica: no guardar si el producto no tiene rentabilidad positiva
    const precioProveedor = getPrecioProveedorActual(producto);
    const fbaFee = getFbaFeeProducto(producto);
    const calcActual = calcularRentabilidadLocal(precioTienda, precioProveedor, fbaFee);
    const esMetodoFba = (metodo === 'fba');
    const beneficioActual = esMetodoFba ? calcActual.fba.beneficio : calcActual.fbm.beneficio;
    if (beneficioActual <= 0) {
        mostrarError(`No se puede guardar: beneficio ${esMetodoFba ? 'FBA' : 'FBM'} es ${beneficioActual.toFixed(2)}€. Revisa los precios antes de guardar.`);
        return;
    }

    let url = `${BACKEND_URL}/productos-rentables/agregar/${producto.id}/${metodo}?precio_tienda=${precioTienda}`;
    if (precioSubida != null) url += `&precio_subida=${precioSubida}`;
    if (precioMin != null) url += `&precio_min=${precioMin}`;
    if (precioMax != null) url += `&precio_max=${precioMax}`;
    if (marketplaces != null) url += `&marketplaces=${encodeURIComponent(JSON.stringify(marketplaces))}`;

    try {
        const _afetch = window.KS_AUTH?.authFetch ?? fetch;
        const response = await _afetch(url, { method: 'POST' });

        if (response.ok) {
            const data = await response.json();
            mostrarExito(`Agregado como ${metodo === 'fba' ? 'FBA' : 'FBM'}`);

            if (redirectTo) {
                setTimeout(() => {
                    window.location.href = redirectTo;
                }, 250);
                return;
            }

            // Mover: sacar de la lista actual y mostrar el siguiente
            productosRentables.splice(indiceActual, 1);
            if (indiceActual >= productosRentables.length && indiceActual > 0) indiceActual--;

            setTimeout(() => {
                if (productosRentables.length > 0) {
                    mostrarProductoActual();
                } else {
                    mostrarMensajeVacio();
                }
            }, 350);
        } else {
            let detalle = `HTTP ${response.status}`;
            try {
                const errData = await response.json();
                if (errData.detail) detalle = errData.detail;
            } catch (_) {}
            mostrarError(`No se pudo agregar: ${detalle}`);
        }
    } catch (error) {
        console.error('Error agregando producto:', error);
        mostrarError(`Error: ${error.message}`);
    }
}

function initNavMoveTabs() {
    const links = document.querySelectorAll('[data-move]');
    links.forEach((a) => {
        a.addEventListener('click', async (ev) => {
            try {
                ev.preventDefault();
                const dest = (a.getAttribute('data-move') || '').trim().toLowerCase();
                // Si todavía no hay productos cargados, simplemente navega.
                if (!Array.isArray(productosRentables) || productosRentables.length === 0) {
                    window.location.href = a.getAttribute('href') || 'index.html';
                    return;
                }
                if (dest === 'fba') {
                    await mostrarModalPrecioVenta('fba', { redirectTo: 'fba.html' });
                } else if (dest === 'fbm') {
                    await mostrarModalPrecioVenta('dropshipping', { redirectTo: 'fbm.html' });
                } else {
                    window.location.href = a.getAttribute('href') || 'index.html';
                }
            } catch (e) {
                console.error('Error moviendo desde pestaña:', e);
                mostrarError(`Error: ${e.message}`);
            }
        });
    });
}

/**
 * Actualiza el estado de los botones según la posición actual
 */
function actualizarEstadoBotones() {
    const btnAnterior = document.getElementById('btn-anterior');
    const btnSiguiente = document.getElementById('btn-siguiente');
    
    if (btnAnterior) {
        btnAnterior.disabled = indiceActual === 0;
    }
    if (btnSiguiente) {
        const enUltimoCargado = indiceActual === productosRentables.length - 1;
        btnSiguiente.disabled = cargandoMas || (enUltimoCargado && !hayMasProductos);
    }
}

/**
 * Actualiza el indicador de posición
 */
function actualizarIndicador() {
    const indicador = document.getElementById('posicion-productos');
    if (!indicador) return;
    const hayFiltros = proveedorActivoBuscador || filtroNombre || filtroAsin || filtroIsbn ||
        filtroMercados.size > 0 ||
        filtroPrecioMin !== null || filtroPrecioMax !== null ||
        filtroRoiMin !== null || filtroProfitMin !== null || filtroVentasMin !== null || filtroVentasMax !== null;
    const total = hayFiltros ? productosRentables.length : (totalRentablesBackend || productosRentables.length);
    if (productosRentables.length === 0) {
        indicador.textContent = '0 resultados';
    } else {
        indicador.textContent = `${indiceActual + 1} de ${total}`;
    }
}

/**
 * Muestra el mensaje de estado inicial (antes de buscar)
 */
function mostrarMensajeInicial() {
    clearPriceHistory();
    const card = document.getElementById('ks-producto-card');
    const msgVacio = document.getElementById('ks-mensaje-vacio');
    const msgInicial = document.getElementById('ks-mensaje-inicial');
    const indicador = document.getElementById('posicion-productos');

    if (card) card.style.display = 'none';
    if (msgVacio) msgVacio.style.display = 'none';
    if (msgInicial) msgInicial.style.display = 'flex';
    if (indicador) indicador.textContent = '-';
}

/**
 * Muestra mensaje cuando no hay productos
 */
function mostrarMensajeVacio() {
    clearPriceHistory();
    const card = document.getElementById('ks-producto-card');
    const msg = document.getElementById('ks-mensaje-vacio');
    const msgInicial = document.getElementById('ks-mensaje-inicial');
    const indicador = document.getElementById('posicion-productos');

    if (card) card.style.display = 'none';
    if (msg) msg.style.display = 'block';
    if (msgInicial) msgInicial.style.display = 'none';
    if (indicador) indicador.textContent = '0 resultados';
}

/**
 * Función llamada por el botón Buscar.
 */
async function buscarProductos() {
    // El proveedor es obligatorio salvo que se haya puesto ASIN, ISBN, nombre o mercado
    if (!proveedorActivoBuscador) {
        mostrarError('Por favor, selecciona un proveedor o introduce un ASIN / ISBN / nombre.');
        return;
    }

    // Verificar si algún otro filtro tiene valor (opcional)
    const hayFiltros = (
        filtroNombre ||
        filtroAsin ||
        filtroIsbn ||
        filtroPrecioMin !== null ||
        filtroPrecioMax !== null ||
        filtroRoiMin !== null ||
        filtroRoiMax !== null ||
        filtroProfitMin !== null ||
        filtroProfitMax !== null
    );

    buscadorIniciado = true;
    await cargarProductosRentables();
}

/**
 * Muestra un mensaje de éxito
 */
function mostrarExito(mensaje) {
    mostrarMensaje(mensaje, 'exito');
}

/**
 * Muestra un mensaje de error
 */
function mostrarError(mensaje) {
    mostrarMensaje(mensaje, 'error');
}

/**
 * Muestra un mensaje temporal
 */
function mostrarMensaje(mensaje, tipo = 'info') {
    // Eliminar toast anterior si existe
    document.querySelectorAll('.mensaje').forEach(el => el.remove());
    const div = document.createElement('div');
    div.className = `mensaje mensaje-${tipo}`;
    // Saltos de línea para mensajes con puntos separadores
    div.innerHTML = mensaje.split(' · ').join('<br>');
    document.body.appendChild(div);
    // Tiempo proporcional a la longitud del texto (mínimo 4s, +1s cada 40 chars)
    const ms = Math.max(4000, 4000 + Math.floor(mensaje.length / 40) * 1000);
    setTimeout(() => div.remove(), ms);
}

// ── Filtros del Buscador ──────────────────────────────────────────────────────

/**
 * Rellena el selector de proveedor. Essential+ ve todos; Starter solo los 3 primeros.
 * No añade opción "todos" — el usuario usa el botón Limpiar para resetear.
 */
function syncBuscadorProveedorOptions() {
    const sel = document.getElementById('ks-buscador-prov');
    if (!sel) return;

    const cur = proveedorActivoBuscador;

    // Añadir a conocidos los que vengan en la respuesta actual
    todosProductosRentables.forEach(p => {
        if (p.proveedor && !proveedoresConocidos.has(String(p.proveedor).trim())) {
            const dom = String(p.proveedor).trim();
            proveedoresConocidos.set(dom, { dominio: dom, nombre: dom });
        }
    });

    // Filtrar por país activo (si no es "todos")
    const paisActivo = (filtroPaisProveedor || 'todos').toLowerCase();

    let allProviders = Array.from(proveedoresConocidos.keys())
        .filter(Boolean)
        .sort((a, b) => a.localeCompare(b, 'es'));

    if (paisActivo !== 'todos') {
        allProviders = allProviders.filter(p => {
            const region = (proveedoresConocidos.get(p)?.region || '').toLowerCase();
            return region === paisActivo;
        });
    }

    // Si el proveedor activo ya no está en la lista filtrada, resetear (pero nunca resetear __todos__)
    if (cur && cur !== '__todos__' && !allProviders.includes(cur)) {
        proveedorActivoBuscador = '';
    }
    // Si no hay proveedor seleccionado, poner __todos__ por defecto
    if (!proveedorActivoBuscador) proveedorActivoBuscador = '__todos__';
    const curFinal = proveedorActivoBuscador;

    const safeVal = (v) => String(v).replace(/[<>]/g, '');
    const opts = [`<option value="__todos__"${curFinal === '__todos__' ? ' selected' : ''}>Todos</option>`];

    opts.push(...allProviders.map(p => {
        const provData = proveedoresConocidos.get(p);
        const nombre = provData ? (provData.nombre || p) : p;
        return `<option value="${safeVal(p)}"${curFinal === p ? ' selected' : ''}>${safeVal(nombre)}</option>`;
    }));
    sel.innerHTML = opts.join('');
}

/**
 * Aplica todos los filtros activos sobre todosProductosRentables y devuelve el array filtrado.
 */
function _syncVentaEnBtn() {
    const btn = document.getElementById('ks-ventaen-btn');
    const label = document.getElementById('ks-ventaen-label');
    if (!btn || !label) return;
    if (filtroMercados.size === 0) {
        label.innerHTML = 'Sin exclusiones';
        btn.classList.remove('active');
    } else {
        const _flagCode = { 'amazon.es':'es','amazon.de':'de','amazon.fr':'fr','amazon.it':'it','amazon.co.uk':'gb','amazon.nl':'nl','amazon.pl':'pl','amazon.se':'se','amazon.com.be':'be','amazon.com.tr':'tr' };
        const _flagLabel = { 'amazon.es':'España','amazon.de':'Alemania','amazon.fr':'Francia','amazon.it':'Italia','amazon.co.uk':'Reino Unido','amazon.nl':'Países Bajos','amazon.pl':'Polonia','amazon.se':'Suecia','amazon.com.be':'Bélgica','amazon.com.tr':'Turquía' };
        const imgs = [...filtroMercados].map(k => {
            const code = _flagCode[k];
            return `<img src="https://flagcdn.com/w40/${code}.png" width="20" height="14" title="${_flagLabel[k]||k}" style="border-radius:2px;object-fit:cover;display:inline-block;vertical-align:middle">`;
        }).join('');
        label.innerHTML = `<span class="ks-ventaen-flags">${imgs}</span>`;
        btn.classList.add('active');
    }
}

function _syncVentaEnCheckboxes() {
    const drop = document.getElementById('ks-ventaen-dropdown');
    if (!drop) return;
    drop.querySelectorAll('input[name="ventaen"]').forEach(el => {
        el.checked = filtroMercados.has(el.value);
    });
    _syncVentaEnBtn();
}

function aplicarFiltrosArray(source) {
    return source.filter(p => {
        if (proveedorActivoBuscador && proveedorActivoBuscador !== '__todos__' && (p.proveedor || '') !== proveedorActivoBuscador) return false;
        if (filtroNombre) {
            const nombre = (p.nombre || p.nombre_base || p.nombre_proveedor || '').toLowerCase();
            if (!nombre.includes(filtroNombre)) return false;
        }
        if (filtroAsin) {
            const pid = extractAsin(p.url_amazon || '');
            if (!pid.startsWith(filtroAsin)) return false;
        }
        if (filtroIsbn) {
            const pid = extractAsin(p.url_amazon || '');
            if (!pid.startsWith(filtroIsbn)) return false;
        }
        if (filtroMercados.size > 0) {
            const precioProveedor = Number(p.precio_proveedor) || 0;
            const fbaFee = getFbaFeeProducto(p);
            // Mercados con precio conocido (precio_amazon para ES, precios_mercados para el resto)
            const mercadosConPrecio = Object.entries(_KS_MARKET_MULTS).filter(([key]) => {
                const precio = key === 'amazon.es'
                    ? (Number(p.precio_amazon) || 0)
                    : (Number(p.precios_mercados?.[key]) || 0);
                return precio > 0;
            }).map(([key]) => key);
            // Si el producto no tiene datos de ningún mercado no-ES, no excluirlo (sin datos = beneficio de la duda)
            const mercadosNoES = mercadosConPrecio.filter(k => k !== 'amazon.es');
            if (mercadosNoES.length === 0) {
                // Solo tiene precio en ES: excluir si ES está excluido
                if (filtroMercados.has('amazon.es')) return false;
            } else {
                // Tiene precios en varios mercados: excluir solo si todos sus mercados con precio están excluidos
                const tieneAlgunNoExcluido = mercadosConPrecio.some(key => {
                    if (filtroMercados.has(key)) return false;
                    const precio = key === 'amazon.es'
                        ? (Number(p.precio_amazon) || 0)
                        : (Number(p.precios_mercados?.[key]) || 0);
                    const calc = calcularRentabilidadLocal(precio, precioProveedor, fbaFee);
                    return calc.fbm.beneficio > 0 || calc.fba.beneficio > 0;
                });
                if (!tieneAlgunNoExcluido) return false;
            }
        }
        const pprov = Number(p.precio_proveedor) || 0;
        if (filtroPrecioMin !== null && pprov < filtroPrecioMin) return false;
        if (filtroPrecioMax !== null && pprov > filtroPrecioMax) return false;
        if (filtroRoiMin !== null || filtroRoiMax !== null || filtroProfitMin !== null || filtroProfitMax !== null) {
            const calc = calcularRentabilidadLocal(p.precio_amazon, p.precio_proveedor, p.fba_fee);
            const maxRoi = Math.max(calc.fbm.roi, calc.fba.roi);
            const maxProfit = Math.max(calc.fbm.beneficio, calc.fba.beneficio);
            if (filtroRoiMin !== null && maxRoi < filtroRoiMin) return false;
            if (filtroRoiMax !== null && maxRoi > filtroRoiMax) return false;
            if (filtroProfitMin !== null && maxProfit < filtroProfitMin) return false;
            if (filtroProfitMax !== null && maxProfit > filtroProfitMax) return false;
        }
        if (filtroVentasMin !== null || filtroVentasMax !== null) {
            const ventas = p.ventas_estimacion?.ventas_estimadas ?? 0;
            if (filtroVentasMin !== null && ventas < filtroVentasMin) return false;
            if (filtroVentasMax !== null && ventas > filtroVentasMax) return false;
        }
        return true;
    });
}

/**
 * Aplica todos los filtros activos y actualiza la vista.
 */
function aplicarFiltrosBuscador() {
    productosRentables = aplicarFiltrosArray(todosProductosRentables);
    indiceActual = 0;

    actualizarBadgeFiltros();

    if (productosRentables.length > 0) {
        mostrarProductoActual();
        actualizarIndicador();
        actualizarEstadoBotones();
    } else {
        mostrarMensajeVacio();
        actualizarIndicador();
    }
}

/**
 * Resetea todos los filtros del buscador.
 */
function resetFiltrosBuscador() {
    proveedorActivoBuscador = '';
    filtroPaisProveedor = 'todos';
    filtroNombre = '';
    filtroAsin = '';
    filtroIsbn = '';
    filtroMercados = new Set();
    filtroPrecioMin = null;
    filtroPrecioMax = null;
    filtroRoiMin = null;
    filtroRoiMax = null;
    filtroProfitMin = null;
    filtroProfitMax = null;
    filtroVentasMin = null;
    filtroVentasMax = null;

    const paisSel = document.getElementById('ks-buscador-pais');
    if (paisSel) { paisSel.value = 'todos'; }
    const sel = document.getElementById('ks-buscador-prov');
    if (sel) { sel.value = ''; }
    syncBuscadorProveedorOptions();
    const nombreInput = document.getElementById('ks-buscador-nombre');
    if (nombreInput) nombreInput.value = '';
    const asinInput = document.getElementById('ks-buscador-asin');
    if (asinInput) asinInput.value = '';
    const isbnInput = document.getElementById('ks-buscador-isbn');
    if (isbnInput) isbnInput.value = '';
    _syncVentaEnCheckboxes();
    const precioMin = document.getElementById('ks-precio-min');
    if (precioMin) precioMin.value = '';
    const precioMax = document.getElementById('ks-precio-max');
    if (precioMax) precioMax.value = '';
    const roiInput = document.getElementById('ks-buscador-roi');
    if (roiInput) roiInput.value = '';
    const roiMaxInput = document.getElementById('ks-buscador-roi-max');
    if (roiMaxInput) roiMaxInput.value = '';
    const profitInput = document.getElementById('ks-buscador-profit');
    if (profitInput) profitInput.value = '';
    const profitMaxInput = document.getElementById('ks-buscador-profit-max');
    if (profitMaxInput) profitMaxInput.value = '';
    const ventasInput = document.getElementById('ks-buscador-ventas');
    if (ventasInput) ventasInput.value = '';
    const ventasMaxInput = document.getElementById('ks-buscador-ventas-max');
    if (ventasMaxInput) ventasMaxInput.value = '';

    buscadorIniciado = false;
    productosRentables = [];
    todosProductosRentables = [];
    actualizarBadgeFiltros();
    mostrarMensajeInicial();
}

function actualizarBadgeFiltros() {}

// Callback para cuando listas.js termine de cargar el plan
window.__ks_on_plan_loaded = function(plan) {
    syncBuscadorProveedorOptions();
    const p = (plan || '').toLowerCase();
    const isEssentialPlus = ['essential', 'pro', 'enterprise', 'premium', 'admin'].includes(p);
    const isProPlus = ['pro', 'enterprise', 'premium', 'admin'].includes(p);

    // Región: Pro+
    const paisField = document.getElementById('ks-pais-field');
    const paisLock = document.getElementById('ks-pais-lock-badge');
    const paisSel = document.getElementById('ks-buscador-pais');
    if (paisField) {
        if (!isProPlus) {
            if (paisLock) paisLock.style.display = '';
            if (paisSel) {
                paisSel.disabled = true;
                paisSel.style.opacity = '0.5';
                paisSel.style.pointerEvents = 'none';
            }
            paisField.style.cursor = 'pointer';
            paisField.addEventListener('click', () => { window.location.href = 'subscripcion.html'; }, true);
        } else {
            if (paisLock) paisLock.style.display = 'none';
            if (paisSel) { paisSel.disabled = false; paisSel.style.opacity = ''; paisSel.style.pointerEvents = ''; }
        }
    }

    // ROI, Profit, Ventas/mes: Essential+
    [
        { fieldId: 'ks-roi-field',    lockId: 'ks-roi-lock-badge',    inputs: ['ks-buscador-roi', 'ks-buscador-roi-max'] },
        { fieldId: 'ks-profit-field', lockId: 'ks-profit-lock-badge', inputs: ['ks-buscador-profit', 'ks-buscador-profit-max'] },
        { fieldId: 'ks-ventas-field', lockId: 'ks-ventas-lock-badge', inputs: ['ks-buscador-ventas', 'ks-buscador-ventas-max'] },
    ].forEach(({ fieldId, lockId, inputs }) => {
        const field = document.getElementById(fieldId);
        const lock = document.getElementById(lockId);
        if (!field) return;
        if (!isEssentialPlus) {
            if (lock) lock.style.display = '';
            inputs.forEach(id => {
                const el = document.getElementById(id);
                if (el) { el.disabled = true; el.style.opacity = '0.5'; el.style.pointerEvents = 'none'; }
            });
            field.style.cursor = 'pointer';
            field.addEventListener('click', () => { window.location.href = 'subscripcion.html'; }, true);
        } else {
            if (lock) lock.style.display = 'none';
            inputs.forEach(id => {
                const el = document.getElementById(id);
                if (el) { el.disabled = false; el.style.opacity = ''; el.style.pointerEvents = ''; }
            });
        }
    });
};

// ═══════════════════════════════════════════════════════
// Tabla / gráfica ventas Europa (products.js)
// Calibrada para amazon.es. Puntos de referencia reales:
//   BSR 1→~400/mes, BSR 100→~200, BSR 500→~80, BSR 1000→~40,
//   BSR 5000→~15, BSR 10000→~8, BSR 50000→~3, BSR 100000→~2
// ═══════════════════════════════════════════════════════
const _KS_LOOKUP = {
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
const _KS_MARKET_DOMAINS = {
    "amazon.es": "amazon.es", "amazon.de": "amazon.de",
    "amazon.fr": "amazon.fr", "amazon.it": "amazon.it", "amazon.co.uk": "amazon.co.uk",
    "amazon.nl": "amazon.nl", "amazon.pl": "amazon.pl", "amazon.se": "amazon.se",
    "amazon.com.be": "amazon.com.be", "amazon.com.tr": "amazon.com.tr",
};
const _KS_PRICE_RATIO = {
    "amazon.es": 1.00, "amazon.de": 1.05,
    "amazon.fr": 1.03, "amazon.it": 1.02, "amazon.co.uk": 1.08,
    "amazon.nl": 1.01, "amazon.pl": 0.95, "amazon.se": 1.04,
    "amazon.com.be": 1.01, "amazon.com.tr": 0.85,
};
const _KS_MARKET_FLAG_CODE = {
    "amazon.es": "es", "amazon.de": "de",
    "amazon.fr": "fr", "amazon.it": "it", "amazon.co.uk": "gb",
    "amazon.nl": "nl", "amazon.pl": "pl", "amazon.se": "se",
    "amazon.com.be": "be", "amazon.com.tr": "tr",
};
function actualizarColumnaAmazonIndex(marketKey) {
    if (!Array.isArray(productosRentables) || productosRentables.length === 0) return;
    const p = productosRentables[indiceActual];
    if (!p) return;

    // Actualizar mercado activo global y persistir
    mercadoActivoKey = marketKey;
    sessionStorage.setItem('ks_mercado_activo', marketKey);
    sessionStorage.setItem('ks_producto_id', String(p?.id));

    const asin = extractAsin(p.url_amazon);
    const domain = _KS_MARKET_DOMAINS[marketKey];
    const link = asin ? `https://www.${domain}/dp/${asin}` : (p.url_amazon || '#');

    const urlAz = document.getElementById('amazon-link');
    if (urlAz) urlAz.href = link;

    const precioDisplay = document.getElementById('precio-amazon-display');
    if (!precioDisplay) return;

    const precioReal = p.precios_mercados?.[marketKey];
    // disponibilidad_mercados[key] puede ser: true, false, null/undefined (sin datos aún)
    const dispMercado = p.disponibilidad_mercados?.[marketKey];
    const confirmedUnavailable = dispMercado === false;

    if (precioReal != null && precioReal > 0) {
        precioDisplay.textContent = fmtEUR(precioReal);
    } else if (confirmedUnavailable) {
        precioDisplay.innerHTML = '<span style="color:#d32f2f;font-weight:bold">No disponible</span>';
    } else if (marketKey === 'amazon.es' && !isAvailableFlag(p.amazon_available)) {
        precioDisplay.innerHTML = '<span style="color:#d32f2f;font-weight:bold">No disponible</span>';
    } else if (marketKey === 'amazon.es') {
        precioDisplay.textContent = fmtEUR(Number(p.precio_amazon) || 0);
    } else {
        // Sin datos aún para este mercado (aún no se ha analizado)
        precioDisplay.innerHTML = '<span style="color:#94a3b8">Sin datos</span>';
    }

    _renderMktFlags(p, marketKey);

    // Actualizar el input editable con el precio del mercado activo
    // y limpiar override manual para que el mercado activo sea el que manda
    const precioActivoMercado = getPrecioAmazonActual(p);
    preciosAmazonActualizados[p.id] = null; // limpiar override manual al cambiar bandera
    const inputAmazon = document.getElementById('precio-amazon-actualizado');
    if (inputAmazon) {
        inputAmazon.value = precioActivoMercado > 0 ? precioActivoMercado.toFixed(2) : '';
    }

    // Recalcular toda la rentabilidad (FBA, FBM, mensual) con el precio del mercado activo
    renderRentabilidadDual(p);

    const bodyEl = document.getElementById('ks-ventas-europa-body');
    if (bodyEl) _recalcRentabMensual(bodyEl);

    // Actualizar gráfico Keepa al mercado activo
    const _asinK = extractAsin(p.url_amazon);
    const _daysK = parseInt(document.getElementById('ks-keepa-days-idx')?.value || '180', 10);
    _renderKeepa(_asinK, marketKey, _daysK);
    _initKeepaControlsIdx(_asinK, marketKey);

    // Actualizar estado activo de banderas en header
    document.querySelectorAll('.ks-ve__bandera-btn').forEach(btn => {
        btn.classList.toggle('active', btn.title === _KS_MARKET_MULTS[marketKey]?.label);
    });
}

// Detect product's primary market from its URL
function _getProductMainMarket(producto) {
    const url = (producto?.url_amazon || '').toLowerCase();
    if (url.includes('amazon.de')) return 'amazon.de';
    if (url.includes('amazon.fr')) return 'amazon.fr';
    if (url.includes('amazon.it')) return 'amazon.it';
    if (url.includes('amazon.co.uk')) return 'amazon.co.uk';
    if (url.includes('amazon.nl')) return 'amazon.nl';
    if (url.includes('amazon.pl')) return 'amazon.pl';
    if (url.includes('amazon.se')) return 'amazon.se';
    if (url.includes('amazon.com.be')) return 'amazon.com.be';
    if (url.includes('amazon.com.tr')) return 'amazon.com.tr';
    return 'amazon.es';
}

function _renderMktFlags(producto, activeKey) {
    const container = document.getElementById('ks-mkt-flags');
    if (!container) return;

    container.innerHTML = '';
    Object.entries(_KS_MARKET_MULTS).forEach(([key, m]) => {
        if (filtroMercados.has(key)) return; // ocultar mercados excluidos
        const btn = document.createElement('button');
        btn.className = 'ks-mkt-flag-btn' + (key === activeKey ? ' active' : '');
        btn.title = m.label;
        const code = _KS_MARKET_FLAG_CODE[key];
        const img = document.createElement('img');
        img.src = `https://flagcdn.com/w40/${code}.png`;
        img.alt = m.label;
        img.width = 20;
        img.height = 14;
        img.style.cssText = 'display:block;border-radius:2px;object-fit:cover;pointer-events:none';
        btn.appendChild(img);
        btn.addEventListener('click', () => actualizarColumnaAmazonIndex(key));
        container.appendChild(btn);
    });
}
const _KS_MARKET_MULTS = {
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
const _KS_CAT_MAP = {
    "hogar y cocina":"Hogar y cocina","hogar & cocina":"Hogar y cocina","hogar, cocina y menaje":"Hogar y cocina",
    "deportes y aire libre":"Deportes y aire libre","deporte y aire libre":"Deportes y aire libre",
    "electrónica":"Electrónica","electronica":"Electrónica",
    "juguetes y juegos":"Juguetes y juegos",
    "belleza":"Belleza","belleza y cuidado personal":"Belleza",
    "mascotas":"Mascotas","productos para mascotas":"Mascotas",
    "salud y hogar":"Salud y hogar",
    "herramientas y mejoras del hogar":"Herramientas","herramientas":"Herramientas",
    "jardín":"Jardín","jardin":"Jardín",
    "ropa":"Ropa","ropa y accesorios":"Ropa","moda":"Ropa","ropa, zapatos y joyería":"Ropa",
    "alimentación":"Alimentación","alimentación y bebidas":"Alimentación","alimentacion":"Alimentación",
    "oficina":"Oficina","oficina y papelería":"Oficina","papelería":"Oficina",
    "libros":"Libros","libros en catalán":"Libros","libros en catalan":"Libros",
    "literatura":"Libros","novela":"Libros","infantil y juvenil":"Libros","comics":"Libros","cómics":"Libros",
};
function _ksLogInterp(bsr, puntos, mult) {
    if (!puntos || !bsr || bsr <= 0) return 0;
    if (bsr <= puntos[0][0]) return puntos[0][1] * mult;
    if (bsr >= puntos[puntos.length-1][0]) return puntos[puntos.length-1][1] * mult * 0.5;
    for (let i = 0; i < puntos.length-1; i++) {
        const [b0,s0] = puntos[i], [b1,s1] = puntos[i+1];
        if (b0 <= bsr && bsr <= b1) {
            const t = (Math.log(bsr)-Math.log(b0))/(Math.log(b1)-Math.log(b0));
            return Math.exp(Math.log(s0)+t*(Math.log(s1)-Math.log(s0)))*mult;
        }
    }
    return 0;
}
function _ksNormCat(raw) {
    if (!raw) return 'default';
    return _KS_CAT_MAP[raw.toLowerCase().trim()] || raw.trim();
}
function renderVentasEuropa(bsr, catNorm, hasEstimacion, ventasEsBase) {
    const bodyEl = document.getElementById('ks-ventas-europa-body');
    if (!bodyEl) return;
    renderVentasEuropaInto(bodyEl, bsr, catNorm, hasEstimacion, ventasEsBase);
}
function renderVentasEuropaInto(bodyEl, bsr, catNorm, hasEstimacion, ventasEsBase) {
    if (!bsr && (ventasEsBase == null || ventasEsBase <= 0)) {
        hasEstimacion = false;
    }

    const markets = Object.entries(_KS_MARKET_MULTS);
    let vals;
    if (bsr) {
        const tabla = _KS_LOOKUP[catNorm] || _KS_LOOKUP['default'];
        vals = markets.map(([, m]) => Math.round(_ksLogInterp(bsr, tabla, m.mult)));
    } else if (hasEstimacion && ventasEsBase) {
        vals = markets.map(([, m]) => Math.round(ventasEsBase * m.mult));
    } else {
        vals = null;
    }

    // Rango ±30% alrededor del valor central
    function rango(v) {
        const lo = Math.max(1, Math.round(v * 0.7));
        const hi = Math.round(v * 1.3);
        return `${lo.toLocaleString('es-ES')}-${hi.toLocaleString('es-ES')}`;
    }

    let html = '<div class="ks-ve__rows">';
    markets.forEach(([key, m], i) => {
        if (vals) {
            const v = vals[i];
            html += `<div class="ks-ve__row" data-mkt="${key}">
                <span class="ks-ve__row-flag">${m.flag}</span>
                <span class="ks-ve__row-label"><input type="hidden" class="ks-ve-chk" data-market="${key}" data-ventas="${v}">${m.label}</span>
                <span class="ks-ve__row-num">${rango(v)}</span>
            </div>`;
        } else {
            html += `<div class="ks-ve__row" data-mkt="${key}">
                <span class="ks-ve__row-flag">${m.flag}</span>
                <span class="ks-ve__row-label" style="color:#94a3b8">${m.label}</span>
                <span class="ks-ve__row-num ks-ve__row-num--dim">—</span>
            </div>`;
        }
    });
    html += '</div>';

    if (!vals) {
        html += `<div class="ks-ve__empty-state" style="padding:6px 12px 10px;text-align:left;">Pulsa <strong>Analizar</strong> para calcular las ventas estimadas</div>`;
    }

    bodyEl.innerHTML = html;

    _recalcRentabMensual(bodyEl);
}

function _recalcRentabMensual(contextEl) {
    const card = contextEl?.closest?.('.producto-card') || document;
    const el = card.querySelector('#ks-rentab-mensual');
    if (!el) return;
    const chks = card.querySelectorAll('.ks-ve-chk:checked');
    let totalVentas = 0;
    chks.forEach(c => totalVentas += Number(c.dataset.ventas || 0));
    if (totalVentas === 0) { el.textContent = '—'; el.className = 'valor'; return; }

    // Leer precios desde el modelo (no del DOM, que puede mostrar "No disponible"/"Sin datos")
    let precioAmazon = 0;
    let precioProveedor = 0;
    if (Array.isArray(productosRentables) && productosRentables[indiceActual]) {
        const p = productosRentables[indiceActual];
        precioAmazon = getPrecioAmazonActual(p);
        precioProveedor = getPrecioProveedorActual(p);
    } else {
        // fallback: parsear textContent (para uso en otras páginas como listas.js)
        const precioAmazonEl = card.querySelector('.precio-amazon-display, [id*="precio-amazon-display"]');
        const precioProvEl = card.querySelector('.precio-proveedor-display, [id*="precio-proveedor-display"]');
        precioAmazon = precioAmazonEl ? parseFloat(precioAmazonEl.textContent.replace(/[^0-9.,]/g,'').replace(',','.')) : 0;
        precioProveedor = precioProvEl ? parseFloat(precioProvEl.textContent.replace(/[^0-9.,]/g,'').replace(',','.')) : 0;
    }

    if (!precioAmazon || !precioProveedor) { el.textContent = '—'; el.className = 'valor'; return; }

    // Calcular beneficio unitario según FBM/FBA real del producto
    let beneficioUnit = 0;
    {
        const p = Array.isArray(productosRentables) && productosRentables[indiceActual] ? productosRentables[indiceActual] : null;
        const fbaFee = p ? getFbaFeeProducto(p) : 4.50;
        const hazmat = p && window.getHazmatProducto ? window.getHazmatProducto(p) : null;
        const calc = calcularRentabilidadLocal(precioAmazon, precioProveedor, fbaFee, hazmat);
        const rentable = p?.rentable || '';
        if (rentable === 'solo_fba') {
            beneficioUnit = calc.fba.beneficio;
        } else if (rentable === 'solo_fbm') {
            beneficioUnit = calc.fbm.beneficio;
        } else {
            // "si" (ambos rentables) o sin dato: tomar el mayor
            beneficioUnit = Math.max(calc.fbm.beneficio, calc.fba.beneficio);
        }
    }
    const rentabMensual = totalVentas * beneficioUnit;
    el.textContent = rentabMensual >= 0 ? `+${fmtEUR(rentabMensual)}/mes` : `-${fmtEUR(Math.abs(rentabMensual))}/mes`;
    el.className = `valor ${rentabMensual >= 0 ? 'positivo' : 'negativo'}`;
}

// ═══════════════════════════════════════════════════════
// Bloque estimación de ventas — rango, chip confianza, fuente (index)
// ═══════════════════════════════════════════════════════
function _renderVentasEstimacionBlock(producto) {
    const block = document.getElementById('ks-ventas-est-block');
    if (!block) return;

    const est = producto?.ventas_estimacion;
    const override = producto?.ventas_estimadas_override;
    const bsr = producto?.bsr;
    const bsrCat = producto?.bsr_categoria;

    // Sin nada que mostrar
    if (!est && override == null && !bsr) {
        block.style.display = 'none';
        return;
    }
    block.style.display = '';

    const nivelLabel = ['','Amazon badge','Historial BSR','Tabla BSR','Badge+BSR','Sin BSR'];

    if (override != null) {
        block.innerHTML = `
            <div class="ks-vc__head">
                <span class="ks-vc__title">Estimación de ventas</span>
                <span class="ks-vc__nivel ks-vc__nivel--green">Tu dato</span>
            </div>
            <div class="ks-vc__body">
                <div class="ks-vc__rango-principal" style="color:#1e7e34">
                    <strong>${override.toLocaleString('es-ES')}</strong>
                    <span class="ks-vc__rango-unidad">ventas/mes (valor personalizado)</span>
                </div>
                ${bsr ? `<div style="margin-top:5px"><span class="ks-vc__bsr-tag">BSR #${bsr.toLocaleString('es-ES')}${bsrCat ? ' · ' + bsrCat : ''}</span></div>` : ''}
            </div>`;
        return;
    }

    if (!est || est.ventas_estimadas === 0) {
        block.innerHTML = `
            <div class="ks-vc__head">
                <span class="ks-vc__title">Estimación de ventas</span>
                <span class="ks-vc__nivel ks-vc__nivel--muted">Sin datos</span>
            </div>
            <div class="ks-vc__body">
                <div class="ks-vc__empty">Pulsa <strong>Analizar</strong> para estimar ventas</div>
            </div>`;
        return;
    }

    const col = est.color || 'red';
    const colHex = col === 'green' ? '#1e7e34' : col === 'orange' ? '#b45309' : '#b91c1c';
    const confChip = col === 'green' ? 'Alta' : col === 'orange' ? 'Media' : 'Baja';
    const label = nivelLabel[est.nivel] || `Nivel ${est.nivel}`;

    // Fuente de la estimación (campo nuevo del backend, puede no existir en datos viejos)
    const fuenteHtml = est.fuente
        ? `<span class="ks-vc__fuente" title="${est.fuente}">ⓘ ${est.fuente}</span>`
        : '';

    // Aviso solo en nivel 5 (sin datos suficientes)
    const avisoHtml = (est.nivel === 5)
        ? `<div class="ks-vc__aviso-baja">Estimación orientativa, sin datos suficientes</div>`
        : '';

    // Barra de progreso hacia snapshots (si procede)
    const progHtml = (est.snapshots_needed > 0) ? `
        <div class="ks-vc__progress">
            Mejora en ${est.snapshots_needed} verificación${est.snapshots_needed !== 1 ? 'es' : ''} más (${est.snapshots_count}/20)
            <div class="ks-vc__progress-bar"><div class="ks-vc__progress-fill" style="width:${Math.round((est.snapshots_count/20)*100)}%"></div></div>
        </div>` : '';

    block.innerHTML = `
        <div class="ks-vc__head">
            <span class="ks-vc__title">Estimación de ventas</span>
            <span class="ks-vc__nivel ks-vc__nivel--${col}">${label}</span>
        </div>
        <div class="ks-vc__body">
            <div class="ks-vc__rango-principal" style="color:${colHex}">
                Entre <strong>${est.rango_bajo.toLocaleString('es-ES')}</strong>
                y <strong>${est.rango_alto.toLocaleString('es-ES')}</strong>
                <span class="ks-vc__rango-unidad">ventas/mes</span>
            </div>
            <div class="ks-vc__num-secundario" style="color:${colHex}">
                ~${est.ventas_estimadas.toLocaleString('es-ES')}<span>uds/mes estimadas</span>
            </div>
            <div class="ks-vc__meta">
                <span class="ks-vc__conf-chip ks-vc__conf-chip--${col}">${confChip}</span>
                ${bsr ? `<span class="ks-vc__bsr-tag">BSR #${bsr.toLocaleString('es-ES')}${bsrCat ? ' · ' + bsrCat : ''}</span>` : ''}
            </div>
            ${fuenteHtml}
            ${avisoHtml}
            ${progHtml}
        </div>`;
}

// ═══════════════════════════════════════════════════════
// Keepa — historial de precios (index / products.js)
// ═══════════════════════════════════════════════════════
// Mapeo marketplace → código de dominio para la URL de imagen de Keepa
// SOLO estos mercados tienen imagen pública: com,co.uk,de,fr,co.jp,ca,it,es,in,com.mx,com.br,com.au,nl
// pl, se, com.be, com.tr NO están soportados por la API de imagen de Keepa
const _KEEPA_DOMAIN_MAP = {
    "amazon.es":"es","amazon.de":"de","amazon.fr":"fr","amazon.it":"it",
    "amazon.co.uk":"co.uk","amazon.nl":"nl","amazon.com":"com",
};
// Dominios sin soporte de imagen → solo enlace a keepa.com
const _KEEPA_NO_IMG = new Set(["amazon.pl","amazon.se","amazon.com.be","amazon.com.tr"]);

// Mapeo dominio-texto → ID numérico del producto en keepa.com (para el enlace ↗)
const _KEEPA_DOMAIN_ID = {
    "com":1,"co.uk":2,"de":3,"fr":4,"co.jp":5,"ca":6,"it":8,"es":9,"in":10,
    "com.mx":11,"com.br":12,"com.au":13,"nl":14,
    // pl/se/be/tr usan los IDs del widget de keepa.com (no de la API de imagen)
    "pl":13,"se":14,"com.be":15,"com.tr":12,
};

function _keepaImgUrl(asin, domain, days, w, h) {
    return `https://graph.keepa.com/pricehistory.png?asin=${asin}&domain=${domain}&range=${days}&salesrank=1&amazon=1&new=1&width=${w}&height=${h}`;
}
function _keepaLink(asin, mercado) {
    // Para pl/se/be/tr usamos el ID del widget de keepa.com
    const tld = _KEEPA_DOMAIN_MAP[mercado] || mercado.replace('amazon.','');
    const id = _KEEPA_DOMAIN_ID[tld] ?? 1;
    return `https://keepa.com/#!product/${id}-${asin}`;
}

let _keepaDebounceTimer = null;
let _keepaRenderToken = 0;
window._keepaUrlCache = window._keepaUrlCache || {};

function _renderKeepa(asin, mercado, days) {
    clearTimeout(_keepaDebounceTimer);
    _keepaDebounceTimer = setTimeout(() => _renderKeepaImmediate(asin, mercado, days), 800);
}
function _renderKeepaImmediate(asin, mercado, days) {
    const block = document.getElementById('ks-keepa-block-idx');
    const body  = document.getElementById('ks-keepa-body-idx');
    if (!block || !body) return;

    _keepaRenderToken++;
    const token = _keepaRenderToken;

    const keepaBlockEl = document.getElementById('ks-keepa-block-idx');
    const ventasEl     = document.getElementById('ks-ventas-europa');

    if (!asin) {
        body.innerHTML = '<div class="ks-keepa__placeholder">Sin ASIN — pulsa <strong>Analizar</strong></div>';
        return;
    }

    // pl, se, com.be, com.tr no tienen imagen pública en Keepa → ocultar Keepa, expandir ventas
    if (_KEEPA_NO_IMG.has(mercado)) {
        if (keepaBlockEl) keepaBlockEl.classList.add('ks-keepa-hidden');
        if (ventasEl) ventasEl.classList.add('ks-ve-expanded');
        return;
    }

    // Mercado con imagen → mostrar Keepa y quitar expansión de ventas
    if (keepaBlockEl) keepaBlockEl.classList.remove('ks-keepa-hidden');
    if (ventasEl) ventasEl.classList.remove('ks-ve-expanded');
    if (typeof ksAjustarKeepaAltura === 'function') requestAnimationFrame(ksAjustarKeepaAltura);

    const domain = _KEEPA_DOMAIN_MAP[mercado] || 'es';
    const _days = days || 180;
    const imgUrl = _keepaImgUrl(asin, domain, _days, 1600, 400);
    const linkUrl = _keepaLink(asin, mercado);

    body.innerHTML = `
        <div class="ks-keepa__img-wrap" title="Clic para ampliar">
            <a href="${linkUrl}" target="_blank" rel="noopener" class="ks-keepa__open-link">↗</a>
            <img id="ks-keepa-img-idx" src="${imgUrl}" alt="Historial de precios en Amazon"
                class="ks-keepa__img"
                data-token="${token}" data-attempt="0">
        </div>`;

    const img = body.querySelector('#ks-keepa-img-idx');
    if (!img) return;

    const _checkKeepaImg = () => {
        if (parseInt(img.dataset.token) !== token) return;
        if (img.naturalWidth > 0 && img.naturalWidth < 600) {
            body.innerHTML = '<div class="ks-keepa__no-data">No disponemos del gráfico para este mercado</div>';
        } else {
            window._keepaUrlCache[`${asin}|${domain}|${_days}`] = imgUrl;
        }
        if (typeof ksAjustarKeepaAltura === 'function') ksAjustarKeepaAltura();
    };

    img.addEventListener('load', _checkKeepaImg);
    img.addEventListener('error', () => {
        if (parseInt(img.dataset.token) !== token) return;
        body.innerHTML = '<div class="ks-keepa__no-data">No disponemos del gráfico para este mercado</div>';
        if (typeof ksAjustarKeepaAltura === 'function') ksAjustarKeepaAltura();
    });

    // Si la imagen ya estaba en caché, load no se vuelve a disparar
    if (img.complete) _checkKeepaImg();
    img.addEventListener('click', (e) => {
        e.preventDefault();
        _abrirKeepaLightboxIdx(asin, domain, days || 180, linkUrl);
    });
}

function _abrirKeepaLightboxIdx(asin, domain, days, linkUrl) {
    const lb    = document.getElementById('ks-keepa-lightbox-idx');
    const lbImg = document.getElementById('ks-keepa-lightbox-img-idx');
    const lbLnk = document.getElementById('ks-keepa-lightbox-link-idx');
    if (!lb || !lbImg || !lbLnk) return;

    lbImg.src  = _keepaImgUrl(asin, domain, days, 1200, 400);
    lbLnk.href = linkUrl;
    lb.style.display = 'flex';
    document.body.style.overflow = 'hidden';

    const cerrar = () => { lb.style.display = 'none'; document.body.style.overflow = ''; };
    lb.querySelector('.ks-keepa-lightbox__backdrop').onclick = cerrar;
    lb.querySelector('.ks-keepa-lightbox__close').onclick = cerrar;
    lb.querySelector('.ks-keepa-lightbox__content').onclick = (e) => e.stopPropagation();
    const esc = (e) => { if (e.key === 'Escape') { cerrar(); document.removeEventListener('keydown', esc); } };
    document.addEventListener('keydown', esc);
}

function _initKeepaControlsIdx(asin, mercado) {
    const sel = document.getElementById('ks-keepa-days-idx');
    if (!sel) return;
    sel._keepaAsin = asin;
    sel._keepaMercado = mercado;
    if (sel._keepaSet) return;
    sel._keepaSet = true;
    sel.addEventListener('change', () => _renderKeepa(sel._keepaAsin, sel._keepaMercado, parseInt(sel.value, 10)));
}

