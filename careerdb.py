"""Career rules read from gamedata/A9-business.gdb.

The DB is one binary archive (same serializer as the profile): u64 integers, u32 list counts, u32-length strings.
Only the parts the emulator needs are decoded, found by structure rather than by a full schema:

  chapter: u64 id, u64 order, string name, u32 season count, seasons...
  season:  u64 id, u64 order, string name, u32 event count, events..., (26 zero bytes), unlock requirements:
           u32 count, each {u8 1, u8 3, u64 event id, u64 season id} = "that event must be completed"
  event (variable length), offsets from its start:
           +0 id, +8 track, +16 race type, +24 date, +32 u8 1, +33 recommended rank, +41 u64, +49 two floats,
           +57 u64, +65 u64, +73 position needed for the main goal, ... later: u64 race config id,
           u64 season flags needed to enter, u64 recommended rank again, u64 score, ...,
           credits for places 1-4 (four u64) and four more u64 right at the end of the record.
"""
import os, re, struct, json

HERE = os.path.dirname(os.path.abspath(__file__))
START, END = 21000, 368620          # career section of the 4.7.0d database
_cache = None


def _load():
    with open(os.path.join(HERE, 'gamedata', 'A9-business.gdb'), 'rb') as f:
        return f.read()


def _names(b):
    out = []
    for m in re.finditer(rb'[\x03-\x40]\x00\x00\x00([A-Za-z0-9][ -~]{2,60})', b[START:END]):
        o = m.start() + START
        n = struct.unpack_from('<I', b, o)[0]
        s = b[o + 4:o + 4 + n]
        if len(s) == n and all(32 <= c < 127 for c in s):
            out.append((o, s.decode()))
    return out


def _event_starts(b, lo, hi, relaxed=False):
    """offsets of event records inside a season body.  relaxed: also records with a 0 float / pass position 0
    (the special seasons - Heatwave, European Season, The New Breed, Greenland - use those)"""
    out = []
    p = lo
    u64 = lambda o: struct.unpack_from('<Q', b, o)[0]
    lo_f = 0.0 if relaxed else 1e-9
    while p + 81 <= hi:
        if b[p + 32] == 1 and u64(p) < 20000 and u64(p + 8) < 5000 and u64(p + 16) < 64 and 50 <= u64(p + 33) < 20000:
            f1, f2 = struct.unpack_from('<ff', b, p + 49)
            if u64(p + 24) >> 40 == 0x257 and (relaxed or (lo_f <= f1 <= 1.0 and lo_f <= f2 <= 1.0
                                                         and 1 <= u64(p + 73) <= 8)):
                out.append(p); p += 81; continue
        p += 1
    return out


def _flags(b, p, end, rank):
    """goal list of an event -> ([{'id': flag id, 'conditions': [(type, args...)]}], season flags needed) or None.
    Sits 10 bytes after the second date of the record:
        u32 flag count, per flag {u32 condition count, conditions, u64 flag id}, u64 flags needed, u64 rank (again)
        condition = u8 1, u8 type, then  type 0: u8 must_pass   (1 = finish at the event's pass position or better)
                                         type 1: u64 position   (finish at this position or better)
                                         type 2: u64 stat id, u64 ?, u64 amount (race statistic >= amount)
                                         type 3: u64 car class (3 D, 2 C, 1 B, 0 A, 4 S)
                                         type 4: u64 car id   (the race must be driven with that car)"""
    u32 = lambda o: struct.unpack_from('<I', b, o)[0]
    u64 = lambda o: struct.unpack_from('<Q', b, o)[0]
    # the list sits 10 bytes behind the record's second date (u64 with 0x257 in its top bits); it is followed by
    # {u64 flags needed, u64 a rank} - that rank is often NOT the event's own one, so it is only a fallback check
    # when the anchor is missing: then every offset is tried and the event's rank must follow
    anchored = []
    for q in range(p + 32, min(end - 8, p + 300)):
        if u64(q) >> 40 == 0x257:
            # usually right there; special races put a variable block {u8 1, u8 2, u64, u64 n, n x u64} in between
            anchored = list(range(q + 18, min(end, q + 120)))
            break
    for o0 in anchored + list(range(p + 100, min(end, p + 330))):
        o = o0
        try:
            flags = []
            n = u32(o); o += 4
            if not 1 <= n <= 4:
                continue
            for _ in range(n):
                nc = u32(o); o += 4
                if not 1 <= nc <= 4:
                    raise ValueError
                conds = []
                for _ in range(nc):
                    if b[o] != 1:
                        raise ValueError
                    t = b[o + 1]; o += 2
                    if t == 0:
                        conds.append((0, b[o])); o += 1
                    elif t == 1:
                        conds.append((1, u64(o))); o += 8
                    elif t == 2:
                        conds.append((2, u64(o), u64(o + 8), u64(o + 16))); o += 24
                    elif t in (3, 4):           # 3: u64 car class, 4: u64 car id ("win with / finish in ...")
                        conds.append((t, u64(o))); o += 8
                    else:
                        raise ValueError
                fid = u64(o); o += 8
                if not 0 < fid < 100000:
                    raise ValueError
                flags.append({'id': fid, 'conditions': conds})
            if u64(o) < 500 and (u64(o + 8) == rank or (o0 in anchored and 0 < u64(o + 8) < 20000)):
                return flags, u64(o), o + 16
        except (ValueError, struct.error, IndexError):
            pass
    return None


def _event(b, p, end):
    u64 = lambda o: struct.unpack_from('<Q', b, o)[0]
    rank = u64(p + 33)
    pos = u64(p + 73)
    if not 1 <= pos <= 8:       # special-layout records keep it elsewhere (not found): finish 3rd or better
        pos = 3
    ev = {'id': u64(p), 'track': u64(p + 8), 'rank': rank, 'position': pos, 'flags_needed': 0, 'flags': [],
          'credits': [u64(end - 64 + 8 * i) for i in range(4)]}
    r = _flags(b, p, end, rank)
    if r:
        ev['flags'], ev['flags_needed'], after = r
        bonus = u64(after)                      # credits for every flag obtained ("flag bonus")
        ev['flag_bonus'] = bonus if bonus < 100000 else 0
        # first-completion reward {u8 1, u8 1 = car blueprints, u8 0, u64 car id, u64 amount}, then the credits
        # for places 1-4 (four u64) - both shortly behind the goal list
        m = re.search(rb'\x01\x01\x00(.{8})(.{8})', b[after:after + 40], re.S)
        if m:
            car, amount = struct.unpack('<QQ', m.group(1) + m.group(2))
            if 0 < car < 5000 and 0 < amount <= 200:
                ev['blueprints'] = (car, amount)
        # satellite reward (the extra node on the season map): {u8 1, u8 1, u8 2 = currency, u64 currency, u64 amount}
        m = re.search(rb'\x01\x01\x02(.{8})(.{8})', b[after:after + 70], re.S)
        if m:
            cur, amount = struct.unpack('<QQ', m.group(1) + m.group(2))
            if cur < 8 and 0 < amount <= 1000000:
                ev['satellite'] = (cur, amount)
        # exact form: behind two u64 come two optional rewards - for the first completion and for the satellite
        # node - each {u8 present, [u8 1, u8 kind, u64 what, u64 amount]}; kinds: 0 car blueprints, 2 currency,
        # 9 card pack (gacha id), 11 not known
        q = after + 16; found = []
        for _ in range(2):
            if q + 19 <= end and b[q] == 1 and b[q + 1] == 1 and b[q + 2] in (0, 2, 5, 9, 11):
                reward_kind = b[q + 2]
                what, amount = struct.unpack_from('<QQ', b, q + 3)
                # Direct import-part rewards (kind 5) use a 21-byte GDB record, not
                # the 19-byte layout used by ordinary currency/blueprint/pack rewards.
                # Two reserved bytes follow the 16-byte payload. Some records also
                # carry an 8-byte {1, 0, ...} extension before the second reward.
                if reward_kind == 5:
                    found.append(None)  # decoded separately below by the kind-5 descriptor parser
                    q += 19
                    if q + 2 <= end and b[q:q + 2] == b'\x00\x00':
                        q += 2
                    if q + 8 <= end and b[q:q + 8] == b'\x01' + bytes(7):
                        q += 8
                else:
                    found.append((reward_kind, what, amount)
                                 if what < 100000 and 0 < amount <= 1000000 else None)
                    q += 19
            elif q < end and b[q] == 0:
                found.append(None); q += 1
            else:
                found = None; break
        if found:
            ev.pop('blueprints', None); ev.pop('satellite', None)
            if found[0] and found[0][0] == 0:
                ev['blueprints'] = (found[0][1], found[0][2])
            if found[0] and found[0][0] in (2, 9):
                ev['first'] = found[0]
            if found[1]:
                ev['satellite'] = found[1]                 # (kind, what, amount)
        elif 'satellite' in ev:
            ev['satellite'] = (2,) + ev['satellite']
        # Separate decoder for direct import-part rewards on first race completion.
        # Do not route this through the satellite parser: the packed PART descriptor
        # has a different layout and the following satellite record may be adjacent.
        q_part = after + 16
        if q_part + 19 <= end and b[q_part:q_part + 3] == b'\x01\x01\x05':
            code, packed_value = struct.unpack_from('<QQ', b, q_part + 3)
            tag = code & 0xff
            form = (code >> 8) & 0xff
            part_or_car = (code >> 16) & 0xff
            value, fraction = divmod(packed_value, 65536)
            reward = None
            if tag == 1 and (code >> 24) == 0 and fraction == 0:
                if form == 0 and 0 <= part_or_car <= 3 and value > 0:
                    reward = (5, (0, part_or_car, None), value)
                elif form == 1 and 0 <= part_or_car <= 3 and 0 <= value <= 4:
                    reward = (5, (1, part_or_car, value), 1)
                elif form == 2 and 0 < part_or_car < 5000 and value > 0:
                    reward = (5, (2, part_or_car, None), value)
            if reward is not None:
                ev['first'] = reward
        for q in range(after, min(end, after + 140)):      # behind the rewards (other reward kinds are not decoded)
            c4 = struct.unpack_from('<4Q', b, q)
            if 20000 > c4[0] > c4[1] > c4[2] > c4[3] >= 50:
                ev['credits'] = list(c4); break
    if not all(0 <= x < 20000 for x in ev['credits']):
        ev['credits'] = [0, 0, 0, 0]
    return ev


def load():
    """{'chapters': [{id, order, name, seasons: [{id, order, name, chapter, requires: [(event, season)],
    events: [{id, rank, position, flags_needed, credits}]}]}], 'seasons': {id: season}, 'events': {id: (season id, event)}}"""
    global _cache
    if _cache:
        return _cache
    b = _load()
    u32 = lambda o: struct.unpack_from('<I', b, o)[0]
    u64 = lambda o: struct.unpack_from('<Q', b, o)[0]
    names = _names(b)
    chapters = []
    for i, (o, s) in enumerate(names):
        a, ident = u64(o - 16), u64(o - 8)
        count = u32(o + 4 + len(s))
        body = o + 8 + len(s)
        nxt = names[i + 1][0] - 16 if i + 1 < len(names) else END
        if s.upper().startswith('CHAPTER'):
            chapters.append({'id': a, 'order': ident, 'name': s, 'n_seasons': count, 'seasons': []})
            continue
        season = {'id': a, 'order': ident, 'name': s, 'chapter': chapters[-1]['id'], 'requires': [], 'events': []}
        # trailer: the requirement list sits right before the next season header (or before the chapter trailer)
        t = b[body:nxt]
        m = None
        for m in re.finditer(rb'\x01\x00\x00\x00\x01\x03(.{8})(.{8})', t[-64:], re.S):
            pass
        if m:
            season['requires'].append((struct.unpack('<Q', m.group(1))[0], struct.unpack('<Q', m.group(2))[0]))
        starts = _event_starts(b, body, nxt)
        if len(starts) < count:                 # special-mode records (another field layout) were skipped
            starts = _event_starts(b, body, nxt, relaxed=True)
        for k, p in enumerate(starts):
            season['events'].append(_event(b, p, starts[k + 1] if k + 1 < len(starts) else nxt - (22 if m else 0)))
        season['n_events'] = count
        chapters[-1]['seasons'].append(season)
    seasons = {s['id']: s for c in chapters for s in c['seasons']}
    events = {e['id']: (s['id'], e) for s in seasons.values() for e in s['events']}
    _cache = {'chapters': chapters, 'seasons': seasons, 'events': events}
    return _cache


if __name__ == '__main__':
    db = load()
    bad = 0; noflags = 0; total = 0
    for c in db['chapters']:
        print('CHAPTER id=%d order=%d %s (%d seasons)' % (c['id'], c['order'], c['name'], len(c['seasons'])))
        for s in c['seasons']:
            ok = len(s['events']) == s['n_events']
            bad += not ok
            print('  %s season %3d %-28s events %2d/%2d requires %s | %s' % (
                'ok ' if ok else 'BAD', s['id'], s['name'][:28], len(s['events']), s['n_events'], s['requires'],
                ' '.join('%d:%d/p%d/f%d' % (e['id'], e['flags_needed'], e['position'], len(e['flags'])) for e in s['events'][:6])))
            noflags += sum(1 for e in s['events'] if not e['flags']); total += len(s['events']); nflags = sum(len(e['flags']) for e in s['events']); print('       season flags total:', nflags)
    print('seasons with a wrong event count:', bad, '| events without parsed flags: %d of %d' % (noflags, total))
