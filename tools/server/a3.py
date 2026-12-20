#!/usr/bin/env python3
# A3 - AI Assisted Access helper for MSH servers (Midnight Sun Holdings).
# Lets Claude do a short list of allowed jobs over HTTPS with its own key. No shell. Never deletes.
# Switch: A3 works only while /etc/a3/enabled exists  ->  `a3 on` / `a3 off` (root), later from the AMES Server Console.
# Every action is written to the add-only records in /srv/records (TESN + who + server + action + target).
import hashlib, json, os, shutil, socket, time, datetime, hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
try:
    from zoneinfo import ZoneInfo
    LOCAL = ZoneInfo("America/New_York")
except Exception:
    LOCAL = None

CONF = json.load(open("/etc/a3/config.json"))
KEY_SHA = CONF["key_sha256"]
ROOTS = CONF["roots"]                    # name -> folder A3 may work in (never S:)
RECORDS = CONF["records"]                # add-only record folder
SERVER = CONF["server"]
VERSION = "A3 1.0.0"
MAX_READ = 20 * 1024 * 1024
_last = [0]

def tesn(name):
    # NAME-WW-DDD-DW-MM-DD-YYYY-HH-MM-SS-mmm (AMES TESN, local Eastern time), same-millisecond guard
    ms = int(time.time() * 1000)
    if ms <= _last[0]:
        ms = _last[0] + 1
    _last[0] = ms
    d = datetime.datetime.fromtimestamp(ms / 1000, LOCAL) if LOCAL else datetime.datetime.fromtimestamp(ms / 1000)
    iso = d.isocalendar()
    return "%s-%02d-%03d-%02d-%02d-%02d-%04d-%02d-%02d-%02d-%03d" % (
        name, iso[1], d.timetuple().tm_yday, iso[2], d.month, d.day, d.year, d.hour, d.minute, d.second, ms % 1000)

def record(who, action, target, extra=""):
    os.makedirs(RECORDS, exist_ok=True)
    path = os.path.join(RECORDS, "audit_%s.log" % datetime.date.today().strftime("%Y-%m"))
    prev = ""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2); n = f.tell(); f.seek(max(0, n - 400))
            tail = f.read().decode("utf-8", "replace").strip().splitlines()
            if tail:
                prev = tail[-1]
    except FileNotFoundError:
        pass
    body = "TESN: %s · GUILD: %s · MACHINE: %s · PLATFORM: A3 · %s · %s%s" % (
        tesn("A3"), who, SERVER, action, target, (" · " + extra) if extra else "")
    chain = hashlib.sha256((prev + "\n" + body).encode()).hexdigest()[:16]
    with open(path, "a", encoding="utf-8") as f:      # file is chattr +a: add-only
        f.write(body + " · CHAIN: " + chain + "\n")

def safe(root, rel):
    base = os.path.realpath(ROOTS[root])
    p = os.path.realpath(os.path.join(base, (rel or "").lstrip("/")))
    if p != base and not p.startswith(base + os.sep):
        raise ValueError("outside")
    return base, p

def du(path):
    total = 0
    for dp, dn, fn in os.walk(path):
        for f in fn:
            try:
                total += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                pass
    return total

def health():
    st = os.statvfs("/")
    mem = {}
    for line in open("/proc/meminfo"):
        k, v = line.split(":", 1)
        mem[k] = int(v.split()[0]) * 1024
    up = float(open("/proc/uptime").read().split()[0])
    return {
        "server": SERVER, "host": socket.gethostname(), "a3": VERSION,
        "disk_total": st.f_blocks * st.f_frsize, "disk_free": st.f_bavail * st.f_frsize,
        "mem_total": mem.get("MemTotal"), "mem_free": mem.get("MemAvailable"),
        "load": open("/proc/loadavg").read().split()[:3],
        "uptime_s": int(up), "booted": int(time.time() - up),
        "roots": {k: du(v) for k, v in ROOTS.items()},
        "records_bytes": du(RECORDS), "records_cap": CONF.get("records_cap", 400 * 1024 * 1024),
        "s_drive": "Protected Drive - Owner Access only (A3 has no access)",
    }

class H(BaseHTTPRequestHandler):
    server_version = "A3"
    def log_message(self, *a):
        pass
    def out(self, code, obj):
        b = json.dumps(obj, indent=1).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)
    def gate(self):
        k = self.headers.get("X-A3-Key", "")
        if not hmac.compare_digest(hashlib.sha256(k.encode()).hexdigest(), KEY_SHA):
            self.out(403, {"error": "no access"}); return False
        if not os.path.exists("/etc/a3/enabled"):
            self.out(403, {"error": "A3 is OFF"}); return False
        return True
    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_READ:
            raise ValueError("too big")
        return self.rfile.read(n) if n else b""
    def do_GET(self):
        if not self.gate():
            return
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/a3/health":
                return self.out(200, health())
            if u.path == "/a3/list":
                base, p = safe(q.get("root", "mimir"), q.get("path", ""))
                items = []
                for n in sorted(os.listdir(p)):
                    fp = os.path.join(p, n); s = os.lstat(fp)
                    items.append({"name": n, "dir": os.path.isdir(fp), "size": s.st_size,
                                  "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(s.st_mtime))})
                return self.out(200, {"root": q.get("root", "mimir"), "path": os.path.relpath(p, base), "items": items})
            if u.path == "/a3/read":
                base, p = safe(q.get("root", "mimir"), q.get("path", ""))
                if os.path.getsize(p) > MAX_READ:
                    return self.out(413, {"error": "too big"})
                data = open(p, "rb").read()
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers(); self.wfile.write(data); return
            return self.out(404, {"error": "unknown"})
        except KeyError:
            return self.out(400, {"error": "unknown root"})
        except (ValueError, FileNotFoundError, NotADirectoryError, IsADirectoryError) as e:
            return self.out(400, {"error": str(e) or "bad path"})
    def do_PUT(self):
        if not self.gate():
            return
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path != "/a3/put":
                return self.out(404, {"error": "unknown"})
            root = q.get("root", "mimir"); base, p = safe(root, q["path"])
            data = self.body()
            os.makedirs(os.path.dirname(p), exist_ok=True)
            if os.path.exists(p):   # keep the old copy - nothing is ever lost
                vdir = os.path.join(base, ".versions", os.path.dirname(os.path.relpath(p, base)))
                os.makedirs(vdir, exist_ok=True)
                shutil.copy2(p, os.path.join(vdir, os.path.basename(p) + "." + time.strftime("%Y%m%d-%H%M%S")))
            tmp = p + ".a3tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, p)
            record("Claude (A3)", "PUT", "%s:%s" % (root, os.path.relpath(p, base)), "%d bytes" % len(data))
            return self.out(200, {"ok": True, "bytes": len(data)})
        except KeyError:
            return self.out(400, {"error": "missing root/path"})
        except ValueError as e:
            return self.out(400, {"error": str(e)})
    def do_POST(self):
        if not self.gate():
            return
        u = urlparse(self.path)
        try:
            j = json.loads(self.body() or b"{}")
            root = j.get("root", "mimir")
            if u.path == "/a3/mkdir":
                base, p = safe(root, j["path"]); os.makedirs(p, exist_ok=True)
                record("Claude (A3)", "MKDIR", "%s:%s" % (root, os.path.relpath(p, base)))
                return self.out(200, {"ok": True})
            if u.path == "/a3/move":   # also how things are "deleted": moved to _to_delete/<date>/
                base, a = safe(root, j["from"]); _, b = safe(root, j["to"])
                if os.path.exists(b):
                    return self.out(409, {"error": "target exists"})
                os.makedirs(os.path.dirname(b), exist_ok=True); os.rename(a, b)
                record("Claude (A3)", "MOVE", "%s:%s -> %s" % (root, os.path.relpath(a, base), os.path.relpath(b, base)))
                return self.out(200, {"ok": True})
            if u.path == "/a3/record":
                line = str(j.get("line", ""))[:600].replace("\n", " ")
                record(str(j.get("who", "Claude (A3)"))[:64], "NOTE", line)
                return self.out(200, {"ok": True})
            return self.out(404, {"error": "unknown"})
        except KeyError:
            return self.out(400, {"error": "missing field"})
        except (ValueError, FileNotFoundError) as e:
            return self.out(400, {"error": str(e) or "bad path"})

if __name__ == "__main__":
    record("SYSTEM", "A3 START", SERVER, VERSION)
    ThreadingHTTPServer(("127.0.0.1", 8793), H).serve_forever()
