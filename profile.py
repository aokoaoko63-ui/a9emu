"""Building / editing the user-state blob ("profile") that LogInResult carries.

Everything here was measured against the client itself: send a modified blob, read back the client's own
dump (Cache\\user_state.json, enabled by patch_client.py).  Offsets refer to gamedata/default_state.bin
(1729 bytes, a default-constructed profile).  Lists that sit *before* a field shift it, so edits are applied
back to front (highest offset first) and car records are inserted last.
"""
import os, struct, time

HERE = os.path.dirname(os.path.abspath(__file__))
TEMPLATE = os.path.join(HERE, 'gamedata', 'default_state.bin')

# ---- fixed offsets in the default blob -------------------------------------------------------------
OFF_BM_LOCKED = 10           # u8 blackMarket.locked (the "legend" shop)
OFF_GACHA_LOCKED = 256       # u8 gachaSystem.State.locked: card packs, and with it the main menu's legend pass
#                              and daily events buttons; the client shows "needs 5 career flags"
OFF_CAREER_FLAGS = 240       # u32 total career flags
OFF_CAREER_SEASONS = 244     # u32 count + n x {season id u32, state u32, flags u32}
OFF_CAREER_EVENTS = 248      # u32 count + n x {event id u32, state u32, flags: u32 count + items, optional satelliteRewardState: u8 present [+ u32]}
OFF_CAREER_CHAPTERS = 252    # u32 count + n x {chapter id u32, state u32, flags u32}
OFF_BM_NEXT_DAILY_RESET = 224   # u64 unix seconds, blackMarket.nextDailyResetTime
OFF_BM_NEXT_AUTO_REFRESH = 232  # u64 unix seconds; while these are in the past the client spams BlackMarketGetStatus
OFF_CARS_COUNT = 281         # u32 count of inventory.cars (map: u32 key = car id, then CAR_SIZE bytes)
OFF_WALLETS = 289            # 6 x {balance u32, currency u8, 4 unknown bytes}; currencies 0,1,2,4,5,7
N_WALLETS = 6
OFF_USER_NAME = 589          # string (u32 length + utf-8), empty in the template
OFF_TLE_LOCKED = 1432        # u8 tlEventsSystem.State.isLocked (daily events; client text: 15 career flags)
OFF_TLE_BAD = 1410           # a list count: for one evening the lock was written here by mistake, which
#                              misaligned everything behind it (daily tasks read as defaults)
OFF_VAULT_TICKETS = 1668     # u32 vaultSystem.State.ticketBalance
OFF_VAULT_REFILL = 1672      # u64 vaultSystem.State.lastTicketRefilledTime
OFF_VAULT_SLOTS = 1680       # u32 count + n x {u16 slotId, u32 assignedEventId, u64 eventAssignedTimeStamp}
VAULT_SLOT_SIZE = 14
OFF_VAULT_LOCKED = 1684      # u8 vaultSystem.State.isLocked (the showroom; client text: 50 career flags)
OFF_MP_LOCKED = 754          # u8 multiplayerSeries.isLocked (the client's lock text: 20 career flags)
OFF_GAME_SETTINGS = 593      # gameSettings: string cameraCarType, ... up to OFF_GAME_SETTINGS_END (103 bytes
GAME_SETTINGS_SIZE = 103     # with the default 5-letter camera name and no gamepad entries)
OFF_SPONSOR_CONTRACT = 1720  # optional activeContract: u8 present [+ u16 id, u32 loginCount, u64 start, u64 nextLogin]
#                              (verified against the client's own dump; 1708 used for a few hours was wrong)
OFF_SPONSOR_COMPLETED = 1721  # completedContractIds: map, u32 count + {u16 contract id, u32 times completed}
COMPLETED_SIZE = 6
OFF_GACHA_NEXT_SPONSOR_BOX = 273  # u64 unix seconds, gacha nextSponsorshipRetentionBoxReadyTime
OFF_GAME_LANGUAGE = 607      # u32: two ASCII letters, 'ru' -> 0x7275
OFF_LANGUAGE_SCRIPT = 611    # u32: '----' when unset
OFF_LANGUAGE_REGION = 615    # u16: '--' when unset
OFF_USER_AGE = 700           # i8, -1 = not asked yet (age gate on every start)
OFF_USER_AGE_TIMESTAMP = 701  # u64 unix seconds
OFF_USER_GENDER = 709        # u32
OFF_GDPR_COMPLIANCE = 717     # optional<bool> optGPDRCompliance: u8 present [+ u8 value]; absent = the
#                               "accept permissions" screen on every start
OFF_UNDERAGE_DISCLAIMER = 745  # u8 underageDisclaimerShown
OFF_REPUTATION_LEVEL = 759   # u32
OFF_REPUTATION_POINTS = 763  # u32
OFF_GARAGE_LEVEL = 767       # u16
OFF_MISSIONS = 773           # 32 x {claimable u8, value u32, milestone u16}; count u32 @769
OFF_GARAGE_VALUE = 997       # u32
OFF_TUTORIALS = 1005         # 71 x u32 state; count u32 @1001
N_TUTORIALS = 71
OFF_GAMEPLAY_TUTORIALS = 1293  # 19 x u32 state; count u32 @1289
N_GAMEPLAY_TUTORIALS = 19
STARTER_CAR = 37             # Mitsubishi Lancer Evolution: the normal tutorial starter car
OFF_CLUB_LOCKED = 1382          # u8 clubSystem.state.isLocked
OFF_TRACKING_TOKEN = 1427       # first byte of tracking.tracking_token (NOT a lock flag: writing 1 here shifts nothing but is useless)
OFF_DAILY_COMPLETED = 1473     # u32 completedTaskCount, then u8 isClaimed @1477
OFF_DAILY_GOAL = 1478          # u32 completedTaskGoal: 0 = "reward ready" popup + ClaimDailyTasks spam
OFF_DAILY_TASKS = 1490         # 10 x {isLocked u8, isClaimed u8, count u32, isEnabled u8}; count u32 @1486
N_DAILY_TASKS = 10
OFF_DAILY_TASKS_RESET = 1465  # u64 unix seconds; in the past -> the client spams DailyTasksReset
TUTORIAL_SPONSORSHIP = 70    # menu tutorial "sponsors".  Once it is not 0 and no sponsor contract is active, the
#                              top-bar tasks button glows as if something could be claimed (client rva c0cd30)
OFF_GACHA_NEXT_FREE_BOX = 257  # u64 unix seconds, gacha nextRetentionBoxReadyTime: in the past = "NEW PACK!" on the shop button
TUTORIAL_DONE = 2           # state the client sends in Change*TutorialState when a tutorial is finished

# ---- car record (value part, CAR_SIZE bytes; preceded by u32 car id) ---------------------------------
CAR_SIZE = 125
CAR_BLUEPRINTS = 0           # u32
CAR_UNLOCKED_TIERS = 4       # u8
CAR_UNLOCKED_LEVELS = 5      # u8
CAR_STATS_COUNT = 6          # u32, must be 4 or the whole record is dropped
CAR_STATS = 10               # 4 x {level u8, items count u32}
CAR_EPIC_ITEMS = 30          # u32
CAR_FREE_UPGRADES_COUNT = 34  # u32, must be 4
CAR_FREE_UPGRADES = 38       # 4 x u32
CAR_MAINT_SLOTS = 54         # u16
CAR_MAINT_IS_REFILLING = 56  # u8
CAR_MAINT_REFILL_END = 57    # 8 bytes
CAR_MAINT_SLOTS_BEFORE = 65  # u16
# 67..74 usage stats not shown in the dump, 75 numRacesClubRace
# usageStats @67: optional lastUsage (flag byte, absent), u8 consecutiveDays @68, then u16 race counters per mode;
# the customization sections (metallic, matte, dual tone, ...) open after N races of a mode with the car
# (STR_CAR_CUSTOMIZATION_LOCKED_SECTION_CAREER_RACES / _MP_RACES / _TLE_RACES)
CAR_RACES = {0: 69, 1: 71, 2: 73, 3: 75}   # race mode (career, multiplayer, daily events, club) -> u16 counter
CAR_VISUAL_WHICH = 77        # u8 visualConfiguration.configuration.which (variant)
CAR_VISUAL_VALUE = 78        # u32 visualConfiguration.configuration.value (which u8 @77)
# 82 optTopConfig flag, 83 optCustomParts flag, 84 optCaliperColor flag, 85 optNeonColor flag,
# 86 optRimsConfig flag (each optional = flag byte, value follows only when the flag is non-zero)
CAR_LOCKED_FLAGS = 87        # 23 x u8 locked* flags
CAR_TIER_BLUEPRINTS = 110    # u32
CAR_OWNED_DECALS_COUNT = 114  # u32
CAR_OWNED = 118              # u8
CAR_UNLOCK_ITEM_OWNED = 119  # u8
CAR_OWNED_CUSTOM_PARTS_COUNT = 120  # u32
# 124: one more byte (hidden optional flag)


def _item_counts(b, v):
    """how many import parts are installed per stat: each stat is {level u8, u32 count, count x u32 slot id}"""
    counts = []; q = int(v) + CAR_STATS
    for _ in range(4):
        n = struct.unpack_from('<I', b, q + 1)[0]
        counts.append(n); q += 5 + 4 * n
    return counts


class CarPos(int):
    """Offset of a car record's value inside a blob.  The CAR_xxx offsets are those of a record without installed
    parts; `pos + CAR_xxx` adds the size of the part lists that lie before that field, so the rest of the code can
    keep adding the constants."""

    def __new__(cls, pos, blob):
        o = int.__new__(cls, pos); o.blob = blob
        return o

    def __add__(self, off):
        if off < CAR_STATS:
            return int(self) + off
        counts = _item_counts(self.blob, self)
        before = 4 if off >= CAR_STATS + 20 else (off - CAR_STATS) // 5
        pos = int(self) + off + 4 * sum(counts[:before])
        if off > CAR_OWNED_DECALS_COUNT:             # the owned decal visuals (u32 each) lie before these fields
            pos += 4 * _u32(self.blob, int(self) + CAR_OWNED_DECALS_COUNT + 4 * sum(counts))
        return pos


def car_len(b, v):
    """the record grows with the installed import parts and the owned custom parts (u16 each, behind the u32 count
    @120 - the last list of the record, so no field the server uses moves)"""
    return (CAR_SIZE + 4 * sum(_item_counts(b, v)) + 4 * _u32(b, v + CAR_OWNED_DECALS_COUNT)
            + 2 * _u32(b, v + CAR_OWNED_CUSTOM_PARTS_COUNT))


def set_decals(b, car_id, ids):
    """owned decal visuals of a car (u32 ids behind the count @114)"""
    v = find_car(b, car_id)
    p = v + CAR_OWNED_DECALS_COUNT
    n = _u32(b, p)
    b[p + 4:p + 4 + 4 * n] = b''.join(struct.pack('<I', i) for i in ids)
    struct.pack_into('<I', b, p, len(ids))


def set_decals_all(b, ids):
    """every car record gets these owned decal visuals - one pass over the car list (the per-car version re-walks
    the list after every insert, which is too slow on a phone for a cheat profile made at login)"""
    lay = Layout(b)
    start = lay.at(OFF_CARS_COUNT) + 4
    recs = list(_walk_cars(b, start, lay.n_cars))
    blob = b''.join(struct.pack('<I', i) for i in ids)
    out = bytearray()
    p = start
    for k, v in recs:
        end = int(v) + car_len(b, v)
        dp = v + CAR_OWNED_DECALS_COUNT
        n = _u32(b, dp)
        out += b[p:dp] + struct.pack('<I', len(ids)) + blob + b[dp + 4 + 4 * n:end]
        p = end
    b[start:p] = out


def set_custom_parts(b, car_id, ids):
    """owned customization parts of a car (cheat profile: every part)"""
    v = find_car(b, car_id)
    p = v + CAR_OWNED_CUSTOM_PARTS_COUNT
    n = _u32(b, p)
    b[p + 4:p + 4 + 2 * n] = b''.join(struct.pack('<H', i) for i in ids)
    struct.pack_into('<I', b, p, len(ids))


def _walk_cars(b, p, n):
    """(offset of the key, CarPos of the value) for n records starting at p"""
    for _ in range(n):
        v = CarPos(p + 4, b)
        yield p, v
        p += 4 + car_len(b, v)


def car_record(car_id, owned=True, blueprints=0, fuel_slots=6, stat_levels=(0, 0, 0, 0), stars=1, items=None):
    """items: per stat the list of filled import-part slot ids (makes the record longer)"""
    if items and any(items):
        plain = car_record(car_id, owned, blueprints, fuel_slots, stat_levels, stars)
        v = plain[4:]
        stats = b''.join(bytes([stat_levels[i]]) + struct.pack('<I', len(items[i])) +
                         b''.join(struct.pack('<I', x) for x in items[i]) for i in range(4))
        return plain[:4] + v[:CAR_STATS] + stats + v[CAR_STATS + 20:]
    v = bytearray(CAR_SIZE)
    v[CAR_UNLOCKED_TIERS] = stars
    struct.pack_into('<I', v, CAR_BLUEPRINTS, blueprints)
    struct.pack_into('<I', v, CAR_STATS_COUNT, 4)
    for i, lvl in enumerate(stat_levels):
        v[CAR_STATS + 5 * i] = lvl
    struct.pack_into('<I', v, CAR_FREE_UPGRADES_COUNT, 4)
    struct.pack_into('<H', v, CAR_MAINT_SLOTS, fuel_slots)
    struct.pack_into('<H', v, CAR_MAINT_SLOTS_BEFORE, fuel_slots)
    v[CAR_OWNED] = 1 if owned else 0
    v[CAR_UNLOCK_ITEM_OWNED] = 1 if owned else 0
    return struct.pack('<I', car_id) + bytes(v)


def pick_language(country, language):
    forced = os.environ.get('A9EMU_LANG', '').lower()
    if len(forced) == 2 and forced.isalpha():
        return forced
    # the reported language only echoes the previous profile, so the country wins when it maps to one
    by_country = {'RU': 'ru', 'BY': 'ru', 'KZ': 'ru', 'FR': 'fr', 'DE': 'de', 'IT': 'it', 'ES': 'es',
                  'BR': 'pt', 'JP': 'ja', 'KR': 'ko', 'CN': 'zh', 'TR': 'tr'}.get((country or '').upper())
    if by_country:
        return by_country
    lang = (language or '')[:2].lower()
    return lang if len(lang) == 2 and lang.isalpha() else 'en'


def build(country='', language='', tutorials_done=False, cars=(), reputation_level=1, garage_level=1,
          menu_tutorials_done=None,
          name='', age=None, balances=None, car_stars=1, now=None, seasons=(), chapters=(),
          car_spec=None):
    """cars: iterable of car ids (all owned); balances: {currency id: amount}; age None = let the game ask;
    car_spec: optional function car id -> keyword arguments of car_record (stars, stat_levels, items)"""
    with open(TEMPLATE, 'rb') as f:
        b = bytearray(f.read())
    now = int(now or time.time())
    lang = pick_language(country, language)
    struct.pack_into('<I', b, OFF_GAME_LANGUAGE, (ord(lang[0]) << 8) | ord(lang[1]))
    struct.pack_into('<I', b, OFF_LANGUAGE_SCRIPT, 0x2D2D2D2D)
    struct.pack_into('<H', b, OFF_LANGUAGE_REGION, 0x2D2D)
    struct.pack_into('<I', b, OFF_REPUTATION_LEVEL, reputation_level)
    struct.pack_into('<H', b, OFF_GARAGE_LEVEL, garage_level)
    # timers in the future, otherwise the client re-requests them in a tight loop
    struct.pack_into('<Q', b, OFF_BM_NEXT_DAILY_RESET, now + 86400)
    struct.pack_into('<Q', b, OFF_BM_NEXT_AUTO_REFRESH, now + 86400)
    struct.pack_into('<Q', b, OFF_DAILY_TASKS_RESET, now + 86400)
    if age is not None:
        b[OFF_USER_AGE] = max(0, min(int(age), 120))
        struct.pack_into('<Q', b, OFF_USER_AGE_TIMESTAMP, now)
    for i in range(N_WALLETS):
        currency = b[OFF_WALLETS + 9 * i + 4]
        struct.pack_into('<I', b, OFF_WALLETS + 9 * i, min(int((balances or {}).get(currency, 0)), 0x7fffffff))
    if menu_tutorials_done is None:
        menu_tutorials_done = tutorials_done
    if menu_tutorials_done:
        for i in range(N_TUTORIALS):
            struct.pack_into('<I', b, OFF_TUTORIALS + 4 * i, 0 if i == TUTORIAL_SPONSORSHIP else TUTORIAL_DONE)
    if tutorials_done:      # the driving tutorial (first-launch race and in-race hints)
        for i in range(N_GAMEPLAY_TUTORIALS):
            struct.pack_into('<I', b, OFF_GAMEPLAY_TUTORIALS + 4 * i, TUTORIAL_DONE)
    # insertions, highest offset first: everything above used template offsets
    if name:
        raw = name.encode('utf-8')[:32]
        b[OFF_USER_NAME:OFF_USER_NAME + 4] = struct.pack('<I', len(raw)) + raw
    cars = list(cars)
    if cars:
        records = b''.join(car_record(c, **(car_spec(c) if car_spec else {'stars': car_stars})) for c in cars)
        b[OFF_CARS_COUNT:OFF_CARS_COUNT + 4] = struct.pack('<I', len(cars)) + records
    # career: (id, state, flags) triples
    for off, items in ((OFF_CAREER_CHAPTERS, chapters), (OFF_CAREER_SEASONS, seasons)):
        items = list(items)
        if items:
            b[off:off + 4] = struct.pack('<I', len(items)) + b''.join(struct.pack('<III', *i) for i in items)
    return bytes(b), lang


def _u32(b, off):
    return struct.unpack_from('<I', b, off)[0]


class _Layout:
    """Where the template offsets ended up in a real blob: every list/string that grew shifts what follows.
    Knows the lists the emulator fills (career seasons/events/chapters, cars, user name); all other lists must
    still be empty."""

    def __init__(self, b):
        self.b = b
        self.cuts = []                       # (template offset of the length field, bytes added after it)
        self.n_seasons = _u32(b, OFF_CAREER_SEASONS)
        self.cuts.append((OFF_CAREER_SEASONS, 12 * self.n_seasons))
        p = self.at(OFF_CAREER_EVENTS); self.n_events = _u32(b, p); q = p + 4
        for _ in range(self.n_events):
            q += 12 + 4 * _u32(b, q + 8)          # flag item size (4) is a guess: no event has flags yet
            q += 5 if b[q] else 1                 # optional satelliteRewardState
        self.cuts.append((OFF_CAREER_EVENTS, q - p - 4))
        self.n_chapters = _u32(b, self.at(OFF_CAREER_CHAPTERS))
        self.cuts.append((OFF_CAREER_CHAPTERS, 12 * self.n_chapters))
        self.n_cars = _u32(b, self.at(OFF_CARS_COUNT))
        q = self.at(OFF_CARS_COUNT) + 4
        self.cars_bytes = sum(4 + car_len(b, v) for _, v in _walk_cars(b, q, self.n_cars))
        self.cuts.append((OFF_CARS_COUNT, self.cars_bytes))
        for i in range(5):                   # wildcard blueprints of the five car classes (usually empty)
            n = _u32(b, self.at(OFF_WILDCARDS + 4 + 4 * i))
            self.cuts.append((OFF_WILDCARDS + 4 + 4 * i, 5 * n))
        self.name_len = _u32(b, self.at(OFF_USER_NAME))
        self.cuts.append((OFF_USER_NAME, self.name_len))
        self.camera_len = _u32(b, self.at(OFF_GAME_SETTINGS))
        self.cuts.append((OFF_GAME_SETTINGS, self.camera_len - 5))
        self.gdpr_set = b[self.at(OFF_GDPR_COMPLIANCE)] != 0
        self.cuts.append((OFF_GDPR_COMPLIANCE, 1 if self.gdpr_set else 0))
        self.n_vault_slots = _u32(b, self.at(OFF_VAULT_SLOTS))
        self.cuts.append((OFF_VAULT_SLOTS, VAULT_SLOT_SIZE * self.n_vault_slots))
        self.contract_set = b[self.at(OFF_SPONSOR_CONTRACT)] != 0
        self.cuts.append((OFF_SPONSOR_CONTRACT, 22 if self.contract_set else 0))
        self.n_completed = _u32(b, self.at(OFF_SPONSOR_COMPLETED))
        self.cuts.append((OFF_SPONSOR_COMPLETED, COMPLETED_SIZE * self.n_completed))

    def at(self, off):
        return off + sum(extra for t, extra in self.cuts if t < off)


_layout_cache = [None, -1, None]      # blob, its length, layout


def Layout(b):
    """the blob's layout; cached while the blob keeps its length (every change that moves offsets - a car record,
    a list entry, an optional - changes the length).  On a big (cheat) profile building it walks every car record,
    which made the login slow enough on a phone for the game to give up (error 1-3-5-10)."""
    c = _layout_cache
    if c[0] is b and c[1] == len(b):
        return c[2]
    lay = _Layout(b)
    c[0], c[1], c[2] = b, len(b), lay
    return lay


def shifts(b):
    lay = Layout(b)
    return lay.at(OFF_CARS_COUNT + 4 + 1) - OFF_CARS_COUNT - 5 - 0, lay.at(OFF_GAME_LANGUAGE) - OFF_GAME_LANGUAGE


def get_tutorial(b, index, gameplay=False):
    base, n = (OFF_GAMEPLAY_TUTORIALS, N_GAMEPLAY_TUTORIALS) if gameplay else (OFF_TUTORIALS, N_TUTORIALS)
    return _u32(b, Layout(b).at(base) + 4 * index) if 0 <= index < n else None


def set_tutorial(b, index, state, gameplay=False):
    base, n = (OFF_GAMEPLAY_TUTORIALS, N_GAMEPLAY_TUTORIALS) if gameplay else (OFF_TUTORIALS, N_TUTORIALS)
    if 0 <= index < n:
        struct.pack_into('<I', b, Layout(b).at(base) + 4 * index, state)
        return True
    return False


def get_name(b):
    lay = Layout(b); p = lay.at(OFF_USER_NAME)
    return bytes(b[p + 4:p + 4 + lay.name_len]).decode('utf-8', 'replace')


def set_name(b, name):
    lay = Layout(b); p = lay.at(OFF_USER_NAME)
    raw = name.encode('utf-8')[:64]
    b[p:p + 4 + lay.name_len] = struct.pack('<I', len(raw)) + raw


def get_age(b):
    lay = Layout(b)
    return struct.unpack_from('<b', b, lay.at(OFF_USER_AGE))[0], _u32(b, lay.at(OFF_USER_GENDER))


def set_age(b, age, gender, now=None):
    lay = Layout(b)
    b[lay.at(OFF_USER_AGE)] = max(0, min(int(age), 127))
    struct.pack_into('<Q', b, lay.at(OFF_USER_AGE_TIMESTAMP), int(now or time.time()))
    struct.pack_into('<I', b, lay.at(OFF_USER_GENDER), gender)


def refresh_timers(b, now=None):
    """login-time housekeeping: timers that must be in the future or the client polls in a tight loop"""
    now = int(now or time.time()); lay = Layout(b)
    for off in (OFF_BM_NEXT_DAILY_RESET, OFF_BM_NEXT_AUTO_REFRESH, OFF_DAILY_TASKS_RESET):
        p = lay.at(off)
        if struct.unpack_from('<Q', b, p)[0] < now + 60:
            struct.pack_into('<Q', b, p, now + 86400)


def set_language(b, lang):
    struct.pack_into('<I', b, Layout(b).at(OFF_GAME_LANGUAGE), (ord(lang[0]) << 8) | ord(lang[1]))


# career states: 0 = locked, 1 = open (seen on the career screens).  The real ids live in the game DB, which the
# emulator cannot read yet, so "open everything" covers whole id ranges; ids the game does not know are ignored.
CAREER_OPEN = 1
SEASON_IDS, CHAPTER_IDS, EVENT_IDS = range(1, 1001), range(1, 51), range(1, 6001)


def unlock_career(b):
    """open every chapter, season and event that is not in the profile yet (existing entries are kept)"""
    lay = Layout(b)
    if lay.n_seasons or lay.n_events or lay.n_chapters:
        return False                     # already has career data: leave it alone
    chapters = b''.join(struct.pack('<III', i, CAREER_OPEN, 0) for i in CHAPTER_IDS)
    events = b''.join(struct.pack('<IIIB', i, CAREER_OPEN, 0, 0) for i in EVENT_IDS)
    seasons = b''.join(struct.pack('<III', i, CAREER_OPEN, 0) for i in SEASON_IDS)
    # highest offset first; the three counts are adjacent and still zero
    b[OFF_CAREER_CHAPTERS:OFF_CAREER_CHAPTERS + 4] = struct.pack('<I', len(CHAPTER_IDS)) + chapters
    b[OFF_CAREER_EVENTS:OFF_CAREER_EVENTS + 4] = struct.pack('<I', len(EVENT_IDS)) + events
    b[OFF_CAREER_SEASONS:OFF_CAREER_SEASONS + 4] = struct.pack('<I', len(SEASON_IDS)) + seasons
    return True


def get_gdpr(b):
    """None = never answered, else the stored answer"""
    lay = Layout(b); p = lay.at(OFF_GDPR_COMPLIANCE)
    return bool(b[p + 1]) if lay.gdpr_set else None


def set_gdpr(b, value=True):
    lay = Layout(b); p = lay.at(OFF_GDPR_COMPLIANCE)
    if lay.gdpr_set:
        b[p + 1] = 1 if value else 0
    else:
        b[p:p + 1] = bytes([1, 1 if value else 0])


def fix_daily_tasks(b, goal=5):
    """a zero goal reads as "all daily tasks done": the reward popup opens by itself and the client keeps
    sending ClaimDailyTasks.  Until the server runs daily tasks for real: a non-zero goal, tasks unlocked."""
    lay = Layout(b)
    if _u32(b, lay.at(OFF_DAILY_GOAL)):
        return False
    struct.pack_into('<I', b, lay.at(OFF_DAILY_GOAL), goal)
    for i in range(N_DAILY_TASKS):
        b[lay.at(OFF_DAILY_TASKS) + 7 * i] = 0
    return True


OFF_CAREER_END = 256              # first template offset behind the career block (gacha.locked)


def read_career(b):
    """{'flags': n, 'seasons': {id: [state, flags]}, 'chapters': {id: [state, flags]},
        'events': {id: [state, [flag ids], satellite reward state or None]}}"""
    lay = Layout(b)
    c = {'flags': _u32(b, OFF_CAREER_FLAGS), 'seasons': {}, 'events': {}, 'chapters': {}}
    p = OFF_CAREER_SEASONS + 4
    for _ in range(lay.n_seasons):
        k, st, fl = struct.unpack_from('<III', b, p); c['seasons'][k] = [st, fl]; p += 12
    p = lay.at(OFF_CAREER_EVENTS) + 4
    for _ in range(lay.n_events):
        k, st, n = struct.unpack_from('<III', b, p); p += 12
        flags = list(struct.unpack_from('<%dI' % n, b, p)); p += 4 * n
        sat = None
        if b[p]:
            sat = _u32(b, p + 1); p += 4
        p += 1
        c['events'][k] = [st, flags, sat]
    p = lay.at(OFF_CAREER_CHAPTERS) + 4
    for _ in range(lay.n_chapters):
        k, st, fl = struct.unpack_from('<III', b, p); c['chapters'][k] = [st, fl]; p += 12
    return c


def write_career(b, c):
    lay = Layout(b)
    out = struct.pack('<II', c['flags'], len(c['seasons']))
    out += b''.join(struct.pack('<III', k, v[0], v[1]) for k, v in c['seasons'].items())
    out += struct.pack('<I', len(c['events']))
    for k, (st, flags, sat) in c['events'].items():
        out += struct.pack('<III', k, st, len(flags)) + struct.pack('<%dI' % len(flags), *flags)
        out += b'\x00' if sat is None else b'\x01' + struct.pack('<I', sat)
    out += struct.pack('<I', len(c['chapters']))
    out += b''.join(struct.pack('<III', k, v[0], v[1]) for k, v in c['chapters'].items())
    b[OFF_CAREER_FLAGS:lay.at(OFF_CAREER_END)] = out


def set_u8(b, template_off, value):
    b[Layout(b).at(template_off)] = value


def set_garage_value(b, value):
    struct.pack_into('<I', b, Layout(b).at(OFF_GARAGE_VALUE), value)


def get_garage_value(b):
    return _u32(b, Layout(b).at(OFF_GARAGE_VALUE))


def _wallet_at(b, currency):
    lay = Layout(b)
    for i in range(N_WALLETS):
        p = lay.at(OFF_WALLETS) + 9 * i
        if b[p + 4] == currency:
            return p
    raise KeyError('no wallet for currency %d' % currency)


def get_balance(b, currency):
    return _u32(b, _wallet_at(b, currency))


def set_balance(b, currency, amount):
    struct.pack_into('<I', b, _wallet_at(b, currency), max(0, min(int(amount), 0x7fffffff)))


_cars_cache = [None, -1, None]        # blob, its length, {car id: CarPos}


def find_car(b, car_id):
    """CarPos of the car's record inside the blob, or None (an index of all records, cached like Layout)"""
    c = _cars_cache
    if not (c[0] is b and c[1] == len(b)):
        lay = Layout(b)
        idx = {}
        for k, v in _walk_cars(b, lay.at(OFF_CARS_COUNT) + 4, lay.n_cars):
            idx.setdefault(_u32(b, k), v)
        c[0], c[1], c[2] = b, len(b), idx
    return c[2].get(car_id)


def remove_pristine_unowned_car_record(b, car_id):
    """Remove only the exact blank unowned record created for a temporary Showroom loan.

    A record is discarded only when its bytes still match a fresh default unowned car record.
    Any blueprint, key, ownership, tuning, part, decal, or other persistent change preserves it.
    Returns True only when a record was actually removed.
    """
    lay = Layout(b)
    count_pos = lay.at(OFF_CARS_COUNT)
    count = lay.n_cars
    q = count_pos + 4
    for _ in range(count):
        v = CarPos(q + 4, b)
        end = q + 4 + car_len(b, v)
        current_id = _u32(b, q)
        if current_id == int(car_id):
            expected = car_record(int(car_id), owned=False, blueprints=0, fuel_slots=6,
                                  stat_levels=(0, 0, 0, 0), stars=1)
            if bytes(b[q:end]) != expected:
                return False
            del b[q:end]
            struct.pack_into('<I', b, count_pos, count - 1)
            _layout_cache[0] = None
            _cars_cache[0] = None
            return True
        q = end
    return False


def add_blueprints(b, car_id, amount):
    """-> (old, new, created) blueprint count; a car the player does not have yet gets a not-owned record"""
    v = find_car(b, car_id)
    created = v is None
    if v is None:
        lay = Layout(b); p = lay.at(OFF_CARS_COUNT)
        rec = bytearray(car_record(car_id, owned=False, stars=1))   # tiers 0 would show as 0/0, max rank
        struct.pack_into('<I', b, p, lay.n_cars + 1)
        end = p + 4 + lay.cars_bytes
        b[end:end] = rec
        v = CarPos(end + 4, b)
    old = _u32(b, v + CAR_BLUEPRINTS)
    struct.pack_into('<I', b, v + CAR_BLUEPRINTS, old + amount)
    struct.pack_into('<I', b, v + CAR_TIER_BLUEPRINTS, _u32(b, v + CAR_TIER_BLUEPRINTS) + amount)
    return old, old + amount, created


def give_car_key(b, car_id):
    """Grant the car's separate unlock item (key) without unlocking/owning the car.

    Returns (old_key_owned, new_key_owned, created_record). The profile schema exposes
    this as CAR_UNLOCK_ITEM_OWNED; it is distinct from CAR_OWNED. Client-side reaction
    for displaying a key reward is not yet confirmed, so callers must not treat this
    helper alone as a complete event reward implementation.
    """
    v = find_car(b, car_id)
    created = v is None
    if v is None:
        lay = Layout(b)
        p = lay.at(OFF_CARS_COUNT)
        rec = bytearray(car_record(car_id, owned=False, stars=1))
        struct.pack_into('<I', b, p, lay.n_cars + 1)
        end = p + 4 + lay.cars_bytes
        b[end:end] = rec
        v = CarPos(end + 4, b)
    old = 1 if b[v + CAR_UNLOCK_ITEM_OWNED] else 0
    b[v + CAR_UNLOCK_ITEM_OWNED] = 1
    return old, 1, created


def give_blueprints(b, car_id, amount):
    """add_blueprints + the reaction fields: -> (old, new, old for the star, new for the star, created)"""
    o, n, created = add_blueprints(b, car_id, amount)
    t = _u32(b, find_car(b, car_id) + CAR_TIER_BLUEPRINTS)
    return o, n, t - amount, t, created


def ready_reactions(b, car_id, old_tier_bp, new_tier_bp):
    """reactions telling the client that blueprints just received complete the unlock or the next star
    (the client collects them for the "ready to unlock / star up" popups after the reward screens)"""
    import cardb, reactions
    v = find_car(b, car_id)
    info = cardb.load().get(car_id)
    if v is None or not info:
        return []
    if not b[v + CAR_OWNED]:
        need = info.get('unlock') or 0
        return [reactions.car_ready_to_unlock(car_id)] if need and old_tier_bp < need <= new_tier_bp else []
    stars = b[v + CAR_UNLOCKED_TIERS]
    if stars >= info['stars'] or stars >= len(info['bp']):
        return []
    need = info['bp'][stars]
    return [reactions.car_ready_to_star_up(car_id, stars + 1)] if need and old_tier_bp < need <= new_tier_bp else []


def ready_inventory_reactions(b, car_id=None):
    """Re-emit every currently valid car unlock/star-up prompt.

    The usual ready_reactions() helper only emits on the exact blueprint threshold crossing.
    That is correct for an immediate reward animation, but the client can miss the prompt if
    the player closes the reward screen or reconnects. This resync scans the authoritative
    profile and reissues the prompt without changing blueprint counts, ownership or stars.
    """
    import cardb, reactions
    roster = cardb.load()
    ids = [int(car_id)] if car_id is not None else sorted(int(k) for k in roster)
    out = []
    for cid in ids:
        info = roster.get(cid)
        if not info:
            continue
        v = find_car(b, cid)
        if v is None:
            continue
        tier_bp = _u32(b, v + CAR_TIER_BLUEPRINTS)
        owned = bool(b[v + CAR_OWNED])
        if not owned:
            need = int(info.get('unlock') or 0)
            has_key = bool(b[v + CAR_UNLOCK_ITEM_OWNED])
            if has_key or (need > 0 and tier_bp >= need):
                out.append(reactions.car_ready_to_unlock(cid))
            continue
        stars = int(b[v + CAR_UNLOCKED_TIERS])
        bp_steps = info.get('bp') or []
        max_stars = int(info.get('stars') or len(bp_steps))
        if 0 <= stars < max_stars and stars < len(bp_steps):
            need = int(bp_steps[stars] or 0)
            if need > 0 and tier_bp >= need:
                out.append(reactions.car_ready_to_star_up(cid, stars + 1))
    return out


def fix_unowned_cars(b):
    """saves made before the fix: not-owned car records with 0 tiers"""
    lay = Layout(b); n = 0
    for _, v in _walk_cars(b, lay.at(OFF_CARS_COUNT) + 4, lay.n_cars):
        if not b[v + CAR_OWNED] and b[v + CAR_UNLOCKED_TIERS] == 0:
            b[v + CAR_UNLOCKED_TIERS] = 1; n += 1
    return n


def get_u8(b, template_off):
    return b[Layout(b).at(template_off)]


def get_game_settings(b):
    lay = Layout(b); p = lay.at(OFF_GAME_SETTINGS)
    return bytes(b[p:p + GAME_SETTINGS_SIZE + lay.camera_len - 5])


OFF_LEVELUP_CLAIMED = 1373    # u8 playerStats.levelUpRewardForCurrentLevelClaimed (after tutorialTrackingOrder)


def get_levelup_claimed(b):
    return b[Layout(b).at(OFF_LEVELUP_CLAIMED)]


def set_levelup_claimed(b, v):
    b[Layout(b).at(OFF_LEVELUP_CLAIMED)] = 1 if v else 0


def get_car_races(b, car_id, mode):
    v = find_car(b, car_id)
    return None if v is None else struct.unpack_from('<H', b, v + CAR_RACES[mode])[0]


def set_car_races(b, car_id, mode, n):
    struct.pack_into('<H', b, find_car(b, car_id) + CAR_RACES[mode], max(0, min(n, 0xffff)))


def set_control_mode(b, mode):
    """gameSettings.controlSettings.controlMode: 0 SmartDrive ("TouchDrive"), 1 ManualDrive.  It lies 30 bytes into
    gameSettings with the default 5-letter camera name (seen flipping 0 -> 1 when the player chose manual)."""
    lay = Layout(b)
    b[lay.at(OFF_GAME_SETTINGS) + 30 + lay.camera_len - 5] = mode


def set_game_settings(b, raw):
    """raw = the client's gameSettings exactly as SaveGameSettings sends them.  Only the layout without gamepad
    entries is understood (its length must fit) - anything else is refused so the blob cannot be corrupted."""
    n = struct.unpack_from('<I', raw, 0)[0]
    if len(raw) != GAME_SETTINGS_SIZE + n - 5 or n > 64:
        return False
    lay = Layout(b); p = lay.at(OFF_GAME_SETTINGS)
    b[p:p + GAME_SETTINGS_SIZE + lay.camera_len - 5] = raw
    return True


def set_contract(b, contract_id, now=None):
    lay = Layout(b); p = lay.at(OFF_SPONSOR_CONTRACT)
    rec = struct.pack('<HIQQ', contract_id, 0, int(now or time.time()), 0)
    if lay.contract_set:
        b[p + 1:p + 23] = rec
    else:
        b[p:p + 1] = b'\x01' + rec


def has_contract(b):
    return Layout(b).contract_set


def set_car_visual(b, car_id, raw10):
    """the 10 bytes of customization.visualConfiguration without optional parts (which u8, value u32, 5 absent flags)"""
    v = find_car(b, car_id)
    if v is None or len(raw10) != 10 or any(raw10[5:]):
        return False
    b[v + 77:v + 87] = raw10
    return True


def fix_contract_v1(b):
    """saves written while the contract was put 12 bytes too early: move it to the right place"""
    lay = Layout(b)
    if lay.contract_set:
        return False
    p = lay.at(1708)
    if b[p] != 1 or len(b) < p + 23 + 12:
        return False
    cid, logins, start, nxt = struct.unpack_from('<HIQQ', b, p + 1)
    if not (0 < cid < 1000 and logins < 1000 and 1600000000 < start < 4000000000):
        return False
    b[p:p + 23] = b'\x00'
    set_contract(b, cid, start)
    return True


def get_contract(b):
    """(id, loginCount, start, nextDailyLogin) or None"""
    lay = Layout(b)
    return struct.unpack_from('<HIQQ', b, lay.at(OFF_SPONSOR_CONTRACT) + 1) if lay.contract_set else None


def set_contract_login(b, login_count, next_login):
    lay = Layout(b); p = lay.at(OFF_SPONSOR_CONTRACT)
    if lay.contract_set:
        struct.pack_into('<I', b, p + 3, login_count)
        struct.pack_into('<Q', b, p + 15, next_login)


def car_ids(b):
    lay = Layout(b)
    return [_u32(b, k) for k, _ in _walk_cars(b, lay.at(OFF_CARS_COUNT) + 4, lay.n_cars)]


def get_stat_level(b, car_id, stat):
    v = find_car(b, car_id)
    return None if v is None or not 0 <= stat < 4 else b[v + (CAR_STATS + 5 * stat)]


def set_stat_level(b, car_id, stat, level):
    v = find_car(b, car_id)
    b[v + (CAR_STATS + 5 * stat)] = level


# ---- daily tasks: state {resetTime u64 @1465, completedTaskCount u32 @1473, isClaimed u8 @1477, goal u32 @1478,
#      rewardType u32 @1482}, then 10 x {isLocked u8, isClaimed u8, count u32, isEnabled u8} @1490
def daily_get(b):
    lay = Layout(b); p = lay.at(OFF_DAILY_TASKS_RESET)
    reset, done = struct.unpack_from('<QI', b, p)
    t = lay.at(OFF_DAILY_TASKS)
    tasks = [{'locked': b[t + 7 * i], 'claimed': b[t + 7 * i + 1], 'count': _u32(b, t + 7 * i + 2)}
             for i in range(N_DAILY_TASKS)]
    return {'reset': reset, 'done': done, 'combo_claimed': b[p + 12], 'goal': _u32(b, p + 13), 'tasks': tasks}


def daily_set(b, d):
    lay = Layout(b); p = lay.at(OFF_DAILY_TASKS_RESET)
    struct.pack_into('<QI', b, p, d['reset'], d['done'])
    b[p + 12] = d['combo_claimed']
    struct.pack_into('<I', b, p + 13, d['goal'])
    t = lay.at(OFF_DAILY_TASKS)
    for i, task in enumerate(d['tasks']):
        b[t + 7 * i] = task.get('locked', 0)
        b[t + 7 * i + 1] = task['claimed']
        struct.pack_into('<I', b, t + 7 * i + 2, task['count'])


def get_garage_level(b):
    return struct.unpack_from('<H', b, Layout(b).at(OFF_GARAGE_LEVEL))[0]


def set_garage_level(b, level):
    struct.pack_into('<H', b, Layout(b).at(OFF_GARAGE_LEVEL), level)


# ---- upgrade parts ("import parts") kept in the inventory until they are installed on a car ---------------
OFF_WILDCARDS = 347            # wildcardBlueprints: u32 5, then per car class u32 count + n x {u8 tier, u32 amount}
OFF_OVERCLOCK_CHIPS = 585      # u32 inventory.overclockChips (last inventory field, right before the user name)
OFF_UPGRADES = 375             # 4 stats x {uncommonItems u32, u32 5, 5 car classes x {rareItems u32, freeUpgrades u32}}
UPGRADES_STAT_SIZE = 48


def _part_at(b, stat, car_class=None):
    p = Layout(b).at(OFF_UPGRADES) + UPGRADES_STAT_SIZE * stat
    return p if car_class is None else p + 8 + 8 * car_class


def get_parts(b, stat, car_class=None):
    """uncommon parts of a stat (car_class None) or rare parts of a stat and car class"""
    return _u32(b, _part_at(b, stat, car_class))


def set_parts(b, stat, car_class, amount):
    struct.pack_into('<I', b, _part_at(b, stat, car_class), amount)


# ---- wildcard blueprints: per car class a list of {u8 tier (star), u32 amount} -------------------------------
def get_wildcards(b, car_class):
    """-> {tier: amount}"""
    p = Layout(b).at(OFF_WILDCARDS + 4 + 4 * car_class)
    n = _u32(b, p)
    return {b[p + 4 + 5 * i]: _u32(b, p + 5 + 5 * i) for i in range(n)}


# most wildcards of one class and star a player can keep (wiki, before the Touge Masters update): stars 1-3: 10,
# star 4: 8, star 5: 6.  Rewards above the limit are lost.
WILDCARD_LIMIT = {1: 10, 2: 10, 3: 10, 4: 8, 5: 6}


def give_wildcards(b, car_class, tier, amount):
    """-> (old, new) with the limit applied"""
    o = get_wildcards(b, car_class).get(tier, 0)
    n = max(o, min(o + amount, WILDCARD_LIMIT.get(tier, 0)))
    if n != o:
        set_wildcards(b, car_class, tier, n)
    return o, n


def set_wildcards(b, car_class, tier, amount):
    """entries with amount 0 are kept (the list only grows)"""
    p = Layout(b).at(OFF_WILDCARDS + 4 + 4 * car_class)
    n = _u32(b, p)
    for i in range(n):
        if b[p + 4 + 5 * i] == tier:
            struct.pack_into('<I', b, p + 5 + 5 * i, amount)
            return
    b[p + 4 + 5 * n:p + 4 + 5 * n] = struct.pack('<BI', tier, amount)
    struct.pack_into('<I', b, p, n + 1)


def get_next_free_box(b):
    return struct.unpack_from('<Q', b, Layout(b).at(OFF_GACHA_NEXT_FREE_BOX))[0]


def set_next_free_box(b, when):
    struct.pack_into('<Q', b, Layout(b).at(OFF_GACHA_NEXT_FREE_BOX), int(when))



# ---- import parts installed on a car: per stat a list of the filled slot ids ------------------------------------
def get_items(b, car_id, stat):
    v = find_car(b, car_id)
    if v is None:
        return []
    p = v + (CAR_STATS + 5 * stat)
    n = _u32(b, p + 1)
    return list(struct.unpack_from('<%dI' % n, b, p + 5))


def add_item(b, car_id, stat, slot_id):
    v = find_car(b, car_id)
    p = v + (CAR_STATS + 5 * stat)
    n = _u32(b, p + 1)
    b[p + 5 + 4 * n:p + 5 + 4 * n] = struct.pack('<I', slot_id)
    struct.pack_into('<I', b, p + 1, n + 1)


def get_epic_parts(b, car_id):
    v = find_car(b, car_id)
    return _u32(b, v + CAR_EPIC_ITEMS) if v is not None else 0


def set_epic_parts(b, car_id, amount):
    struct.pack_into('<I', b, find_car(b, car_id) + CAR_EPIC_ITEMS, amount)


def clear_contract(b):
    lay = Layout(b); p = lay.at(OFF_SPONSOR_CONTRACT)
    if lay.contract_set:
        b[p:p + 23] = b'\x00'


def completed_contracts(b):
    """{contract id: times completed}"""
    lay = Layout(b); p = lay.at(OFF_SPONSOR_COMPLETED) + 4
    return dict(struct.unpack_from('<HI', b, p + COMPLETED_SIZE * i) for i in range(lay.n_completed))


def add_completed_contract(b, contract_id):
    lay = Layout(b); p = lay.at(OFF_SPONSOR_COMPLETED)
    for i in range(lay.n_completed):
        q = p + 4 + COMPLETED_SIZE * i
        if struct.unpack_from('<H', b, q)[0] == contract_id:
            struct.pack_into('<I', b, q + 2, struct.unpack_from('<I', b, q + 2)[0] + 1)
            return
    end = p + 4 + COMPLETED_SIZE * lay.n_completed
    b[end:end] = struct.pack('<HI', contract_id, 1)
    struct.pack_into('<I', b, p, lay.n_completed + 1)


def get_next_sponsor_box(b):
    return struct.unpack_from('<Q', b, Layout(b).at(OFF_GACHA_NEXT_SPONSOR_BOX))[0]


def set_next_sponsor_box(b, when):
    struct.pack_into('<Q', b, Layout(b).at(OFF_GACHA_NEXT_SPONSOR_BOX), int(when))

def init_vault(b, tickets=10, now=None):
    """Initialise les tickets Showroom et répare le profil si un slot avait écrasé les 14 octets suivants."""
    now = int(now or time.time())
    lay = Layout(b)
    # Si un slot a été écrit avec l'ancien pack_into sans allonger le profil, on réinsère les 14 octets à zéro
    if lay.n_vault_slots == 1 and lay.at(OFF_SPONSOR_COMPLETED) + 4 > len(b):
        p_slots = lay.at(OFF_VAULT_SLOTS)
        b[p_slots + 18:p_slots + 18] = bytes(14)
        _layout_cache[0] = None
        lay = Layout(b)
    p_tk = lay.at(OFF_VAULT_TICKETS)
    old_tickets, old_refill = struct.unpack_from('<IQ', b, p_tk)
    if old_refill == 0:
        b[p_tk:p_tk + 12] = int(tickets).to_bytes(4, 'little') + int(now).to_bytes(8, 'little')
    
def _u16_le(v):
    return int(v).to_bytes(2, 'little')

def _u32_le(v):
    return int(v).to_bytes(4, 'little')

def _u64_le(v):
    return int(v).to_bytes(8, 'little')

def set_vault_slot(b, slot_id, event_id, timestamp=None):
    """Met à jour un slot existant ou insère les 14 octets d'un nouveau slot."""
    timestamp = int(timestamp or time.time())
    lay = Layout(b)
    p = lay.at(OFF_VAULT_SLOTS)
    n = _u32(b, p)
    slot_bytes = (
        int(slot_id).to_bytes(2, 'little')
        + int(event_id).to_bytes(4, 'little')
        + int(timestamp).to_bytes(8, 'little')
    )

    # Si le slot existe déjà, on le met à jour sur place
    for i in range(n):
        q = p + 4 + i * VAULT_SLOT_SIZE
        cur_slot = int.from_bytes(b[q:q + 2], 'little')
        if cur_slot == slot_id:
            b[q:q + VAULT_SLOT_SIZE] = slot_bytes
            return

    # Sinon, on INSÈRE les 14 octets à la fin de la liste des slots
    end = p + 4 + n * VAULT_SLOT_SIZE
    b[end:end] = slot_bytes
    b[p:p + 4] = int(n + 1).to_bytes(4, 'little')

def get_vault_tickets(b):
    lay = Layout(b)
    return struct.unpack_from('<IQ', b, lay.at(OFF_VAULT_TICKETS))

def set_vault_tickets(b, tickets, refill_time=None):
    lay = Layout(b)
    p = lay.at(OFF_VAULT_TICKETS)
    old_tickets, old_refill = struct.unpack_from('<IQ', b, p)
    if refill_time is None:
        refill_time = old_refill or int(time.time())
    struct.pack_into('<IQ', b, p, max(0, tickets), int(refill_time))
    return old_tickets, int(refill_time)
    
def get_vault_slots(b):
    lay = Layout(b)
    p = lay.at(OFF_VAULT_SLOTS)
    n = _u32(b, p)
    slots = []
    for i in range(n):
        slot_id, event_id, ts = struct.unpack_from('<HIQ', b, p + 4 + i * VAULT_SLOT_SIZE)
        slots.append({'slot_id': slot_id, 'event_id': event_id, 'timestamp': ts})
    return slots

def remove_vault_slot(b, slot_id=0):
    """Supprime un slot Showroom (14 octets) de la liste des slots occupés."""
    lay = Layout(b)
    p = lay.at(OFF_VAULT_SLOTS)
    n = _u32(b, p)
    for i in range(n):
        q = p + 4 + i * VAULT_SLOT_SIZE
        cur_slot, ev_id, _ = struct.unpack_from('<HIQ', b, q)
        # Never delete the sole occupied slot as a fallback for an unknown ID.
        # A stale/malformed request must not remove an unrelated active Showroom event.
        if cur_slot == slot_id:
            del b[q:q + VAULT_SLOT_SIZE]
            b[p:p + 4] = int(n - 1).to_bytes(4, 'little')
            _layout_cache[0] = None
            return cur_slot, ev_id
    return slot_id, 0

