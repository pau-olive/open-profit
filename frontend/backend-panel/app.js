/* Open Profit — Backend Panel · app.js */
'use strict';

const API = window.location.origin;
let TOKEN = localStorage.getItem('bp_token') || '';

// ── Helpers ─────────────────────────────────────────────────
function $id(id) { return document.getElementById(id); }
function esc(s) { return String(s ?? '').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]); }
function fmt(n, d=0) { return n==null?'—':Number(n).toLocaleString('es-ES',{minimumFractionDigits:d,maximumFractionDigits:d}); }
function fmtMb(mb) { if(mb==null)return'—'; const g=mb/1024; return g>=1?g.toFixed(1)+' GB':Math.round(mb)+' MB'; }
function fmtBytes(b) {
  if(b==null)return'—';
  if(b<1024)return b+' B'; if(b<1048576)return(b/1024).toFixed(1)+' KB';
  if(b<1073741824)return(b/1048576).toFixed(1)+' MB'; return(b/1073741824).toFixed(2)+' GB';
}
function ago(ts) {
  if(!ts)return'—';
  try{
    const iso=ts.includes('T')||ts.includes('Z')||ts.includes('+')?ts:ts+'Z';
    const s=Math.round((Date.now()-new Date(iso).getTime())/1000);
    if(s<5)return'ahora'; if(s<60)return s+'s'; if(s<3600)return Math.round(s/60)+'m';
    if(s<86400)return Math.round(s/3600)+'h'; return Math.round(s/86400)+'d';
  }catch{return ts;}
}
function fmtTs(ts) {
  if(!ts)return'—';
  try{const iso=ts.includes('T')||ts.includes('Z')||ts.includes('+')?ts:ts+'Z';
  return new Date(iso).toLocaleString('es-ES',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});}catch{return ts;}
}
function setText(id,val){const el=$id(id);if(el)el.textContent=val??'—';}
function setBar(id,pct){const el=$id(id);if(el)el.style.width=Math.min(100,Math.max(0,+pct||0))+'%';}
function setRing(id,pct){
  const el=$id(id);if(!el)return;
  el.style.strokeDashoffset=150.796*(1-Math.min(1,Math.max(0,+pct||0)/100));
}
function formatEta(s){
  if(!s||s<=0)return'—'; if(s<60)return Math.round(s)+'s'; if(s<3600)return Math.round(s/60)+'m';
  const h=Math.floor(s/3600),m=Math.round((s%3600)/60);
  if(s<86400)return h+'h '+m+'m'; return Math.round(s/86400)+'d';
}
function extractDomain(url){try{return new URL(url).hostname.replace(/^www\./,'');}catch{return url;}}
function showToast(msg,dur=2500){
  let t=$id('bp-toast');
  if(!t){t=document.createElement('div');t.id='bp-toast';
    t.style.cssText='position:fixed;bottom:1.5rem;right:1.5rem;background:#1565c0;color:#fff;padding:.6rem 1rem;border-radius:8px;font-size:.84rem;z-index:9999;box-shadow:0 4px 16px rgba(0,0,0,.25);max-width:320px;transition:opacity .3s;pointer-events:none';
    document.body.appendChild(t);}
  t.textContent=msg; t.style.opacity='1';
  clearTimeout(t._tid); t._tid=setTimeout(()=>{t.style.opacity='0';},dur);
}
function naRow(colspan, msg='Pendiente de implementación'){
  return`<tr><td colspan="${colspan}" style="text-align:center;padding:.75rem;color:#78909c;font-size:.8rem">🚧 ${esc(msg)}</td></tr>`;
}

// ── API ──────────────────────────────────────────────────────
async function apiFetch(path, opts={}) {
  const headers = {'Content-Type':'application/json', ...(opts.headers||{})};
  if (TOKEN) headers['Authorization'] = 'Bearer ' + TOKEN;
  const res = await fetch(API + path, {...opts, headers});
  if (res.status === 204) return null;
  if (!res.ok) throw Object.assign(new Error('HTTP ' + res.status), {status: res.status});
  return res.json();
}

// ── Auth ─────────────────────────────────────────────────────
function updateAuthStatus() {
  const el = $id('auth-status');
  if (el) el.textContent = TOKEN ? 'Autenticado' : 'Sin token';
}

window.closeModal = function(id){ const el=$id(id); if(el) el.style.display='none'; };

window.toggleTokenPopup = function() {
  const p = $id('token-popup');
  if (!p) return;
  p.style.display = (p.style.display === 'none' || !p.style.display) ? 'block' : 'none';
  if (p.style.display === 'block') $id('token-input').value = TOKEN || '';
};
window.applyToken = function() {
  const v = ($id('token-input')?.value || '').trim();
  TOKEN = v;
  if (v) localStorage.setItem('bp_token', v); else localStorage.removeItem('bp_token');
  $id('token-popup').style.display = 'none';
  updateAuthStatus();
  showToast(v ? 'Token guardado' : 'Token borrado');
  if (TAB_LOADERS[activeTab]) TAB_LOADERS[activeTab]();
};
window.clearToken = function() {
  TOKEN = ''; localStorage.removeItem('bp_token');
  updateAuthStatus(); showLoginScreen();
};

function showLoginScreen() {
  const ls = $id('login-screen'); const app = $id('app');
  if (ls) ls.style.display = 'flex';
  if (app) app.style.display = 'none';
  setTimeout(() => { const e = $id('login-email'); if (e) e.focus(); }, 50);
}

function showApp() {
  const ls = $id('login-screen'); const app = $id('app');
  if (ls) ls.style.display = 'none';
  if (app) app.style.display = 'flex';
}

window.doLogin = async function() {
  const emailEl = $id('login-email');
  const passEl = $id('login-password');
  const btn = $id('login-btn');
  const errEl = $id('login-error');
  const email = emailEl.value.trim();
  const pass = passEl.value;
  if (!email || !pass) { showLoginError('Introduce email y contraseña.'); return; }
  btn.disabled = true; btn.textContent = 'Entrando…';
  errEl.style.display = 'none';
  try {
    const fd = new URLSearchParams({username: email, password: pass});
    const res = await fetch(API + '/auth/bearer/login', {
      method: 'POST', headers: {'Content-Type':'application/x-www-form-urlencoded'}, body: fd.toString()
    });
    if (res.status === 401 || res.status === 400) { showLoginError('Email o contraseña incorrectos.'); return; }
    if (!res.ok) { showLoginError('El servidor no está disponible (error ' + res.status + '). Inténtalo en unos segundos.'); return; }
    const data = await res.json();
    const me = await fetch(API + '/account/me', {headers: {Authorization: 'Bearer ' + data.access_token}});
    if (!me.ok) { showLoginError('No se pudo verificar la cuenta.'); return; }
    const user = await me.json();
    if (user.role !== 'admin') { showLoginError('Acceso restringido a administradores.'); return; }
    TOKEN = data.access_token;
    localStorage.setItem('bp_token', TOKEN);
    updateAuthStatus();
    showApp();
    initApp();
  } catch { showLoginError('Error de conexión con el servidor.');
  } finally { btn.disabled = false; btn.textContent = 'Entrar'; }
};

function showLoginError(msg) {
  const el = $id('login-error');
  if (el) { el.textContent = msg; el.style.display = 'block'; }
}

document.addEventListener('keydown', e => {
  if (e.key === 'Enter' && $id('login-screen') && $id('login-screen').style.display === 'flex') {
    window.doLogin();
  }
});

async function checkExistingSession() {
  if (!TOKEN) return false;
  try {
    const me = await fetch(API + '/account/me', {headers: {Authorization: 'Bearer ' + TOKEN}});
    if (!me.ok) { TOKEN = ''; localStorage.removeItem('bp_token'); return false; }
    const user = await me.json();
    if (user.role !== 'admin') { TOKEN = ''; localStorage.removeItem('bp_token'); return false; }
    return true;
  } catch { return false; }
}

// ── Tabs ─────────────────────────────────────────────────────
let activeTab = '';
const tabTimers = {};
const TAB_LOADERS = {
  monitor: startMonitor, webs: startWebs, urls: startUrls, users: startUsers,
  waitlist: startWaitlist, panel: startPanel, backup: startBackup,
  logs: startLogs, planes: startPlanes, roles: startRoles,
  cupones: startCupones, correo: startCorreo, recursos: startResources, ceo: startCeo,
};

let _tabEnterTs = null;

function _trackTabLeave(tab) {
  if (!tab || !_tabEnterTs || !TOKEN) return;
  const duration_s = Math.round((Date.now() - _tabEnterTs) / 1000);
  if (duration_s < 2) return;
  fetch(API+'/analytics/tab-event', {
    method:'POST',
    headers:{Authorization:'Bearer '+TOKEN,'Content-Type':'application/json'},
    body:JSON.stringify({tab, event_type:'tab_leave', duration_s}),
  }).catch(()=>{});
}

function _trackTabVisit(tab) {
  if (!tab || !TOKEN) return;
  fetch(API+'/analytics/tab-event', {
    method:'POST',
    headers:{Authorization:'Bearer '+TOKEN,'Content-Type':'application/json'},
    body:JSON.stringify({tab, event_type:'tab_visit'}),
  }).catch(()=>{});
}

function trackAction(action, extra) {
  if (!TOKEN) return;
  fetch(API+'/analytics/action', {
    method:'POST',
    headers:{Authorization:'Bearer '+TOKEN,'Content-Type':'application/json'},
    body:JSON.stringify({action, extra: extra||null}),
  }).catch(()=>{});
}

function switchTab(name) {
  if (tabTimers[activeTab]) { clearTimeout(tabTimers[activeTab]); clearInterval(tabTimers[activeTab]); delete tabTimers[activeTab]; }
  if (activeTab === 'urls') stopUrlsTab();
  _trackTabLeave(activeTab);
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.toggle('active', b.dataset.tab === name));
  document.querySelectorAll('.tab-content').forEach(p => { p.style.display = p.id === name+'-tab' ? 'block' : 'none'; });
  activeTab = name;
  _tabEnterTs = Date.now();
  _trackTabVisit(name);
  window.location.hash = name;
  if (TAB_LOADERS[name]) TAB_LOADERS[name]();
}

// ── MONITOR ──────────────────────────────────────────────────
let _devicePickerInit = false;
let _devicePickerDevs = [];
function startMonitor() { loadMonitor(); if (!_devicePickerInit) { _devicePickerInit = true; loadDevicePicker(); } _aqCheckOnLoad(); }

async function loadDevicePicker() {
  const sel = $id('ks-monitor-device'); if (!sel) return;
  sel.innerHTML = '<option value="">Cargando…</option>';
  try {
    let devs;
    try { devs = await apiFetch('/monitor/devices'); }
    catch { devs = await apiFetch('/monitor/devices-public'); }
    if (!Array.isArray(devs) || !devs.length) {
      sel.innerHTML = '<option value="">(Sin dispositivos)</option>'; return;
    }
    _devicePickerDevs = devs;
    const saved = localStorage.getItem('bp_device_id') || '';
    sel.innerHTML =
      '<option value="__all__">TODOS</option>' +
      '<option value="__server__">Local</option>' +
      devs.map(d => {
        const id = d.protected ? '__server__' : (d.id || '');
        const name = d.protected ? 'Local' : (d.name || id);
        const status = d.online ? ' (Online)' : ' (Offline)';
        return `<option value="${esc(id)}">${esc(name + status)}</option>`;
      }).join('');
    // Remove duplicate Local if there's a protected device
    if (devs.some(d => d.protected)) {
      const plain = sel.querySelector('option[value="__server__"]:first-of-type');
      if (plain) plain.remove();
    }
    if (saved && [...sel.options].some(o => o.value === saved)) sel.value = saved;
    sel.addEventListener('change', () => {
      localStorage.setItem('bp_device_id', sel.value);
      _syncMonitorDeviceControls();
    });
    // Sync intensity selector on load
    _syncMonitorDeviceControls();
  } catch(e) {
    sel.innerHTML = `<option value="">(Error: ${esc(e.message)})</option>`;
  }
}

// Sync the intensity (automation_profile) and mode selectors with the selected device
// Cache de proveedores disponibles (se carga una vez)
let _availableProviders = [];
async function _loadProviders() {
  if (_availableProviders.length) return _availableProviders;
  try { _availableProviders = await apiFetch('/monitor/providers'); } catch { _availableProviders = []; }
  return _availableProviders;
}

function _parseUrlOrder(urlOrder) {
  const s = (urlOrder || 'mixto').trim();
  if (s.startsWith('proveedor:')) return { base: 'proveedor', value: s.slice(10) };
  if (s.startsWith('personalizado:')) {
    try { return { base: 'personalizado', value: JSON.parse(s.slice(14)) }; } catch { return { base: 'personalizado', value: [] }; }
  }
  return { base: 'mixto', value: null };
}

function _updateScraperButtonLabels() {
  const devId = $id('ks-monitor-device')?.value || '__all__';
  const isAll = !devId || devId === '__all__';
  const eBtnS = $id('btn-ejecutar-scrapers'); if (eBtnS) eBtnS.textContent = isAll ? 'Añadir a TODOS' : '▶ Añadir scraper';
  const dBtnS = $id('btn-detener-scrapers'); if (dBtnS) dBtnS.textContent = isAll ? '⏹️ Detener TODOS' : '⏹️ Detener scraper';
  const eBtnA = $id('btn-ejecutar-amazon');  if (eBtnA) eBtnA.textContent = isAll ? 'Añadir a TODOS' : '▶ Añadir Amazon';
  const dBtnA = $id('btn-detener-amazon');   if (dBtnA) dBtnA.textContent = isAll ? '⏹️ Detener TODOS' : '⏹️ Detener Amazon';
}

function _syncMonitorDeviceControls() {
  const devSel = $id('ks-monitor-device');
  const intSel = $id('ks-monitor-intensity');
  const modeSel = $id('ks-monitor-mode');
  if (!devSel) return;
  const devId = devSel.value;
  const dev = _devicePickerDevs.find(d => d.id === devId);
  _updateScraperButtonLabels();
  if (!dev) return;
  if (intSel) intSel.value = dev.automation_profile || 'manual';
  if (modeSel) modeSel.value = dev.mode || 'off';
  _renderMonitorWorkerInputs(dev);
  _renderMonitorUrlOrder(dev);
}

function _renderMonitorWorkerInputs(dev) {
  const box = $id('ks-monitor-worker-inputs');
  if (!box) return;
  const isManual = !dev || dev.automation_profile === 'manual' || dev.automation_profile === 'apagado';
  if (!isManual) { box.style.display = 'none'; return; }
  box.style.display = 'flex';
  const normalMax = dev.normal_capacity_max || 24;
  const amazonMax = dev.amazon_capacity_max || 12;
  box.innerHTML = `
    <label style="font-size:.76rem;font-weight:700;color:var(--tm)">Scrapers&nbsp;
      <input type="number" min="0" max="${normalMax}" value="${dev.normal_concurrency??1}"
        style="width:52px;padding:2px 5px;border:1px solid #cdd5e0;border-radius:4px;font-size:.76rem;margin-left:2px"
        onchange="applyMonitorDevicePatch({normal_concurrency:+this.value})">
    </label>
    <label style="font-size:.76rem;font-weight:700;color:var(--tm)">Amazon&nbsp;
      <input type="number" min="1" max="${amazonMax}" value="${dev.amazon_processes??1}"
        style="width:52px;padding:2px 5px;border:1px solid #cdd5e0;border-radius:4px;font-size:.76rem;margin-left:2px"
        onchange="applyMonitorDevicePatch({amazon_processes:+this.value})">
    </label>`;
}

async function _renderMonitorUrlOrder(dev) {
  const orderSel = $id('ks-monitor-url-order');
  const provSel = $id('ks-monitor-url-provider');
  const customBox = $id('ks-monitor-custom-order');
  if (!orderSel || !dev) return;

  const parsed = _parseUrlOrder(dev.url_order);
  orderSel.value = parsed.base;

  // Sub-select proveedor
  if (provSel) {
    provSel.style.display = parsed.base === 'proveedor' ? 'inline-block' : 'none';
    if (parsed.base === 'proveedor') {
      const provs = await _loadProviders();
      provSel.innerHTML = provs.map(p => `<option value="${esc(p)}"${p===parsed.value?' selected':''}>${esc(p)}</option>`).join('');
    }
  }

  // Panel personalizado
  if (customBox) {
    if (parsed.base !== 'personalizado') { customBox.style.display = 'none'; return; }
    customBox.style.display = 'block';
    const provs = await _loadProviders();
    const count = dev.normal_concurrency || 1;
    const assigned = Array.isArray(parsed.value) ? parsed.value : [];
    const provOpts = (sel) => ['todos', ...provs].map(p =>
      `<option value="${esc(p)}"${p===sel?' selected':''}>${esc(p)}</option>`).join('');
    customBox.innerHTML = `<div style="font-size:.74rem;font-weight:700;color:var(--tm);margin-bottom:.3rem">Asignación por scraper:</div>
      <div style="display:flex;flex-wrap:wrap;gap:.4rem">` +
      Array.from({length: count}, (_, i) => `
        <label style="font-size:.74rem;color:var(--tm)">Scraper ${i+1}:
          <select style="padding:2px 4px;border:1px solid #cdd5e0;border-radius:4px;font-size:.74rem;margin-left:2px"
            onchange="_applyMonitorCustomOrder()"
            data-scraper-idx="${i}">${provOpts(assigned[i]||'todos')}</select>
        </label>`).join('') + `</div>`;
  }
}

window._applyMonitorCustomOrder = function() {
  const customBox = $id('ks-monitor-custom-order'); if (!customBox) return;
  const sels = customBox.querySelectorAll('select[data-scraper-idx]');
  const assignment = [...sels].map(s => s.value);
  applyMonitorDevicePatch({url_order: 'personalizado:' + JSON.stringify(assignment)});
};

window.applyMonitorDevicePatch = async function(fields) {
  const devSel = $id('ks-monitor-device'); if (!devSel) return;
  const devId = devSel.value;
  if (!devId || devId === '__all__' || devId === '__server__') { showToast('Selecciona un dispositivo específico'); return; }
  try {
    await apiFetch(`/monitor/devices/${devId}`, {method:'PATCH', body:JSON.stringify(fields)});
    showToast('Worker actualizado');
    try { _devicePickerDevs = await apiFetch('/monitor/devices'); } catch { _devicePickerDevs = await apiFetch('/monitor/devices-public'); }
    const dev = _devicePickerDevs.find(d => d.id === devId);
    if (dev) { _renderMonitorWorkerInputs(dev); _renderMonitorUrlOrder(dev); }
  } catch(e) { alert('Error: ' + e.message); }
};

window.onMonitorIntensityChange = async function(val) {
  const devSel = $id('ks-monitor-device'); if (!devSel) return;
  const devId = devSel.value;
  if (!devId || devId === '__all__' || devId === '__server__') { showToast('Selecciona un dispositivo específico'); return; }
  try {
    await apiFetch(`/monitor/devices/${devId}`, {method:'PATCH', body:JSON.stringify({automation_profile: val})});
    showToast('Perfil → ' + val);
    try { _devicePickerDevs = await apiFetch('/monitor/devices'); } catch { _devicePickerDevs = await apiFetch('/monitor/devices-public'); }
    const dev = _devicePickerDevs.find(d => d.id === devId);
    if (dev) { _renderMonitorWorkerInputs(dev); }
  } catch(e) { alert('Error: ' + e.message); }
};

window.onMonitorModeChange = async function(val) {
  const devSel = $id('ks-monitor-device'); if (!devSel) return;
  const devId = devSel.value;
  if (!devId || devId === '__all__' || devId === '__server__') { showToast('Selecciona un dispositivo específico'); return; }
  try {
    await apiFetch(`/monitor/devices/${devId}`, {method:'PATCH', body:JSON.stringify({mode: val})});
    showToast('Modo → ' + val);
  } catch(e) { alert('Error: ' + e.message); }
};

window.onMonitorUrlOrderChange = async function(val) {
  const devSel = $id('ks-monitor-device'); if (!devSel) return;
  const devId = devSel.value;
  if (!devId || devId === '__all__' || devId === '__server__') { showToast('Selecciona un dispositivo específico'); return; }
  const provSel = $id('ks-monitor-url-provider');
  const customBox = $id('ks-monitor-custom-order');
  // Si es "proveedor" sin sub-valor, mostrar el sub-select y esperar selección
  if (val === 'proveedor') {
    if (provSel) { provSel.style.display = 'inline-block'; const provs = await _loadProviders(); provSel.innerHTML = provs.map(p=>`<option value="${esc(p)}">${esc(p)}</option>`).join(''); }
    if (customBox) customBox.style.display = 'none';
    return;
  }
  if (provSel) provSel.style.display = 'none';
  if (val === 'personalizado') {
    try { _devicePickerDevs = await apiFetch('/monitor/devices'); } catch { _devicePickerDevs = await apiFetch('/monitor/devices-public'); }
    const dev = _devicePickerDevs.find(d => d.id === devId);
    if (dev) { await _renderMonitorUrlOrder({...dev, url_order: 'personalizado:[]'}); }
    return;
  }
  // mixto u otro valor directo
  try {
    await apiFetch(`/monitor/devices/${devId}`, {method:'PATCH', body:JSON.stringify({url_order: val})});
    showToast('Orden URLs → ' + val);
    if (customBox) customBox.style.display = 'none';
  } catch(e) { alert('Error: '+e.message); }
};

async function loadMonitor() {
  try {
    const d = await apiFetch('/monitor/metricas-actuales');
    renderMonitor(d);
    const dot = $id('status-indicator'); if (dot) dot.classList.add('connected');
    setText('status-text', 'Conectado');
    const lu = $id('last-update'); if (lu) lu.textContent = new Date().toLocaleTimeString('es-ES');
  } catch(e) {
    const dot = $id('status-indicator'); if (dot) dot.classList.remove('connected');
    setText('status-text', 'Sin conexión: ' + e.message);
  }
  loadDemandCoverage();   // notificación de URLs que faltan
  loadWorkerAllocation(); // recomendación scrapers vs comparadores
  if (activeTab === 'monitor') {
    const ar = $id('ks-auto-refresh');
    if (!ar || ar.checked) tabTimers.monitor = setTimeout(loadMonitor, 5000);
  }
}

// ── Cobertura de demanda: ¿cuántas URLs faltan hoy? ─────────────────────────
async function loadDemandCoverage() {
  const box = $id('ks-demand-coverage');
  if (!box) return;
  try {
    const c = await apiFetch('/monitor/url-coverage');
    const g = c.global || {};
    if (!c.notificar) {
      box.innerHTML = `<div class="ks-card" style="border-left:4px solid #2e7d32;padding:.6rem .9rem;margin:.6rem 0;font-size:.82rem">
        ✅ <strong>Demanda de scraping cubierta</strong> — objetivo ${fmt(g.urls_objetivo)} URLs/día ·
        proyección ${fmt(g.proyeccion_fin_dia)} (${g.cobertura_pct}%).</div>`;
      return;
    }
    const color = g.estado === 'deficit' ? '#c62828' : '#ef6c00';
    const peores = (c.by_provider||[]).filter(p => p.urls_faltantes > 0).slice(0, 5);
    const filas = peores.map(p => `<tr>
        <td style="padding:2px 8px">${esc(p.proveedor)}</td>
        <td style="padding:2px 8px;text-align:right">${fmt(p.urls_hechas_hoy)}/${fmt(p.urls_objetivo)}</td>
        <td style="padding:2px 8px;text-align:right;color:${color};font-weight:700">${fmt(p.urls_faltantes)}</td>
        <td style="padding:2px 8px;text-align:right">${p.cobertura_pct}%</td></tr>`).join('');
    box.innerHTML = `<div class="ks-card" style="border-left:4px solid ${color};padding:.7rem .9rem;margin:.6rem 0">
      <div style="font-size:.9rem;font-weight:700;color:${color}">⚠ ${esc(c.mensaje)}</div>
      <div style="font-size:.76rem;color:#607d8b;margin:.2rem 0 .4rem">
        Quedan ${c.horas_restantes_jornada}h · ritmo ${fmt(c.ritmo_global_urls_h)} URLs/h ·
        proyección hoy ${fmt(g.proyeccion_fin_dia)}/${fmt(g.urls_objetivo)} (${g.cobertura_pct}%)</div>
      <table style="width:100%;border-collapse:collapse;font-size:.76rem">
        <tr style="color:#90a4ae;text-align:left">
          <th style="padding:2px 8px">Proveedor</th><th style="padding:2px 8px;text-align:right">Hoy/Objetivo</th>
          <th style="padding:2px 8px;text-align:right">Faltan</th><th style="padding:2px 8px;text-align:right">Cobertura</th></tr>
        ${filas}
      </table></div>`;
  } catch(e) {
    box.innerHTML = '';
  }
}

// ── Recomendación: cuántos scrapers y cuántos comparadores ──────────────────
async function loadWorkerAllocation() {
  const box = $id('ks-worker-allocation');
  if (!box) return;
  try {
    const a = await apiFetch('/monitor/worker-allocation');
    const rec = a.recomendado || {}, act = a.actual || {}, aj = a.ajuste || {}, dem = a.demanda || {};
    const chip = (delta) => {
      if (!delta) return '<span style="color:#607d8b">=</span>';
      const c = delta > 0 ? '#2e7d32' : '#c62828';
      return `<span style="color:${c};font-weight:700">${delta>0?'+':''}${delta}</span>`;
    };
    box.innerHTML = `<div class="ks-card" style="padding:.7rem .9rem;margin:.6rem 0">
      <div style="font-size:.86rem;font-weight:700;margin-bottom:.35rem">Reparto recomendado · ${a.workers_activos} worker(s) activo(s)</div>
      <div style="display:flex;gap:1.4rem;flex-wrap:wrap;font-size:.82rem">
        <div>🤖 <strong>Scrapers</strong>: ${act.scrapers_normales} → <strong>${rec.scrapers_normales}</strong>
             / ${a.capacidad?.scrapers_max_total} máx &nbsp;${chip(aj.scrapers_normales)}</div>
        <div>🛒 <strong>Comparadores</strong>: ${act.comparadores_amazon} → <strong>${rec.comparadores_amazon}</strong>
             / ${a.capacidad?.comparadores_max_total} máx &nbsp;${chip(aj.comparadores_amazon)}</div>
      </div>
      <div style="font-size:.74rem;color:#607d8b;margin-top:.35rem">
        ${esc(a.motivo||'')}<br>
        Presión scraping ${Math.round((dem.presion_scraping||0)*100)}% · comparación ${Math.round((dem.presion_comparacion||0)*100)}% ·
        backlog sin comparar ${fmt(dem.backlog_sin_comparar)} · price-checks pendientes ${fmt(dem.price_checks_pendientes)}</div>
    </div>`;
  } catch(e) {
    box.innerHTML = '';
  }
}

function renderMonitor(d) {
  const up = d.urls_progress || {};
  const total = up.total_urls||0, proc = up.processed_urls||0;
  const tPct = v => v!=null ? (v*100).toFixed(1) : '0';

  setText('scrapers-general', d.scrapers_generales_activos ?? '—');
  setText('scrapers-amazon', d.scrapers_amazon_activos ?? '—');
  setText('scrapers-total', d.total_scrapers_activos ?? '—');
  setText('products-approved', fmt(d.productos_rentables_total));
  setText('products-approved-15m', fmt(d.productos_rentables_ultimos_15m));
  setText('products-scraped', fmt(d.productos_scrapeados_total));
  setText('products-compared', fmt(d.productos_comparados_total));
  setText('products-failed', fmt(d.productos_fallidos_total));
  setText('deleted-count', fmt(d.productos_fallidos_total));
  setText('success-comparison', tPct(d.tasa_exito_comparacion));
  setText('success-approval', tPct(d.tasa_aprobacion));
  setText('success-scraping', tPct(d.tasa_exito_scraping));
  setText('speed-scraping', d.velocidad_scraping!=null ? Number(d.velocidad_scraping).toFixed(1) : '0');
  setText('comparisons-15m', fmt(d.comparaciones_intentadas_ultimos_15m));
  setText('rentables-15m', fmt(d.productos_rentables_ultimos_15m));
  setText('time-between-hits', d.tiempo_promedio_entre_aciertos!=null ? Number(d.tiempo_promedio_entre_aciertos).toFixed(1) : 'N/A');
  setText('last-hit-time', d.ultimo_acierto_hace_texto || 'N/A');

  const cpu = d.cpu_porcentaje??0, ram = d.ram_porcentaje??0;
  setBar('cpu-bar', cpu); setBar('ram-bar', ram);
  setText('cpu-percent', cpu.toFixed(1)+'%'); setText('ram-percent', ram.toFixed(1)+'%');
  setText('urls-progress', proc+'/'+total);
  setText('urls-vueltas', up.vuelta_actual??'0');
  const lu = up.last_url||'';
  setText('urls-last-text', lu ? (lu.length>55?lu.substring(0,55)+'…':lu) : '—');
  setText('urls-last-status', up.last_estado||'—');
  setText('daily-approved', fmt(d.productos_rentables_ultimas_24h));
  setText('hourly-average', Number(d.promedio_rentables_por_hora_24h||0).toFixed(1));
}

window.executeScrapers = async function() {
  const devId = $id('ks-monitor-device')?.value || '__all__';
  const count = parseInt($id('scraper-count')?.value || 1);
  try {
    if (!devId || devId === '__all__') {
      await apiFetch('/ejecutar-scrapers/', {method:'POST', body:JSON.stringify({count})});
    } else {
      await apiFetch(`/monitor/devices/${devId}/commands`, {method:'POST', body:JSON.stringify({command:'run_normal_once', payload:{count}})});
    }
    showToast('Scrapers iniciados'); setTimeout(loadMonitor, 800);
  } catch(e) { alert('Error: '+e.message); }
};
window.stopScrapers = async function() {
  const devId = $id('ks-monitor-device')?.value || '__all__';
  try {
    if (!devId || devId === '__all__') {
      await apiFetch('/scrapers/detener-todos', {method:'POST'});
    } else {
      await apiFetch(`/monitor/devices/${devId}/commands`, {method:'POST', body:JSON.stringify({command:'stop_now'})});
    }
    showToast('Scrapers detenidos'); setTimeout(loadMonitor, 800);
  } catch(e) { alert('Error: '+e.message); }
};
window.executeAmazonScrapers = async function() {
  const devId = $id('ks-monitor-device')?.value || '__all__';
  const count = parseInt($id('amazon-scraper-count')?.value || 1);
  try {
    if (!devId || devId === '__all__') {
      await apiFetch('/ejecutar-amazon-scrapers/', {method:'POST', body:JSON.stringify({count})});
    } else {
      await apiFetch(`/monitor/devices/${devId}/commands`, {method:'POST', body:JSON.stringify({command:'run_amazon_once', payload:{count}})});
    }
    showToast('Amazon iniciados'); setTimeout(loadMonitor, 800);
  } catch(e) { alert('Error: '+e.message); }
};
window.stopAmazonScrapers = async function() {
  const devId = $id('ks-monitor-device')?.value || '__all__';
  try {
    if (!devId || devId === '__all__') {
      await apiFetch('/amazon-scrapers/detener-todos', {method:'POST'});
    } else {
      await apiFetch(`/monitor/devices/${devId}/commands`, {method:'POST', body:JSON.stringify({command:'stop_now'})});
    }
    showToast('Amazon detenidos'); setTimeout(loadMonitor, 800);
  } catch(e) { alert('Error: '+e.message); }
};

window.runBackfillPriceChecks = async function() {
  const btn = $id('btn-backfill-prices');
  const statusEl = $id('backfill-status');
  if (btn) btn.disabled = true;
  try {
    const r = await apiFetch('/admin/backfill-price-checks', {method:'POST'});
    if (r.ok) {
      showToast(`Rellenando ${r.pendientes} productos sin datos…`);
      if (statusEl) statusEl.textContent = `Procesando ${r.pendientes} productos…`;
      const poll = setInterval(async () => {
        try {
          const s = await apiFetch('/admin/backfill-price-checks/status');
          if (statusEl) statusEl.textContent = s.running ? `Procesando… pendientes: ${s.pendientes}` : `Completado. Sin datos: ${s.pendientes}`;
          if (!s.running) { clearInterval(poll); if (btn) btn.disabled = false; }
        } catch(e) { clearInterval(poll); if (btn) btn.disabled = false; }
      }, 5000);
    } else {
      showToast(r.detail || 'Ya en curso');
      if (statusEl) statusEl.textContent = r.detail || 'Ya en curso';
      if (btn) btn.disabled = false;
    }
  } catch(e) {
    alert('Error: '+e.message);
    if (btn) btn.disabled = false;
  }
};

// ── COLA DE ANÁLISIS ─────────────────────────────────────────
let _aqPollTimer = null;

async function _aqPoll() {
  try {
    const s = await apiFetch('/admin/analysis-queue/status');
    const statusEl = $id('aq-status');
    const bar      = $id('aq-progress-bar');
    const barTxt   = $id('aq-progress-txt');
    const wrap     = $id('aq-progress-wrap');
    const btnStart = $id('btn-aq-start');
    const btnStop  = $id('btn-aq-stop');

    if (s.running) {
      if (btnStart) btnStart.style.display = 'none';
      if (btnStop)  btnStop.style.display  = '';
      if (wrap)     wrap.style.display     = '';
      const done = s.processed + s.errors;
      const total = s.total || 1;
      const pct   = Math.round((done / total) * 100);
      if (bar)    bar.style.width = pct + '%';
      if (barTxt) barTxt.textContent = `${done}/${total} procesados · ${s.errors} errores · sin datos en BD: ${s.pending_db}${s.current ? ' · ID actual: '+s.current : ''}`;
      if (statusEl) statusEl.textContent = s.stop_req ? '⏳ Parando…' : `Procesando… (${pct}%)`;
    } else {
      if (btnStart) btnStart.style.display = '';
      if (btnStop)  btnStop.style.display  = 'none';
      if (statusEl) statusEl.textContent = s.processed > 0
        ? `Completado: ${s.processed} ok, ${s.errors} errores. Sin datos en BD: ${s.pending_db}`
        : (s.pending_db > 0 ? `Pendientes en BD: ${s.pending_db}` : '');
      if (wrap && s.total > 0) {
        wrap.style.display = '';
        if (bar) bar.style.width = '100%';
        if (barTxt) barTxt.textContent = `${s.processed}/${s.total} procesados · ${s.errors} errores`;
      }
      clearInterval(_aqPollTimer);
      _aqPollTimer = null;
      if (btnStart) btnStart.disabled = false;
    }
  } catch { clearInterval(_aqPollTimer); _aqPollTimer = null; }
}

window.aqStart = async function() {
  const tasks = [];
  if ($id('aq-task-price')?.checked)  tasks.push('price_check');
  if ($id('aq-task-ventas')?.checked) tasks.push('ventas');
  if (!tasks.length) { showToast('Selecciona al menos una tarea'); return; }
  const btn = $id('btn-aq-start');
  if (btn) btn.disabled = true;
  try {
    const r = await apiFetch('/admin/analysis-queue/start', {method:'POST', body: JSON.stringify({tasks})});
    if (r.ok) {
      showToast(`Cola iniciada: ${tasks.join(', ')}`);
      if (_aqPollTimer) clearInterval(_aqPollTimer);
      _aqPollTimer = setInterval(_aqPoll, 4000);
      _aqPoll();
    } else {
      showToast(r.detail || 'Error al iniciar');
      if (btn) btn.disabled = false;
    }
  } catch(e) { alert('Error: '+e.message); if (btn) btn.disabled = false; }
};

window.aqStop = async function() {
  try {
    await apiFetch('/admin/analysis-queue/stop', {method:'POST'});
    showToast('Parada solicitada…');
  } catch(e) { alert('Error: '+e.message); }
};

// Poll on monitor load if queue was running
const _aqOrigStartMonitor = typeof startMonitor !== 'undefined' ? startMonitor : null;
function _aqCheckOnLoad() {
  apiFetch('/admin/analysis-queue/status').then(s => {
    if (s && s.running && !_aqPollTimer) {
      _aqPollTimer = setInterval(_aqPoll, 4000);
      _aqPoll();
      const wrap = $id('aq-progress-wrap');
      if (wrap) wrap.style.display = '';
    } else if (s && !s.running) {
      _aqPoll(); // render last state
    }
  }).catch(()=>{});
}

// ── AÑADIR URLS AL PROVEEDOR (modal) ─────────────────────────
window.openAddUrlsModal = function() {
  const modal = $id('add-urls-modal');
  if (!modal) return;
  $id('add-urls-domain').value = '';
  $id('add-urls-textarea').value = '';
  $id('add-urls-result').textContent = '';
  modal.style.display = 'flex';
};
window.closeAddUrlsModal = function() {
  const modal = $id('add-urls-modal');
  if (modal) modal.style.display = 'none';
};
window.submitAddUrls = async function() {
  const domain = ($id('add-urls-domain').value || '').trim();
  const raw = ($id('add-urls-textarea').value || '').trim();
  const resultDiv = $id('add-urls-result');
  if (!domain) { resultDiv.textContent = 'Escribe el dominio del proveedor.'; resultDiv.style.color = 'var(--danger, #e53935)'; return; }
  if (!raw) { resultDiv.textContent = 'Pega al menos una URL.'; resultDiv.style.color = 'var(--danger, #e53935)'; return; }
  const urls = raw.split('\n').map(l => l.trim()).filter(l => l.startsWith('http'));
  if (!urls.length) { resultDiv.textContent = 'No se encontraron URLs válidas (deben empezar por http).'; resultDiv.style.color = 'var(--danger, #e53935)'; return; }
  resultDiv.textContent = `Enviando ${urls.length} URLs…`;
  resultDiv.style.color = 'var(--tm)';
  try {
    const r = await apiFetch('/links/add-urls-to-provider', {method:'POST', body: JSON.stringify({domain, urls})});
    resultDiv.textContent = r.mensaje || `✅ ${r.urls_añadidas} URLs añadidas.`;
    resultDiv.style.color = 'var(--success, #43a047)';
    setTimeout(() => { closeAddUrlsModal(); loadUrlStats && loadUrlStats(); }, 1800);
  } catch(e) {
    resultDiv.textContent = 'Error: ' + e.message;
    resultDiv.style.color = 'var(--danger, #e53935)';
  }
};

// ── WEBS ─────────────────────────────────────────────────────
function startWebs() { window.loadWebs(); }

window.loadWebs = async function() {
  const tbody = $id('webs-tbody');
  const totDiv = $id('webs-totals');
  if (tbody) tbody.innerHTML = '<tr><td colspan="12" style="text-align:center;padding:1rem;color:#78909c">Cargando…</td></tr>';
  try {
    const d = await apiFetch('/admin/provider-stats');
    const provs = d.proveedores || [];
    const tot = d.totales || {};

    // Totales cards
    if (totDiv) totDiv.innerHTML = [
      ['Total productos', fmt(tot.productos)],
      ['Últimas 24h', fmt(tot.nuevos_24h)],
      ['Últimos 7d', fmt(tot.nuevos_7d)],
      ['Comparados', fmt(tot.comparaciones)],
      ['Rentables', fmt(tot.rentables)],
    ].map(([lbl, val]) => `
      <div class="metric-card" style="text-align:center;padding:.65rem .5rem">
        <div style="font-size:1.3rem;font-weight:800;color:var(--p)">${val}</div>
        <div style="font-size:.72rem;color:var(--tm);margin-top:.15rem">${lbl}</div>
      </div>`).join('');

    if (!provs.length) {
      tbody.innerHTML = '<tr><td colspan="12" style="text-align:center;padding:1rem;color:#78909c">Sin datos</td></tr>';
      return;
    }

    // Barras de progreso por proveedor
    const bars = $id('webs-bars');
    if (bars) {
      const provColors = {carrefour:'#003d8f',mediamarkt:'#cc0000',pccomponentes:'#e85d04'};
      bars.innerHTML = `<div class="ks-card"><h3 style="margin:0 0 .7rem">Progreso por proveedor</h3>` +
        provs.map(p => {
          const col = Object.entries(provColors).find(([k])=>p.proveedor.toLowerCase().includes(k))?.[1] || '#1976d2';
          const totalN = p.total || 0;
          const compN = p.comparaciones || 0;
          const rentN = p.rentables || 0;
          const pctComp = totalN > 0 ? Math.min(100, compN / totalN * 100) : 0;
          const pctRent = compN > 0 ? Math.min(100, rentN / compN * 100) : 0;
          return `<div style="margin-bottom:.75rem">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.2rem">
              <span style="font-size:.78rem;font-weight:700;color:${col}">${esc(p.proveedor)}</span>
              <span style="font-size:.72rem;color:var(--tm)">${fmt(totalN)} productos</span>
            </div>
            <div style="margin-bottom:.25rem">
              <div style="display:flex;justify-content:space-between;font-size:.7rem;color:var(--tm);margin-bottom:.1rem">
                <span>Comparados con Amazon</span>
                <span>${fmt(compN)} / ${fmt(totalN)} (${pctComp.toFixed(1)}%)</span>
              </div>
              <div style="background:#e3f2fd;border-radius:999px;height:10px;overflow:hidden">
                <div style="width:${pctComp.toFixed(1)}%;height:10px;background:${col};border-radius:999px;transition:width .6s ease"></div>
              </div>
            </div>
            <div>
              <div style="display:flex;justify-content:space-between;font-size:.7rem;color:var(--tm);margin-bottom:.1rem">
                <span>Rentables (de los comparados)</span>
                <span style="color:#16a34a;font-weight:600">${fmt(rentN)} / ${fmt(compN)} (${pctRent.toFixed(1)}%)</span>
              </div>
              <div style="background:#e8f5e9;border-radius:999px;height:10px;overflow:hidden">
                <div style="width:${pctRent.toFixed(1)}%;height:10px;background:#16a34a;border-radius:999px;transition:width .6s ease"></div>
              </div>
            </div>
          </div>`;
        }).join('') + `</div>`;
    }

    tbody.innerHTML = provs.map(p => {
      const rentPct = p.tasa_rentabilidad || 0;
      const rentColor = rentPct > 5 ? 'var(--s)' : rentPct > 1 ? 'var(--w)' : 'var(--tm)';
      const lastScrape = p.ultimo_scraping ? ago(p.ultimo_scraping) : '—';
      const lastFull = p.ultimo_scraping ? fmtTs(p.ultimo_scraping) : '—';
      return `<tr style="cursor:pointer" onclick="window.loadWebDetail('${esc(p.proveedor)}')">
        <td><strong>${esc(p.proveedor)}</strong></td>
        <td style="text-align:right;font-weight:700;color:var(--p)">${fmt(p.total)}</td>
        <td style="text-align:right">${p.nuevos_24h > 0 ? `<span style="color:var(--s);font-weight:600">+${fmt(p.nuevos_24h)}</span>` : '<span style="color:var(--tm)">0</span>'}</td>
        <td style="text-align:right">${fmt(p.nuevos_7d)}</td>
        <td style="text-align:right">${fmt(p.nuevos_30d)}</td>
        <td style="text-align:right">${fmt(p.comparaciones)}</td>
        <td style="text-align:right;color:var(--s);font-weight:${p.rentables>0?'700':'400'}">${fmt(p.rentables)}</td>
        <td style="text-align:right;color:${rentColor};font-weight:700">${rentPct.toFixed(1)}%</td>
        <td style="text-align:right">${p.precio_medio != null ? fmt(p.precio_medio, 2)+'€' : '—'}</td>
        <td style="text-align:right;font-size:.75rem;color:var(--tm)">${p.precio_min != null ? fmt(p.precio_min, 2)+'€' : '—'}</td>
        <td style="text-align:right;font-size:.75rem;color:var(--tm)">${p.precio_max != null ? fmt(p.precio_max, 2)+'€' : '—'}</td>
        <td style="font-size:.75rem;color:var(--tm)" title="${lastFull}">${lastScrape}</td>
      </tr>`;
    }).join('');

  } catch(e) {
    if (tbody) tbody.innerHTML = `<tr><td colspan="12" style="text-align:center;padding:1rem;color:var(--d)">Error: ${esc(e.message)}</td></tr>`;
  }
};

window.loadWebDetail = async function(proveedor) {
  const det = $id('webs-detail'); if (!det) return;
  det.innerHTML = `<div class="ks-card"><p style="color:var(--tm);font-size:.82rem">Cargando detalle de <strong>${esc(proveedor)}</strong>…</p></div>`;
  try {
    const [recent, errors] = await Promise.all([
      apiFetch(`/admin/provider-products?proveedor=${encodeURIComponent(proveedor)}&limite=10`),
      apiFetch(`/admin/url-errors?domain=${encodeURIComponent(proveedor)}&limite=5`).catch(() => ({errors:[]})),
    ]);
    const prods = recent.productos || [];
    const errs = errors.errors || [];
    det.innerHTML = `
      <div class="ks-card">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.6rem">
          <h3 style="color:var(--p)">🏪 ${esc(proveedor)} — últimos productos scrapeados</h3>
          <button class="btn btn-sm" onclick="$id('webs-detail').innerHTML=''">Cerrar</button>
        </div>
        ${prods.length ? `<div style="overflow-x:auto"><table class="ks-table" style="width:100%;font-size:.78rem">
          <thead><tr><th>Nombre</th><th style="text-align:right">Precio</th><th>Scrapeado</th><th>URL</th></tr></thead>
          <tbody>${prods.map(p=>`<tr>
            <td style="max-width:260px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(p.nombre)}">${esc(p.nombre)}</td>
            <td style="text-align:right;font-weight:700;color:var(--p)">${p.precio_proveedor!=null?fmt(p.precio_proveedor,2)+'€':'—'}</td>
            <td style="white-space:nowrap;font-size:.72rem;color:var(--tm)">${p.fecha_scraping?fmtTs(p.fecha_scraping):'—'}</td>
            <td style="font-size:.72rem"><a href="${esc(p.url_proveedor)}" target="_blank" style="color:var(--p)">ver</a></td>
          </tr>`).join('')}</tbody>
        </table></div>` : '<p style="color:var(--tm);font-size:.82rem">Sin productos recientes.</p>'}
        ${errs.length ? `<h3 style="color:var(--d);margin-top:.8rem;margin-bottom:.4rem">Últimos errores de scraping</h3>
        <div style="overflow-x:auto"><table class="ks-table" style="width:100%;font-size:.76rem">
          <thead><tr><th>URL</th><th>Error</th><th>Fecha</th></tr></thead>
          <tbody>${errs.map(e=>`<tr>
            <td style="max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(e.url)}">${esc(e.url)}</td>
            <td style="color:var(--d);max-width:280px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(e.error)}">${esc(e.error)}</td>
            <td style="white-space:nowrap;font-size:.7rem">${e.fecha?fmtTs(e.fecha):'—'}</td>
          </tr>`).join('')}</tbody>
        </table></div>` : ''}
      </div>`;
  } catch(e) {
    det.innerHTML = `<div class="ks-card" style="color:var(--d)">Error: ${esc(e.message)}</div>`;
  }
};

// ── URLs ─────────────────────────────────────────────────────
let devicesList = [];
let _liveInterval = null;

function startUrls() {
  loadUrlsTab();
  if (_liveInterval) clearInterval(_liveInterval);
  _liveInterval = setInterval(loadScrapingLive, 2000);
}

function stopUrlsTab() {
  if (_liveInterval) { clearInterval(_liveInterval); _liveInterval = null; }
}

async function loadUrlsTab() {
  await Promise.all([loadUrlMetrics(), loadDevices(), loadScrapingLive(), loadUrlProviderBars(), loadDiscoveryStats()]);
  const ar = $id('url-autorefresh');
  if (ar && ar.checked && activeTab==='urls') tabTimers.urls = setTimeout(loadUrlsTab, 5000);
}
window.loadUrlStats = function() { loadUrlsTab(); };

async function loadUrlProviderBars() {
  const container = $id('url-provider-bars');
  const totalLabel = $id('url-bars-total');
  if (!container) return;
  try {
    const d = await apiFetch('/monitor/url-progress-by-provider');
    const providers = d.providers || [];
    const totalCsv = d.total_csv || 0;
    if (totalLabel) totalLabel.textContent = totalCsv > 0 ? `${totalCsv.toLocaleString()} URLs en CSV` : '';
    if (!providers.length) {
      container.innerHTML = '<span class="ks-muted" style="font-size:.82rem">Sin datos de URLs procesadas aún</span>';
      return;
    }
    const maxProcessed = Math.max(...providers.map(p => p.total_processed), 1);
    container.innerHTML = providers.map(p => {
      const total = p.total_processed;
      const done = p.done;
      const failed = p.failed;
      const configured = p.total_configured || 0;
      const denominator = configured > 0 ? configured : (totalCsv > 0 ? Math.max(total, Math.round(totalCsv / Math.max(providers.length, 1))) : total) || 1;
      const pctDone = Math.min(100, Math.round((done / denominator) * 100));
      const pctFail = Math.min(100 - pctDone, Math.round((failed / denominator) * 100));
      const pctTotal = Math.min(100, Math.round((total / denominator) * 100));
      const color = _PROVIDER_COLORS[p.domain] || '#3b82f6';
      return `<div style="margin-bottom:.7rem">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.2rem">
          <span style="font-size:.8rem;font-weight:600;color:var(--ft)">${esc(p.domain)}</span>
          <span style="font-size:.75rem;color:var(--tm)">
            <span style="color:#16a34a;font-weight:600">${done.toLocaleString()}</span> completadas
            ${failed > 0 ? ` · <span style="color:#dc2626">${failed.toLocaleString()}</span> fallidas` : ''}
            · <strong>${total.toLocaleString()}</strong> procesadas
            ${configured > 0 ? ` / ${configured.toLocaleString()} configuradas` : ''}
          </span>
        </div>
        <div style="position:relative;height:14px;background:#e2e8f0;border-radius:7px;overflow:hidden">
          <div style="position:absolute;left:0;top:0;height:100%;width:${pctDone}%;background:${color};border-radius:7px;transition:width .4s"></div>
          ${failed > 0 ? `<div style="position:absolute;left:${pctDone}%;top:0;height:100%;width:${pctFail}%;background:#fca5a5;transition:width .4s"></div>` : ''}
        </div>
        <div style="display:flex;justify-content:space-between;font-size:.68rem;color:var(--tm);margin-top:.15rem">
          <span style="color:${color};font-weight:700">${pctTotal}%</span>
          ${configured > 0 ? `<span>${done.toLocaleString()} / ${configured.toLocaleString()}</span>` : `<span>${done.toLocaleString()} procesadas</span>`}
        </div>
      </div>`;
    }).join('');
  } catch(e) {
    if (container) container.innerHTML = `<span class="ks-muted" style="font-size:.82rem">Error cargando barras: ${esc(e.message)}</span>`;
  }
}

async function loadScrapingLive() {
  if (activeTab !== 'urls') return;
  try {
    const d = await apiFetch('/monitor/scraping-live');
    renderScrapingLive(d.providers || []);
  } catch(e) {
    const g = $id('live-scraping-grid');
    if (g) g.innerHTML = `<span class="ks-muted">Error: ${esc(e.message)}</span>`;
  }
}

const _PROVIDER_COLORS = {
  'carrefour.es': '#003d8f',
  'mediamarkt.es': '#cc0000',
  'pccomponentes.com': '#e85d04',
};

function renderScrapingLive(providers) {
  const g = $id('live-scraping-grid');
  const st = $id('live-scraping-status');
  if (!g) return;
  if (!providers.length) {
    g.innerHTML = '<span class="ks-muted">Sin actividad reciente</span>';
    return;
  }
  const now = Date.now();
  if (st) st.textContent = 'Actualizado ' + new Date().toLocaleTimeString('es-ES');
  g.innerHTML = providers.map(p => {
    const color = _PROVIDER_COLORS[p.domain] || '#546e7a';
    const urls = p.urls || [];
    const rows = urls.map(u => {
      const ok = u.estado === 'completado';
      const fail = u.estado === 'fallido';
      const msAgo = u.fecha ? now - new Date(u.fecha + (u.fecha.includes('Z') ? '' : 'Z')).getTime() : null;
      const timeStr = msAgo != null ? (msAgo < 60000 ? `hace ${Math.round(msAgo/1000)}s` : `hace ${Math.round(msAgo/60000)}m`) : '—';
      const shortUrl = u.url.replace(/^https?:\/\/(www\.)?/,'').replace(p.domain,'').substring(0,55) || u.url.substring(0,55);
      return `<div style="display:flex;align-items:center;gap:.4rem;padding:.2rem 0;border-bottom:1px solid #f0f4f8;font-size:.72rem">
        <span style="width:7px;height:7px;border-radius:50%;flex-shrink:0;background:${ok?'#16a34a':fail?'#dc2626':'#d97706'}"></span>
        <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#334155" title="${esc(u.url)}">${esc(shortUrl)}</span>
        <span style="flex-shrink:0;color:#94a3b8;font-size:.68rem">${timeStr}</span>
      </div>`;
    }).join('');
    return `<div style="border:1px solid #e2e8f0;border-radius:8px;overflow:hidden">
      <div style="background:${color};color:#fff;padding:.35rem .6rem;font-size:.75rem;font-weight:700;display:flex;justify-content:space-between;align-items:center">
        <span>${esc(p.domain)}</span>
        <span style="opacity:.8;font-weight:400">${urls.length} recientes</span>
      </div>
      <div style="padding:.35rem .6rem">${rows || '<span style="color:#94a3b8;font-size:.72rem">Sin actividad</span>'}</div>
    </div>`;
  }).join('');
}

async function loadDiscoveryStats() {
  const container = $id('discovery-bars');
  const kpis = $id('discovery-kpis');
  if (!container) return;
  try {
    const d = await apiFetch('/monitor/discovery-stats');
    const total = d.total_products || 0;
    const viewed = d.total_viewed || 0;
    const discToday = d.total_discovered_today || 0;
    const viewedToday = d.total_viewed_today || 0;
    const providers = d.by_provider || [];

    if (kpis) kpis.innerHTML = `
      <span><strong style="color:#3b82f6;font-size:.9rem">${total.toLocaleString()}</strong> total productos</span>
      <span><strong style="color:#8b5cf6;font-size:.9rem">${viewed.toLocaleString()}</strong> vistos por usuarios</span>
      <span><strong style="color:#16a34a;font-size:.9rem">+${discToday.toLocaleString()}</strong> descubiertos hoy</span>
      <span><strong style="color:#f59e0b;font-size:.9rem">+${viewedToday.toLocaleString()}</strong> vistos hoy</span>`;

    if (!providers.length) {
      container.innerHTML = '<span class="ks-muted" style="font-size:.82rem">Sin datos de productos aún</span>';
      return;
    }

    container.innerHTML = providers.map(p => {
      const tot = p.total || 1;
      const pctViewed = Math.min(100, Math.round((p.viewed / tot) * 100));
      const pctDiscToday = Math.min(100, Math.round((p.discovered_today / tot) * 100));
      const pctViewedToday = Math.min(100, Math.round((p.viewed_today / (p.viewed || 1)) * 100));
      const color = _PROVIDER_COLORS[p.proveedor] || '#6366f1';

      return `<div style="margin-bottom:.85rem">
        <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.25rem">
          <span style="font-size:.8rem;font-weight:600;color:var(--ft)">${esc(p.proveedor)}</span>
          <span style="font-size:.73rem;color:var(--tm)">
            ${p.total.toLocaleString()} productos ·
            <span style="color:#8b5cf6">${p.viewed.toLocaleString()} vistos</span> ·
            <span style="color:#16a34a">+${p.discovered_today.toLocaleString()} hoy</span>
          </span>
        </div>
        <div style="display:flex;gap:.5rem;align-items:center;margin-bottom:.15rem">
          <span style="font-size:.68rem;color:var(--tm);width:110px;text-align:right;flex-shrink:0">Vistos por usuarios</span>
          <div style="flex:1;position:relative;height:10px;background:#e2e8f0;border-radius:5px;overflow:hidden">
            <div style="position:absolute;left:0;top:0;height:100%;width:${pctViewed}%;background:#8b5cf6;border-radius:5px;transition:width .4s"></div>
          </div>
          <span style="font-size:.68rem;color:#8b5cf6;font-weight:700;width:38px">${pctViewed}%</span>
        </div>
        <div style="display:flex;gap:.5rem;align-items:center">
          <span style="font-size:.68rem;color:var(--tm);width:110px;text-align:right;flex-shrink:0">Descubiertos hoy</span>
          <div style="flex:1;position:relative;height:10px;background:#e2e8f0;border-radius:5px;overflow:hidden">
            <div style="position:absolute;left:0;top:0;height:100%;width:${pctDiscToday}%;background:#16a34a;border-radius:5px;transition:width .4s"></div>
          </div>
          <span style="font-size:.68rem;color:#16a34a;font-weight:700;width:38px">${pctDiscToday > 0 ? '+'+p.discovered_today.toLocaleString() : '0'}</span>
        </div>
      </div>`;
    }).join('');
  } catch(e) {
    if (container) container.innerHTML = `<span class="ks-muted" style="font-size:.82rem">Error: ${esc(e.message)}</span>`;
  }
}

async function loadUrlMetrics() {
  try { const d = await apiFetch('/monitor/metricas-actuales'); renderUrlsTab(d); } catch(e) { console.warn('URL metrics', e); }
}

function renderUrlsTab(d) {
  const up = d.urls_progress||{};
  const total=up.total_urls||0, proc=up.processed_urls||0, fail=up.fail_urls||0, vuelta=up.vuelta_actual||0;
  const lastUrl=up.last_url||'', pct=total>0?(proc/total*100):0, upm=d.velocidad_scraping||0;
  const etaSecs = upm>0 ? ((total-proc)/upm)*60 : 0;

  setText('url-total', fmt(total));
  setText('url-completed-today', fmt(proc));
  setText('url-workers-active', d.scrapers_generales_activos??'—');
  setText('url-vueltas', fmt(vuelta));
  setText('url-min-global', upm.toFixed(2)+'/min');
  setText('url-errors-global', fmt(fail));

  const tbody = $id('url-providers-tbody');
  if (tbody) {
    const domain = lastUrl ? extractDomain(lastUrl) : 'carrefour.es';
    tbody.innerHTML = `<tr>
      <td><strong>${esc(domain)}</strong></td>
      <td>${fmt(total)}</td>
      <td><strong style="color:#1565c0">${fmt(proc)}</strong> <span class="ks-muted">/ ${fmt(total)}</span></td>
      <td>${fmt(total-proc)}</td>
      <td><span class="badge badge-red">${fmt(fail)}</span></td>
      <td>
        <div style="background:#e2e8f0;border-radius:999px;height:8px;overflow:hidden"><div style="width:${pct.toFixed(1)}%;height:8px;background:#1976d2;border-radius:999px;transition:width .4s"></div></div>
        <span class="ks-muted" style="font-size:.7rem">${pct.toFixed(1)}%</span>
      </td>
      <td>${d.scrapers_generales_activos??'—'}</td>
      <td>${upm>0?(60/upm).toFixed(1)+'s':'—'}</td>
      <td>${upm.toFixed(2)}/min</td>
      <td style="font-size:.72rem;color:#546e7a;max-width:140px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(lastUrl)}">${esc(lastUrl.replace(/^https?:\/\//,'').substring(0,45)||'—')}</td>
    </tr>
    <tr style="background:#f9fafb;font-size:.77rem">
      <td colspan="4">⏱️ <strong>ETA:</strong> ${formatEta(etaSecs)} &nbsp; Vuelta: <strong>${vuelta}</strong></td>
      <td colspan="6">Actualizado: <strong>${ago(up.updated_at)}</strong></td>
    </tr>`;
  }
  const wc = $id('url-workers-count');
  if (wc) wc.textContent = devicesList.length + ' worker(s)';
}

async function loadDevices() {
  try {
    let devs;
    try { devs = await apiFetch('/monitor/devices'); }
    catch { devs = await apiFetch('/monitor/devices-public'); }
    devicesList = devs;
    await _loadProviders(); // precargar proveedores para renderWorkerCards
    renderWorkerCards(devs);
  } catch(e) {
    const g = $id('url-workers-grid');
    if (g) g.innerHTML = `<span class="ks-muted">Error cargando workers: ${esc(e.message)}</span>`;
  }
}

function renderWorkerCards(devs) {
  const grid = $id('url-workers-grid'); if (!grid) return;
  if (!devs?.length) { grid.innerHTML = '<span class="ks-muted">Sin workers registrados</span>'; return; }
  const provs = _availableProviders; // ya cargados si loadDevices los precargó
  grid.innerHTML = devs.map(dev => {
    const lhb = dev.last_heartbeat;
    const online = lhb && (Date.now() - new Date(lhb.includes('Z')?lhb:lhb+'Z').getTime()) < 120000;
    const cpu = dev.cpu_percent!=null ? Number(dev.cpu_percent).toFixed(1)+'%' : '—';
    const ram = dev.ram_percent!=null ? Number(dev.ram_percent).toFixed(1)+'%' : '—';
    const cpuC = dev.cpu_percent>85?'#dc2626':dev.cpu_percent>65?'#d97706':'#16a34a';
    const ramC = dev.ram_percent>85?'#dc2626':dev.ram_percent>65?'#d97706':'#16a34a';
    const prof = dev.automation_profile || 'manual';
    const isManual = prof === 'manual' || prof === 'apagado';
    const normalMax = dev.normal_capacity_max || 24;
    const amazonMax = dev.amazon_capacity_max || 12;
    const modeOpts = ['off','normal','amazon','both'].map(m =>
      `<option value="${m}"${dev.mode===m?' selected':''}>${m}</option>`).join('');
    const profOpts = ['apagado','manual','ligero','medio','alto','extremo'].map(p =>
      `<option value="${p}"${prof===p?' selected':''}>${p}</option>`).join('');

    // Orden URLs
    const parsed = _parseUrlOrder(dev.url_order);
    const urlOrderOpts = ['mixto','proveedor','personalizado'].map(o =>
      `<option value="${o}"${parsed.base===o?' selected':''}>${o.charAt(0).toUpperCase()+o.slice(1)}</option>`).join('');
    const provOpts = ['todos',...provs].map(p => `<option value="${esc(p)}"${p===parsed.value?' selected':''}>${esc(p)}</option>`).join('');
    const provSubSel = parsed.base==='proveedor'
      ? `<select style="padding:2px 4px;border:1px solid #cdd5e0;border-radius:4px;font-size:.74rem;margin-left:3px"
           onchange="patchDeviceUrlOrder('${esc(dev.id)}','proveedor:'+this.value,this.closest('.worker-card'))">${provOpts}</select>`
      : '';
    // Personalizado: N dropdowns según normal_concurrency
    const customCount = dev.normal_concurrency || 1;
    const customAssigned = Array.isArray(parsed.value) ? parsed.value : [];
    const customSelects = parsed.base==='personalizado'
      ? `<div class="wc-custom-order" style="display:flex;flex-wrap:wrap;gap:.3rem;margin-top:.3rem">` +
        Array.from({length: customCount}, (_, i) => {
          const pOpts = ['todos',...provs].map(p=>`<option value="${esc(p)}"${p===(customAssigned[i]||'todos')?' selected':''}>${esc(p)}</option>`).join('');
          return `<label style="font-size:.72rem;color:var(--tm)">S${i+1}:<select style="padding:1px 3px;border:1px solid #cdd5e0;border-radius:3px;font-size:.72rem;margin-left:2px"
            data-scraper-idx="${i}" onchange="patchDeviceCustomOrder('${esc(dev.id)}',this.closest('.worker-card'))">${pOpts}</select></label>`;
        }).join('') + `</div>`
      : '';

    return `<div class="worker-card ${online?'active':'idle'}">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:.4rem">
        <span style="font-size:.8rem;font-weight:700">${esc(dev.name||dev.id)}</span>
        <div style="display:flex;gap:.3rem;align-items:center">
          <button class="btn btn-xs btn-nav" onclick="openWorkerDetail('${esc(dev.id)}','${esc(dev.name||dev.id)}')">Detalle</button>
          <button class="btn btn-xs btn-nav" onclick="openPortableDownload('${esc(dev.id)}','${esc(dev.name||dev.id)}')" title="Descargar worker portable Windows">⬇ Win</button>
          <span class="badge ${online?'badge-green':'badge-gray'}">${online?'Online':'Offline'}</span>
        </div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:.2rem;font-size:.72rem;color:#546e7a;margin-bottom:.5rem">
        <div>CPU: <strong style="color:${cpuC}">${cpu}</strong></div>
        <div>RAM: <strong style="color:${ramC}">${ram}</strong></div>
        <div>Scrapers activos: <strong>${dev.active_normal_scrapers??'—'}</strong></div>
        <div>Amazon activos: <strong>${dev.active_amazon_scrapers??'—'}</strong></div>
        <div style="grid-column:span 2">Últ: <strong>${ago(lhb)}</strong></div>
      </div>
      <div style="display:flex;align-items:center;gap:.5rem;flex-wrap:wrap;margin-bottom:.35rem">
        <label style="font-size:.74rem;font-weight:700;color:var(--tm);display:flex;align-items:center;gap:.3rem">Modo:
          <select style="padding:2px 4px;border:1px solid #cdd5e0;border-radius:4px;font-size:.74rem"
            onchange="patchDevice('${esc(dev.id)}','mode',this.value)">${modeOpts}</select>
        </label>
        <label style="font-size:.74rem;font-weight:700;color:var(--tm);display:flex;align-items:center;gap:.3rem">Auto:
          <select style="padding:2px 4px;border:1px solid #cdd5e0;border-radius:4px;font-size:.74rem"
            onchange="patchDeviceProfile('${esc(dev.id)}',this.value,this.closest('.worker-card'))">${profOpts}</select>
        </label>
      </div>
      <div class="wc-manual-inputs" style="display:${isManual?'flex':'none'};align-items:center;gap:.6rem;font-size:.76rem;flex-wrap:wrap;margin-bottom:.35rem">
        <label>Scrapers: <input type="number" min="0" max="${normalMax}" value="${dev.normal_concurrency??1}"
          style="width:52px;padding:2px 4px;border:1px solid #cdd5e0;border-radius:4px;font-size:.76rem;margin-left:3px"
          onchange="patchDevice('${esc(dev.id)}','normal_concurrency',+this.value)"></label>
        <label>Amazon: <input type="number" min="1" max="${amazonMax}" value="${dev.amazon_processes??1}"
          style="width:52px;padding:2px 4px;border:1px solid #cdd5e0;border-radius:4px;font-size:.76rem;margin-left:3px"
          onchange="patchDevice('${esc(dev.id)}','amazon_processes',+this.value)"></label>
      </div>
      <div style="display:flex;align-items:center;flex-wrap:wrap;gap:.3rem;border-top:1px solid #e8edf4;padding-top:.35rem;margin-top:.1rem">
        <label style="font-size:.74rem;font-weight:700;color:var(--tm);display:flex;align-items:center;gap:.3rem">Orden URLs:
          <select style="padding:2px 4px;border:1px solid #cdd5e0;border-radius:4px;font-size:.74rem"
            onchange="patchDeviceUrlOrder('${esc(dev.id)}',this.value,this.closest('.worker-card'))">${urlOrderOpts}</select>
        </label>
        ${provSubSel}
      </div>
      ${customSelects}
    </div>`;
  }).join('');
}

// ── Worker portable Windows ──────────────────────────────────────────────────

let _portableDeviceId = null;
let _portableBaseReady = null; // null=no verificado, true/false

async function _checkPortableBase() {
  if (_portableBaseReady !== null) return _portableBaseReady;
  try {
    const s = await apiFetch('/worker-portable/status');
    _portableBaseReady = s.ready === true;
  } catch { _portableBaseReady = false; }
  return _portableBaseReady;
}

async function _openPortableModal(deviceId, deviceName, skipForm) {
  // skipForm=true → el device ya existe, ir directo al paso de clave (con regen)
  _portableDeviceId = deviceId || null;
  const form = $id('create-device-step-form');
  const keyStep = $id('create-device-step-key');
  const titleEl = $id('modal-create-device')?.querySelector('h3');
  const inp = $id('create-device-name');

  if (skipForm) {
    if (titleEl) titleEl.textContent = `Worker Portable: ${deviceName}`;
    if (form) form.style.display = 'none';
    // Solo mostrar el paso de clave con info del device — el regen lo hace el botón de descarga
    const keyDisplay = $id('create-device-key-display');
    if (keyDisplay) keyDisplay.textContent = '(se genera al descargar)';
    const ready = await _checkPortableBase();
    const portSec = $id('create-device-portable-section');
    const noPort = $id('create-device-no-portable');
    if (portSec) portSec.style.display = ready ? '' : 'none';
    if (noPort) noPort.style.display = ready ? 'none' : '';
    if (keyStep) keyStep.style.display = '';
  } else {
    if (titleEl) titleEl.textContent = 'Nuevo Worker';
    if (inp) inp.value = '';
    if (form) form.style.display = '';
    if (keyStep) keyStep.style.display = 'none';
  }
  const m = $id('modal-create-device'); if (m) m.style.display = 'flex';
}

window.openCreateDeviceModal = function() { _openPortableModal(null, '', false); };

window.submitCreateDevice = async function() {
  const nameEl = $id('create-device-name');
  const name = nameEl?.value?.trim();
  if (!name) { showToast('Escribe un nombre para el worker'); return; }
  try {
    const res = await apiFetch('/monitor/devices', {method:'POST', body:JSON.stringify({name})});
    _portableDeviceId = res.device?.id;
    const keyDisplay = $id('create-device-key-display');
    if (keyDisplay) keyDisplay.textContent = res.access_key || '';

    const ready = await _checkPortableBase();
    const portSec = $id('create-device-portable-section');
    const noPort = $id('create-device-no-portable');
    if (portSec) portSec.style.display = ready ? '' : 'none';
    if (noPort) noPort.style.display = ready ? 'none' : '';

    const form = $id('create-device-step-form');
    const keyStep = $id('create-device-step-key');
    if (form) form.style.display = 'none';
    if (keyStep) keyStep.style.display = '';
  } catch(e) { showToast('Error creando worker: ' + e.message); }
};

window.copyDeviceKey = function() {
  const k = $id('create-device-key-display')?.textContent;
  if (k) { navigator.clipboard.writeText(k).then(() => showToast('Clave copiada')); }
};

window.downloadPortableNew = async function() {
  if (!_portableDeviceId) return;
  const btn = $id('btn-download-portable-new');
  if (btn) { btn.disabled = true; btn.textContent = '⏳ Preparando ZIP…'; }
  try {
    await _triggerPortableDownload(_portableDeviceId);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '⬇ Descargar Worker Portable Windows (.zip ~240MB)'; }
  }
};

window.openPortableDownload = async function(deviceId, deviceName) {
  const ready = await _checkPortableBase();
  if (!ready) {
    showToast('ZIP base no generado. Ejecuta build_worker_win_portable.sh en el servidor.');
    return;
  }
  await _openPortableModal(deviceId, deviceName, true);
};

async function _triggerPortableDownload(deviceId) {
  try {
    const token = localStorage.getItem('bp_token');
    const authHeaders = token ? {Authorization: `Bearer ${token}`, 'Content-Type': 'application/json'} : {'Content-Type': 'application/json'};

    // Siempre regen justo antes para garantizar que hay clave válida
    showToast('Generando clave y preparando ZIP…');
    const regenResp = await fetch(`${API}/worker-portable/regen/${deviceId}`, {method: 'POST', headers: authHeaders});
    if (!regenResp.ok) {
      showToast('Error regenerando clave: ' + regenResp.statusText);
      return;
    }

    const url = `${API}/worker-portable/download/${deviceId}`;
    const resp = await fetch(url, {headers: authHeaders});
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({detail: resp.statusText}));
      showToast(err.detail || 'Error descargando portable');
      return;
    }
    const blob = await resp.blob();
    const cd = resp.headers.get('Content-Disposition') || '';
    const fnMatch = cd.match(/filename="([^"]+)"/);
    const filename = fnMatch ? fnMatch[1] : `worker-portable.zip`;
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(a.href);
    showToast('Descarga iniciada');
  } catch(e) { showToast('Error: ' + e.message); }
}

window.checkPortableStatus = async function() {
  const badge = $id('portable-status-badge');
  if (badge) badge.textContent = 'Comprobando…';
  _portableBaseReady = null;
  try {
    const s = await apiFetch('/worker-portable/status');
    _portableBaseReady = s.ready === true;
    if (badge) badge.innerHTML = s.ready
      ? `<span style="color:#16a34a">ZIP listo (${s.size_mb} MB) — actualizado ${ago(s.modified_at)}</span>`
      : `<span style="color:#dc2626">ZIP no generado</span>`;
  } catch(e) {
    _portableBaseReady = false;
    if (badge) badge.innerHTML = `<span style="color:#dc2626">Error: ${esc(e.message)}</span>`;
  }
};

window.updatePortableCode = async function() {
  const btn = $id('btn-portable-update-code');
  const log = $id('portable-update-log');
  if (btn) { btn.disabled = true; btn.textContent = '⏳ Actualizando…'; }
  if (log) { log.style.display = 'none'; }
  try {
    const res = await apiFetch('/worker-portable/update-code', {method: 'POST'});
    _portableBaseReady = null; // forzar re-check
    if (log) {
      log.style.display = '';
      log.innerHTML = `ZIP base: ${res.base_zip_mb} MB &nbsp;·&nbsp; ZIP código: ${res.code_zip_kb} KB &nbsp;·&nbsp; rev <code>${res.revision}</code> &nbsp;·&nbsp; ${new Date(res.updated_at).toLocaleTimeString()}<br><small style="color:#6b7280">Los workers portables se auto-actualizarán al próximo arranque.</small>`;
    }
    showToast('Código publicado — workers se actualizarán automáticamente');
    window.checkPortableStatus();
  } catch(e) {
    if (log) { log.style.display = ''; log.style.background = '#fef2f2'; log.style.borderColor = '#fca5a5'; log.style.color = '#991b1b'; log.textContent = 'Error: ' + e.message; }
    showToast('Error actualizando código: ' + e.message);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '⬆ Subir código actual al ZIP'; }
  }
};

// ─────────────────────────────────────────────────────────────────────────────

window.patchDevice = async function(id, field, val) {
  try { await apiFetch(`/monitor/devices/${id}`, {method:'PATCH', body:JSON.stringify({[field]:val})}); showToast('Worker actualizado'); setTimeout(loadDevices,600); }
  catch(e) { alert('Error: '+e.message); }
};

window.patchDeviceProfile = async function(id, val, card) {
  try {
    await apiFetch(`/monitor/devices/${id}`, {method:'PATCH', body:JSON.stringify({automation_profile: val})});
    showToast('Perfil → ' + val);
    // Toggle manual inputs visibility inline without full reload
    const isManual = val === 'manual' || val === 'apagado';
    const box = card?.querySelector('.wc-manual-inputs');
    if (box) box.style.display = isManual ? 'flex' : 'none';
    setTimeout(loadDevices, 600);
  } catch(e) { alert('Error: '+e.message); }
};

window.patchDeviceUrlOrder = async function(id, val, card) {
  // val: "mixto" | "proveedor" | "proveedor:carrefour.es" | "personalizado"
  // Si es solo "proveedor" (sin sub-valor) muestra el sub-select pero no hace PATCH todavía
  if (val === 'proveedor') {
    // Cargar proveedores y mostrar sub-select en la card
    const provs = await _loadProviders();
    const provRow = card?.querySelector('.wc-prov-subsel');
    if (!provRow) {
      // Insertar sub-select inline después del select principal
      const orderRow = card?.querySelector('[data-url-order-row]');
      if (orderRow) {
        const sub = document.createElement('select');
        sub.className = 'wc-prov-subsel';
        sub.style.cssText = 'padding:2px 4px;border:1px solid #cdd5e0;border-radius:4px;font-size:.74rem;margin-left:3px';
        sub.innerHTML = provs.map(p=>`<option value="${esc(p)}">${esc(p)}</option>`).join('');
        sub.addEventListener('change', () => patchDeviceUrlOrder(id, 'proveedor:'+sub.value, card));
        orderRow.appendChild(sub);
      }
    }
    return;
  }
  if (val === 'personalizado') {
    // Hacer PATCH con valor actual vacío y recargar para mostrar dropdowns
    await apiFetch(`/monitor/devices/${id}`, {method:'PATCH', body:JSON.stringify({url_order: 'personalizado:[]'})});
    showToast('Orden → Personalizado'); setTimeout(loadDevices, 400);
    return;
  }
  try {
    await apiFetch(`/monitor/devices/${id}`, {method:'PATCH', body:JSON.stringify({url_order: val})});
    showToast('Orden URLs → ' + val.replace('proveedor:',''));
    setTimeout(loadDevices, 400);
  } catch(e) { alert('Error: '+e.message); }
};

window.patchDeviceCustomOrder = async function(id, card) {
  const sels = card?.querySelectorAll('[data-scraper-idx]');
  if (!sels) return;
  const assignment = [...sels].map(s => s.value);
  try {
    await apiFetch(`/monitor/devices/${id}`, {method:'PATCH', body:JSON.stringify({url_order: 'personalizado:' + JSON.stringify(assignment)})});
    showToast('Asignación personalizada guardada');
  } catch(e) { alert('Error: '+e.message); }
};

// ── WORKER DETAIL MODAL ──────────────────────────────────────
let _workerDetailId = null;
let _workerDetailInterval = null;

window.openWorkerDetail = function(deviceId, deviceName) {
  _workerDetailId = deviceId;
  const modal = $id('modal-worker-detail');
  if (!modal) return;
  setText('wd-title', deviceName);
  $id('wd-status-bar').innerHTML = '<span class="ks-muted">Cargando...</span>';
  $id('wd-scrapers-list').innerHTML = '<span class="ks-muted">Cargando...</span>';
  $id('wd-amazon-list').innerHTML = '<span class="ks-muted">Cargando...</span>';
  $id('wd-config').innerHTML = '<span class="ks-muted">Cargando...</span>';
  $id('wd-recent-urls').innerHTML = '<span class="ks-muted">Cargando...</span>';
  modal.style.display = 'flex';
  refreshWorkerDetail();
  if (_workerDetailInterval) clearInterval(_workerDetailInterval);
  _workerDetailInterval = setInterval(refreshWorkerDetail, 3000);
};

window.refreshWorkerDetail = async function() {
  if (!_workerDetailId) return;
  const modal = $id('modal-worker-detail');
  if (!modal || modal.style.display === 'none') {
    clearInterval(_workerDetailInterval); _workerDetailInterval = null; return;
  }
  try {
    const [devs, metrics, live] = await Promise.all([
      apiFetch('/monitor/devices').catch(() => apiFetch('/monitor/devices-public')),
      apiFetch('/monitor/metricas-actuales').catch(() => ({})),
      apiFetch('/monitor/scraping-live').catch(() => ({providers:[]})),
    ]);
    const dev = (devs||[]).find(d => d.id === _workerDetailId || d.name === _workerDetailId);
    if (!dev) { $id('wd-status-bar').innerHTML = '<span style="color:var(--d)">Worker no encontrado</span>'; return; }

    const lhb = dev.last_heartbeat;
    const online = lhb && (Date.now() - new Date(lhb.includes('Z')?lhb:lhb+'Z').getTime()) < 120000;
    const cpu = dev.cpu_percent != null ? Number(dev.cpu_percent).toFixed(1) : '—';
    const ram = dev.ram_percent != null ? Number(dev.ram_percent).toFixed(1) : '—';
    const cpuC = dev.cpu_percent > 85 ? '#dc2626' : dev.cpu_percent > 65 ? '#d97706' : '#16a34a';
    const ramC = dev.ram_percent > 85 ? '#dc2626' : dev.ram_percent > 65 ? '#d97706' : '#16a34a';

    // Barra de estado
    $id('wd-status-bar').innerHTML = `
      <span class="badge ${online?'badge-green':'badge-gray'}">${online?'Online':'Offline'}</span>
      <span style="font-size:.78rem;background:#f1f5f9;padding:.2rem .5rem;border-radius:5px">CPU: <strong style="color:${cpuC}">${cpu}%</strong></span>
      <span style="font-size:.78rem;background:#f1f5f9;padding:.2rem .5rem;border-radius:5px">RAM: <strong style="color:${ramC}">${ram}%</strong></span>
      <span style="font-size:.78rem;background:#f1f5f9;padding:.2rem .5rem;border-radius:5px">Modo: <strong>${esc(dev.mode||'—')}</strong></span>
      <span style="font-size:.78rem;background:#f1f5f9;padding:.2rem .5rem;border-radius:5px">Auto: <strong>${esc(dev.automation_profile||'manual')}</strong></span>
      <span style="font-size:.78rem;color:var(--tm)">Últ. heartbeat: ${ago(lhb)}</span>`;

    // Scrapers activos (de la fuente live)
    const isLocal = dev.name === 'Local' || dev.is_local;
    const normalCount = dev.active_normal_scrapers ?? (isLocal ? (metrics.scrapers_generales_activos || 0) : 0);
    const amazonCount = dev.active_amazon_scrapers ?? (isLocal ? (metrics.scrapers_amazon_activos || 0) : 0);
    const normalMax = dev.normal_concurrency || dev.normal_capacity_max || 1;
    const amazonMax = dev.amazon_processes || dev.amazon_capacity_max || 1;

    const _renderScraperBar = (active, max, label, color) => {
      const pct = max > 0 ? Math.min(100, active / max * 100) : 0;
      return `<div style="margin-bottom:.4rem">
        <div style="display:flex;justify-content:space-between;font-size:.74rem;margin-bottom:.15rem">
          <span>${label}</span><span style="font-weight:700;color:${color}">${active} / ${max}</span>
        </div>
        <div style="background:#f1f5f9;border-radius:999px;height:8px;overflow:hidden">
          <div style="width:${pct.toFixed(0)}%;height:8px;background:${color};border-radius:999px;transition:width .4s"></div>
        </div>
      </div>`;
    };

    // Proveedores que está scrapeando (de live)
    const liveProviders = (live.providers || []);
    const activeProviders = liveProviders.filter(p => (p.urls||[]).some(u => {
      const ms = u.fecha ? Date.now() - new Date(u.fecha+(u.fecha.includes('Z')?'':'Z')).getTime() : 99999999;
      return ms < 120000;
    }));

    const scraperProvList = activeProviders.length
      ? activeProviders.map(p => `<div style="font-size:.73rem;padding:.15rem .3rem;background:#e3f2fd;border-radius:4px;display:inline-block;margin:.1rem">${esc(p.domain)}</div>`).join('')
      : '<span style="font-size:.73rem;color:var(--tm)">Sin proveedores activos detectados</span>';

    $id('wd-scrapers-list').innerHTML =
      _renderScraperBar(normalCount, normalMax, 'Scrapers activos', '#1976d2') +
      `<div style="margin-top:.3rem;font-size:.73rem;color:var(--tm)">Proveedores:</div>` +
      `<div style="margin-top:.2rem">${scraperProvList}</div>`;

    $id('wd-amazon-list').innerHTML =
      _renderScraperBar(amazonCount, amazonMax, 'Comparadores activos', '#f57c00') +
      `<div style="font-size:.73rem;color:var(--tm);margin-top:.25rem">
        Comparaciones (15m): <strong>${metrics.comparaciones_ultimos_15m ?? '—'}</strong>
      </div>`;

    // Config del device
    const urlOrder = dev.url_order || 'mixto';
    $id('wd-config').innerHTML = `
      <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:.4rem;font-size:.76rem">
        <div><span style="color:var(--tm)">Scrapers config:</span> <strong>${dev.normal_concurrency ?? '—'}</strong></div>
        <div><span style="color:var(--tm)">Amazon config:</span> <strong>${dev.amazon_processes ?? '—'}</strong></div>
        <div><span style="color:var(--tm)">Orden URLs:</span> <strong>${esc(urlOrder)}</strong></div>
        <div><span style="color:var(--tm)">Cap. normal max:</span> <strong>${dev.normal_capacity_max ?? '—'}</strong></div>
        <div><span style="color:var(--tm)">Cap. Amazon max:</span> <strong>${dev.amazon_capacity_max ?? '—'}</strong></div>
        <div><span style="color:var(--tm)">Versión:</span> <strong style="font-size:.7rem">${esc(dev.runtime_version||dev.worker_version||'—')}</strong></div>
      </div>`;

    // URLs recientes del live (del proveedor más activo de este worker)
    const recentUrls = liveProviders.flatMap(p => (p.urls||[]).map(u => ({...u, domain:p.domain})))
      .filter(u => u.fecha)
      .sort((a,b) => new Date(b.fecha) - new Date(a.fecha))
      .slice(0, 12);

    $id('wd-recent-urls').innerHTML = recentUrls.length ? recentUrls.map(u => {
      const ok = u.estado === 'completado';
      const fail = u.estado === 'fallido';
      const ms = Date.now() - new Date(u.fecha+(u.fecha.includes('Z')?'':'Z')).getTime();
      const timeStr = ms < 60000 ? `hace ${Math.round(ms/1000)}s` : `hace ${Math.round(ms/60000)}m`;
      const shortUrl = u.url.replace(/^https?:\/\/(www\.)?/,'').substring(0,70);
      return `<div style="display:flex;align-items:center;gap:.4rem;padding:.22rem 0;border-bottom:1px solid #f0f4f8;font-size:.72rem">
        <span style="width:8px;height:8px;border-radius:50%;flex-shrink:0;background:${ok?'#16a34a':fail?'#dc2626':'#d97706'}"></span>
        <span style="font-size:.68rem;background:#e3f2fd;padding:1px 5px;border-radius:3px;flex-shrink:0">${esc(u.domain)}</span>
        <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#334155" title="${esc(u.url)}">${esc(shortUrl)}</span>
        <span style="flex-shrink:0;color:#94a3b8;font-size:.68rem">${timeStr}</span>
        <span style="flex-shrink:0;font-size:.68rem;color:${ok?'#16a34a':fail?'#dc2626':'#d97706'}">${esc(u.estado)}</span>
      </div>`;
    }).join('') : '<span class="ks-muted">Sin actividad reciente en los últimos 2 minutos</span>';

    setText('wd-updated', 'Actualizado ' + new Date().toLocaleTimeString('es-ES'));
  } catch(e) {
    $id('wd-status-bar').innerHTML = `<span style="color:var(--d)">Error: ${esc(e.message)}</span>`;
  }
};

// Limpiar intervalo al cerrar modal
const _origCloseModal = window.closeModal;
window.closeModal = function(id) {
  if (id === 'modal-worker-detail') {
    clearInterval(_workerDetailInterval); _workerDetailInterval = null; _workerDetailId = null;
  }
  if (_origCloseModal) _origCloseModal(id);
  else { const m = $id(id); if (m) m.style.display = 'none'; }
};

// ── USERS ────────────────────────────────────────────────────
let usersList = [];
function startUsers() { loadAdvUsers(); }

let _usersOverview = {};

window.loadAdvUsers = async function() {
  const tbody = $id('adv-users-tbody');
  const days = parseInt($id('users-tracking-days')?.value||'30');
  if (tbody) tbody.innerHTML = `<tr><td colspan="10" class="ks-muted" style="text-align:center;padding:.75rem">Cargando...</td></tr>`;
  try {
    const [users, overview] = await Promise.all([
      apiFetch('/admin/users'),
      apiFetch(`/analytics/users-overview?days=${days}`).catch(()=>[]),
    ]);
    usersList = users;
    _usersOverview = {};
    (overview||[]).forEach(r => { _usersOverview[r.user_id] = r; });
    renderAdvUsers(usersList);
  } catch(e) {
    if (tbody) tbody.innerHTML = `<tr><td colspan="10" style="color:var(--d);text-align:center;padding:.75rem">${esc(e.message)}</td></tr>`;
  }
};

window.advUsersFilter = function() {
  const q = ($id('adv-users-search')?.value||'').toLowerCase();
  const st = $id('adv-users-status')?.value||'';
  renderAdvUsers(usersList.filter(u => {
    const mq = !q || (u.email+' '+(u.username||'')).toLowerCase().includes(q);
    const ms = !st || (st==='active'&&u.is_active) || (st==='blocked'&&!u.is_active);
    return mq && ms;
  }));
};

function _fmtDuration(s) {
  if (!s) return '—';
  if (s < 60) return s+'s';
  if (s < 3600) return Math.floor(s/60)+'m '+Math.round(s%60)+'s';
  return Math.floor(s/3600)+'h '+Math.floor((s%3600)/60)+'m';
}

function renderAdvUsers(users) {
  const tbody = $id('adv-users-tbody'); if (!tbody) return;
  if (!users.length) { tbody.innerHTML='<tr><td colspan="10" class="ks-muted" style="text-align:center;padding:1rem">Sin usuarios</td></tr>'; return; }
  tbody.innerHTML = users.map(u => {
    const ov = _usersOverview[u.id] || {};
    const lastAct = ov.last_activity ? ago(ov.last_activity) : '<span class="ks-muted">—</span>';
    const favTab = ov.fav_tab ? `<span class="badge badge-info">${esc(ov.fav_tab)}</span>` : '<span class="ks-muted">—</span>';
    const timePanel = ov.total_time_s ? _fmtDuration(ov.total_time_s) : '<span class="ks-muted">—</span>';
    const seen = ov.products_seen != null ? fmt(ov.products_seen) : '—';
    const pending = ov.products_pending != null ? `<span style="color:${ov.products_pending>100?'#e53935':'#43a047'}">${fmt(ov.products_pending)}</span>` : '—';
    return `<tr>
      <td><strong>${esc(u.username||'—')}</strong></td>
      <td style="font-size:.77rem;color:#546e7a">${esc(u.email)}</td>
      <td><span class="badge badge-info">${esc(u.plan||'—')}</span></td>
      <td>${u.is_active?'<span class="badge badge-green">Activo</span>':'<span class="badge badge-red">Bloqueado</span>'} ${u.is_superuser?'<span class="badge badge-blue">Admin</span>':'<span class="badge badge-gray">'+esc(u.role||'usuario')+'</span>'}</td>
      <td style="font-size:.73rem">${lastAct}</td>
      <td style="font-size:.73rem">${favTab}</td>
      <td style="font-size:.73rem">${timePanel}</td>
      <td style="font-size:.73rem;text-align:center">${seen}</td>
      <td style="font-size:.73rem;text-align:center">${pending}</td>
      <td><div style="display:flex;gap:.25rem;flex-wrap:wrap">
        <button class="btn btn-xs btn-nav" onclick="openUserTracking(${u.id},'${esc(u.username||u.email)}')">📊</button>
        <button class="btn btn-xs btn-primary" onclick="openEditModal(${u.id})">✏️</button>
        <button class="btn btn-xs btn-nav" onclick="openPassModal(${u.id})">🔑</button>
        <button class="btn btn-xs ${u.is_active?'btn-warning':'btn-success'}" onclick="toggleBlock(${u.id},${u.is_active})">${u.is_active?'🚫':'✅'}</button>
        <button class="btn btn-xs btn-nav" onclick="giftDays(${u.id},'${esc(u.email)}')">🎁</button>
        <button class="btn btn-xs btn-danger" onclick="deleteUser(${u.id},'${esc(u.email)}')">🗑️</button>
      </div></td>
    </tr>`;
  }).join('');
}

window.openUserTracking = async function(userId, username) {
  const modal = $id('modal-user-tracking');
  const body = $id('ut-body');
  const label = $id('ut-username');
  if (!modal||!body) return;
  if (label) label.textContent = username;
  body.innerHTML = '<span class="ks-muted">Cargando...</span>';
  modal.style.display = 'flex';
  const days = parseInt($id('users-tracking-days')?.value||'30');
  try {
    const d = await apiFetch(`/analytics/user/${userId}?days=${days}`);
    const tabColors = {monitor:'#1976d2',webs:'#0d47a1',urls:'#00897b',users:'#7b1fa2',panel:'#546e7a',ceo:'#e65100',logs:'#37474f',backup:'#558b2f',recursos:'#4527a0',cupones:'#ad1457',planes:'#1565c0',roles:'#4e342e'};
    const tabTimeMap = {};
    (d.avg_time_per_tab||d.tab_time||[]).forEach(r=>{ tabTimeMap[r.tab]=r.total_s||r.avg_s||0; });

    const tabRows = (d.tab_visits||[]).map(r=>`
      <tr>
        <td><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${tabColors[r.tab]||'#90a4ae'};margin-right:5px"></span>${esc(r.tab)}</td>
        <td style="text-align:center">${r.visits}</td>
        <td style="text-align:center">${_fmtDuration(tabTimeMap[r.tab]||0)}</td>
      </tr>`).join('') || '<tr><td colspan="3" class="ks-muted">Sin datos</td></tr>';

    const provRows = (d.products_by_provider||[]).map(r=>`
      <div style="display:flex;align-items:center;gap:.4rem;margin-bottom:.3rem">
        <span style="font-size:.76rem;min-width:90px">${esc(r.proveedor)}</span>
        <div style="flex:1;background:#e3f2fd;border-radius:3px;height:8px">
          <div style="width:${d.total_seen>0?(r.seen/d.total_seen*100).toFixed(1):0}%;height:8px;background:#1976d2;border-radius:3px"></div>
        </div>
        <span style="font-size:.72rem;color:#546e7a;min-width:30px;text-align:right">${r.seen}</span>
      </div>`).join('') || '<span class="ks-muted">Sin datos</span>';

    const cfg = d.config || {};
    const cfgHtml = `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:.35rem;font-size:.77rem">
        <div><b>Plan:</b> <span class="badge badge-info">${esc(cfg.plan||'—')}</span></div>
        <div><b>Rol:</b> ${esc(cfg.role||'—')}</div>
        <div><b>País:</b> ${esc(cfg.country||'—')}</div>
        <div><b>Cuenta Amazon:</b> ${esc(cfg.seller_account_name||'—')}</div>
        <div><b>Comisión extra:</b> ${cfg.amazon_extra_commission?'Sí':'No'}</div>
        <div><b>API keys activas:</b> ${cfg.api_keys_active||0}</div>
        <div><b>Facturación config.:</b> ${cfg.billing_configured?'Sí':'No'}</div>
        <div><b>Registro:</b> ${cfg.created_at?ago(cfg.created_at):'—'}</div>
      </div>`;

    const actionsHtml = (d.actions||[]).slice(0,10).map(a=>`
      <div style="display:flex;align-items:center;gap:.4rem;margin-bottom:.25rem;font-size:.75rem">
        <span style="color:#90a4ae;min-width:75px">${ago(a.ts)}</span>
        <span class="badge badge-gray">${esc(a.action)}</span>
        ${a.extra?`<span style="color:#546e7a">${esc(JSON.stringify(a.extra))}</span>`:''}
      </div>`).join('') || '<span class="ks-muted">Sin acciones</span>';

    const salesHtml = d.sales_count!=null ? `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:.4rem;font-size:.77rem">
        <div style="background:#e8f5e9;padding:.45rem;border-radius:5px;text-align:center">
          <div style="font-size:1.2rem;font-weight:700;color:#2e7d32">${fmt(d.sales_count)}</div>
          <div class="ks-muted">Liquidaciones</div>
          <div style="font-size:.82rem;color:#2e7d32">${d.sales_total!=null?d.sales_total.toFixed(2)+'€':'—'}</div>
        </div>
        <div style="background:#fce4ec;padding:.45rem;border-radius:5px;text-align:center">
          <div style="font-size:1.2rem;font-weight:700;color:#c62828">${fmt(d.losses_count)}</div>
          <div class="ks-muted">Gastos</div>
          <div style="font-size:.82rem;color:#c62828">${d.losses_total!=null?Math.abs(d.losses_total).toFixed(2)+'€':'—'}</div>
        </div>
      </div>` : '<span class="ks-muted">Sin datos contables</span>';

    body.innerHTML = `
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:.85rem">
        <div>
          <h4 style="font-size:.8rem;color:var(--p);margin:.0 0 .4rem">Actividad por tab</h4>
          <div class="ks-table-wrap" style="max-height:200px;overflow-y:auto">
            <table class="ks-table"><thead><tr><th>Tab</th><th>Visitas</th><th>Tiempo</th></tr></thead><tbody>${tabRows}</tbody></table>
          </div>
        </div>
        <div>
          <h4 style="font-size:.8rem;color:var(--p);margin:0 0 .4rem">Configuración</h4>
          ${cfgHtml}
        </div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:.85rem;margin-top:.7rem">
        <div>
          <h4 style="font-size:.8rem;color:var(--p);margin:0 0 .4rem">Productos por proveedor</h4>
          <div style="font-size:.74rem;color:#546e7a;margin-bottom:.3rem">
            Vistos: <strong>${fmt(d.total_seen)}</strong> / Total: <strong>${fmt(d.total_products)}</strong>
            — Pendientes: <strong style="color:${d.pending_discovery>100?'#e53935':'#43a047'}">${fmt(d.pending_discovery)}</strong>
          </div>
          ${provRows}
        </div>
        <div>
          <h4 style="font-size:.8rem;color:var(--p);margin:0 0 .4rem">Contabilidad</h4>
          ${salesHtml}
        </div>
      </div>
      <div style="margin-top:.7rem">
        <h4 style="font-size:.8rem;color:var(--p);margin:0 0 .4rem">Acciones críticas recientes</h4>
        ${actionsHtml}
      </div>`;
  } catch(e) {
    body.innerHTML = `<span style="color:var(--d)">${esc(e.message)}</span>`;
  }
};

window.openEditModal = function(id) {
  const u = usersList.find(x=>x.id===id); if (!u) return;
  $id('eu-id').value=u.id; $id('eu-username').value=u.username||'';
  $id('eu-role').value=u.role||'usuario'; $id('eu-plan').value=u.plan||'gratis';
  $id('modal-edit-user').style.display='flex';
};
window.openPassModal = function(id) {
  const u = usersList.find(x=>x.id===id);
  $id('cp-id').value=id; $id('cp-label').textContent=u?u.email:'#'+id;
  $id('cp-pass').value=''; $id('modal-change-pass').style.display='flex';
};
window.saveEditUser = async function(e) {
  e.preventDefault(); const id=$id('eu-id').value;
  const newRole=$id('eu-role').value, newPlan=$id('eu-plan').value;
  try {
    await apiFetch(`/admin/users/${id}`, {method:'PATCH', body:JSON.stringify({username:$id('eu-username').value.trim(), role:newRole, plan:newPlan})});
    trackAction('admin_edit_user', {target_id:+id, role:newRole, plan:newPlan});
    closeModal('modal-edit-user'); showToast('Usuario actualizado'); loadAdvUsers();
  } catch(e) { alert('Error: '+e.message); }
};
window.saveChangePass = async function(e) {
  e.preventDefault(); const id=$id('cp-id').value;
  try {
    await apiFetch(`/admin/users/${id}/set-password`, {method:'POST', body:JSON.stringify({password:$id('cp-pass').value})});
    trackAction('admin_change_password', {target_id:+id});
    closeModal('modal-change-pass'); showToast('Contraseña cambiada');
  } catch(e) { alert('Error: '+e.message); }
};
window.toggleBlock = async function(id, active) {
  if (!confirm((active?'Bloquear':'Activar')+' usuario #'+id+'?')) return;
  try {
    await apiFetch(`/admin/users/${id}`, {method:'PATCH', body:JSON.stringify({is_active:!active})});
    trackAction(active?'admin_block_user':'admin_unblock_user', {target_id:+id});
    showToast('Estado actualizado'); loadAdvUsers();
  } catch(e) { alert('Error: '+e.message); }
};
window.giftDays = function(id, email) {
  const days = prompt('¿Cuántos días gratis a '+email+'?', '30');
  if (!days || isNaN(+days)) return;
  showToast('📌 /admin/users/'+id+'/extend-trial pendiente — '+days+' días', 4000);
};
window.deleteUser = async function(id, email) {
  if (!confirm('¿ELIMINAR '+email+' (#'+id+')? No se puede deshacer.')) return;
  try {
    const res = await fetch(API+`/admin/users/${id}`, {method:'DELETE', headers:{Authorization:'Bearer '+TOKEN}});
    if (!res.ok && res.status!==204) throw new Error('HTTP '+res.status);
    trackAction('admin_delete_user', {target_id:+id, email});
    showToast('Usuario eliminado'); loadAdvUsers();
  } catch(e) { alert('Error: '+e.message); }
};

// ── WAITLIST ─────────────────────────────────────────────────
function startWaitlist() { loadWaitlist(); }
window.loadWaitlist = async function() {
  try {
    const d = await apiFetch('/admin/waitlist');
    setText('wl-total', d.total);
    const tbody = $id('wl-tbody');
    if (!tbody) return;
    if (!d.entries?.length) {
      tbody.innerHTML = '<tr><td colspan="7" class="ks-muted" style="text-align:center;padding:1rem">Lista de espera vacía</td></tr>';
      return;
    }
    tbody.innerHTML = d.entries.map(e => `<tr>
      <td>${e.id}</td>
      <td>${esc(e.nombre||'—')}</td>
      <td>${esc(e.email)}</td>
      <td style="font-size:.73rem">${fmtTs(e.created_at)}</td>
      <td class="ks-muted">—</td>
      <td><span class="badge badge-yellow">Pendiente</span></td>
      <td><div style="display:flex;gap:.25rem">
        <button class="btn btn-xs btn-primary" onclick="copyEmail('${esc(e.email)}')">Copiar</button>
      </div></td>
    </tr>`).join('');
  } catch(e) {
    const tbody = $id('wl-tbody');
    if (tbody) tbody.innerHTML = `<tr><td colspan="7" style="color:var(--d);text-align:center;padding:.75rem">${esc(e.message)}</td></tr>`;
  }
};
window.wlFilter = function() {};
window.copyEmail = function(email) { navigator.clipboard.writeText(email).then(()=>showToast('Email copiado: '+email)); };

// ── PANEL (Settings sync) ────────────────────────────────────
function startPanel() { loadPanelSettings(); initPanelNav(); window.checkPortableStatus(); loadFuente(); }

async function loadPanelSettings() {
  try {
    const [ia, backup, billing] = await Promise.all([
      apiFetch('/ia/config').catch(()=>null),
      apiFetch('/admin/backup/settings').catch(()=>null),
      apiFetch('/billing/config').catch(()=>null),
    ]);

    if (ia) {
      const sel = $id('ks-ia-level'); if (sel) sel.value = ia.nivel_exigencia ?? 3;
      const ps = $id('ks-prefiltro-level'); if (ps) ps.value = ia.prefiltro_nivel ?? 3;
      setText('ks-ia-umbral', ia.umbral_base != null ? ia.umbral_base.toFixed(2) : '—');
      setText('ks-prefiltro-umbral', ia.prefiltro != null ? ia.prefiltro.toFixed(2) : '—');
      setText('ks-ia-status', 'Nivel '+ia.nivel_exigencia+' · Prefiltro '+ia.prefiltro_nivel);
    }
    if (backup) {
      const bd = $id('ks-backup-dest'); if (bd) bd.value = backup.dest_dir||'';
      const bs = $id('ks-backup-schedule-mode'); if (bs) bs.value = backup.schedule_mode||'daily';
      const bt = $id('ks-backup-time'); if (bt) bt.value = backup.schedule_time||'03:00';
      const bi = $id('ks-backup-include-logs'); if (bi) bi.checked = !!backup.include_logs;
      const ba = $id('ks-backup-allow-role'); if (ba) ba.value = backup.allow_role||'admin';
      setText('ks-backup-last', backup.last_run_at ? fmtTs(backup.last_run_at) : '—');
      setText('ks-backup-next', backup.next_run_at ? fmtTs(backup.next_run_at) : '—');
    }
    if (billing) {
      const bc = $id('ks-billing-company'); if (bc) bc.value = billing.company_name||'';
      const bn = $id('ks-billing-nif'); if (bn) bn.value = billing.nif||'';
      const ba = $id('ks-billing-address'); if (ba) ba.value = billing.address||'';
      const bz = $id('ks-billing-zip'); if (bz) bz.value = billing.zip_code||'';
      const bci = $id('ks-billing-city'); if (bci) bci.value = billing.city||'';
      const bco = $id('ks-billing-contact'); if (bco) bco.value = billing.contact_email||'';
    }
  } catch(e) { console.warn('Panel settings load error', e); }
}

// Save IA config
window.saveIaConfig = async function() {
  const nivel = parseInt($id('ks-ia-level')?.value||3);
  const prefiltro_nivel = parseInt($id('ks-prefiltro-level')?.value||3);
  try {
    await apiFetch(`/ia/config?nivel=${nivel}&prefiltro_nivel=${prefiltro_nivel}`, {method:'POST'});
    showToast('Config IA guardada');
    loadPanelSettings();
  } catch(e) { alert('Error: '+e.message); }
};

// Save backup config
window.saveBackupConfig = async function() {
  try {
    await apiFetch('/admin/backup/settings', {method:'POST', body:JSON.stringify({
      dest_dir: $id('ks-backup-dest')?.value||'',
      schedule_mode: $id('ks-backup-schedule-mode')?.value||'daily',
      schedule_time: $id('ks-backup-time')?.value||'03:00',
      include_logs: $id('ks-backup-include-logs')?.checked ?? true,
      allow_role: $id('ks-backup-allow-role')?.value||'admin',
    })});
    showToast('Backup configurado');
  } catch(e) { alert('Error: '+e.message); }
};

window.runBackupNow = async function() {
  try {
    await apiFetch('/admin/backup/run', {method:'POST'});
    showToast('Backup iniciado');
    // Poll status
    const poll = setInterval(async()=>{
      try {
        const s = await apiFetch('/admin/backup/status');
        const pf = $id('ks-op-progress-fill'); if (pf) pf.style.width=(s.progress||0)+'%';
        const pt = $id('ks-op-progress-text'); if (pt) pt.textContent=Math.round(s.progress||0)+'%';
        const pm = $id('ks-op-progress-msg'); if (pm) pm.textContent=s.message||'';
        if (s.done) { clearInterval(poll); showToast('Backup completado'); loadPanelSettings(); }
      } catch { clearInterval(poll); }
    }, 2000);
  } catch(e) { alert('Error: '+e.message); }
};

window.downloadBackup = async function() {
  window.open(API + '/admin/backup/download?token=' + TOKEN, '_blank');
};

function initPanelNav() {
  document.querySelectorAll('.advanced-nav-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.advanced-nav-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      const sec = btn.dataset.section;
      document.querySelectorAll('#panel-content .advanced-card').forEach(c => { c.style.display = c.dataset.section===sec ? '' : 'none'; });
    });
  });
  // Wire IA save
  const iaLevel = $id('ks-ia-level'); if (iaLevel) iaLevel.addEventListener('change', window.saveIaConfig);
  const pfLevel = $id('ks-prefiltro-level'); if (pfLevel) pfLevel.addEventListener('change', window.saveIaConfig);
  // Wire backup buttons
  $id('ks-backup-save')?.addEventListener('click', window.saveBackupConfig);
  $id('ks-backup-run')?.addEventListener('click', window.runBackupNow);
  $id('ks-backup-download')?.addEventListener('click', window.downloadBackup);
}

window.ksShowTab = function(name) {
  document.querySelectorAll('.prov-tab').forEach(b=>b.classList.remove('prov-tab--active'));
  document.querySelector(`#ks-tab-${name}`)?.classList.add('prov-tab--active');
  ['usar-proveedor','crear-proveedor','descubrir-proveedor'].forEach(n=>{
    const el=$id(`ks-tab-${n}-content`); if(el) el.style.display=n===name?'':'none';
  });
};

// ── BACKUP ───────────────────────────────────────────────────
function startBackup() {
  // Backup tab uses same settings as Panel
  loadBackupTabSettings();
  loadBackupFiles();
}

async function loadBackupTabSettings() {
  try {
    const backup = await apiFetch('/admin/backup/settings');
    const bd=$id('ks-backup-dest'); if(bd) bd.value=backup.dest_dir||'';
    const bs=$id('ks-backup-schedule-mode'); if(bs) bs.value=backup.schedule_mode||'daily';
    const bt=$id('ks-backup-time'); if(bt) bt.value=backup.schedule_time||'03:00';
    const bi=$id('ks-backup-include-logs'); if(bi) bi.checked=!!backup.include_logs;
    const ba=$id('ks-backup-allow-role'); if(ba) ba.value=backup.allow_role||'admin';
    setText('ks-backup-last', backup.last_run_at?fmtTs(backup.last_run_at):'—');
    setText('ks-backup-next', backup.next_run_at?fmtTs(backup.next_run_at):'—');
  } catch(e) { console.warn('backup settings', e); }
}

async function loadBackupFiles() {
  try {
    const files = await apiFetch('/admin/backup/files');
    const dl = $id('ks-restore-server-files'); if (!dl) return;
    dl.innerHTML = (files||[]).map(f=>`<option value="${esc(f)}">`).join('');
  } catch {}
}

// ── LOGS ─────────────────────────────────────────────────────
let logsCategory = 'todo', logsLimit = 100, logsMode = 'simple';

function startLogs() { loadLogs(); initLogsControls(); }

function initLogsControls() {
  // Mode chips
  document.querySelectorAll('#ks-logs-mode .ks-chip').forEach(c => {
    c.addEventListener('click', () => {
      document.querySelectorAll('#ks-logs-mode .ks-chip').forEach(x=>x.classList.remove('active'));
      c.classList.add('active'); logsMode = c.dataset.mode; loadLogs();
    });
  });
  // Category chips
  document.querySelectorAll('#ks-logs-cats .ks-chip').forEach(c => {
    c.addEventListener('click', () => {
      document.querySelectorAll('#ks-logs-cats .ks-chip').forEach(x=>x.classList.remove('active'));
      c.classList.add('active'); logsCategory = c.dataset.category; loadLogs();
    });
  });
  // Limit chips
  document.querySelectorAll('#ks-logs-limit .ks-chip').forEach(c => {
    c.addEventListener('click', () => {
      document.querySelectorAll('#ks-logs-limit .ks-chip').forEach(x=>x.classList.remove('active'));
      c.classList.add('active'); logsLimit = parseInt(c.dataset.limit); loadLogs();
    });
  });
  $id('ks-logs-refresh')?.addEventListener('click', loadLogs);
}

async function loadLogs() {
  const from = $id('ks-logs-from')?.value || '';
  const to = $id('ks-logs-to')?.value || '';
  const st = $id('ks-logs-status'); if (st) st.textContent = 'Cargando…';

  let url = `/logs?category=${logsCategory}&limit=${logsLimit}`;
  if (from) url += `&start=${encodeURIComponent(from)}`;
  if (to) url += `&end=${encodeURIComponent(to)}`;

  try {
    const d = await apiFetch(url);
    const records = d.records || d || [];
    if (st) st.textContent = records.length + ' registros';

    if (logsMode === 'pro') {
      const pre = $id('ks-logs-pro');
      const simple = $id('ks-logs-simple');
      if (pre) { pre.textContent = JSON.stringify(records, null, 2); pre.classList.remove('hidden'); }
      if (simple) simple.classList.add('hidden');
    } else {
      const simple = $id('ks-logs-simple');
      const pre = $id('ks-logs-pro');
      if (pre) pre.classList.add('hidden');
      if (simple) {
        simple.classList.remove('hidden');
        if (!records.length) { simple.innerHTML='<span class="ks-muted">Sin registros para este filtro</span>'; return; }
        simple.innerHTML = records.map(r => {
          const lvlColor = r.level==='ERROR'?'#dc2626':r.level==='WARNING'?'#d97706':'#64748b';
          return `<div class="ks-log-item">
            <span class="ks-log-time">${fmtTs(r.ts)}</span>
            <span style="color:${lvlColor};font-size:.68rem;font-weight:700;min-width:38px">${esc(r.level||'INFO')}</span>
            <span style="color:#546e7a;font-size:.68rem;min-width:80px">${esc(r.category||'')}</span>
            <span style="flex:1;font-size:.74rem">${esc(r.message||'')}</span>
          </div>`;
        }).join('');
      }
    }
  } catch(e) {
    const st = $id('ks-logs-status'); if (st) st.textContent = 'Error: ' + e.message;
    const simple = $id('ks-logs-simple'); if (simple) simple.innerHTML = `<span style="color:var(--d)">${esc(e.message)}</span>`;
  }
}

// ── PLANES ───────────────────────────────────────────────────
function startPlanes() { loadPlanesUsers(); initPlanesControls(); }

function initPlanesControls() {
  $id('ks-btn-planes-create')?.addEventListener('click', window.createPlanesUser);
  // Filter
  [$id('ks-planes-filter-q'), $id('ks-planes-filter-plan'), $id('ks-planes-filter-estado')].forEach(el => {
    el?.addEventListener('input', filterPlanesTable);
    el?.addEventListener('change', filterPlanesTable);
  });
}

let planesUsersList = [];
async function loadPlanesUsers() {
  const tbody = $id('ks-planes-tbody'); if (!tbody) return;
  try {
    planesUsersList = await apiFetch('/admin/users');
    renderPlanesTable(planesUsersList);
  } catch(e) { tbody.innerHTML=`<tr><td colspan="6" style="color:var(--d);text-align:center;padding:.75rem">${esc(e.message)}</td></tr>`; }
}

function renderPlanesTable(users) {
  const tbody = $id('ks-planes-tbody'); if (!tbody) return;
  const paid = users.filter(u => u.plan && u.plan !== 'gratis');
  if (!paid.length) { tbody.innerHTML='<tr><td colspan="6" class="ks-muted" style="text-align:center;padding:1rem">Sin usuarios de pago</td></tr>'; return; }
  tbody.innerHTML = paid.map(u => `<tr>
    <td><strong>${esc(u.username||'—')}</strong></td>
    <td style="font-size:.77rem;color:#546e7a">${esc(u.email)}</td>
    <td><span class="badge badge-info">${esc(u.plan)}</span></td>
    <td><span class="badge ${u.is_active?'badge-green':'badge-red'}">${u.is_active?'Activo':'Inactivo'}</span></td>
    <td class="ks-muted" style="font-size:.73rem">—</td>
    <td><select class="ks-select" style="font-size:.75rem;padding:.18rem .38rem" onchange="changePlan(${u.id},this.value)">
      ${['starter','essential','pro','enterprise'].map(p=>`<option value="${p}"${u.plan===p?' selected':''}>${p}</option>`).join('')}
    </select></td>
  </tr>`).join('');
}

function filterPlanesTable() {
  const q = ($id('ks-planes-filter-q')?.value||'').toLowerCase();
  const plan = $id('ks-planes-filter-plan')?.value||'';
  const filtered = planesUsersList.filter(u => {
    const mq = !q || (u.email+' '+(u.username||'')).toLowerCase().includes(q);
    const mp = !plan || u.plan===plan;
    return mq && mp;
  });
  renderPlanesTable(filtered);
}

window.changePlan = async function(id, plan) {
  try {
    await apiFetch(`/admin/users/${id}`, {method:'PATCH', body:JSON.stringify({plan})});
    trackAction('admin_change_plan', {target_id:+id, plan});
    showToast('Plan → '+plan); loadPlanesUsers();
  } catch(e) { alert('Error: '+e.message); }
};

window.createPlanesUser = async function() {
  const payload = {
    username: $id('ks-planes-username')?.value?.trim(),
    email: $id('ks-planes-email')?.value?.trim(),
    password: $id('ks-planes-pass')?.value,
    plan: $id('ks-planes-plan')?.value||'pro',
    role: 'usuario', is_active: true,
  };
  const st = $id('ks-planes-status');
  try {
    await apiFetch('/admin/users', {method:'POST', body:JSON.stringify(payload)});
    if (st) { st.textContent='Usuario creado'; st.className='ks-status ks-status-ok'; }
    showToast('Usuario creado'); loadPlanesUsers();
  } catch(e) { if(st){st.textContent='Error: '+e.message; st.className='ks-status ks-status-err';} }
};

// ── ROLES ────────────────────────────────────────────────────
let rolesUsersList = [];
function startRoles() { loadRolesUsers(); initRolesFilter(); }

function initRolesFilter() {
  [$id('ks-roles-filter-q'), $id('ks-roles-filter-rol')].forEach(el => {
    el?.addEventListener('input', filterRolesTable);
    el?.addEventListener('change', filterRolesTable);
  });
}

async function loadRolesUsers() {
  const tbody = $id('ks-roles-tbody'); if (!tbody) return;
  try {
    rolesUsersList = await apiFetch('/admin/users');
    renderRolesTable(rolesUsersList);
  } catch(e) { tbody.innerHTML=`<tr><td colspan="5" style="color:var(--d);text-align:center;padding:.75rem">${esc(e.message)}</td></tr>`; }
}

function renderRolesTable(users) {
  const tbody = $id('ks-roles-tbody'); if (!tbody) return;
  if (!users.length) { tbody.innerHTML='<tr><td colspan="5" class="ks-muted" style="text-align:center;padding:1rem">Sin usuarios</td></tr>'; return; }
  tbody.innerHTML = users.map(u => `<tr>
    <td><strong>${esc(u.username||'—')}</strong></td>
    <td style="font-size:.77rem;color:#546e7a">${esc(u.email)}</td>
    <td><span class="badge badge-info">${esc(u.plan||'—')}</span></td>
    <td><span class="badge ${u.is_superuser?'badge-blue':'badge-gray'}">${esc(u.role||'usuario')}</span></td>
    <td><select class="ks-select" style="font-size:.75rem;padding:.18rem .38rem" onchange="changeRole(${u.id},this.value)">
      <option value="usuario"${(u.role||'usuario')==='usuario'?' selected':''}>Usuario</option>
      <option value="admin"${u.role==='admin'?' selected':''}>Admin</option>
    </select></td>
  </tr>`).join('');
}

function filterRolesTable() {
  const q=($id('ks-roles-filter-q')?.value||'').toLowerCase();
  const rol=$id('ks-roles-filter-rol')?.value||'';
  renderRolesTable(rolesUsersList.filter(u=>{
    const mq=!q||(u.email+' '+(u.username||'')).toLowerCase().includes(q);
    const mr=!rol||u.role===rol;
    return mq&&mr;
  }));
}

window.changeRole = async function(id, role) {
  try {
    await apiFetch(`/admin/users/${id}`, {method:'PATCH', body:JSON.stringify({role})});
    trackAction('admin_change_role', {target_id:+id, role});
    showToast('Rol → '+role); loadRolesUsers();
  } catch(e) { alert('Error: '+e.message); }
};

// ── CUPONES ──────────────────────────────────────────────────
function startCupones() { loadCupones(); initCuponesControls(); }

function initCuponesControls() {
  $id('ks-coupon-create-btn')?.addEventListener('click', createCoupon);
  $id('ks-coupon-refresh')?.addEventListener('click', loadCupones);
  $id('ks-coupon-gen')?.addEventListener('click', () => {
    const chars='ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
    let code=''; for(let i=0;i<8;i++) code+=chars[Math.floor(Math.random()*chars.length)];
    const inp=$id('ks-coupon-new-code'); if(inp) inp.value=code;
  });
}

async function loadCupones() {
  const tbody = $id('ks-coupon-tbody');
  if (tbody) tbody.innerHTML='<tr><td colspan="7" class="ks-muted" style="text-align:center;padding:.75rem">Cargando...</td></tr>';
  try {
    const codes = await apiFetch('/admin/discount-codes');
    if (!codes.length) { tbody.innerHTML='<tr><td colspan="7" class="ks-muted" style="text-align:center;padding:1rem">Sin cupones</td></tr>'; return; }
    tbody.innerHTML = codes.map(c => {
      const disc = c.discount_type==='percent' ? c.discount_value+'%' : c.discount_value.toFixed(2)+'€';
      const exp = c.expires_at ? fmtTs(c.expires_at) : '∞';
      const uses = c.uses_count + (c.max_uses ? '/'+c.max_uses : '/∞');
      return `<tr>
        <td><strong>${esc(c.code)}</strong></td>
        <td>${esc(disc)}</td>
        <td>${c.plan_required?'<span class="badge badge-info">'+esc(c.plan_required)+'</span>':'<span class="ks-muted">Todos</span>'}</td>
        <td style="font-size:.74rem">${esc(exp)}</td>
        <td>${esc(uses)}</td>
        <td>${c.is_active?'<span class="badge badge-green">Activo</span>':'<span class="badge badge-gray">Inactivo</span>'}</td>
        <td><div style="display:flex;gap:.25rem">
          <button class="btn btn-xs ${c.is_active?'btn-warning':'btn-success'}" onclick="toggleCoupon(${c.id},${c.is_active})">${c.is_active?'Desactivar':'Activar'}</button>
          <button class="btn btn-xs btn-danger" onclick="deleteCoupon(${c.id})">🗑️</button>
        </div></td>
      </tr>`;
    }).join('');
  } catch(e) { if(tbody) tbody.innerHTML=`<tr><td colspan="7" style="color:var(--d);text-align:center;padding:.75rem">${esc(e.message)}</td></tr>`; }
}

async function createCoupon() {
  const code = ($id('ks-coupon-new-code')?.value||'').trim().toUpperCase();
  const dtype = $id('ks-coupon-type')?.value||'percent';
  const val = parseFloat($id('ks-coupon-value')?.value||0);
  const exp = $id('ks-coupon-expires')?.value||null;
  const maxuses = $id('ks-coupon-maxuses')?.value ? parseInt($id('ks-coupon-maxuses').value) : null;
  const plan = $id('ks-coupon-plan')?.value||null;
  const st = $id('ks-coupon-create-status');

  if (!code || !val) { if(st){st.textContent='Código y valor son obligatorios'; st.className='ks-status ks-status-err';} return; }

  try {
    await apiFetch('/admin/discount-codes', {method:'POST', body:JSON.stringify({
      code, discount_type:dtype, discount_value:val,
      expires_at: exp||null, max_uses:maxuses, plan_required:plan||null
    })});
    if(st){st.textContent='Cupón creado'; st.className='ks-status ks-status-ok';}
    showToast('Cupón '+code+' creado');
    loadCupones();
  } catch(e) { if(st){st.textContent='Error: '+e.message; st.className='ks-status ks-status-err';} }
}

window.toggleCoupon = async function(id, active) {
  try { await apiFetch(`/admin/discount-codes/${id}`, {method:'PATCH', body:JSON.stringify({is_active:!active})}); loadCupones(); }
  catch(e) { alert('Error: '+e.message); }
};
window.deleteCoupon = async function(id) {
  if (!confirm('¿Eliminar cupón #'+id+'?')) return;
  try {
    const res = await fetch(API+`/admin/discount-codes/${id}`, {method:'DELETE', headers:{Authorization:'Bearer '+TOKEN}});
    if (!res.ok && res.status!==204) throw new Error('HTTP '+res.status);
    showToast('Cupón eliminado'); loadCupones();
  } catch(e) { alert('Error: '+e.message); }
};

// ── RESOURCES ────────────────────────────────────────────────
function startResources() { window.loadResources(); }

window.loadResources = async function() {
  try {
    const d = await apiFetch('/monitor/metricas-actuales');
    renderResources(d);
  } catch(e) { console.warn('Resources', e); }
  const ar = $id('res-autorefresh');
  if (ar && ar.checked && activeTab==='recursos') tabTimers.recursos = setTimeout(window.loadResources, 3000);
};

function renderResources(d) {
  const cpu=d.cpu_porcentaje??0, ram=d.ram_porcentaje??0;
  const ramUsed=d.ram_used_mb??0, ramTotal=d.ram_total_mb??1;

  setRing('res-cpu-ring', cpu); setText('res-cpu-pct', cpu.toFixed(1)+'%');
  setText('res-cpu-val', cpu.toFixed(1)+'%'); setText('res-cpu-sub', (d.cpu_cores??'—')+' cores');

  setRing('res-ram-ring', ram); setText('res-ram-pct', ram.toFixed(1)+'%');
  setText('res-ram-val', fmtMb(d.ram_used_mb));
  setText('res-ram-sub', fmtMb(d.ram_used_mb)+' / '+fmtMb(d.ram_total_mb));

  const swp = d.swap_porcentaje ?? d.swap_percent ?? null;
  if (swp!=null) {
    setRing('res-swap-ring', swp); setText('res-swap-pct', Number(swp).toFixed(1)+'%');
    setText('res-swap-val', Number(swp).toFixed(1)+'%');
    if (d.swap_used_mb!=null) setText('res-swap-sub', fmtMb(d.swap_used_mb)+' / '+fmtMb(d.swap_total_mb));
  }

  const cl = $id('res-clock'); if (cl) cl.textContent = new Date().toLocaleTimeString('es-ES');

  // Network
  setText('res-net-in', d.net_bytes_recv!=null ? fmtBytes(d.net_bytes_recv) : '—');
  setText('res-net-out', d.net_bytes_sent!=null ? fmtBytes(d.net_bytes_sent) : '—');
  setText('res-net-speed', '—');

  // Worker devices as "Docker containers" equivalent
  loadResourcesWorkers();

  // Disks
  const dl = $id('res-disks-list');
  if (dl && dl.textContent.includes('Cargando')) {
    dl.innerHTML = `<div style="padding:.5rem 0;color:#78909c;font-size:.8rem">
      ℹ️ Datos de disco disponibles cuando se implemente <code>/admin/server-resources</code>.<br>
      CPU actual: <strong>${cpu.toFixed(1)}%</strong> · RAM: <strong>${fmtMb(ramUsed)} / ${fmtMb(ramTotal)}</strong>
    </div>`;
  }

  // Processes
  const pt = $id('res-proc-tbody');
  if (pt && pt.textContent.includes('Cargando')) {
    pt.innerHTML = `<tr><td colspan="5" style="text-align:center;padding:.55rem;color:#78909c;font-size:.8rem">
      ℹ️ Lista de procesos disponible cuando se implemente <code>/admin/server-resources</code>
    </td></tr>`;
  }
}

async function loadResourcesWorkers() {
  try {
    let devs;
    try { devs = await apiFetch('/monitor/devices'); }
    catch { devs = await apiFetch('/monitor/devices-public'); }
    const tbody = $id('res-docker-tbody'); if (!tbody) return;
    if (!devs.length) { tbody.innerHTML='<tr><td colspan="6" class="ks-muted" style="text-align:center;padding:.5rem">Sin workers</td></tr>'; return; }
    tbody.innerHTML = devs.map(d => {
      const lhb=d.last_heartbeat;
      const online=lhb&&(Date.now()-new Date(lhb.includes('Z')?lhb:lhb+'Z').getTime())<120000;
      const cpu=d.cpu_percent!=null?Number(d.cpu_percent).toFixed(1)+'%':'—';
      const ram=d.ram_percent!=null?Number(d.ram_percent).toFixed(1)+'%':'—';
      return `<tr>
        <td><strong>${esc(d.name||d.id)}</strong></td>
        <td>${online?'<span class="badge badge-green">Online</span>':'<span class="badge badge-gray">Offline</span>'}</td>
        <td>${cpu}</td>
        <td>${ram}</td>
        <td>${ago(lhb)}</td>
        <td>Modo: ${esc(d.mode||'—')}</td>
      </tr>`;
    }).join('');
  } catch {}
}

// ── CEO ──────────────────────────────────────────────────────
function startCeo() { window.loadCeo(); }

window.loadCeo = async function() {
  try {
    const rangeEl = document.querySelector('.range-btn.active[data-range]');
    const rangeMap = {today:1, yesterday:1, '7d':7, '30d':30};
    const days = rangeMap[rangeEl?.dataset?.range] || 7;

    const [users, summary] = await Promise.all([
      apiFetch('/admin/users'),
      apiFetch(`/analytics/summary?days=${days}`).catch(()=>null),
    ]);

    const active = users.filter(u=>u.is_active).length;
    const paid = users.filter(u=>u.plan&&u.plan!=='gratis').length;
    const total = users.length;

    // KPIs reales desde analytics
    if (summary) {
      setText('ceo-visitors', summary.active_users ?? '—');
      const totalVisits = (summary.top_tabs||[]).reduce((a,t)=>a+t.visits,0);
      setText('ceo-pageviews', totalVisits || '—');
      const avgTimeTab = (summary.avg_time_per_tab||[]);
      const overallAvg = avgTimeTab.length ? Math.round(avgTimeTab.reduce((a,t)=>a+t.avg_s,0)/avgTimeTab.length) : null;
      setText('ceo-duration', overallAvg ? _fmtDuration(overallAvg) : '—');
      setText('ceo-products-seen', summary.total_unique_product_views != null ? fmt(summary.total_unique_product_views)+' / '+fmt(summary.total_products) : '—');
    } else {
      ['ceo-visitors','ceo-pageviews','ceo-duration','ceo-products-seen'].forEach(id=>setText(id,'—'));
    }

    setText('ceo-active-now', active);
    setText('ceo-conv-pay', paid);

    // Funnel
    const fn1=total, fn2=active, fn3=paid, fn4=users.filter(u=>['pro','enterprise'].includes(u.plan)).length;
    setText('fn-1-n', fmt(fn1)); setText('fn-1-pct', '100%');
    setText('fn-2-n', fmt(fn2)); setText('fn-2-pct', fn1>0?(fn2/fn1*100).toFixed(1)+'%':'—%');
    setText('fn-3-n', fmt(fn3)); setText('fn-3-pct', fn1>0?(fn3/fn1*100).toFixed(1)+'%':'—%');
    setText('fn-4-n', fmt(fn4)); setText('fn-4-pct', fn1>0?(fn4/fn1*100).toFixed(1)+'%':'—%');
    const el2=$id('fn-2'); if(el2) el2.style.width=fn1>0?(fn2/fn1*100).toFixed(1)+'%':'0%';
    const el3=$id('fn-3'); if(el3) el3.style.width=fn1>0?(fn3/fn1*100).toFixed(1)+'%':'0%';
    const el4=$id('fn-4'); if(el4) el4.style.width=fn1>0?(fn4/fn1*100).toFixed(1)+'%':'0%';

    renderCeoPlanDist(users);
    ['ceo-ret-day','ceo-ret-week','ceo-ret-month'].forEach(id=>setText(id,'—'));

    // Fuentes de tráfico → desglose usuarios
    const tl=$id('ceo-traffic-list');
    if(tl) tl.innerHTML=[['Total usuarios',total,'#1976d2'],['Activos',active,'#16a34a'],['De pago',paid,'#7b1fa2'],['Pro/Enterprise',fn4,'#0d47a1']].map(([label,n,color])=>`
      <div style="display:flex;align-items:center;gap:.45rem;margin-bottom:.3rem">
        <span style="font-size:.76rem;min-width:100px">${label}</span>
        <div style="flex:1;background:#e3f2fd;border-radius:3px;height:9px">
          <div style="width:${total>0?(n/total*100).toFixed(1):0}%;height:9px;background:${color};border-radius:3px;transition:width .4s"></div>
        </div>
        <span style="font-size:.73rem;color:#546e7a;min-width:30px;text-align:right">${n}</span>
      </div>`).join('');

    // Tabla de tabs reales
    const tabColors = {monitor:'#1976d2',webs:'#0d47a1',urls:'#00897b',users:'#7b1fa2',panel:'#546e7a',ceo:'#e65100',logs:'#37474f',backup:'#558b2f',recursos:'#4527a0',cupones:'#ad1457',planes:'#1565c0',roles:'#4e342e'};
    const pt=$id('ceo-pages-tbody');
    if (pt) {
      if (summary && summary.top_tabs && summary.top_tabs.length) {
        const avgMap = {};
        (summary.avg_time_per_tab||[]).forEach(r=>{ avgMap[r.tab]=r.avg_s; });
        pt.innerHTML = summary.top_tabs.map(r=>`<tr>
          <td><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${tabColors[r.tab]||'#90a4ae'};margin-right:5px"></span>${esc(r.tab)}</td>
          <td style="text-align:center">${fmt(r.visits)}</td>
          <td style="text-align:center">${avgMap[r.tab]?_fmtDuration(avgMap[r.tab]):'—'}</td>
        </tr>`).join('');
      } else {
        pt.innerHTML='<tr><td colspan="3" style="text-align:center;padding:.65rem;color:#78909c;font-size:.78rem">Sin datos — el tracking se activa con el primer uso</td></tr>';
      }
    }

    // Top usuarios
    const tu=$id('ceo-top-users');
    if (tu) {
      if (summary && summary.top_users && summary.top_users.length) {
        tu.innerHTML = summary.top_users.map((u,i)=>`
          <div style="display:flex;align-items:center;gap:.4rem;margin-bottom:.28rem;font-size:.76rem">
            <span style="color:#90a4ae;min-width:18px;text-align:right">${i+1}.</span>
            <span style="flex:1;color:#37474f">${esc(u.username||u.email||'#'+u.user_id)}</span>
            <span class="badge badge-gray">${fmt(u.events)} eventos</span>
          </div>`).join('');
      } else {
        tu.innerHTML='<span class="ks-muted">Sin datos aún</span>';
      }
    }

    // Productos por proveedor global
    const pp=$id('ceo-products-provider');
    if (pp) {
      if (summary && summary.global_products_by_provider && summary.global_products_by_provider.length) {
        const maxV = summary.global_products_by_provider[0].views||1;
        const provColors = {carrefour:'#003d8f',mediamarkt:'#cc0000',pccomponentes:'#e85d04'};
        pp.innerHTML = summary.global_products_by_provider.slice(0,8).map(r=>`
          <div style="display:flex;align-items:center;gap:.4rem;margin-bottom:.3rem">
            <span style="font-size:.76rem;min-width:100px">${esc(r.proveedor)}</span>
            <div style="flex:1;background:#e3f2fd;border-radius:3px;height:8px">
              <div style="width:${(r.views/maxV*100).toFixed(1)}%;height:8px;background:${provColors[r.proveedor.toLowerCase()]||'#1976d2'};border-radius:3px"></div>
            </div>
            <span style="font-size:.72rem;color:#546e7a;min-width:35px;text-align:right">${fmt(r.views)}</span>
          </div>`).join('');
      } else {
        pp.innerHTML='<span class="ks-muted">Sin datos aún</span>';
      }
    }

    // Acciones críticas
    const ta=$id('ceo-top-actions');
    if (ta) {
      if (summary && summary.top_actions && summary.top_actions.length) {
        ta.innerHTML = summary.top_actions.map(a=>`
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:.25rem;font-size:.76rem">
            <span>${esc(a.action)}</span>
            <span class="badge badge-gray">${a.n}x</span>
          </div>`).join('');
      } else {
        ta.innerHTML='<span class="ks-muted">Sin acciones registradas</span>';
      }
    }

    // Últimas conversiones
    const cv=$id('ceo-conversions');
    if(cv) cv.innerHTML=users.slice(0,8).map(u=>`
      <div class="conv-item">
        <span class="conv-time">${fmtTs(u.created_at||null)}</span>
        <span class="badge badge-info">${esc(u.plan||'gratis')}</span>
        <span style="font-size:.78rem">${esc(u.email)}</span>
      </div>`).join('');

  } catch(e) { console.warn('CEO load error', e); }
};

function renderCeoPlanDist(users) {
  const plans={}; users.forEach(u=>{const k=u.plan||'gratis'; plans[k]=(plans[k]||0)+1;});
  const total=users.length||1;
  const colors={starter:'#42a5f5',essential:'#1976d2',pro:'#0d47a1',enterprise:'#7b1fa2',gratis:'#90a4ae',premium:'#00897b'};
  const el=$id('ceo-plan-dist'); if(!el) return;
  el.innerHTML=Object.entries(plans).sort((a,b)=>b[1]-a[1]).map(([plan,count])=>{
    const pct=(count/total*100).toFixed(1);
    return`<div style="display:flex;align-items:center;gap:.4rem;margin-bottom:.28rem">
      <span style="font-size:.76rem;min-width:72px;color:#37474f">${esc(plan)}</span>
      <div style="flex:1;background:#e3f2fd;border-radius:3px;height:9px"><div style="width:${pct}%;height:9px;background:${colors[plan]||'#78909c'};border-radius:3px;transition:width .4s"></div></div>
      <span style="font-size:.72rem;color:#546e7a;min-width:50px;text-align:right">${count} (${pct}%)</span>
    </div>`;
  }).join('');
}

// ── INIT ─────────────────────────────────────────────────────
function initApp() {
  document.querySelectorAll('.tab-btn').forEach(btn => btn.addEventListener('click', ()=>switchTab(btn.dataset.tab)));
  document.querySelectorAll('.modal-overlay').forEach(m => m.addEventListener('click', e=>{if(e.target===m)m.style.display='none';}));
  document.querySelectorAll('.range-btn[data-range]').forEach(btn => {
    btn.addEventListener('click', ()=>{ document.querySelectorAll('.range-btn[data-range]').forEach(b=>b.classList.remove('active')); btn.classList.add('active'); window.loadCeo(); });
  });
  setInterval(()=>{ if(activeTab==='recursos'){const cl=$id('res-clock');if(cl)cl.textContent=new Date().toLocaleTimeString('es-ES');}},1000);
  updateAuthStatus();
  const hash = window.location.hash.replace('#','').toLowerCase();
  const valid = ['monitor','webs','urls','users','waitlist','panel','backup','logs','planes','roles','cupones','recursos','ceo'];
  switchTab(valid.includes(hash) ? hash : 'monitor');
}

// ── STARTUP ──────────────────────────────────────────────────
document.addEventListener('DOMContentLoaded', async () => {
  updateAuthStatus();
  const valid = await checkExistingSession();
  if (valid) {
    showApp();
    initApp();
  } else {
    showLoginScreen();
  }
});



// ─── Fuente de scraping (script de dominio vs plan estático) ────────────────
// El scraper del servidor leía solo static_scraping_plans.json (35 dominios) y
// el worker remoto los scripts de domain_configs (500+). Con esto los dos usan
// lo mismo y se elige aquí.
async function loadFuente() {
  try {
    const d = await apiFetch('/scrapers/fuente');
    if (!d) return;
    const sel = document.getElementById('ks-fuente');
    if (sel) sel.value = d.fuente || 'auto';
    const to = document.getElementById('ks-fuente-timeout');
    if (to) to.value = d.timeout_script || 120;
    const info = document.getElementById('ks-fuente-info');
    if (info) info.textContent = `${d.dominios_con_script ?? '?'} webs con script · ${d.dominios_con_plan ?? '?'} con plan`;
    window._fuentePorDominio = d.por_dominio || {};
    renderFuenteLista();
  } catch (e) { console.warn('loadFuente', e); }
}

function renderFuenteLista() {
  const cont = document.getElementById('ks-fuente-lista');
  if (!cont) return;
  const m = window._fuentePorDominio || {};
  const claves = Object.keys(m);
  if (!claves.length) { cont.textContent = '—'; return; }
  cont.innerHTML = claves.sort().map(d =>
    `<span style="display:inline-block;margin:2px 6px 2px 0;padding:2px 6px;border-radius:4px;background:#2a2a35">
       ${esc(d)} → ${esc(m[d])}
       <a href="#" onclick="delFuenteDominio('${esc(d)}');return false" style="margin-left:4px;opacity:.7">✕</a>
     </span>`).join('');
}

function addFuenteDominio() {
  const dom = (document.getElementById('ks-fuente-dom')?.value || '').trim().toLowerCase().replace(/^www\./, '');
  const val = document.getElementById('ks-fuente-dom-val')?.value || 'auto';
  if (!dom) { showToast('Escribe un dominio', 'warn'); return; }
  window._fuentePorDominio = window._fuentePorDominio || {};
  window._fuentePorDominio[dom] = val;
  renderFuenteLista();
  document.getElementById('ks-fuente-dom').value = '';
}

function delFuenteDominio(dom) {
  if (window._fuentePorDominio) delete window._fuentePorDominio[dom];
  renderFuenteLista();
}

async function saveFuente() {
  try {
    const body = {
      fuente: document.getElementById('ks-fuente')?.value || 'auto',
      timeout_script: parseInt(document.getElementById('ks-fuente-timeout')?.value || '120', 10),
      por_dominio: window._fuentePorDominio || {},
    };
    const r = await apiFetch('/scrapers/fuente', { method: 'POST', body: JSON.stringify(body) });
    showToast(r ? 'Fuente de scraping guardada' : 'No se pudo guardar', r ? 'ok' : 'error');
    loadFuente();
  } catch (e) { showToast('Error guardando: ' + e.message, 'error'); }
}


// ── CORREO (8/11/2026) ───────────────────────────────────────
let _mailServers = [];
let _mailCampaigns = [];
const MAIL_HTML_DEFAULT = `<div style="font:15px/1.6 Arial,sans-serif;color:#0f172a;max-width:560px">
  <p>Hola {{nombre}},</p>
  <p>Soy Pau, de <b>Open Profit</b>. Ayudamos a negocios como {{empresa}} a encontrar productos de proveedores europeos que se pueden vender con margen en Amazon (FBA y FBM), en 10 mercados.</p>
  <p><a href="https://open-profit.com" style="background:#16a34a;color:#fff;padding:10px 18px;border-radius:8px;text-decoration:none">Ver Open Profit</a></p>
  <p>Si te interesa, responde a este correo y te lo enseño en 10 minutos.</p>
  <p>Un saludo,<br>Pau · Open Profit</p>
</div>`;

function startCorreo() {
  mailLoadServers();
  mailLoadContacts();
  mailLoadCampaigns();
  const h = $id('mail-cp-html'); if (h && !h.value) h.value = MAIL_HTML_DEFAULT;
  if (tabTimers.correo) clearInterval(tabTimers.correo);
  tabTimers.correo = setInterval(() => { if (activeTab === 'correo') mailLoadCampaigns(true); }, 15000);
}

function _mailSet(id, msg, ok) {
  const el = $id(id); if (!el) return;
  el.textContent = msg || '';
  el.style.color = ok === false ? 'var(--d)' : (ok ? 'var(--s)' : 'var(--tm)');
}

async function _mailApi(path, opts) {
  const headers = {'Content-Type': 'application/json'};
  if (TOKEN) headers['Authorization'] = 'Bearer ' + TOKEN;
  const res = await fetch(API + path, {...(opts || {}), headers});
  let data = null; try { data = await res.json(); } catch (_) {}
  if (!res.ok) throw new Error((data && (data.detail?.[0]?.msg || data.detail)) || ('HTTP ' + res.status));
  return data;
}

// Servidores
async function mailLoadServers() {
  const tb = $id('mail-srv-tbody');
  try {
    _mailServers = await _mailApi('/admin/mail/servers');
    tb.innerHTML = _mailServers.length ? _mailServers.map(s => `<tr>
      <td><strong>${esc(s.nombre)}</strong></td>
      <td style="font-size:.74rem">${esc(s.host)}:${s.port} · ${esc(s.seguridad)}${s.tiene_password ? '' : ' · <span style="color:var(--d)">sin contraseña</span>'}</td>
      <td style="font-size:.74rem">${esc(s.from_nombre)} &lt;${esc(s.from_email)}&gt;</td>
      <td>${s.max_por_hora}</td>
      <td>${s.activo ? '<span class="badge badge-green">Activo</span>' : '<span class="badge badge-gray">Inactivo</span>'}</td>
      <td><div style="display:flex;gap:.25rem">
        <button class="btn btn-xs" onclick="mailEditServer(${s.id})">Editar</button>
        <button class="btn btn-xs btn-success" onclick="mailTestServer(${s.id})">Probar</button>
        <button class="btn btn-xs btn-danger" onclick="mailDeleteServer(${s.id})">🗑️</button>
      </div></td></tr>`).join('') : '<tr><td colspan="6" class="ks-muted" style="text-align:center">Sin servidores</td></tr>';
    const sel = $id('mail-cp-srv');
    if (sel) { const v = sel.value; sel.innerHTML = _mailServers.map(s => `<option value="${s.id}">${esc(s.nombre)}</option>`).join(''); if (v) sel.value = v; }
  } catch (e) { tb.innerHTML = `<tr><td colspan="6" style="color:var(--d)">${esc(e.message)}</td></tr>`; }
}

function mailResetServerForm() {
  ['mail-srv-id','mail-srv-nombre','mail-srv-host','mail-srv-user','mail-srv-pass','mail-srv-from','mail-srv-reply'].forEach(i => { const el = $id(i); if (el) el.value = ''; });
  $id('mail-srv-port').value = 587; $id('mail-srv-seg').value = 'starttls'; $id('mail-srv-fromname').value = 'Open Profit';
  $id('mail-srv-max').value = 100; $id('mail-srv-activo').checked = true;
  $id('mail-srv-form-title').textContent = 'Añadir servidor'; _mailSet('mail-srv-status', '');
}

function mailEditServer(id) {
  const s = _mailServers.find(x => x.id === id); if (!s) return;
  $id('mail-srv-id').value = s.id; $id('mail-srv-nombre').value = s.nombre; $id('mail-srv-host').value = s.host;
  $id('mail-srv-port').value = s.port; $id('mail-srv-seg').value = s.seguridad; $id('mail-srv-user').value = s.usuario;
  $id('mail-srv-pass').value = ''; $id('mail-srv-from').value = s.from_email; $id('mail-srv-fromname').value = s.from_nombre;
  $id('mail-srv-reply').value = s.reply_to || ''; $id('mail-srv-max').value = s.max_por_hora; $id('mail-srv-activo').checked = s.activo;
  $id('mail-srv-form-title').textContent = 'Editar servidor: ' + s.nombre;
  $id('mail-srv-nombre').scrollIntoView({behavior: 'smooth', block: 'center'});
}

async function mailSaveServer() {
  const id = $id('mail-srv-id').value;
  const body = {
    nombre: $id('mail-srv-nombre').value.trim(), host: $id('mail-srv-host').value.trim(),
    port: parseInt($id('mail-srv-port').value || '587', 10), seguridad: $id('mail-srv-seg').value,
    usuario: $id('mail-srv-user').value.trim(), password: $id('mail-srv-pass').value || null,
    from_email: $id('mail-srv-from').value.trim(), from_nombre: $id('mail-srv-fromname').value.trim() || 'Open Profit',
    reply_to: $id('mail-srv-reply').value.trim() || null, max_por_hora: parseInt($id('mail-srv-max').value || '100', 10),
    activo: $id('mail-srv-activo').checked,
  };
  try {
    await _mailApi('/admin/mail/servers' + (id ? '/' + id : ''), {method: id ? 'PUT' : 'POST', body: JSON.stringify(body)});
    _mailSet('mail-srv-status', 'Servidor guardado', true); mailResetServerForm(); mailLoadServers();
  } catch (e) { _mailSet('mail-srv-status', e.message, false); }
}

async function mailTestServer(id) {
  const to = prompt('¿A qué dirección mando el correo de prueba?'); if (!to) return;
  _mailSet('mail-srv-status', 'Enviando prueba…');
  try { await _mailApi(`/admin/mail/servers/${id}/test`, {method: 'POST', body: JSON.stringify({to})}); _mailSet('mail-srv-status', 'Prueba enviada a ' + to, true); }
  catch (e) { _mailSet('mail-srv-status', e.message, false); }
}

async function mailDeleteServer(id) {
  if (!confirm('¿Borrar este servidor?')) return;
  try { await _mailApi('/admin/mail/servers/' + id, {method: 'DELETE'}); mailLoadServers(); }
  catch (e) { _mailSet('mail-srv-status', e.message, false); }
}

// Contactos
async function mailLoadContacts() {
  const tb = $id('mail-ct-tbody');
  const cat = $id('mail-ct-cat')?.value || '', q = $id('mail-ct-q')?.value || '';
  try {
    const d = await _mailApi(`/admin/mail/contacts?categoria=${encodeURIComponent(cat)}&q=${encodeURIComponent(q)}&limit=300`);
    $id('mail-ct-cats').innerHTML = d.categorias.map(c => `<span class="badge badge-info">${esc(c.categoria)}: ${c.total - c.bajas} activos${c.bajas ? ' · ' + c.bajas + ' bajas' : ''}</span>`).join('') || '<span class="ks-muted">Aún no hay contactos</span>';
    const sel = $id('mail-ct-cat');
    if (sel) { const v = sel.value; sel.innerHTML = '<option value="">Todas las categorías</option>' + d.categorias.map(c => `<option>${esc(c.categoria)}</option>`).join(''); sel.value = v; }
    tb.innerHTML = d.contactos.length ? d.contactos.map(c => `<tr>
      <td>${esc(c.email)}</td><td>${esc(c.nombre)}</td><td>${esc(c.empresa)}</td><td>${esc(c.categoria)}</td>
      <td>${c.baja ? '<span class="badge badge-gray">Baja</span>' : '<span class="badge badge-green">Activo</span>'}</td>
      <td><button class="btn btn-xs btn-danger" onclick="mailDeleteContact(${c.id})">🗑️</button></td></tr>`).join('')
      : '<tr><td colspan="6" class="ks-muted" style="text-align:center">Sin contactos</td></tr>';
  } catch (e) { tb.innerHTML = `<tr><td colspan="6" style="color:var(--d)">${esc(e.message)}</td></tr>`; }
}

async function mailImportContacts() {
  const texto = $id('mail-ct-texto').value;
  if (!texto.trim()) { _mailSet('mail-ct-status', 'Pega al menos una línea', false); return; }
  try {
    const r = await _mailApi('/admin/mail/contacts/import', {method: 'POST', body: JSON.stringify({
      texto, categoria: $id('mail-ct-newcat').value.trim() || 'servicios', origen: $id('mail-ct-origen').value.trim() || 'importación manual'})});
    _mailSet('mail-ct-status', `${r.nuevos} nuevos · ${r.repetidos} repetidos · ${r.invalidos.length} no válidos${r.invalidos.length ? ' (' + r.invalidos.slice(0, 3).join(' | ') + '…)' : ''}`, true);
    $id('mail-ct-texto').value = ''; mailLoadContacts();
  } catch (e) { _mailSet('mail-ct-status', e.message, false); }
}

async function mailDeleteContact(id) {
  if (!confirm('¿Borrar este contacto?')) return;
  try { await _mailApi('/admin/mail/contacts/' + id, {method: 'DELETE'}); mailLoadContacts(); } catch (e) { alert(e.message); }
}

// Campañas
const _MAIL_ESTADOS = {borrador: 'badge-gray', enviando: 'badge-info', pausada: 'badge-warn', terminada: 'badge-green'};

async function mailLoadCampaigns(silencioso) {
  const tb = $id('mail-cp-tbody');
  try {
    _mailCampaigns = await _mailApi('/admin/mail/campaigns');
    tb.innerHTML = _mailCampaigns.length ? _mailCampaigns.map(c => {
      const pct = c.total ? Math.round(100 * (c.enviados + c.fallos) / c.total) : 0;
      const acc = c.estado === 'enviando'
        ? `<button class="btn btn-xs btn-warning" onclick="mailPauseCampaign(${c.id})">Pausar</button>`
        : `<button class="btn btn-xs btn-success" onclick="mailStartCampaign(${c.id})">${c.estado === 'borrador' ? 'Enviar' : 'Reanudar'}</button>`;
      return `<tr>
        <td><strong>${esc(c.nombre)}</strong><div class="ks-muted" style="font-size:.72rem">${esc(c.asunto)}</div></td>
        <td>${esc(c.categoria)}</td>
        <td><span class="badge ${_MAIL_ESTADOS[c.estado] || 'badge-gray'}">${esc(c.estado)}</span></td>
        <td style="font-size:.74rem">${c.enviados} enviados · ${c.fallos} fallos / ${c.total} (${pct}%)</td>
        <td style="font-size:.7rem;max-width:200px;overflow:hidden;text-overflow:ellipsis" title="${esc(c.ultimo_error || '')}">${esc(c.ultimo_error || '—')}</td>
        <td><div style="display:flex;gap:.25rem;flex-wrap:wrap">${acc}
          <button class="btn btn-xs" onclick="mailTestCampaign(${c.id})">Prueba a mí</button>
          <button class="btn btn-xs" onclick="mailEditCampaign(${c.id})">Editar</button>
          <button class="btn btn-xs btn-danger" onclick="mailDeleteCampaign(${c.id})">🗑️</button></div></td></tr>`;
    }).join('') : '<tr><td colspan="6" class="ks-muted" style="text-align:center">Sin campañas</td></tr>';
  } catch (e) { if (!silencioso) tb.innerHTML = `<tr><td colspan="6" style="color:var(--d)">${esc(e.message)}</td></tr>`; }
}

function mailResetCampaignForm() {
  $id('mail-cp-id').value = ''; $id('mail-cp-nombre').value = ''; $id('mail-cp-asunto').value = '';
  $id('mail-cp-cat').value = 'servicios'; $id('mail-cp-html').value = MAIL_HTML_DEFAULT;
  $id('mail-cp-form-title').textContent = 'Nueva campaña'; _mailSet('mail-cp-status', '');
}

function mailEditCampaign(id) {
  const c = _mailCampaigns.find(x => x.id === id); if (!c) return;
  $id('mail-cp-id').value = c.id; $id('mail-cp-nombre').value = c.nombre; $id('mail-cp-asunto').value = c.asunto;
  $id('mail-cp-srv').value = c.server_id; $id('mail-cp-cat').value = c.categoria; $id('mail-cp-html').value = c.html;
  $id('mail-cp-form-title').textContent = 'Editar campaña: ' + c.nombre;
  $id('mail-cp-nombre').scrollIntoView({behavior: 'smooth', block: 'center'});
}

async function mailSaveCampaign() {
  const id = $id('mail-cp-id').value;
  const body = {nombre: $id('mail-cp-nombre').value.trim(), asunto: $id('mail-cp-asunto').value.trim(),
    html: $id('mail-cp-html').value, server_id: parseInt($id('mail-cp-srv').value || '0', 10), categoria: $id('mail-cp-cat').value.trim() || 'servicios'};
  try {
    await _mailApi('/admin/mail/campaigns' + (id ? '/' + id : ''), {method: id ? 'PUT' : 'POST', body: JSON.stringify(body)});
    _mailSet('mail-cp-status', 'Campaña guardada (no se ha enviado nada)', true); mailResetCampaignForm(); mailLoadCampaigns();
  } catch (e) { _mailSet('mail-cp-status', e.message, false); }
}

async function mailTestCampaign(id) {
  const to = prompt('¿A qué dirección mando la prueba de esta campaña?'); if (!to) return;
  try { await _mailApi(`/admin/mail/campaigns/${id}/test`, {method: 'POST', body: JSON.stringify({to})}); alert('Prueba enviada a ' + to); }
  catch (e) { alert(e.message); }
}

async function mailStartCampaign(id) {
  const c = _mailCampaigns.find(x => x.id === id); if (!c) return;
  const srv = _mailServers.find(s => s.id === c.server_id);
  const pend = Math.max(0, c.total - c.enviados - c.fallos);
  if (!confirm(`¿Enviar «${c.nombre}» a ~${pend} contactos de la categoría «${c.categoria}»?\nRitmo: ${srv ? srv.max_por_hora : '?'} correos/hora. Puedes pausarla cuando quieras.`)) return;
  try { await _mailApi(`/admin/mail/campaigns/${id}/start`, {method: 'POST'}); mailLoadCampaigns(); } catch (e) { alert(e.message); }
}

async function mailPauseCampaign(id) {
  try { await _mailApi(`/admin/mail/campaigns/${id}/pause`, {method: 'POST'}); mailLoadCampaigns(); } catch (e) { alert(e.message); }
}

async function mailDeleteCampaign(id) {
  if (!confirm('¿Borrar esta campaña y su registro de envíos?')) return;
  try { await _mailApi('/admin/mail/campaigns/' + id, {method: 'DELETE'}); mailLoadCampaigns(); } catch (e) { alert(e.message); }
}
