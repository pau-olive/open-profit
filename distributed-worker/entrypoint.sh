#!/usr/bin/env bash
set -euo pipefail

USE_XVFB="${KS_WORKER_XVFB:-1}"
CLEANUP_ON_STARTUP="${KS_WORKER_STARTUP_CLEANUP:-1}"
CLEANUP_ON_UPDATE="${KS_WORKER_CLEANUP_ON_UPDATE:-1}"
REQUIRE_SSH_TUNNEL="${KS_WORKER_REQUIRE_SSH_TUNNEL:-1}"
SSH_TUNNEL_ENABLED="${KS_WORKER_SSH_TUNNEL_ENABLED:-}"

SSH_TUNNEL_PID=""

SERVER_URL="${SERVER_URL:-${KS_SERVER_URL:-}}"
DEVICE_KEY="${DEVICE_KEY:-${KS_DEVICE_KEY:-}}"
DEVICE_KEY_FILE="${DEVICE_KEY_FILE:-${KS_DEVICE_KEY_FILE:-}}"

if [[ -z "${SERVER_URL:-}" ]]; then
  echo "[worker] ERROR: SERVER_URL no está definido" >&2
  exit 1
fi
if [[ -z "${DEVICE_KEY:-}" ]] && [[ -n "${DEVICE_KEY_FILE:-}" ]] && [[ -f "${DEVICE_KEY_FILE}" ]]; then
  DEVICE_KEY="$(cat "${DEVICE_KEY_FILE}" | tr -d '\r\n' | head -c 500)"
fi

if [[ -z "${DEVICE_KEY:-}" ]]; then
  echo "[worker] ERROR: DEVICE_KEY no está definido (ni DEVICE_KEY_FILE válido)" >&2
  exit 1
fi

export SERVER_URL
export DEVICE_KEY

is_truthy() {
  case "${1:-}" in
    1|true|TRUE|yes|YES|y|Y|on|ON) return 0 ;;
    *) return 1 ;;
  esac
}

is_ssh_tunnel_enabled() {
  if [[ -n "${SSH_TUNNEL_ENABLED:-}" ]]; then
    if is_truthy "${SSH_TUNNEL_ENABLED}"; then
      return 0
    fi
    return 1
  fi
  is_truthy "${REQUIRE_SSH_TUNNEL}"
}

cleanup_ssh_tunnel() {
  if [[ -n "${SSH_TUNNEL_PID:-}" ]] && kill -0 "${SSH_TUNNEL_PID}" 2>/dev/null; then
    kill "${SSH_TUNNEL_PID}" 2>/dev/null || true
  fi
}

trap cleanup_ssh_tunnel EXIT INT TERM

derive_host_from_server_url() {
  local raw="$1"
  local hostport
  hostport="$(printf '%s' "$raw" | sed -E 's#^[a-zA-Z]+://##; s#/.*$##')"
  hostport="${hostport%%:*}"
  printf '%s' "$hostport"
}

derive_ssh_remote_port() {
  local seed="$1"
  local base=22000
  local span=1000
  local n
  n="$(printf '%s' "$seed" | cksum | awk '{print $1}')"
  if [[ -z "$n" ]]; then
    n=1
  fi
  echo $((base + (n % span)))
}

start_ssh_tunnel() {
  local ssh_bin=""
  ssh_bin="$(command -v ssh || true)"

  if [[ -z "$ssh_bin" ]]; then
    echo "[worker] ERROR: no existe comando ssh en el runtime" >&2
    return 1
  fi

  local ssh_host="${KS_WORKER_SSH_HOST:-}"
  local ssh_user="${KS_WORKER_SSH_USER:-worker}"
  local ssh_port="${KS_WORKER_SSH_PORT:-222}"
  local remote_port="${KS_WORKER_SSH_REMOTE_PORT:-}"
  local local_port="${KS_WORKER_SSH_LOCAL_PORT:-222}"
  local remote_bind_host="${KS_WORKER_SSH_REMOTE_BIND_HOST:-127.0.0.1}"
  local strict_host="${KS_WORKER_SSH_STRICT_HOST_KEY_CHECKING:-accept-new}"
  local key_path="${KS_WORKER_SSH_KEY_PATH:-}"
  local alive_interval="${KS_WORKER_SSH_SERVER_ALIVE_INTERVAL:-30}"
  local alive_count="${KS_WORKER_SSH_SERVER_ALIVE_COUNT_MAX:-3}"
  local auto_host_from_server_url="${KS_WORKER_SSH_AUTO_HOST_FROM_SERVER_URL:-1}"

  if is_truthy "$auto_host_from_server_url"; then
    ssh_host="$(derive_host_from_server_url "$SERVER_URL")"
  fi

  if [[ -z "$ssh_host" ]]; then
    ssh_host="$(derive_host_from_server_url "$SERVER_URL")"
  fi
  if [[ -z "$remote_port" ]]; then
    remote_port="$(derive_ssh_remote_port "$DEVICE_KEY")"
  fi

  if [[ -z "$ssh_host" || -z "$ssh_user" || -z "$remote_port" ]]; then
    echo "[worker] ERROR: faltan variables SSH (KS_WORKER_SSH_HOST, KS_WORKER_SSH_USER, KS_WORKER_SSH_REMOTE_PORT)" >&2
    return 1
  fi

  local cmd=(
    "$ssh_bin"
    -N
    -T
    -o "ExitOnForwardFailure=yes"
    -o "ServerAliveInterval=${alive_interval}"
    -o "ServerAliveCountMax=${alive_count}"
    -o "StrictHostKeyChecking=${strict_host}"
    -p "${ssh_port}"
    -R "${remote_bind_host}:${remote_port}:127.0.0.1:${local_port}"
  )

  if [[ -n "$key_path" ]]; then
    if [[ ! -f "$key_path" ]]; then
      echo "[worker] ERROR: KS_WORKER_SSH_KEY_PATH no existe: $key_path" >&2
      return 1
    fi
    cmd+=( -i "$key_path" )
  fi

  cmd+=("${ssh_user}@${ssh_host}")

  echo "[worker] Iniciando túnel SSH reverso ${ssh_user}@${ssh_host}:${ssh_port} <- ${remote_bind_host}:${remote_port} -> local:${local_port}"
  "${cmd[@]}" &
  SSH_TUNNEL_PID="$!"

  sleep 2
  if ! kill -0 "${SSH_TUNNEL_PID}" 2>/dev/null; then
    echo "[worker] ERROR: el túnel SSH no quedó activo" >&2
    SSH_TUNNEL_PID=""
    return 1
  fi

  echo "[worker] Túnel SSH activo (pid ${SSH_TUNNEL_PID})"
  return 0
}

ensure_ssh_tunnel() {
  if ! is_ssh_tunnel_enabled; then
    return 0
  fi

  if [[ -n "${SSH_TUNNEL_PID:-}" ]] && kill -0 "${SSH_TUNNEL_PID}" 2>/dev/null; then
    return 0
  fi

  if start_ssh_tunnel; then
    return 0
  fi

  if is_truthy "${REQUIRE_SSH_TUNNEL}"; then
    return 1
  fi

  echo "[worker] AVISO: no se pudo levantar túnel SSH; continuo porque KS_WORKER_REQUIRE_SSH_TUNNEL=0" >&2
  return 0
}

run_py() {
  if [[ "$USE_XVFB" == "1" ]]; then
    xvfb-run -a python "$@"
  else
    python "$@"
  fi
}

run_cleanup() {
  local reason="${1:-startup}"
  local script="/app/distributed-worker/cleanup-worker.sh"
  if [[ -x "$script" ]]; then
    echo "[worker] Ejecutando cleanup (${reason})..."
    "$script" \
      --worker-root /app/distributed-worker \
      --log-retention-days "${KS_WORKER_LOG_RETENTION_DAYS:-7}" \
      --spool-retention-days "${KS_WORKER_SPOOL_RETENTION_DAYS:-14}" \
      --max-log-mb "${KS_WORKER_MAX_LOG_MB:-200}" \
      --keep-log-mb "${KS_WORKER_KEEP_LOG_MB:-50}"
  fi
}

echo "[worker] Iniciando worker remoto HTTP"
echo "[worker] SERVER_URL=${SERVER_URL}"
echo "[worker] Plataforma=$(uname -s 2>/dev/null || echo unknown)"

# Limpia lock residual (puede quedar si el proceso anterior salió abruptamente)
_lock_file="${KS_WORKER_LOCK_FILE:-$(python3 -c 'import tempfile; print(tempfile.gettempdir())' 2>/dev/null || echo /tmp)/remote_worker.lock}"
rm -f "${_lock_file}" 2>/dev/null || true

if ! ensure_ssh_tunnel; then
  echo "[worker] ERROR: requisito de túnel SSH no cumplido" >&2
  exit 1
fi

if [[ "$CLEANUP_ON_STARTUP" == "1" ]]; then
  run_cleanup "startup"
fi

USE_SUPERVISOR="${KS_WORKER_USE_SUPERVISOR:-1}"

while true; do
  if ! ensure_ssh_tunnel; then
    echo "[worker] ERROR: túnel SSH obligatorio caído/no disponible" >&2
    exit 1
  fi

  if is_truthy "$USE_SUPERVISOR"; then
    _main_module="app.worker_supervisor"
  else
    _main_module="app.remote_worker"
  fi

  if run_py -m "$_main_module"; then
    code=0
  else
    code="$?"
  fi

  if [[ "$code" == "42" ]]; then
    echo "[worker] Update solicitado por servidor. Reiniciando..."
    if [[ "$CLEANUP_ON_UPDATE" == "1" ]]; then
      run_cleanup "server-update"
    fi
    sleep 2
    continue
  fi

  if [[ "$code" != "0" ]]; then
    echo "[worker] Worker terminó con código ${code}. Reintento en 5s..."
    sleep 5
    continue
  fi

  break
done
