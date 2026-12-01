// admin_only_guard.js - bloquea páginas solo-admin (redirige/oculta UI)

(() => {
    function isAdmin(me) {
        return !!(me && (me.is_superuser || String(me.role || '').toLowerCase() === 'admin'));
    }

    function safeText(v) {
        return String(v ?? '').replace(/[<>]/g, '').trim();
    }

    function renderForbidden(me) {
        const main = document.querySelector('main.main-content');
        if (!main) return;

        // Ocultar tabs si existen
        document.querySelector('.tabs-nav')?.classList.add('hidden');
        document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));

        const wrap = main.querySelector('.content-wrapper') || main;
        wrap.innerHTML = `
            <h1>Ajustes</h1>
            <div class="settings-container">
                <div class="ks-card">
                    <h2>Acceso restringido</h2>
                    <p class="ks-muted">Solo los administradores pueden acceder a esta página.</p>
                    <div class="ks-kv"><span class="ks-k">Usuario:</span> <span>${safeText(me?.username || me?.email || '-')}</span></div>
                    <div class="ks-actions">
                                <a class="btn" href="settings.html">Ir a Ajustes</a>
                        <a class="btn" href="account.html">Ir a Mi cuenta</a>
                    </div>
                </div>
            </div>
        `;
    }

    async function guard() {
        const api = window.KS_AUTH;
        if (!api || typeof api.me !== 'function') return;

        const me = await api.me();
        if (!isAdmin(me)) {
            renderForbidden(me);
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        guard().catch(() => {});
    });
})();
