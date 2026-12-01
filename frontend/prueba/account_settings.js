// account_settings.js - UI de cuenta (settings o account.html)

(() => {
    function qs(id) {
        return document.getElementById(id);
    }

    function safeText(v) {
        return String(v ?? '').replace(/[<>]/g, '').trim();
    }

    function isAdmin(me) {
        return !!(me && (me.is_superuser || String(me.role || '').toLowerCase() === 'admin'));
    }

    function setStatus(msg, ok = true) {
        const el = qs('ks-account-status');
        if (!el) return;
        el.textContent = msg || '';
        el.className = `ks-acc-status${msg ? (ok ? ' ok' : ' err') : ''}`;
    }

    async function readApiError(res, fallback) {
        try {
            const data = await res.json();
            const detail = data?.detail;
            if (typeof detail === 'string' && detail.trim()) return detail.trim();
            if (Array.isArray(detail) && detail.length) {
                const first = detail[0];
                if (typeof first === 'string' && first.trim()) return first.trim();
                if (first && typeof first.msg === 'string' && first.msg.trim()) return first.msg.trim();
            }
        } catch (_) {
            // No JSON body; fallback to plain text.
        }

        const txt = await res.text().catch(() => '');
        return (txt || fallback || 'Error inesperado').trim();
    }

    function renderLoggedOut() {
        const cont = qs('ks-account-root');
        if (!cont) return;

        cont.innerHTML = `
            <div class="ks-card">
                <h2>Cuenta</h2>
                <p class="ks-muted">No hay registro público. El administrador crea las cuentas.</p>

                <div class="ks-form-row">
                    <label>Usuario o correo</label>
                    <input id="ks-login-email" class="ks-input" type="text" autocomplete="username" placeholder="usuario o correo@dominio.com" />
                </div>
                <div class="ks-form-row">
                    <label>Contraseña</label>
                    <input id="ks-login-pass" class="ks-input" type="password" autocomplete="current-password" placeholder="••••••••••••" />
                </div>

                <div class="ks-form-row">
                    <label class="toggle ks-login-remember">
                        <span>Mantenme registrado</span>
                        <span class="ks-login-remember-right">
                            <input id="ks-remember" type="checkbox" />
                            <span class="toggle-ui"></span>
                        </span>
                    </label>
                    <small class="ks-muted">Si lo activas, este navegador recordará tu sesión.</small>
                </div>

                <div class="ks-actions">
                    <button id="ks-btn-login" class="btn btn-success" type="button">Entrar</button>
                </div>
            </div>
            <div id="ks-account-status" class="ks-status"></div>
        `;

        qs('ks-btn-login')?.addEventListener('click', async () => {
            const api = window.KS_AUTH;
            if (!api) return;
            setStatus('');

            const email = qs('ks-login-email')?.value || '';
            const pass = qs('ks-login-pass')?.value || '';
            try {
                const remember = !!qs('ks-remember')?.checked;
                await api.login(email, pass, { remember });
                await refresh();
                setStatus('Sesión iniciada', true);
            } catch (e) {
                setStatus(e?.message || 'No se pudo iniciar sesión', false);
            }
        });
    }

    function getPlanBadgeClass(plan) {
        return { starter: 'ks-plan-starter', essential: 'ks-plan-essential', pro: 'ks-plan-pro', enterprise: 'ks-plan-enterprise', gratis: 'ks-plan-starter', premium: 'ks-plan-essential' }[plan] || '';
    }

    function getPlanLabel(plan) {
        return { starter: 'Starter', essential: 'Essential', pro: 'Pro', enterprise: 'Enterprise', gratis: 'Gratis', premium: 'Premium' }[plan] || (plan || '-');
    }

    const COUNTRY_OPTIONS = [
        { value: '',   label: '— Sin filtrar —' },
        { value: 'es', label: '🇪🇸 España' },
        { value: 'de', label: '🇩🇪 Alemania' },
        { value: 'fr', label: '🇫🇷 Francia' },
        { value: 'it', label: '🇮🇹 Italia' },
        { value: 'uk', label: '🇬🇧 Reino Unido' },
        { value: 'pt', label: '🇵🇹 Portugal' },
        { value: 'nl', label: '🇳🇱 Países Bajos' },
        { value: 'be', label: '🇧🇪 Bélgica' },
        { value: 'pl', label: '🇵🇱 Polonia' },
        { value: 'se', label: '🇸🇪 Suecia' },
    ];
    const COUNTRY_OPTIONS_ADMIN = [
        { value: 'todos', label: 'Todos los países' },
        ...COUNTRY_OPTIONS.filter(o => o.value !== ''),
    ];

    function buildCountrySelect(id, currentVal, forAdmin) {
        const opts = forAdmin ? COUNTRY_OPTIONS_ADMIN : COUNTRY_OPTIONS;
        return `<select id="${id}" class="ks-input" style="cursor:pointer;">
            ${opts.map(o => `<option value="${o.value}"${o.value === (currentVal || '') ? ' selected' : ''}>${o.label}</option>`).join('')}
        </select>`;
    }

    function renderProfile(me) {
        const cont = qs('ks-account-root');
        if (!cont) return;

        const plan = String(me?.plan || '').toLowerCase();
        const planLabel = getPlanLabel(plan);
        const planState = me?.plan_state || '';
        const trialDays = me?.trial_days_left != null ? Number(me.trial_days_left) : null;
        const isPaid = ['starter','essential','pro','enterprise','premium'].includes(plan);
        const admin = isAdmin(me);

        const avatarLetter = safeText((me.display_name || me.email || '?').charAt(0)).toUpperCase();

        const trialPill = (planState === 'trial' && trialDays != null)
            ? `<span class="ks-acc-trial-pill">⏱ ${trialDays} días de prueba</span>`
            : '';

        const cancelZone = isPaid ? `
            <div class="ks-acc-divider"></div>
            <div class="ks-acc-cancel-zone">
                <div class="ks-acc-cancel-icon">⚠</div>
                <div class="ks-acc-cancel-body">
                    <div class="ks-acc-cancel-title">Cancelar suscripción</div>
                    <div class="ks-acc-cancel-desc">Al cancelar, tu plan pasará a <strong>Gratis</strong> al final del periodo actual. Perderás el acceso a las funcionalidades de pago.</div>
                    <div class="ks-acc-cancel-actions" id="ks-cancel-actions">
                        <button class="ks-acc-btn-danger" id="ks-btn-cancel-sub-inline" type="button">Cancelar suscripción</button>
                    </div>
                </div>
            </div>` : '';

        const currentCountry = (me.country || '').toLowerCase();
        const countryHint = admin
            ? 'Como admin, selecciona "Todos los países" para ver proveedores de todas las regiones, o elige uno específico.'
            : 'Determina qué proveedores aparecen en el filtro del buscador.';

        cont.innerHTML = `
        <div class="ks-acc-wrapper">

            <!-- ── Hero perfil ── -->
            <div class="ks-acc-card">
                <div class="ks-acc-hero">
                    <div class="ks-acc-avatar">${avatarLetter}</div>
                    <div class="ks-acc-hero-info">
                        <div class="ks-acc-hero-name">${safeText(me.display_name || me.username || me.email)}</div>
                        <div class="ks-acc-hero-email">${safeText(me.email)}</div>
                        <div class="ks-acc-hero-badges">
                            <span class="ks-acc-plan-pill">${planLabel}</span>
                            ${trialPill}
                        </div>
                    </div>
                </div>
            </div>

            <!-- ── Datos y edición ── -->
            <div class="ks-acc-card">
                <div class="ks-acc-card-header">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
                    Perfil
                </div>
                <div class="ks-acc-card-body">
                    <div class="ks-acc-kv">
                        <span class="ks-acc-kv-k">Email</span>
                        <span class="ks-acc-kv-v">${safeText(me.email)}</span>
                    </div>
                    <div class="ks-acc-kv">
                        <span class="ks-acc-kv-k">Rol</span>
                        <span class="ks-acc-kv-v">${safeText(me.role || (me.is_superuser ? 'admin' : 'usuario'))}</span>
                    </div>
                    <div class="ks-acc-divider"></div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-username">Nombre de usuario</label>
                        <input id="ks-username" class="ks-input" type="text" minlength="3" maxlength="64" placeholder="tu_usuario" value="${safeText(me.username || '')}" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-display-name">Nombre para mostrar</label>
                        <input id="ks-display-name" class="ks-input" type="text" placeholder="Tu nombre" value="${safeText(me.display_name || '')}" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-seller-account-name">Nombre de cuenta vendedor</label>
                        <input id="ks-seller-account-name" class="ks-input" type="text" maxlength="120" placeholder="Mi tienda Amazon" value="${safeText(me.seller_account_name || '')}" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-country">País</label>
                        ${buildCountrySelect('ks-country', admin && !currentCountry ? 'todos' : currentCountry, admin)}
                        <span class="ks-acc-hint">${countryHint}</span>
                    </div>
                    <div class="ks-acc-field">
                        <label class="toggle" style="cursor:pointer;display:flex;align-items:center;gap:0.6rem;">
                            <input id="ks-amazon-extra-commission" type="checkbox" ${me.amazon_extra_commission ? 'checked' : ''} />
                            <span class="toggle-ui"></span>
                            <span class="ks-acc-label" style="margin:0;">Comisión extra de Amazon (€1.00 por venta)</span>
                        </label>
                        <span class="ks-acc-hint">Actívalo si usas el plan Individual de Amazon (cobra ~€1 por cada venta).</span>
                    </div>
                    <div class="ks-acc-actions">
                        <button id="ks-btn-save-profile" class="ks-acc-btn ks-acc-btn-primary" type="button">Guardar cambios</button>
                    </div>
                    <div id="ks-account-status" class="ks-acc-status"></div>
                </div>
            </div>

            <!-- ── Suscripción ── -->
            <div class="ks-acc-card">
                <div class="ks-acc-card-header">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><rect x="1" y="4" width="22" height="16" rx="2"/><line x1="1" y1="10" x2="23" y2="10"/></svg>
                    Suscripción
                </div>
                <div class="ks-acc-card-body">
                    <div class="ks-acc-sub-info">
                        <div>
                            <div style="font-size:0.72rem;font-weight:700;color:#6b7280;text-transform:uppercase;letter-spacing:0.5px;margin-bottom:0.2rem;">Plan actual</div>
                            <div class="ks-acc-sub-plan-name">${planLabel}</div>
                        </div>
                        <a href="subscripcion.html" class="ks-acc-sub-manage">
                            Cambiar plan
                            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M12 5l7 7-7 7"/></svg>
                        </a>
                    </div>
                    ${cancelZone}
                </div>
            </div>

            <!-- ── Contraseña ── -->
            <div class="ks-acc-card">
                <div class="ks-acc-card-header">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>
                    Contraseña
                </div>
                <div class="ks-acc-card-body">
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-cur-pass">Contraseña actual</label>
                        <input id="ks-cur-pass" class="ks-input" type="password" autocomplete="current-password" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-new-pass">Nueva contraseña</label>
                        <span class="ks-acc-hint">Mínimo 12 caracteres</span>
                        <input id="ks-new-pass" class="ks-input" type="password" autocomplete="new-password" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-new-pass2">Repetir nueva contraseña</label>
                        <input id="ks-new-pass2" class="ks-input" type="password" autocomplete="new-password" />
                    </div>
                    <div class="ks-acc-actions">
                        <button id="ks-btn-change-pass" class="ks-acc-btn ks-acc-btn-primary" type="button">Guardar contraseña</button>
                    </div>
                </div>
            </div>

            <!-- ── Zona de peligro ── -->
            <div class="ks-acc-card ks-acc-danger-card">
                <div class="ks-acc-card-header">
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>
                    Zona de peligro
                </div>
                <div class="ks-acc-card-body">
                    <p style="font-size:0.83rem;color:#6b7280;margin:0 0 1rem;">Eliminar tu perfil es irreversible. Perderás todos tus datos permanentemente.</p>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-del-pass">Contraseña actual</label>
                        <input id="ks-del-pass" class="ks-input" type="password" autocomplete="current-password" placeholder="••••••••••••" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-del-confirm">Escribe <strong>ELIMINAR</strong> para confirmar</label>
                        <input id="ks-del-confirm" class="ks-input" type="text" placeholder="ELIMINAR" />
                    </div>
                    <div class="ks-acc-actions">
                        <button id="ks-btn-delete-profile" class="ks-acc-btn ks-acc-btn-danger" type="button">Eliminar perfil permanentemente</button>
                        <button id="ks-btn-logout" class="ks-acc-btn ks-acc-btn-ghost" type="button">Cerrar sesión</button>
                    </div>
                </div>
            </div>

        </div>
        `;

        qs('ks-btn-logout')?.addEventListener('click', () => {
            window.KS_AUTH?.logout();
            refresh().catch(() => {});
        });

        // Cancel subscription — primer click muestra confirmación
        qs('ks-btn-cancel-sub-inline')?.addEventListener('click', () => {
            const actionsEl = qs('ks-cancel-actions');
            if (!actionsEl) return;
            actionsEl.innerHTML = `
                <span style="font-size:0.8rem;color:#991b1b;font-weight:600;">¿Confirmas la cancelación?</span>
                <button class="ks-acc-btn-danger" id="ks-btn-cancel-confirm" type="button">Sí, cancelar</button>
                <button class="ks-acc-btn ks-acc-btn-ghost" id="ks-btn-cancel-abort" type="button" style="padding:0.55rem 1rem;border-radius:9px;font-size:0.82rem;">No, mantener</button>
            `;
            qs('ks-btn-cancel-abort')?.addEventListener('click', () => {
                actionsEl.innerHTML = `<button class="ks-acc-btn-danger" id="ks-btn-cancel-sub-inline" type="button">Cancelar suscripción</button>`;
                qs('ks-btn-cancel-sub-inline')?.addEventListener('click', arguments.callee);
            });
            qs('ks-btn-cancel-confirm')?.addEventListener('click', async () => {
                const api = window.KS_AUTH;
                if (!api) return;
                setStatus('');
                const btn = qs('ks-btn-cancel-confirm');
                if (btn) { btn.disabled = true; btn.textContent = 'Cancelando…'; }
                try {
                    const res = await api.authFetch(`${BACKEND_URL}/account/cancel-subscription`, { method: 'POST' });
                    if (res.ok) {
                        setStatus('Suscripción cancelada. Tu plan ha pasado a Gratis.', true);
                        await refresh();
                    } else {
                        const data = await res.json().catch(() => ({}));
                        setStatus(data?.detail || 'No se pudo cancelar la suscripción.', false);
                        if (btn) { btn.disabled = false; btn.textContent = 'Sí, cancelar'; }
                    }
                } catch (e) {
                    setStatus(`Error: ${e.message}`, false);
                    if (btn) { btn.disabled = false; btn.textContent = 'Sí, cancelar'; }
                }
            });
        });

        qs('ks-btn-save-profile')?.addEventListener('click', async () => {
            const api = window.KS_AUTH;
            if (!api) return;
            setStatus('');

            const username = (qs('ks-username')?.value || '').trim();
            const display_name = qs('ks-display-name')?.value || '';
            const seller_account_name = qs('ks-seller-account-name')?.value || null;
            const amazon_extra_commission = !!qs('ks-amazon-extra-commission')?.checked;
            const countryRaw = (qs('ks-country')?.value || '').trim();
            const country = countryRaw === 'todos' ? null : (countryRaw || null);
            if (username && username.length < 3) {
                return setStatus('El nombre de usuario debe tener mínimo 3 caracteres', false);
            }
            const res = await api.authFetch(`${BACKEND_URL}/account/profile`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ username: username || undefined, display_name, seller_account_name, amazon_extra_commission, country }),
            });

            if (!res.ok) {
                return setStatus(await readApiError(res, 'No se pudo guardar el perfil'), false);
            }

            setStatus('Perfil guardado', true);
        });

        qs('ks-btn-change-pass')?.addEventListener('click', async () => {
            const api = window.KS_AUTH;
            if (!api) return;
            setStatus('');

            const cur = qs('ks-cur-pass')?.value || '';
            const p1 = qs('ks-new-pass')?.value || '';
            const p2 = qs('ks-new-pass2')?.value || '';
            if (!cur) return setStatus('Introduce tu contraseña actual', false);
            if (!p1 || p1.length < 12) return setStatus('La nueva contraseña debe tener mínimo 12 caracteres', false);
            if (p1 !== p2) return setStatus('Las contraseñas no coinciden', false);

            const res = await api.authFetch(`${BACKEND_URL}/account/change-password`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ current_password: cur, new_password: p1 }),
            });
            if (!res.ok) {
                return setStatus(await readApiError(res, 'No se pudo cambiar la contraseña'), false);
            }
            setStatus('Contraseña actualizada', true);
            if (qs('ks-cur-pass')) qs('ks-cur-pass').value = '';
            if (qs('ks-new-pass')) qs('ks-new-pass').value = '';
            if (qs('ks-new-pass2')) qs('ks-new-pass2').value = '';
        });

        qs('ks-btn-delete-profile')?.addEventListener('click', async () => {
            const api = window.KS_AUTH;
            if (!api) return;
            setStatus('');

            const current_password = qs('ks-del-pass')?.value || '';
            const confirm = qs('ks-del-confirm')?.value || '';
            if (!current_password) return setStatus('Introduce tu contraseña actual para eliminar el perfil', false);
            if (String(confirm || '').trim().toUpperCase() !== 'ELIMINAR') {
                return setStatus('Debes escribir ELIMINAR para confirmar', false);
            }

            const res = await api.authFetch(`${BACKEND_URL}/account/profile`, {
                method: 'DELETE',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ current_password, confirm }),
            });
            if (!res.ok) {
                return setStatus(await readApiError(res, 'No se pudo eliminar el perfil'), false);
            }

            setStatus('Perfil eliminado. Cerrando sesión...', true);
            window.KS_AUTH?.logout();
            refresh().catch(() => renderLoggedOut());
        });

        // En account.html se navega vía link (no tabs)
    }

    async function loadAndRenderBillingCard(wrapper, api) {
        let cfg = {
            enabled: false, legal_name: '', nif_cif: '',
            address_street: '', address_number: '', address_zip: '', address_city: '', address_country: 'España',
            vat_intracomunitario: '', iva_default: 21, recargo_equivalencia: false, currency: 'EUR',
            invoice_prefix: 'FAC-', invoice_next_number: 1,
        };
        try {
            const res = await api.authFetch(`${BACKEND_URL}/billing/config`);
            if (res.ok) cfg = await res.json();
        } catch (_) {}

        const card = document.createElement('div');
        card.className = 'ks-acc-card';
        card.id = 'ks-billing-card';
        card.innerHTML = `
            <div class="ks-acc-card-header">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="5" width="20" height="14" rx="2"/><line x1="2" y1="10" x2="22" y2="10"/></svg>
                Facturación Automática
            </div>
            <div class="ks-acc-card-body">
                <div class="ks-acc-field">
                    <label class="toggle" style="cursor:pointer;display:flex;align-items:center;gap:0.6rem;">
                        <input id="ks-billing-enabled" type="checkbox" ${cfg.enabled ? 'checked' : ''} />
                        <span class="toggle-ui"></span>
                        <span class="ks-acc-label" style="margin:0;">Activar facturación automática</span>
                    </label>
                    <span class="ks-acc-hint">Al activarlo, se generará una factura automáticamente con cada venta registrada.</span>
                </div>

                <div id="ks-billing-fields" style="${cfg.enabled ? '' : 'display:none'}">
                    <div class="ks-acc-divider"></div>
                    <div class="ks-billing-section-title">Perfil Fiscal</div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-billing-legal-name">Nombre / Razón Social</label>
                        <input id="ks-billing-legal-name" class="ks-input" type="text" maxlength="200" value="${safeText(cfg.legal_name || '')}" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-billing-nif">NIF / CIF</label>
                        <input id="ks-billing-nif" class="ks-input" type="text" maxlength="30" value="${safeText(cfg.nif_cif || '')}" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-billing-street">Calle</label>
                        <input id="ks-billing-street" class="ks-input" type="text" maxlength="200" value="${safeText(cfg.address_street || '')}" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-billing-number">Número</label>
                        <input id="ks-billing-number" class="ks-input" type="text" maxlength="20" value="${safeText(cfg.address_number || '')}" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-billing-zip">Código Postal</label>
                        <input id="ks-billing-zip" class="ks-input" type="text" maxlength="20" value="${safeText(cfg.address_zip || '')}" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-billing-city">Ciudad</label>
                        <input id="ks-billing-city" class="ks-input" type="text" maxlength="100" value="${safeText(cfg.address_city || '')}" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-billing-country">País</label>
                        <input id="ks-billing-country" class="ks-input" type="text" maxlength="100" value="${safeText(cfg.address_country || 'España')}" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-billing-vat">VAT Intracomunitario (opcional)</label>
                        <input id="ks-billing-vat" class="ks-input" type="text" maxlength="30" value="${safeText(cfg.vat_intracomunitario || '')}" />
                    </div>

                    <div class="ks-acc-divider"></div>
                    <div class="ks-billing-section-title">Impuestos</div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-billing-iva">IVA por defecto</label>
                        <select id="ks-billing-iva" class="ks-input">
                            ${[0, 4, 10, 21].map(v => `<option value="${v}" ${Number(cfg.iva_default) === v ? 'selected' : ''}>${v}%</option>`).join('')}
                        </select>
                    </div>
                    <div class="ks-acc-field">
                        <label class="toggle" style="cursor:pointer;display:flex;align-items:center;gap:0.6rem;">
                            <input id="ks-billing-recargo" type="checkbox" ${cfg.recargo_equivalencia ? 'checked' : ''} />
                            <span class="toggle-ui"></span>
                            <span class="ks-acc-label" style="margin:0;">Recargo de Equivalencia</span>
                        </label>
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-billing-currency">Moneda</label>
                        <input id="ks-billing-currency" class="ks-input" type="text" maxlength="10" value="${safeText(cfg.currency || 'EUR')}" />
                    </div>

                    <div class="ks-acc-divider"></div>
                    <div class="ks-billing-section-title">Numeración</div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-billing-prefix">Prefijo de factura</label>
                        <input id="ks-billing-prefix" class="ks-input" type="text" maxlength="20" value="${safeText(cfg.invoice_prefix || 'FAC-')}" />
                    </div>
                    <div class="ks-acc-field">
                        <label class="ks-acc-label" for="ks-billing-next-num">Siguiente número</label>
                        <input id="ks-billing-next-num" class="ks-input" type="number" min="1" step="1" value="${Number(cfg.invoice_next_number) || 1}" />
                        <span class="ks-acc-hint">No reduzcas este número si ya has emitido facturas.</span>
                    </div>
                </div>

                <div class="ks-acc-actions">
                    <button id="ks-btn-save-billing" class="ks-acc-btn ks-acc-btn-primary" type="button">Guardar configuración</button>
                </div>
                <div id="ks-billing-status" class="ks-acc-status"></div>
            </div>
        `;
        wrapper.appendChild(card);

        const enabledToggle = card.querySelector('#ks-billing-enabled');
        const fieldsDiv = card.querySelector('#ks-billing-fields');
        const statusEl = card.querySelector('#ks-billing-status');

        function setBillingStatus(msg, ok = true) {
            statusEl.textContent = msg || '';
            statusEl.className = `ks-acc-status${msg ? (ok ? ' ok' : ' err') : ''}`;
        }

        enabledToggle.addEventListener('change', () => {
            fieldsDiv.style.display = enabledToggle.checked ? '' : 'none';
        });

        card.querySelector('#ks-btn-save-billing').addEventListener('click', async () => {
            setBillingStatus('');
            const payload = {
                enabled: enabledToggle.checked,
                legal_name: card.querySelector('#ks-billing-legal-name').value.trim() || null,
                nif_cif: card.querySelector('#ks-billing-nif').value.trim() || null,
                address_street: card.querySelector('#ks-billing-street').value.trim() || null,
                address_number: card.querySelector('#ks-billing-number').value.trim() || null,
                address_zip: card.querySelector('#ks-billing-zip').value.trim() || null,
                address_city: card.querySelector('#ks-billing-city').value.trim() || null,
                address_country: card.querySelector('#ks-billing-country').value.trim() || null,
                vat_intracomunitario: card.querySelector('#ks-billing-vat').value.trim() || null,
                iva_default: Number(card.querySelector('#ks-billing-iva').value) || 21,
                recargo_equivalencia: card.querySelector('#ks-billing-recargo').checked,
                currency: card.querySelector('#ks-billing-currency').value.trim() || 'EUR',
                invoice_prefix: card.querySelector('#ks-billing-prefix').value.trim() || 'FAC-',
                invoice_next_number: Math.max(1, Number(card.querySelector('#ks-billing-next-num').value) || 1),
            };
            try {
                const res = await api.authFetch(`${BACKEND_URL}/billing/config`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload),
                });
                if (!res.ok) {
                    const err = await readApiError(res, 'Error guardando configuración');
                    return setBillingStatus(err, false);
                }
                setBillingStatus('Configuración guardada', true);
            } catch (e) {
                setBillingStatus(`Error: ${e.message}`, false);
            }
        });
    }

    async function refresh() {
        const api = window.KS_AUTH;
        if (!api) return renderLoggedOut();

        const me = await api.me();
        if (!me) return renderLoggedOut();
        renderProfile(me);

        const wrapper = document.querySelector('.ks-acc-wrapper');
        if (wrapper) loadAndRenderBillingCard(wrapper, api).catch(() => {});
    }

    document.addEventListener('DOMContentLoaded', () => {
        // Requiere el contenedor
        if (!document.getElementById('ks-account-root')) return;
        refresh().catch(() => renderLoggedOut());
    });
})();
