// Detecta ASIN/EAN en la página actual y muestra el overlay de rentabilidad

let overlay = null;
let currentQuery = null;
let opConfig = {};

/* ── Config remota (servidor controla tema/textos/avisos/kill-switch) ── */
function loadConfig() {
  return new Promise(resolve => {
    try {
      chrome.runtime.sendMessage({ type: "GET_CONFIG" }, (cfg) => {
        if (chrome.runtime.lastError) return resolve({});
        resolve(cfg && typeof cfg === "object" ? cfg : {});
      });
    } catch (_e) { resolve({}); }
  });
}

// Etiqueta configurable con valor por defecto
function L(key, fallback) {
  return (opConfig.labels && opConfig.labels[key]) || fallback;
}

// Aplica el tema del servidor como variables CSS sobre el overlay (CSP-safe)
function applyTheme(el) {
  const t = opConfig.theme || {};
  const map = {
    "--op-header-from": t.headerFrom, "--op-header-to": t.headerTo,
    "--op-accent": t.accent, "--op-accent-dark": t.accentDark,
    "--op-accent-soft": t.accentSoft, "--op-border": t.border,
    "--op-bg": t.bg, "--op-text": t.text, "--op-text-muted": t.textMuted,
    "--op-text-soft": t.textSoft, "--op-surface": t.surface,
    "--op-surface-bd": t.surfaceBorder, "--op-radius": t.radius,
  };
  for (const k in map) { if (map[k]) el.style.setProperty(k, map[k]); }
}

// Compara versiones tipo "1.2.0" (devuelve true si a < b)
function versionLt(a, b) {
  const pa = String(a || "0").split("."), pb = String(b || "0").split(".");
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const x = parseInt(pa[i] || "0", 10), y = parseInt(pb[i] || "0", 10);
    if (x !== y) return x < y;
  }
  return false;
}

// HTML de banners (aviso del servidor + aviso de actualización pendiente)
function buildBanners() {
  let html = "";
  const myVer = chrome.runtime.getManifest().version;
  if (opConfig.min_version && versionLt(myVer, opConfig.min_version)) {
    const url = opConfig.update_url || "https://open-profit.com/extension.html";
    html += `<div class="op-banner op-banner-warn">⚠️ <div>Hay una versión nueva de la extensión. <a href="${url}" target="_blank">Descárgala aquí</a></div></div>`;
  }
  if (opConfig.notice) {
    const lvl = opConfig.notice_level === "warn" ? "warn" : "info";
    html += `<div class="op-banner op-banner-${lvl}">📣 <div>${opConfig.notice}</div></div>`;
  }
  return html;
}

const AMAZON_MARKET_LABELS = {
  "amazon.es": "Amazon ES",
  "amazon.de": "Amazon DE",
  "amazon.fr": "Amazon FR",
  "amazon.it": "Amazon IT",
  "amazon.co.uk": "Amazon UK",
  "amazon.nl": "Amazon NL",
  "amazon.pl": "Amazon PL",
  "amazon.se": "Amazon SE",
  "amazon.com.be": "Amazon BE",
  "amazon.com.tr": "Amazon TR",
};

const AMAZON_MARKET_PRICE_KEY = {
  "amazon.de": "de", "amazon.fr": "fr", "amazon.it": "it",
  "amazon.co.uk": "uk", "amazon.nl": "nl", "amazon.pl": "pl",
  "amazon.se": "se", "amazon.com.be": "be", "amazon.com.tr": "tr",
};

function detectAmazonMarket() {
  const host = location.hostname.replace(/^www\./, "");
  return host.startsWith("amazon.") ? host : null;
}

function detectQuery() {
  const url = location.href;

  const asinMatch = url.match(/\/dp\/([A-Z0-9]{10})/);
  if (asinMatch) return asinMatch[1];

  const metaEan = document.querySelector('meta[itemprop="gtin13"], meta[name="ean"]');
  if (metaEan) return metaEan.getAttribute("content");

  const eanEl = document.querySelector('[data-ean], [data-gtin]');
  if (eanEl) return eanEl.dataset.ean || eanEl.dataset.gtin;

  const title = document.title.split(" - ")[0].trim();
  return title.length > 5 ? title : null;
}

function createOverlay() {
  const div = document.createElement("div");
  div.id = "op-overlay";
  div.innerHTML = `
    <div id="op-header">
      <span id="op-logo">${L("brand", "Open Profit")}</span>
      <button id="op-close">✕</button>
    </div>
    <div id="op-body">
      ${buildBanners()}
      <div id="op-loading">${L("loading", "Buscando en base de datos...")}</div>
      <div id="op-result" style="display:none"></div>
      <div id="op-error" style="display:none"></div>
    </div>
  `;
  applyTheme(div);
  document.body.appendChild(div);
  div.querySelector("#op-close").addEventListener("click", () => div.remove());
  return div;
}

const PROVIDER_COLORS = {
  carrefour:      "#003d8f",
  mediamarkt:     "#cc0000",
  pccomponentes:  "#e85d04",
};

function providerColor(name) {
  if (!name) return "#475569";
  const lower = name.toLowerCase();
  for (const [key, color] of Object.entries(PROVIDER_COLORS)) {
    if (lower.includes(key)) return color;
  }
  return "#475569";
}

function renderResult(data) {
  if (!data.found || !data.results.length) {
    return `<div class="op-not-found">${L("notFound", "Producto no encontrado en Open Profit")}</div>`;
  }

  const first = data.results[0];
  const market = detectAmazonMarket();
  const marketLabel = (market && AMAZON_MARKET_LABELS[market]) || "Amazon";
  const marketKey = market && AMAZON_MARKET_PRICE_KEY[market];

  // Precio del mercado correcto: si estamos en DE usa precios_eu.de, etc.
  let amazonPrice = "—";
  if (marketKey && first.precios_eu?.[marketKey] != null) {
    amazonPrice = first.precios_eu[marketKey].toFixed(2) + "€";
  } else if (first.precio_amazon != null) {
    amazonPrice = first.precio_amazon.toFixed(2) + "€";
  }

  // Ordenar por precio proveedor ascendente, nulls al final
  const sorted = [...data.results].sort((a, b) => {
    if (a.precio_proveedor == null) return 1;
    if (b.precio_proveedor == null) return -1;
    return a.precio_proveedor - b.precio_proveedor;
  });

  const bsr = first.bsr ? `BSR #${first.bsr.toLocaleString()}` : null;
  const reviews = first.num_reseñas ? `⭐ ${first.num_reseñas.toLocaleString()}` : null;

  // Precio Amazon en el mercado actual para comparación
  const amazonPriceNum = (() => {
    if (marketKey && first.precios_eu?.[marketKey] != null) return first.precios_eu[marketKey];
    return first.precio_amazon ?? null;
  })();

  const providerRows = sorted.map((p, i) => {
    const profit = p.beneficio_fba ?? p.beneficio_fbm;
    const margin = p.margen_fba ?? p.margen_fbm;
    const profitClass = profit != null && profit > 0 ? "op-green" : "op-red";
    const color = providerColor(p.proveedor);
    const cheapestBadge = i === 0
      ? `<span class="op-cheapest-badge">Más barato</span>`
      : "";
    const samePriceBadge = (
      p.precio_proveedor != null &&
      amazonPriceNum != null &&
      Math.abs(p.precio_proveedor - amazonPriceNum) < 0.01
    ) ? `<span class="op-sameprice-badge">= Amazon</span>` : "";

    return `
      <div class="op-provider-row${i === 0 ? " op-cheapest" : ""}">
        <div class="op-provider-left">
          <span class="op-provider-dot" style="background:${color}"></span>
          <div class="op-provider-info">
            <div class="op-provider-name">${p.proveedor || "—"}${cheapestBadge}${samePriceBadge}</div>
            <div class="op-provider-price">${p.precio_proveedor != null ? p.precio_proveedor.toFixed(2) + "€" : "—"}</div>
          </div>
        </div>
        <div class="op-provider-right">
          ${profit != null
            ? `<div class="op-provider-profit ${profitClass}">${profit > 0 ? "+" : ""}${profit.toFixed(2)}€</div>`
            : `<div class="op-provider-profit op-gray">—</div>`}
          ${margin != null ? `<div class="op-provider-margin ${profitClass}">${margin.toFixed(1)}%</div>` : ""}
          ${p.url_proveedor ? `<a class="op-provider-link" href="${p.url_proveedor}" target="_blank" title="Ver en proveedor">→</a>` : ""}
        </div>
      </div>
    `;
  }).join("");

  return `
    <div class="op-product">
      ${first.imagen ? `<img class="op-img" src="${first.imagen}" alt="">` : ""}
      <div>
        <div class="op-name">${first.nombre || "—"}</div>
        ${first.asin ? `<div class="op-meta">ASIN: <b>${first.asin}</b></div>` : ""}
        ${first.ean ? `<div class="op-meta">EAN: <b>${first.ean}</b></div>` : ""}
      </div>
    </div>
    <div class="op-amazon-bar">
      <span class="op-amazon-price">${marketLabel}: <b>${amazonPrice}</b></span>
      ${bsr ? `<span class="op-amazon-meta">${bsr}</span>` : ""}
      ${reviews ? `<span class="op-amazon-meta">${reviews}</span>` : ""}
    </div>
    <div class="op-providers-header">
      <span class="op-providers-title">${L("providers", "Proveedores")}</span>
      <span class="op-providers-count">${sorted.length}</span>
    </div>
    <div class="op-providers-list">
      ${providerRows}
    </div>
    ${first.ultima_comprobacion ? `<div class="op-updated">Actualizado: ${new Date(first.ultima_comprobacion).toLocaleDateString("es-ES")}</div>` : ""}
    <div class="op-actions">
      ${first.url_amazon ? `<a class="op-link op-link-amazon" href="${first.url_amazon}" target="_blank">${L("viewAmazon", "Ver en Amazon →")}</a>` : ""}
      <button class="op-btn-download" data-payload="${encodeURIComponent(JSON.stringify(data))}">⬇ JSON</button>
    </div>
  `;
}

async function analyze() {
  if (opConfig.enabled === false) return; // kill-switch desde el servidor
  const query = detectQuery();
  if (!query || query === currentQuery) return;
  currentQuery = query;

  if (overlay) overlay.remove();
  overlay = createOverlay();

  chrome.runtime.sendMessage({ type: "SEARCH_PRODUCT", query }, (resp) => {
    const loadingEl = overlay.querySelector("#op-loading");
    const resultEl  = overlay.querySelector("#op-result");
    const errorEl   = overlay.querySelector("#op-error");

    loadingEl.style.display = "none";

    if (chrome.runtime.lastError || resp?.error) {
      errorEl.textContent = resp?.error || "Error de conexión";
      errorEl.style.display = "block";
      return;
    }

    resultEl.innerHTML = renderResult(resp);
    resultEl.style.display = "block";

    const dlBtn = resultEl.querySelector(".op-btn-download");
    if (dlBtn) {
      dlBtn.addEventListener("click", () => {
        const payload = JSON.parse(decodeURIComponent(dlBtn.dataset.payload));
        const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
        const url  = URL.createObjectURL(blob);
        const a    = Object.assign(document.createElement("a"), {
          href: url,
          download: `open-profit-${payload.results?.[0]?.asin || Date.now()}.json`,
        });
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
      });
    }
  });
}

// Arranque: cargamos la config del servidor y luego analizamos.
loadConfig().then(cfg => {
  opConfig = cfg || {};
  analyze();
});

let lastUrl = location.href;
const observer = new MutationObserver(() => {
  if (location.href !== lastUrl) {
    lastUrl = location.href;
    currentQuery = null;
    analyze();
  }
});
observer.observe(document.body, { childList: true, subtree: true });
