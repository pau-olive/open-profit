const API_BASE = "https://open-profit.com";

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.type === "SEARCH_PRODUCT") {
    getToken().then(token => {
      if (!token) { sendResponse({ error: "No hay sesión activa." }); return; }
      return handleSearch(msg.query, token);
    }).then(r => r && sendResponse(r)).catch(err => sendResponse({ error: err.message }));
    return true;
  }

  if (msg.type === "LOGIN") {
    handleLogin(msg.email, msg.password).then(sendResponse).catch(err => sendResponse({ error: err.message }));
    return true;
  }

  if (msg.type === "GET_ME") {
    getToken().then(token => {
      if (!token) { sendResponse(null); return; }
      return fetchMe(token);
    }).then(r => sendResponse(r ?? null)).catch(() => sendResponse(null));
    return true;
  }

  if (msg.type === "LOGOUT") {
    chrome.storage.local.remove("op_token", () => sendResponse({ ok: true }));
    return true;
  }

  if (msg.type === "GET_CONFIG") {
    getConfig(msg.force).then(sendResponse).catch(() => sendResponse(null));
    return true;
  }
});

/* ── Config remota (controlada desde el servidor: /ext/config.json) ──
   El service worker puede leer open-profit.com sin CORS gracias a
   host_permissions. Cacheamos en storage con TTL corto para que sea rápido
   y resistente si el servidor no responde; siempre intentamos refrescar. */
const CONFIG_URL = `${API_BASE}/ext/config.json`;
const CONFIG_TTL_MS = 10 * 60 * 1000; // 10 min

async function getConfig(force) {
  const cached = await new Promise(r =>
    chrome.storage.local.get("op_config_cache", d => r(d.op_config_cache || null))
  );
  const fresh = cached && !force && (Date.now() - cached.ts) < CONFIG_TTL_MS;
  if (fresh) return cached.data;

  try {
    const res = await fetch(`${CONFIG_URL}?t=${Date.now()}`, { cache: "no-store" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    await new Promise(r =>
      chrome.storage.local.set({ op_config_cache: { ts: Date.now(), data } }, r)
    );
    return data;
  } catch (_e) {
    return cached ? cached.data : {}; // fallback a caché o defaults
  }
}

async function getToken() {
  return new Promise(resolve => {
    chrome.storage.local.get("op_token", d => resolve(d.op_token || null));
  });
}

async function handleLogin(email, password) {
  const body = new URLSearchParams({ username: email, password });
  const res = await fetch(`${API_BASE}/auth/bearer/login`, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body,
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    throw new Error(data.detail || `Error ${res.status}`);
  }
  const { access_token } = await res.json();
  await new Promise(resolve => chrome.storage.local.set({ op_token: access_token }, resolve));
  return fetchMe(access_token);
}

async function fetchMe(token) {
  const res = await fetch(`${API_BASE}/account/me`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) return null;
  return res.json();
}

async function handleSearch(query, token) {
  const res = await fetch(
    `${API_BASE}/api/v1/extension/buscar?q=${encodeURIComponent(query)}`,
    { headers: { Authorization: `Bearer ${token}` } }
  );
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail || `Error ${res.status}`);
  }
  return res.json();
}
