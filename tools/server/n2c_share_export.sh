#!/usr/bin/env bash
# N2C shared GIFs + STX export (2026-12-21) - run as root on MSH-KEYS-CHAT. Makes /root/n2c_share_export.tar for AN2C-MAIL-MEDIA.
# Only items that are not hidden (reported items stay behind for the Help Desk). Owner is kept as the chat ID only (no names).
set -euo pipefail
python3 - <<'PY'
import sqlite3, json, os, shutil, tarfile
S = "/var/lib/ameschat"; OUT = "/root/n2c_share_export"
shutil.rmtree(OUT, ignore_errors=True); os.makedirs(OUT)
db = sqlite3.connect("file:%s/chat.db?mode=ro" % S, uri=True); db.row_factory = sqlite3.Row
try: rows = db.execute("SELECT * FROM share WHERE hidden=0").fetchall()
except sqlite3.OperationalError: rows = []
idx = {}; n = 0
for r in rows:
    kind = {"gif": "gifs", "gifs": "gifs", "stx": "stx", "sticker": "stx"}.get(r["kind"], r["kind"])
    src = os.path.join(S, "share", r["id"])
    if not os.path.exists(src): continue
    ext = {"image/gif": "gif", "image/webp": "webp", "image/png": "png", "image/jpeg": "jpg"}.get(r["mime"], "bin")
    d = os.path.join(OUT, kind); os.makedirs(d, exist_ok=True)
    shutil.copy2(src, os.path.join(d, "%s.%s" % (r["id"], ext)))
    idx.setdefault(kind, []).append({"id": r["id"], "name": r["name"], "tags": r["tags"], "group": r["grp"], "mime": r["mime"], "size": r["size"],
        "sha": r["sha"], "owner_chat_id": r["owner"], "at": r["at"], "reports": r["reports"], "file": "%s.%s" % (r["id"], ext)})
    n += 1
for k, L in idx.items(): json.dump({"section": "users", "kind": k, "count": len(L), "items": L}, open(os.path.join(OUT, k, "index.json"), "w"))
with tarfile.open("/root/n2c_share_export.tar", "w") as t: t.add(OUT, arcname="n2c_share_export")
print("   shared items exported: %d (%s)" % (n, ", ".join("%s %d" % (k, len(v)) for k, v in idx.items()) or "none yet"))
PY
echo "DONE - export ready."
