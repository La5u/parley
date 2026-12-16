#!/bin/sh
# Install only Parley itself. Client integrations are opt in.
set -eu
umask 077
cd "$(dirname "$0")"
base="$HOME/.local/share/parley"
bin="$HOME/.local/bin/parley"
state="${PARLEY_HOME:-$HOME/.local/state/parley}"
case "${1:-}" in
  ""|--server) ;;
  *) echo "usage: ./install.sh [--server]" >&2; exit 2 ;;
esac
if [ -e "$bin" ] || [ -L "$bin" ]; then
  [ "$(readlink "$bin" || true)" = "$base/peer.py" ] || {
    echo "$bin already exists. Refusing to replace another installation." >&2; exit 1;
  }
fi
if [ -e "$base" ] && [ ! -f "$base/.parley-install" ]; then
  echo "Unmanaged installation at $base" >&2; exit 1
fi
if [ -L "$base" ] || [ -L "$state" ]; then
  echo "Refusing a symlink as the installation or state directory" >&2; exit 1
fi
mkdir -p "$HOME/.local/bin" "$base" "$state"
[ "$(stat -c %u:%a "$state")" = "$(id -u):700" ] || {
  echo "Expected a private state directory (mode 700)" >&2; exit 1;
}
touch "$base/.parley-install"
for file in peer.py claude_peer.py bridge.py adapter.mjs pi.ts opencode.js; do
  install -m 700 "$file" "$base/$file"
done
if [ ! -L "$bin" ]; then ln -s "$base/peer.py" "$bin"; fi
if [ "${1:-}" = --server ]; then touch "$state/server.node"; fi
echo "Installed $bin"
