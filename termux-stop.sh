#!/usr/bin/env bash
set -euo pipefail

# TeleFlix Safe Termux Stop Script
# Stops ONLY the TeleFlix uvicorn process, cleans PID file, and releases wake lock.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="${SCRIPT_DIR}"
TERMUX_PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
export PATH="${TERMUX_PREFIX}/bin:$PATH"

DATA_DIR="${PROJECT_DIR}/data"
PID_FILE="${DATA_DIR}/teleflix.pid"

log_info() { printf '[TeleFlix] %s\n' "$*"; }
log_warn() { printf '[ WARN ] %s\n' "$*" >&2; }

is_teleflix_pid() {
  local pid="$1"
  [[ -n "${pid}" && "${pid}" =~ ^[0-9]+$ ]] || return 1
  kill -0 "${pid}" 2>/dev/null || return 1
  local cmdline=""
  if [[ -r "/proc/${pid}/cmdline" ]]; then
    cmdline="$(tr '\0' ' ' < "/proc/${pid}/cmdline" 2>/dev/null || true)"
  else
    cmdline="$(ps -p "${pid}" -o args= 2>/dev/null || true)"
  fi
  [[ "${cmdline}" == *"uvicorn"* && "${cmdline}" == *"app.main:app"* ]]
}

COLLECTED_PIDS=()

if [[ -f "${PID_FILE}" ]]; then
  FILE_PID="$(tr -d '[:space:]' < "${PID_FILE}" 2>/dev/null || true)"
  if is_teleflix_pid "${FILE_PID}"; then
    COLLECTED_PIDS+=("${FILE_PID}")
  elif [[ -n "${FILE_PID}" ]]; then
    log_warn "Stale PID file (${FILE_PID}) does not match TeleFlix; ignoring PID without killing."
  fi
fi

# Also catch any TeleFlix server process if PID file was missing
for proc_dir in /proc/[0-9]*; do
  pid_cand="${proc_dir##*/}"
  if is_teleflix_pid "${pid_cand}"; then
    already=0
    for existing in "${COLLECTED_PIDS[@]:-}"; do
      if [[ "${existing}" == "${pid_cand}" ]]; then
        already=1
        break
      fi
    done
    if [[ "${already}" -eq 0 ]]; then
      COLLECTED_PIDS+=("${pid_cand}")
    fi
  fi
done

if (( ${#COLLECTED_PIDS[@]} == 0 )); then
  log_info "TeleFlix server is not running."
  rm -f "${PID_FILE}"
else
  for pid in "${COLLECTED_PIDS[@]}"; do
    log_info "Stopping TeleFlix server (PID ${pid}) gracefully..."
    kill -TERM "${pid}" 2>/dev/null || true

    # Wait up to 6 seconds so Telethon disconnects & HLS cache cleans up cleanly
    stopped=0
    for _ in $(seq 1 30); do
      if ! kill -0 "${pid}" 2>/dev/null; then
        stopped=1
        break
      fi
      sleep 0.2
    done

    if [[ "${stopped}" -ne 1 ]]; then
      log_warn "Process ${pid} did not stop gracefully; sending SIGKILL..."
      kill -KILL "${pid}" 2>/dev/null || true
    fi
    log_info "Stopped PID ${pid}."
  done
  rm -f "${PID_FILE}"
fi

# Clean up any leftover HLS temp directory (safe now that TeleFlix is stopped)
if [[ -d "${DATA_DIR}/cache/hls" ]]; then
  rm -rf "${DATA_DIR}/cache/hls/"* 2>/dev/null || true
fi

if command -v termux-wake-unlock >/dev/null 2>&1; then
  termux-wake-unlock || true
  log_info "Termux wake lock released."
fi
