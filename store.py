"""Tiny JSON-file persistence for accounts and per-user blobs."""
import json, os, threading, uuid, time

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')
os.makedirs(DATA, exist_ok=True)
_lock = threading.Lock()


def _path(name):
    return os.path.join(DATA, name)


def load(name, default=None):
    try:
        with open(_path(name), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {} if default is None else default


def save(name, obj):
    with _lock:
        tmp = _path(name) + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(obj, f, indent=1, ensure_ascii=False)
        os.replace(tmp, _path(name))


def read_bytes(name):
    try:
        with open(_path(name), 'rb') as f:
            return f.read()
    except OSError:
        return None


def write_bytes(name, data):
    os.makedirs(os.path.dirname(_path(name)), exist_ok=True)
    with open(_path(name), 'wb') as f:
        f.write(data)


# ---- accounts ------------------------------------------------------------
def accounts():
    return load('accounts.json', {'by_credential': {}, 'users': {}, 'tokens': {}})


def get_or_create_user(credential):
    db = accounts()
    fed = db['by_credential'].get(credential)
    if not fed:
        fed = str(uuid.uuid4())
        db['by_credential'][credential] = fed
        db['users'][fed] = {'fed_id': fed, 'credentials': [credential], 'created': int(time.time())}
        save('accounts.json', db)
    return db['users'][fed]


def new_token(fed_id, kind='access'):
    db = accounts()
    tok = uuid.uuid4().hex + uuid.uuid4().hex
    db['tokens'][tok] = {'fed_id': fed_id, 'kind': kind, 'created': int(time.time())}
    # keep the table small
    if len(db['tokens']) > 200:
        for k in sorted(db['tokens'], key=lambda k: db['tokens'][k]['created'])[:-100]:
            del db['tokens'][k]
    save('accounts.json', db)
    return tok


def user_by_token(tok):
    db = accounts()
    t = db['tokens'].get(tok)
    return db['users'].get(t['fed_id']) if t else None
