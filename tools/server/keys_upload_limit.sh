#!/usr/bin/env bash
# MSH-KEYS-CHAT: let keys.mnsh.net take B.A.S.H. installers (up to 128 MB per upload). 2026-12-24 (v2: every limit in the block).
# The key server still checks each path's own size (64 KB, 8 MB, 96 MB) before it reads anything.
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
print("---- keys.mnsh.net block BEFORE ----"); print(block.strip())
def up(mm):
    v = mm.group(1); n = re.match(r'(\d+)\s*([KMG]?B?)', v.upper())
    size = int(n.group(1)) * {'':1,'B':1,'KB':1<<10,'K':1<<10,'MB':1<<20,'M':1<<20,'GB':1<<30,'G':1<<30}.get(n.group(2), 1) if n else 0
    return mm.group(0) if size >= 128 << 20 else 'max_size 128MB'
if re.search(r'max_size\s+\S+', block):
    nb = re.sub(r'max_size\s+(\S+)', up, block)
else:
    nb = '\n\trequest_body {\n\t\tmax_size 128MB\n\t}' + block
s = s[:i] + nb + s[j-1:]
open(p, 'w').write(s)
print("---- AFTER ----"); print(nb.strip())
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
