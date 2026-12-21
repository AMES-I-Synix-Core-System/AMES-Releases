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
Nothing is ever deleted. Every change is written to _admin/log.jsonl (kept for ever).
"""
import base64, fcntl, json, os, re, sys, time

M = os.environ.get('AN2C_MEDIA_ROOT', '/srv/an2c-media')
ADM = os.path.join(M, '_admin'); META = os.path.join(ADM, 'meta.json'); LOG = os.path.join(ADM, 'log.jsonl')
AREAS = ('sfw', 'nsfw'); KINDS = ('emojis', 'gifs', 'stx', 'wallpapers', 'ringtones', 'notifications'); SECS = ('ames', 'users')
RATINGS = ['G', 'PG', 'PG-13', 'R', 'NC-17', 'X', 'XXX']; WALL = RATINGS.index('R')
SEG = re.compile(r'^[a-z0-9][a-z0-9_-]{0,60}$'); FN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$')
MIME = {'.webp': 'image/webp', '.png': 'image/png', '.gif': 'image/gif', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
        '.mp3': 'audio/mpeg', '.ogg': 'audio/ogg', '.wav': 'audio/wav'}
THUMB_MAX = 160000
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
                if not os.path.isdir(base): continue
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


def op_log(req):
    n = max(1, min(int(req.get('n') or 50), 500))
    try:
        with open(LOG, encoding='utf-8') as f: lines = f.readlines()[-n:]
    except OSError: lines = []
    out({'ok': True, 'log': [json.loads(x) for x in reversed(lines) if x.strip()]})


def main():
    try: req = json.loads(sys.stdin.read(65536) or '{}')
    except ValueError: bad('bad_json')
    if not isinstance(req, dict): bad('bad_json')
    os.makedirs(ADM, exist_ok=True)
    op = req.get('op'); fn = {'tree': op_tree, 'list': op_list, 'get': op_get, 'set': op_set, 'move': op_move, 'log': op_log}.get(op)
    if not fn: bad('bad_op')
    with open(os.path.join(ADM, 'lock'), 'a') as lk:
        fcntl.flock(lk, fcntl.LOCK_EX if op in ('set', 'move') else fcntl.LOCK_SH)
        fn(req)


if __name__ == '__main__':
    try: main()
    except SystemExit: raise
    except Exception as e:   # never a Python trace to the caller
        out({'ok': False, 'error': 'server_error', 'detail': type(e).__name__})
