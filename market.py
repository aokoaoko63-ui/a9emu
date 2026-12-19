"""The Legend Store ("black market"): eight slots the server fills; the client only shows them.

A slot (same layout in the profile and in the reaction that replaces all slots):
    u8 has_item [+ item], u32 total, u32 remaining, u32 currency, u32 basePrice, u32 stepAmount, u32 slotType
    item = u8 which (its own variant, not the one of the inventory reactions):
                      0 car blueprints {u32 car}, 1 {u32 car}, 2 {u32 enum},
                      3 customization  {visual or part, decal visual, car}   (not offered: ids are not known),
                      4 emoji {id}, 6 badge {id}, 7 wildcard blueprint {car class, tier},
                      5 import part    {u8 0, u32 stat} | {u8 1, u32 stat, u32 car class} | {u8 2, u32 car} (epic)
The client draws the slots column by column; the last two (6, 7) are its red "trade coins" column.

Rules (from the game's wiki): six goods for credits or tokens, each can be bought five times; two goods for
trade coins (currency 2), once each - epic import parts and blueprints of a few special cars; new goods every
day; up to three paid refreshes a day for 20, 80 and 200 tokens.  Prices are not in the game DB: the numbers
below are the emulator's own.

The offer is kept per player in data/market_<fed>.json.  It reaches the client with the first action of a
session (the client does not apply login reactions to the profile).
"""
import os, json, struct, time, random

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = 14
SLOTS, NORMAL_SLOTS = 8, 6
# A rotating key offer in a normal Legend Store slot. The client protocol has no confirmed
# dedicated key-slot variant, so it is serialized as the target car card; purchase grants the key flag.
# Key prices by game DB class id: 3=D, 2=C, 1=B, 0=A, 4=S.
KEY_TOKEN_PRICES = {3: 500, 2: 750, 1: 1000, 0: 1250, 4: 1500}
DEFAULT_KEY_TOKEN_PRICE = 1000
CREDITS, TOKENS, TRADE_COINS = 0, 1, 2
REFRESH_TOKENS = [20, 80, 200]
NORMAL_STOCK, TRADE_STOCK = 5, 1
# Blueprint prices (per card; not in the game DB - the emulator's own, lowered on 2026-10-14 after the user found
# the first ones far too high).  Car class numbers of the game DB: 3 = D, 2 = C, 1 = B, 0 = A, 4 = S.  A car costs
# a little more the later it joins the card packs (the garage level whose pack first contains it): +3 % per level.
BLUEPRINT_TOKENS = {3: 10, 2: 18, 1: 30, 0: 50, 4: 75}
BLUEPRINT_CREDITS = {3: 3000, 2: 5500, 1: 9000, 0: 15000, 4: 22500}
LEVEL_STEP = 0.03


def blueprint_price(car_class, level, currency):
    f = 1 + LEVEL_STEP * (max(1, level) - 1)
    if currency == TOKENS:
        return int(round(BLUEPRINT_TOKENS.get(car_class, 30) * f))
    return int(round(BLUEPRINT_CREDITS.get(car_class, 9000) * f / 100.0)) * 100


# import parts: the prices seen in a screenshot of the original store
UNCOMMON_CREDITS, UNCOMMON_TOKENS, RARE_CREDITS, RARE_TOKENS = 25000, 75, 80000, 240
TUTORIAL_SLOT = 4           # the slot the store tutorial points at (top right; the client draws column by column)
TUTORIAL_CAR = 14           # Camaro LT: the store's first-purchase tutorial gives its missing blueprints
# trade-coin goods: the 10000 of a later Asphalt Legends screenshot is far too much for this version, where a card
# trades for 10 / 20 / 40 coins (the user asked for game-like prices)
EPIC_TRADE_COINS, SPECIAL_BLUEPRINT_TRADE_COINS = 1000, 250
SPECIAL_CARS = [71, 102, 63, 83, 105]     # SIN R1 550, Shelby GR-1, Terzo Millennio, 812 Superfast, Leaf Nismo RC
# Showroom-exclusive cars are excluded from rotating Legend Store key offers.
SHOWROOM_EXCLUSIVE_KEY_CARS = {155, 194}  # Volkswagen W12 Coupe, Lamborghini Miura Concept


def _path(fed):
    return os.path.join(HERE, 'data', 'market_%s.json' % fed)


def new_offer(cars, owned, classes, rng=random, tutorial=False, key_cars=None):
    """cars: {car id: (class, garage level at which the car joins the card packs)} that may be offered as
    blueprints; owned: ids of owned cars (epic parts are per car); classes: car classes the player owns.
    The client shows the slots in columns: even slots are the top row (import parts, as in the original store),
    odd slots the bottom row (blueprints)."""
    pool = list(cars.items())
    rng.shuffle(pool)
    classes = sorted(set(classes)) or [3]
    stats = [0, 1, 2, 3]
    rng.shuffle(stats)
    parts = []
    for kind in rng.sample(['uncommon', 'uncommon', 'rare'], 3):
        tokens = rng.random() < 0.3
        if kind == 'rare':
            parts.append({'item': ['part', stats.pop(), rng.choice(classes)], 'currency': TOKENS if tokens else CREDITS,
                          'price': RARE_TOKENS if tokens else RARE_CREDITS})
        else:
            parts.append({'item': ['part', stats.pop(), None], 'currency': TOKENS if tokens else CREDITS,
                          'price': UNCOMMON_TOKENS if tokens else UNCOMMON_CREDITS})
    bps = []
    if tutorial:        # the first-purchase tutorial sells Camaro LT blueprints for credits
        pool = [x for x in pool if x[0] != TUTORIAL_CAR]
        # the store's first-purchase tutorial: "tap it to get the missing cards" - shown at the normal price, the
        # tutorial step gives the whole stock for free (business.act_ChangeMenuTutorialState)
        bps.append({'item': ['bp', TUTORIAL_CAR], 'currency': CREDITS, 'price': blueprint_price(3, 1, CREDITS)})
    while len(bps) < 3 and pool:
        car, (cls, level) = pool.pop()
        cur = TOKENS if rng.random() < 0.5 else CREDITS
        bps.append({'item': ['bp', car], 'currency': cur, 'price': blueprint_price(cls, level, cur)})
    while len(bps) < 3:                               # no cars known: one more part
        bps.append({'item': ['part', rng.randrange(4), None], 'currency': CREDITS, 'price': UNCOMMON_CREDITS})
    slots = []
    for i in range(3):
        slots += [parts[i], bps[i]]
    if tutorial:                                     # the tutorial points at the top slot of the third column
        slots[1], slots[TUTORIAL_SLOT] = slots[TUTORIAL_SLOT], slots[1]
    for s in slots:
        s['total'] = s['remaining'] = NORMAL_STOCK
    special = [c for c in SPECIAL_CARS]
    rng.shuffle(special)
    for i in range(SLOTS - NORMAL_SLOTS):
        if owned and (i == 0 or not special):
            s = {'item': ['epic', rng.choice(list(owned))], 'price': EPIC_TRADE_COINS}
        else:
            s = {'item': ['bp', special.pop()], 'price': SPECIAL_BLUEPRINT_TRADE_COINS}
        s.update(currency=TRADE_COINS, total=TRADE_STOCK, remaining=TRADE_STOCK)
        slots.append(s)
    # Replace a regular visible blueprint slot with a rotating key offer. Keep the server-side
    # item kind as 'key' so BlackMarketBuy grants CAR_UNLOCK_ITEM_OWNED, never blueprints.
    # Avoid duplicating a blueprint offer already present in this market.
    offered_bps = {s['item'][1] for s in slots if s['item'][0] == 'bp'}
    key_pool = key_cars if key_cars is not None else cars
    key_candidates = [car for car in key_pool
                       if car not in owned and car not in offered_bps
                       and car not in SHOWROOM_EXCLUSIVE_KEY_CARS]
    if key_candidates:
        key_car = rng.choice(key_candidates)
        # key_cars is a car_id -> class_id mapping in the live server. The fallback
        # also supports older callers where key_cars/cars may be sets or tuples.
        car_class = None
        if isinstance(key_pool, dict):
            value = key_pool.get(key_car)
            if isinstance(value, int):
                car_class = value
            elif isinstance(value, (tuple, list)) and value:
                car_class = value[0]
        if car_class is None:
            value = cars.get(key_car) if isinstance(cars, dict) else None
            if isinstance(value, (tuple, list)) and value:
                car_class = value[0]
        key_price = KEY_TOKEN_PRICES.get(car_class, DEFAULT_KEY_TOKEN_PRICE)
        slots[NORMAL_SLOTS - 1] = {'item': ['key', key_car], 'currency': TOKENS, 'price': key_price,
                                  'total': 1, 'remaining': 1}
    return slots


def load(fed, make_offer, now=None, garage_level=None):
    """Load today's inventory without silently rerolling it mid-day.

    The eligible-car pool for a new offer can change after a garage-level increase,
    but the existing daily inventory must remain stable until explicit refresh or
    the next UTC daily rotation.
    """
    day = int(now or time.time()) // 86400
    level = None if garage_level is None else max(1, int(garage_level))
    try:
        with open(_path(fed), encoding='utf-8') as f:
            m = json.load(f)
        valid = (m.get('v') == VERSION and m.get('day') == day
                 and isinstance(m.get('slots'), list) and len(m.get('slots')) == SLOTS)
        if valid:
            # Metadata only; do not re-roll slots or reset purchases/refreshes at level-up.
            if level is not None and m.get('garage_level') != level:
                m['garage_level'] = level
                save(fed, m)
            return m
        old_refreshes = (max(0, min(len(REFRESH_TOKENS), int(m.get('refreshes', 0))))
                         if m.get('day') == day else 0)
    except (OSError, ValueError, TypeError, AttributeError):
        old_refreshes = 0
    m = {'v': VERSION, 'day': day, 'refreshes': old_refreshes, 'slots': make_offer()}
    if level is not None:
        m['garage_level'] = level
    save(fed, m)
    return m


def save(fed, m):
    """Atomic inventory persistence; a force-close must not corrupt today's offers."""
    path = _path(fed)
    tmp = path + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(m, f, separators=(',', ':'))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass


def item_bytes(item):
    kind = item[0]
    # Legend Store item variant 1 is the dedicated car-key item; variant 0 is blueprints.
    # Keep the server-side kind as 'key' so the purchase handler grants the unlock item, not BPs.
    if kind == 'key':
        return bytes([1]) + struct.pack('<I', item[1])
    if kind == 'bp':
        return bytes([0]) + struct.pack('<I', item[1])
    if kind == 'epic':
        return bytes([5, 2]) + struct.pack('<I', item[1])
    stat, cls = item[1], item[2]
    return bytes([5, 0]) + struct.pack('<I', stat) if cls is None else bytes([5, 1]) + struct.pack('<II', stat, cls)


def slot_bytes(s):
    return bytes([1]) + item_bytes(s['item']) + struct.pack('<IIIIII', s['total'], s['remaining'], s['currency'],
                                                            s['price'], 0, 2)


def slots_reaction(m):
    """blackMarket reaction kind 1: all slots at once"""
    return bytes([0, 1]) + struct.pack('<I', SLOTS) + b''.join(slot_bytes(s) for s in m['slots'])


def slot_amount_reaction(slot, old, new):
    return bytes([0, 2, slot]) + struct.pack('<II', old, new)       # slot is one byte


def refreshes_reaction(old, new):
    return bytes([0, 3, old, new])                                   # refreshes used today, one byte each


def skip_item(r):
    """step a business.Reader over an item as the client sends it in BlackMarketBuy"""
    which = r.u8()
    if which == 5:
        form = r.u8()
        r.p += 8 if form == 1 else 4
    elif which in (0, 1, 2, 4, 6):
        r.p += 4
    elif which == 7:
        r.p += 8
    else:
        raise ValueError('legend store item kind %d' % which)


def tutorial_ok(m):
    """the store tutorial needs the free Camaro LT blueprints, still all there, in its slot"""
    sl = m['slots'][TUTORIAL_SLOT]
    return sl['item'] == ['bp', TUTORIAL_CAR] and sl['remaining'] == sl['total']
