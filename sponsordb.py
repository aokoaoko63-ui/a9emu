"""Sponsorship contracts read from gamedata/A9-business.gdb.

One record of the DB holds the whole table:  u32 ?, u32 0, u64, u64, u64, u32 count, then per contract
(and one more behind the list: contract 1 of the tutorial - 1 login, 8 blueprints of the starter car)
    u64 id, u64 logins needed, u64 minutes the contract runs, u64, u64, u64, u8, u64, u64 sponsor,
    u32 reward count, rewards, u8
    reward = u8 1, u8 form:  0 = car blueprints {u64 car, u64 amount}
                             2 = currency       {u64 currency, u64 amount}
                             1 = {u8 kind (0 blueprints, 2 currency, 9 card pack), u64 what, u64 amount}
Contract 12 (Porsche): 3 logins within 4320 minutes, 5 blueprints of car 111 + 50 tokens - what the game shows.
"""
import os, struct

HERE = os.path.dirname(os.path.abspath(__file__))
_cache = None


def _parse(d):
    out = {}
    n = struct.unpack_from('<I', d, 32)[0]
    p = 36
    for i in range(n + 1):                 # + the tutorial's contract (id 1), stored behind the list
        if i == n and p + 70 > len(d):
            break
        cid, logins, minutes = struct.unpack_from('<QQQ', d, p)
        p += 48 + 1 + 16
        nr = struct.unpack_from('<I', d, p)[0]; p += 4
        if not (0 < cid < 10000 and 0 < logins < 400 and nr <= 8):
            if i == n:
                break
            raise ValueError('contract table: unexpected record at %d' % p)
        rewards = []
        for _ in range(nr):
            if d[p] != 1:
                raise ValueError('contract table: unexpected reward at %d' % p)
            form = d[p + 1]; p += 2
            if form == 1:
                kind = d[p]; p += 1
            else:
                kind = form
            what, amount = struct.unpack_from('<QQ', d, p); p += 16
            rewards.append((kind, what, amount))
        p += 1
        out[cid] = {'id': cid, 'logins': logins, 'minutes': minutes, 'rewards': rewards}
    return out


def load():
    """{contract id: {'id', 'logins', 'minutes', 'rewards': [(kind, what, amount)]}}"""
    global _cache
    if _cache is None:
        import gachadb
        with open(os.path.join(HERE, 'gamedata', 'A9-business.gdb'), 'rb') as f:
            b = f.read()
        _cache = {}
        for t, k, o, s in gachadb._index(b):
            if t == 0x1e26c83e:
                try:
                    _cache = _parse(b[o:o + s])
                except (ValueError, struct.error, IndexError) as e:
                    print('sponsordb:', e)
                break
    return _cache


if __name__ == '__main__':
    for cid, c in sorted(load().items()):
        print(cid, c['logins'], 'logins in', c['minutes'] // 1440, 'days', c['rewards'])
