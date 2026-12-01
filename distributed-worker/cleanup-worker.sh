#!/usr/bin/env bash
set -euo pipefail

WORKER_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG_RETENTION_DAYS="${LOG_RETENTION_DAYS:-7}"
SPOOL_RETENTION_DAYS="${SPOOL_RETENTION_DAYS:-14}"
MAX_LOG_MB="${MAX_LOG_MB:-200}"
KEEP_LOG_MB="${KEEP_LOG_MB:-50}"
PRUNE_DOCKER=0
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --worker-root)
      WORKER_ROOT="$2"; shift 2 ;;
    --log-retention-days)
      LOG_RETENTION_DAYS="$2"; shift 2 ;;
    --spool-retention-days)
      SPOOL_RETENTION_DAYS="$2"; shift 2 ;;
    --max-log-mb)
      MAX_LOG_MB="$2"; shift 2 ;;
    --keep-log-mb)
      KEEP_LOG_MB="$2"; shift 2 ;;
    --prune-docker)
      PRUNE_DOCKER=1; shift ;;
    --dry-run)
      DRY_RUN=1; shift ;;
    -h|--help)
      echo "Usage: ./cleanup-worker.sh [--dry-run] [--prune-docker]"
      exit 0 ;;
    *)
      echo "Unknown arg: $1" >&2
      exit 2 ;;
  esac
done

logs_dir="$WORKER_ROOT/logs"
spool_dir="$WORKER_ROOT/spool"
lock_file="$logs_dir/remote_worker.lock"

max_bytes=$((MAX_LOG_MB * 1024 * 1024))
keep_bytes=$((KEEP_LOG_MB * 1024 * 1024))

echo "=== Distributed worker cleanup ==="
echo "WorkerRoot: $WORKER_ROOT"
if [[ "$DRY_RUN" -eq 1 ]]; then
  echo "Mode: DRY-RUN"
else
  echo "Mode: APPLY"
fi

run_or_echo() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] $*"
  else
    eval "$@"
  fi
}

if [[ -d "$logs_dir" ]]; then
  run_or_echo "find \"$logs_dir\" -type f \\( -name '*.log' -o -name '*.txt' \\) -mtime +$LOG_RETENTION_DAYS -delete"

  if [[ "$DRY_RUN" -eq 0 ]]; then
    while IFS= read -r -d '' f; do
      sz=$(wc -c < "$f" || echo 0)
      if [[ "$sz" -gt "$max_bytes" ]]; then
        tail -c "$keep_bytes" "$f" > "$f.tmp" || true
        mv "$f.tmp" "$f" || true
        echo "[trim] $f"
      fi
    done < <(find "$logs_dir" -type f -name '*.log' -print0)
  else
    echo "[dry-run] trim logs > ${MAX_LOG_MB}MB to ${KEEP_LOG_MB}MB"
  fi
fi

if [[ -d "$spool_dir" ]]; then
  run_or_echo "find \"$spool_dir\" -type f \\( -name '*.tmp' -o -name '*.old' -o -name '*.bak' -o -name '*.partial' -o -name '*.log' \\) -mtime +$SPOOL_RETENTION_DAYS -delete"
fi

if [[ -f "$lock_file" ]]; then
  if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] check stale lock $lock_file"
  else
    pid=$(python - <<'PY' "$lock_file"
import json, sys
p=sys.argv[1]
try:
    with open(p,'r',encoding='utf-8') as f:
        data=json.load(f)
    print(int(data.get('pid') or 0))
except Exception:
    print(0)
PY
)
    if [[ "$pid" -gt 0 ]] && kill -0 "$pid" 2>/dev/null; then
      :
    else
      rm -f "$lock_file" || true
      echo "[cleanup] stale lock removed: $lock_file"
    fi
  fi
fi

if [[ "$PRUNE_DOCKER" -eq 1 ]]; then
  if command -v docker >/dev/null 2>&1; then
    run_or_echo "docker buildx prune -af"
    run_or_echo "docker container prune -f --filter 'until=168h'"
    run_or_echo "docker network prune -f --filter 'until=168h'"
    run_or_echo "docker image prune -f --filter 'until=168h'"
  else
    echo "[warn] docker no disponible; se omite prune"
  fi
fi

echo "=== Done ==="
