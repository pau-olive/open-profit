const viewLogin  = document.getElementById("view-login");
const viewUser   = document.getElementById("view-user");
const loginError = document.getElementById("login-error");
const btnLogin   = document.getElementById("btn-login");
const btnLogout  = document.getElementById("btn-logout");
const emailInput = document.getElementById("login-email");
const passInput  = document.getElementById("login-pass");

function showLogin() {
  viewLogin.classList.add("active");
  viewUser.classList.remove("active");
}

function showUser(data) {
  viewLogin.classList.remove("active");
  viewUser.classList.add("active");
  document.getElementById("u-name").textContent  = data.display_name || data.username;
  document.getElementById("u-plan").textContent  = (data.plan || "—").toUpperCase();
  document.getElementById("u-email").textContent = data.email || "—";
}

// Al abrir el popup: verificar si hay sesión activa
chrome.runtime.sendMessage({ type: "GET_ME" }, (resp) => {
  if (resp) showUser(resp);
  else showLogin();
});

// Versión + comprobación de actualización (config del servidor)
const myVersion = chrome.runtime.getManifest().version;
document.getElementById("op-version").textContent = "· v" + myVersion;

function versionLt(a, b) {
  const pa = String(a || "0").split("."), pb = String(b || "0").split(".");
  for (let i = 0; i < Math.max(pa.length, pb.length); i++) {
    const x = parseInt(pa[i] || "0", 10), y = parseInt(pb[i] || "0", 10);
    if (x !== y) return x < y;
  }
  return false;
}

chrome.runtime.sendMessage({ type: "GET_CONFIG", force: true }, (cfg) => {
  if (chrome.runtime.lastError || !cfg) return;
  if (cfg.min_version && versionLt(myVersion, cfg.min_version)) {
    const el = document.getElementById("op-update");
    if (cfg.update_url) el.href = cfg.update_url;
    el.classList.add("show");
  }
});

btnLogin.addEventListener("click", doLogin);
passInput.addEventListener("keydown", e => { if (e.key === "Enter") doLogin(); });

function doLogin() {
  const email = emailInput.value.trim();
  const pass  = passInput.value;
  if (!email || !pass) {
    loginError.textContent = "Introduce tu correo y contraseña.";
    return;
  }
  btnLogin.disabled = true;
  btnLogin.textContent = "Conectando...";
  loginError.textContent = "";

  chrome.runtime.sendMessage({ type: "LOGIN", email, password: pass }, (resp) => {
    btnLogin.disabled = false;
    btnLogin.textContent = "Iniciar sesión";
    if (resp?.error) {
      loginError.textContent = resp.error;
      return;
    }
    passInput.value = "";
    showUser(resp);
  });
}

btnLogout.addEventListener("click", () => {
  chrome.runtime.sendMessage({ type: "LOGOUT" }, showLogin);
});
