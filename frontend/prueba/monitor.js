// Monitor en Tiempo Real del Backend
// Actualiza cada 5 segundos las métricas del sistema

// Declarar BACKEND_URL como variable global (se usa en otros archivos)
// Usa la misma URL del frontend (el proxy de nginx redirige al backend)
if (typeof BACKEND_URL === 'undefined') {
    // Por defecto, usar el proxy del frontend (Nginx) hacia el backend
    window.BACKEND_URL = '/api';
}

console.log('Backend URL (Monitor):', BACKEND_URL);

const KS_UI_SETTINGS_KEY = 'ks_ui_settings_v1';
const KS_UI_LOGS_KEY = 'ks_ui_logs_v1';
const KS_MONITOR_DEVICE_ID_KEY = 'ks_monitor_device_id_v1';
const KS_MONITOR_DEVICE_ALL = '__all__';
const KS_MONITOR_DEVICE_SERVER = '__server__';
const KS_AUTOMATION_PROFILE_OFF = 'apagado';
const KS_AUTOMATION_PROFILE_MANUAL = 'manual';
const KS_AUTOMATION_PROFILES = new Set(['apagado', 'manual', 'ligero', 'medio', 'alto', 'extremo']);
const DEFAULT_UPDATE_INTERVAL_MS = 5000; // 5 segundos
const DEFAULT_UI_SETTINGS = {
    monitorRefreshSec: 5,
    monitorAutoRefresh: true,
    reviewTime: '05:30',
    cpuWarn: 75,
    cpuCrit: 90,
    ramWarn: 75,
    ramCrit: 90,
    defaultGeneralScrapers: 1,
    defaultAmazonScrapers: 1,
    compactMode: false,
    showToasts: true,
    debugLogs: true,
    backendUrlOverride: '',
    backendPort: 8000,
    postgresPort: 5432,
    pgadminPort: 5050,
    dockerFrontendPort: 3000,
    nginxHostProjectPath: '',
    nginxHostPort: 3000,
    frontendLocalPort: 5500
};

let uiSettings = loadUiSettings();
let updateIntervalMs = (uiSettings.monitorRefreshSec || 5) * 1000;

let updateTimer = null;
let lastUpdateTime = null;
let controlsInitialized = false; // Para evitar inicializar múltiples veces

let ksMonitorSelectedDeviceId = '';
let ksMonitorSelectedDeviceName = '';
let ksMonitorIntensitySyncing = false;

let ksMonitorDevicesCache = { ts: 0, list: [] };

let ksFastPollTimer = null;
function ksStartFastPoll() {
    if (ksFastPollTimer) clearInterval(ksFastPollTimer);
    let attempts = 0;
    ksFastPollTimer = setInterval(async () => {
        attempts++;
        await sincronizarEstadoGlobal();
        if (attempts >= 10) { // 10 × 2000ms = 20 segundos
            clearInterval(ksFastPollTimer);
            ksFastPollTimer = null;
        }
    }, 2000);
}

function ksNormalizeAutomationProfile(value) {
    const normalized = String(value || KS_AUTOMATION_PROFILE_MANUAL).trim().toLowerCase();
    return KS_AUTOMATION_PROFILES.has(normalized) ? normalized : KS_AUTOMATION_PROFILE_MANUAL;
}

function ksIsAutomationRunningProfile(profile) {
    const normalized = ksNormalizeAutomationProfile(profile);
    return normalized !== KS_AUTOMATION_PROFILE_MANUAL && normalized !== KS_AUTOMATION_PROFILE_OFF;
}

function ksShouldForceConfiguredInputSync(profile) {
    return ksIsAutomationRunningProfile(profile);
}

function ksGetProtectedMonitorDevice(list) {
    return (Array.isArray(list) ? list : []).find(d => !!d?.protected) || null;
}

function ksGetMonitorIntensitySelect() {
    return document.getElementById('ks-monitor-intensity');
}

function ksGetDeviceAutomationProfile(dev) {
    return ksNormalizeAutomationProfile(dev?.automation_profile);
}

function ksGetDeviceNormalCapacityMax(dev) {
    const max = Number(dev?.normal_capacity_max ?? 0);
    return Number.isFinite(max) && max > 0 ? Math.floor(max) : 500;
}

function ksGetDeviceAmazonCapacityMax(dev) {
    const max = Number(dev?.amazon_capacity_max ?? 0);
    return Number.isFinite(max) && max > 0 ? Math.floor(max) : 500;
}

function ksSyncMonitorIntensityFromDevices(list) {
    const select = ksGetMonitorIntensitySelect();
    if (!select) return;

    let next = KS_AUTOMATION_PROFILE_MANUAL;
    const devices = Array.isArray(list) ? list : [];

    if (ksIsAllDevicesSelection(ksMonitorSelectedDeviceId)) {
        next = KS_AUTOMATION_PROFILE_MANUAL;
    } else if (ksIsServerSelection(ksMonitorSelectedDeviceId)) {
        next = ksGetDeviceAutomationProfile(ksGetProtectedMonitorDevice(devices));
    } else {
        const found = devices.find(d => String(d?.id || '') === String(ksMonitorSelectedDeviceId));
        next = ksGetDeviceAutomationProfile(found);
    }

    ksMonitorIntensitySyncing = true;
    select.value = ksNormalizeAutomationProfile(next);
    ksMonitorIntensitySyncing = false;
}

function ksIsAllDevicesSelection(id) {
    const v = String(id || '');
    return v === '' || v === KS_MONITOR_DEVICE_ALL;
}

function ksIsServerSelection(id) {
    return String(id || '') === KS_MONITOR_DEVICE_SERVER;
}

function ksUpdateScrapersControlVisibility() {
    const box = document.querySelector('.scrapers-control');
    if (!box) return;

    // Visible también en TODOS (permite ejecutar/detener en todos).
    box.classList.toggle('hidden', false);
}

// Evitar que la sincronización pise lo que el usuario escribe.
let ksScraperCountUserEdited = false;
let ksAmazonCountUserEdited = false;

function ksUpdateScrapersControlLabels() {
    const startGen = document.getElementById('start-scrapers-btn');
    const stopGen = document.getElementById('stop-scrapers-btn');
    const startAmz = document.getElementById('start-amazon-btn');
    const stopAmz = document.getElementById('stop-amazon-btn');

    const isAll = ksIsAllDevicesSelection(ksMonitorSelectedDeviceId);

    if (startGen) startGen.textContent = isAll ? 'Añadir a TODOS' : '▶️ Ejecutar';
    if (startAmz) startAmz.textContent = isAll ? 'Añadir a TODOS' : '▶️ Ejecutar';

    if (stopGen && estadoGlobal.generales_activos <= 0) stopGen.textContent = isAll ? '⏹️ Detener TODOS' : '⏹️ Detener';
    if (stopAmz && estadoGlobal.amazon_activos <= 0) stopAmz.textContent = isAll ? '⏹️ Detener TODOS' : '⏹️ Detener';
}

async function ksGetMonitorDevicesCached(maxAgeMs = 5000) {
    const now = Date.now();
    if (ksMonitorDevicesCache.list && (now - ksMonitorDevicesCache.ts) <= maxAgeMs) {
        return ksMonitorDevicesCache.list;
    }
    try {
        const devices = await ksFetchMonitorDevices();
        const list = Array.isArray(devices) ? devices : [];
        ksMonitorDevicesCache = { ts: now, list };
        return list;
    } catch (e) {
        try {
            const devices = await ksFetchMonitorDevicesPublic();
            const list = Array.isArray(devices) ? devices : [];
            ksMonitorDevicesCache = { ts: now, list };
            return list;
        } catch (e2) {
            return Array.isArray(ksMonitorDevicesCache.list) ? ksMonitorDevicesCache.list : [];
        }
    }
}

function ksGetDeviceActiveScraperCounts(dev) {
    const generalesRaw = Number(dev?.active_normal_scrapers);
    const amazonRaw = Number(dev?.active_amazon_scrapers);
    const generales = Number.isFinite(generalesRaw) ? Math.max(0, Math.trunc(generalesRaw)) : 0;
    const amazon = Number.isFinite(amazonRaw) ? Math.max(0, Math.trunc(amazonRaw)) : 0;
    // Nota: NO usar normal_concurrency/amazon_processes como fallback aquí.
    // Esos son valores de configuración (cuántos QUIERES), no cuántos están corriendo.
    // El heartbeat (active_normal_scrapers / active_amazon_scrapers) es la única
    // fuente de verdad para los scrapers activos.
    return { generales, amazon, total: generales + amazon };
}

async function ksApplyDeviceAwareMetricOverrides(metricas) {
    const m = metricas && typeof metricas === 'object' ? metricas : {};

    if (ksIsServerSelection(ksMonitorSelectedDeviceId)) {
        // El dispositivo "Local" corre en un contenedor separado: sus scrapers activos
        // vienen del heartbeat (active_normal_scrapers / active_amazon_scrapers), no del
        // scraper_job_manager del backend. Tomamos el máximo entre lo que dice la base y
        // lo que reporta el device para no perder ninguna fuente.
        const list = await ksGetMonitorDevicesCached(5000);
        const localDev = ksGetProtectedMonitorDevice(list);
        if (localDev) {
            const counts = ksGetDeviceActiveScraperCounts(localDev);
            m.scrapers_generales_activos = Math.max(Number(m.scrapers_generales_activos) || 0, counts.generales);
            m.scrapers_amazon_activos = Math.max(Number(m.scrapers_amazon_activos) || 0, counts.amazon);
            m.total_scrapers_activos = m.scrapers_generales_activos + m.scrapers_amazon_activos;
        }
        return m;
    }

    if (ksIsAllDevicesSelection(ksMonitorSelectedDeviceId)) {
        const list = await ksGetMonitorDevicesCached(5000);
        let sumGenerales = 0;
        let sumAmazon = 0;
        let sumRamUsed = 0;
        let sumRamTotal = 0;
        let sumCores = 0;
        let maxCpu = Number(m.cpu_porcentaje) || 0;
        let maxRam = Number(m.ram_porcentaje) || 0;

        const baseRamUsed = Number(m.ram_used_mb) || 0;
        const baseRamTotal = Number(m.ram_total_mb) || 0;
        const baseCores = Number(m.cpu_cores) || 0;

        for (const dev of list) {
            if (!dev || !dev.online) continue;

            const counts = ksGetDeviceActiveScraperCounts(dev);
            sumGenerales += counts.generales;
            sumAmazon += counts.amazon;

            // Los recursos del dispositivo "protegido" (Local) ya están incluidos en las
            // métricas base que devuelve el backend, así que no los sumamos para evitar
            // doble conteo. Solo sumamos recursos de workers remotos.
            if (!dev.protected) {
                const cpu = Number(dev.cpu_percent);
                const ram = Number(dev.ram_percent);
                if (Number.isFinite(cpu)) maxCpu = Math.max(maxCpu, cpu);
                if (Number.isFinite(ram)) maxRam = Math.max(maxRam, ram);

                const ru = Number(dev.ram_used_mb);
                const rt = Number(dev.ram_total_mb);
                if (Number.isFinite(ru) && ru > 0) sumRamUsed += ru;
                if (Number.isFinite(rt) && rt > 0) sumRamTotal += rt;

                const cores = Number(dev.cpu_cores);
                if (Number.isFinite(cores) && cores > 0) sumCores += cores;
            }
        }

        const baseGen = Number(m.scrapers_generales_activos) || 0;
        const baseAmz = Number(m.scrapers_amazon_activos) || 0;
        m.scrapers_generales_activos = baseGen + sumGenerales;
        m.scrapers_amazon_activos = baseAmz + sumAmazon;
        m.total_scrapers_activos = (Number(m.scrapers_generales_activos) || 0) + (Number(m.scrapers_amazon_activos) || 0);
        m.cpu_porcentaje = maxCpu;
        m.cpu_cores = baseCores + sumCores;
        m.ram_used_mb = baseRamUsed + sumRamUsed;
        m.ram_total_mb = baseRamTotal + sumRamTotal;
        if (Number(m.ram_total_mb) > 0) {
            m.ram_porcentaje = (Number(m.ram_used_mb) / Number(m.ram_total_mb)) * 100;
        } else {
            m.ram_porcentaje = maxRam;
        }
        return m;
    }

    const list = await ksGetMonitorDevicesCached(5000);
    const dev = list.find(d => String(d?.id || '') === String(ksMonitorSelectedDeviceId));
    if (dev) {
        const counts = ksGetDeviceActiveScraperCounts(dev);
        m.scrapers_generales_activos = counts.generales;
        m.scrapers_amazon_activos = counts.amazon;
        m.total_scrapers_activos = counts.total;

        if (dev.cpu_cores != null) m.cpu_cores = Number(dev.cpu_cores) || m.cpu_cores;
        if (dev.ram_used_mb != null) m.ram_used_mb = Number(dev.ram_used_mb) || m.ram_used_mb;
        if (dev.ram_total_mb != null) m.ram_total_mb = Number(dev.ram_total_mb) || m.ram_total_mb;
        if (Number(m.ram_total_mb) > 0) {
            m.ram_porcentaje = (Number(m.ram_used_mb) / Number(m.ram_total_mb)) * 100;
        }
    }
    return m;
}

// Programador de verificación diaria (FBA → FBM)
let ksReviewTimer = null;
let ksReviewInProgress = false;
const KS_REVIEW_ITEM_DELAY_MS = 2500; // delay entre verificaciones para no saturar
const KS_REVIEW_SCRAPERS_TARGET_MAX = 1;
const KS_REVIEW_CONCURRENCY = 2;

let ksReviewProgress = { done: 0, total: 0 };

let ksLogsInitialized = false;
let ksLogsState = {
    mode: 'simple',
    category: 'todo',
    limit: 100,
    from: '',
    to: ''
};

// Total de URLs (misma fuente que "Total URLs en sistema")
let ksTotalUrlsSistema = 0;

function ksSetTotalUrlsSistema(value) {
    const total = Number(value);
    if (!Number.isFinite(total) || total < 0) return false;
    ksTotalUrlsSistema = total;
    return true;
}

document.addEventListener('DOMContentLoaded', function() {
    applyUiSettings(uiSettings);
    initializeTabs();
    initializeMonitor();
    // Inicializar controles SIEMPRE para que la sincronización funcione desde cualquier navegador
    initializeControls();
    controlsInitialized = true;

    // Panel ajustable (solo existe en settings.html)
    initializeAdvancedSettingsPanel();
});

function loadUiSettings() {
    try {
        const raw = localStorage.getItem(KS_UI_SETTINGS_KEY);
        if (!raw) return { ...DEFAULT_UI_SETTINGS };
        const parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== 'object') return { ...DEFAULT_UI_SETTINGS };
        return { ...DEFAULT_UI_SETTINGS, ...parsed };
    } catch (e) {
        console.warn('No se pudo leer settings UI, usando defaults:', e);
        return { ...DEFAULT_UI_SETTINGS };
    }
}

function saveUiSettings(next) {
    uiSettings = { ...DEFAULT_UI_SETTINGS, ...next };
    try {
        localStorage.setItem(KS_UI_SETTINGS_KEY, JSON.stringify(uiSettings));
    } catch (e) {
        console.warn('No se pudo guardar settings UI:', e);
    }
}

function applyUiSettings(settings) {
    uiSettings = { ...DEFAULT_UI_SETTINGS, ...settings };

    // Intervalo de monitorización
    const sec = Math.min(30, Math.max(1, Number(uiSettings.monitorRefreshSec || 5)));
    updateIntervalMs = sec * 1000;

    // Modo compacto (CSS)
    document.body.classList.toggle('ks-compact', !!uiSettings.compactMode);

    // Override de backend URL (solo para pruebas de UI)
    if (uiSettings.backendUrlOverride && typeof uiSettings.backendUrlOverride === 'string') {
        const candidate = uiSettings.backendUrlOverride.trim();
        if (candidate) {
            window.BACKEND_URL = candidate;
        }
    }

    // Reprogramar verificación diaria si cambia la hora
    ksRescheduleDailyReview();

    // Defaults de inputs (si existen)
    const general = document.getElementById('scraper-count');
    if (general) {
        const val = Math.min(10, Math.max(1, Number(uiSettings.defaultGeneralScrapers || 1)));
        general.value = String(val);
    }
    const amazon = document.getElementById('amazon-scraper-count');
    if (amazon) {
        const val = Math.min(5, Math.max(1, Number(uiSettings.defaultAmazonScrapers || 1)));
        amazon.value = String(val);
    }

    // Si el monitor está activo, reiniciar el intervalo con el nuevo valor
    const monitorTab = document.getElementById('monitor-tab');
    if (monitorTab && monitorTab.classList.contains('active') && updateTimer) {
        restartMonitoring();
    }
}

function ksSleep(ms) {
    return new Promise(resolve => setTimeout(resolve, ms));
}

function ksParseHHMM(v) {
    const s = String(v || '').trim();
    const m = s.match(/^(\d{1,2}):(\d{2})$/);
    if (!m) return null;
    const hh = Number(m[1]);
    const mm = Number(m[2]);
    if (!Number.isFinite(hh) || !Number.isFinite(mm)) return null;
    if (hh < 0 || hh > 23) return null;
    if (mm < 0 || mm > 59) return null;
    return { hh, mm, str: `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}` };
}

function ksMsUntilNextTime(hh, mm) {
    const now = new Date();
    const next = new Date(now);
    next.setHours(hh, mm, 0, 0);
    if (next <= now) {
        next.setDate(next.getDate() + 1);
    }
    return Math.max(0, next.getTime() - now.getTime());
}

function ksClampInt(v, min, max) {
    const n = Number(v);
    if (!Number.isFinite(n)) return min;
    return Math.min(max, Math.max(min, Math.trunc(n)));
}

async function ksStopScrapersQuiet(kind, options = {}) {
    const graceful = options && options.graceful === true;
    const url = (kind === 'amazon')
        ? `${BACKEND_URL}/amazon-scrapers/${graceful ? 'detener-todos-elegante' : 'detener-todos'}`
        : `${BACKEND_URL}/scrapers/${graceful ? 'detener-todos-elegante' : 'detener-todos'}`;
    const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' } });
    if (!res.ok) throw new Error(`HTTP ${res.status} (${kind} ${graceful ? 'detener-todos-elegante' : 'detener-todos'})`);
    try { await res.json(); } catch (_) { /* ignore */ }
}

async function ksStartScrapersQuiet(kind, count) {
    const c = ksClampInt(count, 1, 5);
    const createUrl = (kind === 'amazon')
        ? `${BACKEND_URL}/amazon-scrapers/crear?num_scrapers=${c}`
        : `${BACKEND_URL}/scrapers/crear?num_scrapers=${c}`;
    const createRes = await fetch(createUrl, { method: 'POST', headers: { 'Content-Type': 'application/json' } });
    if (!createRes.ok) throw new Error(`HTTP ${createRes.status} (${kind} crear)`);
    const createData = await createRes.json();
    const jobId = createData.job_id;
    if (!jobId) throw new Error(`No job_id en respuesta (${kind} crear)`);

    const startUrl = (kind === 'amazon')
        ? `${BACKEND_URL}/amazon-scrapers/${encodeURIComponent(jobId)}/iniciar`
        : `${BACKEND_URL}/scrapers/${encodeURIComponent(jobId)}/iniciar`;
    const startRes = await fetch(startUrl, { method: 'POST', headers: { 'Content-Type': 'application/json' } });
    if (!startRes.ok) throw new Error(`HTTP ${startRes.status} (${kind} iniciar)`);
    try { await startRes.json(); } catch (_) { /* ignore */ }
}

async function ksGetScrapersSnapshot() {
    // Garantizar estado fresco
    if (typeof sincronizarEstadoGlobal === 'function') {
        await sincronizarEstadoGlobal();
    }
    const maxGenerales = Math.max(0, Number(estadoGlobal?.generales_max ?? 500) || 0);
    const maxAmazon = Math.max(0, Number(estadoGlobal?.amazon_max ?? 500) || 0);
    return {
        generales: ksClampInt(estadoGlobal?.generales_activos ?? 0, 0, maxGenerales),
        amazon: ksClampInt(estadoGlobal?.amazon_activos ?? 0, 0, maxAmazon),
    };
}

async function ksApplyScrapersCounts(next) {
    const maxGenerales = Math.max(0, Number(estadoGlobal?.generales_max ?? 500) || 0);
    const maxAmazon = Math.max(0, Number(estadoGlobal?.amazon_max ?? 500) || 0);
    const targetGenerales = ksClampInt(next?.generales ?? 0, 0, maxGenerales);
    const targetAmazon = ksClampInt(next?.amazon ?? 0, 0, maxAmazon);

    const current = await ksGetScrapersSnapshot();

    // Generales
    if (current.generales !== targetGenerales) {
        if (current.generales > 0) {
            await ksStopScrapersQuiet('generales', { graceful: true });
            await ksSleep(500);
        }
        if (targetGenerales > 0) {
            await ksStartScrapersQuiet('generales', targetGenerales);
            await ksSleep(500);
        }
    }

    // Amazon
    if (current.amazon !== targetAmazon) {
        if (current.amazon > 0) {
            await ksStopScrapersQuiet('amazon');
            await ksSleep(500);
        }
        if (targetAmazon > 0) {
            await ksStartScrapersQuiet('amazon', targetAmazon);
            await ksSleep(500);
        }
    }

    if (typeof sincronizarEstadoGlobal === 'function') {
        await sincronizarEstadoGlobal();
    }
}

function ksRescheduleDailyReview() {
    // Evitar programar si el backend no está definido
    if (typeof BACKEND_URL === 'undefined') return;

    if (ksReviewTimer) {
        clearTimeout(ksReviewTimer);
        ksReviewTimer = null;
    }

    const parsed = ksParseHHMM(uiSettings.reviewTime);
    if (!parsed) return;

    const waitMs = ksMsUntilNextTime(parsed.hh, parsed.mm);
    if (uiSettings.debugLogs) {
        console.log(`⏰ Programada verificación diaria a las ${parsed.str} (en ${(waitMs / 1000 / 60).toFixed(1)} min)`);
    }

    ksReviewTimer = setTimeout(async () => {
        try {
            await ksRunDailyReview();
        } finally {
            // Programar la siguiente ejecución (mañana)
            ksRescheduleDailyReview();
        }
    }, waitMs);
}

function ksUpdateReviewProgressUI() {
    const fill = document.getElementById('ks-review-progress-fill');
    const text = document.getElementById('ks-review-progress-text');
    if (!fill || !text) return;

    const total = Number(ksReviewProgress.total) || 0;
    const done = Number(ksReviewProgress.done) || 0;
    const pct = (total > 0) ? Math.min(100, Math.max(0, Math.round((done / total) * 100))) : 0;

    fill.style.width = `${pct}%`;
    text.textContent = `${pct}%`;
}

function ksSetReviewProgress(done, total) {
    ksReviewProgress = {
        done: Math.max(0, Number(done) || 0),
        total: Math.max(0, Number(total) || 0),
    };
    ksUpdateReviewProgressUI();
}

async function ksFetchAllListaIds(destino) {
    const ids = [];
    let offset = 0;
    const limite = 200;

    while (true) {
        const res = await fetch(`${BACKEND_URL}/listas/${encodeURIComponent(destino)}?limite=${limite}&offset=${offset}`);
        if (!res.ok) throw new Error(`HTTP ${res.status} (listas/${destino})`);
        const data = await res.json();
        const productos = Array.isArray(data.productos) ? data.productos : [];
        productos.forEach(p => {
            if (p && p.id != null && p.en_revision_diaria) {
                let checkedToday = false;
                if (p.ultima_actualizacion_precios) {
                    const d = new Date(p.ultima_actualizacion_precios);
                    const now = new Date();
                    if (d.getUTCFullYear() === now.getUTCFullYear() && 
                        d.getUTCMonth() === now.getUTCMonth() && 
                        d.getUTCDate() === now.getUTCDate()) {
                        checkedToday = true;
                    }
                }
                if (!checkedToday) {
                    ids.push(p.id);
                }
            }
        });
        const total = Number(data.total);

        if (!productos.length) break;
        offset += productos.length;
        if (Number.isFinite(total) && offset >= total) break;
        // Protección si backend no manda total
        if (productos.length < limite) break;
    }

    return ids;
}

async function ksVerifyComparacionQuiet(id) {
    const res = await fetch(`${BACKEND_URL}/comparaciones/${encodeURIComponent(String(id))}/comprobar-precios`, { method: 'POST' });
    if (!res.ok) throw new Error(`HTTP ${res.status} (comprobar-precios ${id})`);
    // Devolver JSON para logging/diagnóstico (best-effort)
    try { return await res.json(); } catch (_) { return null; }
}

async function ksVerifyIdsSequential(destino, ids) {
    // Nota: mantenemos el nombre por compatibilidad, pero ahora procesa de 2 en 2.
    const list = Array.isArray(ids) ? ids : [];
    const conc = Math.max(1, Math.min(3, Number(KS_REVIEW_CONCURRENCY) || 2));
    if (uiSettings.debugLogs) console.log(`🧾 ${destino.toUpperCase()}: ${list.length} items para verificar (x${conc})`);

    for (let i = 0; i < list.length; i += conc) {
        const batch = list.slice(i, i + conc);
        if (uiSettings.debugLogs) {
            const posFrom = i + 1;
            const posTo = Math.min(list.length, i + batch.length);
            console.log(`(${destino.toUpperCase()}) Verificando ${posFrom}-${posTo}/${list.length}`);
        }

        const results = await Promise.allSettled(
            batch.map(async (id) => {
                const data = await ksVerifyComparacionQuiet(id);
                return { id, data };
            })
        );

        results.forEach((r, idx) => {
            const id = batch[idx];
            if (r.status === 'rejected') {
                console.warn(`Error verificando ${destino} id=${id}:`, r.reason);
                ksUiLog('revision', 'Error verificando', {
                    action: 'item',
                    ok: false,
                    destino,
                    comparacion_id: id,
                    error: String(r.reason?.message || r.reason || 'Error'),
                }, 'WARN');
            } else {
                const payload = r.value?.data || null;
                const amazon = payload?.amazon || null;
                const proveedor = payload?.proveedor || null;
                ksUiLog('revision', 'Verificado', {
                    action: 'item',
                    ok: true,
                    destino,
                    comparacion_id: r.value?.id ?? id,
                    amazon_available: amazon?.available,
                    proveedor_available: proveedor?.available,
                    changed_amazon: amazon?.changed,
                    changed_supplier: proveedor?.changed,
                    old_amazon: amazon?.old,
                    new_amazon: amazon?.new,
                    old_supplier: proveedor?.old,
                    new_supplier: proveedor?.new,
                }, 'INFO');
            }
            ksReviewProgress.done += 1;
        });
        ksUpdateReviewProgressUI();

        if (i + conc < list.length) {
            await ksSleep(KS_REVIEW_ITEM_DELAY_MS);
        }
    }
}

async function ksRunDailyReview() {
    if (ksReviewInProgress) {
        if (uiSettings.debugLogs) console.log('⏳ Verificación diaria ya en progreso; se omite esta ejecución.');
        ksUiLog('revision', 'Omitida: ya en progreso', { action: 'skip' }, 'INFO');
        return;
    }

    ksReviewInProgress = true;
    const startedAt = new Date();
    const scrapersBefore = await ksGetScrapersSnapshot();
    const scrapersDuring = {
        generales: scrapersBefore.generales > 0 ? KS_REVIEW_SCRAPERS_TARGET_MAX : 0,
        amazon: scrapersBefore.amazon > 0 ? KS_REVIEW_SCRAPERS_TARGET_MAX : 0,
    };
    try {
        // Reset de progreso
        ksSetReviewProgress(0, 0);

        // Bajar scrapers a 1/1 si estaban corriendo (si estaban a 0, mantener 0)
        if (uiSettings.debugLogs) {
            console.log('Scrapers antes de revisión:', scrapersBefore);
            console.log('Scrapers durante revisión:', scrapersDuring);
        }

        ksUiLog('revision', 'Ajustando scrapers (inicio)', {
            action: 'scrapers',
            phase: 'inicio',
            generales_before: scrapersBefore.generales,
            generales_after: scrapersDuring.generales,
            amazon_before: scrapersBefore.amazon,
            amazon_after: scrapersDuring.amazon,
        }, 'INFO');
        await ksApplyScrapersCounts(scrapersDuring);

        // Prefetch de IDs para un progreso estable 0 → 100
        const idsFba = await ksFetchAllListaIds('fba');
        const idsFbm = await ksFetchAllListaIds('fbm');
        ksSetReviewProgress(0, idsFba.length + idsFbm.length);

        ksUiLog('revision', 'Inicio revisión', {
            action: 'start',
            total: idsFba.length + idsFbm.length,
            fba: idsFba.length,
            fbm: idsFbm.length,
            concurrency: KS_REVIEW_CONCURRENCY,
            delay_ms: KS_REVIEW_ITEM_DELAY_MS,
        }, 'INFO');

        console.log(`▶️ Iniciando verificación diaria (${startedAt.toLocaleString()}): FBA → FBM`);
        await ksVerifyIdsSequential('fba', idsFba);
        await ksSleep(KS_REVIEW_ITEM_DELAY_MS);
        await ksVerifyIdsSequential('fbm', idsFbm);
        ksSetReviewProgress(ksReviewProgress.total, ksReviewProgress.total);
        const finishedAt = new Date();
        console.log(`Verificación diaria completada en ${Math.round((finishedAt - startedAt) / 1000)}s`);

        ksUiLog('revision', 'Fin revisión', {
            action: 'finish',
            seconds: Math.round((finishedAt - startedAt) / 1000),
            total: ksReviewProgress.total,
        }, 'INFO');
    } catch (e) {
        console.error('Error en verificación diaria:', e);
        ksUiLog('revision', 'Error en revisión', { action: 'error', error: String(e?.message || e) }, 'ERROR');
    } finally {
        // Restaurar scrapers al estado previo
        try {
            if (uiSettings.debugLogs) console.log('Restaurando scrapers a:', scrapersBefore);

            ksUiLog('revision', 'Restaurando scrapers (fin)', {
                action: 'scrapers',
                phase: 'fin',
                generales_before: scrapersDuring.generales,
                generales_after: scrapersBefore.generales,
                amazon_before: scrapersDuring.amazon,
                amazon_after: scrapersBefore.amazon,
            }, 'INFO');
            await ksApplyScrapersCounts(scrapersBefore);
        } catch (e) {
            console.warn('No se pudieron restaurar scrapers:', e);
            ksUiLog('revision', 'No se pudieron restaurar scrapers', { action: 'scrapers_error', error: String(e?.message || e) }, 'WARN');
        }

        // Volver a 0% para dejar claro que no está corriendo
        ksSetReviewProgress(0, 0);
        ksReviewInProgress = false;
    }
}

function restartMonitoring() {
    stopMonitoring();
    if (uiSettings.monitorAutoRefresh) {
        startMonitoring();
    }
}

// ============================================
// PANEL AJUSTABLE (settings.html)
// ============================================

function initializeAdvancedSettingsPanel() {
    const root = document.getElementById('ks-advanced-settings');
    if (!root) return;

    const navBtns = root.querySelectorAll('.advanced-nav-btn');
    const cards = root.querySelectorAll('.advanced-card');

    navBtns.forEach(btn => {
        btn.addEventListener('click', () => {
            const section = btn.getAttribute('data-section');
            navBtns.forEach(b => {
                if (b && b.classList) {
                    b.classList.remove('active');
                }
            });
            if (btn && btn.classList) {
                btn.classList.add('active');
            }
            cards.forEach(c => {
                if (c && c.getAttribute && c.style) {
                    c.style.display = (c.getAttribute('data-section') === section) ? 'block' : 'none';
                }
            });

            // Si abrimos la sección IA, refrescar métricas de control.
            if (section === 'ia') {
                ksUpdateIaMetrics();
            }
        });
    });

    // Mostrar solo la primera sección al inicio
    const firstSection = navBtns[0]?.getAttribute('data-section');
    cards.forEach(c => {
        c.style.display = (c.getAttribute('data-section') === firstSection) ? 'block' : 'none';
    });

    const refreshSec = document.getElementById('ks-refresh-sec');
    const refreshSecVal = document.getElementById('ks-refresh-sec-val');
    const autoRefresh = document.getElementById('ks-auto-refresh');

    const reviewTime = document.getElementById('ks-review-time');

    const cpuWarn = document.getElementById('ks-cpu-warn');
    const cpuWarnVal = document.getElementById('ks-cpu-warn-val');
    const cpuCrit = document.getElementById('ks-cpu-crit');
    const cpuCritVal = document.getElementById('ks-cpu-crit-val');
    const ramWarn = document.getElementById('ks-ram-warn');
    const ramWarnVal = document.getElementById('ks-ram-warn-val');
    const ramCrit = document.getElementById('ks-ram-crit');
    const ramCritVal = document.getElementById('ks-ram-crit-val');

    const defGeneral = document.getElementById('ks-default-general');
    const defAmazon = document.getElementById('ks-default-amazon');
    const iaLevel = document.getElementById('ks-ia-level');
    const iaUmbral = document.getElementById('ks-ia-umbral');
    const iaStatus = document.getElementById('ks-ia-status');
    const prefiltroLevel = document.getElementById('ks-prefiltro-level');
    const prefiltroUmbral = document.getElementById('ks-prefiltro-umbral');
    const iaAttempted15m = document.getElementById('ks-ia-attempted-15m');
    const iaSaved15m = document.getElementById('ks-ia-saved-15m');
    const iaRentables15m = document.getElementById('ks-ia-rentables-15m');
    const compact = document.getElementById('ks-compact');
    const showToasts = document.getElementById('ks-show-toasts');
    const debug = document.getElementById('ks-debug');
    const backendOverride = document.getElementById('ks-backend-url');

    // Puertos Docker (host)
    const dockerBackendPort = document.getElementById('ks-docker-backend-port');
    const dockerPostgresPort = document.getElementById('ks-docker-postgres-port');
    const dockerPgadminPort = document.getElementById('ks-docker-pgadmin-port');
    const dockerFrontendPort = document.getElementById('ks-docker-frontend-port');

    // Nginx host (fuera de Docker) - solo existe donde se pinta la UI
    const nginxProjectPath = document.getElementById('ks-nginx-project-path');
    const nginxPort = document.getElementById('ks-nginx-port');
    const nginxOut = document.getElementById('ks-nginx-config-output');
    const nginxCopyConfigBtn = document.getElementById('ks-nginx-copy-config');
    const nginxCopyBackendCmdBtn = document.getElementById('ks-nginx-copy-backend-cmd');
    const nginxCopyCertCmdBtn = document.getElementById('ks-nginx-copy-cert-cmd');

    // Puerto del frontend (para Nginx)
    const feLocalPort = document.getElementById('ks-frontend-local-port');

    const preview = document.getElementById('ks-settings-preview');

    const exportBtn = document.getElementById('ks-btn-export');
    const importBtn = document.getElementById('ks-btn-import');
    const resetBtn = document.getElementById('ks-btn-reset');

    function updatePreview() {
        if (!preview) return;
        preview.textContent = JSON.stringify(uiSettings, null, 2);
    }

    function commit(patch) {
        saveUiSettings({ ...uiSettings, ...patch });
        applyUiSettings(uiSettings);
        updatePreview();
    }

    function ksNormalizeWinPathForNginx(p) {
        const raw = String(p || '').trim();
        if (!raw) return '';
        // Convertir C:\ruta\a\algo -> C:/ruta/a/algo
        return raw.replace(/\\+/g, '/');
    }

    function ksBuildNginxHostConfig(projectPathRaw, portRaw, frontendPortRaw) {
        const projectPath = ksNormalizeWinPathForNginx(projectPathRaw);
        const port = Math.max(1, Math.min(65535, Number(portRaw || 3000)));
        const frontendPort = Math.max(1, Math.min(65535, Number(frontendPortRaw || 5500)));
        const backendPort = Math.max(1, Math.min(65535, Number(uiSettings.backendPort || 8000)));
        if (!projectPath) return '';

        const crt = `${projectPath}/nginx-host/certs/localhost.crt`;
        const key = `${projectPath}/nginx-host/certs/localhost.key`;

        return `# Nginx (HOST Windows) - KingStarFuncional\n` +
            `# 1) Genera certs (dev): powershell -ExecutionPolicy Bypass -File .\\nginx-host\\gen-certs.ps1\n` +
            `# 2) Incluye este fichero en tu nginx.conf (http { include \"${projectPath}/nginx-host/kingstar-local.conf\"; })\n\n` +
            `server {\n` +
            `    # Para que sea accesible desde toda la red (LAN + IP pública), escucha en todas las interfaces\n` +
            `    listen 0.0.0.0:${port} ssl;\n` +
            `    listen [::]:${port} ssl;\n` +
            `    # Acepta tanto localhost como IPs (Host cualquiera)\n` +
            `    server_name _;\n\n` +
            `    ssl_certificate     \"${crt}\";\n` +
            `    ssl_certificate_key \"${key}\";\n\n` +
            `    # Frontend (proxy)\n` +
            `    # Ajusta el puerto destino desde el Panel: \"Puerto del Frontend (para Nginx)\"\n` +
            `    location / {\n` +
            `        proxy_pass http://127.0.0.1:${frontendPort};\n` +
            `        proxy_http_version 1.1;\n` +
            `        proxy_set_header Host $host;\n` +
            `        proxy_set_header X-Real-IP $remote_addr;\n` +
            `        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n` +
            `        proxy_set_header X-Forwarded-Proto $scheme;\n` +
            `    }\n\n` +
            `    location ~* ^/(nginx/|Dockerfile$|docker-compose\\.yml$|\\.env$) { return 404; }\n` +
            `    location ~ /\\. { return 404; }\n\n` +
            `    location /api/ {\n` +
            `        proxy_pass http://127.0.0.1:${backendPort}/;\n` +
            `        proxy_http_version 1.1;\n` +
            `        proxy_set_header Host $host;\n` +
            `        proxy_set_header X-Real-IP $remote_addr;\n` +
            `        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;\n` +
            `        proxy_set_header X-Forwarded-Proto $scheme;\n` +
            `    }\n\n` +
            `}\n`;
    }

    async function ksCopyToClipboard(text) {
        const t = String(text || '');
        if (!t) return false;
        try {
            if (navigator.clipboard && navigator.clipboard.writeText) {
                await navigator.clipboard.writeText(t);
                return true;
            }
        } catch {}

        try {
            const ta = document.createElement('textarea');
            ta.value = t;
            ta.setAttribute('readonly', '');
            ta.style.position = 'fixed';
            ta.style.left = '-9999px';
            document.body.appendChild(ta);
            ta.select();
            const ok = document.execCommand('copy');
            ta.remove();
            return !!ok;
        } catch {
            return false;
        }
    }

    function ksUpdateNginxPreview() {
        if (!nginxOut) return;
        const cfg = ksBuildNginxHostConfig(uiSettings.nginxHostProjectPath, uiSettings.nginxHostPort, uiSettings.frontendLocalPort);
        nginxOut.textContent = cfg || '(rellena la ruta del proyecto para generar la config)';
    }

    function ksGetFrontendLocalPort() {
        return Math.max(1, Math.min(65535, Number(uiSettings.frontendLocalPort || 5500)));
    }

    function ksUpdateFrontendLocalPreview() {
        if (feLocalPort) feLocalPort.value = String(ksGetFrontendLocalPort());
        ksUpdateNginxPreview();
    }

    // Hidratación inicial
    if (refreshSec) refreshSec.value = String(uiSettings.monitorRefreshSec);
    if (refreshSecVal) refreshSecVal.textContent = String(uiSettings.monitorRefreshSec);
    if (autoRefresh) autoRefresh.checked = !!uiSettings.monitorAutoRefresh;
    if (reviewTime) reviewTime.value = ksParseHHMM(uiSettings.reviewTime)?.str || '05:30';
    if (cpuWarn) cpuWarn.value = String(uiSettings.cpuWarn);
    if (cpuWarnVal) cpuWarnVal.textContent = String(uiSettings.cpuWarn);
    if (cpuCrit) cpuCrit.value = String(uiSettings.cpuCrit);
    if (cpuCritVal) cpuCritVal.textContent = String(uiSettings.cpuCrit);
    if (ramWarn) ramWarn.value = String(uiSettings.ramWarn);
    if (ramWarnVal) ramWarnVal.textContent = String(uiSettings.ramWarn);
    if (ramCrit) ramCrit.value = String(uiSettings.ramCrit);
    if (ramCritVal) ramCritVal.textContent = String(uiSettings.ramCrit);
    if (defGeneral) defGeneral.value = String(uiSettings.defaultGeneralScrapers);
    if (defAmazon) defAmazon.value = String(uiSettings.defaultAmazonScrapers);
    if (compact) compact.checked = !!uiSettings.compactMode;
    if (showToasts) showToasts.checked = !!uiSettings.showToasts;
    if (debug) debug.checked = !!uiSettings.debugLogs;
    if (backendOverride) backendOverride.value = uiSettings.backendUrlOverride || '';

    if (dockerBackendPort) dockerBackendPort.value = String(uiSettings.backendPort || 8000);
    if (dockerPostgresPort) dockerPostgresPort.value = String(uiSettings.postgresPort || 5432);
    if (dockerPgadminPort) dockerPgadminPort.value = String(uiSettings.pgadminPort || 5050);
    if (dockerFrontendPort) dockerFrontendPort.value = String(uiSettings.dockerFrontendPort || 3000);

    if (nginxProjectPath) nginxProjectPath.value = uiSettings.nginxHostProjectPath || '';
    if (nginxPort) nginxPort.value = String(uiSettings.nginxHostPort || 3000);
    ksUpdateNginxPreview();

    if (feLocalPort) feLocalPort.value = String(ksGetFrontendLocalPort());
    ksUpdateFrontendLocalPreview();

    updatePreview();

    // Inicializar UI de progreso (si existe)
    ksUpdateReviewProgressUI();

    // Cargar IA (backend) si el control existe
    if (iaLevel) {
        ksLoadIaConfig(iaLevel, iaUmbral, iaStatus, prefiltroLevel, prefiltroUmbral);
        ksUpdateIaMetrics(iaAttempted15m, iaSaved15m, iaRentables15m);
        iaLevel.addEventListener('change', async () => {
            const nivel = Number(iaLevel.value);
            await ksSetIaLevel(nivel, iaUmbral, iaStatus);
        });
    }

    if (prefiltroLevel) {
        prefiltroLevel.addEventListener('change', async () => {
            const nivel = Number(prefiltroLevel.value);
            await ksSetPrefiltroLevel(nivel, prefiltroUmbral, iaStatus);
        });
    }

    // Eventos
    refreshSec?.addEventListener('input', () => {
        const v = Number(refreshSec.value);
        if (refreshSecVal) refreshSecVal.textContent = String(v);
        commit({ monitorRefreshSec: v });
    });
    autoRefresh?.addEventListener('change', () => commit({ monitorAutoRefresh: !!autoRefresh.checked }));

    reviewTime?.addEventListener('change', () => {
        const parsed = ksParseHHMM(reviewTime.value);
        if (!parsed) return;
        commit({ reviewTime: parsed.str });
    });

    cpuWarn?.addEventListener('input', () => {
        const v = Number(cpuWarn.value);
        if (cpuWarnVal) cpuWarnVal.textContent = String(v);
        commit({ cpuWarn: v });
    });
    cpuCrit?.addEventListener('input', () => {
        const v = Number(cpuCrit.value);
        if (cpuCritVal) cpuCritVal.textContent = String(v);
        commit({ cpuCrit: v });
    });
    ramWarn?.addEventListener('input', () => {
        const v = Number(ramWarn.value);
        if (ramWarnVal) ramWarnVal.textContent = String(v);
        commit({ ramWarn: v });
    });
    ramCrit?.addEventListener('input', () => {
        const v = Number(ramCrit.value);
        if (ramCritVal) ramCritVal.textContent = String(v);
        commit({ ramCrit: v });
    });

    defGeneral?.addEventListener('change', () => {
        const v = Math.min(10, Math.max(1, Number(defGeneral.value || 1)));
        defGeneral.value = String(v);
        commit({ defaultGeneralScrapers: v });
    });
    defAmazon?.addEventListener('change', () => {
        const v = Math.min(5, Math.max(1, Number(defAmazon.value || 1)));
        defAmazon.value = String(v);
        commit({ defaultAmazonScrapers: v });
    });

    compact?.addEventListener('change', () => commit({ compactMode: !!compact.checked }));
    showToasts?.addEventListener('change', () => commit({ showToasts: !!showToasts.checked }));
    debug?.addEventListener('change', () => commit({ debugLogs: !!debug.checked }));
    backendOverride?.addEventListener('change', () => commit({ backendUrlOverride: String(backendOverride.value || '').trim() }));

    dockerBackendPort?.addEventListener('change', () => {
        const v = Math.max(1, Math.min(65535, Number(dockerBackendPort.value || 8000)));
        dockerBackendPort.value = String(v);
        commit({ backendPort: v });
        ksUpdateNginxPreview();
    });
    dockerPostgresPort?.addEventListener('change', () => {
        const v = Math.max(1, Math.min(65535, Number(dockerPostgresPort.value || 5432)));
        dockerPostgresPort.value = String(v);
        commit({ postgresPort: v });
    });
    dockerPgadminPort?.addEventListener('change', () => {
        const v = Math.max(1, Math.min(65535, Number(dockerPgadminPort.value || 5050)));
        dockerPgadminPort.value = String(v);
        commit({ pgadminPort: v });
    });
    dockerFrontendPort?.addEventListener('change', () => {
        const v = Math.max(1, Math.min(65535, Number(dockerFrontendPort.value || 3000)));
        dockerFrontendPort.value = String(v);
        commit({ dockerFrontendPort: v });
    });

    nginxProjectPath?.addEventListener('change', () => {
        commit({ nginxHostProjectPath: String(nginxProjectPath.value || '').trim() });
        ksUpdateNginxPreview();
    });
    nginxPort?.addEventListener('change', () => {
        const v = Math.max(1, Math.min(65535, Number(nginxPort.value || 3000)));
        nginxPort.value = String(v);
        commit({ nginxHostPort: v });
        ksUpdateNginxPreview();
    });

    nginxCopyConfigBtn?.addEventListener('click', async () => {
        const cfg = ksBuildNginxHostConfig(uiSettings.nginxHostProjectPath, uiSettings.nginxHostPort, uiSettings.frontendLocalPort);
        if (!cfg) return alert('Primero rellena la ruta del proyecto.');
        const ok = await ksCopyToClipboard(cfg);
        if (!ok) alert('No se pudo copiar al portapapeles.');
    });

    nginxCopyBackendCmdBtn?.addEventListener('click', async () => {
        const cmd = 'cd backend; docker compose up -d backend kingstar_postgres';
        const ok = await ksCopyToClipboard(cmd);
        if (!ok) alert('No se pudo copiar al portapapeles.');
    });

    nginxCopyCertCmdBtn?.addEventListener('click', async () => {
        const cmd = 'powershell -ExecutionPolicy Bypass -File .\\nginx-host\\gen-certs.ps1';
        const ok = await ksCopyToClipboard(cmd);
        if (!ok) alert('No se pudo copiar al portapapeles.');
    });

    feLocalPort?.addEventListener('change', () => {
        const v = Math.max(1, Math.min(65535, Number(feLocalPort.value || 5500)));
        feLocalPort.value = String(v);
        commit({ frontendLocalPort: v });
        ksUpdateFrontendLocalPreview();
    });

    exportBtn?.addEventListener('click', () => {
        try {
            const payload = JSON.stringify(uiSettings, null, 2);
            const blob = new Blob([payload], { type: 'application/json' });
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = 'kingstar-ui-settings.json';
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(url);
        } catch (e) {
            console.error('Error exportando settings:', e);
            alert('No se pudo exportar.');
        }
    });

    importBtn?.addEventListener('click', () => {
        const raw = prompt('Pega aquí el JSON de configuración:');
        if (!raw) return;
        try {
            const parsed = JSON.parse(raw);
            if (!parsed || typeof parsed !== 'object') throw new Error('Formato inválido');
            commit({ ...parsed });
        } catch (e) {
            console.error('Error importando settings:', e);
            alert('JSON inválido.');
        }
    });

    resetBtn?.addEventListener('click', () => {
        if (!confirm('¿Resetear el Panel a valores por defecto?')) return;
        try {
            localStorage.removeItem(KS_UI_SETTINGS_KEY);
        } catch {
            // ignore
        }
        uiSettings = loadUiSettings();
        applyUiSettings(uiSettings);
        location.reload();
    });
}

// ============================================
// IA (backend) - Panel Ajustable
// ============================================

async function ksLoadIaConfig(iaLevelEl, iaUmbralEl, iaStatusEl) {
    try {
        if (iaStatusEl) iaStatusEl.textContent = 'Cargando configuración...';
        const response = await fetch(`${BACKEND_URL}/ia/config`, {
            method: 'GET',
            headers: { 'Accept': 'application/json' }
        });

        if (!response.ok) {
            if (iaStatusEl) iaStatusEl.textContent = `No se pudo cargar IA (HTTP ${response.status})`;
            return;
        }

        const config = await response.json();
        const prefiltroLevelEl = arguments.length >= 4 ? arguments[3] : null;
        const prefiltroUmbralEl = arguments.length >= 5 ? arguments[4] : null;

        if (iaLevelEl && config?.nivel_exigencia) {
            iaLevelEl.value = String(config.nivel_exigencia);
        }
        if (iaUmbralEl) {
            iaUmbralEl.textContent = (config?.umbral_base !== undefined) ? String(config.umbral_base) : '-';
        }

        // Prefiltro (nivel + umbral)
        const nivelesPrefiltro = { 1: 0.30, 2: 0.40, 3: 0.45, 4: 0.50, 5: 0.60 };
        const pfUmbral = (config?.prefiltro !== undefined) ? Number(config.prefiltro) : null;
        let pfNivel = (config?.prefiltro_nivel !== undefined) ? Number(config.prefiltro_nivel) : null;
        if (!Number.isFinite(pfNivel) && Number.isFinite(pfUmbral)) {
            // Inferir nivel más cercano si el backend aún no devuelve prefiltro_nivel.
            let best = 4;
            let bestDelta = Infinity;
            Object.entries(nivelesPrefiltro).forEach(([k, v]) => {
                const delta = Math.abs(pfUmbral - Number(v));
                if (delta < bestDelta) {
                    bestDelta = delta;
                    best = Number(k);
                }
            });
            pfNivel = best;
        }

        if (prefiltroLevelEl && Number.isFinite(pfNivel)) {
            prefiltroLevelEl.value = String(pfNivel);
        }
        if (prefiltroUmbralEl) {
            prefiltroUmbralEl.textContent = Number.isFinite(pfUmbral) ? String(pfUmbral) : '-';
        }

        if (iaStatusEl) iaStatusEl.textContent = 'OK';
    } catch (e) {
        console.error('Error cargando IA:', e);
        if (iaStatusEl) iaStatusEl.textContent = 'Error cargando IA';
    }
}

async function ksSetIaLevel(nivel, iaUmbralEl, iaStatusEl) {
    try {
        if (!Number.isFinite(nivel) || nivel < 1 || nivel > 5) {
            if (iaStatusEl) iaStatusEl.textContent = 'Nivel inválido (1-5)';
            return;
        }

        if (iaStatusEl) iaStatusEl.textContent = 'Guardando...';
        const response = await fetch(`${BACKEND_URL}/ia/config?nivel=${nivel}`, {
            method: 'POST'
        });

        if (!response.ok) {
            if (iaStatusEl) iaStatusEl.textContent = `No se pudo guardar (HTTP ${response.status})`;
            return;
        }

        const data = await response.json();
        const umbral = data?.config?.umbral_base;
        if (iaUmbralEl) iaUmbralEl.textContent = (umbral !== undefined) ? String(umbral) : '-';
        if (iaStatusEl) iaStatusEl.textContent = 'Guardado';

        // Reutilizar el mismo sistema de feedback de la página si está presente
        const nombreNivel = {
            1: 'Muy Fácil',
            2: 'Fácil',
            3: 'Normal',
            4: 'Estricto',
            5: 'Muy Estricto'
        };
        if (typeof showExecutionStatus === 'function') {
            showExecutionStatus(`IA: ${nombreNivel[nivel]} (umbral: ${umbral})`, 'success');
        }
    } catch (e) {
        console.error('Error guardando IA:', e);
        if (iaStatusEl) iaStatusEl.textContent = 'Error guardando';
        if (typeof showExecutionStatus === 'function') {
            showExecutionStatus(`Error IA: ${e.message}`, 'error');
        }
    }
}

async function ksSetPrefiltroLevel(nivel, prefiltroUmbralEl, iaStatusEl) {
    try {
        if (!Number.isFinite(nivel) || nivel < 1 || nivel > 5) {
            if (iaStatusEl) iaStatusEl.textContent = 'Nivel prefiltro inválido (1-5)';
            return;
        }

        if (iaStatusEl) iaStatusEl.textContent = 'Guardando prefiltro...';
        const response = await fetch(`${BACKEND_URL}/ia/config?prefiltro_nivel=${nivel}`, {
            method: 'POST'
        });

        if (!response.ok) {
            if (iaStatusEl) iaStatusEl.textContent = `No se pudo guardar prefiltro (HTTP ${response.status})`;
            return;
        }

        const data = await response.json();
        const pf = data?.config?.prefiltro;
        if (prefiltroUmbralEl) prefiltroUmbralEl.textContent = (pf !== undefined) ? String(pf) : '-';
        if (iaStatusEl) iaStatusEl.textContent = 'Guardado';

        if (typeof showExecutionStatus === 'function') {
            showExecutionStatus(`Prefiltro: nivel ${nivel} (umbral: ${pf})`, 'success');
        }
    } catch (e) {
        console.error('Error guardando prefiltro:', e);
        if (iaStatusEl) iaStatusEl.textContent = 'Error guardando prefiltro';
        if (typeof showExecutionStatus === 'function') {
            showExecutionStatus(`Error prefiltro: ${e.message}`, 'error');
        }
    }
}

async function ksUpdateIaMetrics(attemptedEl, savedEl, rentablesEl) {
    try {
        const aEl = attemptedEl || document.getElementById('ks-ia-attempted-15m');
        const sEl = savedEl || document.getElementById('ks-ia-saved-15m');
        const rEl = rentablesEl || document.getElementById('ks-ia-rentables-15m');

        if (!aEl && !sEl && !rEl) return;

        const shouldPassDevice = (!ksIsAllDevicesSelection(ksMonitorSelectedDeviceId) && !ksIsServerSelection(ksMonitorSelectedDeviceId));
        const metricsUrl = shouldPassDevice
            ? `${BACKEND_URL}/monitor/metricas-actuales?device_id=${encodeURIComponent(ksMonitorSelectedDeviceId)}`
            : `${BACKEND_URL}/monitor/metricas-actuales`;

        const response = await fetch(metricsUrl, {
            method: 'GET',
            headers: { 'Accept': 'application/json' }
        });
        if (!response.ok) return;

        const m = await response.json();
        if (aEl) aEl.textContent = String(m?.comparaciones_intentadas_ultimos_15m ?? '-');
        if (sEl) sEl.textContent = String(m?.comparaciones_guardadas_ultimos_15m ?? '-');
        if (rEl) rEl.textContent = String(m?.productos_rentables_ultimos_15m ?? '-');
    } catch (e) {
        // silencioso: es solo métrica de apoyo
        console.warn('No se pudieron cargar métricas IA:', e);
    }
}

// ============================================
// TABS
// ============================================
function initializeTabs() {
    const tabBtns = document.querySelectorAll('.tab-btn');
    const tabContents = document.querySelectorAll('.tab-content');

    tabBtns.forEach(btn => {
        btn.addEventListener('click', function() {
            const tabName = this.getAttribute('data-tab');
            if (!tabName) return; // Validar que exista tabName
            
            // Remover clase active de todos (con validación)
            tabBtns.forEach(b => {
                if (b && b.classList) {
                    b.classList.remove('active');
                }
            });
            tabContents.forEach(c => {
                if (c && c.classList) {
                    c.classList.remove('active');
                }
            });
            
            // Agregar clase active al clickeado
            if (this.classList) {
                this.classList.add('active');
            }
            
            // Agregar clase active al contenido (con validación)
            const tabContent = document.getElementById(`${tabName}-tab`);
            if (tabContent && tabContent.classList) {
                tabContent.classList.add('active');
            }

            // Si es la pestaña del monitor, iniciar actualización e inicializar controles
            if (tabName === 'monitor') {
                if (uiSettings.monitorAutoRefresh) {
                    startMonitoring();
                } else {
                    stopMonitoring();
                    updateMetrics();
                }
                // Inicializar controles solo una vez cuando el tab está visible
                if (!controlsInitialized) {
                    setTimeout(() => {
                        initializeControls();
                        controlsInitialized = true;
                    }, 100); // Pequeño delay para asegurar que el DOM está visible
                }
            } else if (tabName === 'logs') {
                ksEnsureLogsTab();
                ksRefreshLogs();
            } else {
                stopMonitoring();
            }
        });
    });
}

// ============================================
// LOGS (settings.html)
// ============================================

function ksEnsureLogsTab() {
    if (ksLogsInitialized) return;
    const tab = document.getElementById('logs-tab');
    if (!tab) return;

    const modeGroup = document.getElementById('ks-logs-mode');
    const catGroup = document.getElementById('ks-logs-cats');
    const limitGroup = document.getElementById('ks-logs-limit');
    const fromInput = document.getElementById('ks-logs-from');
    const toInput = document.getElementById('ks-logs-to');
    const refreshBtn = document.getElementById('ks-logs-refresh');

    modeGroup?.querySelectorAll('button[data-mode]')?.forEach(btn => {
        btn.addEventListener('click', () => {
            const v = String(btn.getAttribute('data-mode') || '').trim();
            if (!v) return;
            ksLogsState.mode = v;
            ksSetActiveChip(modeGroup, 'data-mode', v);
            ksRefreshLogs();
        });
    });

    catGroup?.querySelectorAll('button[data-category]')?.forEach(btn => {
        btn.addEventListener('click', () => {
            const v = String(btn.getAttribute('data-category') || '').trim();
            if (!v) return;
            ksLogsState.category = v;
            ksSetActiveChip(catGroup, 'data-category', v);
            ksRefreshLogs();
        });
    });

    limitGroup?.querySelectorAll('button[data-limit]')?.forEach(btn => {
        btn.addEventListener('click', () => {
            const v = Number(btn.getAttribute('data-limit') || 0);
            if (!Number.isFinite(v) || v <= 0) return;
            ksLogsState.limit = v;
            ksSetActiveChip(limitGroup, 'data-limit', String(v));
            ksRefreshLogs();
        });
    });

    fromInput?.addEventListener('change', () => {
        ksLogsState.from = String(fromInput.value || '');
        ksRefreshLogs();
    });
    toInput?.addEventListener('change', () => {
        ksLogsState.to = String(toInput.value || '');
        ksRefreshLogs();
    });
    refreshBtn?.addEventListener('click', () => ksRefreshLogs());

    ksLogsInitialized = true;
}

function ksSetActiveChip(container, attrName, value) {
    if (!container) return;
    container.querySelectorAll(`button[${attrName}]`).forEach(b => {
        const v = String(b.getAttribute(attrName) || '').trim();
        b.classList.toggle('active', v === value);
    });
}

function ksCategoryLabel(category) {
    const c = String(category || '').toLowerCase();
    const map = {
        todo: 'Todo',
        // Nuevos nombres
        navegaciones: 'Navegaciones',
        comparaciones: 'Comparaciones',
        revision: 'Revisión',
        scraper_script: 'Scraper script',
        // Compatibilidad con logs antiguos
        scrapper_url: 'Navegaciones',
        scraper_url: 'Navegaciones',
        comparador: 'Comparaciones',
        eliminados_productos: 'Eliminados',
        productos_guardados: 'Guardados',
        productos_fbm: 'FBM',
        productos_fba: 'FBA',
        fallos_web: 'Fallos web',
    };
    return map[c] || c || '—';
}

function ksFormatTsLocal(ts) {
    try {
        if (!ts) return '';
        const d = new Date(ts);
        if (Number.isNaN(d.getTime())) return String(ts);
        return d.toLocaleString();
    } catch {
        return String(ts || '');
    }
}

function ksToBackendIso(datetimeLocalValue) {
    if (!datetimeLocalValue) return '';
    try {
        const d = new Date(datetimeLocalValue);
        if (Number.isNaN(d.getTime())) return '';
        return d.toISOString().replace('Z', '+00:00');
    } catch {
        return '';
    }
}

function ksHumanizeLog(entry) {
    const cat = String(entry?.category || '').toLowerCase();
    const msg = String(entry?.message || '').trim();

    if (cat === 'revision') {
        const destino = entry?.destino ? String(entry.destino).toUpperCase() : '';
        const id = entry?.comparacion_id ?? entry?.id ?? null;
        const action = entry?.action ? String(entry.action) : '';

        if (action === 'start') {
            const total = entry?.total != null ? String(entry.total) : '';
            return { title: `Revisión: inicio${total ? ` (${total})` : ''}`, detail: msg };
        }
        if (action === 'item') {
            const ok = entry?.ok;
            const manualTag = entry?.manual ? ' · MANUAL' : '';
            const head = `Revisión: ${destino || 'ITEM'}${id != null ? ` (ID ${id})` : ''} · ${ok === false ? 'ERROR' : 'OK'}${manualTag}`;
            const parts = [];

            if (entry?.amazon_available === false) parts.push('Amazon: NO disponible');
            if (entry?.proveedor_available === false) parts.push('Proveedor: NO disponible');

            if (entry?.changed_amazon === true) parts.push(`Amazon: ${entry?.old_amazon} → ${entry?.new_amazon}`);
            if (entry?.changed_supplier === true) parts.push(`Prov: ${entry?.old_supplier} → ${entry?.new_supplier}`);
            if (entry?.error) parts.push(String(entry.error));
            return { title: head, detail: parts.join(' · ') || msg };
        }
        if (action === 'finish') {
            const seconds = entry?.seconds != null ? String(entry.seconds) : '';
            return { title: `Revisión: fin${seconds ? ` (${seconds}s)` : ''}`, detail: msg };
        }
        if (action === 'scrapers') {
            const phase = entry?.phase ? String(entry.phase) : '';
            const head = `Revisión: scrapers ${phase || ''}`.trim();
            const parts = [];
            if (entry?.generales_before != null) parts.push(`Gen: ${entry.generales_before} → ${entry.generales_after}`);
            if (entry?.amazon_before != null) parts.push(`Az: ${entry.amazon_before} → ${entry.amazon_after}`);
            return { title: head, detail: parts.join(' · ') || msg };
        }
        return { title: `Revisión: ${msg || 'evento'}`.trim(), detail: '' };
    }

    if (cat === 'comparador' || cat === 'comparaciones') {
        const nombre = entry?.nombre_amazon || entry?.nombre || null;
        const proveedor = entry?.proveedor || entry?.nombre_proveedor || null;
        const id = entry?.comparacion_id ?? null;

        const sonMismo = entry?.son_mismo;
        const motivo = entry?.motivo || null;
        const razon = entry?.razon || null;
        const score = entry?.score;
        const scoreRapido = entry?.score_rapido;
        const umbralPrefiltro = entry?.umbral_prefiltro;
        const evaluadosIa = entry?.evaluados_ia;
        const descartadosPrefiltro = entry?.descartados_prefiltro;
        const saltadosBlacklist = entry?.saltados_blacklist;

        const aOld = entry?.old_amazon;
        const aNew = entry?.new_amazon;
        const pOld = entry?.old_supplier;
        const pNew = entry?.new_supplier;
        const aAvail = entry?.amazon_available;
        const pAvail = entry?.proveedor_available;

        const head = `Comparaciones: ${nombre ? `“${nombre}”` : 'comparación'}${id != null ? ` (ID ${id})` : ''}${proveedor ? ` vs ${proveedor}` : ''}`;
        const parts = [];

        if (aAvail === false) parts.push('Amazon: NO disponible');
        if (pAvail === false) parts.push('Proveedor: NO disponible');

        if (aOld != null || aNew != null) {
            if (aOld !== aNew && aNew != null) parts.push(`Amazon: ${aOld} → ${aNew}`);
        }
        if (pOld != null || pNew != null) {
            if (pOld !== pNew && pNew != null) parts.push(`Proveedor: ${pOld} → ${pNew}`);
        }

        // Caso especial: el comparador/IA concluyó explícitamente que NO es el mismo producto.
        if (sonMismo === false) {
            parts.push(`No coincide${motivo ? ` (${motivo})` : ''}`);
            if (razon) parts.push(String(razon));

            const nums = [];
            if (typeof scoreRapido === 'number' && Number.isFinite(scoreRapido)) nums.push(`pre-filtro ${scoreRapido.toFixed(2)}`);
            if (typeof umbralPrefiltro === 'number' && Number.isFinite(umbralPrefiltro)) nums.push(`umbral ${umbralPrefiltro.toFixed(2)}`);
            if (typeof score === 'number' && Number.isFinite(score)) nums.push(`IA ${score.toFixed(3)}`);
            if (nums.length) parts.push(nums.join(' · '));

            const counts = [];
            if (typeof evaluadosIa === 'number') counts.push(`IA: ${evaluadosIa}`);
            if (typeof descartadosPrefiltro === 'number') counts.push(`prefiltro: ${descartadosPrefiltro}`);
            if (typeof saltadosBlacklist === 'number') counts.push(`blacklist: ${saltadosBlacklist}`);
            if (counts.length) parts.push(counts.join(' · '));
        }

        return { title: head, detail: parts.join(' · ') || msg };
    }

    if (cat === 'eliminados_productos') {
        const nombre = entry?.nombre || null;
        const destino = entry?.destino || null;
        const id = entry?.comparacion_id ?? entry?.producto_id ?? null;
        const head = `Eliminados: ${nombre ? `“${nombre}”` : 'producto/comparación'}${id != null ? ` (ID ${id})` : ''}`;
        const detail = `${destino ? `Lista: ${destino}. ` : ''}${msg}`.trim();
        return { title: head, detail };
    }

    if (cat === 'productos_fba' || cat === 'productos_fbm') {
        const nombre = entry?.nombre || null;
        const id = entry?.comparacion_id ?? entry?.producto_id ?? null;
        const head = `${cat === 'productos_fba' ? 'FBA' : 'FBM'}: movido a lista${id != null ? ` (ID ${id})` : ''}${nombre ? ` · “${nombre}”` : ''}`;
        return { title: head, detail: msg };
    }

    if (cat === 'productos_guardados') {
        const nombre = entry?.nombre || null;
        const id = entry?.id ?? null;
        const head = `Guardados: ${msg}${id != null ? ` (ID ${id})` : ''}`;
        return { title: head, detail: nombre ? `Producto: “${nombre}”` : '' };
    }

    if (cat === 'fallos_web') {
        const method = entry?.method || '';
        const path = entry?.path || '';
        const code = entry?.status_code || '';
        const head = `Fallo web: ${method} ${path}`.trim();
        return { title: head, detail: `${code ? `HTTP ${code}. ` : ''}${msg}`.trim() };
    }

    if (cat === 'scraper_url' || cat === 'scrapper_url' || cat === 'navegaciones') {
        const job = entry?.job_id ? `Job ${entry.job_id}` : '';
        const file = entry?.file ? `(${entry.file})` : '';
        const head = `Navegaciones: ${job} ${file}`.trim();
        return { title: head || 'Navegaciones', detail: msg };
    }

    if (cat === 'scraper_script') {
        const url = entry?.url || '';
        const sid = entry?.scraper_id ? String(entry.scraper_id) : '';
        const found = entry?.productos_encontrados;
        const fuente = entry?.fuente;

        const head = `Scraper script: ${sid ? `${sid} · ` : ''}${url || 'URL'}`.trim();
        const parts = [];
        if (typeof found === 'number') parts.push(`Productos: ${found}`);
        if (fuente) parts.push(`Fuente: ${fuente}`);
        if (entry?.motivo) parts.push(String(entry.motivo));
        if (entry?.error) parts.push(String(entry.error));
        return { title: head, detail: (parts.join(' · ') || msg).trim() };
    }

    return { title: `${ksCategoryLabel(cat)}: ${msg || 'evento'}`.trim(), detail: '' };
}

function ksReadUiLogs(limit = 500) {
    try {
        const raw = localStorage.getItem(KS_UI_LOGS_KEY);
        if (!raw) return [];
        const parsed = JSON.parse(raw);
        if (!Array.isArray(parsed)) return [];
        const items = parsed.filter(x => x && typeof x === 'object');
        if (items.length <= limit) return items;
        return items.slice(items.length - limit);
    } catch {
        return [];
    }
}

function ksAppendUiLog(entry, maxItems = 4000) {
    try {
        const current = ksReadUiLogs(maxItems + 200);
        current.push(entry);
        if (current.length > maxItems) {
            current.splice(0, current.length - maxItems);
        }
        localStorage.setItem(KS_UI_LOGS_KEY, JSON.stringify(current));
    } catch (e) {
        // No romper la app por un log
        console.warn('No se pudo guardar UI log:', e);
    }
}

function ksUiLog(category, message, fields = {}, level = 'INFO') {
    const entry = {
        ts: new Date().toISOString(),
        level,
        category,
        message,
        source: 'frontend',
        ...(fields && typeof fields === 'object' ? fields : {}),
    };
    ksAppendUiLog(entry);
}

function ksFormatLogLine(entry) {
    const ts = entry?.ts ? String(entry.ts) : '';
    const level = entry?.level ? String(entry.level) : '';
    const category = entry?.category ? String(entry.category) : '';
    const message = entry?.message ? String(entry.message).trimEnd() : '';

    const extras = { ...(entry || {}) };
    delete extras.ts;
    delete extras.level;
    delete extras.category;
    delete extras.message;
    delete extras.source;

    let extraStr = '';
    try {
        const keys = Object.keys(extras);
        if (keys.length) {
            extraStr = ' ' + JSON.stringify(extras);
            if (extraStr.length > 280) {
                extraStr = extraStr.slice(0, 277) + '…';
            }
        }
    } catch {
        extraStr = '';
    }

    const left = [ts, level, category].filter(Boolean).join(' ');
    return `${left}${left ? ' | ' : ''}${message}${extraStr}`.trim();
}

function ksIsInterestingJobLog(entry) {
    if (String(entry?.source || '') !== 'job') return true;

    const msg = String(entry?.message || '').trim();
    if (!msg) return false;

    const low = msg.toLowerCase();

    // Filtrar ruido típico de SQLAlchemy / SQL
    const noise = [
        'sqlalchemy.engine.engine',
        'begin (implicit)',
        'commit',
        'rollback',
        'insert into ',
        'select ',
        'delete from ',
        '[cached since',
    ];
    if (noise.some(n => low.includes(n))) return false;

    // Mantener señales útiles del scraper Amazon
    const keep = [
        'producto:',
        'búsqueda amazon',
        'encontrados',
        'extracción completada',
        'resumen del producto',
        'sin coincidencias',
        'warning',
        'error',
        'exception',
        'traceback',
    ];
    if (keep.some(k => low.includes(k))) return true;

    // También conservar líneas con símbolos típicos de estado
    if (msg.includes('✓') || msg.includes('⚠️') || msg.includes('🔍')) return true;

    return false;
}

async function ksRefreshLogs() {
    const simpleBox = document.getElementById('ks-logs-simple');
    const proBox = document.getElementById('ks-logs-pro');
    const statusEl = document.getElementById('ks-logs-status');
    if (!simpleBox || !proBox) return;

    const category = String(ksLogsState.category || 'todo');
    const limit = Math.max(1, Number(ksLogsState.limit || 100));
    const startIso = ksToBackendIso(ksLogsState.from);
    const endIso = ksToBackendIso(ksLogsState.to);

    if (statusEl) statusEl.textContent = 'Cargando…';

    try {
        let records = [];

        // 1) Backend logs (JSONL + job logs)
        const qs = new URLSearchParams({
            category: category,
            limit: String(Math.max(300, limit * 5)),
        });
        if (startIso) qs.set('start', startIso);
        if (endIso) qs.set('end', endIso);

        const url = `${BACKEND_URL}/logs?${qs.toString()}`;
        const res = await fetch(url, { method: 'GET', headers: { 'Accept': 'application/json' } });
        if (res.ok) {
            const data = await res.json();
            if (Array.isArray(data?.records)) {
                records = data.records;
            }
        } else {
            // si el backend falla, igual mostramos local
            console.warn('⚠️ /logs HTTP', res.status);
        }

        // 2) Local logs (UI)
        if (category === 'productos_guardados' || category === 'revision' || category === 'todo') {
            const allowed = (category === 'todo') ? ['productos_guardados', 'revision'] : [category];
            const local = ksReadUiLogs(6000)
                .filter(x => allowed.includes(String(x?.category || '')))
                .map(x => ({ ...x, source: 'frontend' }));
            records = records.concat(local);
        }

        // Filtrado por fecha (aplica a Simple y Pro). Si hay filtro, se excluyen entradas sin ts.
        const fromMs = ksLogsState.from ? new Date(ksLogsState.from).getTime() : null;
        const toMs = ksLogsState.to ? new Date(ksLogsState.to).getTime() : null;
        if (fromMs || toMs) {
            records = records.filter(r => {
                if (!r?.ts) return false;
                const t = new Date(String(r.ts)).getTime();
                if (Number.isNaN(t)) return false;
                if (fromMs && t < fromMs) return false;
                if (toMs && t > toMs) return false;
                return true;
            });
        }

        // Orden por ts (si existe): más recientes primero.
        // Si falta `ts` lo tratamos como "muy antiguo" para que no tape los logs recientes.
        records.sort((a, b) => {
            const ta = a?.ts ? String(a.ts) : '';
            const tb = b?.ts ? String(b.ts) : '';
            return tb.localeCompare(ta);
        });

        if (records.length > limit) {
            records = records.slice(0, limit);
        }

        const mode = String(ksLogsState.mode || 'simple');
        simpleBox.classList.toggle('hidden', mode !== 'simple');
        proBox.classList.toggle('hidden', mode === 'simple');

        // Separación “Simple” vs “Profesional”: en Simple mostramos una versión “útil” de los job logs
        let renderRecords = records;
        if (mode === 'simple') {
            renderRecords = records.filter(r => ksIsInterestingJobLog(r));
        }

        if (renderRecords.length > limit) {
            renderRecords = renderRecords.slice(0, limit);
        }

        const now = new Date();
        const updated = now.toLocaleTimeString();
        if (statusEl) statusEl.textContent = `${renderRecords.length} · ${ksCategoryLabel(category)} · ${updated}`;

        if (mode === 'pro') {
            const blocks = renderRecords.map(r => {
                try {
                    return JSON.stringify(r, null, 2);
                } catch {
                    return String(r);
                }
            });
            proBox.textContent = blocks.length ? blocks.join('\n\n----\n\n') : 'Sin logs.';
        } else {
            ksRenderLogsSimple(simpleBox, renderRecords);
        }
    } catch (e) {
        console.warn('No se pudieron cargar logs:', e);
        simpleBox.textContent = 'No se pudieron cargar los logs.';
        proBox.textContent = '';
        if (statusEl) statusEl.textContent = 'Error';
    }
}

function ksRenderLogsSimple(container, records) {
    try {
        container.textContent = '';
        if (!records || !records.length) {
            container.textContent = 'Sin logs.';
            return;
        }

        const frag = document.createDocumentFragment();
        records.forEach(r => {
            const row = document.createElement('div');
            row.className = 'ks-log-row';

            const meta = document.createElement('div');
            meta.className = 'ks-log-meta';

            const ts = document.createElement('span');
            ts.className = 'ks-log-badge';
            ts.textContent = r?.ts ? ksFormatTsLocal(r.ts) : '—';

            const cat = document.createElement('span');
            cat.className = 'ks-log-badge';
            cat.textContent = ksCategoryLabel(r?.category);

            const src = document.createElement('span');
            src.className = 'ks-log-badge';
            src.textContent = String(r?.source || 'backend');

            meta.appendChild(ts);
            meta.appendChild(cat);
            meta.appendChild(src);

            const { title, detail } = ksHumanizeLog(r);

            const msg = document.createElement('div');
            msg.className = 'ks-log-msg';
            msg.textContent = title || String(r?.message || '');

            const fields = document.createElement('div');
            fields.className = 'ks-log-fields';
            fields.textContent = detail || '';

            row.appendChild(meta);
            row.appendChild(msg);
            if (fields.textContent) row.appendChild(fields);

            frag.appendChild(row);
        });

        container.appendChild(frag);
    } catch (e) {
        console.warn('Error renderizando logs:', e);
        container.textContent = 'Error renderizando logs.';
    }
}

// ============================================
// MONITORIZACIÓN
// ============================================
function initializeMonitor() {
    ksInitMonitorDevicePicker();

    // Iniciar monitorización si la pestaña monitor está activa
    const monitorTab = document.getElementById('monitor-tab');
    if (monitorTab && monitorTab.classList.contains('active')) {
        if (uiSettings.monitorAutoRefresh) {
            startMonitoring();
        } else {
            stopMonitoring();
            updateMetrics();
        }
    }
}

function ksSetMonitorDevice(id, name) {
    const rawId = String(id || '');
    // Compatibilidad: antes "TODOS" era "".
    const normalizedId = (rawId === '') ? KS_MONITOR_DEVICE_ALL : rawId;
    ksMonitorSelectedDeviceId = normalizedId;

    if (ksIsAllDevicesSelection(normalizedId)) {
        ksMonitorSelectedDeviceName = 'TODOS';
    } else if (ksIsServerSelection(normalizedId)) {
        ksMonitorSelectedDeviceName = 'Local';
    } else {
        ksMonitorSelectedDeviceName = String(name || '');
    }
    try {
        localStorage.setItem(KS_MONITOR_DEVICE_ID_KEY, ksMonitorSelectedDeviceId);
    } catch (_) {
        // ignore
    }

    ksScraperCountUserEdited = false;
    ksAmazonCountUserEdited = false;

    ksUpdateScrapersControlVisibility();
    ksUpdateScrapersControlLabels();
}

async function ksFetchMonitorDevices() {
    const api = window.KS_AUTH;
    if (api && typeof api.authFetch === 'function') {
        const res = await api.authFetch(`${BACKEND_URL}/monitor/devices`, { method: 'GET' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json();
    }

    const res = await fetch(`${BACKEND_URL}/monitor/devices`, {
        method: 'GET',
        headers: { 'Accept': 'application/json' },
        credentials: 'same-origin',
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return await res.json();
}

async function ksFetchMonitorDevicesPublic() {
    const res = await fetch(`${BACKEND_URL}/monitor/devices-public`, {
        method: 'GET',
        headers: { 'Accept': 'application/json' },
        credentials: 'same-origin',
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return await res.json();
}

async function ksCreateMonitorDevice(name) {
    const api = window.KS_AUTH;
    if (api && typeof api.authFetch === 'function') {
        const res = await api.authFetch(`${BACKEND_URL}/monitor/devices`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name })
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json();
    }

    const res = await fetch(`${BACKEND_URL}/monitor/devices`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ name })
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return await res.json();
}

async function ksDeleteMonitorDevice(id) {
    const api = window.KS_AUTH;
    if (api && typeof api.authFetch === 'function') {
        const res = await api.authFetch(`${BACKEND_URL}/monitor/devices/${encodeURIComponent(id)}`, { method: 'DELETE' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json();
    }

    const res = await fetch(`${BACKEND_URL}/monitor/devices/${encodeURIComponent(id)}`, {
        method: 'DELETE',
        headers: { 'Accept': 'application/json' },
        credentials: 'same-origin',
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return await res.json();
}

async function ksPatchMonitorDevice(id, patch) {
    const api = window.KS_AUTH;
    const url = `${BACKEND_URL}/monitor/devices/${encodeURIComponent(id)}`;
    const body = JSON.stringify(patch || {});

    if (api && typeof api.authFetch === 'function') {
        const res = await api.authFetch(url, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body,
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json().catch(() => ({}));
    }

    const res = await fetch(url, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        credentials: 'same-origin',
        body,
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return await res.json().catch(() => ({}));
}

async function ksApplyAutomationProfileToSelection(profile) {
    const normalized = ksNormalizeAutomationProfile(profile);
    const devices = await ksFetchMonitorDevices();
    const list = Array.isArray(devices) ? devices : [];
    const isOff = normalized === KS_AUTOMATION_PROFILE_OFF;

    async function applyOffToDevice(device) {
        const deviceId = String(device?.id || '');
        if (!deviceId) return;
        await ksPatchMonitorDevice(deviceId, { automation_profile: normalized, mode: 'off' });
        await ksEnqueueMonitorDeviceCommand(deviceId, 'stop_now', null);
    }

    if (ksIsAllDevicesSelection(ksMonitorSelectedDeviceId)) {
        const confirmed = confirm(`Se aplicará el modo ${normalized.toUpperCase()} a Local y a todos los dispositivos sincronizados. ¿Continuar?`);
        if (!confirmed) return false;
        const targets = list.filter(d => d && String(d?.id || ''));
        if (isOff) {
            await Promise.all(targets.map(d => applyOffToDevice(d)));
            await sincronizarEstadoGlobal();
            setTimeout(updateMetrics, 500);
            return true;
        }
        await Promise.all(targets.map(d => ksPatchMonitorDevice(String(d.id), { automation_profile: normalized })));
        return true;
    }

    if (ksIsServerSelection(ksMonitorSelectedDeviceId)) {
        const localDev = ksGetProtectedMonitorDevice(list);
        if (!localDev || !localDev.id) throw new Error('No se encontró el dispositivo Local');
        if (isOff) {
            await applyOffToDevice(localDev);
            await sincronizarEstadoGlobal();
            setTimeout(updateMetrics, 500);
            return true;
        }
        await ksPatchMonitorDevice(String(localDev.id), { automation_profile: normalized });
        return true;
    }

    if (!ksMonitorSelectedDeviceId) return false;
    if (isOff) {
        const selected = list.find(d => String(d?.id || '') === String(ksMonitorSelectedDeviceId));
        if (!selected) throw new Error('Dispositivo seleccionado no encontrado');
        await applyOffToDevice(selected);
        await sincronizarEstadoGlobal();
        setTimeout(updateMetrics, 500);
        return true;
    }
    await ksPatchMonitorDevice(String(ksMonitorSelectedDeviceId), { automation_profile: normalized });
    return true;
}

async function ksEnqueueMonitorDeviceCommand(id, command, payload) {
    const api = window.KS_AUTH;
    const url = `${BACKEND_URL}/monitor/devices/${encodeURIComponent(id)}/commands`;
    const body = JSON.stringify({ command, payload: payload || null });

    if (api && typeof api.authFetch === 'function') {
        const res = await api.authFetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body,
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return await res.json().catch(() => ({}));
    }

    const res = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        credentials: 'same-origin',
        body,
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return await res.json().catch(() => ({}));
}

function ksDeviceModeHasNormal(mode) {
    const m = String(mode || '').toLowerCase();
    return m === 'normal' || m === 'both';
}

function ksDeviceModeHasAmazon(mode) {
    const m = String(mode || '').toLowerCase();
    return m === 'amazon' || m === 'both';
}

function ksDeviceModeStartNormal(mode) {
    return ksDeviceModeHasAmazon(mode) ? 'both' : 'normal';
}

function ksDeviceModeStopNormal(mode) {
    const m = String(mode || '').toLowerCase();
    if (m === 'both') return 'amazon';
    if (m === 'normal') return 'off';
    return m || 'off';
}

function ksDeviceModeStartAmazon(mode) {
    return ksDeviceModeHasNormal(mode) ? 'both' : 'amazon';
}

function ksDeviceModeStopAmazon(mode) {
    const m = String(mode || '').toLowerCase();
    if (m === 'both') return 'normal';
    if (m === 'amazon') return 'off';
    return m || 'off';
}

function ksDeviceTutorialGetEls() {
    const overlay = document.getElementById('ks-device-tutorial-overlay');
    if (!overlay) return null;
    const text = document.getElementById('ks-device-tutorial-text');
    const status = document.getElementById('ks-device-tutorial-status');
    const syncBtn = document.getElementById('ks-device-tutorial-sync');
    const cancelBtn = document.getElementById('ks-device-tutorial-cancel');
    if (!text || !status || !syncBtn || !cancelBtn) return null;
    return { overlay, text, status, syncBtn, cancelBtn };
}

function ksEscapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function ksDeviceTutorialOpen({ deviceName, accessKey, deviceId }) {
    const els = ksDeviceTutorialGetEls();
    if (!els) {
        alert(`Clave creada para ${deviceName}: ${accessKey}`);
        return;
    }

    const suggestedServerUrl = (() => {
        try {
            return `${window.location.origin.replace(/\/$/, '')}/api`;
        } catch {
            return 'http://localhost:3000/api';
        }
    })();

    const dn = ksEscapeHtml(deviceName);
    const key = ksEscapeHtml(accessKey);
    const surl = ksEscapeHtml(suggestedServerUrl);

    const optA = ksEscapeHtml([
        'cd distributed-worker',
        '# pega DEVICE_KEY cuando te lo pida (Enter mantiene valores si ya existe .env)',
        'powershell -ExecutionPolicy Bypass -File setup-worker.ps1 -Run',
    ].join('\n'));
    const optB = ksEscapeHtml([
        'cd distributed-worker',
        'chmod +x setup-worker.sh',
        '# pega DEVICE_KEY cuando te lo pida (Enter mantiene valores si ya existe .env)',
        './setup-worker.sh --run',
    ].join('\n'));
    const optC = ksEscapeHtml([
        'cd distributed-worker',
        'copy .env.example .env   # (o copia a mano)',
        `# edita SERVER_URL=${suggestedServerUrl}`,
        `# edita DEVICE_KEY=${accessKey}`,
        'docker compose up -d --build',
    ].join('\n'));

    els.text.innerHTML = `
        <div class="ks-modal-section">
            <div class="ks-modal-section-title">Clave del dispositivo</div>
            <div class="ks-modal-kv">
                <span class="ks-modal-k">Clave creada para ${dn}:</span>
                <span class="ks-code-pill">${key}</span>
            </div>
            <div class="ks-modal-note" style="margin-top:0.4rem;">⚠️ <b>Cópiala ahora</b> — no se volverá a mostrar.</div>
        </div>

        <div class="ks-modal-section">
            <div class="ks-modal-section-title">Pasos para instalar el worker</div>

            <div class="ks-modal-step"><b>Paso 1 —</b> Copia la carpeta <code>distributed-worker</code> al PC donde quieres correr el worker.</div>

            <div class="ks-modal-step"><b>Paso 2 —</b> Abre PowerShell en esa carpeta y ejecuta el asistente:
                <pre class="ks-modal-code">${optA}</pre>
                <div class="ks-modal-note">Cuando te pida <b>SERVER_URL</b>, pon: <span class="ks-code-pill">${surl}</span></div>
                <div class="ks-modal-note">Cuando te pida <b>DEVICE_KEY</b>, pega la clave de arriba.</div>
                <div class="ks-modal-note">Cuando pregunte <b>¿Arrancar ahora?</b> → di <b>S</b>.</div>
            </div>

            <div class="ks-modal-step"><b>Paso 3 —</b> Registra el autoarranque (para que el worker arranque solo al iniciar Windows):
                <pre class="ks-modal-code">powershell -ExecutionPolicy Bypass -File install-autostart.ps1</pre>
            </div>

            <div class="ks-modal-step"><b>Paso 4 —</b> Espera <b>20-30 segundos</b> a que el worker envíe su primer heartbeat y luego pulsa <b>Sincronizar</b> abajo.
                <div class="ks-modal-note">Si sale "Fallo", espera otros 15s y vuelve a intentarlo.</div>
            </div>

            <div class="ks-modal-step"><b>Paso 5 —</b> Verifica en el panel Monitor que el dispositivo aparece <b>ONLINE</b> con heartbeat reciente.</div>
        </div>

        <div class="ks-modal-section">
            <div class="ks-modal-section-title">Valores de configuración</div>
            <div class="ks-modal-kv">
                <span class="ks-modal-k">SERVER_URL</span>
                <span class="ks-code-pill">${surl}</span>
            </div>
            <div class="ks-modal-kv" style="margin-top:0.35rem;">
                <span class="ks-modal-k">DEVICE_KEY</span>
                <span class="ks-code-pill">${key}</span>
            </div>
            <div class="ks-modal-note">Si el worker está en otro PC, no uses <b>localhost</b> — usa la IP o nombre del servidor.</div>
        </div>

        <details style="margin-top:0.75rem;">
            <summary style="cursor:pointer; color:var(--ks-muted,#888); font-size:0.9em;">Otras opciones (Linux / manual)</summary>
            <div class="ks-modal-section" style="margin-top:0.5rem;">
                <div class="ks-modal-section-title">Opción B (Linux/macOS)</div>
                <pre class="ks-modal-code">${optB}</pre>
            </div>
            <div class="ks-modal-section">
                <div class="ks-modal-section-title">Opción C (manual / Docker)</div>
                <pre class="ks-modal-code">${optC}</pre>
            </div>
            <div class="ks-modal-section">
                <div class="ks-modal-section-title">Empezar desde cero en Windows</div>
                <pre class="ks-modal-code">${ksEscapeHtml('powershell -ExecutionPolicy Bypass -File install-autostart.ps1 -Uninstall\nRemove-Item -Force .env.windows\nRemove-Item -Recurse -Force .venv\npowershell -ExecutionPolicy Bypass -File setup-worker.ps1')}</pre>
            </div>
        </details>

        <div class="ks-modal-note" style="margin-top:1rem; padding:0.6rem 0.8rem; background:var(--ks-surface-2,#1e2a1e); border-left:3px solid #4caf50; border-radius:4px;">
            ✅ <b>Cuando el worker esté en marcha</b>, espera <b>20-30 segundos</b> y pulsa <b>Sincronizar</b> abajo.
        </div>
    `;

    els.status.textContent = '';
    els.status.classList.remove('ks-status-ok', 'ks-status-err');
    els.overlay.dataset.deviceId = String(deviceId || '');
    els.overlay.dataset.deviceName = String(deviceName || '');
    els.overlay.classList.remove('hidden');
    els.overlay.setAttribute('aria-hidden', 'false');
}

function ksDeviceTutorialClose() {
    const els = ksDeviceTutorialGetEls();
    if (!els) return;
    els.overlay.classList.add('hidden');
    els.overlay.setAttribute('aria-hidden', 'true');
    els.status.textContent = '';
    els.status.classList.remove('ks-status-ok', 'ks-status-err');
}

async function ksDeviceTutorialApiFetch(url, options) {
    const api = window.KS_AUTH;
    const opts = { ...options };
    opts.headers = { 'Accept': 'application/json', ...(opts.headers || {}) };

    if (api && typeof api.authFetch === 'function') {
        return await api.authFetch(url, opts);
    }

    return await fetch(url, {
        ...opts,
        credentials: 'same-origin',
    });
}

async function ksDeviceTutorialRunSyncTest({ deviceId }) {
    // 1) salud
    {
        const res = await ksDeviceTutorialApiFetch(`${BACKEND_URL}/health`, { method: 'GET' });
        if (!res.ok) throw new Error(`Health: HTTP ${res.status}`);
    }

    // 2) monitor (métricas)
    {
        const url = deviceId
            ? `${BACKEND_URL}/monitor/metricas-actuales?device_id=${encodeURIComponent(deviceId)}`
            : `${BACKEND_URL}/monitor/metricas-actuales`;
        const res = await ksDeviceTutorialApiFetch(url, { method: 'GET' });
        if (!res.ok) throw new Error(`Monitor: HTTP ${res.status}`);
        await res.json().catch(() => null);
    }

    // 3) scrapers (estado global)
    {
        const res = await ksDeviceTutorialApiFetch(`${BACKEND_URL}/scrapers/estado-global`, { method: 'GET' });
        if (!res.ok) throw new Error(`Scrapers: HTTP ${res.status}`);
        await res.json().catch(() => null);
    }

    // 4) dispositivo ONLINE + CPU/RAM reportadas (requiere heartbeat)
    if (deviceId) {
        const res = await ksDeviceTutorialApiFetch(`${BACKEND_URL}/monitor/devices/${encodeURIComponent(deviceId)}`, { method: 'GET' });
        if (!res.ok) throw new Error(`Device: HTTP ${res.status}`);
        const dev = await res.json().catch(() => null);
        if (!dev) throw new Error('Device: respuesta inválida');
        if (!dev.online) throw new Error('Device: el dispositivo sigue OFFLINE (arranca el worker y prueba de nuevo)');

        const cores = Number(dev?.cpu_cores);
        const ramTotalMb = Number(dev?.ram_total_mb);
        if (!Number.isFinite(cores) || cores <= 0) throw new Error('Device: no se detectan cores CPU (heartbeat incompleto)');
        if (!Number.isFinite(ramTotalMb) || ramTotalMb <= 0) throw new Error('Device: no se detecta RAM total (heartbeat incompleto)');

        // 5) test de control de scrapers (canal de comandos)
        async function waitForCommand(deviceId, commandId, timeoutMs = 20000) {
            const deadline = Date.now() + timeoutMs;
            while (Date.now() < deadline) {
                const stRes = await ksDeviceTutorialApiFetch(
                    `${BACKEND_URL}/monitor/devices/${encodeURIComponent(deviceId)}/commands/${encodeURIComponent(commandId)}`,
                    { method: 'GET' }
                );
                if (!stRes.ok) throw new Error(`Commands: HTTP ${stRes.status}`);
                const st = await stRes.json().catch(() => null);
                const status = String(st?.status || '');
                if (status && status !== 'queued') {
                    if (status === 'failed') throw new Error(`Commands: failed (${st?.error || 'sin detalle'})`);
                    return status; // sent|done
                }
                await new Promise(r => setTimeout(r, 800));
            }
            throw new Error('Commands: timeout (el worker no está recogiendo comandos)');
        }

        // Normal
        {
            const enq = await ksEnqueueMonitorDeviceCommand(deviceId, 'run_normal_once');
            const cmdId = Number(enq?.command_id);
            if (!Number.isFinite(cmdId) || cmdId <= 0) throw new Error('Commands: no se pudo encolar run_normal_once');
            await waitForCommand(deviceId, cmdId, 20000);
        }

        // Amazon
        {
            const enq = await ksEnqueueMonitorDeviceCommand(deviceId, 'run_amazon_once');
            const cmdId = Number(enq?.command_id);
            if (!Number.isFinite(cmdId) || cmdId <= 0) throw new Error('Commands: no se pudo encolar run_amazon_once');
            await waitForCommand(deviceId, cmdId, 20000);
        }
    }
}

function ksDeviceTutorialInitOnce() {
    const els = ksDeviceTutorialGetEls();
    if (!els) return;
    if (els.overlay.getAttribute('data-ks-initialized') === '1') return;
    els.overlay.setAttribute('data-ks-initialized', '1');

    els.cancelBtn.addEventListener('click', () => ksDeviceTutorialClose());
    document.getElementById('ks-device-tutorial-close')?.addEventListener('click', () => ksDeviceTutorialClose());
    els.syncBtn.addEventListener('click', async () => {
        const deviceId = String(els.overlay.dataset.deviceId || '');
        els.status.textContent = 'Sincronizando (conexión, CPU/RAM y scrapers)…';
        els.status.classList.remove('ks-status-ok', 'ks-status-err');
        els.syncBtn.disabled = true;
        els.cancelBtn.disabled = true;
        try {
            await ksDeviceTutorialRunSyncTest({ deviceId });

            // Marcar como sincronizado SOLO si todo fue bien.
            if (deviceId) {
                await ksPatchMonitorDevice(deviceId, { synced: true });
                try {
                    localStorage.setItem(KS_MONITOR_DEVICE_ID_KEY, deviceId);
                } catch (_) {
                    // ignore
                }

                const picker = document.getElementById('ks-monitor-device');
                if (picker && typeof picker._ksLoadDevices === 'function') {
                    await picker._ksLoadDevices();
                }
            }

            els.status.textContent = 'Éxito';
            els.status.classList.add('ks-status-ok');
        } catch (e) {
            console.warn('Fallo de sincronización:', e);
            els.status.textContent = 'Fallo de sincronización';
            els.status.classList.add('ks-status-err');
        } finally {
            els.syncBtn.disabled = false;
            els.cancelBtn.disabled = false;
        }
    });
}

function ksInitMonitorDevicePicker() {
    const select = document.getElementById('ks-monitor-device');
    if (!select) return;

    const intensitySelect = ksGetMonitorIntensitySelect();
    const addBtn = document.getElementById('ks-monitor-device-add');
    const renBtn = document.getElementById('ks-monitor-device-rename');
    const delBtn = document.getElementById('ks-monitor-device-del');

    const alreadyInitialized = (select.getAttribute('data-ks-initialized') === '1');
    if (!alreadyInitialized) {
        select.setAttribute('data-ks-initialized', '1');
    }

    ksDeviceTutorialInitOnce();

    const saved = (() => {
        try { return String(localStorage.getItem(KS_MONITOR_DEVICE_ID_KEY) || ''); } catch { return ''; }
    })();


    async function loadDevices() {
        select.innerHTML = '<option value="">Cargando…</option>';
        select.disabled = true;
        if (intensitySelect) intensitySelect.disabled = true;
        if (addBtn) addBtn.disabled = true;
        if (renBtn) renBtn.disabled = true;
        if (delBtn) delBtn.disabled = true;

        try {
            let devices;
            try {
                devices = await ksFetchMonitorDevices();
            } catch (_authErr) {
                devices = await ksFetchMonitorDevicesPublic();
            }
            const list = Array.isArray(devices) ? devices : [];
            select._ksDevicesList = list;

            const protectedDev = list.find(d => !!d?.protected) || null;

            if (list.length === 0) {
                select.innerHTML = '<option value="">(Sin dispositivos)</option>';
                select.disabled = true;
                ksSetMonitorDevice('', '');
                return;
            }

            const allOpt = `<option value="${KS_MONITOR_DEVICE_ALL}">TODOS</option>`;

            // Si el backend ya expone un device "protected" (local), lo usamos como "Local"
            // y NO añadimos un segundo "Local" para no duplicar.
            const serverOpt = protectedDev ? '' : `<option value="${KS_MONITOR_DEVICE_SERVER}">Local</option>`;
            const devOpts = list.map(d => {
                const realId = String(d?.id || '');
                const isProtected = !!d?.protected;
                const id = isProtected ? KS_MONITOR_DEVICE_SERVER : realId;
                const name = isProtected ? 'Local' : String(d?.name || realId || 'Dispositivo');
                const online = !!d?.online;
                const cores = Number(d?.cpu_cores);
                const ramUsedMb = Number(d?.ram_used_mb);
                const ramTotalMb = Number(d?.ram_total_mb);
                const parts = [online ? `${name} (ONLINE)` : `${name} (OFFLINE)`];
                if (Number.isFinite(cores) && cores > 0) parts.push(`CPU: ${cores}`);
                if (Number.isFinite(ramTotalMb) && ramTotalMb > 0) {
                    const usedGb = (Number.isFinite(ramUsedMb) && ramUsedMb > 0) ? (ramUsedMb / 1024).toFixed(1) : null;
                    const totalGb = (ramTotalMb / 1024).toFixed(1);
                    parts.push(`RAM: ${usedGb ? usedGb : '?'} / ${totalGb} GB`);
                }
                const label = parts.join(' · ');
                return `<option value="${String(id).replace(/"/g, '&quot;')}">${label.replace(/</g, '&lt;')}</option>`;
            }).join('');
            select.innerHTML = allOpt + serverOpt + devOpts;

            const current = String(select.value || '');
            const preferredRaw = (saved || current || KS_MONITOR_DEVICE_ALL);
            const preferred = (protectedDev && String(protectedDev?.id || '') === preferredRaw)
                ? KS_MONITOR_DEVICE_SERVER
                : preferredRaw;

            const preferredIsSpecial = (preferred === KS_MONITOR_DEVICE_ALL || preferred === KS_MONITOR_DEVICE_SERVER);
            const preferredIsDevice = list.some(d => String(d?.id || '') === preferred);
            const initial = preferredIsSpecial ? preferred : (preferredIsDevice ? preferred : KS_MONITOR_DEVICE_ALL);

            select.value = initial;
            const picked = list.find(d => String(d?.id || '') === String(initial)) || null;
            if (initial === KS_MONITOR_DEVICE_ALL) {
                ksSetMonitorDevice(KS_MONITOR_DEVICE_ALL, 'TODOS');
            } else if (initial === KS_MONITOR_DEVICE_SERVER) {
                ksSetMonitorDevice(KS_MONITOR_DEVICE_SERVER, 'Local');
            } else {
                ksSetMonitorDevice(String(picked?.id || ''), String(picked?.name || ''));
            }
            ksSyncMonitorIntensityFromDevices(list);

            select.disabled = false;
            if (intensitySelect) intensitySelect.disabled = false;
            if (addBtn) addBtn.disabled = false;
            if (renBtn) renBtn.disabled = false;
            if (delBtn) delBtn.disabled = false;

            updateMetrics();
        } catch (err) {
            console.warn('No se pudieron cargar dispositivos para monitor:', err);
            select.innerHTML = '<option value="">(No disponible)</option>';
            select.disabled = true;
            if (intensitySelect) intensitySelect.disabled = true;
            ksSetMonitorDevice('', '');
        }
    }

    select._ksLoadDevices = loadDevices;

    if (!alreadyInitialized) {
        select.addEventListener('change', () => {
            const id = String(select.value || '');
            const list = Array.isArray(select._ksDevicesList) ? select._ksDevicesList : [];
            const found = list.find(d => String(d?.id || '') === id);
            if (id === KS_MONITOR_DEVICE_ALL) {
                ksSetMonitorDevice(KS_MONITOR_DEVICE_ALL, 'TODOS');
            } else if (id === KS_MONITOR_DEVICE_SERVER) {
                ksSetMonitorDevice(KS_MONITOR_DEVICE_SERVER, 'Local');
            } else {
                ksSetMonitorDevice(id, String(found?.name || ''));
            }
            ksSyncMonitorIntensityFromDevices(list);
            if (typeof sincronizarEstadoGlobal === 'function') {
                try { sincronizarEstadoGlobal(); } catch (_) { /* ignore */ }
            }
            updateMetrics();
        });

        if (intensitySelect) {
            intensitySelect.addEventListener('change', async () => {
                if (ksMonitorIntensitySyncing) return;
                try {
                    await ksApplyAutomationProfileToSelection(intensitySelect.value);
                    await loadDevices();
                    if (typeof sincronizarEstadoGlobal === 'function') {
                        await sincronizarEstadoGlobal();
                    }
                    setTimeout(() => updateMetrics(), 250);
                } catch (e) {
                    alert(e?.message || String(e));
                    ksSyncMonitorIntensityFromDevices(Array.isArray(select._ksDevicesList) ? select._ksDevicesList : []);
                }
            });
        }

        if (addBtn) {
            addBtn.addEventListener('click', async () => {
                const name = prompt('Nombre del dispositivo (ej: PC-oficina-1):');
                if (!name) return;
                try {
                    const created = await ksCreateMonitorDevice(String(name).trim());
                    const accessKey = String(created?.access_key || '');
                    const deviceId = String(created?.device?.id || '');
                    const deviceName = String(created?.device?.name || String(name).trim());
                    if (accessKey) {
                        ksDeviceTutorialOpen({ deviceName, accessKey, deviceId });
                    } else {
                        alert('Dispositivo creado, pero el backend no devolvió la clave.');
                    }
                } catch (e) {
                    alert(e?.message || String(e));
                }
            });
        }

        if (renBtn) {
            renBtn.addEventListener('click', async () => {
                const id = String(select.value || '');
                if (!id || id === KS_MONITOR_DEVICE_ALL || id === KS_MONITOR_DEVICE_SERVER) {
                    alert('Selecciona un dispositivo real (no "TODOS"/"Local") para renombrar.');
                    return;
                }

                const list = Array.isArray(select._ksDevicesList) ? select._ksDevicesList : [];
                const found = list.find(d => String(d?.id || '') === id) || null;
                const currentName = String(found?.name || ksMonitorSelectedDeviceName || '');

                const name = prompt('Nuevo nombre del dispositivo:', currentName);
                if (!name) return;
                const trimmed = String(name).trim();
                if (!trimmed) return;

                try {
                    await ksPatchMonitorDevice(id, { name: trimmed });
                    await loadDevices();
                } catch (e) {
                    alert(e?.message || String(e));
                }
            });
        }

        if (delBtn) {
            delBtn.addEventListener('click', async () => {
                const id = String(select.value || '');
                if (!id || id === KS_MONITOR_DEVICE_ALL || id === KS_MONITOR_DEVICE_SERVER) {
                    alert('Selecciona un dispositivo real (no "TODOS"/"Local") para eliminar.');
                    return;
                }
                if (!confirm('¿Eliminar este dispositivo?')) return;
                try {
                    await ksDeleteMonitorDevice(id);
                    try { localStorage.removeItem(KS_MONITOR_DEVICE_ID_KEY); } catch { /* ignore */ }
                    ksSetMonitorDevice('', '');
                    await loadDevices();
                } catch (e) {
                    alert(e?.message || String(e));
                }
            });
        }
    }

    loadDevices();
}

function startMonitoring() {
    if (updateTimer) return; // Ya está corriendo
    console.log('Iniciando monitorización en tiempo real...');
    updateMetrics(); // Primera actualización inmediata
    updateTimer = setInterval(() => {
        if (document.visibilityState !== 'hidden') updateMetrics();
    }, updateIntervalMs || DEFAULT_UPDATE_INTERVAL_MS);
}

function stopMonitoring() {
    if (updateTimer) {
        clearInterval(updateTimer);
        updateTimer = null;
        console.log('⏹️ Monitorización detenida');
    }
}

async function updateMetrics() {
    try {
        console.log('Solicitando métricas...');
        // Pedir métricas + total de URLs en paralelo.
        // server-only: sin device_id. all: también sin device_id (pero luego aplicamos overrides sumados).
        const shouldPassDevice = (!ksIsAllDevicesSelection(ksMonitorSelectedDeviceId) && !ksIsServerSelection(ksMonitorSelectedDeviceId));
        const metricsUrl = shouldPassDevice
            ? `${BACKEND_URL}/monitor/metricas-actuales?device_id=${encodeURIComponent(ksMonitorSelectedDeviceId)}`
            : `${BACKEND_URL}/monitor/metricas-actuales`;

        const [metricasRes, linksRes] = await Promise.allSettled([
            fetch(metricsUrl, {
                method: 'GET',
                headers: { 'Accept': 'application/json' }
            }),
            ksFetchUltimaUrlData()
        ]);

        if (metricasRes.status !== 'fulfilled' || !metricasRes.value || !metricasRes.value.ok) {
            const status = metricasRes.status === 'fulfilled' ? metricasRes.value.status : 'fetch_error';
            console.error('Error HTTP métricas:', status);
            setConnectionStatus(false, `Error ${status}`);
            return;
        }

        let metricas = await metricasRes.value.json();

        // Ajustes por dispositivo (scrapers/CPU/RAM en TODOS, etc.)
        metricas = await ksApplyDeviceAwareMetricOverrides(metricas);

        // Mantener los contadores superiores alineados con el mismo estado
        // que usan los controles del monitor para evitar tarjetas congeladas.
        // Usamos estadoGlobal como fuente de verdad (acaba de ser actualizado por
        // sincronizarEstadoGlobal arriba). Si falla la sincronización, conservamos
        // el valor que ya tenía metricas de ksApplyDeviceAwareMetricOverrides.
        if (typeof sincronizarEstadoGlobal === 'function') {
            try {
                await sincronizarEstadoGlobal();
                // estadoGlobal ya fue actualizado: usarlo directamente, sin Math.max
                // para no propagar valores stale del endpoint de métricas.
                metricas.scrapers_generales_activos = Number(estadoGlobal?.generales_activos) || 0;
                metricas.scrapers_amazon_activos = Number(estadoGlobal?.amazon_activos) || 0;
                metricas.total_scrapers_activos = metricas.scrapers_generales_activos + metricas.scrapers_amazon_activos;
            } catch (_) {
                // Si falla, no tocamos metricas (ya tiene los datos del heartbeat de
                // ksApplyDeviceAwareMetricOverrides).
                metricas.total_scrapers_activos = (Number(metricas.scrapers_generales_activos) || 0) + (Number(metricas.scrapers_amazon_activos) || 0);
            }
        }

        // Si tenemos el total del CSV (misma fuente que "Total URLs en sistema"),
        // lo usamos como autoridad para el denominador del X/Y.
        if (linksRes.status === 'fulfilled' && linksRes.value && ksSetTotalUrlsSistema(linksRes.value.total_urls)) {
            if (metricas && metricas.urls_progress && typeof metricas.urls_progress === 'object') {
                metricas.urls_progress.total_urls = ksTotalUrlsSistema;
            } else if (metricas && typeof metricas === 'object') {
                metricas.urls_progress = {
                    total_urls: ksTotalUrlsSistema,
                    processed_urls: 0,
                    ok_urls: 0,
                    fail_urls: 0,
                    vuelta_actual: 0,
                    last_url: null,
                    last_estado: null,
                    started_at: null,
                    updated_at: null,
                };
            }
        }

        // Actualizar todas las métricas (con try-catch interno)
        try {
            updateUIMetrics(metricas);
            const suffix = ksMonitorSelectedDeviceName ? ` (${ksMonitorSelectedDeviceName})` : '';
            setConnectionStatus(true, `Conectado${suffix}`);
            lastUpdateTime = new Date();
            updateLastUpdateTime();
        } catch (uiError) {
            console.warn('Error actualizando UI:', uiError);
            // No detiene el monitoreo, solo registra el error
        }
        
    } catch (error) {
        console.error('Error al obtener métricas:', error);
        setConnectionStatus(false, 'Error de conexión');
        // No lanza el error, solo lo registra para que el intervalo continúe
    }
}

// Devuelve el payload de /links/ultima (y actualiza el widget si existe).
async function ksFetchUltimaUrlData() {
    try {
        const response = await fetch(`${BACKEND_URL}/links/ultima`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();

        ksSetTotalUrlsSistema(data?.total_urls);

        // Actualizar UI de "última URL" si existe (settings.html)
        const urlEl = document.getElementById('ks-ultima-url');
        const totalEl = document.getElementById('ks-ultima-url-total');

        if (urlEl) {
            if (data.url) {
                // Mostrar URL completa (sin recorte)
                urlEl.textContent = data.url;
                urlEl.title = data.url;
            } else {
                urlEl.textContent = 'No hay URLs registradas aún';
                urlEl.title = '';
            }
        }

        if (totalEl) {
            totalEl.textContent = Number.isFinite(Number(data?.total_urls))
                ? `Total URLs en sistema: ${Number(data.total_urls)}`
                : '';
        }

        return data;
    } catch (e) {
        // No romper el monitor si falla este endpoint.
        return null;
    }
}

function updateUIMetrics(metricas) {
    // Función auxiliar para actualizar elemento de forma segura
    const safeUpdate = (id, value) => {
        const el = document.getElementById(id);
        if (el) el.textContent = value;
    };

    const safeUpdateLink = (id, href, text) => {
        const el = document.getElementById(id);
        if (!el) return;
        const cleanHref = (typeof href === 'string' ? href.trim() : '');
        if (cleanHref) {
            el.setAttribute('href', cleanHref);
            el.setAttribute('title', cleanHref);
            el.textContent = text || 'Abrir';
        } else {
            el.removeAttribute('href');
            el.removeAttribute('title');
            el.textContent = text || '-';
        }
    };

    const shortenUrlForUi = (url) => {
        try {
            const u = new URL(url);
            // host + path sin query para que sea legible
            const path = (u.pathname || '/');
            const shortPath = path.length > 48 ? (path.slice(0, 45) + '...') : path;
            return `${u.hostname}${shortPath}`;
        } catch {
            if (!url) return '-';
            return url.length > 60 ? (url.slice(0, 57) + '...') : url;
        }
    };

    // Normaliza valores de tasa para mostrarlos como porcentaje.
    // Acepta tanto fracción (0-1) como porcentaje (0-100).
    const normalizeToPercent = (value) => {
        const num = Number(value);
        if (!Number.isFinite(num)) return 0;
        if (num <= 1) return num * 100;
        return num;
    };

    try {
        const topGenerales = Number(estadoGlobal?.generales_activos ?? metricas.scrapers_generales_activos ?? 0) || 0;
        const topAmazon = Number(estadoGlobal?.amazon_activos ?? metricas.scrapers_amazon_activos ?? 0) || 0;

        // Scrapers
        safeUpdate('scrapers-general', topGenerales);
        safeUpdate('scrapers-amazon', topAmazon);
        safeUpdate('scrapers-total', topGenerales + topAmazon);

        // Progreso URLs (si está disponible)
        const p = metricas.urls_progress;
        if (p && typeof p === 'object') {
            const processed = Number(p.processed_urls || 0);
            const total = Number(p.total_urls || 0);
            const vuelta = Number(p.vuelta_actual || 0);
            const isProcessing = (String(p.last_estado || '').toLowerCase() === 'procesando');

            // processed_urls en backend ya es el contador de la vuelta actual.
            // Si está "procesando" una URL, mostramos +1 como posición aproximada.
            let current = processed;
            if (isProcessing && total > 0 && current < total) current += 1;
            
            safeUpdate('urls-progress', `${current}/${total}`);
            safeUpdate('urls-vueltas', vuelta || '?');
            
            // Mostrar URL simplificada
            const urlSimplificada = simplificarUrl(p.last_url);
            const urlLastText = document.getElementById('urls-last-text');
            if (urlLastText) {
                urlLastText.textContent = urlSimplificada;
                urlLastText.title = p.last_url || ''; // URL completa en tooltip
            }
            
            safeUpdate('urls-last-status', p.last_estado || '-');
        } else {
            const totalSistema = Number(ksTotalUrlsSistema || 0);
            if (totalSistema > 0) {
                safeUpdate('urls-progress', `0/${totalSistema}`);
            } else {
                safeUpdate('urls-progress', 'Sin datos');
            }
            safeUpdate('urls-vueltas', '?');
            const urlLastText = document.getElementById('urls-last-text');
            if (urlLastText) {
                urlLastText.textContent = '-';
                urlLastText.title = '';
            }
            safeUpdate('urls-last-status', '-');
        }

        // Productos rentables (antes era productos aprobados)
        safeUpdate('products-approved', metricas.productos_rentables_total || 0);
        safeUpdate('products-approved-15m', metricas.productos_rentables_ultimos_15m || 0);
        safeUpdate('time-between-hits', 
            (metricas.tiempo_promedio_entre_aciertos > 0 ? 
            metricas.tiempo_promedio_entre_aciertos.toFixed(1) : 'N/A'));
        
        // Último acierto (nuevo)
        safeUpdate('last-hit-time', metricas.ultimo_acierto_hace_texto || 'N/A');

        // Tasas de éxito (mostrar siempre en %)
        safeUpdate('success-comparison', normalizeToPercent(metricas.tasa_exito_comparacion).toFixed(1));
        safeUpdate('success-approval', normalizeToPercent(metricas.tasa_aprobacion).toFixed(1));
        safeUpdate('success-scraping', normalizeToPercent(metricas.tasa_exito_scraping).toFixed(1));

        // Velocidad
        safeUpdate('speed-scraping', (metricas.velocidad_scraping || 0).toFixed(1));
        safeUpdate('comparisons-15m', metricas.comparaciones_intentadas_ultimos_15m || 0);
        safeUpdate('rentables-15m', metricas.productos_rentables_ultimos_15m || 0);
        safeUpdate('daily-approved', metricas.productos_rentables_ultimas_24h || 0);
        safeUpdate('hourly-average', (Number(metricas.promedio_rentables_por_hora_24h || 0)).toFixed(1));

        // CPU y RAM con colores
        const fmtGb = (mb) => {
            const n = Number(mb);
            if (!Number.isFinite(n) || n <= 0) return null;
            return (n / 1024).toFixed(1);
        };

        if (metricas.cpu_porcentaje !== undefined) {
            const cores = Number(metricas.cpu_cores);
            const detail = Number.isFinite(cores) && cores > 0 ? `${cores} cores` : null;
            updateProgressBar('cpu', metricas.cpu_porcentaje, detail);
        }
        if (metricas.ram_porcentaje !== undefined) {
            const usedGb = fmtGb(metricas.ram_used_mb);
            const totalGb = fmtGb(metricas.ram_total_mb);
            const detail = (usedGb && totalGb) ? `${usedGb} / ${totalGb} GB` : null;
            updateProgressBar('ram', metricas.ram_porcentaje, detail);
        }

        // Productos
        safeUpdate('products-scraped', metricas.productos_scrapeados_total || 0);
        safeUpdate('products-compared', metricas.productos_comparados_total || 0);
        const eliminadosTotal = metricas.productos_eliminados_total ?? metricas.productos_fallidos_total ?? 0;
        safeUpdate('products-failed', eliminadosTotal);
        safeUpdate('deleted-count', eliminadosTotal);
    } catch (error) {
        console.warn('Error actualizando métricas:', error);
    }
}

function updateProgressBar(type, value, detailText) {
    try {
        const bar = document.getElementById(`${type}-bar`);
        const percent = document.getElementById(`${type}-percent`);
        
        if (!bar || !percent) return; // Elementos no existen
        
        const safeValue = Math.min(100, Math.max(0, value || 0));
        bar.style.width = safeValue + '%';
        percent.textContent = detailText ? `${safeValue.toFixed(1)}% (${detailText})` : (safeValue.toFixed(1) + '%');

        // Cambiar color según nivel (ajustable desde Panel)
        const warn = type === 'cpu' ? (uiSettings.cpuWarn ?? 75) : (uiSettings.ramWarn ?? 75);
        const crit = type === 'cpu' ? (uiSettings.cpuCrit ?? 90) : (uiSettings.ramCrit ?? 90);
        bar.classList.remove('warning', 'critical');
        if (safeValue >= crit) {
            bar.classList.add('critical');
        } else if (safeValue >= warn) {
            bar.classList.add('warning');
        }
    } catch (error) {
        console.warn('Error actualizando barra de progreso:', error);
    }
}

function setConnectionStatus(connected, text) {
    const indicator = document.getElementById('status-indicator');
    const statusText = document.getElementById('status-text');

    if (!indicator || !statusText) return; // Validar elementos existen

    if (connected) {
        if (indicator && indicator.classList) {
            indicator.classList.add('connected');
        }
    } else {
        if (indicator && indicator.classList) {
            indicator.classList.remove('connected');
        }
    }

    if (statusText) {
        statusText.textContent = text;
    }
}

function updateLastUpdateTime() {
    const lastUpdateEl = document.getElementById('last-update');
    if (lastUpdateTime) {
        const hours = lastUpdateTime.getHours().toString().padStart(2, '0');
        const minutes = lastUpdateTime.getMinutes().toString().padStart(2, '0');
        const seconds = lastUpdateTime.getSeconds().toString().padStart(2, '0');
        lastUpdateEl.textContent = `Actualizado: ${hours}:${minutes}:${seconds}`;
    }
}

// ============================================
// CONTROLES DE SCRAPERS (SINCRONIZADO GLOBALMENTE)
// ============================================

// Estado global sincronizado con el backend
let estadoGlobal = {
    generales_activos: 0,
    amazon_activos: 0,
    generales_configurados: 0,
    amazon_configurados: 0,
    generales_stop_disponible: false,
    amazon_stop_disponible: false,
    generales_max: 500,
    amazon_max: 500
};

function ksRefreshTopScraperCountersFromGlobalState() {
    const generalEl = document.getElementById('scrapers-general');
    const amazonEl = document.getElementById('scrapers-amazon');
    const totalEl = document.getElementById('scrapers-total');

    const generales = Number(estadoGlobal?.generales_activos ?? 0) || 0;
    const amazon = Number(estadoGlobal?.amazon_activos ?? 0) || 0;

    if (generalEl) generalEl.textContent = String(generales);
    if (amazonEl) amazonEl.textContent = String(amazon);
    if (totalEl) totalEl.textContent = String(generales + amazon);
}

function ksSetConfiguredScraperState({ generales = 0, amazon = 0, stopGenerales = false, stopAmazon = false } = {}) {
    estadoGlobal.generales_configurados = Math.max(0, Number(generales) || 0);
    estadoGlobal.amazon_configurados = Math.max(0, Number(amazon) || 0);
    estadoGlobal.generales_stop_disponible = !!stopGenerales;
    estadoGlobal.amazon_stop_disponible = !!stopAmazon;
}

function initializeControls() {
    console.log('Inicializando controles globales...');

    // Si el bloque de control no está, no inicializar nada.
    const hasControls = !!document.getElementById('start-scrapers-btn')
        || !!document.getElementById('stop-scrapers-btn')
        || !!document.getElementById('start-amazon-btn')
        || !!document.getElementById('stop-amazon-btn')
        || !!document.getElementById('scraper-count')
        || !!document.getElementById('amazon-scraper-count');
    if (!hasControls) return;

    ksUpdateScrapersControlVisibility();
    
    // Los botones usan onclick en HTML, no necesitamos addEventListener
    
    // Validar entrada de scrapers generales
    const scraperCountInput = document.getElementById('scraper-count');
    if (scraperCountInput) {
        scraperCountInput.addEventListener('input', function() {
            ksScraperCountUserEdited = true;
        });
        scraperCountInput.addEventListener('change', function() {
            if (this.value < 1) this.value = 1;
            const maxAllowed = estadoGlobal.generales_max || Number(this.max) || 500;
            if (this.value > maxAllowed) this.value = maxAllowed;
        });
    }
    
    // Validar entrada de Amazon
    const amazonCountInput = document.getElementById('amazon-scraper-count');
    if (amazonCountInput) {
        amazonCountInput.addEventListener('input', function() {
            ksAmazonCountUserEdited = true;
        });
        amazonCountInput.addEventListener('change', function() {
            if (this.value < 1) this.value = 1;
            const maxAllowed = estadoGlobal.amazon_max || Number(this.max) || 500;
            if (this.value > maxAllowed) this.value = maxAllowed;
        });
    }

    // Inicializar controles de Amazon
    initializeAmazonControls();

    // Aplicar defaults del Panel (si los hay)
    applyUiSettings(uiSettings);
    
    // Sincronizar estado global cada 10 segundos; pausar cuando la pestaña no es visible
    let _ksGlobalSyncTimer = null;
    function _ksStartGlobalSync() {
        if (_ksGlobalSyncTimer) return;
        _ksGlobalSyncTimer = setInterval(() => {
            if (document.visibilityState !== 'hidden') sincronizarEstadoGlobal();
        }, 10000);
    }
    sincronizarEstadoGlobal(); // Primera sincronización inmediata
    _ksStartGlobalSync();
    document.addEventListener('visibilitychange', () => {
        if (document.visibilityState === 'visible') sincronizarEstadoGlobal();
    });
}

/**
 * Sincroniza el estado de los scrapers con el backend
 * Esta es la ÚNICA fuente de verdad para el estado de los scrapers
 */
async function sincronizarEstadoGlobal() {
    try {
        // TODOS: local + dispositivos ONLINE (aprox. por config).
        if (ksIsAllDevicesSelection(ksMonitorSelectedDeviceId)) {
            let serverGen = 0;
            let serverAmz = 0;
            let localNormalMax = null;
            let localAmazonMax = null;

            try {
                const res = await fetch(`${BACKEND_URL}/scrapers/estado-global`);
                if (res.ok) {
                    const estado = await res.json();
                    serverGen = Number(estado?.generales?.activos ?? 0) || 0;
                    serverAmz = Number(estado?.amazon?.activos ?? 0) || 0;
                    localNormalMax = Number(estado?.generales?.max ?? 0) || null;
                    localAmazonMax = Number(estado?.amazon?.max ?? 0) || null;
                }
            } catch (_) {
                // ignore
            }

            const devices = await ksFetchMonitorDevices();
            const list = Array.isArray(devices) ? devices : [];
            let sumGen = 0;
            let sumAmz = 0;
            const normalCaps = [];
            const amazonCaps = [];
            for (const d of list) {
                if (!d || !d.online) continue;
                const counts = ksGetDeviceActiveScraperCounts(d);
                sumGen += Number(counts.generales) || 0;
                sumAmz += Number(counts.amazon) || 0;
                if (!d.protected) {
                    normalCaps.push(ksGetDeviceNormalCapacityMax(d));
                    amazonCaps.push(ksGetDeviceAmazonCapacityMax(d));
                }
            }

            if (Number.isFinite(localNormalMax) && localNormalMax > 0) normalCaps.unshift(localNormalMax);
            if (Number.isFinite(localAmazonMax) && localAmazonMax > 0) amazonCaps.unshift(localAmazonMax);

            estadoGlobal.generales_max = normalCaps.length ? Math.max(1, Math.min(...normalCaps)) : 500;
            estadoGlobal.amazon_max = amazonCaps.length ? Math.max(1, Math.min(...amazonCaps)) : 500;
            estadoGlobal.generales_activos = serverGen + sumGen;
            estadoGlobal.amazon_activos = serverAmz + sumAmz;
            ksRefreshTopScraperCountersFromGlobalState();

            const stoppableDevices = list.filter(d => d && !d.protected && d.online && d.enabled !== false);
            const localDev = ksGetProtectedMonitorDevice(list);
            const localMode = String(localDev?.mode || 'off');
            const configuredGenerales = Math.max(0, Number(localDev?.normal_concurrency || 0))
                + stoppableDevices.reduce((sum, d) => sum + (ksDeviceModeHasNormal(d?.mode) ? Math.max(0, Number(d?.normal_concurrency || 0)) : 0), 0);
            const configuredAmazon = Math.max(0, Number(localDev?.amazon_processes || 0))
                + stoppableDevices.reduce((sum, d) => sum + (ksDeviceModeHasAmazon(d?.mode) ? Math.max(0, Number(d?.amazon_processes || 0)) : 0), 0);
            const selectedProfile = ksNormalizeAutomationProfile(ksGetMonitorIntensitySelect()?.value);
            const forceSyncInputs = ksShouldForceConfiguredInputSync(selectedProfile);
            const stopGenerales = ksDeviceModeHasNormal(localMode) || stoppableDevices.some(d => ksDeviceModeHasNormal(d?.mode));
            const stopAmazon = ksDeviceModeHasAmazon(localMode) || stoppableDevices.some(d => ksDeviceModeHasAmazon(d?.mode));
            ksSetConfiguredScraperState({
                generales: configuredGenerales,
                amazon: configuredAmazon,
                stopGenerales,
                stopAmazon,
            });

            const scraperCountInput = document.getElementById('scraper-count');
            if (scraperCountInput) {
                scraperCountInput.max = String(estadoGlobal.generales_max);
                if (forceSyncInputs) {
                    scraperCountInput.value = String(Math.max(1, Math.min(estadoGlobal.generales_max || 500, configuredGenerales || 1)));
                } else if (Number(scraperCountInput.value) > Number(scraperCountInput.max)) {
                    scraperCountInput.value = scraperCountInput.max;
                }
            }

            const amazonCountInput = document.getElementById('amazon-scraper-count');
            if (amazonCountInput) {
                amazonCountInput.max = String(estadoGlobal.amazon_max);
                if (forceSyncInputs) {
                    amazonCountInput.value = String(Math.max(1, Math.min(estadoGlobal.amazon_max || 500, configuredAmazon || 1)));
                } else if (Number(amazonCountInput.value) > Number(amazonCountInput.max)) {
                    amazonCountInput.value = amazonCountInput.max;
                }
            }

            actualizarBotonesSegunEstado();
            return;
        }

        // Si el selector está en “Local”, usar el heartbeat del device + /scrapers/estado-global
        // como fuente de verdad. El heartbeat puede llegar con retardo (~15s), así que
        // tomamos el máximo de ambas fuentes para no mostrar 0 cuando los scrapers están activos.
        if (ksIsServerSelection(ksMonitorSelectedDeviceId)) {
            let localDev = null;
            try {
                const devices = await ksFetchMonitorDevices();
                const list = Array.isArray(devices) ? devices : [];
                localDev = ksGetProtectedMonitorDevice(list);
            } catch (_) {
                localDev = null;
            }
            const localCounts = ksGetDeviceActiveScraperCounts(localDev);

            // Consultar también el estado real del scraper manager local
            let serverGen = 0, serverAmz = 0;
            try {
                const sgRes = await fetch(`${BACKEND_URL}/scrapers/estado-global`);
                if (sgRes.ok) {
                    const sg = await sgRes.json();
                    serverGen = Number(sg?.generales?.activos ?? 0) || 0;
                    serverAmz = Number(sg?.amazon?.activos ?? 0) || 0;
                }
            } catch (_) {}

            estadoGlobal.generales_activos = Math.max(localCounts.generales, serverGen);
            estadoGlobal.amazon_activos = Math.max(localCounts.amazon, serverAmz);
            estadoGlobal.generales_max = Number(localDev?.normal_capacity_max) || 500;
            estadoGlobal.amazon_max = Number(localDev?.amazon_capacity_max) || 500;
            ksRefreshTopScraperCountersFromGlobalState();
            const localMode = String(localDev?.mode || 'off');
            ksSetConfiguredScraperState({
                generales: ksDeviceModeHasNormal(localMode) ? Math.max(0, Number(localDev?.normal_concurrency || 0)) : 0,
                amazon: ksDeviceModeHasAmazon(localMode) ? Math.max(0, Number(localDev?.amazon_processes || 0)) : 0,
                stopGenerales: ksDeviceModeHasNormal(localMode),
                stopAmazon: ksDeviceModeHasAmazon(localMode),
            });
            const localProfile = ksGetDeviceAutomationProfile(localDev);
            const forceSyncInputs = ksShouldForceConfiguredInputSync(localProfile);

            const scraperCountInput = document.getElementById('scraper-count');
            if (scraperCountInput) {
                scraperCountInput.max = String(estadoGlobal.generales_max || 500);
                const desired = localDev ? Math.min(estadoGlobal.generales_max || 500, Math.max(1, Number(localDev?.normal_concurrency || 1))) : null;
                if ((forceSyncInputs || !ksScraperCountUserEdited) && desired != null) {
                    scraperCountInput.value = String(desired);
                } else if (Number(scraperCountInput.value) > Number(scraperCountInput.max)) {
                    scraperCountInput.value = scraperCountInput.max;
                }
            }
            const amazonCountInput = document.getElementById('amazon-scraper-count');
            if (amazonCountInput) {
                amazonCountInput.max = String(estadoGlobal.amazon_max || 500);
                const desired = localDev ? Math.min(estadoGlobal.amazon_max || 500, Math.max(1, Number(localDev?.amazon_processes || 1))) : null;
                if ((forceSyncInputs || !ksAmazonCountUserEdited) && desired != null) {
                    amazonCountInput.value = String(desired);
                } else if (Number(amazonCountInput.value) > Number(amazonCountInput.max)) {
                    amazonCountInput.value = amazonCountInput.max;
                }
            }

            actualizarBotonesSegunEstado();
            return;
        }

        // Si hay dispositivo concreto seleccionado, el control/indicador debe reflejar SU config.
        if (ksMonitorSelectedDeviceId && !ksIsAllDevicesSelection(ksMonitorSelectedDeviceId)) {
            const devices = await ksFetchMonitorDevices();
            const list = Array.isArray(devices) ? devices : [];
            const dev = list.find(d => String(d?.id || '') === String(ksMonitorSelectedDeviceId));
            if (!dev) throw new Error('Dispositivo seleccionado no encontrado');

            const normal = Number(dev?.normal_concurrency || 1);
            const amazon = Number(dev?.amazon_processes || 1);
            const activeCounts = ksGetDeviceActiveScraperCounts(dev);

            estadoGlobal.generales_max = ksGetDeviceNormalCapacityMax(dev);
            estadoGlobal.amazon_max = ksGetDeviceAmazonCapacityMax(dev);
            estadoGlobal.generales_activos = activeCounts.generales;
            estadoGlobal.amazon_activos = activeCounts.amazon;
            ksRefreshTopScraperCountersFromGlobalState();
            const mode = String(dev?.mode || 'off');
            ksSetConfiguredScraperState({
                generales: ksDeviceModeHasNormal(mode) ? Math.max(0, Number(dev?.normal_concurrency || 0)) : 0,
                amazon: ksDeviceModeHasAmazon(mode) ? Math.max(0, Number(dev?.amazon_processes || 0)) : 0,
                stopGenerales: ksDeviceModeHasNormal(mode),
                stopAmazon: ksDeviceModeHasAmazon(mode),
            });
            const deviceProfile = ksGetDeviceAutomationProfile(dev);
            const forceSyncInputs = ksShouldForceConfiguredInputSync(deviceProfile);

            // Ajustar inputs y que cada dispositivo “recuerde” su número
            const scraperCountInput = document.getElementById('scraper-count');
            if (scraperCountInput) {
                scraperCountInput.max = String(estadoGlobal.generales_max);
                const desired = Math.min(estadoGlobal.generales_max, Math.max(1, Number(dev?.normal_concurrency || 1)));
                if (forceSyncInputs || !ksScraperCountUserEdited) {
                    scraperCountInput.value = String(desired);
                }
            }

            const amazonCountInput = document.getElementById('amazon-scraper-count');
            if (amazonCountInput) {
                amazonCountInput.max = String(estadoGlobal.amazon_max);
                const desired = Math.min(estadoGlobal.amazon_max, Math.max(1, Number(dev?.amazon_processes || 1)));
                if (forceSyncInputs || !ksAmazonCountUserEdited) {
                    amazonCountInput.value = String(desired);
                }
            }

            actualizarBotonesSegunEstado();
            return;
        }

        // Fallback (modo antiguo): estado global del servidor
        const url = `${BACKEND_URL}/scrapers/estado-global`;
        console.log('Sincronizando estado desde:', url);

        const response = await fetch(url);

        if (!response.ok) {
            console.error('Error en sincronización HTTP:', response.status);
            return;
        }

        const estado = await response.json();
        console.log('Estado recibido del backend:', estado);

        estadoGlobal.generales_activos = estado.generales.activos;
        estadoGlobal.amazon_activos = estado.amazon.activos;
        estadoGlobal.generales_max = estado.generales.max;
        estadoGlobal.amazon_max = estado.amazon.max;
        ksRefreshTopScraperCountersFromGlobalState();
        ksSetConfiguredScraperState({
            generales: estado.generales.activos,
            amazon: estado.amazon.activos,
            stopGenerales: Number(estado.generales.activos || 0) > 0,
            stopAmazon: Number(estado.amazon.activos || 0) > 0,
        });

        const scraperCountInput = document.getElementById('scraper-count');
        if (scraperCountInput) {
            scraperCountInput.max = String(estadoGlobal.generales_max || 500);
            if (Number(scraperCountInput.value) > Number(scraperCountInput.max)) {
                scraperCountInput.value = scraperCountInput.max;
            }
        }
        const amazonCountInput = document.getElementById('amazon-scraper-count');
        if (amazonCountInput) {
            amazonCountInput.max = String(estadoGlobal.amazon_max || 500);
            if (Number(amazonCountInput.value) > Number(amazonCountInput.max)) {
                amazonCountInput.value = amazonCountInput.max;
            }
        }

        console.log(`Estado actualizado: ${estadoGlobal.generales_activos} generales, ${estadoGlobal.amazon_activos} Amazon`);
        actualizarBotonesSegunEstado();

    } catch (error) {
        console.error('Error sincronizando estado:', error);
    }
}

/**
 * Actualiza los botones según el estado REAL del backend
 * No depende de ninguna variable local - solo del estado global sincronizado
 */
function actualizarBotonesSegunEstado() {
    // Botones de scrapers generales
    const stopBtn = document.getElementById('stop-scrapers-btn');
    
    // Botones de Amazon
    const stopAmazonBtn = document.getElementById('stop-amazon-btn');
    
    // El botón de detener generales se habilita SOLO si hay activos
    if (stopBtn) {
        const activeGenerales = Number(estadoGlobal.generales_activos || 0);
        const configuredGenerales = Number(estadoGlobal.generales_configurados || 0);
        const canStopGenerales = activeGenerales > 0 || !!estadoGlobal.generales_stop_disponible;
        stopBtn.disabled = !canStopGenerales;
        // Cambiar el texto para mostrar cuántos hay
        if (activeGenerales > 0) {
            if (ksIsAllDevicesSelection(ksMonitorSelectedDeviceId)) {
                stopBtn.textContent = `⏹️ Detener TODOS (${activeGenerales})`;
            } else {
                stopBtn.textContent = `⏹️ Detener (${activeGenerales})`;
            }
        } else if (configuredGenerales > 0 && canStopGenerales) {
            stopBtn.textContent = ksIsAllDevicesSelection(ksMonitorSelectedDeviceId)
                ? `⏹️ Detener TODOS (config. ${configuredGenerales})`
                : `⏹️ Detener (config. ${configuredGenerales})`;
        } else {
            stopBtn.textContent = ksIsAllDevicesSelection(ksMonitorSelectedDeviceId) ? '⏹️ Detener TODOS' : '⏹️ Detener';
        }
    }
    
    // El botón de detener Amazon se habilita SOLO si hay activos
    if (stopAmazonBtn) {
        const activeAmazon = Number(estadoGlobal.amazon_activos || 0);
        const configuredAmazon = Number(estadoGlobal.amazon_configurados || 0);
        const canStopAmazon = activeAmazon > 0 || !!estadoGlobal.amazon_stop_disponible;
        stopAmazonBtn.disabled = !canStopAmazon;
        // Cambiar el texto para mostrar cuántos hay
        if (activeAmazon > 0) {
            if (ksIsAllDevicesSelection(ksMonitorSelectedDeviceId)) {
                stopAmazonBtn.textContent = `⏹️ Detener TODOS (${activeAmazon})`;
            } else {
                stopAmazonBtn.textContent = `⏹️ Detener (${activeAmazon})`;
            }
        } else if (configuredAmazon > 0 && canStopAmazon) {
            stopAmazonBtn.textContent = ksIsAllDevicesSelection(ksMonitorSelectedDeviceId)
                ? `⏹️ Detener TODOS (config. ${configuredAmazon})`
                : `⏹️ Detener (config. ${configuredAmazon})`;
        } else {
            stopAmazonBtn.textContent = ksIsAllDevicesSelection(ksMonitorSelectedDeviceId) ? '⏹️ Detener TODOS' : '⏹️ Detener';
        }
    }

    ksUpdateScrapersControlLabels();
}

async function executeScrapers() {
    const executeBtn = document.getElementById('start-scrapers-btn');
    const count = parseInt(document.getElementById('scraper-count').value);

    const isAll = ksIsAllDevicesSelection(ksMonitorSelectedDeviceId);

    // Bloquear botón para evitar doble click
    if (executeBtn) {
        executeBtn.disabled = true;
        executeBtn.textContent = '⏳ Iniciando...';
    }

    try {
        const devices = await ksFetchMonitorDevices();
        const list = Array.isArray(devices) ? devices : [];
        const localDev = ksGetProtectedMonitorDevice(list);
        const selectedDev = list.find(d => String(d?.id || '') === String(ksMonitorSelectedDeviceId)) || null;
        const profile = isAll
            ? ksNormalizeAutomationProfile(ksGetMonitorIntensitySelect()?.value)
            : (ksIsServerSelection(ksMonitorSelectedDeviceId)
                ? ksGetDeviceAutomationProfile(localDev)
                : ksGetDeviceAutomationProfile(selectedDev));
        const autoMode = ksIsAutomationRunningProfile(profile);

        if (!autoMode) {
            if (count <= 0 || Number.isNaN(count)) {
                showExecutionStatus(`Por favor, introduce un número válido (1-${estadoGlobal.generales_max || 500})`, 'error');
                return;
            }

            if (count > (estadoGlobal.generales_max || 500)) {
                showExecutionStatus(`Máximo ${estadoGlobal.generales_max || 500} scrapers para este equipo`, 'error');
                return;
            }
        }

        let optimisticGenerales = 0;

        if (isAll) {
            showExecutionStatus(autoMode
                ? `⏳ Iniciando scrapers en TODOS con modo ${profile.toUpperCase()}...`
                : '⏳ Iniciando scrapers en TODOS...', 'pending');

            let localCount = count;
            if (autoMode && localDev?.id) {
                const patchedLocal = await ksPatchMonitorDevice(String(localDev.id), {
                    enabled: true,
                    mode: ksDeviceModeStartNormal(localDev?.mode),
                    automation_profile: profile,
                });
                localCount = Math.max(1, Number(patchedLocal?.device?.normal_concurrency || localDev?.normal_concurrency || 1));
                showExecutionStatus(`Aviso: en TODOS se aplicará el modo ${profile.toUpperCase()} por dispositivo.`, 'pending');
            }

            // 1) Local (via device command)
            if (localDev?.id) {
                if (!autoMode) {
                    await ksPatchMonitorDevice(String(localDev.id), {
                        enabled: true,
                        mode: ksDeviceModeStartNormal(localDev?.mode),
                        normal_concurrency: localCount,
                    });
                }
                await ksEnqueueMonitorDeviceCommand(String(localDev.id), 'run_normal_once', null);
            }

            // 2) Dispositivos ONLINE
            const targets = list.filter(d => d && d.online && d.enabled !== false && !d.protected && String(d?.id || ''));

            const results = await Promise.allSettled(targets.map(async (d) => {
                const deviceId = String(d.id);
                const nextMode = ksDeviceModeStartNormal(d?.mode);
                if (autoMode) {
                    await ksPatchMonitorDevice(deviceId, {
                        enabled: true,
                        mode: nextMode,
                        automation_profile: profile,
                    });
                } else {
                    await ksPatchMonitorDevice(deviceId, {
                        enabled: true,
                        mode: nextMode,
                        normal_concurrency: count,
                    });
                }
                await ksEnqueueMonitorDeviceCommand(deviceId, 'run_normal_once', null);
                return deviceId;
            }));

            const ok = results.filter(r => r.status === 'fulfilled').length;
            const fail = results.length - ok;
            const shownCount = autoMode ? localCount : count;
            showExecutionStatus(`✅ ${shownCount} scraper(s) lanzado(s) en TODOS (Local + ${ok} dispositivo(s) ONLINE${fail ? `; fallos: ${fail}` : ''})`, 'success');
            optimisticGenerales = shownCount;

        } else if (ksIsServerSelection(ksMonitorSelectedDeviceId)) {
            showExecutionStatus('⏳ Iniciando scrapers en Local...', 'pending');
            if (!localDev) throw new Error('Dispositivo local no encontrado');
            let localCount = count;
            const patchPayload = autoMode
                ? { enabled: true, mode: ksDeviceModeStartNormal(localDev?.mode), automation_profile: profile }
                : { enabled: true, mode: ksDeviceModeStartNormal(localDev?.mode), normal_concurrency: count };
            const patchedLocal = await ksPatchMonitorDevice(String(localDev.id), patchPayload);
            if (autoMode) localCount = Math.max(1, Number(patchedLocal?.device?.normal_concurrency || localDev?.normal_concurrency || 1));
            await ksEnqueueMonitorDeviceCommand(String(localDev.id), 'run_normal_once', null);
            showExecutionStatus(`✅ ${localCount} scraper(s) iniciados en Local`, 'success');
            optimisticGenerales = localCount;
        } else {
            showExecutionStatus('⏳ Configurando scrapers en el dispositivo...', 'pending');

            const dev = selectedDev;
            if (!dev) throw new Error('Dispositivo seleccionado no encontrado');

            const nextMode = ksDeviceModeStartNormal(dev?.mode);

            const patched = await ksPatchMonitorDevice(ksMonitorSelectedDeviceId, autoMode ? {
                enabled: true,
                mode: nextMode,
                automation_profile: profile,
            } : {
                enabled: true,
                mode: nextMode,
                normal_concurrency: count,
            });

            await ksEnqueueMonitorDeviceCommand(ksMonitorSelectedDeviceId, 'run_normal_once', null);

            const appliedCount = autoMode
                ? Math.max(1, Number(patched?.device?.normal_concurrency || dev?.normal_concurrency || 1))
                : count;

            showExecutionStatus(
                `✅ ${appliedCount} scraper(s) configurado(s) en ${ksMonitorSelectedDeviceName || 'dispositivo'}`,
                'success'
            );
            optimisticGenerales = appliedCount;
        }

        await sincronizarEstadoGlobal();
        // Si el heartbeat aún no reportó, mantener el valor conocido en el indicador
        if (estadoGlobal.generales_activos === 0 && optimisticGenerales > 0) {
            estadoGlobal.generales_activos = optimisticGenerales;
            ksRefreshTopScraperCountersFromGlobalState();
        }
        setTimeout(() => updateMetrics(), 500);
        ksStartFastPoll(); // Sondeo rápido 500ms durante 20s para capturar heartbeat en tiempo real

    } catch (error) {
        console.error('Error ejecutando scrapers:', error);
        showExecutionStatus(`Error: ${error.message}`, 'error');
    } finally {
        // Rehabilitar botón siempre
        if (executeBtn) {
            executeBtn.disabled = false;
            executeBtn.textContent = '▶️ Ejecutar';
        }
    }
}

// Variables de monitoreo local (solo para jobs iniciados desde esta pestaña)
let currentJobId = null;
let monitorInterval = null;

async function monitorJob(jobId) {
    currentJobId = jobId;
    
    // Consultar estado cada 3 segundos
    monitorInterval = setInterval(async () => {
        try {
            const response = await fetch(`${BACKEND_URL}/scrapers/${jobId}/estado`);
            const data = await response.json();

            if (data.status === 'completed' || data.status === 'stopped' || data.status === 'failed') {
                clearInterval(monitorInterval);
                monitorInterval = null;
                currentJobId = null;
                
                // Forzar sincronización
                await sincronizarEstadoGlobal();
                
                if (data.status === 'completed') {
                    showExecutionStatus('Scrapers completados', 'success');
                } else if (data.status === 'failed') {
                    showExecutionStatus(`Error: ${data.error}`, 'error');
                }
            }
        } catch (error) {
            console.warn('Error monitoreando job:', error);
        }
    }, 3000);
}

/**
 * Detiene TODOS los scrapers generales activos
 * Funciona desde cualquier pestaña - llama directamente al backend
 */
async function stopScrapers() {
    console.log('stopScrapers() - Estado actual:', estadoGlobal);

    const isAll = ksIsAllDevicesSelection(ksMonitorSelectedDeviceId);
    
    try {
        if (isAll) {
            showExecutionStatus('⏹️ Deteniendo scrapers en TODOS...', 'pending');

            const devices = await ksFetchMonitorDevices();
            const list = Array.isArray(devices) ? devices : [];
            const localDevStop = ksGetProtectedMonitorDevice(list);

            // 1) Local (via device command)
            if (localDevStop?.id) {
                await ksPatchMonitorDevice(String(localDevStop.id), { mode: ksDeviceModeStopNormal(localDevStop?.mode) });
                await ksEnqueueMonitorDeviceCommand(String(localDevStop.id), 'stop_now', null);
            }

            // 2) Dispositivos ONLINE
            const targets = list.filter(d => d && d.online && d.enabled !== false && !d.protected && String(d?.id || ''));

            const results = await Promise.allSettled(targets.map(async (d) => {
                const deviceId = String(d.id);
                const nextMode = ksDeviceModeStopNormal(d?.mode);
                await ksPatchMonitorDevice(deviceId, { mode: nextMode });
                await ksEnqueueMonitorDeviceCommand(deviceId, 'stop_now', null);
                return deviceId;
            }));

            const ok = results.filter(r => r.status === 'fulfilled').length;
            const fail = results.length - ok;
            showExecutionStatus(`Generales detenidos en TODOS (Local + ${ok} dispositivo(s) ONLINE${fail ? `; fallos: ${fail}` : ''})`, 'success');

        } else if (ksIsServerSelection(ksMonitorSelectedDeviceId)) {
            showExecutionStatus('⏹️ Deteniendo scrapers en Local...', 'pending');
            const devices2 = await ksFetchMonitorDevices();
            const list2 = Array.isArray(devices2) ? devices2 : [];
            const localDevS = ksGetProtectedMonitorDevice(list2);
            if (!localDevS) throw new Error('Dispositivo local no encontrado');
            await ksPatchMonitorDevice(String(localDevS.id), { mode: ksDeviceModeStopNormal(localDevS?.mode) });
            await ksEnqueueMonitorDeviceCommand(String(localDevS.id), 'stop_now', null);
        } else {
            showExecutionStatus('⏹️ Deteniendo scrapers del dispositivo...', 'pending');

            const devices = await ksFetchMonitorDevices();
            const list = Array.isArray(devices) ? devices : [];
            const dev = list.find(d => String(d?.id || '') === String(ksMonitorSelectedDeviceId));
            if (!dev) throw new Error('Dispositivo seleccionado no encontrado');

            const nextMode = ksDeviceModeStopNormal(dev?.mode);
            await ksPatchMonitorDevice(ksMonitorSelectedDeviceId, { mode: nextMode });
            await ksEnqueueMonitorDeviceCommand(ksMonitorSelectedDeviceId, 'stop_now', null);
        }

        await sincronizarEstadoGlobal();
        const activeNow = Number(estadoGlobal.generales_activos ?? 0);
        showExecutionStatus(`Generales detenidos. Activos ahora: ${activeNow}`, 'success');
        setTimeout(updateMetrics, 500);

    } catch (error) {
        console.error('Error en stopScrapers:', error);
        showExecutionStatus(`Error: ${error.message}`, 'error');
    }
}

function showExecutionStatus(message, type = 'info') {
    const statusEl = document.getElementById('execution-status');
    const messageEl = document.getElementById('status-message');

    if (!statusEl || !messageEl) return; // Elementos no existen

    if (messageEl) {
        messageEl.textContent = message;
    }
    if (statusEl) {
        statusEl.className = `execution-status ${type}`;
    }

    // Auto-hide después de 5 segundos
    setTimeout(() => {
        if (statusEl && statusEl.classList) {
            statusEl.classList.add('hidden');
        }
    }, 5000);
}

// ============================================
// CONTROLES DE AMAZON SCRAPERS
// ============================================
// Variables de monitoreo Amazon local
let currentAmazonJobId = null;
let amazonMonitorInterval = null;

function initializeAmazonControls() {
    console.log('Controles de Amazon inicializados (usan onclick en HTML)');
}

async function executeAmazonScrapers() {
    console.log('executeAmazonScrapers() llamada');
    
    const executeBtn = document.getElementById('start-amazon-btn');
    const countInput = document.getElementById('amazon-scraper-count');
    const count = countInput ? parseInt(countInput.value) || 1 : 1;
    
    console.log('Cantidad de Amazon scrapers:', count);

    const isAll = ksIsAllDevicesSelection(ksMonitorSelectedDeviceId);
    
    // Bloquear botón para evitar doble click
    if (executeBtn) {
        executeBtn.disabled = true;
        executeBtn.textContent = '⏳ Iniciando...';
    }

    try {
        const devices = await ksFetchMonitorDevices();
        const list = Array.isArray(devices) ? devices : [];
        const localDev = ksGetProtectedMonitorDevice(list);
        const selectedDev = list.find(d => String(d?.id || '') === String(ksMonitorSelectedDeviceId)) || null;
        const profile = isAll
            ? ksNormalizeAutomationProfile(ksGetMonitorIntensitySelect()?.value)
            : (ksIsServerSelection(ksMonitorSelectedDeviceId)
                ? ksGetDeviceAutomationProfile(localDev)
                : ksGetDeviceAutomationProfile(selectedDev));
        const autoMode = ksIsAutomationRunningProfile(profile);
        const amazonMax = (estadoGlobal && typeof estadoGlobal.amazon_max === 'number') ? estadoGlobal.amazon_max : 500;

        if (!autoMode && (count <= 0 || count > amazonMax)) {
            showExecutionStatus(`Número inválido (1-${amazonMax})`, 'error');
            return;
        }

        let optimisticAmazon = 0;

        if (isAll) {
            showExecutionStatus(autoMode
                ? `⏳ Iniciando comparadores en TODOS con modo ${profile.toUpperCase()}...`
                : '⏳ Iniciando Amazon scrapers en TODOS...', 'pending');

            let localCount = count;
            if (autoMode && localDev?.id) {
                const patchedLocal = await ksPatchMonitorDevice(String(localDev.id), {
                    enabled: true,
                    mode: ksDeviceModeStartAmazon(localDev?.mode),
                    automation_profile: profile,
                });
                localCount = Math.max(1, Number(patchedLocal?.device?.amazon_processes || localDev?.amazon_processes || 1));
                showExecutionStatus(`Aviso: en TODOS se aplicará el modo ${profile.toUpperCase()} por dispositivo.`, 'pending');
            }

            // 1) Local (via device command)
            if (localDev?.id) {
                if (!autoMode) {
                    await ksPatchMonitorDevice(String(localDev.id), {
                        enabled: true,
                        mode: ksDeviceModeStartAmazon(localDev?.mode),
                        amazon_processes: localCount,
                    });
                }
                await ksEnqueueMonitorDeviceCommand(String(localDev.id), 'run_amazon_once', null);
            }

            // 2) Dispositivos ONLINE
            const targets = list.filter(d => d && d.online && d.enabled !== false && !d.protected && String(d?.id || ''));

            const results = await Promise.allSettled(targets.map(async (d) => {
                const deviceId = String(d.id);
                const nextMode = ksDeviceModeStartAmazon(d?.mode);
                if (autoMode) {
                    await ksPatchMonitorDevice(deviceId, {
                        enabled: true,
                        mode: nextMode,
                        automation_profile: profile,
                    });
                } else {
                    await ksPatchMonitorDevice(deviceId, {
                        enabled: true,
                        mode: nextMode,
                        amazon_processes: count,
                    });
                }
                await ksEnqueueMonitorDeviceCommand(deviceId, 'run_amazon_once', null);
                return deviceId;
            }));

            const ok = results.filter(r => r.status === 'fulfilled').length;
            const fail = results.length - ok;
            const shownCount = autoMode ? localCount : count;
            showExecutionStatus(`✅ ${shownCount} comparador(es) lanzado(s) en TODOS (Local + ${ok} dispositivo(s) ONLINE${fail ? `; fallos: ${fail}` : ''})`, 'success');
            optimisticAmazon = shownCount;

        } else if (ksIsServerSelection(ksMonitorSelectedDeviceId)) {
            showExecutionStatus('⏳ Iniciando comparadores en Local...', 'pending');
            if (!localDev) throw new Error('Dispositivo local no encontrado');
            let localCount = count;
            const patchPayloadAmz = autoMode
                ? { enabled: true, mode: ksDeviceModeStartAmazon(localDev?.mode), automation_profile: profile }
                : { enabled: true, mode: ksDeviceModeStartAmazon(localDev?.mode), amazon_processes: count };
            const patchedLocalAmz = await ksPatchMonitorDevice(String(localDev.id), patchPayloadAmz);
            if (autoMode) localCount = Math.max(1, Number(patchedLocalAmz?.device?.amazon_processes || localDev?.amazon_processes || 1));
            await ksEnqueueMonitorDeviceCommand(String(localDev.id), 'run_amazon_once', null);
            showExecutionStatus(`✅ ${localCount} comparador(es) iniciados en Local`, 'success');
            optimisticAmazon = localCount;
        } else {
            showExecutionStatus('⏳ Configurando comparadores en el dispositivo...', 'pending');

            const dev = selectedDev;
            if (!dev) throw new Error('Dispositivo seleccionado no encontrado');

            const nextMode = ksDeviceModeStartAmazon(dev?.mode);

            const patched = await ksPatchMonitorDevice(ksMonitorSelectedDeviceId, autoMode ? {
                enabled: true,
                mode: nextMode,
                automation_profile: profile,
            } : {
                enabled: true,
                mode: nextMode,
                amazon_processes: count,
            });

            await ksEnqueueMonitorDeviceCommand(ksMonitorSelectedDeviceId, 'run_amazon_once', null);

            const appliedCount = autoMode
                ? Math.max(1, Number(patched?.device?.amazon_processes || dev?.amazon_processes || 1))
                : count;
            showExecutionStatus(`✅ ${appliedCount} comparador(es) configurado(s) en ${ksMonitorSelectedDeviceName || 'dispositivo'}`, 'success');
            optimisticAmazon = appliedCount;
        }

        await sincronizarEstadoGlobal();
        // Si el heartbeat aún no reportó, mantener el valor conocido en el indicador
        if (estadoGlobal.amazon_activos === 0 && optimisticAmazon > 0) {
            estadoGlobal.amazon_activos = optimisticAmazon;
            ksRefreshTopScraperCountersFromGlobalState();
        }
        setTimeout(updateMetrics, 500);
        ksStartFastPoll(); // Sondeo rápido 500ms durante 20s para capturar heartbeat en tiempo real

    } catch (error) {
        console.error('Error:', error);
        showExecutionStatus(`Error: ${error.message}`, 'error');
    } finally {
        // Rehabilitar botón siempre
        if (executeBtn) {
            executeBtn.disabled = false;
            executeBtn.textContent = '▶️ Ejecutar';
        }
    }
}

async function monitorAmazonJob(jobId) {
    amazonMonitorInterval = setInterval(async () => {
        try {
            const response = await fetch(`${BACKEND_URL}/amazon-scrapers/${jobId}/estado`);
            const data = await response.json();

            if (data.status === 'completed' || data.status === 'stopped' || data.status === 'failed') {
                clearInterval(amazonMonitorInterval);
                amazonMonitorInterval = null;
                currentAmazonJobId = null;
                
                // Forzar sincronización
                await sincronizarEstadoGlobal();
                
                if (data.status === 'completed') {
                    showExecutionStatus('Amazon scrapers completados', 'success');
                } else if (data.status === 'failed') {
                    showExecutionStatus(`Error: ${data.error || 'desconocido'}`, 'error');
                }
            }
        } catch (error) {
            console.warn('Error monitoreando Amazon job:', error);
        }
    }, 3000);
}

/**
 * Detiene TODOS los Amazon scrapers activos
 * Funciona desde cualquier pestaña - llama directamente al backend
 */
async function stopAmazonScrapers() {
    console.log('stopAmazonScrapers() - Estado actual:', estadoGlobal);

    const isAll = ksIsAllDevicesSelection(ksMonitorSelectedDeviceId);
    
    try {
        if (isAll) {
            showExecutionStatus('⏹️ Deteniendo Amazon scrapers en TODOS...', 'pending');

            const devices = await ksFetchMonitorDevices();
            const list = Array.isArray(devices) ? devices : [];
            const localDevStopAmz = ksGetProtectedMonitorDevice(list);

            // 1) Local (via device command)
            if (localDevStopAmz?.id) {
                await ksPatchMonitorDevice(String(localDevStopAmz.id), { mode: ksDeviceModeStopAmazon(localDevStopAmz?.mode) });
                await ksEnqueueMonitorDeviceCommand(String(localDevStopAmz.id), 'stop_now', null);
            }

            // 2) Dispositivos ONLINE
            const targets = list.filter(d => d && d.online && d.enabled !== false && !d.protected && String(d?.id || ''));

            const results = await Promise.allSettled(targets.map(async (d) => {
                const deviceId = String(d.id);
                const nextMode = ksDeviceModeStopAmazon(d?.mode);
                await ksPatchMonitorDevice(deviceId, { mode: nextMode });
                await ksEnqueueMonitorDeviceCommand(deviceId, 'stop_now', null);
                return deviceId;
            }));

            const ok = results.filter(r => r.status === 'fulfilled').length;
            const fail = results.length - ok;
            showExecutionStatus(`Amazon detenido(s) en TODOS (Local + ${ok} dispositivo(s) ONLINE${fail ? `; fallos: ${fail}` : ''})`, 'success');

        } else if (ksIsServerSelection(ksMonitorSelectedDeviceId)) {
            showExecutionStatus('⏹️ Deteniendo Amazon scrapers en Local...', 'pending');
            const devicesAmz2 = await ksFetchMonitorDevices();
            const listAmz2 = Array.isArray(devicesAmz2) ? devicesAmz2 : [];
            const localDevSA = ksGetProtectedMonitorDevice(listAmz2);
            if (!localDevSA) throw new Error('Dispositivo local no encontrado');
            await ksPatchMonitorDevice(String(localDevSA.id), { mode: ksDeviceModeStopAmazon(localDevSA?.mode) });
            await ksEnqueueMonitorDeviceCommand(String(localDevSA.id), 'stop_now', null);
        } else {
            showExecutionStatus('⏹️ Deteniendo Amazon scrapers del dispositivo...', 'pending');

            const devices = await ksFetchMonitorDevices();
            const list = Array.isArray(devices) ? devices : [];
            const dev = list.find(d => String(d?.id || '') === String(ksMonitorSelectedDeviceId));
            if (!dev) throw new Error('Dispositivo seleccionado no encontrado');

            const nextMode = ksDeviceModeStopAmazon(dev?.mode);
            await ksPatchMonitorDevice(ksMonitorSelectedDeviceId, { mode: nextMode });
            await ksEnqueueMonitorDeviceCommand(ksMonitorSelectedDeviceId, 'stop_now', null);
        }

        await sincronizarEstadoGlobal();
        const activeNow = Number(estadoGlobal.amazon_activos ?? 0);
        showExecutionStatus(`Amazon detenido(s). Activos ahora: ${activeNow}`, 'success');
        setTimeout(updateMetrics, 500);

    } catch (error) {
        console.error('Error en stopAmazonScrapers:', error);
        showExecutionStatus(`Error: ${error.message}`, 'error');
    }
}

// ============================================
// UTILIDADES
// ============================================

// Actualizar la hora cada segundo
setInterval(updateLastUpdateTime, 1000);

// Formatear números grandes con separadores
function formatNumber(num) {
    return num.toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
}

/**
 * Simplifica una URL para mostrarla de forma legible
 * Ejemplo: "https://www.fnac.es/SearchResult?search=iphone" -> "fnac.es/.../iphone"
 */
function simplificarUrl(url) {
    if (!url) return '-';
    
    try {
        const urlObj = new URL(url);
        let dominio = urlObj.hostname.replace('www.', '');
        
        // Extraer la parte más relevante de la URL
        let path = urlObj.pathname;
        let search = urlObj.searchParams.get('search') || 
                     urlObj.searchParams.get('q') || 
                     urlObj.searchParams.get('query') ||
                     urlObj.searchParams.get('SearchText') ||
                     urlObj.searchParams.get('keyword');
        
        // Si hay un término de búsqueda, mostrarlo
        if (search) {
            // Limitar longitud del término
            if (search.length > 25) search = search.substring(0, 22) + '...';
            return `${dominio}/.../${search}`;
        }
        
        // Si no hay búsqueda, mostrar el último segmento del path
        let segments = path.split('/').filter(s => s.length > 0);
        if (segments.length > 0) {
            let ultimo = segments[segments.length - 1];
            if (ultimo.length > 30) ultimo = ultimo.substring(0, 27) + '...';
            return `${dominio}/.../${ultimo}`;
        }
        
        return dominio;
    } catch (e) {
        // Si no es una URL válida, truncar
        if (url.length > 40) return url.substring(0, 37) + '...';
        return url;
    }
}

// ============================================
// FUNCIONES DE GESTIÓN DE LINKS
// ============================================

/**
 * Carga y muestra la última URL añadida al sistema
 */
async function ksCargarUltimaUrl() {
    try {
        const data = await ksFetchUltimaUrlData();
        console.log('Última URL cargada:', data);
    } catch (e) {
        console.error('Error cargando última URL:', e);
        const urlEl = document.getElementById('ks-ultima-url');
        if (urlEl) urlEl.textContent = 'Error al cargar';
    }
}

async function ksCargarProveedores() {
    try {
        const selectEl = document.getElementById('ks-links-proveedor');
        const selectManage = document.getElementById('ks-manage-prov-select');

        const response = await fetch(`${BACKEND_URL}/links/proveedores`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);

        const data = await response.json();
        const proveedores = data.proveedores || [];

        // Limpiar y llenar el select
        if (selectEl) selectEl.innerHTML = '<option value="">Selecciona un proveedor...</option>';
        if (selectManage) selectManage.innerHTML = '<option value="">Selecciona un proveedor...</option>';

        proveedores.forEach(p => {
            const opt1 = document.createElement('option');
            const opt2 = document.createElement('option');
            let dominio = p;
            let nombre = p;
            let logo = '';

            if (typeof p === 'object' && p !== null) {
                dominio = p.dominio;
                nombre = p.nombre || p.dominio;
                logo = p.logo_url || '';
            }

            opt1.value = dominio;
            opt1.textContent = nombre;
            opt1.dataset.logo = logo;
            opt1.dataset.nombre = nombre;

            opt2.value = dominio;
            opt2.textContent = nombre;
            opt2.dataset.logo = logo;
            opt2.dataset.nombre = nombre;

            if (selectEl) selectEl.appendChild(opt1);
            if (selectManage) selectManage.appendChild(opt2);
        });

        console.log('Proveedores cargados:', proveedores);        
        // Cargar también la última URL
        ksCargarUltimaUrl();
    } catch (e) {
        console.error('Error cargando proveedores:', e);
        showExecutionStatus(`Error cargando proveedores: ${e.message}`, 'error');
    }
}

function ksOnManageProveedorSelect(selectEl) {
    const panel = document.getElementById('ks-manage-prov-panel');
    const msgLabel = document.getElementById('ks-manage-prov-msg');
    if (msgLabel) msgLabel.textContent = '';
    
    if (selectEl.value) {
        if (panel) panel.style.display = 'block';
        const selectedOpt = selectEl.options[selectEl.selectedIndex];
        const nomInput = document.getElementById('ks-manage-prov-nombre');
        const logoInput = document.getElementById('ks-manage-prov-logo');
        if (nomInput && selectedOpt) nomInput.value = selectedOpt.dataset.nombre || selectEl.value;
        if (logoInput) logoInput.value = ''; // Reset file input
    } else {
        if (panel) panel.style.display = 'none';
    }
}

function ksReadFileAsBase64(fileInputId) {
    return new Promise((resolve) => {
        const input = document.getElementById(fileInputId);
        if (!input || !input.files || input.files.length === 0) {
            resolve('');
            return;
        }
        const file = input.files[0];
        
        // Límite conservador (1MB) para no saturar JSON.
        if (file.size > 1000000) {
            alert("La imagen es demasiado grande. Sube una imagen de menos de 1MB.");
            resolve('');
            return;
        }
        
        const reader = new FileReader();
        reader.onload = (e) => resolve(e.target.result);
        reader.onerror = () => resolve('');
        reader.readAsDataURL(file);
    });
}

async function ksGuardarEdicionProveedor() {
    const selectEl = document.getElementById('ks-manage-prov-select');
    if (!selectEl || !selectEl.value) return;
    
    const domain = selectEl.value;
    const nombre = document.getElementById('ks-manage-prov-nombre')?.value || '';
    
    const msgLabel = document.getElementById('ks-manage-prov-msg');
    const btnGuardar = event?.currentTarget;
    
    if (btnGuardar) btnGuardar.disabled = true;
    if (msgLabel) { msgLabel.style.color = '#333'; msgLabel.textContent = 'Guardando...'; }

    try {
        let logo_url = await ksReadFileAsBase64('ks-manage-prov-logo');
        if (!logo_url) {
            // Si no subió una imagen nueva, usar la que ya tenía para no machacarla
            const selectedOpt = selectEl.options[selectEl.selectedIndex];
            logo_url = selectedOpt?.dataset.logo || '';
        }
        
        const payload = { dominio: domain, nombre: nombre, logo_url: logo_url };
        
        const authFetch = window.KS_AUTH?.authFetch || fetch;
        const dcRes = await authFetch(`${BACKEND_URL}/admin/proveedores/editar`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        });
        
        if (dcRes.ok) {
            if (msgLabel) { msgLabel.style.color = 'green'; msgLabel.textContent = 'Guardado correctamente.'; }
            
            // Actualizar option Manage
            const selectedOpt = selectEl.options[selectEl.selectedIndex];
            if (selectedOpt) {
                selectedOpt.dataset.nombre = nombre;
                selectedOpt.dataset.logo = logo_url;
                selectedOpt.textContent = nombre || domain;
            }

            // Actualizar option Links
            const linksSelect = document.getElementById('ks-links-proveedor');
            if (linksSelect) {
                const linkOpt = linksSelect.querySelector(`option[value="${domain}"]`);
                if (linkOpt) {
                    linkOpt.dataset.nombre = nombre;
                    linkOpt.dataset.logo = logo_url;
                    linkOpt.textContent = nombre || domain;
                }
            }
            
            setTimeout(() => {
                if (msgLabel) msgLabel.textContent = '';
            }, 1500);
        } else {
            const errData = await dcRes.text().catch(() => '');
            throw new Error(`HTTP ${dcRes.status} - ${errData}`);
        }
    } catch (err) {
        console.error('Error guardando edición de proveedor:', err);
        if (msgLabel) { msgLabel.style.color = 'red'; msgLabel.textContent = `Error: ${err.message}`; }
    } finally {
        if (btnGuardar) btnGuardar.disabled = false;
    }
}

async function ksPreviewLinks() {
    try {
        const proveedor = document.getElementById('ks-links-proveedor')?.value || '';
        const baseUrl = document.getElementById('ks-links-url')?.value || '';
        const paginas = parseInt(document.getElementById('ks-links-paginas')?.value || '5') || 5;

        if (!proveedor) {
            showExecutionStatus('Selecciona un proveedor', 'error');
            return;
        }
        if (!baseUrl) {
            showExecutionStatus('Ingresa la URL base', 'error');
            return;
        }
        if (paginas < 1) {
            showExecutionStatus('Número de páginas debe ser ≥ 1', 'error');
            return;
        }

        const statusMsg = document.getElementById('ks-links-status-message');
        if (statusMsg) statusMsg.textContent = '⏳ Generando preview...';

        const params = new URLSearchParams({
            base_url: baseUrl,
            proveedor: proveedor,
            total_paginas: String(paginas)
        });

        const response = await fetch(`${BACKEND_URL}/links/preview?${params}`, {
            method: 'POST'
        });

        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.error || `HTTP ${response.status}`);
        }

        const data = await response.json();
        const urls = data.urls || [];

        // Mostrar preview
        const previewDiv = document.getElementById('ks-links-preview');
        const previewList = document.getElementById('ks-links-preview-list');
        const previewCount = document.getElementById('ks-links-preview-count');

        if (previewList) {
            previewList.innerHTML = urls.map((url, idx) => 
                `<div style="padding: 5px; margin: 3px 0; background: white; border-left: 3px solid #4CAF50; font-size: 12px;">
                    <strong>${idx + 1}.</strong> <a href="${url}" target="_blank" rel="noopener" style="color: #0066cc; text-decoration: none;">${url}</a>
                </div>`
            ).join('');
        }

        if (previewCount) {
            previewCount.textContent = `📋 ${urls.length} URLs generadas`;
        }

        if (previewDiv) previewDiv.style.display = 'block';

        if (statusMsg) statusMsg.textContent = 'Preview listo. Revisa las URLs arriba.';

    } catch (e) {
        console.error('Error en preview:', e);
        if (document.getElementById('ks-links-status-message')) {
            document.getElementById('ks-links-status-message').textContent = `Error: ${e.message}`;
        }
        showExecutionStatus(`Error en preview: ${e.message}`, 'error');
    }
}

function ksHidePreview() {
    const previewDiv = document.getElementById('ks-links-preview');
    if (previewDiv) previewDiv.style.display = 'none';
}

async function ksCreateLinks() {
    try {
        const proveedor = document.getElementById('ks-links-proveedor')?.value || '';
        const baseUrl = document.getElementById('ks-links-url')?.value || '';
        const paginas = parseInt(document.getElementById('ks-links-paginas')?.value || '5') || 5;
        const descripcion = document.getElementById('ks-links-descripcion')?.value || 'Extrae todos los productos';

        const statusDiv = document.getElementById('ks-links-status');
        const statusMsg = document.getElementById('ks-links-status-message');

        if (statusMsg) statusMsg.textContent = '⏳ Creando y guardando URLs...';
        if (statusDiv) statusDiv.classList.remove('hidden');

        const params = new URLSearchParams({
            base_url: baseUrl,
            proveedor: proveedor,
            total_paginas: String(paginas),
            descripcion: descripcion
        });

        const response = await fetch(`${BACKEND_URL}/links/crear?${params}`, {
            method: 'POST'
        });

        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.error || `HTTP ${response.status}`);
        }

        const data = await response.json();

        if (statusMsg) {
            statusMsg.innerHTML = `✅ <strong>${data.cantidad} URLs creadas y guardadas correctamente</strong>`;
        }

        showExecutionStatus(`Se añadieron ${data.cantidad} URLs del proveedor ${proveedor}`, 'success');

        // Actualizar última URL mostrada y refrescar el contador del monitor.
        await ksCargarUltimaUrl();
        await updateMetrics();

        // Limpiar formulario
        setTimeout(() => {
            document.getElementById('ks-links-url').value = '';
            document.getElementById('ks-links-paginas').value = '5';
            document.getElementById('ks-links-descripcion').value = 'Extrae todos los productos';
            ksHidePreview();
        }, 1500);

    } catch (e) {
        console.error('Error creando links:', e);
        const statusMsg = document.getElementById('ks-links-status-message');
        if (statusMsg) {
            statusMsg.innerHTML = `Error: ${e.message}`;
        }
        showExecutionStatus(`Error creando links: ${e.message}`, 'error');
    }
}

async function ksDeleteLastLinks() {
    try {
        const countRaw = document.getElementById('ks-links-delete-count')?.value || '1';
        const cantidad = Math.max(1, Math.min(10000, parseInt(countRaw, 10) || 1));

        const ok = confirm(`¿Seguro que quieres eliminar las últimas ${cantidad} URL(s) añadidas?\n\nEsto borra líneas del final del urls.csv.`);
        if (!ok) return;

        const statusDiv = document.getElementById('ks-links-status');
        const statusMsg = document.getElementById('ks-links-status-message');
        if (statusMsg) statusMsg.textContent = '⏳ Eliminando URLs...';
        if (statusDiv) statusDiv.classList.remove('hidden');

        const params = new URLSearchParams({ cantidad: String(cantidad) });

        // Fallbacks por si el backend expone la ruta con underscore o sin actualizar.
        const tryUrls = [
            `${BACKEND_URL}/links/eliminar-ultimas?${params}`,
            `${BACKEND_URL}/links/eliminar_ultimas?${params}`,
        ];

        let data = null;
        let lastStatus = null;
        for (const u of tryUrls) {
            const response = await fetch(u, { method: 'POST' });
            lastStatus = response.status;
            if (response.ok) {
                data = await response.json();
                break;
            }
            // Si no es 404, probablemente es un error real -> no seguir probando.
            if (response.status !== 404) {
                const err = await response.json().catch(() => ({}));
                throw new Error(err.error || `HTTP ${response.status}`);
            }
        }

        if (!data) {
            throw new Error(`HTTP ${lastStatus} (el backend no tiene el endpoint; reinicia/actualiza el backend)`);
        }

        if (statusMsg) {
            statusMsg.innerHTML = `✅ <strong>${data.removed || 0} URLs eliminadas</strong> (total ahora: ${data.total_urls ?? '-'})`;
        }

        // Refrescar contador/última URL
        ksSetTotalUrlsSistema(data?.total_urls);
        await ksCargarUltimaUrl();
        await updateMetrics();

        showExecutionStatus(`Eliminadas ${data.removed || 0} URLs`, 'success');
    } catch (e) {
        console.error('Error eliminando últimas URLs:', e);
        const statusDiv = document.getElementById('ks-links-status');
        const statusMsg = document.getElementById('ks-links-status-message');
        if (statusDiv) statusDiv.classList.remove('hidden');
        if (statusMsg) statusMsg.innerHTML = `Error: ${e.message}`;
        showExecutionStatus(`Error eliminando URLs: ${e.message}`, 'error');
    }
}

async function ksLoadLastUrls(limit = 100) {
    try {
        const listEl = document.getElementById('ks-links-last-list');
        const countEl = document.getElementById('ks-links-last-count');
        if (!listEl) return;

        listEl.innerHTML = '⏳ Cargando últimas URLs...';
        if (countEl) countEl.textContent = '';

        const params = new URLSearchParams({ limite: String(Math.max(1, Math.min(500, Number(limit) || 100))) });
        const response = await fetch(`${BACKEND_URL}/links/ultimas?${params}`);
        if (!response.ok) {
            const err = await response.json().catch(() => ({}));
            throw new Error(err.error || `HTTP ${response.status}`);
        }
        const data = await response.json();
        const items = (data.ultimas || []);

        if (countEl) {
            countEl.textContent = `Mostrando ${items.length} de ${data.total_urls ?? 0}`;
        }

        if (!items.length) {
            listEl.innerHTML = '<div style="color:#666; padding:6px;">No hay URLs para mostrar.</div>';
            return;
        }

        listEl.innerHTML = items.map((it) => {
            const idx = Number(it.index);
            const url = String(it.url || '');
            const desc = String(it.descripcion || '');
            const safeUrl = url.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            const safeDesc = desc.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            return `
                <label style="display:flex; gap:8px; align-items:flex-start; padding:6px; border-bottom:1px solid #eee;">
                    <input class="ks-last-url-checkbox" type="checkbox" data-index="${idx}">
                    <div style="flex:1;">
                        <div style="font-family: monospace; font-size: 12px; word-break: break-all; color:#0d47a1;">${safeUrl}</div>
                        ${safeDesc ? `<div style="font-size: 11px; color:#666;">${safeDesc}</div>` : ''}
                        <div style="font-size: 10px; color:#999;">#${idx}</div>
                    </div>
                </label>
            `;
        }).join('');
    } catch (e) {
        console.error('Error cargando últimas URLs:', e);
        const listEl = document.getElementById('ks-links-last-list');
        if (listEl) listEl.innerHTML = `<div style="color:#b71c1c; padding:6px;">Error: ${e.message}</div>`;
    }
}

// ============================================
// INCIDENCIAS (URLs auto-eliminadas)
// ============================================

async function ksLoadIncidenciasUrls(limit = 100) {
    try {
        const listEl = document.getElementById('ks-incidencias-list');
        const countEl = document.getElementById('ks-incidencias-count');
        if (!listEl) return;

        listEl.innerHTML = '⏳ Cargando incidencias...';
        if (countEl) countEl.textContent = '';

        const params = new URLSearchParams({ limite: String(Math.max(1, Math.min(2000, Number(limit) || 100))) });
        const response = await fetch(`${BACKEND_URL}/incidencias/urls?${params}`);
        if (!response.ok) {
            const err = await response.json().catch(() => ({}));
            throw new Error(err.error || `HTTP ${response.status}`);
        }

        const data = await response.json();
        const items = (data.items || []);
        const total = (typeof data.total === 'number' ? data.total : items.length);

        if (countEl) {
            countEl.textContent = `Mostrando ${items.length} (total: ${total})`;
        }

        if (!items.length) {
            listEl.innerHTML = '<div style="color:#666; padding:6px;">No hay incidencias registradas.</div>';
            return;
        }

        // Guardar última incidencia vista para notificación simple
        try {
            const last = items[items.length - 1];
            if (last && last.ts) {
                localStorage.setItem('ks_last_incidence_ts', String(last.ts));
            }
        } catch {}

        listEl.innerHTML = items.slice().reverse().map((it) => {
            const ts = String(it.ts || '');
            const url = String(it.url || '');
            const motivo = String(it.motivo || '');
            const removed = Number(it.removed || 0);
            const scraperId = String(it.scraper_id || '');
            const fuente = String(it.fuente || '');

            const safeUrl = url.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            const safeMotivo = motivo.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

            return `
                <div style="padding:8px; border-bottom:1px solid #f3b3b3;">
                    <div style="display:flex; justify-content:space-between; gap:10px; flex-wrap:wrap;">
                        <div style="font-size:11px; color:#6d1b1b;">${ts}</div>
                        <div style="font-size:11px; color:#6d1b1b;">${scraperId ? ('scraper: ' + scraperId) : ''}${fuente ? (' · ' + fuente) : ''}</div>
                    </div>
                    <div style="font-family: monospace; font-size: 12px; word-break: break-all; color:#0d47a1; margin-top:4px;">${safeUrl}</div>
                    <div style="font-size: 11px; color:#333; margin-top:4px;"><strong>Motivo:</strong> ${safeMotivo || '-'}</div>
                    <div style="font-size: 10px; color:#777; margin-top:2px;">Eliminaciones en CSV: ${removed}</div>
                </div>
            `;
        }).join('');

    } catch (e) {
        console.error('Error cargando incidencias:', e);
        const listEl = document.getElementById('ks-incidencias-list');
        if (listEl) listEl.innerHTML = `<div style="color:#b71c1c; padding:6px;">Error: ${e.message}</div>`;
    }
}

async function ksDedupUrls() {
    try {
        const keep = document.getElementById('ks-dedup-keep')?.value || 'first';
        const ok = confirm(
            `¿Eliminar URLs duplicadas del urls.csv?\n\n` +
            `- Se conservará: ${keep === 'last' ? 'la ÚLTIMA' : 'la PRIMERA'} aparición\n` +
            `- Se creará un backup automático\n` +
            `- Se registrará una incidencia por cada URL duplicada eliminada`
        );
        if (!ok) return;

        const statusDiv = document.getElementById('ks-links-status');
        const statusMsg = document.getElementById('ks-links-status-message');
        if (statusDiv) statusDiv.classList.remove('hidden');
        if (statusMsg) statusMsg.textContent = '⏳ Deduplicando URLs...';

        const params = new URLSearchParams({ keep, apply: 'true', log_incidencias: 'true' });
        const response = await fetch(`${BACKEND_URL}/links/deduplicar?${params}`, { method: 'POST' });

        if (!response.ok) {
            const err = await response.json().catch(() => ({}));
            throw new Error(err.error || `HTTP ${response.status}`);
        }

        const data = await response.json();
        if (!data.exito) {
            throw new Error(data.error || 'Error desconocido');
        }

        const removedRows = Number(data.removed_rows || 0);
        const duplicatedUrls = Number(data.duplicated_urls || 0);
        const backupPath = data.backup_path ? String(data.backup_path) : '';

        if (statusMsg) {
            statusMsg.innerHTML = `✅ <strong>Deduplicación completada</strong> — eliminadas ${removedRows} fila(s) duplicada(s) (${duplicatedUrls} URL(s) distintas).` +
                (backupPath ? `<br><small>Backup: ${backupPath}</small>` : '');
        }

        showExecutionStatus(`Deduplicadas: ${removedRows} filas`, 'success');

        // Refrescar widgets
        await ksCargarUltimaUrl();
        await ksLoadIncidenciasUrls(100);
        await updateMetrics();
    } catch (e) {
        console.error('Error deduplicando URLs:', e);
        const statusDiv = document.getElementById('ks-links-status');
        const statusMsg = document.getElementById('ks-links-status-message');
        if (statusDiv) statusDiv.classList.remove('hidden');
        if (statusMsg) statusMsg.innerHTML = `Error: ${e.message}`;
        showExecutionStatus(`Error deduplicando: ${e.message}`, 'error');
    }
}

function ksSelectAllLastUrls(checked) {
    const boxes = document.querySelectorAll('.ks-last-url-checkbox');
    boxes.forEach(b => { b.checked = !!checked; });
}

async function ksDeleteSelectedUrls() {
    try {
        const boxes = Array.from(document.querySelectorAll('.ks-last-url-checkbox'));
        const selected = boxes.filter(b => b.checked).map(b => Number(b.getAttribute('data-index'))).filter(n => Number.isFinite(n));
        if (!selected.length) {
            showExecutionStatus('Selecciona al menos 1 URL para eliminar', 'info');
            return;
        }

        const ok = confirm(`¿Eliminar ${selected.length} URL(s) seleccionada(s)?\n\nSe borran por posición exacta en el urls.csv.`);
        if (!ok) return;

        const response = await fetch(`${BACKEND_URL}/links/eliminar-por-indices`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ indices: selected })
        });

        if (!response.ok) {
            const err = await response.json().catch(() => ({}));
            throw new Error(err.error || `HTTP ${response.status}`);
        }

        const data = await response.json();
        showExecutionStatus(`Eliminadas ${data.removed || 0} URLs`, 'success');

        // Refrescar lista + contadores
        await ksLoadLastUrls(100);
        ksSetTotalUrlsSistema(data?.total_urls);
        await ksCargarUltimaUrl();
        await updateMetrics();
    } catch (e) {
        console.error('Error eliminando seleccionadas:', e);
        showExecutionStatus(`Error eliminando: ${e.message}`, 'error');
    }
}

// Función para cambiar entre tabs de links
function ksShowTab(tab) {
    console.log('[ksShowTab] Iniciando con tab:', tab);
    try {
        // Obtener elementos con validación
        const usarProveedorContent = document.getElementById('ks-tab-usar-proveedor-content');
        const crearProveedorContent = document.getElementById('ks-tab-crear-proveedor-content');
        const descubrirProveedorContent = document.getElementById('ks-tab-descubrir-proveedor-content');
        const usarProveedorBtn = document.getElementById('ks-tab-usar-proveedor');
        const crearProveedorBtn = document.getElementById('ks-tab-crear-proveedor');
        const descubrirProveedorBtn = document.getElementById('ks-tab-descubrir-proveedor');
        
        console.log('[ksShowTab] Elementos encontrados:', {
            usarContent: !!usarProveedorContent,
            crearContent: !!crearProveedorContent,
            descubrirContent: !!descubrirProveedorContent,
            usarBtn: !!usarProveedorBtn,
            crearBtn: !!crearProveedorBtn,
            descubrirBtn: !!descubrirProveedorBtn
        });
        
        // Validar que existan los elementos
        if (!usarProveedorContent || !crearProveedorContent || !descubrirProveedorContent || !usarProveedorBtn || !crearProveedorBtn || !descubrirProveedorBtn) {
            console.error('[ksShowTab] No se encontraron todos los elementos necesarios');
            return;
        }
        
        // Ocultar todos los tabs
        usarProveedorContent.style.display = 'none';
        crearProveedorContent.style.display = 'none';
        descubrirProveedorContent.style.display = 'none';
        usarProveedorBtn.classList.remove('prov-tab--active');
        crearProveedorBtn.classList.remove('prov-tab--active');
        descubrirProveedorBtn.classList.remove('prov-tab--active');
        
        // Mostrar el tab seleccionado
        if (tab === 'usar-proveedor') {
            console.log('[ksShowTab] Mostrando tab: usar-proveedor');
            usarProveedorContent.style.display = 'block';
            usarProveedorBtn.classList.add('prov-tab--active');
        } else if (tab === 'crear-proveedor') {
            console.log('[ksShowTab] Mostrando tab: crear-proveedor');
            crearProveedorContent.style.display = 'block';
            crearProveedorBtn.classList.add('prov-tab--active');
        } else if (tab === 'descubrir-proveedor') {
            console.log('[ksShowTab] Mostrando tab: descubrir-proveedor');
            descubrirProveedorContent.style.display = 'block';
            descubrirProveedorBtn.classList.add('prov-tab--active');
        }
        
        console.log('[ksShowTab] Completado exitosamente');
    } catch (error) {
        console.error('[ksShowTab] Error:', error);
    }
}

// Función para crear un nuevo proveedor
async function ksCrearNuevoProveedor() {
    try {
        const dominio = document.getElementById('ks-crear-proveedor-dominio')?.value || '';
        const nombre = document.getElementById('ks-crear-proveedor-nombre')?.value || '';
        const logo_url = await ksReadFileAsBase64('ks-crear-proveedor-logo');
        const tipoPaginador = document.getElementById('ks-crear-proveedor-paginador')?.value || 'offset';
        const formatoPaginador = document.getElementById('ks-crear-proveedor-formato')?.value || '';
        const incremento = parseInt(document.getElementById('ks-crear-proveedor-incremento')?.value || '20') || 20;

        // Selectores personalizados
        const selPrecio = document.getElementById('ks-crear-proveedor-sel-precio')?.value || '';
        const selPrecioFicha = document.getElementById('ks-crear-proveedor-sel-precio-ficha')?.value || '';
        const selNombre = document.getElementById('ks-crear-proveedor-sel-nombre')?.value || '';
        const selImagen = document.getElementById('ks-crear-proveedor-sel-imagen')?.value || '';
        const selApartados = document.getElementById('ks-crear-proveedor-apartados')?.value || '';

        // Campos opcionales de configuración de dominio
        const scrapeScript = (document.getElementById('ks-crear-proveedor-scrape-script')?.value || '').trim();
        const normalizeJson = (document.getElementById('ks-crear-proveedor-normalize-json')?.value || '{}').trim() || '{}';

        const statusDiv = document.getElementById('ks-crear-proveedor-status');
        const statusMsg = document.getElementById('ks-crear-proveedor-status-message');

        if (!dominio) {
            if (statusMsg) statusMsg.textContent = 'Ingresa un dominio';
            if (statusDiv) statusDiv.classList.remove('hidden');
            return;
        }
        if (!formatoPaginador) {
            if (statusMsg) statusMsg.textContent = 'Ingresa el formato del paginador';
            if (statusDiv) statusDiv.classList.remove('hidden');
            return;
        }

        // Validar normalize_json si no está vacío
        if (normalizeJson && normalizeJson !== '{}') {
            try { JSON.parse(normalizeJson); } catch (e) {
                if (statusMsg) statusMsg.textContent = `normalize_json inválido: ${e.message}`;
                if (statusDiv) statusDiv.classList.remove('hidden');
                return;
            }
        }

        if (statusMsg) statusMsg.textContent = '⏳ Creando proveedor...';
        if (statusDiv) statusDiv.classList.remove('hidden');

        const params = new URLSearchParams({
            dominio: dominio,
            nombre: nombre,
            logo_url: logo_url,
            tipo_paginador: tipoPaginador,
            formato_paginador: formatoPaginador,
            incremento: String(incremento),
            inicio_en: '2'
        });
        if (selPrecio) params.set('sel_precio', selPrecio);
        if (selPrecioFicha) params.set('sel_precio_ficha', selPrecioFicha);
        if (selNombre) params.set('sel_nombre', selNombre);
        if (selImagen) params.set('sel_imagen', selImagen);
        if (selApartados) params.set('sel_apartados', selApartados);

        const response = await fetch(`${BACKEND_URL}/links/crear-proveedor?${params}`, {
            method: 'POST'
        });

        if (!response.ok) {
            const error = await response.json();
            throw new Error(error.error || `HTTP ${response.status}`);
        }

        const data = await response.json();

        // Si hay script o normalización, crear también la entrada en domain-configs
        const hasDomainConfig = scrapeScript || (normalizeJson && normalizeJson !== '{}');
        if (hasDomainConfig) {
            try {
                if (statusMsg) statusMsg.textContent = '⏳ Guardando configuración de dominio...';
                const api = window.KS_AUTH;
                const dcPayload = JSON.stringify({
                    domain: dominio,
                    scrape_script: scrapeScript,
                    normalize_json: normalizeJson,
                    scrape_script_version: 0,
                });
                const dcRes = api && typeof api.authFetch === 'function'
                    ? await api.authFetch(`${BACKEND_URL}/admin/domain-configs`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: dcPayload,
                    })
                    : await fetch(`${BACKEND_URL}/admin/domain-configs`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: dcPayload,
                        credentials: 'same-origin',
                    });
                if (!dcRes.ok) {
                    const dcErr = await dcRes.text().catch(() => '');
                    console.warn('domain-config no guardado:', dcErr);
                    if (statusMsg) statusMsg.innerHTML =
                        `✅ <strong>Proveedor '${data.proveedor}' creado</strong><br>` +
                        `<small style="color:#f7768e;">Configuración de dominio no guardada (${dcRes.status}). ¿Tienes permisos de admin?</small>`;
                } else {
                    if (statusMsg) statusMsg.innerHTML =
                        `✅ <strong>Proveedor '${data.proveedor}' creado correctamente</strong><br>` +
                        `<small>Script y normalización guardados en configuración de dominio.</small>`;
                }
            } catch (dcErr) {
                console.warn('Error guardando domain-config:', dcErr);
                if (statusMsg) statusMsg.innerHTML =
                    `✅ <strong>Proveedor '${data.proveedor}' creado</strong><br>` +
                    `<small style="color:#f7768e;">Configuración de dominio no guardada: ${dcErr.message}</small>`;
            }
        } else {
            if (statusMsg) {
                statusMsg.innerHTML = `✅ <strong>Proveedor '${data.proveedor}' creado correctamente</strong><br><small>Ya está disponible en la lista de proveedores.</small>`;
            }
        }

        showExecutionStatus(`Proveedor ${dominio} creado`, 'success');

        // Limpiar formulario
        setTimeout(() => {
            document.getElementById('ks-crear-proveedor-dominio').value = '';
            document.getElementById('ks-crear-proveedor-formato').value = '';
            document.getElementById('ks-crear-proveedor-incremento').value = '20';
            document.getElementById('ks-crear-proveedor-sel-precio').value = '';
            document.getElementById('ks-crear-proveedor-sel-precio-ficha').value = '';
            document.getElementById('ks-crear-proveedor-sel-nombre').value = '';
            document.getElementById('ks-crear-proveedor-sel-imagen').value = '';
            document.getElementById('ks-crear-proveedor-apartados').value = '';
            const scrEl = document.getElementById('ks-crear-proveedor-scrape-script');
            if (scrEl) scrEl.value = '';
            const nrmEl = document.getElementById('ks-crear-proveedor-normalize-json');
            if (nrmEl) nrmEl.value = '{}';
            
            // Recargar proveedores en el dropdown
            ksCargarProveedores();
            
            // Volver al tab de usar proveedor
            ksShowTab('usar-proveedor');
        }, 2000);

    } catch (e) {
        console.error('Error creando proveedor:', e);
        const statusMsg = document.getElementById('ks-crear-proveedor-status-message');
        if (statusMsg) {
            statusMsg.innerHTML = `Error: ${e.message}`;
        }
        showExecutionStatus(`Error creando proveedor: ${e.message}`, 'error');
    }
}

// ── Plantillas para el formulario "Crear Nuevo Proveedor" ─────────────────
const _KS_PROV_TEMPLATES = {
    carrefour: JSON.stringify({
        selectores: {
            nombre: '.product-card__title',
            precio: ['.prices__price', '.prices__price--strikethrough'],
            imagen: '.media__image',
            url: '.product-card__title-link',
        },
        scroll: true,
        click_mas: "span[aria-label='Página siguiente']",
        apartados: ['.product-card'],
        paginador: { tipo: 'offset', incremento: 24, formato: 'offset={OFFSET}' },
    }, null, 2),
    generico: JSON.stringify({
        selectores: {
            nombre: '.product-title, .product-name, h2',
            precio: '.product-price, .price, .current-price',
            imagen: 'img.product-image, img:first-of-type',
            url: 'a.product, a.product-link',
        },
        scroll: true,
        click_mas: null,
        apartados: ['.product, .product-item, .product-card'],
        paginador: { tipo: 'query_param', formato: 'page={NUM}', inicio_en: 2, incremento: 1 },
    }, null, 2),
    normalize: JSON.stringify({
        nombre: [{ op: 'strip' }, { op: 'collapse_spaces' }],
        precio: [{ op: 'remove_chars', chars: ' \u00a0\u20ac' }, { op: 'take_first_price' }],
        descripcion: [{ op: 'strip' }, { op: 'truncate', length: 300 }],
    }, null, 2),
    python: `# requirements: scrapling, requests, beautifulsoup4
# Plantilla multi-fase: Scrapling (fase 0) → requests+BS4 (fase 1) → Playwright (fase 2)
import sys, json
from urllib.parse import urljoin, urlparse

def main():
    if len(sys.argv) < 2:
        print(json.dumps([]))
        return
    url = sys.argv[1]
    productos = []

    # ── FASE 0: Scrapling StealthyFetcher (HTTP stealth, sin navegador, barato) ─
    try:
        from scrapling.fetchers import StealthyFetcher
        page = StealthyFetcher.fetch(url, timeout=25000)
        if page.status == 200:
            for cont in page.css(".product-card"):  # ← ajustar selector
                nombre_el = cont.css("h3, .title")
                precio_el = cont.css(".price, span[class*=price]")
                img_el    = cont.css("img")
                url_el    = cont.css("a[href]")
                nombre = nombre_el[0].text.strip() if nombre_el else ""
                precio = precio_el[0].text.strip() if precio_el else ""
                imagen = img_el[0].attrib.get("src","") if img_el else ""
                href   = url_el[0].attrib.get("href","") if url_el else ""
                if href and not href.startswith("http"):
                    href = urljoin(url, href)
                if nombre:
                    productos.append({"nombre": nombre, "precio": precio, "imagen": imagen, "url": href})
        if len([p for p in productos if all(p.get(k) for k in ("nombre","precio","imagen","url"))]) >= 3:
            print(json.dumps(productos))
            return
        productos = []
    except Exception:
        pass

    # ── FASE 1: requests + BeautifulSoup (HTTP puro, sin anti-bot) ────────────
    try:
        import requests
        from bs4 import BeautifulSoup
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        resp = requests.get(url, headers=headers, timeout=15)
        if resp.status_code == 200:
            soup = BeautifulSoup(resp.text, "html.parser")
            for item in soup.select(".product-card"):  # ← ajustar selector
                nombre = item.select_one(".title, h3").get_text(strip=True) if item.select_one(".title, h3") else ""
                precio = item.select_one(".price").get_text(strip=True) if item.select_one(".price") else ""
                img_tag = item.select_one("img")
                imagen = img_tag.get("src","") if img_tag else ""
                a_tag  = item.select_one("a[href]")
                href   = a_tag["href"] if a_tag else url
                if href and not href.startswith("http"):
                    href = urljoin(url, href)
                if nombre:
                    productos.append({"nombre": nombre, "precio": precio, "imagen": imagen, "url": href})
        if len([p for p in productos if all(p.get(k) for k in ("nombre","precio","imagen","url"))]) >= 3:
            print(json.dumps(productos))
            return
        productos = []
    except Exception:
        pass

    # ── FASE 2: Scrapling DynamicFetcher (Playwright vía Scrapling, SPA/React) ─
    try:
        from scrapling.fetchers import DynamicFetcher
        page = DynamicFetcher.fetch(url, timeout=35000)
        for cont in page.css(".product-card"):  # ← ajustar selector
            nombre_el = cont.css("h3, .title")
            precio_el = cont.css(".price, span[class*=price]")
            img_el    = cont.css("img")
            url_el    = cont.css("a[href]")
            nombre = nombre_el[0].text.strip() if nombre_el else ""
            precio = precio_el[0].text.strip() if precio_el else ""
            imagen = img_el[0].attrib.get("src","") if img_el else ""
            href   = url_el[0].attrib.get("href","") if url_el else ""
            if href and not href.startswith("http"):
                href = urljoin(url, href)
            if nombre:
                productos.append({"nombre": nombre, "precio": precio, "imagen": imagen, "url": href})
        if len([p for p in productos if all(p.get(k) for k in ("nombre","precio","imagen","url"))]) >= 3:
            print(json.dumps(productos))
            return
        productos = []
    except Exception:
        pass

    # ── FASE 3: Playwright directo (navegador completo, último recurso) ────────
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            ctx = browser.new_context(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
            page = ctx.new_page()
            page.goto(url, timeout=40000, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)
            for item in page.query_selector_all(".product-card"):  # ← ajustar selector
                try:
                    nombre = item.query_selector("h3, .title").inner_text().strip()
                    precio = item.query_selector(".price").inner_text().strip()
                    imagen = item.query_selector("img").get_attribute("src") or ""
                    href   = item.query_selector("a[href]").get_attribute("href") or url
                    if href and not href.startswith("http"):
                        href = urljoin(url, href)
                    if nombre:
                        productos.append({"nombre": nombre, "precio": precio, "imagen": imagen, "url": href})
                except Exception:
                    continue
            browser.close()
    except Exception:
        pass

    print(json.dumps(productos))

if __name__ == "__main__":
    main()
`
};

function ksProvTplInsert(textareaId, tplKey) {
    const ta = document.getElementById(textareaId);
    if (!ta) return;
    const content = _KS_PROV_TEMPLATES[tplKey] || '';
    if (ta.value.trim() && ta.value.trim() !== '{}') {
        if (!window.confirm('El campo ya tiene contenido. ¿Sobreescribir con la plantilla?')) return;
    }
    ta.value = content;
}

// Función para testear scripts de python on the fly
async function ksTestScrapeScript() {
    const urlInput = document.getElementById('ks-discover-test-url');
    const scriptInput = document.getElementById('ks-discover-scrape-script');
    const normInput = document.getElementById('ks-discover-normalize-json');
    const outputEl = document.getElementById('ks-discover-test-output');
    
    if (!urlInput || !scriptInput || !normInput || !outputEl) return;
    
    const url = urlInput.value.trim();
    const script = scriptInput.value.trim();
    const norm = normInput.value.trim() || '{}';
    
    if (!url || !script) {
        alert("Falta introducir URL y/o el script Python.");
        return;
    }
    
    outputEl.style.display = 'block';
    outputEl.style.color = '#a0a0a0';
    outputEl.textContent = '⏳ Ejecutando script de prueba en el backend...';
    
    try {
        const api = window.KS_AUTH;
        if (!api || typeof api.authFetch !== 'function') throw new Error("API Auth no disponible");
        
        const payload = {
            url: url,
            scrape_script: script,
            normalize_json: norm
        };
        
        const res = await api.authFetch(`${BACKEND_URL}/admin/test-scrape-script`, {
            method: 'POST',
            body: JSON.stringify(payload)
        });
        
        if (!res.ok) {
            let errorMsg = `Error HTTP ${res.status}`;
            try {
                const errData = await res.json();
                if (errData.detail) errorMsg = errData.detail;
            } catch (e) {}
            throw new Error(errorMsg);
        }
        
        const data = await res.json();
        outputEl.style.color = '#00ff00';
        outputEl.textContent = `Prueba exitosa!\nExtraidos: ${data.raw_count}\nNormalizados: ${data.normalized_count}\n\n` + JSON.stringify(data.products, null, 2);
        
    } catch (e) {
        outputEl.style.color = '#ff4444';
        outputEl.textContent = `Falló la prueba:\n${e.message}`;
    }
}


// ============================================
// IMPORTAR DESCUBRIMIENTO (APP ESCRITORIO)
// ============================================

let _ksDiscoverImportData = null;

function ksPreviewImportFile(input) {
    const preview = document.getElementById('ks-discover-import-preview');
    const body = document.getElementById('ks-discover-import-preview-body');
    const btn = document.getElementById('ks-discover-import-btn');
    _ksDiscoverImportData = null;

    if (!input.files || !input.files[0]) {
        if (preview) preview.style.display = 'none';
        if (btn) btn.disabled = true;
        return;
    }

    const reader = new FileReader();
    reader.onload = function(e) {
        try {
            const data = JSON.parse(e.target.result);
            if (!data.providers || !Array.isArray(data.providers) || data.providers.length === 0) {
                throw new Error('El archivo no contiene proveedores válidos');
            }
            _ksDiscoverImportData = data;

            let html = `<strong>Proveedores:</strong> ${data.providers.length}<br>`;
            let totalUrls = 0;
            data.providers.forEach(p => {
                const n = (p.urls || []).length;
                totalUrls += n;
                html += `&bull; <strong>${p.name || '?'}</strong> – ${n} URLs<br>`;
            });
            html += `<br><strong>Total URLs:</strong> ${totalUrls}`;
            if (data.exported_at) html += `<br><strong>Exportado:</strong> ${data.exported_at}`;

            if (body) body.innerHTML = html;
            if (preview) preview.style.display = 'block';
            if (btn) btn.disabled = false;
            
            // Mostrar campos metadata y sugerir el nombre del primer proveedor
            const metaDiv = document.getElementById('ks-discover-metadata');
            if (metaDiv) metaDiv.style.display = 'block';
            const nomInput = document.getElementById('ks-discover-nombre');
            if (nomInput && data.providers.length === 1 && data.providers[0].name) {
                nomInput.value = data.providers[0].name;
            }
        } catch (err) {
            if (body) body.innerHTML = `<span style="color:red;">❌ ${err.message}</span>`;
            if (preview) preview.style.display = 'block';
            if (btn) btn.disabled = true;
            const metaDiv = document.getElementById('ks-discover-metadata');
            if (metaDiv) metaDiv.style.display = 'none';
        }
    };
    reader.readAsText(input.files[0]);
}

async function ksImportDiscovery() {
    if (!_ksDiscoverImportData) {
        showExecutionStatus('Selecciona primero un archivo JSON', 'error');
        return;
    }

    const authFetch = window.KS_AUTH?.authFetch || fetch;
    const statusDiv = document.getElementById('ks-discover-status');
    const statusText = document.getElementById('ks-discover-status-text');
    const statusTitle = document.getElementById('ks-discover-status-title');
    const progress = document.getElementById('ks-discover-progress');
    const btn = document.getElementById('ks-discover-import-btn');

    // Read optional metadata fields
    const importedName = (document.getElementById('ks-discover-nombre')?.value || '').trim();
    const importedLogo = await ksReadFileAsBase64('ks-discover-logo');

    // Read optional script/normalize fields
    const scrapeScript = (document.getElementById('ks-discover-scrape-script')?.value || '').trim();
    const normalizeJsonRaw = (document.getElementById('ks-discover-normalize-json')?.value || '').trim();

    // Validate normalize_json if provided
    let normalizeJson = '{}';
    if (normalizeJsonRaw && normalizeJsonRaw !== '{}') {
        try {
            JSON.parse(normalizeJsonRaw);
            normalizeJson = normalizeJsonRaw;
        } catch (e) {
            showExecutionStatus(`normalize_json inválido: ${e.message}`, 'error');
            return;
        }
    }
    const hasDomainConfig = scrapeScript.length > 0 || (normalizeJson !== '{}') || importedName || importedLogo;

    if (!confirm(`Se importarán ${_ksDiscoverImportData.providers.length} proveedores. Se hará backup antes de importar. ¿Continuar?`)) return;

    if (statusDiv) statusDiv.style.display = 'block';
    if (statusTitle) statusTitle.textContent = 'Importando...';
    if (statusText) statusText.textContent = 'Realizando backup previo...';
    if (progress) { progress.removeAttribute('value'); }
    if (btn) btn.disabled = true;

    try {
        // 1) Backup
        if (statusText) statusText.textContent = 'Realizando backup automático...';
        try {
            await authFetch(`${BACKEND_URL}/admin/backup/run`, { method: 'POST' });
        } catch (bkErr) {
            console.warn('Backup warning:', bkErr);
        }

        // 2) Import
        if (statusText) statusText.textContent = 'Enviando datos al backend...';
        if (progress) progress.value = hasDomainConfig ? 40 : 50;

        const res = await authFetch(`${BACKEND_URL}/links/importar-descubrimiento`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(_ksDiscoverImportData)
        });

        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.error || `HTTP ${res.status}`);
        }

        const result = await res.json();

        if (!result.exito) {
            throw new Error(result.error || 'Error desconocido');
        }

        // 3) Save domain-config for each imported provider (if provided)
        if (hasDomainConfig) {
            if (statusText) statusText.textContent = 'Guardando configuración y metadata de dominio...';
            const providers = _ksDiscoverImportData.providers || [];
            let dcOk = 0, dcFail = 0;
            for (const p of providers) {
                const domain = p.url || p.name || '';
                if (!domain) continue;
                try {
                    if (scrapeScript || (normalizeJson && normalizeJson !== '{}')) {
                        const payload = { domain, scrape_script: scrapeScript, normalize_json: normalizeJson };
                        const dcRes = await authFetch(`${BACKEND_URL}/admin/domain-configs`, {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify(payload)
                        });
                        if (!dcRes.ok) dcFail++;
                    }
                    
                    if (importedName || importedLogo) {
                        const metaPayload = { dominio: domain, nombre: importedName, logo_url: importedLogo };
                        const mRes = await authFetch(`${BACKEND_URL}/admin/proveedores/editar`, {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify(metaPayload)
                        });
                        if (mRes.ok) dcOk++; else dcFail++;
                    } else {
                        dcOk++;
                    }
                } catch (_) { dcFail++; }
            }
            if (progress) progress.value = 100;
            const dcMsg = dcFail > 0
                ? ` (config dominio: ${dcOk} OK, ${dcFail} con error)`
                : ` + config de ${dcOk} dominio(s)`;
            if (statusTitle) statusTitle.textContent = 'Importación completada';
            if (statusText) statusText.textContent = (result.mensaje || 'Importación exitosa') + dcMsg;
            showExecutionStatus(`✅ ${result.mensaje}${dcMsg}`, dcFail > 0 ? 'warning' : 'success');
        } else {
            if (progress) progress.value = 100;
            if (statusTitle) statusTitle.textContent = 'Importación completada';
            if (statusText) statusText.textContent = result.mensaje || 'Importación exitosa';
            showExecutionStatus(`✅ ${result.mensaje}`, 'success');
        }

        ksCargarProveedores();

        // Clear optional fields after success
        const ssEl = document.getElementById('ks-discover-scrape-script');
        const njEl = document.getElementById('ks-discover-normalize-json');
        if (ssEl) ssEl.value = '';
        if (njEl) njEl.value = '{}';

    } catch (e) {
        console.error('Error en ksImportDiscovery:', e);
        if (statusTitle) statusTitle.textContent = 'Error al importar';
        if (statusText) statusText.textContent = e.message;
        if (progress) progress.value = 100;
        showExecutionStatus(`Error al importar: ${e.message}`, 'error');
    } finally {
        if (btn) btn.disabled = false;
    }
}

// Cargar proveedores al inicializar
document.addEventListener('DOMContentLoaded', () => {
    setTimeout(ksCargarProveedores, 500);
    
    // Validar tabs después de cargar la página
    setTimeout(() => {
        if (document.getElementById('ks-advanced-settings')) {
            console.log('=== VALIDACIÓN AUTOMÁTICA DE TABS ===');
            const elementos = {
                btnUsar: document.getElementById('ks-tab-usar-proveedor'),
                btnCrear: document.getElementById('ks-tab-crear-proveedor'),
                contentUsar: document.getElementById('ks-tab-usar-proveedor-content'),
                contentCrear: document.getElementById('ks-tab-crear-proveedor-content')
            };
            
            console.log('Elementos encontrados:');
            Object.entries(elementos).forEach(([key, el]) => {
                console.log('  ' + key + ': ' + (el ? '✅' : '❌'));
            });
            
            console.log('Función ksShowTab:', typeof ksShowTab === 'function' ? 'Disponible' : 'NO DISPONIBLE');
            
            // Test automático de los tabs
            if (elementos.btnUsar && elementos.btnCrear && typeof ksShowTab === 'function') {
                console.log('\nEjecutando test automático...');
                try {
                    ksShowTab('crear-proveedor');
                    setTimeout(() => ksShowTab('usar-proveedor'), 200);
                    console.log('Test completado sin errores');
                } catch(e) {
                    console.error('Error en test automático:', e);
                }
            }
        }
    }, 1000);

    // Incidencias: precarga y notificación simple (solo en ajustes)
    setTimeout(async () => {
        try {
            if (!document.getElementById('ks-advanced-settings')) return;

            const prevTs = localStorage.getItem('ks_last_incidence_ts') || '';
            const response = await fetch(`${BACKEND_URL}/incidencias/urls?limite=1`);
            if (response.ok) {
                const data = await response.json();
                const items = data.items || [];
                const last = (items && items.length ? items[0] : null);
                const lastTs = last && last.ts ? String(last.ts) : '';
                if (lastTs && lastTs !== prevTs) {
                    showExecutionStatus('Hay nuevas incidencias de URLs eliminadas. Revisa el panel de Incidencias.', 'warning');
                }
            }
        } catch {
            // silencioso
        }

        // Carga inicial (si existe el bloque en settings)
        ksLoadIncidenciasUrls(100);
    }, 800);
});    
    // Validar tabs despu�s de cargar la p�gina
    setTimeout(() => {
        if (document.getElementById('ks-advanced-settings')) {
            console.log('=== VALIDACI�N AUTOM�TICA DE TABS ===');
            const elementos = {
                btnUsar: document.getElementById('ks-tab-usar-proveedor'),
                btnCrear: document.getElementById('ks-tab-crear-proveedor'),
                contentUsar: document.getElementById('ks-tab-usar-proveedor-content'),
                contentCrear: document.getElementById('ks-tab-crear-proveedor-content')
            };
            
            console.log('Elementos encontrados:');
            Object.entries(elementos).forEach(([key, el]) => {
                console.log('  ' + key + ': ' + (el ? '' : ''));
            });
            
            console.log('Funci�n ksShowTab:', typeof ksShowTab === 'function' ? ' Disponible' : ' NO DISPONIBLE');
            
            // Test autom�tico de los tabs
            if (elementos.btnUsar && elementos.btnCrear && typeof ksShowTab === 'function') {
                console.log('\n Ejecutando test autom�tico...');
                try {
                    ksShowTab('crear-proveedor');
                    setTimeout(() => ksShowTab('usar-proveedor'), 200);
                    console.log(' Test completado sin errores');
                } catch(e) {
                    console.error(' Error en test autom�tico:', e);
                }
            }
        }
    }, 1000);

document.addEventListener('DOMContentLoaded', () => {
    const logsTab = document.getElementById('logs-tab');
    if (logsTab) {
        const obs = new MutationObserver(() => {
            if (logsTab.style.display !== 'none' && logsTab.classList.contains('ks-scroll-visible')) {
                if (typeof ksEnsureLogsTab === 'function') ksEnsureLogsTab();
                if (typeof ksRefreshLogs === 'function') ksRefreshLogs();
                obs.disconnect();
            }
        });
        obs.observe(logsTab, { attributes: true });
        // Trigger just in case it's already visible
        if (logsTab.style.display !== 'none' && logsTab.classList.contains('ks-scroll-visible')) {
            if (typeof ksEnsureLogsTab === 'function') ksEnsureLogsTab();
            if (typeof ksRefreshLogs === 'function') ksRefreshLogs();
            obs.disconnect();
        }
    }
});
