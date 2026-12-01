// admin_users_tab.js - pestaña Usuarios (solo admins)

const PLAN_LABELS = {
    starter: 'Starter',
    essential: 'Essential',
    pro: 'Pro',
    enterprise: 'Enterprise',
    gratis: 'Gratis',
    premium: 'Premium',
};

(() => {
    function qs(id) {
        return document.getElementById(id);
    }

    function safeText(v) {
        return String(v ?? '').replace(/[<>]/g, '').trim();
    }

    function planBadge(plan) {
        const cls = {
            starter: 'ks-plan-starter',
            essential: 'ks-plan-essential',
            pro: 'ks-plan-pro',
            enterprise: 'ks-plan-enterprise',
            gratis: 'ks-plan-starter',
            premium: 'ks-plan-essential',
        }[plan] || '';
        const label = PLAN_LABELS[plan] || safeText(plan) || '-';
        return `<span class="ks-plan-badge ${cls}">${label}</span>`;
    }

    function isAdmin(me) {
        return !!(me && (me.is_superuser || String(me.role || '').toLowerCase() === 'admin'));
    }

    function setStatus(msg, ok = true) {
        const el = qs('ks-users-status');
        if (!el) return;
        el.textContent = msg || '';
        el.className = ok ? 'ks-status-ok' : 'ks-status-err';
    }

    function renderForbidden() {
        const root = qs('ks-users-root');
        if (!root) return;
        root.innerHTML = `
            <div class="ks-card">
                <h2>Usuarios</h2>
                <p class="ks-muted">Solo los administradores pueden acceder a esta sección.</p>
                <div id="ks-users-status" class="ks-status"></div>
            </div>
        `;
    }

    function renderAdminUI() {
        const root = qs('ks-users-root');
        if (!root) return;

        root.innerHTML = `
            <div class="ks-card">
                <h2>Usuarios</h2>
                <p class="ks-muted">Crear usuarios, asignar rol/plan y cambiar contraseñas.</p>

                <h3>Crear usuario</h3>
                <div class="ks-grid-2">
                    <div class="ks-form-row">
                        <label>Username</label>
                        <input id="ks-users-username" class="ks-input" type="text" placeholder="usuario" />
                    </div>
                    <div class="ks-form-row">
                        <label>Email</label>
                        <input id="ks-users-email" class="ks-input" type="email" placeholder="usuario@dominio.com" />
                    </div>
                    <div class="ks-form-row">
                        <label>Contraseña inicial</label>
                        <input id="ks-users-pass" class="ks-input" type="password" placeholder="mín. 12" />
                    </div>
                    <div class="ks-form-row">
                        <label>Rol</label>
                        <select id="ks-users-role" class="ks-select">
                            <option value="usuario">Usuario</option>
                            <option value="admin">Admin</option>
                        </select>
                    </div>
                    <div class="ks-form-row">
                        <label>Plan</label>
                        <select id="ks-users-plan" class="ks-select">
                            <option value="starter">Starter (€50/mes)</option>
                            <option value="essential">Essential (€94/mes)</option>
                            <option value="pro" selected>Pro (€186/mes)</option>
                            <option value="enterprise">Enterprise</option>
                        </select>
                    </div>
                </div>
                <div class="ks-actions">
                    <button id="ks-btn-users-create" class="btn btn-success" type="button">Crear</button>
                </div>
                <div id="ks-users-status" class="ks-status"></div>
            </div>

            <div class="ks-card">
                <h3>Listado</h3>
                <div class="ks-table-wrap">
                    <table class="ks-table">
                        <thead>
                            <tr>
                                <th>ID</th>
                                <th>Username</th>
                                <th>Email</th>
                                <th>Creado</th>
                                <th>Rol</th>
                                <th>Plan</th>
                                <th>Activo</th>
                                <th>Acciones</th>
                            </tr>
                        </thead>
                        <tbody id="ks-users-tbody">
                            <tr><td colspan="8" class="ks-muted">Cargando…</td></tr>
                        </tbody>
                    </table>
                </div>
            </div>

            <div class="ks-card">
                <h3>Cambiar contraseña</h3>
                <p class="ks-muted">Establece una nueva contraseña para un usuario (sin tokens).</p>

                <div class="ks-grid-2">
                    <div class="ks-form-row">
                        <label>User ID</label>
                        <input id="ks-users-pass-userid" class="ks-input" type="text" placeholder="uuid..." />
                    </div>
                    <div class="ks-form-row">
                        <label>Nueva contraseña</label>
                        <input id="ks-users-pass-new" class="ks-input" type="password" placeholder="mín. 12" />
                    </div>
                </div>
                <div class="ks-actions">
                    <button id="ks-btn-users-setpass" class="btn" type="button">Guardar contraseña</button>
                </div>
            </div>
        `;

        qs('ks-btn-users-create')?.addEventListener('click', onCreateUser);
        qs('ks-btn-users-setpass')?.addEventListener('click', onSetPassword);
        loadUsers().catch(() => {});
    }

    async function onSetPassword() {
        const api = window.KS_AUTH;
        if (!api) return;
        setStatus('');

        const userId = (qs('ks-users-pass-userid')?.value || '').trim();
        const password = qs('ks-users-pass-new')?.value || '';
        if (!userId) return setStatus('Pon un User ID', false);
        if (!password || password.length < 12) return setStatus('La contraseña debe tener mínimo 12 caracteres', false);

        const res = await api.authFetch(`${BACKEND_URL}/admin/users/${encodeURIComponent(userId)}/set-password`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ password }),
        });
        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            return setStatus(txt || 'No se pudo cambiar la contraseña', false);
        }

        if (qs('ks-users-pass-new')) qs('ks-users-pass-new').value = '';
        setStatus('Contraseña actualizada', true);
    }

    async function onCreateUser() {
        const api = window.KS_AUTH;
        if (!api) return;
        setStatus('');

        const username = (qs('ks-users-username')?.value || '').trim();
        const email = qs('ks-users-email')?.value || '';
        const pass = qs('ks-users-pass')?.value || '';
        const role = qs('ks-users-role')?.value || 'usuario';
        const plan = qs('ks-users-plan')?.value || 'gratis';

        if (!username || username.length < 3) return setStatus('El username es obligatorio (mín. 3)', false);
        if (!pass || pass.length < 12) return setStatus('La contraseña inicial debe tener mínimo 12 caracteres', false);

        const res = await api.authFetch(`${BACKEND_URL}/admin/users`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, email, password: pass, role, plan, is_active: true }),
        });

        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            return setStatus(txt || 'No se pudo crear el usuario', false);
        }

        setStatus('Usuario creado', true);
        if (qs('ks-users-username')) qs('ks-users-username').value = '';
        if (qs('ks-users-email')) qs('ks-users-email').value = '';
        if (qs('ks-users-pass')) qs('ks-users-pass').value = '';
        await loadUsers();
    }

    async function loadUsers() {
        const api = window.KS_AUTH;
        const tbody = qs('ks-users-tbody');
        if (!api || !tbody) return;

        const res = await api.authFetch(`${BACKEND_URL}/admin/users`, { method: 'GET' });
        if (!res.ok) {
            tbody.innerHTML = `<tr><td colspan="8" class="ks-muted">No se pudo cargar</td></tr>`;
            return;
        }

        const items = await res.json().catch(() => []);
        if (!Array.isArray(items) || items.length === 0) {
            tbody.innerHTML = `<tr><td colspan="8" class="ks-muted">Sin usuarios</td></tr>`;
            return;
        }

        tbody.innerHTML = items.map(u => {
            const id = u?.id;
            const username = safeText(u?.username || '-');
            const email = safeText(u?.email);
            const createdAtRaw = u?.created_at;
            let created = '-';
            try {
                if (createdAtRaw) {
                    const d = new Date(createdAtRaw);
                    if (!Number.isNaN(d.getTime())) created = d.toLocaleString();
                }
            } catch {}
            const role = safeText(u?.role || (u?.is_superuser ? 'admin' : 'usuario'));
            const plan = safeText(u?.plan || '');
            const active = u?.is_active ? 'Sí' : 'No';
            return `
                <tr>
                    <td>${safeText(id)}</td>
                    <td>${username}</td>
                    <td>${email}</td>
                    <td>${safeText(created)}</td>
                    <td>
                        <select class="ks-select ks-user-role" data-id="${safeText(id)}">
                            <option value="usuario" ${role === 'usuario' ? 'selected' : ''}>Usuario</option>
                            <option value="admin" ${role === 'admin' ? 'selected' : ''}>Admin</option>
                        </select>
                    </td>
                    <td>
                        <div style="display:flex;align-items:center;gap:6px;">
                            ${planBadge(plan)}
                            <select class="ks-select ks-user-plan" data-id="${safeText(id)}" style="font-size:0.8em;">
                                <option value="starter" ${plan === 'starter' ? 'selected' : ''}>Starter</option>
                                <option value="essential" ${plan === 'essential' ? 'selected' : ''}>Essential</option>
                                <option value="pro" ${plan === 'pro' ? 'selected' : ''}>Pro</option>
                                <option value="enterprise" ${plan === 'enterprise' ? 'selected' : ''}>Enterprise</option>
                            </select>
                            <button class="btn ks-btn-save-plan" type="button" data-id="${safeText(id)}" style="font-size:0.8em;padding:2px 8px;">Guardar</button>
                        </div>
                    </td>
                    <td>${active}</td>
                    <td>
                        <button class="btn ks-btn-save-role" type="button" data-id="${safeText(id)}">Guardar rol</button>
                        <button class="btn ks-btn-setpass" type="button" data-id="${safeText(id)}">Cambiar contraseña</button>
                        <button class="btn btn-danger ks-btn-delete-user" type="button" data-id="${safeText(id)}" data-username="${username}">Eliminar</button>
                    </td>
                </tr>
            `;
        }).join('');

        tbody.querySelectorAll('.ks-btn-save-role').forEach(btn => {
            btn.addEventListener('click', async () => {
                const api = window.KS_AUTH;
                if (!api) return;
                setStatus('');

                const id = btn.getAttribute('data-id');
                if (!id) return;

                const sel = tbody.querySelector(`.ks-user-role[data-id="${CSS.escape(id)}"]`);
                const newRole = sel?.value || '';
                if (!newRole) return;

                const res = await api.authFetch(`${BACKEND_URL}/admin/users/${encodeURIComponent(id)}`, {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ role: newRole }),
                });

                if (!res.ok) {
                    const txt = await res.text().catch(() => '');
                    return setStatus(txt || 'No se pudo guardar el rol', false);
                }

                setStatus('Rol actualizado', true);
                await loadUsers();
            });
        });

        tbody.querySelectorAll('.ks-btn-save-plan').forEach(btn => {
            btn.addEventListener('click', async () => {
                const api = window.KS_AUTH;
                if (!api) return;
                setStatus('');

                const id = btn.getAttribute('data-id');
                if (!id) return;

                const sel = tbody.querySelector(`.ks-user-plan[data-id="${CSS.escape(id)}"]`);
                const newPlan = sel?.value || '';
                if (!newPlan) return;

                const res = await api.authFetch(`${BACKEND_URL}/admin/users/${encodeURIComponent(id)}`, {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ plan: newPlan }),
                });

                if (!res.ok) {
                    const txt = await res.text().catch(() => '');
                    return setStatus(txt || 'No se pudo guardar el plan', false);
                }

                setStatus('Plan actualizado', true);
                await loadUsers();
            });
        });

        tbody.querySelectorAll('.ks-btn-setpass').forEach(btn => {
            btn.addEventListener('click', async () => {
                const id = btn.getAttribute('data-id');
                if (!id) return;
                const inputId = qs('ks-users-pass-userid');
                if (inputId) inputId.value = id;
                qs('ks-users-pass-new')?.focus();
            });
        });

        tbody.querySelectorAll('.ks-btn-delete-user').forEach(btn => {
            btn.addEventListener('click', async () => {
                const api = window.KS_AUTH;
                if (!api) return;
                const id = btn.getAttribute('data-id');
                const username = btn.getAttribute('data-username') || id;
                if (!id) return;
                if (!confirm(`¿Eliminar el usuario "${username}"? Esta acción no se puede deshacer.`)) return;
                setStatus('');

                const res = await api.authFetch(`${BACKEND_URL}/admin/users/${encodeURIComponent(id)}`, {
                    method: 'DELETE',
                });

                if (!res.ok) {
                    const txt = await res.text().catch(() => '');
                    return setStatus(txt || 'No se pudo eliminar el usuario', false);
                }

                setStatus('Usuario eliminado', true);
                await loadUsers();
            });
        });
    }

    async function refresh() {
        // Requiere contenedor
        if (!document.getElementById('ks-users-root')) return;

        const api = window.KS_AUTH;
        if (!api) return renderForbidden();

        const me = await api.me();
        if (!isAdmin(me)) return renderForbidden();

        renderAdminUI();

        // Si se entra con hash #usuarios, seleccionar pestaña (si existen tabs)
        try {
            if (String(window.location.hash || '').toLowerCase().includes('usuarios')) {
                document.querySelector('.tab-btn[data-tab="users"]')?.click();
            }
        } catch {}
    }

    document.addEventListener('DOMContentLoaded', () => {
        refresh().catch(() => renderForbidden());
    });
})();

// ── Planes tab ────────────────────────────────────────────────────────────────
(() => {
    function qs(id) { return document.getElementById(id); }
    function safeText(v) { return String(v ?? '').replace(/[<>]/g, '').trim(); }

    function setStatus(msg, ok = true) {
        const el = qs('ks-planes-status');
        if (!el) return;
        el.textContent = msg || '';
        el.className = ok ? 'ks-status-ok' : 'ks-status-err';
    }

    function planBadge(plan) {
        const cls = { starter: 'ks-plan-starter', essential: 'ks-plan-essential', pro: 'ks-plan-pro', enterprise: 'ks-plan-enterprise', gratis: 'ks-plan-starter', premium: 'ks-plan-essential' }[plan] || '';
        const label = PLAN_LABELS[plan] || safeText(plan) || '-';
        return `<span class="ks-plan-badge ${cls}">${label}</span>`;
    }

    async function loadPlanesUsers() {
        const api = window.KS_AUTH;
        const tbody = qs('ks-planes-tbody');
        if (!api || !tbody) return;

        const res = await api.authFetch(`${BACKEND_URL}/admin/users`, { method: 'GET' });
        if (!res.ok) {
            tbody.innerHTML = `<tr><td colspan="6" class="ks-muted">No se pudo cargar</td></tr>`;
            return;
        }

        let items = await res.json().catch(() => []);
        if (!Array.isArray(items)) items = [];

        function filterItems() {
            const q = (qs('ks-planes-filter-q')?.value || '').toLowerCase();
            const planF = qs('ks-planes-filter-plan')?.value || '';
            const estadoF = qs('ks-planes-filter-estado')?.value || '';
            return items.filter(u => {
                const match = !q || (u?.username || '').toLowerCase().includes(q) || (u?.email || '').toLowerCase().includes(q);
                const matchPlan = !planF || (u?.plan || '') === planF;
                const matchEstado = !estadoF || (() => {
                    const st = u?.plan_state || (u?.is_active ? 'active' : 'expired');
                    return st === estadoF;
                })();
                return match && matchPlan && matchEstado;
            });
        }

        function render() {
            const filtered = filterItems();
            if (filtered.length === 0) {
                tbody.innerHTML = `<tr><td colspan="6" class="ks-muted">Sin usuarios</td></tr>`;
                return;
            }
            tbody.innerHTML = filtered.map(u => {
                const id = safeText(u?.id);
                const username = safeText(u?.username || '-');
                const email = safeText(u?.email || '-');
                const plan = safeText(u?.plan || '');
                const planState = u?.plan_state || (u?.is_active ? 'active' : '-');
                const startDate = u?.plan_start ? new Date(u.plan_start).toLocaleDateString() : '-';
                return `
                    <tr>
                        <td>${username}</td>
                        <td>${email}</td>
                        <td>${planBadge(plan)}</td>
                        <td><span class="ks-plan-state-${planState}">${planState}</span></td>
                        <td>${startDate}</td>
                        <td>
                            <div style="display:flex;align-items:center;gap:4px;">
                                <select class="ks-select ks-planes-user-plan" data-id="${id}" style="font-size:0.8em;">
                                    <option value="starter" ${plan==='starter'?'selected':''}>Starter</option>
                                    <option value="essential" ${plan==='essential'?'selected':''}>Essential</option>
                                    <option value="pro" ${plan==='pro'?'selected':''}>Pro</option>
                                    <option value="enterprise" ${plan==='enterprise'?'selected':''}>Enterprise</option>
                                </select>
                                <button class="btn ks-btn-planes-save-plan" type="button" data-id="${id}" style="font-size:0.8em;padding:2px 8px;">Guardar</button>
                            </div>
                        </td>
                    </tr>`;
            }).join('');

            tbody.querySelectorAll('.ks-btn-planes-save-plan').forEach(btn => {
                btn.addEventListener('click', async () => {
                    const api = window.KS_AUTH;
                    if (!api) return;
                    const id = btn.getAttribute('data-id');
                    const sel = tbody.querySelector(`.ks-planes-user-plan[data-id="${CSS.escape(id)}"]`);
                    if (!id || !sel) return;
                    const res2 = await api.authFetch(`${BACKEND_URL}/admin/users/${encodeURIComponent(id)}`, {
                        method: 'PATCH',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ plan: sel.value }),
                    });
                    if (!res2.ok) {
                        const txt = await res2.text().catch(() => '');
                        return setStatus(txt || 'No se pudo guardar el plan', false);
                    }
                    setStatus('Plan actualizado', true);
                    await loadPlanesUsers();
                });
            });
        }

        render();
        ['ks-planes-filter-q', 'ks-planes-filter-plan', 'ks-planes-filter-estado'].forEach(id => {
            qs(id)?.addEventListener('input', render);
            qs(id)?.addEventListener('change', render);
        });
    }

    async function onPlanesCreate() {
        const api = window.KS_AUTH;
        if (!api) return;
        setStatus('');

        const username = (qs('ks-planes-username')?.value || '').trim();
        const email = qs('ks-planes-email')?.value || '';
        const pass = qs('ks-planes-pass')?.value || '';
        const plan = qs('ks-planes-plan')?.value || 'pro';
        const notas = qs('ks-planes-notas')?.value || '';

        if (!username || username.length < 3) return setStatus('Username obligatorio (mín. 3)', false);
        if (!pass || pass.length < 12) return setStatus('Contraseña mínimo 12 caracteres', false);

        const res = await api.authFetch(`${BACKEND_URL}/admin/users`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, email, password: pass, role: 'usuario', plan, is_active: true, notas }),
        });

        if (!res.ok) {
            const txt = await res.text().catch(() => '');
            return setStatus(txt || 'No se pudo crear el usuario', false);
        }

        setStatus('Usuario creado', true);
        if (qs('ks-planes-username')) qs('ks-planes-username').value = '';
        if (qs('ks-planes-email')) qs('ks-planes-email').value = '';
        if (qs('ks-planes-pass')) qs('ks-planes-pass').value = '';
        if (qs('ks-planes-notas')) qs('ks-planes-notas').value = '';
        await loadPlanesUsers();
    }

    document.addEventListener('DOMContentLoaded', () => {
        if (!qs('ks-planes-tbody')) return;
        qs('ks-btn-planes-create')?.addEventListener('click', onPlanesCreate);
        loadPlanesUsers().catch(() => {});

        // Reload when tab becomes visible
        document.querySelector('.tab-btn[data-tab="planes"]')?.addEventListener('click', () => {
            loadPlanesUsers().catch(() => {});
        });
    });
})();

// ── Roles tab ─────────────────────────────────────────────────────────────────
(() => {
    function qs(id) { return document.getElementById(id); }
    function safeText(v) { return String(v ?? '').replace(/[<>]/g, '').trim(); }

    function setStatus(msg, ok = true) {
        const el = qs('ks-roles-status');
        if (!el) return;
        el.textContent = msg || '';
        el.className = ok ? 'ks-status-ok' : 'ks-status-err';
    }

    function planBadge(plan) {
        const cls = { starter: 'ks-plan-starter', essential: 'ks-plan-essential', pro: 'ks-plan-pro', enterprise: 'ks-plan-enterprise', gratis: 'ks-plan-starter', premium: 'ks-plan-essential' }[plan] || '';
        const label = PLAN_LABELS[plan] || safeText(plan) || '-';
        return `<span class="ks-plan-badge ${cls}">${label}</span>`;
    }

    async function loadRolesUsers() {
        const api = window.KS_AUTH;
        const tbody = qs('ks-roles-tbody');
        if (!api || !tbody) return;

        const res = await api.authFetch(`${BACKEND_URL}/admin/users`, { method: 'GET' });
        if (!res.ok) {
            tbody.innerHTML = `<tr><td colspan="5" class="ks-muted">No se pudo cargar</td></tr>`;
            return;
        }

        let items = await res.json().catch(() => []);
        if (!Array.isArray(items)) items = [];

        function filterItems() {
            const q = (qs('ks-roles-filter-q')?.value || '').toLowerCase();
            const rolF = qs('ks-roles-filter-rol')?.value || '';
            return items.filter(u => {
                const match = !q || (u?.username || '').toLowerCase().includes(q) || (u?.email || '').toLowerCase().includes(q);
                const rol = u?.role || (u?.is_superuser ? 'admin' : 'usuario');
                const matchRol = !rolF || rol === rolF;
                return match && matchRol;
            });
        }

        function render() {
            const filtered = filterItems();
            if (filtered.length === 0) {
                tbody.innerHTML = `<tr><td colspan="5" class="ks-muted">Sin usuarios</td></tr>`;
                return;
            }
            tbody.innerHTML = filtered.map(u => {
                const id = safeText(u?.id);
                const username = safeText(u?.username || '-');
                const email = safeText(u?.email || '-');
                const plan = safeText(u?.plan || '');
                const role = safeText(u?.role || (u?.is_superuser ? 'admin' : 'usuario'));
                return `
                    <tr>
                        <td>${username}</td>
                        <td>${email}</td>
                        <td>${planBadge(plan)}</td>
                        <td><strong>${role}</strong></td>
                        <td>
                            <div style="display:flex;align-items:center;gap:4px;">
                                <select class="ks-select ks-roles-user-role" data-id="${id}" style="font-size:0.8em;">
                                    <option value="usuario" ${role==='usuario'?'selected':''}>Usuario</option>
                                    <option value="admin" ${role==='admin'?'selected':''}>Admin</option>
                                </select>
                                <button class="btn ks-btn-roles-save" type="button" data-id="${id}" style="font-size:0.8em;padding:2px 8px;">Guardar</button>
                            </div>
                        </td>
                    </tr>`;
            }).join('');

            tbody.querySelectorAll('.ks-btn-roles-save').forEach(btn => {
                btn.addEventListener('click', async () => {
                    const api = window.KS_AUTH;
                    if (!api) return;
                    const id = btn.getAttribute('data-id');
                    const sel = tbody.querySelector(`.ks-roles-user-role[data-id="${CSS.escape(id)}"]`);
                    if (!id || !sel) return;
                    const res2 = await api.authFetch(`${BACKEND_URL}/admin/users/${encodeURIComponent(id)}`, {
                        method: 'PATCH',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ role: sel.value }),
                    });
                    if (!res2.ok) {
                        const txt = await res2.text().catch(() => '');
                        return setStatus(txt || 'No se pudo guardar el rol', false);
                    }
                    setStatus('Rol actualizado', true);
                    await loadRolesUsers();
                });
            });
        }

        render();
        ['ks-roles-filter-q', 'ks-roles-filter-rol'].forEach(id => {
            qs(id)?.addEventListener('input', render);
            qs(id)?.addEventListener('change', render);
        });
    }

    document.addEventListener('DOMContentLoaded', () => {
        if (!qs('ks-roles-tbody')) return;
        loadRolesUsers().catch(() => {});

        document.querySelector('.tab-btn[data-tab="roles"]')?.addEventListener('click', () => {
            loadRolesUsers().catch(() => {});
        });
    });
})();
