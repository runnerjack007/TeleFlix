#!/usr/bin/env bash
set -euo pipefail

# TeleFlix Termux Status Script

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="${SCRIPT_DIR}"
TERMUX_PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
export PATH="${TERMUX_PREFIX}/bin:$PATH"

cd "${PROJECT_DIR}"

VENV_PY="${PROJECT_DIR}/.venv/bin/python"
DATA_DIR="${PROJECT_DIR}/data"
PID_FILE="${DATA_DIR}/teleflix.pid"
DB_FILE="${DATA_DIR}/hub.db"
SESSION_DIR="${DATA_DIR}/sessions"
SESSION_FILE="${SESSION_DIR}/telegram_streamer.session"
CREDS_FILE="${SESSION_DIR}/credentials.json"

# Determine configured port
PORT="8000"
if [[ -x "${VENV_PY}" ]]; then
  PORT="$("${VENV_PY}" -c '
from app.config import Settings
try:
    print(Settings().port)
except Exception:
    print(8000)
' 2>/dev/null || echo 8000)"
elif [[ -f "${PROJECT_DIR}/.env" ]]; then
  ENV_PORT="$(grep -E '^PORT=' "${PROJECT_DIR}/.env" 2>/dev/null | tail -n 1 | cut -d= -f2- | tr -d '[:space:]' || true)"
  [[ "${ENV_PORT}" =~ ^[0-9]+$ ]] && PORT="${ENV_PORT}"
fi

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

RUNNING_PID=""
if [[ -f "${PID_FILE}" ]]; then
  FILE_PID="$(tr -d '[:space:]' < "${PID_FILE}" 2>/dev/null || true)"
  if is_teleflix_pid "${FILE_PID}"; then
    RUNNING_PID="${FILE_PID}"
  fi
fi

if [[ -z "${RUNNING_PID}" ]]; then
  for proc_dir in /proc/[0-9]*; do
    pid_cand="${proc_dir##*/}"
    if is_teleflix_pid "${pid_cand}"; then
      RUNNING_PID="${pid_cand}"
      break
    fi
  done
fi

detect_wifi_ip() {
  local ip=""
  if command -v ip >/dev/null 2>&1; then
    ip="$(ip -4 -o addr show dev wlan0 scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -n 1 || true)"
    if [[ -z "${ip}" ]]; then
      ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") {print $(i+1); exit}}' || true)"
    fi
  fi
  if [[ -z "${ip}" || "${ip}" == "127."* ]] && command -v python3 >/dev/null 2>&1; then
    ip="$(python3 -c '
import socket
try:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("10.255.255.255", 1))
        addr = s.getsockname()[0]
        if addr and not addr.startswith("127."):
            print(addr)
except Exception:
    pass
' 2>/dev/null || true)"
  fi
  printf '%s\n' "${ip}"
}

LAN_IP="$(detect_wifi_ip || true)"
FFMPEG_PATH="$(command -v ffmpeg 2>/dev/null || true)"
FFPROBE_PATH="$(command -v ffprobe 2>/dev/null || true)"

HEALTH_JSON=""
if [[ -n "${RUNNING_PID}" ]] && command -v python3 >/dev/null 2>&1; then
  HEALTH_JSON="$(python3 -c "
import urllib.request
try:
    with urllib.request.urlopen('http://127.0.0.1:${PORT}/api/health', timeout=1.5) as r:
        print(r.read().decode('utf-8', errors='replace'))
except Exception:
    pass
" 2>/dev/null || true)"
fi

echo "=========================================="
echo "  TeleFlix Server Status"
echo "=========================================="
if [[ -n "${RUNNING_PID}" ]]; then
  echo "  Status:           RUNNING"
  echo "  PID:              ${RUNNING_PID}"
  [[ -n "${HEALTH_JSON}" ]] && echo "  Health:           ${HEALTH_JSON}"
else
  echo "  Status:           STOPPED"
  echo "  PID:              -"
fi
echo "  Listening Port:   ${PORT}"
echo "  Local IP:         ${LAN_IP:-Unavailable (connect to Wi-Fi)}"
echo "  Local URL:        http://127.0.0.1:${PORT}"
if [[ -n "${LAN_IP}" ]]; then
  echo "  Network URL:      http://${LAN_IP}:${PORT}"
else
  echo "  Network URL:      -"
fi
echo "  FFmpeg:           ${FFMPEG_PATH:-NOT FOUND}"
echo "  FFprobe:          ${FFPROBE_PATH:-NOT FOUND}"
if [[ -f "${DB_FILE}" ]]; then
  DB_SIZE="$(du -h "${DB_FILE}" 2>/dev/null | awk '{print $1}' || echo '?')"
  echo "  Database:         ${DB_FILE} (present, ${DB_SIZE})"
else
  echo "  Database:         ${DB_FILE} (not created yet)"
fi
echo "  Session Dir:      ${SESSION_DIR}"
if [[ -f "${SESSION_FILE}" ]]; then
  echo "  Telegram Session: Present ($(basename "${SESSION_FILE}"))"
else
  echo "  Telegram Session: Not signed in yet"
fi
if [[ -f "${CREDS_FILE}" ]]; then
  echo "  Saved API Creds:  Present (credentials.json)"
else
  echo "  Saved API Creds:  Not saved yet"
fi
echo "=========================================="
