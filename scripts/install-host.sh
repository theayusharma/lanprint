#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="$SCRIPT_DIR/share-linux.py"

if [ "$(uname -s)" != "Linux" ]; then
    echo "Error: install-host.sh requires Linux." >&2
    exit 1
fi

DISTRO_ID=""
DISTRO_LIKE=""
DISTRO_NAME="Linux"
if [ -r /etc/os-release ]; then
    DISTRO_ID="$(grep -E '^ID=' /etc/os-release | head -n1 | cut -d= -f2- | tr -d "\"'" || true)"
    DISTRO_LIKE="$(grep -E '^ID_LIKE=' /etc/os-release | head -n1 | cut -d= -f2- | tr -d "\"'" || true)"
    DISTRO_NAME="$(grep -E '^PRETTY_NAME=' /etc/os-release | head -n1 | cut -d= -f2- | tr -d "\"'" || true)"
    if [ -z "$DISTRO_NAME" ]; then
        DISTRO_NAME="Linux"
    fi
fi

echo "Detected OS: $DISTRO_NAME"

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is not installed." >&2
    case " $DISTRO_ID $DISTRO_LIKE " in
        *" arch "*|*" manjaro "*|*" endeavouros "*|*" cachyos "*)
            echo "Install with: sudo pacman -S python" >&2
            ;;
        *" debian "*|*" ubuntu "*|*" linuxmint "*|*" pop "*)
            echo "Install with: sudo apt update && sudo apt install -y python3" >&2
            ;;
        *" fedora "*|*" rhel "*|*" centos "*|*" rocky "*|*" almalinux "*)
            echo "Install with: sudo dnf install -y python3" >&2
            ;;
        *)
            echo "Install python3 using your distribution package manager." >&2
            ;;
    esac
    exit 1
fi

if [ ! -f "$TARGET" ]; then
    echo "Error: $TARGET not found." >&2
    exit 1
fi

exec python3 "$TARGET" "$@"
