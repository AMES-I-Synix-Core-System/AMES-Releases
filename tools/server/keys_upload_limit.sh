#!/usr/bin/env bash
# MSH-KEYS-CHAT: let keys.mnsh.net take B.A.S.H. installers (up to 128 MB per upload). 2026-12-24.
# Only the keys.mnsh.net block in /etc/caddy/Caddyfile changes. Backup first; if the check fails the old file goes back.
set -euo pipefail
C=/etc/caddy/Caddyfile
cp "$C" "$C.before-uploadlimit-$(date +%Y%m%d%H%M%S)"
python3 - "$C" <<'PY'
import re, sys
p = sys.argv[1]; s = open(p).read()
m = re.search(r'(^|\n)([^\n{]*keys\.mnsh\.net[^\n{]*)\{', s)
if not m:
    print("STOP: no keys.mnsh.net block in the Caddyfile"); sys.exit(2)
i = m.end(); depth = 1; j = i
while j < len(s) and depth:
    if s[j] == '{': depth += 1
    elif s[j] == '}': depth -= 1
    j += 1
block = s[i:j-1]
if re.search(r'max_size\s+\S+', block):
    nb = re.sub(r'max_size\s+\S+', 'max_size 128MB', block, count=1)
else:
    nb = '\n\trequest_body {\n\t\tmax_size 128MB\n\t}' + block
s = s[:i] + nb + s[j-1:]
open(p, 'w').write(s)
print("keys.mnsh.net block now allows 128 MB uploads")
PY
if caddy validate --config "$C" >/dev/null 2>&1; then
  systemctl reload caddy; sleep 2
  echo "OK  Caddy reloaded"
else
  echo "STOP: Caddy check failed - putting the old file back"
  cp "$(ls -t $C.before-uploadlimit-* | head -1)" "$C"; exit 1
fi
H=$(curl -4 -s -m 10 https://keys.mnsh.net/health || true)
case "$H" in *ames-keys*) echo "OK  key server answers: $H";; *) echo "PROBLEM  key server: $H";; esac
