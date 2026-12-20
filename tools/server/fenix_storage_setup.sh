#!/usr/bin/env bash
# FENIX-STORAGE rebuild (2026-12-20) - Midnight Sun Holdings.
# Run once as root on a fresh Ubuntu. Sets up:
#   S:           /home/fenix/storage   Protected Drive - Owner Access only (user fenix, the owner's own key; A3 can't see it)
#   Mimir Vault  /srv/mimir            company drive - open to A3 (Claude) and the owner
#   Records      /srv/records          add-only signed records (400 MB set aside), only the owner (root) can ever remove them
#   A3           AI Assisted Access helper at https://162-35-44-33.sslip.io/a3/  (switch: a3 on / a3 off)
# Armor: everything lives on disk, starts itself after every reboot, and checks itself.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }
SERVER="FENIX-STORAGE"
DOMAIN="162-35-44-33.sslip.io"
KEYSHA="8c31944ad7d5583b12a5f99236e05d445846b320cc43af6dd3df19b40855670c"
SRC="https://raw.githubusercontent.com/AMES-I-Synix-Core-System/AMES-Releases/main/tools/server"
say(){ printf '\n== %s\n' "$*"; }

say "1/8 Updates and tools"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q python3 ufw fail2ban unattended-upgrades e2fsprogs curl gpg >/dev/null
if ! apt-get install -y -q caddy >/dev/null 2>&1; then
  echo "   caddy not in Ubuntu's list - adding Caddy's own"
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -q && apt-get install -y -q caddy >/dev/null
fi
hostnamectl set-hostname fenix-storage || true

say "2/8 Owner account (fenix) - your key, no sudo"
id fenix >/dev/null 2>&1 || useradd -m -s /bin/bash fenix
install -d -m 700 -o fenix -g fenix /home/fenix/.ssh
if [ -s /root/.ssh/authorized_keys ]; then
  cp /root/.ssh/authorized_keys /home/fenix/.ssh/authorized_keys
  chown fenix:fenix /home/fenix/.ssh/authorized_keys; chmod 600 /home/fenix/.ssh/authorized_keys
  echo "   your key copied to fenix"
else
  echo "   NOTE: no key found in /root/.ssh/authorized_keys - add yours later for the S: drive"
fi

say "3/8 Drives"
install -d -m 700 -o fenix -g fenix /home/fenix/storage                  # S: Protected Drive, Owner Access only
id a3 >/dev/null 2>&1 || useradd -r -s /usr/sbin/nologin -d /nonexistent a3
groupadd -f mimir; usermod -aG mimir a3; usermod -aG mimir fenix
install -d -m 2775 -o a3 -g mimir /srv/mimir                            # Mimir Vault, company drive
for d in "01 NOTES" "02 CARRY-OVERS" "03 PLANS" "04 BUILDS" "05 BUILD LOGS" "_to_delete"; do
  install -d -m 2775 -o a3 -g mimir "/srv/mimir/$d"
done
install -d -m 755 -o root -g root /srv/records                         # records: only root can remove files

say "4/8 A3 helper"
install -d -m 755 /opt/a3 /etc/a3
curl -fsSL "$SRC/a3.py" -o /opt/a3/a3.py
cat > /etc/a3/config.json <<EOF
{"key_sha256": "$KEYSHA", "server": "$SERVER",
 "roots": {"mimir": "/srv/mimir"}, "records": "/srv/records", "records_cap": 419430400}
EOF
chmod 644 /etc/a3/config.json
touch /etc/a3/enabled
cat > /usr/local/sbin/a3-records-ready <<'EOF'
#!/bin/sh
# makes this month's and next month's record files, add-only (chattr +a), owned by a3
for m in "$(date +%Y-%m)" "$(date -d '+1 month' +%Y-%m)"; do
  f="/srv/records/audit_$m.log"
  [ -e "$f" ] || { touch "$f"; chown a3:a3 "$f"; chmod 640 "$f"; }
  chattr +a "$f" 2>/dev/null || true
done
EOF
chmod 755 /usr/local/sbin/a3-records-ready
cat > /usr/local/sbin/a3 <<'EOF'
#!/bin/sh
# a3 on | a3 off | a3 status   (owner switch; later also in the AMES Server Console)
case "$1" in
  on)  touch /etc/a3/enabled;  echo "A3 is ON";;
  off) rm -f /etc/a3/enabled;  echo "A3 is OFF";;
  *)   [ -e /etc/a3/enabled ] && echo "A3 is ON" || echo "A3 is OFF";;
esac
EOF
chmod 755 /usr/local/sbin/a3
cat > /etc/systemd/system/a3.service <<'EOF'
[Unit]
Description=A3 - AI Assisted Access helper (MSH)
After=network-online.target
Wants=network-online.target
[Service]
ExecStartPre=+/usr/local/sbin/a3-records-ready
ExecStart=/usr/bin/python3 /opt/a3/a3.py
User=a3
Group=a3
Restart=always
RestartSec=5
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/srv/mimir /srv/records
ProtectHome=true
PrivateTmp=true
[Install]
WantedBy=multi-user.target
EOF
cat > /etc/systemd/system/a3-records.service <<'EOF'
[Unit]
Description=Make the record files for this and next month (add-only)
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/a3-records-ready
EOF
cat > /etc/systemd/system/a3-records.timer <<'EOF'
[Unit]
Description=Daily record file check
[Timer]
OnCalendar=daily
Persistent=true
[Install]
WantedBy=timers.target
EOF

say "5/8 Web front door (HTTPS)"
cat > /etc/caddy/Caddyfile <<EOF
$DOMAIN {
  handle /a3/* {
    reverse_proxy 127.0.0.1:8793
  }
  respond 404
}
EOF

say "6/8 Firewall and guard"
ufw allow OpenSSH >/dev/null; ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
ufw --force enable >/dev/null
systemctl enable --now fail2ban >/dev/null 2>&1 || true
dpkg-reconfigure -f noninteractive unattended-upgrades >/dev/null 2>&1 || true

say "7/8 Start everything (and on every reboot)"
/usr/local/sbin/a3-records-ready
systemctl daemon-reload
systemctl enable --now a3.service a3-records.timer >/dev/null 2>&1
systemctl enable caddy >/dev/null 2>&1; systemctl restart caddy

say "8/8 First records + self-check"
python3 - <<'PY'
import sys; sys.argv = ["a3"]
sys.path.insert(0, "/opt/a3")
import importlib.util
spec = importlib.util.spec_from_file_location("a3", "/opt/a3/a3.py"); a3 = importlib.util.module_from_spec(spec); spec.loader.exec_module(a3)
a3.record("OWNER", "SERVER RESET", "FENIX-STORAGE (vps3829676)",
  "why: after the 3-slice upgrade + reboot the old S: lock lost its authenticator setup and refused the key file passcode; "
  "before: S: copied to D:\\SDRIVE HOLD (16,026 files, 4.55 GB, checked), flash drive, keys on OneDrive, InterServer remote backup 2026-12-20 14:23; "
  "rebuilt clean: S: Protected Drive + Mimir Vault + A3 + add-only records")
a3.record("OWNER", "SERVER BOUGHT", "MSH VAULT (vps3950634, Dallas, 1 TB)", "backup server for all MSH servers")
PY
chown a3:a3 /srv/records/audit_*.log 2>/dev/null || true
sleep 3
ok(){ printf '   %-34s %s\n' "$1" "$2"; }
systemctl is-active --quiet a3    && ok "A3 helper" "OK" || ok "A3 helper" "NOT RUNNING"
systemctl is-active --quiet caddy && ok "HTTPS front door" "OK" || ok "HTTPS front door" "NOT RUNNING"
curl -s -o /dev/null -w '%{http_code}' -H 'X-A3-Key: wrong' http://127.0.0.1:8793/a3/health | grep -q 403 && ok "A3 refuses a wrong key" "OK" || ok "A3 refuses a wrong key" "CHECK"
lsattr /srv/records/audit_$(date +%Y-%m).log 2>/dev/null | grep -q -- '-a-' && ok "Records add-only" "OK" || ok "Records add-only" "CHECK"
[ -d /home/fenix/storage ] && ok "S: Protected Drive" "OK (owner only)"
[ -d /srv/mimir ] && ok "Mimir Vault" "OK"
ok "A3 switch" "$(/usr/local/sbin/a3 status)"
echo
echo "DONE - FENIX-STORAGE rebuilt. Tell Claude 'done'."
