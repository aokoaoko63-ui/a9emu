"""Missions ("challenges"): 32 counters with milestones; reaching a milestone makes a token reward claimable.

Order (the client's enum, rva 57f5cd0): see NAMES.  Milestones from the game DB: 32 lists
{u32 count, count x {u64 target, u64 currency (1 = tokens), u64 amount}} that end right before the garage level
table; three missions (TLE / career / multiplayer credits) have none.
Profile: playerStats.missions @773 (count u32 @769): 32 x {claimable u8, value u32, milestone u16}, milestone = how
many rewards were claimed.  Reactions (playerStats, system 18): 6 {u32 mission, u8 claimable},
7 {u32 mission, u32 old, u32 new} value, 8 {u32 mission, u16 old, u16 new} milestone.
"""
import os, struct

import profile, reactions, cardb, career

HERE = os.path.dirname(os.path.abspath(__file__))
NAMES = ['Stunts', 'BarrelRolls', 'FlatSpins', 'DriftMeters', 'Airtime', 'PerfectNitro', 'PerfectRun', 'Shockwave',
         'DriveDistance', 'Destructibles', 'Knockdown', 'TrafficKnockdown', 'VerticalKnockdown', 'SandwichKnockdown',
         'ShockwaveKnockdown', 'FlatSpinKnockdown', 'FinishedRaces', 'WinRaces', 'ReputationLevel', 'CareerFlags',
         'CompleteSeasons', 'CarsOwned', 'GarageLevel', 'CarsWithUnlockedTiers', 'LevelsUpgraded',
         'UpgradeItemsApplied', 'PlayedTLEs', 'WinTLECredits', 'WinCareerEvents', 'WinCareerRacingCredits',
         'MultiplayerRaces', 'MultiplayerCredits']
M = {n: i for i, n in enumerate(NAMES)}
SIZE = 7
SYS_PLAYER_STATS = 18

# race statistics -> missions.  CareerFinishRace sends 36 int counters and 7 times (microseconds).  Sure from the
# numbers of many races: ints[1] drift metres, ints[2] distance in metres, times[3] total air time.  The others
# follow career.INT_STATS (the career goals that already work); ints[0] counts jumps (assumed: stunts).
RACE_INTS = {'Stunts': 0, 'DriftMeters': 1, 'DriveDistance': 2, 'FlatSpins': 5, 'PerfectNitro': 7, 'Shockwave': 8,
             'BarrelRolls': 11, 'PerfectRun': 12, 'Knockdown': 15, 'TrafficKnockdown': 16, 'FlatSpinKnockdown': 32}
AIR_TIME = 3                # times[3]: total air time

_milestones = None


def milestones():
    """[[(target, currency, amount), ...] x 32]"""
    global _milestones
    if _milestones is None:
        with open(os.path.join(HERE, 'gamedata', 'A9-business.gdb'), 'rb') as f:
            b = f.read()
        first = struct.pack('<IQQQQQQ', 10, 10, 1, 1, 45, 1, 1)       # the stunts list starts 10 / 45 / ...
        p = b.find(first)
        out = []
        while p >= 0 and len(out) < 32:
            n = struct.unpack_from('<I', b, p)[0]
            out.append([struct.unpack_from('<QQQ', b, p + 4 + 24 * i) for i in range(n)])
            p += 4 + 24 * n
        _milestones = out if len(out) == 32 else [[] for _ in range(32)]
    return _milestones


def _at(b, m):
    return profile.Layout(b).at(profile.OFF_MISSIONS) + SIZE * m


def get(b, m):
    """-> (claimable, value, milestone)"""
    p = _at(b, m)
    return b[p], struct.unpack_from('<I', b, p + 1)[0], struct.unpack_from('<H', b, p + 5)[0]


def _put(b, m, claimable, value, milestone):
    p = _at(b, m)
    b[p] = 1 if claimable else 0
    struct.pack_into('<IH', b, p + 1, value, milestone)


def _claimable(m, value, milestone):
    ms = milestones()[m]
    return milestone < len(ms) and value >= ms[milestone][0]


def r_claimable(m, claimable):
    return bytes([SYS_PLAYER_STATS, 6]) + struct.pack('<IB', m, 1 if claimable else 0)


def r_value(m, old, new):
    return bytes([SYS_PLAYER_STATS, 7]) + struct.pack('<III', m, old, new)


def r_milestone(m, old, new):
    return bytes([SYS_PLAYER_STATS, 8]) + struct.pack('<IHH', m, old, new)


def set_value(b, m, value):
    """-> reactions"""
    c, old, ms = get(b, m)
    value = max(0, min(int(value), 0xffffffff))
    if value == old:
        return []
    now = _claimable(m, value, ms)
    _put(b, m, now, value, ms)
    rs = [r_value(m, old, value)]
    if bool(c) != now:
        rs.append(r_claimable(m, now))
    return rs


def add(b, m, amount):
    return set_value(b, m, get(b, m)[1] + amount) if amount > 0 else []


def absolute_values(b):
    """missions that are a property of the profile (recomputed instead of counted)"""
    ids = profile.car_ids(b)
    db = cardb.load()
    owned = stars = levels = items = 0
    for cid in ids:
        v = profile.find_car(b, cid)
        if not b[v + profile.CAR_OWNED]:
            continue
        owned += 1
        stars += max(0, b[v + profile.CAR_UNLOCKED_TIERS] - 1)        # star-ups done
        levels += sum(b[v + (profile.CAR_STATS + 5 * s)] for s in range(4))
        items += sum(profile._item_counts(b, v))
    c = profile.read_career(b)
    seasons = sum(1 for s in c['seasons'].values() if s[0] == career.COMPLETED)
    return {'CarsOwned': owned, 'CarsWithUnlockedTiers': stars, 'LevelsUpgraded': levels,
            'UpgradeItemsApplied': items, 'GarageLevel': profile.get_garage_level(b),
            'CareerFlags': c['flags'], 'CompleteSeasons': seasons}


def sync(b):
    """bring the property missions up to date; -> reactions"""
    rs = []
    for name, value in absolute_values(b).items():
        rs += set_value(b, M[name], value)
    return rs


def race(b, position, stats, career_race=True):
    """counters of one finished race; -> reactions"""
    ints, times = stats if isinstance(stats, tuple) else (stats, ())
    rs = []
    for name, i in RACE_INTS.items():
        if i < len(ints):
            rs += add(b, M[name], ints[i])
    if AIR_TIME < len(times):
        rs += add(b, M['Airtime'], times[AIR_TIME] // 1000000)
    rs += add(b, M['FinishedRaces'], 1)
    if position == 1:
        rs += add(b, M['WinRaces'], 1)
        if career_race:
            rs += add(b, M['WinCareerEvents'], 1)
    return rs


def claim(b, m):
    """-> (reactions, (currency, amount)) or None when nothing is claimable"""
    c, value, ms = get(b, m)
    lst = milestones()[m] if 0 <= m < 32 else []
    if ms >= len(lst) or value < lst[ms][0]:
        return None
    _, currency, amount = lst[ms]
    now = _claimable(m, value, ms + 1)
    _put(b, m, now, value, ms + 1)
    # the claimable state goes with every claim, also when it did not change: the client marks the mission as
    # "claiming" and waits for it (without it a mission that stays claimable spun forever)
    rs = [r_milestone(m, ms, ms + 1), r_claimable(m, now)]
    return rs, (currency, amount)
