// guardados_store.js - almacenamiento local (localStorage) para "Guardados"

(() => {
    const KEY = 'ks_guardados_v1';
    const UI_LOGS_KEY = 'ks_ui_logs_v1';
    const UI_LOGS_MAX = 2000;

    function safeReadUiLogs() {
        try {
            const raw = localStorage.getItem(UI_LOGS_KEY);
            if (!raw) return [];
            const parsed = JSON.parse(raw);
            return Array.isArray(parsed) ? parsed : [];
        } catch {
            return [];
        }
    }

    function safeWriteUiLogs(items) {
        try {
            localStorage.setItem(UI_LOGS_KEY, JSON.stringify(items || []));
            return true;
        } catch {
            return false;
        }
    }

    function pushUiLog(entry) {
        try {
            const items = safeReadUiLogs();
            items.push({
                ts: new Date().toISOString(),
                level: 'INFO',
                category: 'productos_guardados',
                ...entry,
            });
            const trimmed = items.length > UI_LOGS_MAX ? items.slice(items.length - UI_LOGS_MAX) : items;
            safeWriteUiLogs(trimmed);

            // Best-effort: persistir también en backend (Docker store)
            const backendUrl = getBackendUrl();
            if (backendUrl) {
                const payload = {
                    category: 'productos_guardados',
                    message: String(entry?.message || 'Evento UI'),
                    level: 'INFO',
                    fields: {
                        ...(entry || {}),
                    },
                };
                delete payload.fields.message;

                fetch(`${backendUrl}/logs/ui-event`, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'Accept': 'application/json'
                    },
                    body: JSON.stringify(payload),
                }).catch(() => {});
            }
        } catch {
            // no-op
        }
    }

    function getBackendUrl() {
        try {
            const fromGlobal = (typeof window !== 'undefined' && window.BACKEND_URL) ? String(window.BACKEND_URL).trim() : '';
            if (fromGlobal) return fromGlobal;
            if (typeof window === 'undefined' || !window.location) return '';
            return '/api';
        } catch {
            return '';
        }
    }

    function safeParse(raw) {
        try {
            const v = JSON.parse(raw);
            return v;
        } catch {
            return null;
        }
    }

    function readAll() {
        const raw = localStorage.getItem(KEY);
        const parsed = safeParse(raw);
        if (!parsed || typeof parsed !== 'object') return {};
        return parsed;
    }

    function writeAll(map) {
        try {
            localStorage.setItem(KEY, JSON.stringify(map || {}));
            return true;
        } catch (e) {
            console.warn('No se pudo guardar en localStorage:', e);
            return false;
        }
    }

    function toId(id) {
        if (id == null) return '';
        return String(id).trim();
    }

    function pick(item) {
        if (!item || typeof item !== 'object') return null;
        const id = toId(item.id);
        if (!id) return null;

        // Guardar un snapshot mínimo útil para renderizar la lista.
        return {
            id: Number.isFinite(Number(id)) ? Number(id) : id,
            saved_at: new Date().toISOString(),

            nombre: item.nombre ?? '-',
            nombre_base: item.nombre_base ?? null,
            nombre_proveedor: item.nombre_proveedor ?? null,
            proveedor: item.proveedor ?? null,

            url_amazon: item.url_amazon ?? null,
            url_proveedor: item.url_proveedor ?? null,

            imagen: item.imagen ?? null,
            imagen_proveedor: item.imagen_proveedor ?? null,

            precio_amazon: item.precio_amazon ?? null,
            precio_proveedor: item.precio_proveedor ?? null,

            amazon_available: item.amazon_available ?? null,
            proveedor_available: item.proveedor_available ?? null,

            margen_fba: item.margen_fba ?? null,
            margen_fbm: item.margen_fbm ?? null,
            beneficio_fba: item.beneficio_fba ?? null,
            beneficio_fbm: item.beneficio_fbm ?? null,
            fba_fee: item.fba_fee ?? null,
            similitud: item.similitud ?? null,
        };
    }

    function has(id) {
        const map = readAll();
        return !!map[toId(id)];
    }

    function add(item) {
        const payload = pick(item);
        if (!payload) return false;

        const map = readAll();
        map[toId(payload.id)] = payload;
        const ok = writeAll(map);
        if (ok) {
            pushUiLog({
                message: 'Guardado',
                id: payload.id,
                nombre: payload.nombre,
                url_amazon: payload.url_amazon,
                url_proveedor: payload.url_proveedor,
            });
        }
        return ok;
    }

    function remove(id) {
        const map = readAll();
        const key = toId(id);
        if (!key) return false;
        const prev = map[key];
        if (prev == null) return true;
        delete map[key];
        const ok = writeAll(map);
        if (ok) {
            pushUiLog({
                message: 'Quitado',
                id: prev?.id ?? key,
                nombre: prev?.nombre ?? null,
                url_amazon: prev?.url_amazon ?? null,
                url_proveedor: prev?.url_proveedor ?? null,
            });
        }
        return ok;
    }

    function toggle(item) {
        const id = toId(item?.id);
        if (!id) return { ok: false, saved: false };
        if (has(id)) {
            const ok = remove(id);
            return { ok, saved: false };
        }
        const ok = add(item);
        return { ok, saved: true };
    }

    function list() {
        const map = readAll();
        const items = Object.values(map);
        items.sort((a, b) => String(b?.saved_at || '').localeCompare(String(a?.saved_at || '')));
        return items;
    }

    function update(id, patch) {
        const key = toId(id);
        if (!key) return false;

        const map = readAll();
        const prev = map[key];
        if (!prev) return false;

        const next = {
            ...prev,
            ...(patch && typeof patch === 'object' ? patch : {}),
            id: prev.id,
            saved_at: prev.saved_at,
        };

        map[key] = next;
        const ok = writeAll(map);
        if (ok) {
            pushUiLog({
                message: 'Actualizado',
                id: next.id,
                nombre: next.nombre,
            });
        }
        return ok;
    }

    function clear() {
        return writeAll({});
    }

    window.KS_GUARDADOS = {
        KEY,
        has,
        add,
        remove,
        toggle,
        list,
        update,
        clear,
    };
})();
