// settings_admin_guard.js - limita pestañas admin dentro de Ajustes

(() => {
    const CACHE_KEY = 'ks_admin_cache_v1';
    const CACHE_TTL = 5 * 60 * 1000; // 5 minutos

    function isAdmin(me) {
        return !!(me && (me.is_superuser || String(me.role || '').toLowerCase() === 'admin'));
    }

    function getCachedAdmin() {
        try {
            const raw = localStorage.getItem(CACHE_KEY);
            if (!raw) return null;
            const { admin, ts } = JSON.parse(raw);
            if (Date.now() - ts > CACHE_TTL) {
                localStorage.removeItem(CACHE_KEY);
                return null;
            }
            return admin;
        } catch { return null; }
    }

    function setCachedAdmin(admin) {
        try {
            localStorage.setItem(CACHE_KEY, JSON.stringify({ admin, ts: Date.now() }));
        } catch {}
    }

    function showMessage(root, msg) {
        if (!root) return;
        root.innerHTML = `
            <div class="ks-card">
                <h2>Acceso restringido</h2>
                <p class="ks-muted">${String(msg || '').replace(/[<>]/g, '')}</p>
            </div>
        `;
    }

    function setVisibility({ admin }) {
        const btns = Array.from(document.querySelectorAll('.tab-btn'));
        const restricted = new Set(['users', 'domains', 'backup', 'monitor', 'panel', 'logs', 'planes', 'roles', 'cupones']);

        btns.forEach(btn => {
            const tab = btn.getAttribute('data-tab');
            if (!tab) return;

            if (tab === 'general') {
                btn.style.display = '';
                return;
            }

            if (restricted.has(tab)) {
                btn.style.display = admin ? '' : 'none';
                return;
            }

            // Si aparece alguna pestaña desconocida, por defecto solo admin
            btn.style.display = admin ? '' : 'none';
        });

        document.querySelectorAll('[data-ks-admin-entry]').forEach(el => {
            el.style.display = admin ? '' : 'none';
        });

        // Si no es admin, asegurarnos de que la pestaña activa sea Generales
        if (!admin) {
            const generalBtn = document.querySelector('.tab-btn[data-tab="general"]');
            generalBtn?.click?.();
        }

        // También ocultar contenidos restringidos (por si algún script los activa)
        const restrictedTabs = ['users', 'domains', 'backup', 'monitor', 'panel', 'logs', 'planes', 'roles', 'cupones'];
        for (const tab of restrictedTabs) {
            const el = document.getElementById(`${tab}-tab`);
            if (el) el.style.display = admin ? '' : 'none';
        }
    }

    function openTabFromHash(admin) {
        const hash = String(window.location.hash || '').trim().toLowerCase();
        if (!hash) return;

        const map = {
            '#usuarios': 'users',
            '#users': 'users',
            '#dominios': 'domains',
            '#domains': 'domains',
            '#monitor': 'monitor',
            '#panel': 'panel',
            '#backup': 'backup',
            '#logs': 'logs',
            '#general': 'general',
            '#planes': 'planes',
            '#roles': 'roles',
            '#cupones': 'cupones',
        };

        const tab = map[hash];
        if (!tab) return;
        if (!admin && tab !== 'general') return;

        document.querySelector(`.tab-btn[data-tab="${tab}"]`)?.click?.();
    }

    async function guard({ applyImmediately = false } = {}) {
        // Solo en settings.html (cuando existe la barra de tabs)
        if (!document.querySelector('.tabs-nav') || !document.getElementById('general-tab')) return;

        const api = window.KS_AUTH;
        if (!api || typeof api.me !== 'function') return;

        // Aplicar caché instantáneamente si está disponible
        const cached = getCachedAdmin();
        if (cached !== null) {
            setVisibility({ admin: cached });
            if (applyImmediately) openTabFromHash(cached);
        }

        // Verificar en background (siempre)
        try {
            const me = await api.me();
            const admin = isAdmin(me);
            setCachedAdmin(admin);

            // Solo re-aplicar si cambió respecto al caché
            if (cached === null || cached !== admin) {
                setVisibility({ admin });
                openTabFromHash(admin);
            }

            if (!admin) {
                showMessage(document.getElementById('ks-users-root'), 'Solo los administradores pueden gestionar usuarios.');
            }
        } catch {}
    }

    document.addEventListener('DOMContentLoaded', () => {
        // Ejecutar al final del tick para que monitor.js haya inicializado tabs.
        setTimeout(() => {
            guard({ applyImmediately: true }).catch(() => {});
        }, 0);

        window.addEventListener('hashchange', () => {
            guard().catch(() => {});
        });
    });
})();
