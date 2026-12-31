#!/usr/bin/env bash
# Install GrimLang's standard bindings and command-line launcher.
set -euo pipefail

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)"
PREFIX="${PREFIX:-/usr}"
UNINSTALL=0

usage() {
    cat <<'USAGE'
Usage: ./install.sh [--prefix DIR] [--uninstall]

Installs:
  bindings/*.grm  ->  DIR/include/grim/
  grimc symlink   ->  DIR/bin/grimc

DIR defaults to /usr. The script uses sudo only when the destination is not
writable by the current user.

Examples:
  ./install.sh
  ./install.sh --prefix "$HOME/.local"
  ./install.sh --uninstall
USAGE
}

while [ "$#" -gt 0 ]; do
    case "$1" in
        --prefix)
            if [ "$#" -lt 2 ]; then
                echo "install.sh: --prefix needs a directory" >&2
                exit 2
            fi
            PREFIX="$2"
            shift 2
            ;;
        --prefix=*)
            PREFIX="${1#--prefix=}"
            shift
            ;;
        --uninstall)
            UNINSTALL=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "install.sh: unknown argument '$1'" >&2
            usage >&2
            exit 2
            ;;
    esac
done

INCLUDE_DIR="$PREFIX/include/grim"
BIN_DIR="$PREFIX/bin"
LAUNCHER="$ROOT/grimc"

if [ ! -d "$ROOT/bindings" ]; then
    echo "install.sh: cannot find bindings directory at $ROOT/bindings" >&2
    exit 1
fi
if [ ! -f "$LAUNCHER" ]; then
    echo "install.sh: cannot find launcher at $LAUNCHER" >&2
    exit 1
fi

SUDO=()
if [ "$(id -u)" -ne 0 ]; then
    if [ -w "$PREFIX" ] || { [ ! -e "$PREFIX" ] && [ -w "$(dirname "$PREFIX")" ]; }; then
        SUDO=()
    elif command -v sudo >/dev/null 2>&1; then
        SUDO=(sudo)
    else
        echo "install.sh: $PREFIX is not writable; install sudo or run as root" >&2
        exit 1
    fi
fi

run() {
    if [ "${#SUDO[@]}" -gt 0 ]; then
        "${SUDO[@]}" "$@"
    else
        "$@"
    fi
}

if [ "$UNINSTALL" -eq 1 ]; then
    for src in "$ROOT"/bindings/*.grm; do
        [ -e "$src" ] || continue
        run rm -f "$INCLUDE_DIR/$(basename "$src")"
    done
    if [ -L "$BIN_DIR/grimc" ] && [ "$(readlink "$BIN_DIR/grimc")" = "$LAUNCHER" ]; then
        run rm -f "$BIN_DIR/grimc"
    fi
    echo "Removed GrimLang bindings and launcher from $PREFIX"
    echo "Note: directory remains; GRIM_INCLUDE_PATH may still need removing."
    exit 0
fi

run mkdir -p "$INCLUDE_DIR" "$BIN_DIR"

count=0
for src in "$ROOT"/bindings/*.grm; do
    [ -e "$src" ] || continue
    run install -m 0644 "$src" "$INCLUDE_DIR/$(basename "$src")"
    count=$((count + 1))
done

if [ -e "$BIN_DIR/grimc" ] && [ ! -L "$BIN_DIR/grimc" ]; then
    echo "install.sh: $BIN_DIR/grimc exists and is not a symlink; refusing to overwrite" >&2
    exit 1
fi

run ln -sfn "$LAUNCHER" "$BIN_DIR/grimc"
chmod 0755 "$LAUNCHER"

echo "Installed $count bindings to $INCLUDE_DIR"
echo "Linked $BIN_DIR/grimc -> $LAUNCHER"
