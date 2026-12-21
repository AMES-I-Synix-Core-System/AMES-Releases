#!/usr/bin/env bash
# MSH VAULT schedule (author 2026-12-21 01:59): backups every day at 04:20 Eastern; a FULL check + report every week.
# The weekly report is saved on MSH VAULT (/srv/backups/reports, A3 can read it) and written to the records. It is also
# emailed once the report address is set up: /etc/msh-vault/report.env  (REPORT_TO, SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS)
# - not set yet (the author will make the account); until then the report waits on MSH VAULT and nothing is lost.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }
sed -i 's/^OnCalendar=.*/OnCalendar=*-*-* 04:20:00/; s/^Description=MSH VAULT nightly backups at.*/Description=MSH VAULT daily backups at 04:20 Eastern/' /etc/systemd/system/msh-backup.timer
install -d -m 750 -o root -g a3 /srv/backups/reports

cat > /usr/local/sbin/msh-weekly <<'W'
#!/usr/bin/env bash
# Weekly: read EVERY byte of every store back (full check), list the copies, make the report, save it, record it, email it (if set up).
set -uo pipefail
export RESTIC_PASSWORD_FILE=/etc/msh-vault/repo.key
D=$(date +%Y-%m-%d); R=/srv/backups/reports/weekly_$D.txt; ALL=GREEN
{
  echo "MSH VAULT - WEEKLY BACKUP REPORT - $D $(date +%H:%M\ %Z)"
  echo "Server: MSH VAULT (vps3950634, Dallas)   Disk free: $(df -h /srv/backups | awk 'NR==2{print $4" of "$2}')"
  echo "Keep rule: 3 daily + 6 weekly; protected copies kept until a person releases them"
  echo "--------------------------------------------------------------------------------"
  while read -r s ip <&3; do
    repo=/srv/backups/$s/repo
    if restic -r "$repo" check -q --read-data >/dev/null 2>&1; then FC=PASSED; else FC=FAILED; ALL=RED; fi
    N=$(restic -r "$repo" snapshots --json 2>/dev/null | python3 -c "import json,sys;print(len(json.load(sys.stdin)))" 2>/dev/null || echo 0)
    P=$(restic -r "$repo" snapshots --tag protected --json 2>/dev/null | python3 -c "import json,sys;print(len(json.load(sys.stdin)))" 2>/dev/null || echo 0)
    L=$(python3 -c "import json;d=json.load(open('/srv/backups/STATUS.json')).get('$s',{});print(d.get('at','-'),'| health',d.get('health','-'),'| backup',d.get('backup','-'),'| restore test',d.get('restore_test','-'),'|',d.get('size','-'))" 2>/dev/null || echo "-")
    SZ=$(du -sh "$repo" 2>/dev/null | cut -f1)
    printf '%-16s full check: %-6s  copies: %-3s protected: %-3s store: %s\n' "$s" "$FC" "$N" "$P" "$SZ"
    printf '%-16s last: %s\n' "" "$L"
    echo "$L" | grep -q "health GREEN" || ALL=RED
  done 3< /etc/msh-vault/servers
  echo "--------------------------------------------------------------------------------"
  echo "OVERALL: $ALL"
} > "$R"
chgrp a3 "$R"; chmod 640 "$R"
python3 - "$R" "$ALL" <<'PY'
import sys, importlib.util
spec = importlib.util.spec_from_file_location("a3", "/opt/a3/a3.py"); a3 = importlib.util.module_from_spec(spec); spec.loader.exec_module(a3)
a3.record("MSH backup service (MSH VAULT, automatic)", "WEEKLY FULL CHECK", "all servers", "overall %s - report %s" % (sys.argv[2], sys.argv[1]))
PY
if [ -r /etc/msh-vault/report.env ]; then
  python3 - "$R" "$ALL" <<'PY'
import sys, smtplib, ssl
from email.message import EmailMessage
c = dict(l.strip().split("=", 1) for l in open("/etc/msh-vault/report.env") if "=" in l and not l.startswith("#"))
m = EmailMessage(); m["Subject"] = "MSH VAULT weekly backup report - %s" % sys.argv[2]
m["From"] = c.get("SMTP_USER"); m["To"] = c["REPORT_TO"]; m.set_content(open(sys.argv[1]).read())
with smtplib.SMTP(c.get("SMTP_HOST", "mail.an2c.net"), int(c.get("SMTP_PORT", "587"))) as s:
    s.starttls(context=ssl.create_default_context()); s.login(c["SMTP_USER"], c["SMTP_PASS"]); s.send_message(m)
print("   report emailed")
PY
else
  echo "   report saved (email not set up yet): $R"
fi
cat "$R"
W
chmod 700 /usr/local/sbin/msh-weekly
cat > /etc/systemd/system/msh-weekly.service <<'U'
[Unit]
Description=MSH VAULT weekly full check + report
After=network-online.target msh-backup.service
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/msh-weekly
U
cat > /etc/systemd/system/msh-weekly.timer <<'U'
[Unit]
Description=MSH VAULT weekly full check + report (Sunday 06:20 Eastern, after the daily backup)
[Timer]
OnCalendar=Sun *-*-* 06:20:00
Persistent=true
[Install]
WantedBy=timers.target
U
systemctl daemon-reload
systemctl restart msh-backup.timer
systemctl enable --now msh-weekly.timer >/dev/null 2>&1
echo "   daily backups:   $(systemctl show msh-backup.timer -p NextElapseUSecRealtime --value)"
echo "   weekly check:    $(systemctl show msh-weekly.timer -p NextElapseUSecRealtime --value)"
echo "== First weekly report now"
/usr/local/sbin/msh-weekly
echo "DONE - schedule set. Tell Claude 'done'."
