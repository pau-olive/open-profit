#!/usr/bin/env bash
set -euo pipefail

RUN=0
NO_BUILD=0

for arg in "$@"; do
  case "$arg" in
    --run) RUN=1 ;;
    --no-build) NO_BUILD=1 ;;
    -h|--help)
      echo "Usage: ./setup-worker.sh [--run] [--no-build]"
      exit 0
      ;;
  esac
done

read_nonempty() {
  local prompt="$1"
  local def="${2:-}"
  local v
  while true; do
    if [[ -n "$def" ]]; then
      read -r -p "$prompt [$def]: " v || true
      v="${v:-$def}"
    else
      read -r -p "$prompt: " v || true
    fi
    v="${v## }"; v="${v%% }"
    if [[ -n "$v" ]]; then
      printf '%s' "$v"
      return 0
    fi
  done
}

get_env_var_value() {
  local file="$1"
  local name="$2"
  [[ -f "$file" ]] || { echo ""; return 0; }
  local line
  line=$(grep -E "^\s*${name}=" "$file" | head -n 1 || true)
  [[ -n "$line" ]] || { echo ""; return 0; }
  echo "${line#*=}"
}

upsert_env_var() {
  local file="$1"
  local name="$2"
  local value="$3"

  if [[ ! -f "$file" ]]; then
    {
      echo "# Generado por setup-worker.sh"
      echo "${name}=${value}"
    } > "$file"
    return 0
  fi

  local tmp
  tmp=$(mktemp)
  awk -v k="$name" -v v="$value" '
    BEGIN{found=0}
    $0 ~ "^"k"=" {print k"="v; found=1; next}
    {print}
    END{ if(!found){ print k"="v } }
  ' "$file" > "$tmp"
  mv "$tmp" "$file"
}

try_worker_config_probe() {
  local server_url="$1"
  local device_key="$2"

  local base="${server_url%/}"
  local candidates=("$base")
  if [[ "${base,,}" != */api ]]; then
    candidates+=("$base/api")
  fi

  for c in "${candidates[@]}"; do
    local uri="${c%/}/worker/config"

    # -sS: silent but show errors; -m: timeout
    # We accept non-200 to provide better feedback.
    local http_code
    http_code=$(curl -sS -m 10 -o /tmp/ks_worker_probe.json -w "%{http_code}" \
      -H "X-Worker-Key: ${device_key}" \
      -H "Accept: application/json" \
      "$uri" || echo "000")

    if [[ "$http_code" == "200" ]]; then
      echo "$c"
      return 0
    fi

    if [[ "$http_code" == "401" || "$http_code" == "403" ]]; then
      echo "AUTH_ERROR:$c"
      return 0
    fi
  done

  echo ""
}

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

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$here"

echo "=== Open Profit worker setup (Linux/macOS) ==="
echo "Este asistente creará/actualizará distributed-worker/.env"
echo "Esta carpeta ya es autónoma y puede moverse sola a otro servidor"
echo

env_path="$here/.env"

existing_server_url="$(get_env_var_value "$env_path" "SERVER_URL")"
existing_device_key="$(get_env_var_value "$env_path" "DEVICE_KEY")"
existing_update_url="$(get_env_var_value "$env_path" "KS_WORKER_UPDATE_URL")"
existing_require_ssh="$(get_env_var_value "$env_path" "KS_WORKER_REQUIRE_SSH_TUNNEL")"
existing_ssh_host="$(get_env_var_value "$env_path" "KS_WORKER_SSH_HOST")"
existing_ssh_user="$(get_env_var_value "$env_path" "KS_WORKER_SSH_USER")"
existing_ssh_port="$(get_env_var_value "$env_path" "KS_WORKER_SSH_PORT")"
existing_ssh_remote_port="$(get_env_var_value "$env_path" "KS_WORKER_SSH_REMOTE_PORT")"
existing_ssh_local_port="$(get_env_var_value "$env_path" "KS_WORKER_SSH_LOCAL_PORT")"
existing_ssh_key_path="$(get_env_var_value "$env_path" "KS_WORKER_SSH_KEY_PATH")"

server_default="${existing_server_url:-http://host.docker.internal:8000}"
server_url="$(read_nonempty "SERVER_URL (Enter para mantener)" "$server_default")"

if [[ -n "$existing_device_key" ]]; then
  read -r -p "DEVICE_KEY (pega la clave; Enter para mantener la actual): " device_key || true
  device_key="${device_key:-$existing_device_key}"
else
  device_key="$(read_nonempty "DEVICE_KEY (pega la clave del dispositivo)")"
fi

if [[ -n "$existing_update_url" ]]; then
  read -r -p "KS_WORKER_UPDATE_URL (URL privada de actualización; Enter para mantener la actual): " update_url || true
  update_url="${update_url:-$existing_update_url}"
else
  read -r -p "KS_WORKER_UPDATE_URL (URL privada de actualización; Enter para omitir): " update_url || true
  update_url="${update_url:-}"
fi

require_ssh_default="${existing_require_ssh:-1}"
require_ssh="$(read_nonempty "KS_WORKER_REQUIRE_SSH_TUNNEL (1 obligatorio / 0 opcional)" "$require_ssh_default")"

server_host="$(derive_host_from_server_url "$server_url")"
auto_ssh_host="${server_host:-}"
auto_ssh_user="${USER:-worker}"
auto_ssh_remote_port="$(derive_ssh_remote_port "$device_key")"

ssh_host="${existing_ssh_host:-$auto_ssh_host}"
ssh_user="${existing_ssh_user:-$auto_ssh_user}"
ssh_port="${existing_ssh_port:-222}"
ssh_remote_port="${existing_ssh_remote_port:-$auto_ssh_remote_port}"
ssh_local_port="${existing_ssh_local_port:-222}"
ssh_key_path="${existing_ssh_key_path:-}"

if [[ "$require_ssh" == "1" ]]; then
  ssh_host="$(read_nonempty "KS_WORKER_SSH_HOST (host SSH al que se conecta el worker)" "$ssh_host")"
  ssh_user="$(read_nonempty "KS_WORKER_SSH_USER (usuario SSH)" "$ssh_user")"
  ssh_port="$(read_nonempty "KS_WORKER_SSH_PORT" "$ssh_port")"
  ssh_remote_port="$(read_nonempty "KS_WORKER_SSH_REMOTE_PORT (puerto remoto publicado en servidor SSH)" "$ssh_remote_port")"
  ssh_local_port="$(read_nonempty "KS_WORKER_SSH_LOCAL_PORT (normalmente 222)" "$ssh_local_port")"
  read -r -p "KS_WORKER_SSH_KEY_PATH (ruta a clave privada, Enter para omitir): " raw_key_path || true
  if [[ -n "$raw_key_path" ]]; then
    ssh_key_path="$raw_key_path"
  fi
fi

if [[ ! -f "$env_path" ]]; then
  {
    echo "# Generado por setup-worker.sh"
    echo "SERVER_URL=$server_url"
    echo "DEVICE_KEY=$device_key"
    echo "# Opcional:"
    echo "# KS_WORKER_UPDATE_URL=https://tu-endpoint-privado/worker-update.zip"
    echo "KS_WORKER_REQUIRE_SSH_TUNNEL=$require_ssh"
    echo "KS_WORKER_SSH_HOST=$ssh_host"
    echo "KS_WORKER_SSH_USER=$ssh_user"
    echo "KS_WORKER_SSH_PORT=$ssh_port"
    echo "KS_WORKER_SSH_REMOTE_PORT=$ssh_remote_port"
    echo "KS_WORKER_SSH_LOCAL_PORT=$ssh_local_port"
    echo "KS_WORKER_SSH_REMOTE_BIND_HOST=127.0.0.1"
    echo "KS_WORKER_SSH_STRICT_HOST_KEY_CHECKING=accept-new"
    echo "KS_WORKER_SSH_SERVER_ALIVE_INTERVAL=30"
    echo "KS_WORKER_SSH_SERVER_ALIVE_COUNT_MAX=3"
    echo "KS_WORKER_SSH_KEY_PATH=$ssh_key_path"
    echo "# KS_WORKER_HEARTBEAT_SEC=15"
    echo "# KS_WORKER_PREFETCH_NORMAL=5"
    echo "# KS_WORKER_PREFETCH_AMAZON=3"
  } > "$env_path"
  echo "OK: creado $env_path"
else
  upsert_env_var "$env_path" "SERVER_URL" "$server_url"
  upsert_env_var "$env_path" "DEVICE_KEY" "$device_key"
  echo "OK: actualizado $env_path"
fi

upsert_env_var "$env_path" "KS_WORKER_UPDATE_URL" "$update_url"
upsert_env_var "$env_path" "KS_WORKER_REQUIRE_SSH_TUNNEL" "$require_ssh"
upsert_env_var "$env_path" "KS_WORKER_SSH_HOST" "$ssh_host"
upsert_env_var "$env_path" "KS_WORKER_SSH_USER" "$ssh_user"
upsert_env_var "$env_path" "KS_WORKER_SSH_PORT" "$ssh_port"
upsert_env_var "$env_path" "KS_WORKER_SSH_REMOTE_PORT" "$ssh_remote_port"
upsert_env_var "$env_path" "KS_WORKER_SSH_LOCAL_PORT" "$ssh_local_port"
upsert_env_var "$env_path" "KS_WORKER_SSH_REMOTE_BIND_HOST" "127.0.0.1"
upsert_env_var "$env_path" "KS_WORKER_SSH_STRICT_HOST_KEY_CHECKING" "accept-new"
upsert_env_var "$env_path" "KS_WORKER_SSH_SERVER_ALIVE_INTERVAL" "30"
upsert_env_var "$env_path" "KS_WORKER_SSH_SERVER_ALIVE_COUNT_MAX" "3"
upsert_env_var "$env_path" "KS_WORKER_SSH_KEY_PATH" "$ssh_key_path"

if [[ ! -f "$here/data/static_scraping_plans.json" ]]; then
  echo "AVISO: falta data/static_scraping_plans.json (cópialo desde el servidor)." >&2
fi

probe="$(try_worker_config_probe "$server_url" "$device_key")"
if [[ -n "$probe" ]]; then
  if [[ "$probe" == AUTH_ERROR:* ]]; then
    echo "AVISO: el servidor responde, pero la clave parece incorrecta (401/403)." >&2
    echo "       Revisa DEVICE_KEY y que el dispositivo exista." >&2
  else
    echo "OK: conexión al servidor correcta ($probe)"
  fi
else
  echo "AVISO: no pude validar /worker/config ahora mismo." >&2
  echo "       Revisa SERVER_URL (IP/puerto), firewall y la clave." >&2
fi

should_run=$RUN
if [[ "$RUN" -eq 0 ]]; then
  read -r -p "¿Arrancar el worker ahora con docker compose? (Y/n): " ans || true
  ans="${ans,,}"
  if [[ -z "$ans" || "$ans" == "y" || "$ans" == "yes" || "$ans" == "s" || "$ans" == "si" ]]; then
    should_run=1
  fi
fi

if [[ "$should_run" -eq 1 ]]; then
  if [[ "$NO_BUILD" -eq 1 ]]; then
    echo "Ejecutando: docker compose up -d"
    docker compose up -d
  else
    echo "Ejecutando: docker compose up -d --build"
    docker compose up -d --build
  fi
fi

echo "Hecho."
