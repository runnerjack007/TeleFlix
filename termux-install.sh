#!/usr/bin/env bash
set -euo pipefail

# TeleFlix Android Termux Installer
# Safely sets up Termux packages, Python venv, FFmpeg, directories, and shortcuts
# while preserving existing .env, SQLite database (data/hub.db), and Telegram sessions.

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="${SCRIPT_DIR}"
TERMUX_PREFIX="${PREFIX:-/data/data/com.termux/files/usr}"
export PATH="${TERMUX_PREFIX}/bin:$PATH"

log_info()  { printf '[TeleFlix] %s\n' "$*"; }
log_ok()    { printf '[  OK  ] %s\n' "$*"; }
log_warn()  { printf '[ WARN ] %s\n' "$*" >&2; }
log_error() { printf '[ERROR ] %s\n' "$*" >&2; }

echo "=========================================="
echo "  TeleFlix Installer for Android Termux"
echo "=========================================="
echo ""

# 1. Verify running inside Termux
if [[ ! -d "/data/data/com.termux" && "${PREFIX:-}" != *"com.termux"* ]]; then
  log_error "This script must be run inside Termux on Android."
  log_error "For macOS use ./install.sh; for Windows use ./install.ps1."
  exit 1
fi

if ! command -v pkg >/dev/null 2>&1; then
  log_error "Termux package manager (pkg) not found in PATH (${PATH})."
  exit 1
fi
log_ok "Termux environment detected (${TERMUX_PREFIX})"

# Warn if placed on Android shared storage (/sdcard), which breaks chmod, venv symlinks & SQLite WAL
case "${PROJECT_DIR}" in
  /sdcard/*|/storage/*|*/storage/shared/*)
    log_warn "Project is inside Android shared storage (${PROJECT_DIR})."
    log_warn "Shared storage does NOT support POSIX permissions, venv symlinks, or reliable SQLite WAL."
    log_warn "Please move TeleFlix into Termux home (e.g., ~/TeleFlix) before continuing."
    exit 1
    ;;
esac

# 2. Verify required project files exist
cd "${PROJECT_DIR}"
required_files=(
  "app/main.py"
  "app/config.py"
  "app/static/index.html"
  "requirements.txt"
  ".env.example"
)
for rel in "${required_files[@]}"; do
  if [[ ! -f "${PROJECT_DIR}/${rel}" ]]; then
    log_error "Missing required project file: ${PROJECT_DIR}/${rel}"
    exit 1
  fi
done
log_ok "Required TeleFlix project files verified in ${PROJECT_DIR}"

# 3. Check & install Termux packages without blindly reinstalling
is_pkg_installed() {
  local pkg_name="$1"
  dpkg -s "${pkg_name}" >/dev/null 2>&1
}

REQUIRED_PKGS=(python ffmpeg iproute2 lsof)
MISSING_PKGS=()
for pkg_name in "${REQUIRED_PKGS[@]}"; do
  if is_pkg_installed "${pkg_name}"; then
    log_ok "Termux package already installed: ${pkg_name}"
  else
    MISSING_PKGS+=("${pkg_name}")
  fi
done

if (( ${#MISSING_PKGS[@]} > 0 )) || ! is_pkg_installed "termux-api"; then
  log_info "Updating Termux package repositories..."
  pkg update -y
fi

if (( ${#MISSING_PKGS[@]} > 0 )); then
  log_info "Installing missing Termux packages: ${MISSING_PKGS[*]}"
  pkg install -y "${MISSING_PKGS[@]}"
fi

# Best-effort optional termux-api CLI (used for battery/Wi-Fi info & toast if Termux:API app is installed)
if ! is_pkg_installed "termux-api"; then
  log_info "Installing optional termux-api package..."
  pkg install -y termux-api || log_warn "Could not install termux-api (optional; continuing)."
fi

# 4. Verify Python 3.12+
PYTHON_BIN=""
for cand in python3 python3.13 python3.12 python; do
  if command -v "${cand}" >/dev/null 2>&1; then
    if "${cand}" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
      PYTHON_BIN="$(command -v "${cand}")"
      break
    fi
  fi
done

if [[ -z "${PYTHON_BIN}" ]]; then
  log_error "Python 3.12+ is required, but was not found."
  command -v python3 >/dev/null 2>&1 && python3 --version || true
  exit 1
fi
log_ok "Python ready: $(${PYTHON_BIN} --version) (${PYTHON_BIN})"

# 5. Verify FFmpeg & FFprobe
if ! command -v ffmpeg >/dev/null 2>&1 || ! command -v ffprobe >/dev/null 2>&1; then
  log_error "ffmpeg or ffprobe is still missing after package installation."
  exit 1
fi
log_ok "FFmpeg verified:  $(ffmpeg -version 2>/dev/null | head -n 1)"
log_ok "FFprobe verified: $(ffprobe -version 2>/dev/null | head -n 1)"

# Prebuilt Termux packages (and native Rust/maturin fallback) avoid rustup/build failures on ARM64
USE_SYSTEM_SITE_PACKAGES=0
if ! "${PYTHON_BIN}" -c "import cryptography" >/dev/null 2>&1; then
  if pkg show python-cryptography >/dev/null 2>&1; then
    log_info "Installing prebuilt Termux python-cryptography package..."
    if pkg install -y python-cryptography; then
      USE_SYSTEM_SITE_PACKAGES=1
    else
      log_warn "pkg python-cryptography install failed; pip will attempt source/wheel install."
    fi
  fi
else
  USE_SYSTEM_SITE_PACKAGES=1
fi

# Try prebuilt python-pydantic-core / python-pydantic from Termux User Repository (tur-repo)
has_prebuilt_pydantic() {
  "${PYTHON_BIN}" -c "
import pydantic, pydantic_core
ver = tuple(int(x) for x in pydantic.__version__.split('.')[:2])
raise SystemExit(0 if ver >= (2, 9) else 1)
" >/dev/null 2>&1
}

if ! has_prebuilt_pydantic; then
  if ! is_pkg_installed "tur-repo" && pkg show tur-repo >/dev/null 2>&1; then
    log_info "Enabling tur-repo for prebuilt Python packages (pydantic / pydantic-core)..."
    pkg install -y tur-repo && pkg update -y || true
  fi
  if pkg show python-pydantic-core >/dev/null 2>&1; then
    log_info "Installing prebuilt Termux python-pydantic-core and python-pydantic..."
    pkg install -y python-pydantic-core python-pydantic || true
  fi
fi

if has_prebuilt_pydantic; then
  USE_SYSTEM_SITE_PACKAGES=1
  log_ok "Prebuilt pydantic (>=2.9) and pydantic-core available in system Python."
else
  log_info "Installing native Termux Rust & build tools (needed to compile pydantic-core cleanly)..."
  pkg install -y rust clang binutils libffi openssl pkg-config || true
  if pkg show maturin >/dev/null 2>&1; then
    pkg install -y maturin || true
  fi
fi

# Ensure PyO3 / maturin / Cargo use Termux's native Android target instead of invoking rustup
if command -v rustc >/dev/null 2>&1; then
  RUST_HOST_TARGET="$(rustc -vV 2>/dev/null | awk '/^host:/{print $2; exit}' || true)"
  if [[ -n "${RUST_HOST_TARGET}" ]]; then
    export CARGO_BUILD_TARGET="${CARGO_BUILD_TARGET:-${RUST_HOST_TARGET}}"
  fi
fi
if [[ -z "${ANDROID_API_LEVEL:-}" ]] && command -v getprop >/dev/null 2>&1; then
  ANDROID_API_LEVEL="$(getprop ro.build.version.sdk 2>/dev/null | tr -dc '0-9' || true)"
  export ANDROID_API_LEVEL="${ANDROID_API_LEVEL:-24}"
fi

# 6. Create / verify Python virtual environment and install requirements
VENV_DIR="${PROJECT_DIR}/.venv"
if [[ ! -x "${VENV_DIR}/bin/python" ]]; then
  log_info "Creating virtual environment at ${VENV_DIR}..."
  if [[ "${USE_SYSTEM_SITE_PACKAGES}" -eq 1 ]]; then
    "${PYTHON_BIN}" -m venv --system-site-packages "${VENV_DIR}"
  else
    "${PYTHON_BIN}" -m venv "${VENV_DIR}"
  fi
else
  if [[ "${USE_SYSTEM_SITE_PACKAGES}" -eq 1 && -f "${VENV_DIR}/pyvenv.cfg" ]]; then
    sed -i 's/^include-system-site-packages = false/include-system-site-packages = true/' "${VENV_DIR}/pyvenv.cfg" 2>/dev/null || true
  fi
  log_ok "Using existing virtual environment: ${VENV_DIR}"
fi

VENV_PY="${VENV_DIR}/bin/python"
VENV_PIP="${VENV_DIR}/bin/pip"

# Helper to verify all core TeleFlix runtime imports
check_python_deps() {
  "${VENV_PY}" -c "
import fastapi, uvicorn, telethon, pydantic, pydantic_settings, dotenv, cryptography, httpx
" >/dev/null 2>&1
}

if check_python_deps; then
  log_ok "All required Python dependencies are already installed in .venv"
else
  log_info "Installing Python dependencies from requirements.txt..."
  "${VENV_PY}" -m pip install --upgrade pip >/dev/null 2>&1 || true

  # If pydantic-core wasn't prebuilt and maturin is installed via pkg, let pip use it with --no-build-isolation when needed
  PIP_OK=0
  if "${VENV_PIP}" install -r "${PROJECT_DIR}/requirements.txt"; then
    PIP_OK=1
  elif "${VENV_PY}" -c "import maturin" >/dev/null 2>&1 && "${VENV_PIP}" install --no-build-isolation -r "${PROJECT_DIR}/requirements.txt"; then
    PIP_OK=1
  fi

  if [[ "${PIP_OK}" -ne 1 ]]; then
    log_warn "Full requirements.txt install failed (often caused by uvloop/watchfiles in uvicorn[standard] on Android)."
    log_info "Retrying with pure-Python uvicorn and core dependencies..."

    # Install each requirement, substituting uvicorn[standard] -> uvicorn if needed
    while IFS= read -r req_line || [[ -n "${req_line}" ]]; do
      req_trimmed="${req_line%%#*}"
      req_trimmed="$(printf '%s' "${req_trimmed}" | xargs)"
      [[ -z "${req_trimmed}" ]] && continue
      if [[ "${req_trimmed}" == uvicorn\[standard\]* ]]; then
        req_trimmed="${req_trimmed/uvicorn\[standard\]/uvicorn}"
      fi
      if ! "${VENV_PIP}" install "${req_trimmed}"; then
        if "${VENV_PY}" -c "import maturin" >/dev/null 2>&1; then
          "${VENV_PIP}" install --no-build-isolation "${req_trimmed}"
        else
          exit 1
        fi
      fi
    done < "${PROJECT_DIR}/requirements.txt"
  fi

  if check_python_deps; then
    log_ok "Python dependencies installed and verified."
  else
    log_error "One or more required Python packages failed to import after installation."
    exit 1
  fi
fi

# Best-effort C-accelerated Telegram decryption (optional)
if ! "${VENV_PY}" -c "import cryptg" >/dev/null 2>&1; then
  log_info "Attempting optional cryptg install (faster MTProto decryption)..."
  "${VENV_PIP}" install cryptg >/dev/null 2>&1 && log_ok "cryptg installed." || log_info "cryptg skipped (optional; TeleFlix works normally without it)."
else
  log_ok "Optional cryptg already available."
fi

# 7. Create directories & preserve existing data, sessions, and .env
log_info "Preparing persistent data directories (preserving existing data and sessions)..."
mkdir -p \
  "${PROJECT_DIR}/data" \
  "${PROJECT_DIR}/data/sessions" \
  "${PROJECT_DIR}/data/cache" \
  "${PROJECT_DIR}/data/cache/thumbs" \
  "${PROJECT_DIR}/data/cache/hls"

chmod 700 "${PROJECT_DIR}/data/sessions" 2>/dev/null || true

if [[ -f "${PROJECT_DIR}/.env" ]]; then
  chmod 600 "${PROJECT_DIR}/.env" 2>/dev/null || true
  log_ok "Preserved existing .env configuration."
else
  cp "${PROJECT_DIR}/.env.example" "${PROJECT_DIR}/.env"
  chmod 600 "${PROJECT_DIR}/.env" 2>/dev/null || true
  log_ok "Created .env from .env.example (no credentials hardcoded)."
fi

if [[ -f "${PROJECT_DIR}/data/hub.db" ]]; then
  chmod 600 "${PROJECT_DIR}/data/hub.db" 2>/dev/null || true
  log_ok "Preserved existing SQLite database: ${PROJECT_DIR}/data/hub.db"
else
  log_info "No existing hub.db found yet (will be created on first launch)."
fi

if [[ -f "${PROJECT_DIR}/data/sessions/telegram_streamer.session" ]]; then
  chmod 600 "${PROJECT_DIR}/data/sessions/telegram_streamer.session" 2>/dev/null || true
  log_ok "Preserved existing Telegram session: ${PROJECT_DIR}/data/sessions/telegram_streamer.session"
else
  log_info "No existing Telegram session found yet (sign in via Web UI on first launch)."
fi

if [[ -f "${PROJECT_DIR}/data/sessions/credentials.json" ]]; then
  chmod 600 "${PROJECT_DIR}/data/sessions/credentials.json" 2>/dev/null || true
  log_ok "Preserved existing saved credentials file (permissions set to 600)."
fi

# Ensure Termux scripts are executable
for script in termux-install.sh termux-start.sh termux-stop.sh termux-restart.sh termux-status.sh; do
  if [[ -f "${PROJECT_DIR}/${script}" ]]; then
    chmod +x "${PROJECT_DIR}/${script}"
  fi
done

# 8. Configure Termux:Widget shortcuts (~/.shortcuts/)
CONFIG_HOME="${HOME}/.config/teleflix"
mkdir -p "${CONFIG_HOME}"
printf '%s\n' "${PROJECT_DIR}" > "${CONFIG_HOME}/project_dir"

SHORTCUTS_DIR="${HOME}/.shortcuts"
mkdir -p "${SHORTCUTS_DIR}"
if [[ -d "${PROJECT_DIR}/termux-shortcuts" ]]; then
  for sc in "TeleFlix Start" "TeleFlix Stop" "TeleFlix Status"; do
    if [[ -f "${PROJECT_DIR}/termux-shortcuts/${sc}" ]]; then
      cp "${PROJECT_DIR}/termux-shortcuts/${sc}" "${SHORTCUTS_DIR}/${sc}"
      chmod 700 "${SHORTCUTS_DIR}/${sc}"
    fi
  done
  log_ok "Installed Termux:Widget shortcuts in ${SHORTCUTS_DIR}/"
fi

echo ""
echo "=========================================="
echo "  TeleFlix Termux Installation Complete!"
echo "=========================================="
echo "  Project dir:  ${PROJECT_DIR}"
echo "  Python venv:  ${VENV_DIR}"
echo "  Database:     ${PROJECT_DIR}/data/hub.db"
echo "  Sessions:     ${PROJECT_DIR}/data/sessions"
echo "  Shortcuts:    ${SHORTCUTS_DIR}"
echo ""
echo "Next steps:"
echo "  1. Start server:   ./termux-start.sh"
echo "  2. Check status:   ./termux-status.sh"
echo "  3. Stop server:    ./termux-stop.sh"
echo "  4. Home widget:    Add Termux:Widget to your Android Home Screen"
echo "                     and tap 'TeleFlix Start'."
echo ""
