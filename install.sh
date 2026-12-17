#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${TELEFLIX_REPO_URL:-https://github.com/iHacker777/TeleFlix.git}"
DEFAULT_INSTALL_DIR="${TELEFLIX_DIR:-$HOME/TeleFlix}"

echo "========================================"
echo "  TeleFlix One-Click Installer (macOS)"
echo "========================================"

# Ensure Homebrew paths are visible on Apple Silicon & Intel Macs
export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:$PATH"

# 1. Determine whether we are running inside an existing TeleFlix checkout or via curl
if [[ -f "./pyproject.toml" && -d "./app" && -d "./macos" ]]; then
  PROJECT_DIR="$(pwd)"
  echo "[1/6] Using existing repository: ${PROJECT_DIR}"
else
  if ! command -v git >/dev/null 2>&1; then
    echo "Git is required. Installing Xcode Command Line Tools..."
    xcode-select --install || true
    echo "Please complete the Xcode Command Line Tools prompt and re-run this installer."
    exit 1
  fi
  PROJECT_DIR="${DEFAULT_INSTALL_DIR}"
  if [[ -d "${PROJECT_DIR}/.git" ]]; then
    echo "[1/6] Updating existing TeleFlix checkout in ${PROJECT_DIR}..."
    git -C "${PROJECT_DIR}" pull --ff-only || true
  else
    echo "[1/6] Cloning TeleFlix into ${PROJECT_DIR}..."
    git clone "${REPO_URL}" "${PROJECT_DIR}"
  fi
  cd "${PROJECT_DIR}"
fi

# 2. Check Xcode Command Line Tools (for swiftc) on macOS
if [[ "$(uname -s)" == "Darwin" ]]; then
  if ! command -v swiftc >/dev/null 2>&1; then
    echo "Swift compiler (swiftc) not found. Launching Xcode Command Line Tools installer..."
    xcode-select --install || true
    echo "Please finish installing Xcode Command Line Tools, then re-run this script."
    exit 1
  fi
fi

# 3. Check/Install Homebrew on macOS
if [[ "$(uname -s)" == "Darwin" ]] && ! command -v brew >/dev/null 2>&1; then
  echo "[2/6] Installing Homebrew..."
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
else
  echo "[2/6] Homebrew ready."
fi

# 4. Find or install Python 3.12+
find_python() {
  for cand in python3.13 python3.12 python3; do
    if command -v "${cand}" >/dev/null 2>&1; then
      if "${cand}" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
        command -v "${cand}"
        return 0
      fi
    fi
  done
  return 1
}

PYTHON_BIN="$(find_python || true)"
if [[ -z "${PYTHON_BIN}" ]]; then
  echo "[3/6] Installing Python 3.13 via Homebrew..."
  brew install python@3.13
  PYTHON_BIN="$(find_python)"
fi
echo "[3/6] Using Python: $(${PYTHON_BIN} --version) (${PYTHON_BIN})"

# 5. Check/Install FFmpeg
if ! command -v ffmpeg >/dev/null 2>&1 && [[ ! -x "/opt/homebrew/opt/ffmpeg/bin/ffmpeg" ]]; then
  echo "[4/6] Installing FFmpeg via Homebrew..."
  brew install ffmpeg
else
  echo "[4/6] FFmpeg ready."
fi

# 6. Create virtualenv, install dependencies, and prepare .env
echo "[5/6] Setting up Python virtual environment and dependencies..."
if [[ ! -d "${PROJECT_DIR}/.venv" ]]; then
  "${PYTHON_BIN}" -m venv "${PROJECT_DIR}/.venv"
fi
"${PROJECT_DIR}/.venv/bin/pip" install --upgrade pip >/dev/null
"${PROJECT_DIR}/.venv/bin/pip" install -e "${PROJECT_DIR}"
# Best-effort C-accelerated Telegram decryption for faster streaming
"${PROJECT_DIR}/.venv/bin/pip" install cryptg >/dev/null 2>&1 || true

if [[ ! -f "${PROJECT_DIR}/.env" && -f "${PROJECT_DIR}/.env.example" ]]; then
  cp "${PROJECT_DIR}/.env.example" "${PROJECT_DIR}/.env"
  chmod 600 "${PROJECT_DIR}/.env"
  echo "Created .env from .env.example (optional: add TMDB_API_KEY in .env or in Settings)."
fi

# 7. Build TeleFlix.app, install to /Applications, and start immediately
if [[ "$(uname -s)" == "Darwin" ]]; then
  echo "[6/7] Building TeleFlix.app and installing into /Applications..."
  chmod +x "${PROJECT_DIR}/macos/build_app.sh"
  "${PROJECT_DIR}/macos/build_app.sh"
  rm -rf "/Applications/TeleFlix.app"
  cp -R "${PROJECT_DIR}/TeleFlix.app" "/Applications/TeleFlix.app"

  echo "[7/7] Launching TeleFlix (starts http://127.0.0.1:8000 automatically)..."
  if [[ "${1:-}" == "--web" ]]; then
    mkdir -p "${PROJECT_DIR}/data"
    nohup "${PROJECT_DIR}/.venv/bin/uvicorn" app.main:app --host 0.0.0.0 --port 8000 >"${PROJECT_DIR}/data/server.log" 2>&1 &
    sleep 2
    open "http://127.0.0.1:8000"
  else
    open "/Applications/TeleFlix.app"
  fi

  echo ""
  echo "✅ TeleFlix is installed and running!"
  echo "   • Web UI: http://127.0.0.1:8000"
  echo "   • App:    /Applications/TeleFlix.app"
  echo "   • Repo:   ${PROJECT_DIR}"
else
  echo "[6/6] Starting TeleFlix server on http://0.0.0.0:8000..."
  mkdir -p "${PROJECT_DIR}/data"
  nohup "${PROJECT_DIR}/.venv/bin/uvicorn" app.main:app --host 0.0.0.0 --port 8000 >"${PROJECT_DIR}/data/server.log" 2>&1 &
  echo "✅ TeleFlix is running at http://127.0.0.1:8000 (logs: ${PROJECT_DIR}/data/server.log)"
fi
