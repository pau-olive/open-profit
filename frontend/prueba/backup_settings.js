// backup_settings.js - pestaña Backup en settings.html

(() => {
    function qs(id) {
        return document.getElementById(id);
    }

    function safeText(v) {
        return String(v ?? '').replace(/[<>]/g, '').trim();
    }

    function setStatus(msg, ok = true) {
        const el = qs('ks-backup-status');
        if (!el) return;
        el.textContent = msg || '';
        el.className = ok ? 'ks-status-ok' : 'ks-status-err';
    }

    function setRestoreStatus(msg, ok = true) {
        const el = qs('ks-restore-status');
        if (!el) return;
        el.textContent = msg || '';
        el.className = ok ? 'ks-status-ok' : 'ks-status-err';
    }

    function setBusy(busy) {
        const ids = ['ks-backup-save', 'ks-backup-run', 'ks-backup-download', 'ks-restore-run', 'ks-restore-refresh-files'];
        for (const id of ids) {
            const btn = qs(id);
            if (btn) btn.disabled = !!busy;
        }
    }

    function setProgress(prefix, pct, msg) {
           const fill = qs('ks-op-progress-fill');
           const text = qs('ks-op-progress-text');
           const hint = qs('ks-op-progress-msg');
        const p = Math.max(0, Math.min(100, Number(pct || 0)));
        if (fill) fill.style.width = `${p}%`;
        if (text) text.textContent = `${Math.round(p)}%`;
        if (hint) hint.textContent = safeText(msg || '—') || '—';
    }

    function getFilenameFromDisposition(disposition) {
        const d = String(disposition || '');
        const m = /filename\*=UTF-8''([^;]+)|filename="?([^";]+)"?/i.exec(d);
        const raw = decodeURIComponent(m?.[1] || m?.[2] || '');
        return raw || '';
    }

    async function loadSettings() {
        const api = window.KS_AUTH;
        if (!api) return;

        const res = await api.authFetch(`${BACKEND_URL}/admin/backup/settings`, { method: 'GET' });
        if (res.status === 403) {
            setStatus('Solo administrador: acceso a Backup restringido.', false);
            return;
        }
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            setStatus(txt || 'No se pudieron cargar los ajustes de backup', false);
            return;
        }

        const data = await res.json();
        qs('ks-backup-dest').value = safeText(data.dest_dir || '');
        const mode = safeText(data.schedule_mode || 'daily') || 'daily';
        const time = safeText(data.schedule_time || '03:00') || '03:00';
        const weekday = String(data.schedule_weekday ?? '0');

        const modeSel = qs('ks-backup-schedule-mode');
        if (modeSel) modeSel.value = (mode === 'weekly') ? 'weekly' : 'daily';
        const timeEl = qs('ks-backup-time');
        if (timeEl) timeEl.value = time;
        const wdEl = qs('ks-backup-weekday');
        if (wdEl) wdEl.value = weekday;
        toggleWeekdayRow();
        qs('ks-backup-include-logs').checked = (data.include_logs !== false);
        qs('ks-backup-allow-role').value = safeText(data.allow_role || 'admin') || 'admin';

        qs('ks-backup-last').textContent = safeText(data.last_run_at || '—');
        qs('ks-backup-next').textContent = safeText(data.next_run_at || '—');

        await loadServerFiles();
    }

    async function loadServerFiles() {
        const api = window.KS_AUTH;
        if (!api) return;

        const list = qs('ks-restore-server-files');
        const hint = qs('ks-restore-server-files-hint');
        if (list) list.innerHTML = '';

        const res = await api.authFetch(`${BACKEND_URL}/admin/backup/files`, { method: 'GET' });
        if (!res.ok) {
            if (hint) hint.textContent = 'No se pudo cargar la lista de backups del servidor.';
            return;
        }

        const data = await res.json().catch(() => null);
        const files = Array.isArray(data?.files) ? data.files : [];
        const destDir = safeText(data?.dest_dir || '');

        for (const item of files) {
            if (!list) break;
            const option = document.createElement('option');
            option.value = safeText(item?.path || '');
            option.label = safeText(item?.name || item?.path || '');
            list.appendChild(option);
        }

        if (hint) {
            hint.textContent = files.length
                ? `Backups detectados en ${destDir || 'la carpeta configurada'}: ${files.length}`
                : `No hay .zip en ${destDir || 'la carpeta configurada'}.`;
        }
    }

    let pollTimer = null;
    async function pollStatusOnce() {
        const api = window.KS_AUTH;
        if (!api) return;

        const res = await api.authFetch(`${BACKEND_URL}/admin/backup/status`, { method: 'GET' });
        if (!res.ok) return;
        const st = await res.json().catch(() => null);
        if (!st) return;

        const op = safeText(st.operation || '');
        const pct = Number(st.progress ?? 0);
        const msg = safeText(st.message || '');
        const done = !!st.done;

        // Siempre pintamos ambos, pero solo uno se moverá normalmente
            const opLabel = op === 'restore' ? 'Restauración' : (op === 'backup' ? 'Backup' : '');
            const composedMsg = opLabel ? `${opLabel}: ${msg || '—'}` : (msg || '—');
            setProgress('op', pct, composedMsg);

        // Solo paramos cuando el backend marque done
        if (done) {
            stopPolling();
            await loadSettings();
            await loadServerFiles();
        }
    }

    function startPolling() {
        stopPolling();
        pollTimer = setInterval(() => {
            pollStatusOnce().catch(() => {});
        }, 800);
        pollStatusOnce().catch(() => {});
    }

    function stopPolling() {
        if (pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
        }
    }

    function collectSettings() {
        const dest_dir = String(qs('ks-backup-dest').value || '').trim();
        const include_logs = !!qs('ks-backup-include-logs').checked;
        const allow_role = String(qs('ks-backup-allow-role').value || 'admin').trim();

        const schedule_mode = String(qs('ks-backup-schedule-mode')?.value || 'daily').trim();
        const schedule_time = String(qs('ks-backup-time')?.value || '03:00').trim();
        const schedule_weekday = Number(qs('ks-backup-weekday')?.value || 0);

        return {
            enabled: true,
            dest_dir,
            include_logs,
            allow_role,
            schedule_mode,
            schedule_time,
            schedule_weekday,
        };
    }

    function toggleWeekdayRow() {
        const mode = String(qs('ks-backup-schedule-mode')?.value || 'daily');
        const row = qs('ks-backup-weekday-row');
        if (!row) return;
        row.style.display = (mode === 'weekly') ? '' : 'none';
    }

    async function persistSettings({ showStatus = true, requireDest = true } = {}) {
        const api = window.KS_AUTH;
        if (!api) return false;

        if (showStatus) setStatus('');
        try {
            const payload = collectSettings();
            if (requireDest && !payload.dest_dir) {
                setStatus('Indica una carpeta destino (ruta del servidor) para programar backups.', false);
                qs('ks-backup-dest')?.focus?.();
                return false;
            }

            if (!/^\d{2}:\d{2}$/.test(String(payload.schedule_time || ''))) {
                setStatus('Hora inválida. Usa formato HH:MM', false);
                qs('ks-backup-time')?.focus?.();
                return false;
            }

            if (payload.schedule_mode !== 'daily' && payload.schedule_mode !== 'weekly') {
                setStatus('Programación inválida', false);
                return false;
            }
            const res = await api.authFetch(`${BACKEND_URL}/admin/backup/settings`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload),
            });

            if (res.status === 403) {
                setStatus('Solo administrador: no puedes guardar ajustes de backup.', false);
                return false;
            }
            if (!res.ok) {
                const txt = await res.text().catch(() => '');
                setStatus(txt || 'No se pudo guardar la configuración', false);
                return false;
            }

            const data = await res.json().catch(() => null);
            if (showStatus) setStatus('Programación guardada', true);
            if (data && typeof data === 'object') {
                qs('ks-backup-last').textContent = safeText(data.last_run_at || qs('ks-backup-last').textContent);
                qs('ks-backup-next').textContent = safeText(data.next_run_at || qs('ks-backup-next').textContent);
            }
            return true;
        } catch (e) {
            setStatus(e?.message || 'Error guardando configuración', false);
            return false;
        }
    }

    async function saveSettings() {
        const api = window.KS_AUTH;
        if (!api) return;

        setStatus('');
        setBusy(true);
        try {
            await persistSettings({ showStatus: true, requireDest: true });
        } finally {
            setBusy(false);
        }
    }

    async function runServerBackup() {
        const api = window.KS_AUTH;
        if (!api) return;

        setStatus('');
        const dest = String(qs('ks-backup-dest')?.value || '').trim();
        if (!dest) {
            setStatus('Primero indica la carpeta destino (ruta del servidor).', false);
            qs('ks-backup-dest')?.focus?.();
            return;
        }
        setBusy(true);
        try {
            const saved = await persistSettings({ showStatus: false, requireDest: true });
            if (!saved) return;
            const res = await api.authFetch(`${BACKEND_URL}/admin/backup/run`, { method: 'POST' });
            if (res.status === 403) {
                setStatus('Solo administrador: no puedes ejecutar backup en servidor.', false);
                return;
            }
            if (!res.ok) {
                const txt = await res.text().catch(() => '');
                setStatus(txt || 'No se pudo crear el backup en servidor', false);
                return;
            }
            setStatus('Backup iniciado en el servidor…', true);
            startPolling();
        } catch (e) {
            setStatus(e?.message || 'Error creando backup en servidor', false);
        } finally {
            setBusy(false);
        }
    }

    async function downloadBackupNow() {
        const api = window.KS_AUTH;
        if (!api) return;

        setStatus('');
        setBusy(true);
        try {
            await persistSettings({ showStatus: false, requireDest: false });
            const res = await api.authFetch(`${BACKEND_URL}/admin/backup/download`, { method: 'GET' });
            if (res.status === 403) {
                setStatus('No tienes permisos para descargar backups.', false);
                return;
            }
            if (!res.ok) {
                const txt = await res.text().catch(() => '');
                setStatus(txt || 'No se pudo generar el backup', false);
                return;
            }

            const blob = await res.blob();
            const disp = res.headers.get('Content-Disposition');
            const filename = getFilenameFromDisposition(disp) || `kingstar_backup_${new Date().toISOString().replace(/[:.]/g, '-')}.zip`;

            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = filename;
            document.body.appendChild(a);
            a.click();
            a.remove();
            URL.revokeObjectURL(url);

            setStatus('Descarga iniciada', true);
            startPolling();
        } catch (e) {
            setStatus(e?.message || 'Error descargando backup', false);
        } finally {
            setBusy(false);
        }
    }

    async function restoreNow() {
        const api = window.KS_AUTH;
        if (!api) return;

        setRestoreStatus('');
        setStatus('');

        setBusy(true);
        try {
            const serverPath = String(qs('ks-restore-server-path')?.value || '').trim();
            const fileInput = qs('ks-restore-upload');
            const file = fileInput?.files?.[0] || null;

            let res;
            if (file) {
                const ok = confirm('ADVERTENCIA: Esto va a RESTAURAR TODO el sistema (BD + configuración) y puede borrar datos actuales. ¿Quieres continuar?');
                if (!ok) return;
                const fd = new FormData();
                fd.append('file', file, file.name);
                res = await api.authFetch(`${BACKEND_URL}/admin/backup/restore`, {
                    method: 'POST',
                    body: fd,
                });
            } else if (serverPath) {
                const ok = confirm('ADVERTENCIA: Esto va a RESTAURAR TODO el sistema (BD + configuración) y puede borrar datos actuales. ¿Quieres continuar?');
                if (!ok) return;
                res = await api.authFetch(`${BACKEND_URL}/admin/backup/restore-from-path`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ file_path: serverPath }),
                });
            } else {
                setRestoreStatus('Selecciona un .zip o indica una ruta de servidor', false);
                // Abrir el selector para que el usuario elija el ZIP
                try {
                    fileInput?.click?.();
                } catch {
                    // no-op
                }
                return;
            }

            if (res.status === 403) {
                setRestoreStatus('Solo administrador: no puedes restaurar.', false);
                return;
            }
            if (!res.ok) {
                const txt = await res.text().catch(() => '');
                setRestoreStatus(txt || 'No se pudo iniciar la restauración', false);
                return;
            }

            setRestoreStatus('Restauración iniciada…', true);
            startPolling();
        } catch (e) {
            setRestoreStatus(e?.message || 'Error restaurando', false);
        } finally {
            setBusy(false);
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        if (!qs('backup-tab')) return;

        qs('ks-backup-save')?.addEventListener('click', () => saveSettings());
        qs('ks-backup-run')?.addEventListener('click', () => runServerBackup());
        qs('ks-backup-download')?.addEventListener('click', () => downloadBackupNow());
        qs('ks-restore-refresh-files')?.addEventListener('click', () => loadServerFiles().catch(() => {
            setRestoreStatus('No se pudo cargar la lista de backups del servidor', false);
        }));
        qs('ks-restore-run')?.addEventListener('click', () => restoreNow());

        qs('ks-backup-schedule-mode')?.addEventListener('change', () => toggleWeekdayRow());

        // Estado inicial de progreso (backup/restauración)
        setProgress('op', 0, '—');

        loadSettings().catch(() => {
            setStatus('No se pudo cargar la configuración de backup', false);
        });

        // Si hay operación activa, enganchar polling
        setTimeout(() => startPolling(), 300);
    });
})();
