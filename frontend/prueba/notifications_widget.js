// notifications_widget.js — campanita de notificaciones (izquierda de Cuenta)
(() => {
    const POLL_MS = 30_000;
    let _open = false;
    let _timer = null;
    let _badgeEl = null;
    let _count = 0;
    let _listEl = null;
    let _cachedNotifs = [];

    const esc = v => String(v ?? '').replace(/[<>]/g, '').trim();
    const api = () => window.KS_AUTH;
    const base = () => window.BACKEND_URL || '/api';

    // ── Tiempo relativo ──
    function ago(iso) {
        if (!iso) return '';
        const d = Date.now() - new Date(iso).getTime();
        const m = Math.floor(d / 60000);
        if (m < 1) return 'ahora';
        if (m < 60) return `${m} min`;
        const h = Math.floor(m / 60);
        if (h < 24) return `${h}h`;
        return `${Math.floor(h / 24)}d`;
    }

    // ── Nivel → color punto ──
    function dotColor(nivel) {
        switch ((nivel || '').toLowerCase()) {
            case 'critical': return '#e74c3c';
            case 'error':    return '#e67e22';
            case 'warning':  return '#f1c40f';
            default:         return '#3498db';
        }
    }

    // ── API calls ──
    async function doFetch(path, opts) {
        const a = api();
        if (!a?.authFetch) return null;
        try {
            const r = await a.authFetch(`${base()}${path}`, opts);
            return r.ok ? await r.json() : null;
        } catch { return null; }
    }
    const getNotifs  = (unread) => doFetch(`/notificaciones?limit=60${unread ? '&solo_no_leidas=true' : ''}`);
    const readAll    = () => doFetch('/notificaciones/leer-todas', { method: 'POST' });
    const readOne    = (id) => doFetch(`/notificaciones/${id}/leer`, { method: 'POST' });
    const deleteOne  = (id) => doFetch(`/notificaciones/${id}`, { method: 'DELETE' });
    const deleteAll  = () => doFetch('/notificaciones', { method: 'DELETE' });

    // ── Badge ──
    function setBadge(n) {
        _count = Math.max(0, n);
        if (!_badgeEl) return;
        _badgeEl.textContent = _count > 99 ? '99+' : String(_count);
        _badgeEl.style.display = _count > 0 ? '' : 'none';
    }

    // ── Render lista (más antigua arriba → más reciente abajo) ──
    function render(notifs) {
        _cachedNotifs = notifs || [];
        if (!_listEl) return;
        _listEl.innerHTML = '';

        if (!_cachedNotifs.length) {
            _listEl.innerHTML = `
                <div class="ks-n-empty">
                    <svg width="36" height="36" viewBox="0 0 24 24" fill="none" stroke="#bbb" stroke-width="1.5"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>
                    <span>No hay notificaciones</span>
                </div>`;
            return;
        }

        // Orden: más antigua primero (así se scrollea hacia abajo para lo más nuevo)
        const sorted = [..._cachedNotifs].reverse();

        for (const n of sorted) {
            const row = document.createElement('div');
            row.className = 'ks-n-row' + (n.leida ? ' ks-n-read' : '');
            row.dataset.id = n.id;

            row.innerHTML = `
                <button class="ks-n-dismiss" title="Eliminar" aria-label="Eliminar notificación">
                    <svg width="10" height="10" viewBox="0 0 10 10"><path d="M1 1l8 8M9 1l-8 8" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>
                </button>
                <span class="ks-n-dot" style="background:${dotColor(n.nivel)}"></span>
                <div class="ks-n-content">
                    <div class="ks-n-text">${esc(n.mensaje)}</div>
                    <div class="ks-n-meta">${ago(n.fecha)}</div>
                </div>
            `;

            // Cruz = eliminar notificación individual
            row.querySelector('.ks-n-dismiss').addEventListener('click', async (ev) => {
                ev.stopPropagation();
                await deleteOne(n.id);
                row.remove();
                if (!n.leida) setBadge(_count - 1);
                _cachedNotifs = _cachedNotifs.filter(x => x.id !== n.id);
                if (!_cachedNotifs.length) render([]);
            });

            // Click en la fila = marcar leída
            row.addEventListener('click', async () => {
                if (n.leida) return;
                await readOne(n.id);
                n.leida = true;
                row.classList.add('ks-n-read');
                setBadge(_count - 1);
            });

            _listEl.appendChild(row);
        }

        // Scroll abajo (más reciente visible)
        _listEl.scrollTop = _listEl.scrollHeight;
    }

    // ── Init ──
    async function init() {
        const header = document.querySelector('.header');
        if (!header || document.getElementById('ks-notif-btn')) return;

        // Contenedor
        const wrap = document.createElement('div');
        wrap.className = 'ks-n-wrap';

        // Botón campana — mismo estilo que .ks-tab-icon
        const btn = document.createElement('button');
        btn.id = 'ks-notif-btn';
        btn.className = 'ks-n-btn';
        btn.type = 'button';
        btn.title = 'Notificaciones';
        btn.innerHTML = `
            <svg class="ks-n-icon" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none"
                 stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/>
                <path d="M13.73 21a2 2 0 0 1-3.46 0"/>
            </svg>
            <span class="ks-n-badge" style="display:none"></span>
        `;
        _badgeEl = btn.querySelector('.ks-n-badge');

        // Panel desplegable
        const panel = document.createElement('div');
        panel.className = 'ks-n-panel';
        panel.innerHTML = `
            <div class="ks-n-header">
                <span>Notificaciones</span>
                <div class="ks-n-actions">
                    <button class="ks-n-hdr-btn" id="ks-n-mark-read" title="Marcar todo leído">
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>
                    </button>
                    <button class="ks-n-hdr-btn" id="ks-n-clear" title="Borrar todo">
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/></svg>
                    </button>
                </div>
            </div>
            <div class="ks-n-list"></div>
        `;
        _listEl = panel.querySelector('.ks-n-list');

        wrap.appendChild(btn);
        wrap.appendChild(panel);

        // Mover iconos fuera del nav: [Notas] -> [Guardados] -> [Campana]
        const guardadosLink = header.querySelector('.ks-tab-icon[href="guardados.html"]');
        const notasBtn = document.getElementById('btn-notas');
        
        if (notasBtn) {
            notasBtn.classList.add('ks-notas-header');
        }
        if (guardadosLink) {
            guardadosLink.classList.add('ks-guardados-header');
        }

        const accountWrap = header.querySelector('.ks-account-wrap');
        const refNode = accountWrap || null;
        
        if (notasBtn) header.insertBefore(notasBtn, refNode);
        if (guardadosLink) header.insertBefore(guardadosLink, refNode);
        header.insertBefore(wrap, refNode);

        // Eventos
        function close() { _open = false; wrap.classList.remove('open'); }
        function toggle() {
            _open = !_open;
            wrap.classList.toggle('open', _open);
            if (_open) refresh();
        }

        btn.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); toggle(); });
        document.addEventListener('click', (e) => { if (_open && !wrap.contains(e.target)) close(); });
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(); });

        panel.querySelector('#ks-n-mark-read').addEventListener('click', async (e) => {
            e.stopPropagation();
            await readAll();
            setBadge(0);
            _listEl.querySelectorAll('.ks-n-row').forEach(el => el.classList.add('ks-n-read'));
            _cachedNotifs.forEach(n => n.leida = true);
        });

        panel.querySelector('#ks-n-clear').addEventListener('click', async (e) => {
            e.stopPropagation();
            await deleteAll();
            setBadge(0);
            render([]);
        });

        // Primera carga + polling
        async function refresh() {
            const d = await getNotifs(false);
            if (!d) return;
            setBadge(d.no_leidas || 0);
            render(d.notificaciones || []);
        }
        async function poll() {
            const d = await getNotifs(true);
            if (d) setBadge(d.no_leidas || 0);
        }

        poll();
        _timer = setInterval(poll, POLL_MS);
    }

    document.addEventListener('DOMContentLoaded', () => { init().catch(() => {}); });
})();
