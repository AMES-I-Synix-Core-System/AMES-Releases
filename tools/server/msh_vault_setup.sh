#!/usr/bin/env bash
# MSH VAULT setup (2026-12-21) - Midnight Sun Holdings backup server (vps3950634, Dallas, 1 TB).
# Run once as root on a fresh Ubuntu. Sets up:
#   Backups   /srv/backups/<server>/repo   encrypted, only changes after the first copy (restic); keep 3 daily + 6 weekly
#             /srv/backups/<server>/protected   golden copies - never removed by the clean-up, only by a person
#   Pull key  MSH VAULT pulls from the servers; the servers can't reach into it (a hacked server can't wipe its backups)
#   Records   /srv/records  add-only, 400 MB set aside, only the owner (root) can ever remove them
#   A3        AI Assisted Access helper at https://<this-ip>.sslip.io/a3/  (switch: a3 on / a3 off)
# Armor: everything lives on disk, starts itself after every reboot, and checks itself.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }
SERVER="MSH VAULT"
KEYSHA="77b97ec808ed374ccf7500c1ce58ade81aaa026d2662da39b26dbfad7f42949f"
SRC="https://raw.githubusercontent.com/AMES-I-Synix-Core-System/AMES-Releases/main/tools/server"
SERVERS="msh-keys-chat an2c-mail-media fenix-storage"
say(){ printf '\n== %s\n' "$*"; }

say "1/8 Updates and tools"
export DEBIAN_FRONTEND=noninteractive
while fuser /var/lib/dpkg/lock-frontend >/dev/null 2>&1; do echo "   waiting for Ubuntu's own updates to finish..."; sleep 5; done
dpkg --configure -a >/dev/null 2>&1 || true
apt-get update -q
apt-get install -y -q python3 ufw fail2ban unattended-upgrades e2fsprogs curl gpg restic openssh-client >/dev/null
if ! apt-get install -y -q caddy >/dev/null 2>&1; then
  echo "   caddy not in Ubuntu's list - adding Caddy's own"
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -q && apt-get install -y -q caddy >/dev/null
fi
hostnamectl set-hostname msh-vault || true
IP=$(curl -4 -s -m 10 https://api.ipify.org || true); [ -n "$IP" ] || IP=$(hostname -I | awk '{print $1}')
DOMAIN="$(echo "$IP" | tr . -).sslip.io"
echo "   this server: $IP  ->  https://$DOMAIN/a3/"

say "2/8 Backup space (1 TB drive)"
id a3 >/dev/null 2>&1 || useradd -r -s /usr/sbin/nologin -d /nonexistent a3
install -d -m 750 -o root -g a3 /srv/backups               # A3 can look (sizes, dates), never write or remove
for s in $SERVERS; do
  install -d -m 750 -o root -g a3 "/srv/backups/$s" "/srv/backups/$s/protected"
done
install -d -m 700 /etc/msh-vault
[ -s /etc/msh-vault/repo.key ] || head -c 48 /dev/urandom | base64 | tr -d '\n' > /etc/msh-vault/repo.key
chmod 600 /etc/msh-vault/repo.key
for s in $SERVERS; do
  [ -e "/srv/backups/$s/repo/config" ] || RESTIC_PASSWORD_FILE=/etc/msh-vault/repo.key restic init -q --repo "/srv/backups/$s/repo"
done
echo "   encrypted stores ready for: $SERVERS"
echo "   the store key is in /etc/msh-vault/repo.key - Claude will ask you to keep a copy offline (QR), never in chat"

say "3/8 Pull key (MSH VAULT reaches the servers - never the other way)"
install -d -m 700 /root/.ssh
[ -s /root/.ssh/msh_vault_pull ] || ssh-keygen -q -t ed25519 -N "" -C "MSH VAULT pull" -f /root/.ssh/msh_vault_pull
install -m 644 /root/.ssh/msh_vault_pull.pub /srv/backups/PULL_KEY.pub   # public half only, so the next step can be one paste

say "4/8 A3 helper"
install -d -m 755 /opt/a3 /etc/a3
curl -fsSL "$SRC/a3.py" -o /opt/a3/a3.py
cat > /etc/a3/config.json <<EOF
{"key_sha256": "$KEYSHA", "server": "$SERVER",
 "roots": {"backups": "/srv/backups"}, "records": "/srv/records", "records_cap": 419430400}
EOF
chmod 644 /etc/a3/config.json
touch /etc/a3/enabled
install -d -m 755 -o root -g root /srv/records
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
ReadWritePaths=/srv/records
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
SERVER="$SERVER" IP="$IP" python3 - <<'PY'
import os, sys; sys.argv = ["a3"]
import importlib.util
spec = importlib.util.spec_from_file_location("a3", "/opt/a3/a3.py"); a3 = importlib.util.module_from_spec(spec); spec.loader.exec_module(a3)
a3.record("OWNER", "SERVER SET UP", "MSH VAULT (vps3950634, Dallas, 1 TB, %s)" % os.environ["IP"],
  "backup server for all MSH servers: encrypted stores for MSH-KEYS-CHAT, AN2C-MAIL-MEDIA, FENIX-STORAGE; keep 3 daily + 6 weekly; "
  "protected golden copies only by a person; MSH VAULT pulls, the servers can't reach in")
a3.record("OWNER", "SERVER RESET (copy)", "FENIX-STORAGE (vps3829676) 2026-12-20",
  "copy of the record on FENIX-STORAGE: rebuilt clean after the 3-slice upgrade + reboot broke the old S: lock; S: was copied to D:\\SDRIVE HOLD first (16,026 files, 4.55 GB, checked)")
a3.record("OWNER", "REBOOT TEST (copy)", "FENIX-STORAGE (vps3829676) 2026-12-21 01:25",
  "restarted from the panel; A3, HTTPS, Mimir Vault and the records came back by themselves")
PY
chown a3:a3 /srv/records/audit_*.log 2>/dev/null || true
sleep 3
ok(){ printf '   %-34s %s\n' "$1" "$2"; }
systemctl is-active --quiet a3    && ok "A3 helper" "OK" || ok "A3 helper" "NOT RUNNING"
systemctl is-active --quiet caddy && ok "HTTPS front door" "OK" || ok "HTTPS front door" "NOT RUNNING"
curl -s -o /dev/null -w '%{http_code}' -H 'X-A3-Key: wrong' http://127.0.0.1:8793/a3/health | grep -q 403 && ok "A3 refuses a wrong key" "OK" || ok "A3 refuses a wrong key" "CHECK"
lsattr /srv/records/audit_$(date +%Y-%m).log 2>/dev/null | grep -q -- '-a-' && ok "Records add-only" "OK" || ok "Records add-only" "CHECK"
for s in $SERVERS; do [ -e "/srv/backups/$s/repo/config" ] && ok "Store $s" "OK (encrypted)" || ok "Store $s" "CHECK"; done
ok "Backup drive free" "$(df -h /srv/backups | awk 'NR==2{print $4" of "$2}')"
ok "A3 switch" "$(/usr/local/sbin/a3 status)"
echo
echo "DONE - MSH VAULT set up. Tell Claude 'done'."
