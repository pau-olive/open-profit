// account_widget.js - botón "Cuenta" en el header

(() => {
    function safeText(v) {
        return String(v ?? '').replace(/[<>]/g, '').trim();
    }

    function isAdmin(me) {
        return !!(me && (me.is_superuser || String(me.role || '').toLowerCase() === 'admin'));
    }

    async function init() {
        const header = document.querySelector('.header');
        if (!header) return;

        // Evitar duplicados
        if (document.getElementById('ks-account-btn')) return;

        const wrap = document.createElement('div');
        wrap.className = 'ks-account-wrap';

        const btn = document.createElement('button');
        btn.id = 'ks-account-btn';
        btn.className = 'ks-account-btn';
        btn.type = 'button';
        btn.title = 'Cuenta';
        btn.setAttribute('aria-haspopup', 'menu');
        btn.setAttribute('aria-expanded', 'false');
        btn.innerHTML = `
            <svg class="ks-account-icon" xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" aria-hidden="true">
                <path d="M12 12a4 4 0 1 0-4-4 4 4 0 0 0 4 4zm0 2c-4.42 0-8 2-8 4.5V21h16v-2.5C20 16 16.42 14 12 14z"></path>
            </svg>
            <span class="ks-account-text">Cuenta</span>
        `;

        const menu = document.createElement('div');
        menu.className = 'ks-account-menu';
        menu.setAttribute('role', 'menu');
        menu.setAttribute('aria-label', 'Cuenta');
        menu.innerHTML = `
            <a class="ks-account-item" role="menuitem" href="settings.html">Ajustes</a>
            <a class="ks-account-item" role="menuitem" href="account.html">Mi cuenta</a>
            <a class="ks-account-item" role="menuitem" href="subscripcion.html">Suscripción</a>
            <a class="ks-account-item" role="menuitem" href="facturacion.html">Facturación</a>
            <a class="ks-account-item" role="menuitem" href="settings.html#usuarios" data-ks-admin-only style="display:none;">Administración</a>
            <a class="ks-account-item" role="menuitem" href="sugerencias.html">Sugerencias</a>
            <a class="ks-account-item" role="menuitem" href="reclamaciones.html">Reclamaciones</a>
            <hr class="ks-account-sep" style="border:none;border-top:1px solid #e5e7eb;margin:4px 0;">
            <button class="ks-account-item ks-account-logout" role="menuitem" type="button">Cerrar sesión</button>
        `;

        wrap.appendChild(btn);
        wrap.appendChild(menu);

        // Insertar al final (derecha)
        header.appendChild(wrap);

        function closeMenu() {
            wrap.classList.remove('open');
            btn.setAttribute('aria-expanded', 'false');
        }

        function toggleMenu() {
            const isOpen = wrap.classList.toggle('open');
            btn.setAttribute('aria-expanded', String(isOpen));
        }

        document.addEventListener('click', (ev) => {
            if (!wrap.classList.contains('open')) return;
            if (wrap.contains(ev.target)) return;
            closeMenu();
        });

        document.addEventListener('keydown', (ev) => {
            if (ev.key !== 'Escape') return;
            closeMenu();
        });

        btn.addEventListener('click', async (ev) => {
            ev.preventDefault();
            const api = window.KS_AUTH;
            const token = api?.getToken ? api.getToken() : '';
            if (!token) {
                window.location.href = 'login.html';
                return;
            }
            toggleMenu();
        });

        const logoutBtn = menu.querySelector('.ks-account-logout');
        logoutBtn?.addEventListener('click', (ev) => {
            ev.preventDefault();
            try {
                window.KS_AUTH?.logout?.();
            } finally {
                closeMenu();
                window.location.href = 'login.html';
            }
        });

        // Pintar estado
        const api = window.KS_AUTH;
        if (!api || typeof api.me !== 'function') return;

        const me = await api.me();
        const textEl = btn.querySelector('.ks-account-text');
        if (!textEl) return;

        if (!me) {
            textEl.textContent = 'Iniciar sesión';
            wrap.classList.add('ks-account-logged-out');
            return;
        }

        wrap.classList.remove('ks-account-logged-out');

        // Admin link
        try {
            const adminLink = menu.querySelector('[data-ks-admin-only]');
            if (adminLink) {
                adminLink.style.display = isAdmin(me) ? '' : 'none';
            }
        } catch {}

        const name = safeText(me.display_name || me.username || '');
        textEl.textContent = name || 'Cuenta';
    }

    document.addEventListener('DOMContentLoaded', () => {
        init().catch(() => {});
    });
})();
