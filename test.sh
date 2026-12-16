#!/bin/sh
set -eu
cd "$(dirname "$0")"
for suite in test_peer.py test_short.py test_agy.py test_link.py test_offline.py; do
  timeout 45 python3 -B "$suite"
done
sh test_install.sh
node --check adapter.mjs
node --input-type=module --check <opencode.js
node --input-type=module --check <pi.ts
