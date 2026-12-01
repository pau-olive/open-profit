(() => {
    if (typeof window === 'undefined') return;

    const api = window.KS_AUTH;
    const root = document.getElementById('ks-domain-config-root');
    if (!api || typeof api.authFetch !== 'function' || !root) return;

    const state = {
        items: [],
        editingDomain: '',
    };

    // ── Plantillas de scraper ──────────────────────────────────────────────────
    const TEMPLATES_SCRAPER = {
        carrefour: JSON.stringify({
            selectores: {
                nombre: '.product-card__title',
                precio: ['.prices__price', '.prices__price--strikethrough'],
                imagen: '.media__image',
                url: '.product-card__title-link',
            },
            scroll: true,
            click_mas: "span[aria-label='Página siguiente']",
            apartados: ['.product-card'],
            paginador: {
                tipo: 'offset',
                incremento: 24,
                formato: 'offset={OFFSET}',
            },
        }, null, 2),

        generico: JSON.stringify({
            selectores: {
                nombre: '.product-title, .product-name, h2',
                precio: '.product-price, .price, .current-price',
                imagen: 'img.product-image, img:first-of-type',
                url: 'a.product, a.product-link',
            },
            scroll: true,
            click_mas: null,
            apartados: ['.product, .product-item, .product-card'],
            paginador: {
                tipo: 'query_param',
                formato: 'page={NUM}',
                inicio_en: 2,
                incremento: 1,
            },
        }, null, 2),
    };

    const TEMPLATE_NORMALIZE = JSON.stringify({
        nombre: { strip: true, truncate: 200 },
        precio: { strip: true, replace: { '€': '', ',': '.' } },
        imagen: { attr: 'src' },
        url: { attr: 'href', base_url: true },
    }, null, 2);

    function esc(value) {
        return String(value ?? '').replace(/[&<>"']/g, (char) => ({
            '&': '&amp;',
            '<': '&lt;',
            '>': '&gt;',
            '"': '&quot;',
            "'": '&#39;'
        }[char]));
    }

    function statusHtml(message = '', kind = 'info') {
        const color = kind === 'error' ? '#f7768e' : kind === 'success' ? '#9ece6a' : '#9aa5ce';
        return `<div id="ks-domain-status" style="margin-top:8px;color:${color};font-size:12px;min-height:18px;">${esc(message)}</div>`;
    }

    async function fetchConfigs() {
        const res = await api.authFetch(`${BACKEND_URL}/admin/domain-configs`, { method: 'GET' });
        if (!res.ok) {
            const text = await res.text().catch(() => '');
            throw new Error(text || `No se pudieron cargar los dominios (${res.status})`);
        }
        return await res.json();
    }

    async function createConfig(payload) {
        const res = await api.authFetch(`${BACKEND_URL}/admin/domain-configs`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok) {
            const text = await res.text().catch(() => '');
            throw new Error(text || `No se pudo crear el dominio (${res.status})`);
        }
        return await res.json();
    }

    async function updateConfig(domain, payload) {
        const res = await api.authFetch(`${BACKEND_URL}/admin/domain-configs/${encodeURIComponent(domain)}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
        });
        if (!res.ok) {
            const text = await res.text().catch(() => '');
            throw new Error(text || `No se pudo actualizar el dominio (${res.status})`);
        }
        return await res.json();
    }

    async function deleteConfig(domain) {
        const res = await api.authFetch(`${BACKEND_URL}/admin/domain-configs/${encodeURIComponent(domain)}`, {
            method: 'DELETE',
        });
        if (!res.ok) {
            const text = await res.text().catch(() => '');
            throw new Error(text || `No se pudo borrar el dominio (${res.status})`);
        }
        return await res.json();
    }

    function readPayload() {
        return {
            domain: String(document.getElementById('ks-domain-domain')?.value || '').trim(),
            scrape_script_version: Number(document.getElementById('ks-domain-version')?.value || 0) || 0,
            scrape_script: String(document.getElementById('ks-domain-script')?.value || ''),
            normalize_json: String(document.getElementById('ks-domain-normalize')?.value || '{}').trim() || '{}',
        };
    }

    function setStatus(message, kind = 'info') {
        const node = document.getElementById('ks-domain-status');
        if (!node) return;
        node.textContent = String(message || '');
        node.style.color = kind === 'error' ? '#f7768e' : kind === 'success' ? '#9ece6a' : '#9aa5ce';
    }

    function validatePayload(payload) {
        if (!payload.domain) {
            throw new Error('El dominio es obligatorio.');
        }
        const parsed = JSON.parse(payload.normalize_json || '{}');
        if (parsed === null || Array.isArray(parsed) || typeof parsed !== 'object') {
            throw new Error('normalize_json debe ser un objeto JSON.');
        }
    }

    function fillForm(item) {
        state.editingDomain = item?.domain || '';
        const title = document.getElementById('ks-domain-form-title');
        const domainInput = document.getElementById('ks-domain-domain');
        const versionInput = document.getElementById('ks-domain-version');
        const scriptInput = document.getElementById('ks-domain-script');
        const normalizeInput = document.getElementById('ks-domain-normalize');
        const deleteBtn = document.getElementById('ks-domain-delete');
        if (!title || !domainInput || !versionInput || !scriptInput || !normalizeInput || !deleteBtn) return;

        title.textContent = item ? `Editar ${item.domain}` : 'Nuevo dominio';
        domainInput.value = item?.domain || '';
        versionInput.value = String(item?.scrape_script_version || 0);
        scriptInput.value = item?.scrape_script || '';
        normalizeInput.value = item?.normalize_json || '{}';
        deleteBtn.disabled = !item;
    }

    function renderTableRows() {
        if (!Array.isArray(state.items) || state.items.length === 0) {
            return '<tr><td colspan="5" style="padding:12px;color:#9aa5ce;">No hay dominios configurados.</td></tr>';
        }

        return state.items.map((item) => `
            <tr>
                <td style="padding:8px 10px;"><strong>${esc(item.domain)}</strong></td>
                <td style="padding:8px 10px;">${esc(item.scrape_script_version)}</td>
                <td style="padding:8px 10px;">${item.scrape_script ? 'sí' : 'no'}</td>
                <td style="padding:8px 10px;">${esc(item.updated_at || '')}</td>
                <td style="padding:8px 10px;white-space:nowrap;">
                    <button class="btn" type="button" data-domain-edit="${esc(item.domain)}">Editar</button>
                    <button class="btn btn-danger" type="button" data-domain-delete="${esc(item.domain)}">Borrar</button>
                </td>
            </tr>
        `).join('');
    }

    function render() {
        root.innerHTML = `
            <div class="advanced-card">
                <div class="advanced-header">
                    <div>
                        <h2>Configuración por dominio</h2>
                        <p class="advanced-subtitle">Scripts de scraping y reglas de normalización distribuidos desde el backend.</p>
                    </div>
                    <div class="advanced-actions">
                        <button class="btn" id="ks-domain-new" type="button">Nuevo</button>
                        <button class="btn" id="ks-domain-refresh" type="button">Recargar</button>
                    </div>
                </div>

                <div class="advanced-grid" style="grid-template-columns: minmax(320px, 420px) minmax(0, 1fr); gap: 16px;">
                    <section class="advanced-card" style="background:#11111b; border:1px solid #2a2b3d;">
                        <h3 id="ks-domain-form-title">Nuevo dominio</h3>
                        <div class="advanced-row">
                            <label for="ks-domain-domain">Dominio</label>
                            <div class="advanced-control"><input id="ks-domain-domain" type="text" placeholder="ejemplo.com"></div>
                        </div>
                        <div class="advanced-row">
                            <label for="ks-domain-version">Versión script</label>
                            <div class="advanced-control"><input id="ks-domain-version" type="number" min="0" step="1" value="0"></div>
                        </div>
                        <div class="advanced-row">
                            <label for="ks-domain-script">Script Python</label>
                            <div class="advanced-control" style="width:100%;">
                                <div style="display:flex;gap:6px;margin-bottom:6px;flex-wrap:wrap;">
                                    <button class="btn" type="button" id="ks-domain-tpl-python" title="Inserta la plantilla base de Python" style="font-size:11px;padding:3px 10px;">Plantilla Python</button>
                                    <button class="btn" type="button" id="ks-domain-ia-gen" title="Genera script con IA (OpenAI). Incluye Scrapling como fase 0." style="font-size:11px;padding:3px 10px;background:#7c3aed;color:#fff;border-color:#7c3aed;">Generar con IA</button>
                                </div>
                                <input id="ks-domain-ia-url" type="text" placeholder="URL de ejemplo para la IA (ej: https://tienda.com/categoria)" style="width:100%;background:#181825;color:#e5e7eb;border:1px solid #414868;border-radius:6px;padding:6px 10px;font-size:12px;margin-bottom:6px;">
                                <div id="ks-domain-ia-status" style="font-size:11px;color:#9aa5ce;min-height:16px;margin-bottom:4px;"></div>
                                <textarea id="ks-domain-script" rows="14" style="width:100%;background:#181825;color:#e5e7eb;border:1px solid #414868;border-radius:8px;padding:10px;font-family:Consolas,monospace;"></textarea>
                            </div>
                        </div>
                        <div class="advanced-row">
                            <label for="ks-domain-normalize">normalize_json</label>
                            <div class="advanced-control" style="width:100%;">
                                <div style="display:flex;gap:6px;margin-bottom:6px;">
                                    <button class="btn" type="button" id="ks-domain-tpl-normalize" title="Inserta plantilla de normalización básica" style="font-size:11px;padding:3px 10px;">Plantilla</button>
                                </div>
                                <textarea id="ks-domain-normalize" rows="8" style="width:100%;background:#181825;color:#e5e7eb;border:1px solid #414868;border-radius:8px;padding:10px;font-family:Consolas,monospace;">{}</textarea>
                            </div>
                        </div>
                        <div class="ks-actions" style="display:flex;gap:8px;justify-content:flex-end;">
                            <button class="btn" id="ks-domain-reset" type="button">Limpiar</button>
                            <button class="btn btn-danger" id="ks-domain-delete" type="button" disabled>Borrar</button>
                            <button class="btn btn-success" id="ks-domain-save" type="button">Guardar</button>
                        </div>
                        ${statusHtml()}
                    </section>

                    <section class="advanced-card" style="background:#11111b; border:1px solid #2a2b3d;">
                        <h3>Dominios publicados</h3>
                        <div class="ks-table-wrap">
                            <table class="ks-table" style="width:100%;min-width:780px;">
                                <thead>
                                    <tr>
                                        <th>Dominio</th>
                                        <th>Versión</th>
                                        <th>Script</th>
                                        <th>Actualizado</th>
                                        <th>Acciones</th>
                                    </tr>
                                </thead>
                                <tbody>${renderTableRows()}</tbody>
                            </table>
                        </div>
                    </section>
                </div>
            </div>
        `;
        bindEvents();
    }

    function bindEvents() {
        document.getElementById('ks-domain-new')?.addEventListener('click', () => fillForm(null));
        document.getElementById('ks-domain-reset')?.addEventListener('click', () => fillForm(null));
        document.getElementById('ks-domain-refresh')?.addEventListener('click', () => refresh(state.editingDomain));

        // ── Botones de plantilla ──────────────────────────────────────────────
        function insertTemplate(textareaId, content) {
            const ta = document.getElementById(textareaId);
            if (!ta) return;
            if (ta.value.trim() && ta.value.trim() !== '{}') {
                if (!window.confirm('El campo ya tiene contenido. ¿Sobreescribir con la plantilla?')) return;
            }
            ta.value = content;
        }

        document.getElementById('ks-domain-ia-gen')?.addEventListener('click', async () => {
            const iaStatus = document.getElementById('ks-domain-ia-status');
            const scriptTa = document.getElementById('ks-domain-script');
            const urlInput = document.getElementById('ks-domain-ia-url');
            const domainInput = document.getElementById('ks-domain-domain');
            const url = urlInput?.value?.trim() || '';
            const dominio = domainInput?.value?.trim() || '';

            if (!url) {
                if (iaStatus) { iaStatus.textContent = 'Introduce una URL de ejemplo primero.'; iaStatus.style.color = '#f7768e'; }
                return;
            }
            if (scriptTa?.value?.trim() && !window.confirm('El campo Script ya tiene contenido. ¿Sobreescribir con el script generado por IA?')) return;

            if (iaStatus) { iaStatus.textContent = '⏳ Generando script con IA…'; iaStatus.style.color = '#9aa5ce'; }
            const btn = document.getElementById('ks-domain-ia-gen');
            if (btn) btn.disabled = true;

            try {
                // Obtener HTML de muestra para ayudar a la IA
                let htmlMuestra = '';
                try {
                    const fetchRes = await api.authFetch(`${BACKEND_URL}/links/preview`, {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ url }),
                    });
                    if (fetchRes.ok) {
                        const fetchData = await fetchRes.json();
                        htmlMuestra = (fetchData.html || '').slice(0, 8000);
                    }
                } catch (_) {}

                const genRes = await api.authFetch(`${BACKEND_URL}/admin/ia/generar-scraper-script`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ url, dominio, html_muestra: htmlMuestra, notas: '' }),
                });
                if (!genRes.ok) {
                    const err = await genRes.json().catch(() => ({}));
                    throw new Error(err.detail || `HTTP ${genRes.status}`);
                }
                const genData = await genRes.json();
                if (scriptTa) scriptTa.value = genData.script || '';
                if (iaStatus) { iaStatus.textContent = `Script generado para ${genData.dominio}. Revísalo y ajusta si es necesario.`; iaStatus.style.color = '#9ece6a'; }
            } catch (err) {
                if (iaStatus) { iaStatus.textContent = `❌ ${err.message}`; iaStatus.style.color = '#f7768e'; }
            } finally {
                if (btn) btn.disabled = false;
            }
        });

        document.getElementById('ks-domain-tpl-python')?.addEventListener('click', () => {
            insertTemplate('ks-domain-script', `# requirements: scrapling, requests, beautifulsoup4
# Plantilla multi-fase: Scrapling (fase 0) → requests+BS4 (fase 1) → Playwright (fase 2)
import sys, json
from urllib.parse import urljoin

def main():
    if len(sys.argv) < 2:
        print(json.dumps([]))
        return
    url = sys.argv[1]
    productos = []

    # ── FASE 0: Scrapling StealthyFetcher (HTTP stealth, sin navegador, barato) ─
    try:
        from scrapling.fetchers import StealthyFetcher
        page = StealthyFetcher.fetch(url, timeout=25000)
        if page.status == 200:
            for cont in page.css(".product-card"):  # ← ajustar selector
                nombre_el = cont.css("h3, .title")
                precio_el = cont.css(".price, span[class*=price]")
                img_el    = cont.css("img")
                url_el    = cont.css("a[href]")
                nombre = nombre_el[0].text.strip() if nombre_el else ""
                precio = precio_el[0].text.strip() if precio_el else ""
                imagen = img_el[0].attrib.get("src","") if img_el else ""
                href   = url_el[0].attrib.get("href","") if url_el else ""
                if href and not href.startswith("http"):
                    href = urljoin(url, href)
                if nombre:
                    productos.append({"nombre": nombre, "precio": precio, "imagen": imagen, "url": href})
        if len([p for p in productos if all(p.get(k) for k in ("nombre","precio","imagen","url"))]) >= 3:
            print(json.dumps(productos)); return
        productos = []
    except Exception:
        pass

    # ── FASE 1: requests + BeautifulSoup (HTTP puro, sin anti-bot) ────────────
    try:
        import requests
        from bs4 import BeautifulSoup
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
        if resp.status_code == 200:
            soup = BeautifulSoup(resp.text, "html.parser")
            for item in soup.select(".product-card"):  # ← ajustar selector
                nombre = item.select_one("h3, .title").get_text(strip=True) if item.select_one("h3, .title") else ""
                precio = item.select_one(".price").get_text(strip=True) if item.select_one(".price") else ""
                img = item.select_one("img")
                imagen = img.get("src","") if img else ""
                a = item.select_one("a[href]")
                href = a["href"] if a else url
                if href and not href.startswith("http"):
                    href = urljoin(url, href)
                if nombre:
                    productos.append({"nombre": nombre, "precio": precio, "imagen": imagen, "url": href})
        if len([p for p in productos if all(p.get(k) for k in ("nombre","precio","imagen","url"))]) >= 3:
            print(json.dumps(productos)); return
        productos = []
    except Exception:
        pass

    # ── FASE 2: Scrapling DynamicFetcher (Playwright vía Scrapling, SPA/React) ─
    try:
        from scrapling.fetchers import DynamicFetcher
        page = DynamicFetcher.fetch(url, timeout=35000)
        for cont in page.css(".product-card"):  # ← ajustar selector
            nombre_el = cont.css("h3, .title")
            precio_el = cont.css(".price, span[class*=price]")
            img_el    = cont.css("img")
            url_el    = cont.css("a[href]")
            nombre = nombre_el[0].text.strip() if nombre_el else ""
            precio = precio_el[0].text.strip() if precio_el else ""
            imagen = img_el[0].attrib.get("src","") if img_el else ""
            href   = url_el[0].attrib.get("href","") if url_el else ""
            if href and not href.startswith("http"):
                href = urljoin(url, href)
            if nombre:
                productos.append({"nombre": nombre, "precio": precio, "imagen": imagen, "url": href})
        if len([p for p in productos if all(p.get(k) for k in ("nombre","precio","imagen","url"))]) >= 3:
            print(json.dumps(productos)); return
        productos = []
    except Exception:
        pass

    # ── FASE 3: Playwright directo (navegador completo, último recurso) ────────
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            ctx = browser.new_context(user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36")
            page = ctx.new_page()
            page.goto(url, timeout=40000, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)
            for item in page.query_selector_all(".product-card"):  # ← ajustar selector
                try:
                    nombre = item.query_selector("h3,.title").inner_text().strip()
                    precio = item.query_selector(".price").inner_text().strip()
                    imagen = item.query_selector("img").get_attribute("src") or ""
                    href = item.query_selector("a").get_attribute("href") or url
                    if href and not href.startswith("http"):
                        href = urljoin(url, href)
                    if nombre:
                        productos.append({"nombre": nombre, "precio": precio, "imagen": imagen, "url": href})
                except Exception:
                    continue
            browser.close()
    except Exception:
        pass

    print(json.dumps(productos))

if __name__ == "__main__":
    main()
`);
        });
        document.getElementById('ks-domain-tpl-normalize')?.addEventListener('click', () => {
            insertTemplate('ks-domain-normalize', TEMPLATE_NORMALIZE);
        });
        // ─────────────────────────────────────────────────────────────────────
        document.getElementById('ks-domain-save')?.addEventListener('click', async () => {
            try {
                const payload = readPayload();
                validatePayload(payload);
                if (state.editingDomain) {
                    await updateConfig(state.editingDomain, payload);
                    setStatus(`Dominio ${payload.domain} actualizado.`, 'success');
                } else {
                    await createConfig(payload);
                    setStatus(`Dominio ${payload.domain} creado.`, 'success');
                }
                await refresh(payload.domain);
            } catch (error) {
                setStatus(error.message || String(error), 'error');
            }
        });

        document.getElementById('ks-domain-delete')?.addEventListener('click', async () => {
            if (!state.editingDomain) return;
            if (!window.confirm(`¿Borrar la configuración de ${state.editingDomain}?`)) return;
            try {
                await deleteConfig(state.editingDomain);
                setStatus(`Dominio ${state.editingDomain} borrado.`, 'success');
                await refresh();
            } catch (error) {
                setStatus(error.message || String(error), 'error');
            }
        });

        root.querySelectorAll('[data-domain-edit]').forEach((button) => {
            button.addEventListener('click', () => {
                const domain = button.getAttribute('data-domain-edit');
                const item = state.items.find((entry) => entry.domain === domain);
                if (item) fillForm(item);
            });
        });

        root.querySelectorAll('[data-domain-delete]').forEach((button) => {
            button.addEventListener('click', async () => {
                const domain = String(button.getAttribute('data-domain-delete') || '');
                if (!domain || !window.confirm(`¿Borrar la configuración de ${domain}?`)) return;
                try {
                    await deleteConfig(domain);
                    setStatus(`Dominio ${domain} borrado.`, 'success');
                    await refresh();
                } catch (error) {
                    setStatus(error.message || String(error), 'error');
                }
            });
        });
    }

    async function refresh(preferredDomain = '') {
        try {
            state.items = await fetchConfigs();
            render();
            const selected = state.items.find((item) => item.domain === preferredDomain)
                || state.items.find((item) => item.domain === state.editingDomain)
                || null;
            fillForm(selected);
        } catch (error) {
            render();
            setStatus(error.message || String(error), 'error');
        }
    }

    render();
    refresh();
})();