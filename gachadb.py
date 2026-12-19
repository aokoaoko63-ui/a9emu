"""Card packs ("gacha boxes") read from gamedata/A9-business.gdb.

The game DB ends with an index of its records: 32-byte entries {u64 type, u64 key, u64 offset, u64 size}.

A pack record:  u64 ?, u64 gacha id, u64 order, string title, string description, then slots
    slot = {u64 1, u64 1, u64 key of a reward pool, 19 x float}
        the floats are what the drop-rate popup shows (chance per reward category: 0..3 blueprints by car class,
        4..6 upgrade parts by rarity, 7 credits, 8 tokens); slots whose pool is empty are unused
    free ("retention") pack: 2 slots, then u64 minutes between two free packs (240)
    premium pack:            3 slots (main pool, pool of the guaranteed card, unused), then u64 5 (packs in a bulk
                             buy: its last card comes from the second pool), 3 bytes, float 0.05, ...
The premium pack's price is not in the DB: the shop takes it from the server's offline store
(product "gacha_gl_prem_<garage level>", see business.load_client_config).
A reward pool:  u8 1, u8 1, u32 count, entries {u8 1, u8 kind, ...}
    kind 0  car blueprints   u64 car, u64 amount, u64 weight, 3 x 0
    kind 2  currency         u64 currency (0 credits, 1 tokens), u64 amount, u64 weight, 3 x 0
    kind 5  upgrade part     u8 1, u8 form, u64 stat [, u64 car class when form = 1], u64 amount, u64 weight, 3 x 0
    kind 7  wildcard bps     u64 car class, u64 tier (star), u64 amount, u64 weight, 3 x 0   (sponsor packs)
The weights of a pool add up to 100000, so they are the chances themselves.

There is one free and one premium pack per garage level (by rising "order": free 8..14, 29, 90..99; premium 1..7, 30, 80..89;
the gacha ids of one level are neighbours: premium 7, free 8, ad pack 9, then 11, 12, 16 ...): this is how the chances change as the garage grows.
"""
import os, struct, random

HERE = os.path.dirname(os.path.abspath(__file__))
TYPE_RETENTION, TYPE_PREMIUM = 0, 1          # BuyGachaBox "type"
BLUEPRINTS, CURRENCY, PART, WILDCARD = 0, 2, 5, 7     # reward kinds of a pool
_cache = None


def _index(b):
    mark = bytes.fromhex('9af9683b00000000')            # the most common record type
    first = b.find(mark)
    while first >= 0 and b[first + 32:first + 40] != mark:
        first = b.find(mark, first + 1)
    if first < 0:
        return []

    def ok(p):
        if p < 0 or p + 32 > len(b):
            return False
        t, k, o, s = struct.unpack_from('<QQQQ', b, p)
        return 0 < t <= 0xffffffff and o + s <= len(b)
    start = first
    while ok(start - 32):
        start -= 32
    end = first
    while ok(end):
        end += 32
    return [struct.unpack_from('<QQQQ', b, p) for p in range(start, end, 32)]


def _pool(d):
    if len(d) < 6 or d[0] != 1:
        return []
    n = struct.unpack_from('<I', d, 2)[0]
    out = []; p = 6
    for _ in range(n):
        if p + 2 > len(d) or d[p] != 1:
            break
        kind = d[p + 1]; p += 2
        if kind in (BLUEPRINTS, CURRENCY):
            what, amount, weight = struct.unpack_from('<QQQ', d, p); p += 27
            out.append({'kind': kind, 'id': what, 'amount': amount, 'weight': weight})
        elif kind == PART:
            form = d[p + 1]; p += 2
            stat = struct.unpack_from('<Q', d, p)[0]; p += 8
            cls = None
            if form == 1:
                cls = struct.unpack_from('<Q', d, p)[0]; p += 8
            amount, weight = struct.unpack_from('<QQ', d, p); p += 19
            out.append({'kind': kind, 'stat': stat, 'class': cls, 'amount': amount, 'weight': weight})
        elif kind == WILDCARD:
            cls, tier, amount, weight = struct.unpack_from('<QQQQ', d, p); p += 35
            out.append({'kind': kind, 'class': cls, 'tier': tier, 'amount': amount, 'weight': weight})
        else:
            break                           # a reward kind this parser does not know: keep what was read
    return out


def load():
    """{'retention': [pack per garage level], 'premium': [...]},  pack = {'id', 'pools': [[reward, ...], ...],
    'minutes' (free pack) / 'bulk' (premium: packs in a bulk buy)}"""
    global _cache
    if _cache is not None:
        return _cache
    with open(os.path.join(HERE, 'gamedata', 'A9-business.gdb'), 'rb') as f:
        b = f.read()
    idx = _index(b)
    blobs = {k: (o, s) for t, k, o, s in idx}
    packs = {'retention': {}, 'premium': {}, 'sponsor': {}}
    for t, k, o, s in idx:
        if not 280 <= s <= 422:
            continue
        d = b[o:o + s]
        n = struct.unpack_from('<I', d, 24)[0]
        title = d[28:28 + n]
        name = {b'STR_SHOP_NAME_CARDPACK_RETENTION': 'retention', b'STR_SHOP_NAME_CARDPACK_PREMIUM': 'premium',
                b'STR_GACHA_SPONSORSHIP_DAILY': 'sponsor'}.get(title)
        if not name or (name == 'retention' and s != 302) or (name == 'premium' and s != 422):
            continue
        gid, order = struct.unpack_from('<QQ', d, 8)
        p = 28 + n
        p += 4 + struct.unpack_from('<I', d, p)[0]
        pools = []
        while p + 100 <= len(d):
            a, c, ref = struct.unpack_from('<QQQ', d, p)
            if a != 1 or c != 1 or ref not in blobs:
                break
            po, ps = blobs[ref]
            pools.append(_pool(b[po:po + ps]))
            p += 100
        pack = {'id': gid, 'order': order, 'pools': pools}
        if name == 'sponsor':
            pass
        elif name == 'retention':
            pack['minutes'] = struct.unpack_from('<Q', d, p)[0] if p + 8 <= len(d) else 240
        else:
            pack['bulk'] = struct.unpack_from('<Q', d, p)[0] if p + 8 <= len(d) else 5
        packs[name][order] = pack
    # every shop pack has plain twins with the same contents and the same "order" number
    # (STR_GACHA_BOX_TITLE_3641 / 3649 / 3657, 286 bytes; premium also a 292-byte copy)
    twins = {}
    for t, k, o, s in idx:
        if s not in (286, 292):
            continue
        d = b[o:o + s]
        n = struct.unpack_from('<I', d, 24)[0]
        title = d[28:28 + n]
        kind = {b'STR_GACHA_BOX_TITLE_3641': 'premium', b'STR_GACHA_BOX_TITLE_3649': 'retention',
                b'STR_SHOP_NAME_CARDPACK_PREMIUM': 'premium2'}.get(title)
        if kind:
            gid, order = struct.unpack_from('<QQ', d, 8)
            twins[(kind, order)] = gid
    for name in ('retention', 'premium'):
        for order, pack in packs[name].items():
            pack['twin'] = twins.get((name, order))
            pack['twin2'] = twins.get((name + '2', order))
    try:                                    # progression premium 1..60, partagee avec le Legend Store
        import garage60
        if garage60.enabled():
            _cache = {name: [v[g] for g in sorted(v)] for name, v in packs.items()}
            _cache['premium'], _cache['retention'] = garage60.server_packs(_cache)
            return _cache
    except Exception as e:
        print('garage60: packs progressifs non charges', repr(e))

    _cache = {name: [v[g] for g in sorted(v)] for name, v in packs.items()}
    return _cache


_by_id = None


def pack_by_id(gacha_id):
    """any pack of the game DB (career map packs, bundles ...): {'id', 'title', 'pools': [...]} or None"""
    global _by_id
    if _by_id is None:
        with open(os.path.join(HERE, 'gamedata', 'A9-business.gdb'), 'rb') as f:
            b = f.read()
        idx = _index(b)
        blobs = {k: (o, s) for t, k, o, s in idx}
        _by_id = {}
        for t, k, o, s in idx:
            if not 200 <= s <= 2000:
                continue
            d = b[o:o + s]
            n = struct.unpack_from('<I', d, 24)[0]
            if not 8 <= n <= 80 or d[28:32] != b'STR_':
                continue
            p = 28 + n
            n2 = struct.unpack_from('<I', d, p)[0]
            if not d[p + 4:p + 4 + n2].startswith(b'STR_GACHA_BOX_DESCRIPTION'):
                continue
            p += 4 + n2
            pools = []
            while p + 100 <= len(d):
                a, c, ref = struct.unpack_from('<QQQ', d, p)
                if not (0 < a <= 20 and a <= c <= 20) or ref not in blobs:
                    break
                po, ps = blobs[ref]
                pool = _pool(b[po:po + ps])
                if pool:
                    pools.append({'min': a, 'max': c, 'rewards': pool})
                p += 100
            gid = struct.unpack_from('<Q', d, 8)[0]
            if pools and gid not in _by_id:
                _by_id[gid] = {'id': gid, 'title': d[28:28 + n].decode('latin1'), 'slots': pools}
    return _by_id.get(gacha_id)


def open_pack(pack, rng=random):
    """rewards of one pack found with pack_by_id: every slot gives its number of cards"""
    out = []
    for slot in pack['slots']:
        for _ in range(rng.randint(slot['min'], slot['max'])):
            out.append(roll(slot['rewards'], rng))
    return out


def pack_for(box_type, garage_level):
    lst = load()[{TYPE_RETENTION: 'retention', TYPE_PREMIUM: 'premium'}.get(box_type, box_type)]
    if not lst:
        return None
    return lst[max(0, min(garage_level, len(lst)) - 1)]


def roll(pool, rng=random):
    """one reward of a pool, by weight"""
    total = sum(r['weight'] for r in pool)
    x = rng.random() * total
    for r in pool:
        x -= r['weight']
        if x < 0:
            return r
    return pool[-1]


if __name__ == '__main__':
    db = load()
    for name, lst in db.items():
        print(name, len(lst), 'packs')
        for level, p in enumerate(lst, 1):
            kinds = {}
            for r in p['pools'][0]:
                key = {0: 'bp', 2: 'cur', 5: 'part', 7: 'wild'}[r['kind']]
                kinds[key] = kinds.get(key, 0) + r['weight']
            cars = sorted({r['id'] for r in p['pools'][0] if r['kind'] == 0})
            print('  level %2d id %3d pools %s %s %s cars %s' % (level, p['id'], [len(x) for x in p['pools']],
                  kinds, p.get('minutes', p.get('bulk')), cars[:12]))
