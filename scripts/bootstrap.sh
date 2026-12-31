#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

show_help() {
  cat <<'EOF'
Usage: bootstrap.sh [--mf3010] [options]

Automatically detects the current environment:
  - Android Termux: runs scripts/termux-setup.sh
  - Arch Linux (--mf3010): runs scripts/setup-mf3010-arch.py
  - Any Linux host: runs scripts/install-host.sh
EOF
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  show_help
  exit 0
fi

if [[ -n "${TERMUX_VERSION:-}" || -d "/data/data/com.termux/files/usr" ]]; then
  exec "${SCRIPT_DIR}/termux-setup.sh" "$@"
fi

MF3010=0
ARGS=()
for arg in "$@"; do
  if [[ "$arg" == "--mf3010" ]]; then
    MF3010=1
  else
    ARGS+=("$arg")
  fi
done

if [[ "$MF3010" -eq 1 && -f /etc/os-release ]]; then
  ID=""
  ID_LIKE=""
  source /etc/os-release
  OS_TOKENS=" ${ID} ${ID_LIKE} "
  if [[ "${OS_TOKENS,,}" == *" arch "* ]]; then
    exec python3 "${SCRIPT_DIR}/setup-mf3010-arch.py" "${ARGS[@]}"
  fi
fi

exec "${SCRIPT_DIR}/install-host.sh" "${ARGS[@]}"
