#!/usr/bin/env python3
"""AN2C media admin (2026-12-21, author: "a panel in the A/D ... see every emoji, sticker and GIF with a preview, fix the
description, pull / move / drag / flag, rate G to XXX - anything above R goes into 18+").

Runs on AN2C-MAIL-MEDIA as user mediaadm. Reached ONLY by SSH from MSH-KEYS-CHAT (authorized_keys: restrict, from=, command=).
One JSON request on stdin, one JSON answer on stdout.
  tree                                   every folder with how many items
  list  {path, page, per, q, flagged}    items in a folder (with small previews)
  get   {file}                           one file (base64)
  set   {file, name?, rating?, flag?, note?}   rating above R moves it behind the 18+ wall; R or under moves it back out
  move  {file, to}                       to = area/kind/section/group (a new group name makes the folder)
  log   {n}                              the last changes
  put   {path, name, part, parts, upid, data, rating?}   upload (1 MB parts); checked by content, size-capped, photo data stripped
Nothing is ever deleted. Every change is written to _admin/log.jsonl (kept for ever).
"""
import base64, fcntl, hashlib, json, os, re, sys, time

M = os.environ.get('AN2C_MEDIA_ROOT', '/srv/an2c-media')
ADM = os.path.join(M, '_admin'); META = os.path.join(ADM, 'meta.json'); LOG = os.path.join(ADM, 'log.jsonl')
AREAS = ('sfw', 'nsfw'); KINDS = ('emojis', 'gifs', 'stx', 'wallpapers', 'ringtones', 'notifications'); SECS = ('ames', 'users')
RATINGS = ['G', 'PG', 'PG-13', 'R', 'NC-17', 'X', 'XXX']; WALL = RATINGS.index('R')
SEG = re.compile(r'^[a-z0-9][a-z0-9_-]{0,60}$'); FN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$')
MIME = {'.webp': 'image/webp', '.png': 'image/png', '.gif': 'image/gif', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
        '.mp3': 'audio/mpeg', '.ogg': 'audio/ogg', '.wav': 'audio/wav'}
THUMB_MAX = 160000
IMG_KINDS = ('emojis', 'gifs', 'stx', 'wallpapers'); SND_KINDS = ('ringtones', 'notifications')
CAP = {'emojis': 256 * 1024, 'gifs': 8 << 20, 'stx': 1 << 20, 'wallpapers': 10 << 20, 'ringtones': 2 << 20, 'notifications': 512 * 1024}
UP = os.path.join(ADM, 'up')
os.umask(0o002)


def out(o):
    sys.stdout.write(json.dumps(o, separators=(',', ':'))); sys.stdout.flush(); sys.exit(0)


def bad(e, **k):
    d = {'ok': False, 'error': e}; d.update(k); out(d)


def split_dir(p):
    a = [x for x in str(p or '').strip('/').split('/') if x]
    if not 3 <= len(a) <= 4 or a[0] not in AREAS or a[1] not in KINDS or a[2] not in SECS or (len(a) == 4 and not SEG.match(a[3])):
        bad('bad_path')
    return a


def split_file(p):
    a = [x for x in str(p or '').strip('/').split('/') if x]
    if not 4 <= len(a) <= 5 or not FN.match(a[-1]) or os.path.splitext(a[-1])[1].lower() not in MIME:
        bad('bad_file')
    split_dir('/'.join(a[:-1]))
    return a


def jread(path, d):
    try:
        with open(path, encoding='utf-8') as f: return json.load(f)
    except (OSError, ValueError):
        return d


def jwrite(path, data):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f: json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)


def idx_path(area, kind, sec):
    return os.path.join(M, area, kind, sec, 'index.json')


def load_idx(area, kind, sec):
    d = jread(idx_path(area, kind, sec), None)
    return d if isinstance(d, dict) and isinstance(d.get('items'), list) else None


def log(op, file, before, after):
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(json.dumps({'at': time.strftime('%Y-%m-%d %H:%M:%S %Z'), 'op': op, 'file': file, 'before': before, 'after': after}, ensure_ascii=False) + '\n')


def item_of(a, meta, idx_cache):
    """a = split file path -> merged record."""
    area, kind, sec = a[0], a[1], a[2]; rel_in_sec = '/'.join(a[3:]); full = os.path.join(M, *a)
    key = (area, kind, sec)
    if key not in idx_cache: idx_cache[key] = load_idx(area, kind, sec)
    ix = idx_cache[key]; it = None
    if ix:
        for x in ix['items']:
            if x.get('file') == rel_in_sec: it = x; break
    stem = os.path.splitext(a[-1])[0]; iid = (it or {}).get('id') or stem; m = meta.get(iid, {})
    try: size = os.path.getsize(full)
    except OSError: size = 0
    return {'file': '/'.join(a), 'id': iid, 'name': m.get('name') or (it or {}).get('name') or stem,
            'keywords': (it or {}).get('keywords', ''), 'group': (it or {}).get('group') or (a[3] if len(a) == 5 else ''),
            'size': size, 'rating': m.get('rating', ''), 'flag': bool(m.get('flag')), 'note': m.get('note', ''),
            'ext': os.path.splitext(a[-1])[1].lower()}


def thumb(rec):
    if rec['size'] and rec['size'] <= THUMB_MAX and MIME.get(rec['ext'], '').startswith('image/'):
        with open(os.path.join(M, rec['file']), 'rb') as f:
            rec['thumb'] = 'data:' + MIME[rec['ext']] + ';base64,' + base64.b64encode(f.read()).decode()
    return rec


def files_in(d):
    try: names = sorted(os.listdir(d))
    except OSError: return []
    return [n for n in names if FN.match(n) and os.path.splitext(n)[1].lower() in MIME and os.path.isfile(os.path.join(d, n))]


def op_tree(req):
    nodes = []
    for area in AREAS:
        for kind in KINDS:
            for sec in SECS:
                base = os.path.join(M, area, kind, sec)
                os.makedirs(base, exist_ok=True)   # every kind, SFW and 18+, always there
                loose = len(files_in(base)); groups = []
                for g in sorted(os.listdir(base)):
                    if SEG.match(g) and os.path.isdir(os.path.join(base, g)): groups.append({'group': g, 'count': len(files_in(os.path.join(base, g)))})
                nodes.append({'path': area + '/' + kind + '/' + sec, 'loose': loose, 'groups': groups, 'count': loose + sum(x['count'] for x in groups)})
    meta = jread(META, {}); flagged = sum(1 for v in meta.values() if v.get('flag'))
    out({'ok': True, 'nodes': nodes, 'ratings': RATINGS, 'wall': 'R', 'flagged': flagged})


def op_list(req):
    a = split_dir(req.get('path')); d = os.path.join(M, *a)
    q = str(req.get('q') or '').strip().lower()[:80]; flagged = bool(req.get('flagged'))
    per = max(1, min(int(req.get('per') or 120), 300)); page = max(0, int(req.get('page') or 0))
    meta = jread(META, {}); cache = {}; recs = []
    dirs = [(d, a)]
    if (q or flagged) and len(a) == 3:   # search the whole section
        for g in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if SEG.match(g) and os.path.isdir(os.path.join(d, g)): dirs.append((os.path.join(d, g), a + [g]))
    for dd, aa in dirs:
        for n in files_in(dd):
            r = item_of(aa + [n], meta, cache)
            if flagged and not r['flag']: continue
            if q and q not in (r['name'] + ' ' + r['keywords'] + ' ' + r['note'] + ' ' + r['id']).lower(): continue
            recs.append(r)
    total = len(recs); recs = [thumb(r) for r in recs[page * per:(page + 1) * per]]
    out({'ok': True, 'path': '/'.join(a), 'total': total, 'page': page, 'per': per, 'items': recs})


def op_get(req):
    a = split_file(req.get('file')); p = os.path.join(M, *a)
    if not os.path.isfile(p): bad('not_found')
    if os.path.getsize(p) > 20 * 1024 * 1024: bad('too_big')
    with open(p, 'rb') as f: data = f.read()
    out({'ok': True, 'file': '/'.join(a), 'mime': MIME[os.path.splitext(p)[1].lower()], 'data': base64.b64encode(data).decode()})


def relocate(a, dest, meta, rating_idx):
    """Move file a (split) into dest (split dir). Keeps index.json files right. Returns new split path."""
    src = os.path.join(M, *a); name = a[-1]; dd = os.path.join(M, *dest); dst = os.path.join(dd, name)
    if dest[0] == 'sfw' and rating_idx is not None and rating_idx > WALL: bad('above_r', why='Rated above R - it has to stay behind the 18+ wall.')
    if dest[0] == 'sfw' and a[0] == 'nsfw' and rating_idx is None: bad('rate_first', why='Give it a rating of R or under before it leaves 18+.')
    if dest[1] != a[1]: bad('kind_change', why='An item stays in its own kind (emojis, GIFs, STX ...).')
    if os.path.abspath(dst) == os.path.abspath(src): return a
    if os.path.exists(dst): bad('name_taken')
    os.makedirs(dd, exist_ok=True)
    old_ix_key = (a[0], a[1], a[2]); new_ix_key = (dest[0], dest[1], dest[2])
    oix = load_idx(*old_ix_key); it = None
    if oix:
        rel = '/'.join(a[3:])
        for x in oix['items']:
            if x.get('file') == rel: it = x; break
    os.rename(src, dst)
    new_rel = '/'.join(dest[3:] + [name])
    if it is not None:
        if new_ix_key == old_ix_key:
            it['file'] = new_rel
            if len(dest) == 4: it['group'] = dest[3].replace('-', ' ').title()
            oix['count'] = len(oix['items']); jwrite(idx_path(*old_ix_key), oix)
        else:
            oix['items'] = [x for x in oix['items'] if x is not it]; oix['count'] = len(oix['items']); jwrite(idx_path(*old_ix_key), oix)
            nix = load_idx(*new_ix_key) or {k: v for k, v in oix.items() if k not in ('items', 'count')}
            nix.setdefault('items', []); it = dict(it); it['file'] = new_rel
            if len(dest) == 4: it['group'] = dest[3].replace('-', ' ').title()
            nix['items'].append(it); nix['count'] = len(nix['items']); nix['section'] = dest[0]; jwrite(idx_path(*new_ix_key), nix)
    return dest + [name]


def op_set(req):
    a = split_file(req.get('file')); p = os.path.join(M, *a)
    if not os.path.isfile(p): bad('not_found')
    meta = jread(META, {}); rec = item_of(a, meta, {}); m = dict(meta.get(rec['id'], {})); before = dict(m)
    if 'name' in req:
        n = re.sub(r'\s+', ' ', str(req.get('name') or '')).strip()[:120]
        if n: m['name'] = n
    if 'note' in req: m['note'] = str(req.get('note') or '').strip()[:300]
    if 'flag' in req: m['flag'] = bool(req.get('flag'))
    ri = RATINGS.index(m['rating']) if m.get('rating') in RATINGS else None
    if 'rating' in req:
        r = str(req.get('rating') or '').upper().strip()
        if r and r not in RATINGS: bad('bad_rating')
        if r: m['rating'] = r; ri = RATINGS.index(r)
    new = a
    if ri is not None and ri > WALL and a[0] == 'sfw': new = relocate(a, ['nsfw'] + a[1:-1], meta, ri)
    elif ri is not None and ri <= WALL and a[0] == 'nsfw' and 'rating' in req: new = relocate(a, ['sfw'] + a[1:-1], meta, ri)
    if 'name' in req and m.get('name'):   # keep the index name right too
        ix = load_idx(new[0], new[1], new[2])
        if ix:
            rel = '/'.join(new[3:])
            for x in ix['items']:
                if x.get('file') == rel: x['name'] = m['name']; jwrite(idx_path(new[0], new[1], new[2]), ix); break
    m['file'] = '/'.join(new); m['at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    meta[rec['id']] = m; jwrite(META, meta)
    log('set', '/'.join(a), {k: before.get(k) for k in ('name', 'rating', 'flag', 'note')}, {k: m.get(k) for k in ('name', 'rating', 'flag', 'note', 'file')})
    out({'ok': True, 'item': thumb(item_of(new, meta, {})), 'moved': new != a})


def op_move(req):
    a = split_file(req.get('file')); dest = split_dir(req.get('to'))
    if not os.path.isfile(os.path.join(M, *a)): bad('not_found')
    meta = jread(META, {}); rec = item_of(a, meta, {})
    ri = RATINGS.index(rec['rating']) if rec['rating'] in RATINGS else None
    new = relocate(a, dest, meta, ri)
    if rec['id'] in meta: meta[rec['id']]['file'] = '/'.join(new); jwrite(META, meta)
    log('move', '/'.join(a), None, '/'.join(new))
    out({'ok': True, 'file': '/'.join(new)})


def sniff(b):
    if b[:6] in (b'GIF87a', b'GIF89a'): return '.gif'
    if b[:8] == b'\x89PNG\r\n\x1a\n': return '.png'
    if b[:3] == b'\xff\xd8\xff': return '.jpg'
    if b[:4] == b'RIFF' and b[8:12] == b'WEBP': return '.webp'
    if b[:4] == b'RIFF' and b[8:12] == b'WAVE': return '.wav'
    if b[:4] == b'OggS': return '.ogg'
    if b[:3] == b'ID3' or (len(b) > 1 and b[0] == 0xff and (b[1] & 0xe0) == 0xe0): return '.mp3'
    return ''


def strip_meta(b, ext):
    """Location / camera data out: JPEG APP1-APP15 + COM, PNG text/eXIf/tIME chunks, WebP EXIF/XMP chunks."""
    try:
        if ext == '.jpg':
            out = bytearray(b[:2]); i = 2
            while i + 4 <= len(b) and b[i] == 0xff:
                mk = b[i + 1]
                if mk == 0xda: out += b[i:]; return bytes(out)
                if mk in (0xd8, 0x01) or 0xd0 <= mk <= 0xd7: out += b[i:i + 2]; i += 2; continue
                ln = int.from_bytes(b[i + 2:i + 4], 'big')
                if not (0xe1 <= mk <= 0xef or mk == 0xfe): out += b[i:i + 2 + ln]
                i += 2 + ln
            return b
        if ext == '.png':
            out = bytearray(b[:8]); i = 8
            while i + 8 <= len(b):
                ln = int.from_bytes(b[i:i + 4], 'big'); typ = b[i + 4:i + 8]; end = i + 12 + ln
                if typ not in (b'tEXt', b'iTXt', b'zTXt', b'eXIf', b'tIME'): out += b[i:end]
                i = end
                if typ == b'IEND': break
            return bytes(out)
        if ext == '.webp' and b[12:16] == b'VP8X':
            out = bytearray(b[12:]); body = bytearray(); i = 0
            while i + 8 <= len(out):
                typ = bytes(out[i:i + 4]); ln = int.from_bytes(out[i + 4:i + 8], 'little'); end = i + 8 + ln + (ln & 1)
                if typ not in (b'EXIF', b'XMP '): body += out[i:end]
                i = end
            if body[:4] == b'VP8X': body[8] = body[8] & ~0x0c   # flags: no EXIF / XMP
            return b'RIFF' + (len(body) + 4).to_bytes(4, 'little') + b'WEBP' + bytes(body)
    except Exception:
        pass
    return b


def op_put(req):
    a = split_dir(req.get('path')); kind = a[1]
    upid = str(req.get('upid') or '')
    if not re.match(r'^[a-f0-9]{16,40}$', upid): bad('bad_upload')
    part = int(req.get('part') or 0); parts = int(req.get('parts') or 0)
    if not 1 <= part <= parts <= 12: bad('bad_upload')
    os.makedirs(UP, exist_ok=True); tmp = os.path.join(UP, upid)
    have = os.path.getsize(tmp) if os.path.exists(tmp) else 0
    if part == 1 and have: os.remove(tmp); have = 0
    try: chunk = base64.b64decode(str(req.get('data') or ''), validate=True)
    except Exception: bad('bad_upload')
    if have + len(chunk) > CAP[kind]: os.path.exists(tmp) and os.remove(tmp); bad('too_big', cap=CAP[kind])
    with open(tmp, 'ab') as f: f.write(chunk)
    if part < parts: out({'ok': True, 'part': part})
    with open(tmp, 'rb') as f: data = f.read()
    os.remove(tmp)
    ext = sniff(data)
    if not ext or (kind in IMG_KINDS) != (ext in ('.gif', '.png', '.jpg', '.webp')): bad('bad_type', why='Pictures: GIF, PNG, JPG, WebP. Sounds: MP3, OGG, WAV.')
    data = strip_meta(data, ext)
    r = str(req.get('rating') or '').upper(); ri = RATINGS.index(r) if r in RATINGS else None
    if ri is not None and ri > WALL and a[0] == 'sfw': a = ['nsfw'] + a[1:]
    stem = re.sub(r'[^a-z0-9]+', '-', os.path.splitext(str(req.get('name') or 'item'))[0].lower()).strip('-')[:60] or 'item'
    d = os.path.join(M, *a); os.makedirs(d, exist_ok=True); fn = stem + ext; n = 2
    while os.path.exists(os.path.join(d, fn)): fn = '%s-%d%s' % (stem, n, ext); n += 1
    with open(os.path.join(d, fn), 'wb') as f: f.write(data)
    meta = jread(META, {}); iid = os.path.splitext(fn)[0]
    nice = re.sub(r'\s+', ' ', os.path.splitext(str(req.get('name') or fn))[0].replace('_', ' ').replace('-', ' ')).strip()[:120]
    meta[iid] = {'name': nice or iid, 'file': '/'.join(a + [fn]), 'at': time.strftime('%Y-%m-%d %H:%M:%S'), 'sha256': hashlib.sha256(data).hexdigest()}
    if r in RATINGS: meta[iid]['rating'] = r
    jwrite(META, meta)
    log('put', '/'.join(a + [fn]), None, {'size': len(data), 'rating': r or None})
    out({'ok': True, 'item': thumb(item_of(a + [fn], meta, {}))})


def op_log(req):
    n = max(1, min(int(req.get('n') or 50), 500))
    try:
        with open(LOG, encoding='utf-8') as f: lines = f.readlines()[-n:]
    except OSError: lines = []
    out({'ok': True, 'log': [json.loads(x) for x in reversed(lines) if x.strip()]})


def main():
    try: req = json.loads(sys.stdin.read(2200000) or '{}')
    except ValueError: bad('bad_json')
    if not isinstance(req, dict): bad('bad_json')
    os.makedirs(ADM, exist_ok=True)
    op = req.get('op'); fn = {'tree': op_tree, 'list': op_list, 'get': op_get, 'set': op_set, 'move': op_move, 'log': op_log, 'put': op_put}.get(op)
    if not fn: bad('bad_op')
    with open(os.path.join(ADM, 'lock'), 'a') as lk:
        fcntl.flock(lk, fcntl.LOCK_EX if op in ('set', 'move', 'put') else fcntl.LOCK_SH)
        fn(req)


if __name__ == '__main__':
    try: main()
    except SystemExit: raise
    except Exception as e:   # never a Python trace to the caller
        out({'ok': False, 'error': 'server_error', 'detail': type(e).__name__})
