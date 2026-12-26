#!/bin/bash
# MSH build server fix 1 (2026-12-25): the builder user could not find npm. Installs Node 22 for everyone, then re-runs waiting jobs.
set -e
if ! sudo -u builder -H bash -lc 'command -v npm' >/dev/null 2>&1; then
  curl -4 --max-time 120 -fsSL https://deb.nodesource.com/setup_22.x | bash - >/dev/null
  apt-get install -y -qq nodejs >/dev/null
fi
sudo -u builder -H bash -lc 'echo "builder: node $(node -v) npm $(npm -v)"'
echo "FIX 1 DONE" | tee "/srv/mimir/05 BUILD LOGS/fix1_ok.txt"
