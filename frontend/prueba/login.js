// login.js - pantalla de login

(() => {
    const RETURN_TO_KEY = 'ks_return_to_v1';

    function qs(id) {
        return document.getElementById(id);
    }

    function isRememberChecked() {
        return !!qs('ks-remember')?.checked;
    }

    function setStatus(msg, ok = true) {
        const el = qs('ks-login-status');
        if (!el) return;
        el.textContent = msg || '';
        el.className = ok ? 'ks-status-ok' : 'ks-status-err';
    }

    function getReturnTo() {
        try {
            const v = sessionStorage.getItem(RETURN_TO_KEY);
            return String(v || '').trim();
        } catch {
            return '';
        }
    }

    function clearReturnTo() {
        try {
            sessionStorage.removeItem(RETURN_TO_KEY);
        } catch {}
    }

    async function init() {
        const api = window.KS_AUTH;
        if (!api) return;

        // Si ya hay sesión válida, volver al destino o index
        const me = await api.me();
        if (me) {
            const to = getReturnTo() || 'index.html';
            clearReturnTo();
            window.location.replace(to);
            return;
        }

        qs('ks-btn-login')?.addEventListener('click', async () => {
            setStatus('');

            const email = qs('ks-login-email')?.value || '';
            const pass = qs('ks-login-pass')?.value || '';
            const remember = isRememberChecked();

            try {
                await api.login(email, pass, { remember });
                const to = getReturnTo() || 'index.html';
                clearReturnTo();
                window.location.replace(to);
            } catch (e) {
                setStatus(e?.message || 'No se pudo iniciar sesión', false);
            }
        });

        // Enter para login
        qs('ks-login-pass')?.addEventListener('keydown', (ev) => {
            if (ev.key === 'Enter') {
                qs('ks-btn-login')?.click();
            }
        });
    }

    document.addEventListener('DOMContentLoaded', () => {
        init().catch(() => {});
    });
})();
