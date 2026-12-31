#!/usr/bin/env bash
set -euo pipefail

URL=""
while [ "$#" -gt 0 ]; do
    case "$1" in
        --url)
            if [ "$#" -lt 2 ]; then
                echo "Error: --url requires a value" >&2
                exit 1
            fi
            URL="$2"
            shift 2
            ;;
        --url=*)
            URL="${1#--url=}"
            shift
            ;;
        -h|--help)
            echo "Usage: termux-setup.sh [--url ipp://host:631/printers/name]"
            exit 0
            ;;
        *)
            echo "Error: unknown argument: $1" >&2
            exit 1
            ;;
    esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
CLIENT_SRC="$REPO_ROOT/client/ipp_print.py"

if [ -n "${TERMUX_VERSION:-}" ] || [ "${PREFIX:-}" = "/data/data/com.termux/files/usr" ]; then
    echo "Detected Android Termux environment."
    if ! command -v python >/dev/null 2>&1 && ! command -v python3 >/dev/null 2>&1; then
        echo "Installing python via pkg..."
        pkg install -y python
    fi
else
    echo "Note: Termux environment not detected; installing into ${PREFIX:-$HOME/.local}/bin."
fi

PYTHON_BIN=""
if command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python3)"
elif command -v python >/dev/null 2>&1; then
    PYTHON_BIN="$(command -v python)"
else
    echo "Error: python3/python is required." >&2
    exit 1
fi

if [ ! -f "$CLIENT_SRC" ]; then
    echo "Error: client script not found at $CLIENT_SRC" >&2
    exit 1
fi

INSTALL_DIR="${PREFIX:-$HOME/.local}/bin"
INSTALL_PATH="$INSTALL_DIR/lanprint"
mkdir -p "$INSTALL_DIR"
cp "$CLIENT_SRC" "$INSTALL_PATH"
chmod +x "$INSTALL_PATH"
echo "Installed lanprint to $INSTALL_PATH"

if [ -n "$URL" ]; then
    case "$URL" in
        ipp://*|ipps://*|http://*|https://*)
            ;;
        *)
            echo "Error: --url must start with ipp://, ipps://, http://, or https://" >&2
            exit 1
            ;;
    esac
    CONFIG_DIR="$HOME/.config/lanprint"
    CONFIG_FILE="$CONFIG_DIR/config.json"
    mkdir -p "$CONFIG_DIR"
    "$PYTHON_BIN" -c 'import json, sys; print(json.dumps({"url": sys.argv[1]}, indent=2))' "$URL" > "$CONFIG_FILE"
    echo "Saved default printer URL to $CONFIG_FILE"
fi

if command -v termux-usb >/dev/null 2>&1; then
    echo "termux-usb is available."
else
    echo "termux-usb is not installed (optional; not needed for Wi-Fi LAN printing)."
fi

echo ""
echo "Guidance:"
echo "  - Termux can print to any LAN-shared CUPS host over Wi-Fi without root using lanprint."
echo "  - Direct USB OTG printing to Canon MF3010 requires a host running Linux/CUPS because Canon's proprietary UFR II driver does not run on non-root Android."
