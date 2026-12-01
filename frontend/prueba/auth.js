// auth.js - auth mínima (Bearer JWT) para UI estática

(() => {
    if (typeof window === 'undefined') return;

    const KS_UI_SETTINGS_KEY = 'ks_ui_settings_v1';

    function safeGet(storage, key) {
        try {
            return String(storage.getItem(key) || '').trim();
        } catch {
            return '';
        }
    }

    function safeSet(storage, key, value) {
        try {
            storage.setItem(key, String(value));
        } catch {
            // no-op
        }
    }

    function safeRemove(storage, key) {
        try {
            storage.removeItem(key);
        } catch {
            // no-op
        }
    }

    function getBackendOverrideFromUiSettings() {
        try {
            const raw = safeGet(localStorage, KS_UI_SETTINGS_KEY);
            if (!raw) return '';
            const parsed = JSON.parse(raw);
            const v = String(parsed?.backendUrlOverride || '').trim();
            return v;
        } catch {
            return '';
        }
    }

    function getBackendPortFromUiSettings() {
        try {
            const raw = safeGet(localStorage, KS_UI_SETTINGS_KEY);
            if (!raw) return 8000;
            const parsed = JSON.parse(raw);
            const n = Number(parsed?.backendPort ?? 8000);
            if (!Number.isFinite(n)) return 8000;
            const port = Math.max(1, Math.min(65535, Math.trunc(n)));
            return port;
        } catch {
            return 8000;
        }
    }

    function buildLocalBackendUrl() {
        const port = getBackendPortFromUiSettings();
        return `http://127.0.0.1:${port}`;
    }

    function setBackendUrl(url) {
        window.BACKEND_URL = String(url || '').trim();
    }

    // 1) Si el usuario ya configuró override en el Panel Ajustable, respetarlo en TODAS las páginas.
    const override = getBackendOverrideFromUiSettings();
    if (override) {
        setBackendUrl(override);
    }

    // 2) Default:
    // - En producción / detrás de Nginx: usar /api (mismo origen)
    // - En local sin Nginx: usar backend directo (CORS ya está permitido)
    if (typeof BACKEND_URL === 'undefined' || !String(window.BACKEND_URL || '').trim()) {
        const proto = String(location.protocol || '');
        const host = String(location.hostname || '');
        const port = String(location.port || '');

        const isFile = proto === 'file:';

        if (isFile) {
            setBackendUrl(buildLocalBackendUrl());
        } else {
            // En local (Live Server, docker compose de demo...) se prueba primero el proxy /api;
            // si no existe, el paso 3 cambia al backend directo.
            setBackendUrl('/api');
        }
    }

    // 3) Autodetección suave: si estamos en /api pero no hay proxy, cambiar a backend directo.
    //    Esto evita tener que configurar nada cuando sirves el frontend con un server simple.
    (async () => {
        try {
            if (String(window.BACKEND_URL || '') !== '/api') return;
            const ctrl = new AbortController();
            const t = setTimeout(() => ctrl.abort(), 1200);
            const res = await fetch('/api/openapi.json', {
                method: 'GET',
                cache: 'no-store',
                signal: ctrl.signal,
                headers: { 'Accept': 'application/json' }
            }).catch(() => null);
            clearTimeout(t);
            if (res && res.ok) return;
            setBackendUrl(buildLocalBackendUrl());
        } catch {
            // ignore
        }
    })();

    const TOKEN_KEY = 'ks_auth_token_v1';

    function getToken() {
        // Prioridad: sesión (más segura) y fallback: persistente
        const inSession = safeGet(sessionStorage, TOKEN_KEY);
        if (inSession) return inSession;
        return safeGet(localStorage, TOKEN_KEY);
    }

    function setToken(token, { remember = false } = {}) {
        const t = String(token || '').trim();
        if (!t) {
            safeRemove(sessionStorage, TOKEN_KEY);
            safeRemove(localStorage, TOKEN_KEY);
            return;
        }

        if (remember) {
            safeSet(localStorage, TOKEN_KEY, t);
            safeRemove(sessionStorage, TOKEN_KEY);
        } else {
            safeSet(sessionStorage, TOKEN_KEY, t);
            safeRemove(localStorage, TOKEN_KEY);
        }
    }

    async function login(email, password, { remember = false } = {}) {
        const body = new URLSearchParams();
        body.set('username', String(email || '').trim());
        body.set('password', String(password || ''));

        const res = await fetch(`${BACKEND_URL}/auth/bearer/login`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/x-www-form-urlencoded',
                'Accept': 'application/json',
            },
            body,
        });

        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            let msg = '';
            try {
                const json = JSON.parse(txt);
                const detail = String(json?.detail || '').toUpperCase();
                if (detail === 'LOGIN_BAD_CREDENTIALS') {
                    msg = 'Usuario o contraseña incorrectos';
                } else if (detail === 'LOGIN_USER_NOT_VERIFIED') {
                    msg = 'Tu cuenta no está verificada';
                } else if (detail.includes('INACTIVE')) {
                    msg = 'Tu cuenta está desactivada';
                } else if (json?.detail) {
                    msg = String(json.detail);
                }
            } catch {}
            throw new Error(msg || 'No se pudo iniciar sesión. Comprueba tus datos.');
        }

        const data = await res.json();
        const token = data?.access_token;
        if (!token) throw new Error('Login: token no recibido');
        setToken(token, { remember });
        return token;
    }

    function logout() {
        setToken('');
    }

    async function me() {
        const token = getToken();
        if (!token) return null;

        const res = await fetch(`${BACKEND_URL}/account/me`, {
            method: 'GET',
            headers: {
                'Accept': 'application/json',
                'Authorization': `Bearer ${token}`,
            },
        });

        if (res.status === 401 || res.status === 403) {
            setToken('');
            return null;
        }
        if (!res.ok) return null;
        return await res.json();
    }

    async function authFetch(url, options = {}) {
        const token = getToken();
        const headers = new Headers(options.headers || {});
        if (token) headers.set('Authorization', `Bearer ${token}`);
        if (!headers.has('Accept')) headers.set('Accept', 'application/json');

        const res = await fetch(url, {
            ...options,
            headers,
        });

        if (res.status === 401) {
            setToken('');
            // Evitar bucle si ya estamos en la página de login
            if (!window.location.pathname.endsWith('login.html') && !window._ks_session_expired) {
                window._ks_session_expired = true;
                alert('Tu sesión ha expirado. Por favor vuelve a iniciar sesión.');
                window.location.href = 'login.html';
            }
        }
        if (res.status === 403) {
            setToken('');
        }
        return res;
    }

    window.KS_AUTH = {
        TOKEN_KEY,
        getToken,
        setToken,
        login,
        logout,
        me,
        authFetch,
    };
})();
