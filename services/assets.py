"""Iris - remote assets (Foxy "asset" service):  GET /v1/assets/{client_id}/{name}[/metadata|/url]

Files are served from a9emu/assets/<name>.  Missing assets answer 404, which the client tolerates for
GameOptions and compliancy.json.
"""
import os, hashlib
from core import app, Response, log

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'assets')

# built-in defaults for assets the client asks for during start-up
DEFAULTS = {
    'game_object': b'{}',
    # Some Android 4.7.0d clients request GameOptions and its metadata during a
    # later launch. Return a stable empty JSON asset instead of a 404 so this
    # optional bootstrap request cannot abort startup.
    'GameOptions': b'{}',
}


def _load(name):
    path = os.path.join(ROOT, os.path.basename(name))
    try:
        with open(path, 'rb') as f:
            return f.read()
    except OSError:
        return DEFAULTS.get(name)


def _stores(client_id):
    # one store per build: the Samsung Android build wants exactly its own store type
    return ['samsung'] if client_id.endswith(':samsung') else ['google', 'steam']


def _compliancy(client_id):
    """compliancy.json for any client: its own ClientID, every store type, one permissive rule set"""
    import json
    rules = {'age_ranges': [{'name': 'adult', 'min_age': 0, 'max_age': 200, 'restrictionList': ''}]}
    STORES = _stores(client_id)
    names = ['RotW', 'Mixt_Standard'] + STORES
    doc = {'JsonVersion': '20.0.1', 'LegislationVersion': 'LEGO_ADS_20.0.1', 'PID': '0', 'ClientID': client_id,
           'LegislationTypes': ['RotW'], 'StoreType': STORES}
    for a in names:
        doc[a] = {b: rules for b in names if b != a}
    return json.dumps(doc, indent=1).encode()


@app.route('GET', '/v1/assets/{client_id}/{name}')
def get_asset(req):
    data = _compliancy(req.params['client_id']) if req.params['name'] == 'compliancy.json' else _load(req.params['name'])
    if data is None:
        return Response(404, {'error': 'asset not found'})
    etag = hashlib.md5(data).hexdigest()
    if req.headers.get('if-none-match', '').strip('"') == etag:
        return Response(304, b'', headers={'ETag': '"%s"' % etag})
    return Response(200, data, ctype='application/octet-stream', headers={'ETag': '"%s"' % etag})


@app.route('GET', '/v1/assets/{client_id}/{name}/metadata')
def get_asset_metadata(req):
    data = _load(req.params['name'])
    if data is None:
        return Response(404, {'error': 'asset not found'})
    return {'hash': hashlib.md5(data).hexdigest(), 'size': len(data), 'path': req.params['name']}
