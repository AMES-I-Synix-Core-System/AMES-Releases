#!/usr/bin/env bash
# MSH server report (2026-12-21) - run once as root on an MSH server:  bash msh_report.sh <msh-keys-chat|an2c-mail-media|fenix-storage|msh-vault>
# Every 10 minutes this server sends its numbers to the key server (disk, space used by AMES, memory, load, boot time, versions,
# its own extras) for AMES DEV › Server Console › SERVERS. Report-only: nothing on the server can be changed through it.
# The key server takes reports ONLY from the MSH servers' own addresses.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run as root."; exit 1; }
NAME="${1:?which server?}"
case "$NAME" in msh-keys-chat|an2c-mail-media|fenix-storage|msh-vault) ;; *) echo "unknown server $NAME"; exit 2;; esac
install -d -m 700 /etc/msh-report
echo "$NAME" > /etc/msh-report/name

cat > /usr/local/sbin/msh-report <<'PY'
#!/usr/bin/env python3
# MSH server report - sends this server's numbers to the key server (report only).
import json, os, subprocess, shutil, time, glob
NAME = open("/etc/msh-report/name").read().strip()
def sh(c, t=60):
    try: return subprocess.run(c, shell=True, capture_output=True, text=True, timeout=t).stdout.strip()
    except Exception: return ""
def du(p):
    q = [x for x in p if os.path.exists(x)]
    if not q: return 0
    for line in sh("du -sbc " + " ".join("'%s'" % x for x in q), 300).splitlines():
        if line.endswith("total"): return int(line.split()[0])
    return 0
def active(s): return sh("systemctl is-active %s" % s) == "active"
def ver(path, key="VERSION"):
    for line in open(path, errors="ignore") if os.path.exists(path) else []:
        if line.startswith(key + " = "): return line.split('"')[1]
    return None
d = {"server": NAME, "host": os.uname().nodename}
st = shutil.disk_usage("/"); d.update(disk_total=st.total, disk_free=st.free)
mi = dict((l.split(":")[0], int(l.split()[1]) * 1024) for l in open("/proc/meminfo") if l.split(":")[0] in ("MemTotal", "MemAvailable"))
d.update(mem_total=mi.get("MemTotal"), mem_free=mi.get("MemAvailable"), load=os.getloadavg()[0])
d["boot"] = int(next(l.split()[1] for l in open("/proc/stat") if l.startswith("btime")))
d["os"] = sh(". /etc/os-release; echo $PRETTY_NAME")
x = {}
if NAME == "msh-keys-chat":
    paths = ["/var/lib/guild", "/var/lib/ameskeys", "/var/lib/ameschat"]
    try: pg = subprocess.run(["su", "-s", "/bin/sh", "postgres", "-c", "psql -tAc \"select pg_database_size('guild')\""], capture_output=True, text=True, timeout=30).stdout.strip()
    except Exception: pg = ""
    d["ames_used"] = du(paths) + (int(pg) if pg.isdigit() else 0)
    x["versions"] = {"key server": ver("/opt/ameskeys/ameskeys.py"), "G.U.I.L.D.": ver("/opt/guild/guildd.py"), "chat server": ver("/opt/ameschat/chatd.py")}
    x["services"] = {s: active(s) for s in ("ameskeys", "guild", "ameschat", "postgresql", "caddy")}
elif NAME == "an2c-mail-media":
    paths = ["/var/lib/stalwart", "/srv/an2c-media"]
    d["ames_used"] = du(paths)
    M = "/srv/an2c-media"
    cnt = lambda p: sum(1 for f in glob.glob(p + "/**/*", recursive=True) if os.path.isfile(f) and not f.endswith("index.json"))
    x["media"] = {"emojis (AMES)": cnt(M + "/sfw/emojis/ames"), "emojis 18+ (AMES)": cnt(M + "/nsfw/emojis/ames"),
                  "GIFs (users)": cnt(M + "/sfw/gifs/users"), "STX (users)": cnt(M + "/sfw/stx/users"), "wallpapers": cnt(M + "/sfw/wallpapers"),
                  "ringtones": cnt(M + "/sfw/ringtones"), "notifications": cnt(M + "/sfw/notifications"), "media MB": round(du([M]) / 1e6, 1)}
    x["mail MB"] = round(du(["/var/lib/stalwart"]) / 1e6, 1)
    x["versions"] = {"Stalwart": sh("/opt/stalwart/bin/stalwart --version 2>/dev/null | head -1") or None}
    x["services"] = {"stalwart": active("stalwart")}
elif NAME == "fenix-storage":
    paths = ["/home/fenix/storage", "/srv/mimir", "/srv/records"]
    d["ames_used"] = du(paths)
    x["drives"] = {"S: Protected Drive (MB)": round(du(["/home/fenix/storage"]) / 1e6, 1), "Mimir Vault (MB)": round(du(["/srv/mimir"]) / 1e6, 1),
                   "records (KB)": round(du(["/srv/records"]) / 1e3, 1)}
    x["a3"] = "ON" if os.path.exists("/etc/a3/enabled") else "OFF"
    x["services"] = {s: active(s) for s in ("a3", "caddy")}
elif NAME == "msh-vault":
    d["ames_used"] = du(["/srv/backups"])
    try: x["backups"] = json.load(open("/srv/backups/STATUS.json"))
    except Exception: x["backups"] = {}
    env = dict(os.environ, RESTIC_PASSWORD_FILE="/etc/msh-vault/repo.key")
    for s in list(x["backups"]):
        try:
            j = json.loads(subprocess.run(["restic", "-r", "/srv/backups/%s/repo" % s, "snapshots", "--json"], capture_output=True, text=True, env=env, timeout=120).stdout or "[]")
            x["backups"][s]["copies"] = len(j)
            x["backups"][s]["protected"] = sum(1 for k in j if "protected" in (k.get("tags") or []))
        except Exception: pass
    reps = sorted(glob.glob("/srv/backups/reports/weekly_*.txt"))
    if reps:
        last = open(reps[-1]).read()
        x["weekly"] = {"date": os.path.basename(reps[-1])[7:17], "overall": (last.split("OVERALL:")[-1].strip().split()[0] if "OVERALL:" in last else "?"), "text": last[-3000:]}
    x["schedule"] = {"daily": "04:20 Eastern", "weekly full check": "Sunday 06:20 Eastern", "keep": "3 daily + 6 weekly; protected until a person releases"}
    x["report_email"] = "set" if os.path.exists("/etc/msh-vault/report.env") else "not set up yet"
    x["services"] = {s: active(s) for s in ("a3", "caddy", "msh-backup.timer", "msh-weekly.timer")}
x["a3"] = x.get("a3") or ("ON" if os.path.exists("/etc/a3/enabled") else ("OFF" if os.path.exists("/opt/a3") else "not installed"))
d["extra"] = x
body = json.dumps(d)
r = subprocess.run(["curl", "-4", "-s", "-m", "30", "-X", "POST", "https://keys.mnsh.net/v1/srv/report", "-H", "Content-Type: application/json", "--data-binary", "@-"],
                   input=body, capture_output=True, text=True)
print(r.stdout or r.stderr)
PY
chmod 700 /usr/local/sbin/msh-report

cat > /etc/systemd/system/msh-report.service <<'EOF'
[Unit]
Description=MSH server report to the key server (report only)
After=network-online.target
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/msh-report
EOF
cat > /etc/systemd/system/msh-report.timer <<'EOF'
[Unit]
Description=MSH server report every 10 minutes
[Timer]
OnBootSec=2min
OnUnitActiveSec=10min
[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now msh-report.timer >/dev/null 2>&1
echo "   first report: $(/usr/local/sbin/msh-report)"
echo "DONE - $NAME reports every 10 minutes."
