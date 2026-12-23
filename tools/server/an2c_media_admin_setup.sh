#!/usr/bin/env bash
# AN2C media admin setup (2026-12-21) - run as root on AN2C-MAIL-MEDIA, AFTER key server 1.0.24 is deployed.
# Lets ONLY the key server (66.23.228.236) run ONE program here: an2c-mediactl (look at, rename, rate, flag, move media).
# No password, no shell, nothing deleted.
set -euo pipefail
M=/srv/an2c-media
[ -d "$M" ] || { echo "STOP: no $M"; exit 1; }
id media >/dev/null 2>&1 || { echo "STOP: no media user"; exit 1; }
SRC="${1:?commit}"
T=$(mktemp); curl -4 -fsS --max-time 60 "https://raw.githubusercontent.com/AMES-I-Synix-Core-System/AMES-Releases/$SRC/tools/server/an2c_mediactl.py" -o "$T"
python3 -c "import ast,sys;ast.parse(open(sys.argv[1]).read())" "$T"
install -m 755 -o root -g root "$T" /usr/local/sbin/an2c-mediactl; rm -f "$T"
id mediaadm >/dev/null 2>&1 || useradd -r -m -d /var/lib/mediaadm -s /bin/sh -G media mediaadm
usermod -aG media mediaadm; passwd -l mediaadm >/dev/null
chmod -R g+rwX "$M"; find "$M" -type d -exec chmod g+s {} +
install -d -o media -g media -m 2770 "$M/_admin"
PUB=$(curl -4 -fsS --max-time 60 https://keys.mnsh.net/v1/media/pubkey)
case "$PUB" in ssh-ed25519\ *) ;; *) echo "STOP: key server is not 1.0.24 yet (run DEPLOY in AMES DEV first)"; exit 1;; esac
install -d -o mediaadm -g mediaadm -m 700 /var/lib/mediaadm/.ssh
KEEP=$(grep -E ' ames-media-drive-[A-Za-z0-9._-]+$' /var/lib/mediaadm/.ssh/authorized_keys 2>/dev/null || true)   # 2026-12-23: keep the M: drive keys
{ echo "restrict,from=\"66.23.228.236\",command=\"/usr/local/sbin/an2c-mediactl\" $PUB"; if [ -n "$KEEP" ]; then echo "$KEEP"; fi; } > /var/lib/mediaadm/.ssh/authorized_keys
chown mediaadm:mediaadm /var/lib/mediaadm/.ssh/authorized_keys; chmod 600 /var/lib/mediaadm/.ssh/authorized_keys
if sshd -T 2>/dev/null | grep -qi '^allowusers'; then echo "NOTE: sshd has AllowUsers - add mediaadm there"; fi
R=$(echo '{"op":"tree"}' | su -s /bin/sh mediaadm -c /usr/local/sbin/an2c-mediactl | head -c 2000)
case "$R" in *'"ok":true'*) echo "OK  media admin works here: $(echo "$R" | grep -o '"count":[0-9]*' | head -3 | tr '\n' ' ')";; *) echo "PROBLEM: $R";; esac
echo "DONE - open AMES DEV > Server Console > SYSTEMS > MEDIA."
