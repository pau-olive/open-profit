// auth_gate.js - bloquea la app si no hay sesión (redirige a landing.html → login.html)

(() => {
    if (typeof window === 'undefined') return;

    const RETURN_TO_KEY = 'ks_return_to_v1';

    // Pages that are publicly accessible (no auth required)
    function isPublicPage() {
        const p = String(window.location.pathname || '').toLowerCase();
        return p.endsWith('/login.html') || p.endsWith('login.html')
            || p.endsWith('/landing.html') || p.endsWith('landing.html');
    }

    function redirectToLanding() {
        if (isPublicPage()) return;

        try {
            sessionStorage.setItem(RETURN_TO_KEY, window.location.href);
        } catch {}

        window.location.replace('landing.html');
    }

    async function enforce() {
        const api = window.KS_AUTH;
        if (!api || typeof api.me !== 'function') return;

        if (isPublicPage()) return;

        const token = api.getToken ? api.getToken() : '';
        if (!token) return redirectToLanding();

        const me = await api.me();
        if (!me) return redirectToLanding();
    }

    document.addEventListener('DOMContentLoaded', () => {
        enforce().catch(() => redirectToLanding());
    });
})();
