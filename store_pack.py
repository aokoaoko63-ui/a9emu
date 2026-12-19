"""TEST20 limited-shop pack: five fixed 3-BP draws from the C-class roster, 100 tokens."""
import json, os, struct, time, zlib, random
HERE = os.path.dirname(os.path.abspath(__file__))
EVENT_ID = '7a9e5b10-5e0a-4c1d-9a31-a9e0005b0a02'
GACHA_ID = 990001
PRODUCT = 'gacha_box_990001'
PRICE_TOKENS = 100
CARDS_PER_PACK = 5
BLUEPRINTS_PER_CARD = 3
ROOT_KEY = 0xD90F9B24
POOL_KEY = 0x5B0A000000002
TLBOX_TYPE = 0x7352C5E4
POOL_TYPE = 0x842B4B0D
REVISION = 0xCC723E45C2D635CF
VERSION = 14

def _s(s):
    b = s.encode('utf-8'); return struct.pack('<I', len(b)) + b

LANG_ENTRY = bytes.fromhex('6e650000000000002d2d2d2d000000002d2d000000000000')
def _text(s):
    return struct.pack('<QI', zlib.crc32(s.encode('utf-8')), 1) + LANG_ENTRY + _s(s) + _s(s)

def _cars():
    import cardb
    return sorted(int(cid) for cid, meta in cardb.load().items() if int(meta.get('class', -1)) == 2)

def _pool(cars):
    if not cars: raise RuntimeError('C-class car roster empty')
    out = struct.pack('<I', len(cars))
    base, rem = divmod(100000, len(cars))
    for i, car in enumerate(cars):
        weight = base + (1 if i < rem else 0)
        out += b'\x01\x00' + struct.pack('<QQQ', car, BLUEPRINTS_PER_CARD, weight) + b'\x00\x00\x00'
    return out

def _floats(cars):
    import cardb
    meta = cardb.load(); n = max(1, len(cars))
    vals = [0.0] * 18
    for car in cars:
        stars = int((meta.get(car) or {}).get('stars', 4))
        vals[0 if stars <= 3 else (1 if stars == 4 else 2)] += 1.0/n
    return vals

def _slot(ref, vals):
    vals = list(vals) + [0.0] * (18-len(vals))
    return struct.pack('<QQQ', 1, 1, ref) + struct.pack('<18f', *vals[:18])

def event_db():
    cars = _cars(); floats = _floats(cars)
    root = struct.pack('<Q', GACHA_ID) + b'\x00'
    root += _slot(POOL_KEY, floats) + _slot(POOL_KEY, floats)
    root += b'\x01' + b'\x00' + _s(PRODUCT) + _s(PRODUCT)
    root += struct.pack('<Q', 99) + b'\x00'
    root += _text('C-CLASS BLUEPRINT PACK')
    root += _text('5 cards. Each card gives 3 blueprints for a random C-Class car. Price: 100 tokens.')
    root += b'\x00\x00\x00' + struct.pack('<QQQ', 0,0,0)
    recs = [(ROOT_KEY, TLBOX_TYPE, struct.pack('<Q', ROOT_KEY) + bytes([1, VERSION]) + root),
            (POOL_KEY, POOL_TYPE, _pool(cars))]
    body = bytearray(); ents=[]
    for key, typ, data in recs:
        ents.append((key, 24+len(body), len(data), typ)); body.extend(data)
    header = struct.pack('<QQQ', REVISION, 24, 24+len(body))
    toc = struct.pack('<I',1) + struct.pack('<III',ROOT_KEY,0,1) + struct.pack('<Q',ROOT_KEY) + struct.pack('<I',0)
    toc += struct.pack('<I',len(ents)) + b''.join(struct.pack('<QQQQ',*e) for e in ents)
    return header + bytes(body) + toc

def calendar_event(now=None):
    now = int(now or time.time()); start=(now//86400-1)*86400; end=(now//86400+30)*86400
    db = event_db()
    return {'id': EVENT_ID, 'start': start, 'end': end, 'participation': start, 'db': db,
            'etag': '%08x' % zlib.crc32(db), 'version': 1}

def request_matches(params):
    p = bytes(params or b'')
    markers = (struct.pack('<I',GACHA_ID), struct.pack('<Q',GACHA_ID), PRODUCT.encode('ascii'), EVENT_ID.encode('ascii'))
    return any(marker in p for marker in markers)

def roll_rewards(rng=None):
    rng = rng or random
    cars = _cars()
    if not cars: raise RuntimeError('C-class car roster empty')
    return [{'kind': 0, 'id': int(rng.choice(cars)), 'amount': BLUEPRINTS_PER_CARD, 'weight': 1}
            for _ in range(CARDS_PER_PACK)]

def price_entry():
    return {'category': [], 'hidden': False, 'replaced_quantity': None,
            'item': PRODUCT, '_id': PRODUCT, 'quantity': 1,
            'billing_methods': [{'replaced_price': None, 'type': 'offline', 'name': 'offline',
                'key': '%08x' % zlib.crc32(PRODUCT.encode('ascii')),
                'price': [{'currency': 'tokens', 'price': PRICE_TOKENS}]}]}
