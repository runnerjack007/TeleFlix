#!/usr/bin/env bash
set -euo pipefail

# TeleFlix Safe Termux Restart Script

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

"${SCRIPT_DIR}/termux-stop.sh"
sleep 1
exec "${SCRIPT_DIR}/termux-start.sh"
