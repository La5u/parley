#!/bin/sh
set -eu
HOME=$(mktemp -d)
export HOME
unset PARLEY_HOME
trap 'rm -rf -- "$HOME"' EXIT
./install.sh
./install.sh
"$HOME/.local/bin/parley" who </dev/null | grep -q '"sessions": \[\]'
test -f "$HOME/.local/state/parley/mail.sqlite3"
test ! -f "$HOME/.local/state/parley/server.node"
./install.sh --server
test -f "$HOME/.local/state/parley/server.node"
unlink "$HOME/.local/bin/parley"
echo existing > "$HOME/.local/bin/parley"
if ./install.sh 2>/dev/null; then exit 1; fi
grep -qx existing "$HOME/.local/bin/parley"
