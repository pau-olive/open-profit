// worker_devices.js - UI para gestionar workers (dispositivos) desde Admin Settings

(() => {
    if (typeof window === 'undefined') return;

    const api = window.KS_AUTH;
    if (!api || typeof api.authFetch !== 'function') return;

    const $ = (sel) => document.querySelector(sel);

    function esc(s) {
        return String(s ?? '').replace(/[&<>"']/g, (c) => ({
            '&': '&amp;',
            '<': '&lt;',
            '>': '&gt;',
            '"': '&quot;',
            "'": '&#39;'
        }[c]));
    }

    function fmtLastSeen(iso) {
        if (!iso) return '-';
        try {
            const d = new Date(iso);
            if (Number.isNaN(d.getTime())) return '-';
            return d.toLocaleString();
        } catch {
            return '-';
        }
    }

    function fmtUptime(seconds) {
        const s = Number(seconds);
        if (!Number.isFinite(s) || s < 0) return '-';
        const ss = Math.floor(s);
        const h = Math.floor(ss / 3600);
        const m = Math.floor((ss % 3600) / 60);
        const r = ss % 60;
        const pad = (n) => String(n).padStart(2, '0');
        return `${h}:${pad(m)}:${pad(r)}`;
    }

    function fmtNum(v, suffix = '') {
        const n = Number(v);
        if (!Number.isFinite(n)) return '-';
        return `${n}${suffix}`;
    }

    function getNormalCapacityMax(device) {
        const max = Number(device?.normal_capacity_max ?? 0);
        return Number.isFinite(max) && max > 0 ? Math.floor(max) : 500;
    }

    function getAmazonCapacityMax(device) {
        const max = Number(device?.amazon_capacity_max ?? 0);
        return Number.isFinite(max) && max > 0 ? Math.floor(max) : 500;
    }

    async function fetchDevices() {
        const res = await api.authFetch(`${BACKEND_URL}/monitor/devices`, { method: 'GET' });
        if (!res.ok) {
            const t = await res.text().catch(() => '');
            throw new Error(t || `Error cargando dispositivos (${res.status})`);
        }
        return await res.json();
    }

    async function createDevice(name) {
        const res = await api.authFetch(`${BACKEND_URL}/monitor/devices`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ name })
        });
        if (!res.ok) {
            const t = await res.text().catch(() => '');
            throw new Error(t || `Error creando dispositivo (${res.status})`);
        }
        return await res.json();
    }

    async function patchDevice(id, patch) {
        const res = await api.authFetch(`${BACKEND_URL}/monitor/devices/${encodeURIComponent(id)}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(patch)
        });
        if (!res.ok) {
            const t = await res.text().catch(() => '');
            throw new Error(t || `Error actualizando (${res.status})`);
        }
        return await res.json();
    }

    async function deleteDevice(id) {
        const res = await api.authFetch(`${BACKEND_URL}/monitor/devices/${encodeURIComponent(id)}`, { method: 'DELETE' });
        if (!res.ok) {
            const t = await res.text().catch(() => '');
            throw new Error(t || `Error borrando (${res.status})`);
        }
        return await res.json();
    }

    async function sendCommand(id, command) {
        const res = await api.authFetch(`${BACKEND_URL}/monitor/devices/${encodeURIComponent(id)}/commands`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ command })
        });
        if (!res.ok) {
            const t = await res.text().catch(() => '');
            throw new Error(t || `Error enviando comando (${res.status})`);
        }
        return await res.json();
    }

    function renderTable(devices) {
        const host = $('#ks-devices-table');
        if (!host) return;

        if (!Array.isArray(devices) || devices.length === 0) {
            host.innerHTML = '<div class="ks-muted">No hay dispositivos. Crea uno con “Añadir dispositivo”.</div>';
            return;
        }

        host.innerHTML = `
            <table class="ks-table" style="min-width: 980px;">
                <thead>
                    <tr>
                        <th>Nombre</th>
                        <th>Estado</th>
                        <th>Última vez</th>
                        <th>CPU</th>
                        <th>RAM</th>
                        <th>Uptime</th>
                        <th>Activos</th>
                        <th>Modo</th>
                        <th>Enabled</th>
                        <th>Normal</th>
                        <th>Amazon</th>
                        <th>Sleep</th>
                        <th>Acciones</th>
                    </tr>
                </thead>
                <tbody>
                    ${devices.map(d => {
                        const online = !!d.online;
                        const estado = online ? 'ONLINE' : 'OFFLINE';
                        const mode = String(d.mode || 'off');
                        const enabled = !!d.enabled;
                        const prot = !!d.protected;
                        const cpu = d.cpu_percent;
                        const ramUsed = d.ram_used_mb;
                        const ramTotal = d.ram_total_mb;
                        const up = d.uptime_seconds;
                        const activeNormal = Number(d.active_normal_scrapers ?? 0);
                        const activeAmazon = Number(d.active_amazon_scrapers ?? 0);
                        const normalConc = Number(d.normal_concurrency ?? 1);
                        const amazonProc = Number(d.amazon_processes ?? 1);
                        const normalMax = getNormalCapacityMax(d);
                        const amazonMax = getAmazonCapacityMax(d);
                        const sleepSec = Number(d.sleep_seconds ?? 60);
                        return `
                            <tr data-device-id="${esc(d.id)}">
                                <td>
                                    <strong>${esc(d.name)}</strong>
                                    <button class="btn btn-secondary ks-dev-rename" type="button" style="margin-left:8px;">Renombrar</button>
                                    <div class="ks-muted">${esc(d.last_ip || '')}</div>
                                </td>
                                <td>${online ? '<span class="value-pill">ONLINE</span>' : '<span class="value-pill">OFFLINE</span>'}</td>
                                <td>${esc(fmtLastSeen(d.last_seen))}</td>
                                <td>${esc(fmtNum(cpu, '%'))}</td>
                                <td>${(Number.isFinite(Number(ramUsed)) && Number(ramUsed) > 0) ? esc(`${(Number(ramUsed)/1024).toFixed(1)} / ${(Number.isFinite(Number(ramTotal)) && Number(ramTotal) > 0 ? (Number(ramTotal)/1024).toFixed(1) : '?')} GB`) : '-'}</td>
                                <td>${esc(fmtUptime(up))}</td>
                                <td>${activeNormal > 0 || activeAmazon > 0 ? `<span class="value-pill">${activeNormal}N · ${activeAmazon}A</span>` : '<span class="ks-muted">0</span>'}</td>
                                <td>
                                    <select class="ks-dev-mode">
                                        <option value="off" ${mode === 'off' ? 'selected' : ''}>off</option>
                                        <option value="normal" ${mode === 'normal' ? 'selected' : ''}>normal</option>
                                        <option value="amazon" ${mode === 'amazon' ? 'selected' : ''}>amazon</option>
                                        <option value="both" ${mode === 'both' ? 'selected' : ''}>both</option>
                                    </select>
                                </td>
                                <td>
                                    <label class="toggle">
                                        <input class="ks-dev-enabled" type="checkbox" ${enabled ? 'checked' : ''}>
                                        <span class="toggle-ui"></span>
                                        <span></span>
                                    </label>
                                </td>
                                <td>
                                    <input class="ks-dev-normal" type="number" min="1" max="${esc(normalMax)}" value="${esc(normalConc)}" style="width:72px;">
                                </td>
                                <td>
                                    <input class="ks-dev-amazon" type="number" min="1" max="${esc(amazonMax)}" value="${esc(amazonProc)}" style="width:72px;">
                                </td>
                                <td>
                                    <input class="ks-dev-sleep" type="number" min="5" max="3600" value="${esc(sleepSec)}" style="width:84px;">
                                </td>
                                <td>
                                    <button class="btn btn-success ks-dev-run-normal" type="button">Normal ahora</button>
                                    <button class="btn btn-success ks-dev-run-amazon" type="button">Amazon ahora</button>
                                    <button class="btn btn-success ks-dev-run-both" type="button">Ambos ahora</button>
                                    <button class="btn btn-danger ks-dev-stop-now" type="button">Parar</button>
                                    ${prot ? '' : '<button class="btn btn-danger ks-dev-delete" type="button">Quitar</button>'}
                                </td>
                            </tr>
                        `;
                    }).join('')}
                </tbody>
            </table>
        `;
    }

    async function refresh() {
        const btn = $('#ks-devices-refresh');
        if (btn) btn.disabled = true;
        try {
            const devices = await fetchDevices();
            renderTable(devices);
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    function bindEvents() {
        const addBtn = $('#ks-devices-add');
        const refreshBtn = $('#ks-devices-refresh');
        const host = $('#ks-devices-table');
        const lastKey = $('#ks-devices-lastkey');

        if (refreshBtn) refreshBtn.addEventListener('click', () => refresh().catch(err => alert(err.message || err)));

        if (addBtn) {
            addBtn.addEventListener('click', async () => {
                const name = prompt('Nombre del dispositivo (ej: PC-oficina-1):');
                if (!name) return;
                const created = await createDevice(name.trim());

                if (lastKey) {
                    const key = created?.access_key || '';
                    const devName = created?.device?.name || '';
                    const host = (window.location && window.location.hostname) ? window.location.hostname : 'IP_DEL_SERVIDOR';
                    const origin = (window.location && window.location.origin) ? String(window.location.origin) : `http://${host}:3000`;
                    const suggested = `${origin.replace(/\/$/, '')}/api`;
                    const dockerCmd = 'powershell -ExecutionPolicy Bypass -File .\\start-docker.ps1';

                    const sh = [
                        'cd distributed-worker',
                        'chmod +x setup-worker.sh',
                        './setup-worker.sh'
                    ].join('\n');

                    const manual = [
                        'cd distributed-worker',
                        `# Edita .env: SERVER_URL=${suggested}  DEVICE_KEY=<clave>`,
                        'docker compose up -d --build'
                    ].join('\n');

                    lastKey.innerHTML = `
                        <div style="font-size:1.05em;margin-bottom:0.5rem;">
                            Dispositivo <strong>${esc(devName)}</strong> creado.
                        </div>

                        <div style="background:#1e1e2e;border:1px solid #444;border-radius:6px;padding:0.75rem 1rem;margin-bottom:1rem;">
                            <div style="color:#ccc;font-size:0.8em;margin-bottom:0.25rem;">DEVICE_KEY — copia esta clave ahora, no se volverá a mostrar</div>
                            <code style="font-size:1em;word-break:break-all;color:#f8c555;">${esc(key)}</code>
                        </div>

                        <details open style="margin-bottom:0.5rem;">
                            <summary style="cursor:pointer;font-weight:bold;padding:0.25rem 0;">
                                Tutorial — cómo instalar el worker en Windows con Docker
                            </summary>
                            <div style="padding:0.5rem 0 0 0.5rem;line-height:1.7;">

                                <div><strong>Paso 1 — Copia la carpeta <code>distributed-worker</code> al PC Windows</strong></div>
                                <div style="color:#444;font-size:0.9em;">Descárgala del servidor y ponla en el escritorio o en <code>C:\\distributed-worker</code>. Necesitas tener <strong>Docker Desktop</strong> instalado y corriendo.</div>

                                <div style="margin-top:0.75rem;"><strong>Paso 2 — Abre PowerShell dentro de esa carpeta y ejecuta</strong></div>
                                <pre style="white-space:pre-wrap;margin:0.25rem 0;">${esc(dockerCmd)}</pre>
                                <div style="color:#444;font-size:0.9em;">El script te preguntará dos cosas:</div>
                                <ul style="color:#444;font-size:0.9em;margin:0.25rem 0 0 1rem;padding:0;">
                                    <li><strong>URL o IP del servidor</strong> → escribe <code>${esc(suggested)}</code></li>
                                    <li><strong>DEVICE_KEY</strong> → pega la clave amarilla de arriba</li>
                                </ul>
                                <div style="color:#444;font-size:0.9em;margin-top:0.25rem;">Docker construirá la imagen automáticamente y arrancará el worker. La primera vez puede tardar unos minutos.</div>

                                <div style="margin-top:0.75rem;"><strong>Paso 3 — Espera a que el worker conecte</strong></div>
                                <div style="color:#444;font-size:0.9em;">Espera 20-30 segundos. Puedes ver los logs en tiempo real con:</div>
                                <pre style="white-space:pre-wrap;margin:0.25rem 0;">docker compose logs -f open_profit_worker</pre>
                                <div style="color:#444;font-size:0.9em;">Cuando veas <code>[worker] Iniciando worker remoto HTTP</code> sin errores, está listo.</div>

                                <div style="margin-top:0.75rem;"><strong>Paso 4 — Sincronizar aquí en el panel</strong></div>
                                <ol style="color:#444;font-size:0.9em;margin:0.25rem 0 0 1rem;padding:0;">
                                    <li>Vuelve a esta pestaña <strong>Dispositivos</strong>.</li>
                                    <li>Selecciona <strong>${esc(devName)}</strong> en el desplegable.</li>
                                    <li>Haz clic en <strong>Sincronizar</strong> → debes ver "Éxito" en verde.</li>
                                </ol>
                                <div style="color:#c87c00;font-size:0.85em;margin-top:0.25rem;background:#fff8e1;border-left:3px solid #f0ad4e;padding:0.4rem 0.6rem;border-radius:3px;">
                                    Si sale "Fallo", espera otros 15 segundos y vuelve a intentarlo.<br>
                                    El worker necesita enviar su primer heartbeat antes de que aparezca en el desplegable.
                                </div>

                                <div style="margin-top:0.75rem;"><strong>Paso 5 — Verificar que está funcionando</strong></div>
                                <div style="color:#444;font-size:0.9em;">
                                    En la tabla de abajo verás el dispositivo con su último heartbeat y estado.<br>
                                    Si aparece "Desconectado", abre Docker Desktop y comprueba que el contenedor <code>open_profit_worker</code> está corriendo.
                                </div>

                                <div style="margin-top:0.75rem;border-top:1px solid #ddd;padding-top:0.5rem;"><strong>¿Problemas? Reiniciar desde cero:</strong></div>
                                <pre style="white-space:pre-wrap;margin:0.25rem 0;font-size:0.85em;">${esc('docker compose down\ndel .env\npowershell -ExecutionPolicy Bypass -File .\\start-docker.ps1')}</pre>

                                <div style="margin-top:0.75rem;border-top:1px solid #ddd;padding-top:0.5rem;"><strong>Opción Linux/macOS:</strong></div>
                                <pre style="white-space:pre-wrap;margin:0.25rem 0;">${esc(sh)}</pre>

                                <div style="margin-top:0.75rem;border-top:1px solid #ddd;padding-top:0.5rem;"><strong>Opción Docker manual (sin asistente):</strong></div>
                                <pre style="white-space:pre-wrap;margin:0.25rem 0;">${esc(manual)}</pre>
                            </div>
                        </details>

                        <div class="ks-muted" style="font-size:0.82em;">Si el worker está en otro PC, no uses <strong>localhost</strong> en SERVER_URL — usa la IP o dominio del servidor.</div>
                    `;
                }
                await refresh();
            });
        }

        if (!host) return;
        host.addEventListener('change', async (ev) => {
            const tr = ev.target && ev.target.closest ? ev.target.closest('tr[data-device-id]') : null;
            if (!tr) return;
            const id = tr.getAttribute('data-device-id');

            if (ev.target.classList && ev.target.classList.contains('ks-dev-mode')) {
                const mode = ev.target.value;
                await patchDevice(id, { mode });
                return;
            }

            if (ev.target.classList && ev.target.classList.contains('ks-dev-enabled')) {
                const enabled = !!ev.target.checked;
                await patchDevice(id, { enabled });
                return;
            }

            if (ev.target.classList && ev.target.classList.contains('ks-dev-normal')) {
                const normalMax = Math.max(1, parseInt(ev.target.max || '500', 10));
                const normal_concurrency = Math.max(1, Math.min(normalMax, parseInt(ev.target.value || '1', 10)));
                ev.target.value = String(normal_concurrency);
                await patchDevice(id, { normal_concurrency });
                return;
            }

            if (ev.target.classList && ev.target.classList.contains('ks-dev-amazon')) {
                const amazonMax = Math.max(1, parseInt(ev.target.max || '500', 10));
                const amazon_processes = Math.max(1, Math.min(amazonMax, parseInt(ev.target.value || '1', 10)));
                ev.target.value = String(amazon_processes);
                await patchDevice(id, { amazon_processes });
                return;
            }

            if (ev.target.classList && ev.target.classList.contains('ks-dev-sleep')) {
                const sleep_seconds = Math.max(5, Math.min(3600, parseInt(ev.target.value || '60', 10)));
                ev.target.value = String(sleep_seconds);
                await patchDevice(id, { sleep_seconds });
                return;
            }
        });

        host.addEventListener('click', async (ev) => {
            const tr = ev.target && ev.target.closest ? ev.target.closest('tr[data-device-id]') : null;
            if (!tr) return;
            const id = tr.getAttribute('data-device-id');

            if (ev.target.classList && ev.target.classList.contains('ks-dev-rename')) {
                const currentNameEl = tr.querySelector('td strong');
                const currentName = currentNameEl ? currentNameEl.textContent : '';
                const name = prompt('Nuevo nombre del dispositivo:', currentName || '');
                if (!name) return;
                await patchDevice(id, { name: name.trim() });
                await refresh();
                return;
            }

            if (ev.target.classList && ev.target.classList.contains('ks-dev-delete')) {
                if (!confirm('¿Quitar este dispositivo? (se invalidará su clave)')) return;
                await deleteDevice(id);
                await refresh();
                return;
            }

            if (ev.target.classList && ev.target.classList.contains('ks-dev-run-normal')) {
                await sendCommand(id, 'run_normal_once');
                alert('Comando enviado: normal');
                return;
            }

            if (ev.target.classList && ev.target.classList.contains('ks-dev-run-amazon')) {
                await sendCommand(id, 'run_amazon_once');
                alert('Comando enviado: amazon');
                return;
            }

            if (ev.target.classList && ev.target.classList.contains('ks-dev-run-both')) {
                await sendCommand(id, 'run_both_once');
                alert('Comando enviado: ambos');
                return;
            }

            if (ev.target.classList && ev.target.classList.contains('ks-dev-stop-now')) {
                // 1) Parar “config” para que no siga ejecutando
                await patchDevice(id, { enabled: false, mode: 'off' });
                // 2) Parar “ya” el ciclo actual (best-effort)
                try {
                    await sendCommand(id, 'stop_now');
                } catch {
                    // si el backend no lo soporta (o versión vieja), al menos queda off
                }
                alert('Parada solicitada');
                return;
            }
        });
    }

    function init() {
        if (!$('#ks-devices-table')) return;
        bindEvents();
        refresh().catch(() => {});
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
