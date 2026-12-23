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
  HOLDING (2026-12-22): path 'hold' / 'hold/rejected' - staff-only waiting room, never live. move hold -> a live folder = goes live
    (needs a name and a rating; the rating decides SFW / 18+). move a live item -> 'hold' pulls it back.
  pool  {kind}                           the live free pool: the SFW + NSFW AMES items as they were at the last DEPLOY (for the apps)
  deploy_status / deploy                 2026-12-23: what is waiting vs live; DEPLOY makes the folders the live pool
  put   {path, name, part, parts, upid, data, rating?}   upload (1 MB parts); checked by content, size-capped, photo data stripped
Nothing is ever deleted. Every change is written to _admin/log.jsonl (kept for ever).
"""
import base64, fcntl, hashlib, json, os, re, sys, time

M = os.environ.get('AN2C_MEDIA_ROOT', '/srv/an2c-media')
ADM = os.path.join(M, '_admin'); META = os.path.join(ADM, 'meta.json'); LOG = os.path.join(ADM, 'log.jsonl')
AREAS = ('sfw', 'nsfw'); KINDS = ('emojis', 'gifs', 'stx', 'fxstx', 'wallpapers', 'ringtones', 'notifications'); SECS = ('ames', 'users')   # fxstx (2026-12-22): sound stickers, 2-12 s
RATINGS = ['G', 'PG', 'PG-13', 'R', 'NC-17', 'X', 'XXX']; WALL = RATINGS.index('R')
SEG = re.compile(r'^[a-z0-9][a-z0-9_-]{0,60}$'); FN = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$')
MIME = {'.webp': 'image/webp', '.png': 'image/png', '.gif': 'image/gif', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
        '.mp3': 'audio/mpeg', '.ogg': 'audio/ogg', '.wav': 'audio/wav'}
THUMB_MAX = 160000
IMG_KINDS = ('emojis', 'gifs', 'stx', 'wallpapers'); SND_KINDS = ('ringtones', 'notifications', 'fxstx')
CAP = {'emojis': 256 * 1024, 'gifs': 8 << 20, 'stx': 1 << 20, 'wallpapers': 10 << 20, 'ringtones': 2 << 20, 'notifications': 512 * 1024, 'fxstx': 1 << 20}
UP = os.path.join(ADM, 'up')
HOLD = os.path.join(M, '_holding'); HOLD_DIRS = {'hold': HOLD, 'hold/rejected': os.path.join(HOLD, 'rejected')}
HOLD_CAP = 10 << 20


def is_hold_dir(p): return str(p or '').strip('/') in HOLD_DIRS


def hold_file(p):
    p = str(p or '').strip('/'); d, _, n = p.rpartition('/')
    if d in HOLD_DIRS and FN.match(n) and os.path.splitext(n)[1].lower() in MIME: return d, n
    return None


def hold_rec(d, n, meta):
    full = os.path.join(HOLD_DIRS[d], n); stem = os.path.splitext(n)[0]; m = meta.get(stem, {})
    try: size = os.path.getsize(full)
    except OSError: size = 0
    return {'file': d + '/' + n, 'id': stem, 'name': m.get('name', ''), 'keywords': '', 'group': m.get('group', ''), 'size': size,
            'rating': m.get('rating', ''), 'flag': bool(m.get('flag')), 'note': m.get('note', ''), 'kind': m.get('kind', ''),
            'ext': os.path.splitext(n)[1].lower(), 'hold': True, '_full': full}


def hold_thumb(rec):
    full = rec.pop('_full')
    if rec['size'] and rec['size'] <= THUMB_MAX and MIME.get(rec['ext'], '').startswith('image/'):
        with open(full, 'rb') as f: rec['thumb'] = 'data:' + MIME[rec['ext']] + ';base64,' + base64.b64encode(f.read()).decode()
    return rec


def uniq(d, fn):
    stem, ext = os.path.splitext(fn); n = 2
    while os.path.exists(os.path.join(d, fn)): fn = '%s-%d%s' % (stem, n, ext); n += 1
    return fn


def hold_list(req):
    d = str(req.get('path')).strip('/'); q = str(req.get('q') or '').strip().lower()[:80]
    per = max(1, min(int(req.get('per') or 120), 300)); page = max(0, int(req.get('page') or 0))
    os.makedirs(HOLD_DIRS[d], exist_ok=True); meta = jread(META, {})
    recs = [hold_rec(d, n, meta) for n in files_in(HOLD_DIRS[d])]
    if req.get('flagged'): recs = [r for r in recs if r['flag']]
    if q: recs = [r for r in recs if q in (r['name'] + ' ' + r['note'] + ' ' + r['id']).lower()]
    total = len(recs); recs = [hold_thumb(r) for r in recs[page * per:(page + 1) * per]]
    for r in recs: r.pop('_full', None)
    out({'ok': True, 'path': d, 'total': total, 'page': page, 'per': per, 'items': recs})


def hold_set(req, d, n):
    meta = jread(META, {}); stem = os.path.splitext(n)[0]; m = dict(meta.get(stem, {})); before = dict(m)
    if 'name' in req:
        v = re.sub(r'\s+', ' ', str(req.get('name') or '')).strip()[:120]
        if v: m['name'] = v
    if 'note' in req: m['note'] = str(req.get('note') or '').strip()[:300]
    if 'flag' in req: m['flag'] = bool(req.get('flag'))
    if 'rating' in req:
        r = str(req.get('rating') or '').upper().strip()
        if r and r not in RATINGS: bad('bad_rating')
        if r: m['rating'] = r
    if 'kind' in req:
        k = str(req.get('kind') or '')
        if k and k not in KINDS: bad('bad_kind')
        m['kind'] = k
    if 'group' in req:
        g = re.sub(r'[^a-z0-9-]+', '-', str(req.get('group') or '').lower()).strip('-')[:60]
        m['group'] = g
    m['file'] = d + '/' + n; meta[stem] = m; jwrite(META, meta)
    log('hold-set', d + '/' + n, {k: before.get(k) for k in ('name', 'rating', 'kind', 'group')}, {k: m.get(k) for k in ('name', 'rating', 'kind', 'group')})
    r = hold_thumb(hold_rec(d, n, meta)); out({'ok': True, 'item': r, 'moved': False})


def go_live(d, n, dest):
    meta = jread(META, {}); stem = os.path.splitext(n)[0]; m = dict(meta.get(stem, {}))
    miss = [w for w, k in (('a name', 'name'), ('a rating', 'rating')) if not m.get(k)]
    if miss: bad('needs_tags', why='Give it ' + ' and '.join(miss) + ' first - it stays in HOLDING.')
    ri = RATINGS.index(m['rating']); area, kind = dest[0], dest[1]
    if area == 'sfw' and ri > WALL: bad('above_r', why='Rated ' + m['rating'] + ' - it can only go to NSFW (18+).')
    if area == 'nsfw' and ri <= WALL: bad('below_r', why='Rated ' + m['rating'] + ' - it goes to SFW, not 18+.')
    ext = os.path.splitext(n)[1].lower()
    if (kind in IMG_KINDS) != (ext in ('.gif', '.png', '.jpg', '.jpeg', '.webp')): bad('bad_type', why='A picture goes to Emoji / GIF / STX / Wallpaper; a sound to Audio.')
    src = os.path.join(HOLD_DIRS[d], n)
    if os.path.getsize(src) > CAP[kind]: bad('too_big', cap=CAP[kind])
    dd = os.path.join(M, *dest); os.makedirs(dd, exist_ok=True); fn = uniq(dd, n)
    os.rename(src, os.path.join(dd, fn))
    m['file'] = '/'.join(dest + [fn]); m['kind'] = kind; m['live_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    meta.pop(stem, None); meta[os.path.splitext(fn)[0]] = m; jwrite(META, meta)
    log('live', d + '/' + n, None, m['file'])
    out({'ok': True, 'file': m['file']})


def pull_back(a, dest_d):
    src = os.path.join(M, *a); n = a[-1]
    if not os.path.isfile(src): bad('not_found')
    ix = load_idx(a[0], a[1], a[2]); rel = '/'.join(a[3:]); it = None
    if ix:
        for x in ix['items']:
            if x.get('file') == rel: it = x; break
    meta = jread(META, {}); rec = item_of(a, meta, {})
    os.makedirs(HOLD_DIRS[dest_d], exist_ok=True); fn = uniq(HOLD_DIRS[dest_d], n)
    os.rename(src, os.path.join(HOLD_DIRS[dest_d], fn))
    if it is not None:
        ix['items'] = [x for x in ix['items'] if x is not it]; ix['count'] = len(ix['items']); jwrite(idx_path(a[0], a[1], a[2]), ix)
    m = dict(meta.pop(rec['id'], {})); m.setdefault('name', rec['name']); m['kind'] = a[1]; m['group'] = a[3] if len(a) == 5 else ''
    if rec['rating']: m['rating'] = rec['rating']
    m['file'] = dest_d + '/' + fn; meta[os.path.splitext(fn)[0]] = m; jwrite(META, meta)
    log('pull-back', '/'.join(a), None, m['file'])
    out({'ok': True, 'file': m['file']})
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
    for d in HOLD_DIRS.values(): os.makedirs(d, exist_ok=True)
    hold = {'count': len(files_in(HOLD)), 'rejected': len(files_in(HOLD_DIRS['hold/rejected']))}
    out({'ok': True, 'hold': hold, 'nodes': nodes, 'ratings': RATINGS, 'wall': 'R', 'flagged': flagged})


def op_list(req):
    if is_hold_dir(req.get('path')): return hold_list(req)
    p = str(req.get('path') or '').strip('/')
    if p == 'all' or (p.count('/') == 1 and p.split('/')[0] in AREAS and p.split('/')[1] in KINDS): return wide_list(req, p)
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


def wide_list(req, p):
    """'all' (filtered by kinds / areas) or 'area/kind' (every section and folder of that kind)."""
    if p == 'all':
        kinds = [k for k in (req.get('kinds') or KINDS) if k in KINDS]; areas = [x for x in (req.get('areas') or AREAS) if x in AREAS]
    else:
        areas, kinds = [p.split('/')[0]], [p.split('/')[1]]
    q = str(req.get('q') or '').strip().lower()[:80]; flagged = bool(req.get('flagged'))
    per = max(1, min(int(req.get('per') or 300), 300)); page = max(0, int(req.get('page') or 0))
    meta = jread(META, {}); cache = {}; recs = []
    for area in areas:
        for kind in kinds:
            for sec in SECS:
                base = os.path.join(M, area, kind, sec)
                if not os.path.isdir(base): continue
                dirs = [(base, [area, kind, sec])] + [(os.path.join(base, g), [area, kind, sec, g]) for g in sorted(os.listdir(base)) if SEG.match(g) and os.path.isdir(os.path.join(base, g))]
                for dd, aa in dirs:
                    for n in files_in(dd):
                        r = item_of(aa + [n], meta, cache)
                        if flagged and not r['flag']: continue
                        if q and q not in (r['name'] + ' ' + r['keywords'] + ' ' + r['note'] + ' ' + r['id']).lower(): continue
                        recs.append(r)
    total = len(recs); recs = [thumb(r) for r in recs[page * per:(page + 1) * per]]
    out({'ok': True, 'path': p, 'total': total, 'page': page, 'per': per, 'items': recs})


def op_get(req):
    hf = hold_file(req.get('file'))
    a = [hf[0], hf[1]] if hf else split_file(req.get('file')); p = os.path.join(HOLD_DIRS[hf[0]], hf[1]) if hf else os.path.join(M, *a)
    if not os.path.isfile(p): bad('not_found')
    if os.path.getsize(p) > 20 * 1024 * 1024: bad('too_big')
    with open(p, 'rb') as f: data = f.read()
    out({'ok': True, 'file': '/'.join(a), 'mime': MIME[os.path.splitext(p)[1].lower()], 'data': base64.b64encode(data).decode()})


def relocate(a, dest, meta, rating_idx):
    """Move file a (split) into dest (split dir). Keeps index.json files right. Returns new split path."""
    src = os.path.join(M, *a); name = a[-1]; dd = os.path.join(M, *dest); dst = os.path.join(dd, name)
    if dest[0] == 'sfw' and rating_idx is not None and rating_idx > WALL: bad('above_r', why='Rated above R - it has to stay behind the 18+ wall.')
    if dest[0] == 'sfw' and a[0] == 'nsfw' and rating_idx is None: bad('rate_first', why='Give it a rating of R or under before it leaves 18+.')
    if dest[1] != a[1]:   # 2026-12-23: a kind can change (wrong place) - a picture stays a picture, a sound a sound
        pic = os.path.splitext(a[-1])[1].lower() in ('.gif', '.png', '.jpg', '.jpeg', '.webp')
        if (dest[1] in IMG_KINDS) != pic: bad('kind_change', why='A picture can only go to Emoji / GIF / STX / Wallpaper, a sound to FX-STX / Ringtones / Message tones.')
        if os.path.getsize(os.path.join(M, *a)) > CAP[dest[1]]: bad('too_big', cap=CAP[dest[1]])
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
    hf = hold_file(req.get('file'))
    if hf: return hold_set(req, *hf)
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
    hf = hold_file(req.get('file')); to = str(req.get('to') or '').strip('/')
    if hf:
        if not os.path.isfile(os.path.join(HOLD_DIRS[hf[0]], hf[1])): bad('not_found')
        if to in HOLD_DIRS:   # holding <-> rejected
            fn = uniq(HOLD_DIRS[to], hf[1]); os.makedirs(HOLD_DIRS[to], exist_ok=True); os.rename(os.path.join(HOLD_DIRS[hf[0]], hf[1]), os.path.join(HOLD_DIRS[to], fn))
            meta = jread(META, {}); st = os.path.splitext(hf[1])[0]; m = meta.pop(st, {}); m['file'] = to + '/' + fn; meta[os.path.splitext(fn)[0]] = m; jwrite(META, meta)
            log('move', hf[0] + '/' + hf[1], None, to + '/' + fn); out({'ok': True, 'file': to + '/' + fn})
        return go_live(hf[0], hf[1], split_dir(to))
    if to in HOLD_DIRS: return pull_back(split_file(req.get('file')), to)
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
    hold = is_hold_dir(req.get('path'))
    a = [str(req.get('path')).strip('/')] if hold else split_dir(req.get('path')); kind = None if hold else a[1]
    upid = str(req.get('upid') or '')
    if not re.match(r'^[a-f0-9]{16,40}$', upid): bad('bad_upload')
    part = int(req.get('part') or 0); parts = int(req.get('parts') or 0)
    if not 1 <= part <= parts <= 12: bad('bad_upload')
    os.makedirs(UP, exist_ok=True); tmp = os.path.join(UP, upid)
    have = os.path.getsize(tmp) if os.path.exists(tmp) else 0
    if part == 1 and have: os.remove(tmp); have = 0
    try: chunk = base64.b64decode(str(req.get('data') or ''), validate=True)
    except Exception: bad('bad_upload')
    cap = HOLD_CAP if hold else CAP[kind]
    if have + len(chunk) > cap: os.path.exists(tmp) and os.remove(tmp); bad('too_big', cap=cap)
    with open(tmp, 'ab') as f: f.write(chunk)
    if part < parts: out({'ok': True, 'part': part})
    with open(tmp, 'rb') as f: data = f.read()
    os.remove(tmp)
    ext = sniff(data)
    if not ext or (not hold and (kind in IMG_KINDS) != (ext in ('.gif', '.png', '.jpg', '.webp'))): bad('bad_type', why='Pictures: GIF, PNG, JPG, WebP. Sounds: MP3, OGG, WAV.')
    data = strip_meta(data, ext)
    r = str(req.get('rating') or '').upper(); ri = RATINGS.index(r) if r in RATINGS else None
    if not hold and ri is not None and ri > WALL and a[0] == 'sfw': a = ['nsfw'] + a[1:]
    stem = re.sub(r'[^a-z0-9]+', '-', os.path.splitext(str(req.get('name') or 'item'))[0].lower()).strip('-')[:60] or 'item'
    d = HOLD_DIRS[a[0]] if hold else os.path.join(M, *a); os.makedirs(d, exist_ok=True); fn = stem + ext; n = 2
    while os.path.exists(os.path.join(d, fn)): fn = '%s-%d%s' % (stem, n, ext); n += 1
    with open(os.path.join(d, fn), 'wb') as f: f.write(data)
    meta = jread(META, {}); iid = os.path.splitext(fn)[0]
    nice = re.sub(r'\s+', ' ', os.path.splitext(str(req.get('name') or fn))[0].replace('_', ' ').replace('-', ' ')).strip()[:120]
    meta[iid] = {'name': nice or iid, 'file': '/'.join(a + [fn]), 'at': time.strftime('%Y-%m-%d %H:%M:%S'), 'sha256': hashlib.sha256(data).hexdigest()}
    if r in RATINGS: meta[iid]['rating'] = r
    jwrite(META, meta)
    log('put', '/'.join(a + [fn]), None, {'size': len(data), 'rating': r or None})
    if hold:
        meta[iid]['file'] = a[0] + '/' + fn; meta[iid]['name'] = ''   # HOLDING: the description is given by staff
        if ext in ('.mp3', '.ogg', '.wav'): meta[iid]['kind'] = 'ringtones'
        elif ext == '.gif': meta[iid]['kind'] = 'gifs'
        jwrite(META, meta); r = hold_thumb(hold_rec(a[0], fn, meta)); out({'ok': True, 'item': r})
    out({'ok': True, 'item': thumb(item_of(a + [fn], meta, {}))})


PUB = os.path.join(ADM, 'published.json')   # 2026-12-23: the live pool = what was there at the last DEPLOY
POOL_KINDS = ('gifs', 'stx', 'fxstx', 'wallpapers', 'emojis', 'ringtones', 'notifications')


def pool_scan(kind):
    """SFW and NSFW AMES items of a kind (author 2026-12-23: NSFW goes in the pool too; 18+ gate at go-live). r18 marks NSFW."""
    meta = jread(META, {}); cache = {}; items = []
    for area in AREAS:
        base = os.path.join(M, area, kind, 'ames'); dirs = [(base, [area, kind, 'ames'])]
        for g in sorted(os.listdir(base)) if os.path.isdir(base) else []:
            if SEG.match(g) and os.path.isdir(os.path.join(base, g)): dirs.append((os.path.join(base, g), [area, kind, 'ames', g]))
        for dd, aa in dirs:
            for n in files_in(dd):
                r = item_of(aa + [n], meta, cache)
                if r['flag']: continue   # flagged items stay out of the pool until staff look
                items.append({'f': r['file'], 'name': r['name'], 'group': r['group'], 'size': r['size'], 'ext': r['ext'], 'r18': area == 'nsfw'})
                if len(items) >= 10000: return items
    return items


def count_files(top):
    n = 0
    for root, _ds, fs in os.walk(top):
        n += sum(1 for f in fs if os.path.splitext(f)[1].lower() in MIME)
    return n


def op_pool(req):
    kind = str(req.get('kind') or '')
    if kind not in POOL_KINDS: bad('bad_kind')
    pub = jread(PUB, {})
    items = [i for i in (pub.get('kinds', {}).get(kind) or []) if os.path.isfile(os.path.join(M, i['f']))]
    out({'ok': True, 'kind': kind, 'items': items, 'deployed': pub.get('at', 0)})


def deploy_diff():
    pub = jread(PUB, {}).get('kinds', {}); res = {}; now = {}
    for k in POOL_KINDS:
        cur = pool_scan(k); now[k] = cur
        a = {i['f']: i for i in cur}; b = {i['f']: i for i in (pub.get(k) or [])}
        changed = sum(1 for f in a if f in b and a[f]['name'] != b[f].get('name'))
        res[k] = {'live': len(b), 'ready': len(a), 'new': len([f for f in a if f not in b]),
                  'gone': len([f for f in b if f not in a]), 'renamed': changed, 'nsfw': count_files(os.path.join(M, 'nsfw', k))}
    return res, now


def op_deploy_status(req):
    res, _ = deploy_diff(); pub = jread(PUB, {})
    out({'ok': True, 'kinds': res, 'deployed': pub.get('at', 0)})


def op_deploy(req):
    res, now = deploy_diff(); at = int(time.time())
    jwrite(PUB, {'at': at, 'kinds': now})
    log('deploy', '', {k: v['live'] for k, v in res.items()}, {k: v['ready'] for k, v in res.items()})
    out({'ok': True, 'kinds': res, 'deployed': at})


def op_drive_key(req):
    """2026-12-23: the M: drive button in AMES DEV. Puts this PC's drive key in mediaadm's keys, file access only (SFTP).
    One line per PC name; the key server's own line is never touched."""
    pub = str(req.get('pub') or '').strip()
    m = re.match(r'^ssh-ed25519 [A-Za-z0-9+/]{60,80}={0,2} (ames-media-drive-[A-Za-z0-9._-]{1,40})$', pub)
    if not m: bad('bad_key')
    sftp = '/usr/lib/openssh/sftp-server'
    if not os.path.exists(sftp): bad('no_sftp_server')
    ak = os.path.expanduser('~/.ssh/authorized_keys')
    try:
        lines = open(ak).read().splitlines()
    except OSError:
        bad('no_keys_file')
    keep = [l for l in lines if not l.rstrip().endswith(' ' + m.group(1))]
    keep.append('restrict,command="%s -u 0002" %s' % (sftp, pub))
    tmp = ak + '.tmp'
    with open(tmp, 'w') as f:
        f.write('\n'.join(keep) + '\n')
    os.chmod(tmp, 0o600); os.replace(tmp, ak)
    log('drive_key', '', '', m.group(1))
    out({'ok': True, 'user': 'mediaadm', 'root': M, 'name': m.group(1)})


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
    op = req.get('op'); fn = {'tree': op_tree, 'list': op_list, 'get': op_get, 'set': op_set, 'move': op_move, 'log': op_log, 'put': op_put, 'pool': op_pool, 'deploy_status': op_deploy_status, 'deploy': op_deploy, 'drive_key': op_drive_key}.get(op)
    if not fn: bad('bad_op')
    with open(os.path.join(ADM, 'lock'), 'a') as lk:
        fcntl.flock(lk, fcntl.LOCK_EX if op in ('set', 'move', 'put', 'deploy', 'drive_key') else fcntl.LOCK_SH)
        fn(req)


if __name__ == '__main__':
    try: main()
    except SystemExit: raise
    except Exception as e:   # never a Python trace to the caller
        out({'ok': False, 'error': 'server_error', 'detail': type(e).__name__})
