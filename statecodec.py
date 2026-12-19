"""User state codec: JSON (as dumped by the client into user_state.json) <-> wire/binary form.

The binary form is a plain in-order dump of the JSON tree:
    bool -> u8, integer -> u32 (unless overridden), float -> f32, string -> u32 length + bytes,
    timestamp ("YYYY-MM-DD hh:mm:ssZ") -> i64 seconds?, list -> u32 count + items, object -> its members in order.
Field widths that differ from the defaults are listed in OVERRIDES (key = path with list indices removed).
"""
import json, re, struct, calendar, time

TS = re.compile(r'^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d)(?:\.(\d+))?Z?$')

# path (indices stripped) -> type name:  u8 u16 u32 u64 i64 f32 f64 str ts8 ts4 skip
OVERRIDES = {}


def norm(path):
    return re.sub(r'\[\d+\]', '[]', path)


def kind_of(path, v):
    k = OVERRIDES.get(norm(path))
    if k:
        return k
    if isinstance(v, bool):
        return 'u8'
    if isinstance(v, int):
        return 'u32'
    if isinstance(v, float):
        return 'f32'
    if isinstance(v, str):
        return 'ts8' if TS.match(v) else 'str'
    raise TypeError('%s: %r' % (path, v))


SIZES = {'u8': 1, 'u16': 2, 'u32': 4, 'u64': 8, 'i64': 8, 'f32': 4, 'f64': 8, 'ts8': 8, 'ts4': 4, 'skip': 0}
FMT = {'u8': '<B', 'u16': '<H', 'u32': '<I', 'u64': '<Q', 'i64': '<q', 'f32': '<f', 'f64': '<d'}


def ts_to_int(s):
    m = TS.match(s)
    y, mo, d, h, mi, se = (int(x) for x in m.groups()[:6])
    return calendar.timegm((y, mo, d, h, mi, se, 0, 0, 0))


def walk(v, path=''):
    """yield (path, kind, value) leaves in serialisation order; lists yield a ('count') leaf first"""
    if isinstance(v, dict):
        for k, x in v.items():
            yield from walk(x, path + '/' + k)
    elif isinstance(v, list):
        yield path + '#', OVERRIDES.get(norm(path) + '#', 'u32'), len(v)
        for i, x in enumerate(v):
            yield from walk(x, '%s[%d]' % (path, i))
    else:
        yield path, kind_of(path, v), v


def encode_leaf(kind, v):
    if kind == 'skip':
        return b''
    if kind == 'str':
        b = v.encode()
        return struct.pack('<I', len(b)) + b
    if kind in ('ts8', 'ts4'):
        n = ts_to_int(v) if isinstance(v, str) else int(v)
        return struct.pack('<q' if kind == 'ts8' else '<i', n)
    if kind in ('f32', 'f64'):
        return struct.pack(FMT[kind], float(v))
    if isinstance(v, str):          # enum given by name but stored as number: not supported yet
        raise TypeError('string for numeric kind %s: %r' % (kind, v))
    return struct.pack(FMT[kind], int(v) & ((1 << (8 * SIZES[kind])) - 1))


def encode(state_json):
    """state_json: the whole user_state.json object (with _@sig/_@ver/_@dat)"""
    out = bytearray()
    out += struct.pack('<I', state_json['_@sig'])
    ver = state_json['_@ver']
    out += struct.pack('<HHH', ver['_@major'], ver['_@minor'], ver['_@build'])
    for path, kind, v in walk(state_json['_@dat']):
        out += encode_leaf(kind, v)
    return bytes(out)


def layout(state_json):
    """[(offset, size, path, kind, value)] as predicted by the current rules"""
    off = 10; res = []
    for path, kind, v in walk(state_json['_@dat']):
        b = encode_leaf(kind, v)
        res.append((off, len(b), path, kind, v)); off += len(b)
    return res, off
