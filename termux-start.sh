#!/usr/bin/env bash
set -euo pipefail

# TeleFlix One-Click Termux Startup Script
# Starts app.main:app bound to 0.0.0.0 so devices on the same Wi-Fi can stream.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="${SCRIPT_DIR}"
TERMUX_PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
export PATH="${TERMUX_PREFIX}/bin:$PATH"

cd "${PROJECT_DIR}"

log_info()  { printf '[TeleFlix] %s\n' "$*"; }
log_warn()  { printf '[ WARN ] %s\n' "$*" >&2; }
log_error() { printf '[ERROR ] %s\n' "$*" >&2; }

# 1. Verify Termux environment
if [[ ! -d "/data/data/com.termux" && "${PREFIX:-}" != *"com.termux"* ]]; then
  log_error "This script is designed for Termux on Android."
  exit 1
fi

# 2. Verify required project files & virtual environment
if [[ ! -f "${PROJECT_DIR}/app/main.py" ]]; then
  log_error "Missing ${PROJECT_DIR}/app/main.py."
  exit 1
fi

VENV_DIR="${PROJECT_DIR}/.venv"
if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
  log_error "Python virtual environment not found at ${VENV_DIR}."
  log_error "Run ./termux-install.sh first."
  exit 1
fi

# 3. Activate Python virtual environment
# shellcheck source=/dev/null
source "${VENV_DIR}/bin/activate"
PYTHON_BIN="${VENV_DIR}/bin/python"

# Verify core Python packages
if ! "${PYTHON_BIN}" -c "import fastapi, uvicorn, telethon, pydantic_settings, httpx" >/dev/null 2>&1; then
  log_error "Required Python dependencies are missing in ${VENV_DIR}."
  log_error "Run ./termux-install.sh to repair the environment."
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  log_warn "ffmpeg/ffprobe not found. Direct playback works, but HLS MKV transcoding & frame previews require: pkg install ffmpeg"
fi

# 4. Read port from .env / Settings (always bind 0.0.0.0 for LAN access)
PORT="$("${PYTHON_BIN}" -c '
from app.config import Settings
try:
    print(Settings().port)
except Exception:
    print(8000)
' 2>/dev/null || echo 8000)"
HOST="0.0.0.0"

DATA_DIR="${PROJECT_DIR}/data"
PID_FILE="${DATA_DIR}/teleflix.pid"
LOG_FILE="${DATA_DIR}/server.log"

mkdir -p "${DATA_DIR}" "${DATA_DIR}/sessions" "${DATA_DIR}/cache/thumbs" "${DATA_DIR}/cache/hls"

# Helper: verify a PID belongs specifically to TeleFlix (uvicorn app.main:app)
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

find_running_teleflix_pid() {
  if [[ -f "${PID_FILE}" ]]; then
    local pid_from_file
    pid_from_file="$(tr -d '[:space:]' < "${PID_FILE}" 2>/dev/null || true)"
    if is_teleflix_pid "${pid_from_file}"; then
      printf '%s\n' "${pid_from_file}"
      return 0
    fi
    rm -f "${PID_FILE}"
  fi

  local proc_dir pid_cand
  for proc_dir in /proc/[0-9]*; do
    pid_cand="${proc_dir##*/}"
    if is_teleflix_pid "${pid_cand}"; then
      printf '%s\n' "${pid_cand}"
      return 0
    fi
  done
  return 1
}

# Helper: detect Android phone's Wi-Fi LAN IPv4 address
detect_wifi_ip() {
  local ip=""

  # 1. Standard Android Wi-Fi interface (wlan0)
  if command -v ip >/dev/null 2>&1; then
    ip="$(ip -4 -o addr show dev wlan0 scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1 | head -n 1 || true)"
    if [[ -n "${ip}" ]]; then
      printf '%s\n' "${ip}"
      return 0
    fi
    # Fallback: default route interface (handles hotspot / Wi-Fi Direct / usb0 / wlan1)
    ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") {print $(i+1); exit}}' || true)"
    if [[ -n "${ip}" && "${ip}" != "127."* ]]; then
      printf '%s\n' "${ip}"
      return 0
    fi
  fi

  # 2. Termux:API Wi-Fi info (if installed)
  if command -v termux-wifi-connectioninfo >/dev/null 2>&1; then
    ip="$(termux-wifi-connectioninfo 2>/dev/null | "${PYTHON_BIN}" -c '
import json, sys
try:
    d = json.load(sys.stdin)
    ip = d.get("ip") or ""
    if ip and ip != "0.0.0.0":
        print(ip)
except Exception:
    pass
' 2>/dev/null || true)"
    if [[ -n "${ip}" ]]; then
      printf '%s\n' "${ip}"
      return 0
    fi
  fi

  # 3. Python UDP socket fallback
  "${PYTHON_BIN}" -c '
import socket
try:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("10.255.255.255", 1))
        ip = s.getsockname()[0]
        if ip and not ip.startswith("127."):
            print(ip)
except Exception:
    pass
' 2>/dev/null || true
}

# 5. Prevent accidental duplicate server instances
EXISTING_PID="$(find_running_teleflix_pid || true)"
if [[ -n "${EXISTING_PID}" ]]; then
  printf '%s\n' "${EXISTING_PID}" > "${PID_FILE}"
  LAN_IP="$(detect_wifi_ip || true)"
  echo ""
  log_info "TeleFlix is already running (PID ${EXISTING_PID})."
  echo "  Local URL:   http://127.0.0.1:${PORT}"
  if [[ -n "${LAN_IP}" ]]; then
    echo "  Network URL: http://${LAN_IP}:${PORT}"
  else
    echo "  Network URL: (connect to Wi-Fi and run ./termux-status.sh)"
  fi
  echo "  Logs:        ${LOG_FILE}"
  exit 0
fi

# 6. Verify that the required port is available
if ! "${PYTHON_BIN}" -c "
import socket, sys
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
try:
    s.bind(('0.0.0.0', int(sys.argv[1])))
except OSError:
    sys.exit(1)
finally:
    s.close()
" "${PORT}"; then
  log_error "Port ${PORT} is already in use by another process."
  if command -v lsof >/dev/null 2>&1; then
    lsof -i ":${PORT}" 2>/dev/null || true
  fi
  log_error "Free port ${PORT} or change PORT in ${PROJECT_DIR}/.env."
  exit 1
fi

# Safe cleanup of stale HLS segment cache from any previous ungraceful exit
rm -rf "${DATA_DIR}/cache/hls/"* 2>/dev/null || true

# 7. Acquire Termux wake lock so Android doesn't sleep/throttle streaming
if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock || log_warn "Could not acquire termux-wake-lock."
fi

# 8. Start FastAPI (app.main:app) bound to 0.0.0.0
log_info "Starting TeleFlix server (app.main:app) on ${HOST}:${PORT}..."
nohup "${PYTHON_BIN}" -m uvicorn app.main:app \
  --host "${HOST}" \
  --port "${PORT}" \
  --log-level info \
  >"${LOG_FILE}" 2>&1 < /dev/null &
SERVER_PID=$!
printf '%s\n' "${SERVER_PID}" > "${PID_FILE}"

# 9. Wait for health check and verify process stayed alive
READY=0
for _ in $(seq 1 30); do
  if ! kill -0 "${SERVER_PID}" 2>/dev/null; then
    break
  fi
  if "${PYTHON_BIN}" -c "
import urllib.request, sys
try:
    with urllib.request.urlopen('http://127.0.0.1:${PORT}/api/health', timeout=1) as r:
        sys.exit(0 if r.status == 200 else 1)
except Exception:
    sys.exit(1)
" 2>/dev/null; then
    READY=1
    break
  fi
  sleep 0.5
done

if [[ "${READY}" -ne 1 ]]; then
  log_error "TeleFlix server failed to become ready on port ${PORT}."
  if [[ -f "${LOG_FILE}" ]]; then
    echo "--- Recent server.log ---" >&2
    tail -n 25 "${LOG_FILE}" >&2 || true
    echo "-------------------------" >&2
  fi
  if ! kill -0 "${SERVER_PID}" 2>/dev/null; then
    rm -f "${PID_FILE}"
    command -v termux-wake-unlock >/dev/null 2>&1 && termux-wake-unlock || true
  fi
  exit 1
fi

LAN_IP="$(detect_wifi_ip || true)"

echo ""
echo "=========================================="
echo "  TeleFlix is Running!"
echo "=========================================="
echo "  PID:          ${SERVER_PID}"
echo "  Local URL:    http://127.0.0.1:${PORT}"
if [[ -n "${LAN_IP}" ]]; then
  echo "  Wi-Fi URL:    http://${LAN_IP}:${PORT}"
else
  echo "  Wi-Fi URL:    (No Wi-Fi IP detected — enable Wi-Fi on phone)"
fi
echo "  Database:     ${DATA_DIR}/hub.db"
echo "  Sessions:     ${DATA_DIR}/sessions"
echo "  Logs:         ${LOG_FILE}"
echo "=========================================="
echo ""
echo "Recent startup logs:"
tail -n 10 "${LOG_FILE}" || true
echo ""
echo "Open the Wi-Fi URL from any browser/TV/phone on the same Wi-Fi network."
echo "Run ./termux-stop.sh to stop the server cleanly."
