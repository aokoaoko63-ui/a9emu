"""Car definitions read from gamedata/A9-business.gdb (what upgrades and star-ups need).

A car record starts with  u64 id, string name, u64 car class, ...  Further down:  u32 stars, then per star
("tier")
    u64 blueprints the star costs (0 for the first), optional 16 bytes, u32 level count, then per level and per stat (4 stats)
    an entry  {u8 1, u64 credits, u64 0, u64 rank gain, u64 stat gain, u32 n, n x {u64 slot id, u64 part kind}}
(the slots are the import parts that level needs: kind 0 = uncommon part of that stat, 1 = rare part of that
stat and the car's class).
The record ends with  ... u8 1, u8 1, u8 blueprints that unlock the car, 8 x 0, ...
"""
import os, re, struct

HERE = os.path.dirname(os.path.abspath(__file__))
_cache = None


def _tier_header(b, p, stop):
    """(blueprints, levels, header size) when a tier starts at p.  Between the blueprints and the level count
    there is an optional 16-byte value (present on the starter car's first tier)"""
    if p + 46 > stop or b[p + 8] > 1:
        return None
    size = 29 if b[p + 8] else 13
    if b[p + size] != 1:
        return None
    bp = struct.unpack_from('<Q', b, p)[0]
    n = struct.unpack_from('<I', b, p + size - 4)[0]
    cost, zero = struct.unpack_from('<QQ', b, p + size + 1)
    if bp < 1000 and 1 <= n <= 12 and zero == 0 and 100 <= cost < 10 ** 8 and cost % 10 == 0:
        return bp, n, size
    return None


def _levels(b, start, stop, count):
    levels = []
    p = b.find(b'\x01', start, stop)
    while 0 <= p and p + 33 <= stop and len(levels) <= count:
        cost, zero, rank, gain = struct.unpack_from('<QQQQ', b, p + 1)
        if zero == 0 and 100 <= cost < 10 ** 8 and cost % 10 == 0 and 0 < rank < 2000 and gain < 5000:
            if not levels or levels[-1]['cost'] != cost:
                levels.append({'cost': cost, 'rank': [], 'slots': []})
            levels[-1]['rank'].append(rank)
            # part slots of this stat at this level: u32 count, then {u64 slot id, u64 kind (0 uncommon, 1 rare)}
            ns = struct.unpack_from('<I', b, p + 33)[0] if p + 37 <= stop else 0
            slots = []
            if 0 < ns <= 8 and p + 37 + 16 * ns <= stop:
                slots = [struct.unpack_from('<QQ', b, p + 37 + 16 * k) for k in range(ns)]
                if not all(0 < sid < 1 << 31 and kind < 4 for sid, kind in slots):
                    slots = []
            levels[-1]['slots'].append(slots)
            p = b.find(b'\x01', p + 37 + 16 * len(slots), stop)
        else:
            p = b.find(b'\x01', p + 1, stop)
    levels = levels[:count]
    while levels and len(levels) < count:           # undecoded levels: price grows ~1.4x per level
        levels.append({'cost': int(levels[-1]['cost'] * 1.4 // 100 * 100), 'rank': levels[-1]['rank'], 'slots': []})
    return levels


def load():
    """{car id: {'name', 'class', 'stars', 'bp': [blueprints per star], 'unlock': blueprints to get the car,
                 'tiers': [[{'cost': credits, 'rank': [gain per stat]}, ...levels], ...]}}"""
    global _cache
    if _cache is not None:
        return _cache
    with open(os.path.join(HERE, 'gamedata', 'A9-business.gdb'), 'rb') as f:
        b = f.read()
    import gachadb                          # the record index of the game DB
    heads = []                              # (record start, end of the name, car id, name, class, record end)
    for t, k, o, size in gachadb._index(b):
        if size < 1500:
            continue
        cid, n = struct.unpack_from('<QI', b, o)
        end = o + 12 + n
        if not (0 < cid < 5000 and 1 <= n <= 64):      # 1: Apollo "N"
            continue
        cls = struct.unpack_from('<Q', b, end)[0]
        if cls <= 6:
            heads.append((o, end, cid, b[o + 12:end].decode('latin1'), cls, o + size))
    cars = {}
    for start, end, cid, name, cls, stop in heads:
        # first tier: u32 stars right before a tier header with 0 blueprints
        first = None
        for p in range(end, min(stop, end + 1500)):
            h = _tier_header(b, p, stop)
            if h and h[0] == 0 and 1 <= struct.unpack_from('<I', b, p - 4)[0] <= 6:
                first = p; break
        if first is None:
            continue
        stars = struct.unpack_from('<I', b, first - 4)[0]
        starts = [first]; p = first + _tier_header(b, first, stop)[2]
        while len(starts) < stars and p < stop:
            h = _tier_header(b, p, stop)
            if h:
                starts.append(p); p += h[2]
            else:
                p += 1
        if len(starts) != stars:
            continue
        tiers = []; bps = []
        for k, s in enumerate(starts):
            bp, n, size = _tier_header(b, s, stop)
            tiers.append(_levels(b, s + size, starts[k + 1] if k + 1 < stars else stop, n)); bps.append(bp)
        if not all(tiers):
            continue
        m = re.search(rb'\x01\x01(.)\x00{7,8}\x01\x00', b[starts[-1]:stop], re.S)
        q = end + 17 + 16                   # class, 9 x 0, year, a key, then u32 count + keys, then the ranks
        nk = struct.unpack_from('<I', b, q)[0]
        rank = struct.unpack_from('<Q', b, q + 4 + 8 * nk)[0] if nk < 16 else 0
        # behind the five ranks, per stat: three import-part kinds {u64 rank gain, u64 stat gain, u8 1, u64 credits
        # to install, u64 0} (uncommon, rare, epic), then two u64
        parts = []
        pp = q + 4 + 8 * nk + 40
        try:
            for _ in range(4):
                row = []
                for _ in range(3):
                    prank, pgain = struct.unpack_from('<QQ', b, pp)
                    if b[pp + 16] != 1:
                        raise ValueError
                    row.append({'rank': prank, 'cost': struct.unpack_from('<Q', b, pp + 17)[0]})
                    pp += 33
                parts.append(row); pp += 16
            if not all(0 < x['rank'] < 500 and 0 < x['cost'] < 10 ** 7 for row in parts for x in row):
                parts = []
        except (ValueError, struct.error, IndexError):
            parts = []
        # garage value ("garage level points"), five floats right before the record's first "where to get" text:
        # value of an installed uncommon / rare / epic part, value of one blueprint, value of one credit spent on
        # upgrades.  Checked against the client: Z4 424.14 per blueprint (unlock 5 = +2120, star 8 = +3393,
        # star 45 = +19086), part +307, upgrade for 6500 credits = +343.
        value = None
        w = b.find(b'STR_WHERE_TO', starts[-1], stop)
        if w > 0:
            f5 = struct.unpack_from('<5f', b, w - 32)
            if all(0 <= x < 1e7 for x in f5) and 0 < f5[4] < 1 and f5[3] > 0:
                value = {'parts': list(f5[:3]), 'bp': f5[3], 'credit': f5[4]}
        # trade coins ("dust") for one card: a u64 triple {x, 5x, 10x} in the record; x is what the client offers
        # for one blueprint (Lancer 10, checked in game)
        trade = None
        for j in range(end, stop - 24):
            x, y, z = struct.unpack_from('<QQQ', b, j)
            if 0 < x < 1000 and y == 5 * x and z == 10 * x:
                trade = [x, y, z]; break
        if cid not in cars:
            cars[cid] = {'name': name, 'class': cls, 'stars': stars, 'bp': bps, 'tiers': tiers,
                         'rank': rank if 0 < rank < 10000 else 0,       # rank of the stock car
                         'value': value,
                         'trade': trade,
                         'parts': parts,        # [stat][part kind] -> {'rank': gain, 'cost': credits}
                         'unlock': m.group(1)[0] if m else 0}
    _cache = cars
    return cars


def unlocked_levels(car_id, stars):
    """how many upgrade levels per stat a car with that many stars may have (0 when the car is unknown)"""
    car = load().get(car_id)
    return sum(len(t) for t in car['tiers'][:max(1, stars)]) if car else 0


def level_info(car_id, level):
    """{'cost', 'rank'} of upgrade level `level` (0-based, counted through all tiers) or None"""
    car = load().get(car_id)
    if not car:
        return None
    flat = [lv for t in car['tiers'] for lv in t]
    return flat[level] if 0 <= level < len(flat) else None


def max_rank_gain(car_id, stars):
    """rank the upgrades of the first `stars` stars add in total"""
    car = load().get(car_id)
    return sum(sum(lv['rank']) for t in car['tiers'][:stars] for lv in t) if car else 0


if __name__ == '__main__':
    cars = load()
    print(len(cars), 'cars')
    for cid in (37, 10, 14, 11, 38, 34, 8, 290):
        c = cars.get(cid)
        print(cid, c and (c['name'], 'class', c['class'], 'stars', c['stars'], 'bp', c['bp'], 'unlock', c['unlock'],
                          [[lv['cost'] for lv in t] for t in c['tiers']]))


def max_rank(car_id, stars):
    """best rank the car can reach with that many stars (0 when unknown)"""
    car = load().get(car_id)
    return car['rank'] + max_rank_gain(car_id, stars) if car and car['rank'] else 0


def slot_info(car_id, slot_id):
    """(stat, level index counted through all stars, part kind) of an import-part slot of that car, or None"""
    car = load().get(car_id)
    if not car:
        return None
    level = 0
    for t in car['tiers']:
        for lv in t:
            for stat, slots in enumerate(lv.get('slots', [])):
                for sid, kind in slots:
                    if sid == slot_id:
                        return stat, level, kind
            level += 1
    return None


def level_slots(car_id, level, stat):
    """slot ids the upgrade to `level` + 1 of that stat needs"""
    info = level_info(car_id, level)
    slots = info.get('slots', []) if info else []
    return [sid for sid, kind in slots[stat]] if stat < len(slots) else []


def part_info(car_id, stat, kind):
    """{'rank', 'cost'} of installing an import part of that kind (0 uncommon, 1 rare, 2 epic) or None"""
    car = load().get(car_id)
    try:
        return car['parts'][stat][kind]
    except (TypeError, IndexError, KeyError):
        return None


_parts_cache = None
PART_RECORD_TYPES = (0xd9a4a553, 0xfd4a6863)     # {u64 part id, u64 slot, brand ref}: body kits, rims, tires


def custom_parts():
    """{car id: [part ids]} - the customization parts a car can have (body kits, hoods, wings, rims, tires).  The
    car's record holds them as u32 n + n refs to part records; only a dozen cars of this version have any."""
    global _parts_cache
    if _parts_cache is not None:
        return _parts_cache
    import gachadb
    with open(os.path.join(HERE, 'gamedata', 'A9-business.gdb'), 'rb') as f:
        b = f.read()
    idx = gachadb._index(b)
    parts_at = {}                                # keys are not unique across record types and a few parts are
    small = {}                                   # filed under other types (Senna: 4 under the car type, Grand
    for t, k, o, s in idx:                       # Sport: 1 under 0x649cdc96) - those are 24-byte records
        if t in PART_RECORD_TYPES:
            parts_at[k] = o
        elif s == 24:
            small.setdefault(k, o)
    out = {}
    for t, k, o, s in idx:
        if t != 0x9d4095a:                       # car records
            continue
        cid = struct.unpack_from('<Q', b, o)[0]
        for i in range(o, o + s - 12):
            n = struct.unpack_from('<I', b, i)[0]
            if not 2 <= n <= 300 or i + 4 + 8 * n > o + s:
                continue
            refs = struct.unpack_from('<%dQ' % n, b, i + 4)
            real = sum(r in parts_at for r in refs)
            if real * 4 >= n * 3 and all(r in parts_at or r in small for r in refs):
                out[cid] = sorted({struct.unpack_from('<Q', b, parts_at.get(r, small.get(r)))[0] for r in refs})
                break
    _parts_cache = out
    return out
