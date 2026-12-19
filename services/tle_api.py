"""Daily/TLE-only REST dependencies needed before race launch.

This module deliberately limits its routes to event ids active in calendar_push.load_tle_events().
It does not replace general account, career, shop, or Legend Pass routes.
"""
import os
import time
import base64
from core import app, Response, log
import store

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORAGE = os.path.join(HERE, 'data', 'storage')
PLAYBACKS = os.path.join(HERE, 'data', 'playbacks')
MAGIC = (bytes.fromhex('01afea616e676965'), bytes.fromhex('02afea616e676965'))
# Verified Steam 4.7.0d built-in playback that the reference server served successfully
# on a first TLE run (server.log, 2026-11-03 16:54:15).
PREFERRED_GENERIC_PLAYBACK = '397F9F6F7B02F817.angie'
_EMBEDDED_GENERIC_PLAYBACK_B64 = (
    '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'
    'B0wu6//3//v/AVOY+//9//5/wEQZ/3//v/8fMEHV/9//7/8HzAv5//f/+/8B0zH///3//n/AQHYQ/Pn//f/+f8C8O/5//7//HzDd'
    'nf/f/+//B8wy6//3//v/AbO7+//9//5/wJwq/3//v/8fMJXZB+D/7/8HzCH6//f/+/8BU3f///3//n/AAM0hAPr//f/+f8DEO/5/'
    '/7//HzDfHWT3JsTKjf2IeSs2BwHTzPr//f8mgMDs7v5//7//HzCnyv/fA/D/B0xl9v/3//v/AXOI/v/9//5/wNTd/3//v/8fMODX'
    'joD+f/+//x8w8Y7/3//v/wfMd+f/9//7/wHTzPr//f/+f8Ds7v5//7//HzCnyv/f/+//B0xl9v/3//v/AXOI/v/9//5/wNTd/3//'
    'v/8fMOCeCoEegP+//x8w8Y7/3//v/wfMd+f/9//7/wHTzPr//f/+f8Ds7v5//7//HzCpSmT3JsTKjf2IeSs2BwFzmf3//f8mgMAU'
    'ov9//7//HzB19//fA/D/Bwx0dFOg/9//7/8HTLzj//f/+/8B8935//3//n/ANLP+f/+//x8wu7v/3//v/wdMqvL/9//7/wFzmf3/'
    '/f/+f8AUov9//7//HzB19//f/+//BwwwQWSg/9//7/8HTLzj//f/+/8B8935//3//n/ANLMegP+//x8wu7v/3//v/wdMqvL/9//7'
    '/wFzmf3//f/+f8AUov9//7//HzB1d2T3JsTKjf2IeSs2BwEDe0Md6P/3/5sAAhPv+P/9//5/wHx3/n8PwP8fMM2s/9//7/8HzO7u'
    '//f/+/8Bk6r8//3//n/AXGb/f/+//x8whej/3//v/wfMmP3/9//7/wHjjK4g6P/3//v/AfPd+P/9//5/wCxz/n//v/8fML2r/9//'
    '7/8HTKru//f/+/8Bk5n8//3//n/AHGIfgP+//x8wVeX/3//v/wdMiPz/9//7/wHT7v///f/+f8AgY7cI+v/9//5/wCwzkN2bECs3'
    '9iPmrdgcBMxm5v/3/5sAApOI+v/9//5/wFzV/n8PwP8fMCPC/9//7/8HTLzz//f/+/8B87v9//3//n/ALKL/f/+//x8wWfX/3//v'
    '/wcMvpiToP/f/+//B8wy4//3//v/AbOZ+f/9//5/wJyZ/n//v/8fMDWz/9//7/8HzADw//f/+/8B08z8//3//n/AdGYfgP+//x8w'
    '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'
)
CAR_BRANDS = {11: 'BMW', 269: 'Devel', 86: 'Koenigsegg', 160: 'Hennessey'}
BOARD_HEADERS = {'Cache-Control': 'max-age=2'}
POPULATION_FLOOR = 1000


def active_event_ids():
    try:
        import calendar_push
        return {str(e.get('id', '')) for e in calendar_push.load_tle_events() if e.get('id')}
    except Exception as exc:
        log('[TLE_API] cannot load active event ids: %r' % (exc,))
        return set()


def is_active_board(board):
    prefix = 'Leaderboard_'
    if not isinstance(board, str) or not board.startswith(prefix):
        return False
    return board[len(prefix):] in active_event_ids()


def _utc_stamp(value=None):
    value = time.time() if value is None else value
    return time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime(value))


def _credential(req):
    try:
        user = store.user_by_token(req.headers.get('access-token', '') or req.query.get('access_token', ''))
        if not user:
            return ''
        fed = str(user.get('fed_id') or '')
        return 'fed_id:' + fed if fed else ''
    except Exception:
        return ''


def _car_details(car):
    try:
        import cardb
        info = cardb.load().get(int(car), {})
        return {
            'carRank': int(info.get('rank') or 0),
            'car_name': str(info.get('name') or ''),
            'brand_name': CAR_BRANDS.get(int(car), ''),
        }
    except Exception:
        return {'carRank': 0, 'car_name': '', 'brand_name': ''}


def _seed_personal_entry(board, credential):
    """Ephemeral first-run personal-best row for the one Niko test event.

    The desktop reference's successful pre-race flow had a real authenticated player row
    and a non-null my_entry before it fetched playback. TEST6 only returned an NPC row,
    leaving my_entry=null on a fresh Android profile. Mirror the response shape of the
    reference player's own row without writing a fake result into persistent storage.
    This bootstrap is restricted to the single diagnostic event and only used when the
    authenticated player has no stored result for it.
    """
    event_id = board[len('Leaderboard_'):] if isinstance(board, str) and board.startswith('Leaderboard_') else ''
    base_event_id = '53cb96c8-cbd1-11e7-8e37-0242ac140005-niko120'
    is_test15_probe = event_id.startswith(base_event_id + '-probe-')
    if (event_id != base_event_id and not is_test15_probe) or not credential:
        return None
    updated = int(time.time())
    car = 269  # Devel Sixteen from the developer's known-good reference row.
    details = _car_details(car)
    try:
        import business
        display_name = str(business.load_settings().get('name') or 'Player')
    except Exception:
        display_name = 'Player'
    return {
        'id': str(credential),
        'credential': str(credential),
        'display_name': display_name,
        'index': 1,
        'rank': 1,
        'score': 76292.38,
        'last_update': _utc_stamp(updated),
        'leaderboard': board,
        'eventId': event_id,
        'bestTimeInMicroseconds': 76292380,
        'timestamp': updated,
        'carId': car,
        'carRank': details['carRank'] or 4071,
        'isCarOverclocked': False,
        # Android's ARM64 LeaderboardRow optional-car decoder reads these exact
        # underscore-prefixed members from the row object. Keep the REST aliases
        # above for other clients, but provide the fields the Android parser consumes.
        '_carId': car,
        '_carRank': details['carRank'] or 4071,
        '_isCarOverclocked': False,
        'car_name': details['car_name'] or 'Sixteen',
        'brand_name': details.get('brand_name') or 'Devel',
        '_tle_bootstrap': True,
    }


def _board_rows(board, ascending=True):
    try:
        db = store.load('leaderboards.json', {}).get(board, {})
    except Exception:
        db = {}
    if not isinstance(db, dict):
        db = {}
    ordered = sorted(db.items(), key=lambda kv: float(kv[1].get('score', 0)), reverse=not ascending)
    result = []
    for index, (credential, item) in enumerate(ordered, 1):
        if not isinstance(item, dict):
            continue
        updated = int(item.get('updated', time.time()))
        entry = {
            'id': str(credential),
            'credential': str(credential),
            'display_name': str(item.get('display_name') or 'Player'),
            'index': index,
            'rank': index,
            'score': float(item.get('score', 0)),
            'last_update': _utc_stamp(updated),
            'leaderboard': board,
            'eventId': board[len('Leaderboard_'):] if board.startswith('Leaderboard_') else board,
            'bestTimeInMicroseconds': int(float(item.get('score', 0)) * 1000),
            'timestamp': updated,
        }
        if item.get('car') is not None:
            car = int(item['car'])
            details = _car_details(car)
            overclocked = bool(item.get('overclock', False))
            entry.update({
                'carId': car,
                'carRank': details['carRank'],
                'isCarOverclocked': overclocked,
                # Exact Android native model field names; these are top-level row keys.
                '_carId': car,
                '_carRank': details['carRank'],
                '_isCarOverclocked': overclocked,
                'car_name': details['car_name'],
                'brand_name': details['brand_name'],
            })
        result.append(entry)

    result.sort(key=lambda row: float(row.get('score', 0)), reverse=not ascending)
    for index, row in enumerate(result, 1):
        row['rank'] = row['index'] = index
    return result


def _envelope(board, req, order='asc', limit=100, offset=0, around=False):
    all_rows = _board_rows(board, order == 'asc')
    mine_key = _credential(req)
    mine = next((row for row in all_rows if row.get('credential') == mine_key), None) if mine_key else None
    bootstrap = False
    if mine is None and mine_key:
        personal = _seed_personal_entry(board, mine_key)
        if personal is not None:
            all_rows.append(personal)
            all_rows.sort(key=lambda row: float(row.get('score', 0)), reverse=order != 'asc')
            for index, row in enumerate(all_rows, 1):
                row['rank'] = row['index'] = index
            mine = next((row for row in all_rows if row.get('credential') == mine_key), None)
            bootstrap = mine is not None
    if around and mine in all_rows:
        index = all_rows.index(mine)
        half = max(limit // 2, 1)
        page = all_rows[max(0, index-half):index+half+1][:limit]
    elif around:
        page = []
    else:
        page = all_rows[offset:offset+limit]
    wire_page = [dict(row) for row in page]
    wire_mine = dict(mine) if mine is not None else None
    for row in wire_page:
        row.pop('_tle_bootstrap', None)
    if wire_mine is not None:
        wire_mine.pop('_tle_bootstrap', None)
    return {
        'id': board,
        'created': _utc_stamp(),
        'total_entries': max(len(all_rows), POPULATION_FLOOR),
        'division': 'global',
        'data': wire_page,
        'my_entry': wire_mine,
        '_tle_bootstrap_mine': bootstrap,
    }


def _int_query(req, key, default, low, high):
    try:
        return max(low, min(high, int(req.query.get(key, default) or default)))
    except (TypeError, ValueError, OverflowError):
        return default


@app.route('GET', '/v1/leaderboards/{order}/{board}')
def tle_leaderboard(req):
    board = req.params.get('board', '')
    if not is_active_board(board):
        return Response(404, {'error': 'not found'})
    order = req.params.get('order', 'asc')
    limit = _int_query(req, 'limit', 100, 1, 200)
    offset = _int_query(req, 'offset', 0, 0, 1000000)
    body = _envelope(board, req, order, limit, offset, False)
    bootstrap = bool(body.pop('_tle_bootstrap_mine', False))
    log('[TLE_LEADERBOARD] board=%s rows=%d mine=%s limit=%d offset=%d bootstrap_my_entry=%s auth=%s' %
        (board, len(body['data']), bool(body['my_entry']), limit, offset, bootstrap, bool(_credential(req))))
    return Response(200, body, headers=BOARD_HEADERS)


@app.route('GET', '/v1/leaderboards/{order}/{board}/me')
def tle_leaderboard_me(req):
    board = req.params.get('board', '')
    if not is_active_board(board):
        return Response(404, {'error': 'not found'})
    limit = _int_query(req, 'limit', 100, 1, 200)
    body = _envelope(board, req, req.params.get('order', 'asc'), limit, 0, True)
    body.pop('_tle_bootstrap_mine', None)
    log('[TLE_LEADERBOARD] board=%s endpoint=me mine=%s rows=%d' %
        (board, bool(body['my_entry']), len(body['data'])))
    return Response(200, body, headers=BOARD_HEADERS)


@app.route('GET', '/v1/leaderboards/{order}/{board}/me/location')
def tle_leaderboard_me_location(req):
    board = req.params.get('board', '')
    if not is_active_board(board):
        return Response(404, {'error': 'not found'})
    limit = _int_query(req, 'limit', 100, 1, 200)
    body = _envelope(board, req, req.params.get('order', 'asc'), limit, 0, True)
    body.pop('_tle_bootstrap_mine', None)
    log('[TLE_LEADERBOARD] board=%s endpoint=me/location mine=%s rows=%d' %
        (board, bool(body['my_entry']), len(body['data'])))
    return Response(200, body, headers=BOARD_HEADERS)


def _event_from_playback_key(key):
    prefix = 'playback-tle-ghost-'
    if not key.startswith(prefix):
        return None
    event_id = key[len(prefix):]
    return event_id if event_id in active_event_ids() else None


def _valid_playback(blob):
    return isinstance(blob, (bytes, bytearray)) and len(blob) > 64 and any(blob.startswith(m) for m in MAGIC)


def _event_packaged_playback(event_id):
    # The exact Niko30 replay was downloaded successfully in the developer's Windows trace
    # (HTTP 200, valid v2 ANGIE, Devel Sixteen). Reuse it only for the matching Niko110 test
    # event because the staged Niko100/Niko110 event blobs are byte-identical.
    if event_id == '53cb96c8-cbd1-11e7-8e37-0242ac140005-niko120':
        path = os.path.join(PLAYBACKS, 'tle_ghost_niko120.angie')
        try:
            with open(path, 'rb') as f:
                blob = f.read()
            if _valid_playback(blob):
                return blob, 'packaged-niko120-reference-niko90'
        except OSError:
            pass
    return None, 'no-event-playback'


def _generic_playback():
    # Prefer installed playback files. Android builds may keep the ZIP asset but omit
    # data/playbacks from the extracted runtime tree, so retain one known-good 4.7.0d
    # ANGIE replay in this module as a final deterministic fallback.
    try:
        names = sorted(os.listdir(PLAYBACKS))
    except OSError:
        names = []
    preferred = [PREFERRED_GENERIC_PLAYBACK] if PREFERRED_GENERIC_PLAYBACK in names else []
    for name in preferred + [x for x in names if x not in preferred]:
        path = os.path.join(PLAYBACKS, name)
        try:
            with open(path, 'rb') as f:
                blob = f.read()
            if _valid_playback(blob):
                return blob, name
        except OSError:
            continue
    try:
        blob = base64.b64decode(_EMBEDDED_GENERIC_PLAYBACK_B64, validate=True)
        if _valid_playback(blob):
            return blob, 'embedded-4.7.0d-fallback'
    except Exception as exc:
        log('[TLE_GHOST] embedded generic playback decode failed: %r' % (exc,))
    return None, 'missing'


@app.route('*', '/v1/data/{account}/{key}')
def tle_playback_data(req):
    key = os.path.basename(req.params.get('key', ''))
    event_id = _event_from_playback_key(key)
    if event_id is None:
        return Response(404, {'error': 'not found'})
    os.makedirs(STORAGE, exist_ok=True)
    exact = os.path.join(STORAGE, key)
    if req.method == 'GET':
        try:
            with open(exact, 'rb') as f:
                blob = f.read()
            source = 'event-specific'
        except OSError:
            blob, source = _event_packaged_playback(event_id)
            if blob is None:
                blob, source = _generic_playback()
        if not _valid_playback(blob):
            log('[TLE_GHOST] unavailable event=%s key=%s searched=%s' % (event_id, key, PLAYBACKS))
            return Response(503, {'error': 'TLE playback unavailable'})
        if source == 'embedded-4.7.0d-fallback':
            try:
                with open(exact, 'wb') as f:
                    f.write(blob)
                source = 'embedded-4.7.0d-fallback-cached'
            except OSError as exc:
                log('[TLE_GHOST] fallback cache skipped event=%s error=%r' % (event_id, exc))
        log('[TLE_GHOST] GET event=%s key=%s bytes=%d source=%s magic=%s' %
            (event_id, key, len(blob), source, blob[:8].hex()))
        return Response(200, blob, 'application/octet-stream')
    if req.method in ('POST', 'PUT'):
        out = os.path.join(STORAGE, 'out-' + key)
        with open(out, 'wb') as f:
            f.write(req.body)
        log('[TLE_GHOST] %s event=%s key=%s bytes=%d' % (req.method, event_id, key, len(req.body)))
        return Response(200, b'', 'application/octet-stream')
    return Response(405, {'error': 'method not allowed'})
