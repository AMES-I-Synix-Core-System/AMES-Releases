#!/usr/bin/env bash
# MSH VAULT backup jobs (2026-12-21) - run once as root on MSH VAULT after msh_vault_setup.sh.
# Every day at 04:20 (Eastern): for each server - pull its export (health check first, databases dumped), store it encrypted
# (only changes are kept), tag it healthy / UNHEALTHY, keep 3 daily + 6 weekly (an unhealthy one never pushes out a good one;
# PROTECTED copies are never touched), then a restore test, then a signed record line. Status for the Server Console:
# /srv/backups/STATUS.json (A3 can read it).
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }
timedatectl set-timezone America/New_York 2>/dev/null || true

cat > /etc/msh-vault/servers <<'EOF'
msh-keys-chat 66.23.228.236
an2c-mail-media 135.126.199.138
fenix-storage 162.35.44.33
EOF

cat > /usr/local/sbin/msh-backup <<'EOF'
#!/usr/bin/env bash
# msh-backup [server ...]   (no name = all)    msh-backup protect <server>   msh-backup release <server> <snapshot-id>
set -uo pipefail
export RESTIC_PASSWORD_FILE=/etc/msh-vault/repo.key
rec(){ python3 - "$@" <<'PY'
import sys, importlib.util
spec = importlib.util.spec_from_file_location("a3", "/opt/a3/a3.py"); a3 = importlib.util.module_from_spec(spec); spec.loader.exec_module(a3)
a3.record("MSH backup service (MSH VAULT, automatic)", sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
PY
}
status(){ python3 - "$@" <<'PY'
import json, sys, os, time
p = "/srv/backups/STATUS.json"
try: d = json.load(open(p))
except Exception: d = {}
d[sys.argv[1]] = {"at": time.strftime("%Y-%m-%d %H:%M %Z"), "health": sys.argv[2], "backup": sys.argv[3], "restore_test": sys.argv[4], "size": sys.argv[5]}
open(p + ".tmp", "w").write(json.dumps(d, indent=1)); os.replace(p + ".tmp", p); os.chmod(p, 0o640)
PY
chgrp a3 /srv/backups/STATUS.json 2>/dev/null || true; }
if [ "${1:-}" = protect ]; then
  s="$2"; id=$(restic -r /srv/backups/$s/repo snapshots --latest 1 --json | python3 -c "import json,sys;print(json.load(sys.stdin)[-1]['short_id'])")
  restic -r /srv/backups/$s/repo tag --add protected "$id" -q && rec "PROTECT" "$s snapshot $id" "golden copy - kept until a person releases it"; echo "protected $s $id"; exit 0
fi
if [ "${1:-}" = release ]; then
  restic -r /srv/backups/$2/repo tag --remove protected "$3" -q && rec "RELEASE" "$2 snapshot $3" "golden copy released by a person"; echo "released"; exit 0
fi
WANT="$*"
while read -r s ip <&3; do
  [ -z "$WANT" ] || echo " $WANT " | grep -q " $s " || continue
  R=/srv/backups/$s/repo; TMP=$(mktemp -d)
  if ssh -n -i /root/.ssh/msh_vault_pull -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 root@$ip > "$TMP/$s.tar" 2>"$TMP/err" && [ -s "$TMP/$s.tar" ]; then
    H=$(tar -xOf "$TMP/$s.tar" var/backups/msh-export/HEALTH.txt 2>/dev/null | grep '^HEALTH' | awk '{print $2}'); [ -n "$H" ] || H=UNKNOWN
    TAG=healthy; [ "$H" = GREEN ] || TAG=unhealthy
    if restic -r "$R" backup -q --tag "$TAG" --host "$s" --stdin --stdin-filename "$s.tar" < "$TMP/$s.tar"; then
      SZ=$(du -sh "$TMP/$s.tar" | cut -f1)
      # clean-up: only healthy copies count toward 3 daily + 6 weekly; protected ones are never removed
      restic -r "$R" forget -q --tag healthy --keep-daily 3 --keep-weekly 6 --keep-tag protected >/dev/null 2>&1 || true
      restic -r "$R" forget -q --tag unhealthy --keep-last 2 --keep-tag protected >/dev/null 2>&1 || true
      restic -r "$R" prune -q >/dev/null 2>&1 || true
      if restic -r "$R" check -q --read-data-subset=10% >/dev/null 2>&1 && restic -r "$R" dump -q latest "$s.tar" 2>/dev/null | tar -tf - >/dev/null 2>&1; then RT=passed; else RT=FAILED; fi
      rec "BACKUP" "$s ($ip)" "health $H, size $SZ, restore test $RT"
      status "$s" "$H" "OK" "$RT" "$SZ"
      echo "   $s: backup OK - health $H - restore test $RT - $SZ"
    else
      rec "BACKUP FAILED" "$s ($ip)" "could not store"; status "$s" "$H" "FAILED" "-" "-"; echo "   $s: BACKUP FAILED (store)"
    fi
  else
    rec "BACKUP FAILED" "$s ($ip)" "could not reach the server: $(head -c 200 "$TMP/err" | tr '\n' ' ')"; status "$s" "-" "NOT REACHED" "-" "-"
    echo "   $s: NOT REACHED - $(head -c 200 "$TMP/err")"
  fi
  rm -rf "$TMP"
done 3< /etc/msh-vault/servers
EOF
chmod 700 /usr/local/sbin/msh-backup

cat > /etc/systemd/system/msh-backup.service <<'EOF'
[Unit]
Description=MSH VAULT nightly backups (all servers)
After=network-online.target
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/msh-backup
EOF
cat > /etc/systemd/system/msh-backup.timer <<'EOF'
[Unit]
Description=MSH VAULT daily backups at 04:20 Eastern
[Timer]
OnCalendar=*-*-* 04:20:00
Persistent=true
[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now msh-backup.timer >/dev/null 2>&1
echo "   daily at 04:20 Eastern: $(systemctl is-active msh-backup.timer)"
echo "== First backups now"
/usr/local/sbin/msh-backup
echo "DONE - MSH VAULT backups running. Tell Claude 'done'."
