"""Osiris event API for Car Hunt plus the isolated Legend Pass event.

The original implementation returned only row zero from osiris_events_cfg.json and
hard-coded the Car Hunt UUID in every endpoint. Once Legend Pass was added to the
client's participation list, requests for the pass UUID received 404. This module
keeps the existing Car Hunt record unchanged and synthesizes a distinct pass record.
"""
import base64, copy, datetime, json, os, time
from core import app, Response, log

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CFG = os.path.join(ROOT, 'gamedata', 'osiris_events_cfg.json')
CAR_HUNT_ID = 'ca7a1e70-4a9c-4700-9000-000000000001'


def _load_rows():
    try:
        with open(CFG, encoding='utf-8-sig') as f:
            rows = json.load(f)
        return rows if isinstance(rows, list) else []
    except (OSError, ValueError) as exc:
        log('Osiris event config unavailable: %r' % (exc,))
        return []


def _utc_text(epoch):
    return time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime(int(epoch)))


def _legend_pass_row(rows):
    """Create an API event record whose ID and payload match season_v14 and calendar push."""
    try:
        import season_v14
        cfg = season_v14.config()
        probe_bytes = season_v14.load_probe()
        if cfg.get('enabled') is not True or len(probe_bytes) != 295:
            return None
        pass_id = season_v14.EVENT_ID
        db = season_v14.event_db()
        seed = next((e for e in rows if e.get('id') == CAR_HUNT_ID), rows[0] if rows else None)
        if not seed:
            raise ValueError('cannot synthesize Legend Pass API event without a base event schema')
        row = copy.deepcopy(seed)
        now = int(time.time())
        start = season_v14.season_start(now)
        end = season_v14.season_end(now)
        row['id'] = pass_id
        row['name'] = 'Legend Pass'
        row['description'] = 'Legend Pass'
        row['start_date'] = _utc_text(start)
        row['end_date'] = _utc_text(end)
        row['status'] = 'started'
        row['participation_type'] = 'user'
        row['participation_end_date'] = _utc_text(end)
        row['_priority'] = 101
        row.setdefault('tournament', {}).setdefault('leaderboard', {})['name'] = 'Leaderboard_Legend_Pass'
        # The API's _template contains event_tuning as base64 text. Keep its schema,
        # but give this event the actual season database rather than Car Hunt's payload.
        template_raw = row.get('_template')
        if not isinstance(template_raw, str):
            raise ValueError('base event has no _template string')
        template = json.loads(template_raw)
        tuning = template['event_tuning']['_binary_value']['value']
        tuning['text_plain'] = base64.b64encode(db).decode('ascii')
        template['title'] = 'Legend Pass'
        template['description'] = 'Legend Pass'
        row['_template'] = json.dumps(template, ensure_ascii=False, separators=(',', ':'))
        # Do not change the embedded Car Hunt source row or its route behavior.
        return row
    except Exception as exc:
        log('Osiris Legend Pass event synthesis failed: %r' % (exc,))
        return None


def _tle_event_rows(rows):
    """Build REST event rows from the same resolved TLE source used by CalendarEventsLoaded.

    This deliberately uses calendar_push.load_tle_events rather than reopening tle_events.json,
    so an older persistent data/ directory cannot make the calendar and REST API disagree.
    """
    try:
        import calendar_push
        entries = calendar_push.load_tle_events()
    except Exception as exc:
        log('[TLE_OSIRIS] shared TLE loader failed: %r' % (exc,))
        return []
    if not entries:
        log('[TLE_OSIRIS] no active TLE entries resolved')
        return []
    seed = next((e for e in rows if str(e.get('id')) == CAR_HUNT_ID), rows[0] if rows else None)
    if not seed:
        log('[TLE_OSIRIS] no base event schema; TLE REST rows unavailable')
        return []
    out = []
    for entry in entries:
        try:
            event_id = str(entry['id']).strip()
            db = bytes(entry['db'])
            start = int(entry['start'])
            end = int(entry['end'])
            if not event_id or not db or end <= int(time.time()):
                continue
            title = str(entry.get('name') or 'Daily Event')
            description = str(entry.get('description') or title)
            row = copy.deepcopy(seed)
            template_raw = row.get('_template')
            if not isinstance(template_raw, str):
                continue
            template = json.loads(template_raw)
            tuning = template['event_tuning']['_binary_value']['value']
            tuning['text_plain'] = base64.b64encode(db).decode('ascii')
            template['title'] = title
            template['description'] = description
            row.update({
                'id': event_id,
                'name': title,
                'description': description,
                'start_date': _utc_text(start),
                'end_date': _utc_text(end),
                'status': 'started',
                'participation_type': 'user',
                'participation_end_date': _utc_text(end),
                '_priority': 100,
                '_template': json.dumps(template, ensure_ascii=False, separators=(',', ':')),
            })
            row.setdefault('tournament', {}).setdefault('leaderboard', {})['name'] = 'Leaderboard_' + event_id
            out.append(row)
            log('[TLE_OSIRIS] REST event registered id=%s name=%s blob=%d bytes source=%s' %
                (event_id, title, len(db), entry.get('blob_source', 'config')))
        except Exception as exc:
            log('[TLE_OSIRIS] skipped malformed TLE entry: %r' % (exc,))
    return out


def _career_flags_for_request(req):
    """Read the authenticated user's saved Career flag count for the 4.7.0d event gate."""
    try:
        from services.janus import current_user
        user = current_user(req) if req is not None else None
        if not user:
            return None
        settings_path = os.path.join(ROOT, 'data', 'settings.json')
        try:
            with open(settings_path, encoding='utf-8') as f:
                mode = json.load(f).get('mode', 'normal')
        except (OSError, ValueError, AttributeError):
            mode = 'normal'
        if mode != 'normal':
            return 999999
        fed = str(user.get('fed_id', ''))
        save_path = os.path.join(ROOT, 'data', 'save_%s.bin' % fed)
        if not os.path.isfile(save_path):
            return 0
        import profile, career
        with open(save_path, 'rb') as f:
            state = bytearray(f.read())
        return int(profile.read_career(state)['flags'])
    except Exception as exc:
        log('Osiris Legend Pass career gate failed closed: %r' % (exc,))
        return None


def _events(req=None):
    rows = _load_rows()
    out = list(rows)
    # Build TLE REST rows once; use the original Car Hunt row only as a schema template.
    # If configured, remove the broken Car Hunt instance from the active list while keeping
    # its on-disk template available for the synthesized TLE response.
    tle_rows = _tle_event_rows(rows)
    try:
        import calendar_push
        replace_car_hunt = bool(calendar_push.replace_car_hunt_enabled() and tle_rows)
    except Exception:
        replace_car_hunt = False
    if replace_car_hunt:
        out = [e for e in out if str(e.get('id')) != CAR_HUNT_ID]
    try:
        import season_v14
        season_v14.ensure_active_season()
        pass_id = season_v14.EVENT_ID
    except Exception:
        pass_id = ''
    # TLE events are independent of the Legend Pass career gate.
    out.extend(e for e in tle_rows if not any(str(x.get('id')) == str(e.get('id')) for x in out))
    flags = _career_flags_for_request(req) if req is not None else 999999  # internal diagnostics can inspect all events
    try:
        import career
        pass_unlocked = flags is not None and int(flags) >= career.UNLOCK_SHOP_FLAGS
    except Exception:
        pass_unlocked = False
    if pass_id and pass_unlocked and not any(e.get('id') == pass_id for e in out):
        pass_row = _legend_pass_row(rows)
        if pass_row is not None:
            out.append(pass_row)
            log('Osiris Legend Pass event registered id=%s' % pass_row['id'])
    return out


def _event(event_id=None, req=None):
    rows = _events(req)
    if event_id is None:
        return rows[0] if rows else None
    return next((e for e in rows if str(e.get('id')) == str(event_id)), None)


def _not_found(event_id=None):
    log('Osiris event not found id=%s' % event_id)
    return Response(404, {'error': 'event not found', 'id': event_id})


@app.route('GET', '/v1/events')
def list_events(req):
    rows = _events(req)
    log('Osiris list_events count=%d ids=%s' % (len(rows), ','.join(str(e.get('id')) for e in rows)))
    return rows


@app.route('GET', '/v1/events/{event_id}')
def get_event(req):
    event_id = req.params.get('event_id')
    e = _event(event_id, req)
    if not e:
        return _not_found(event_id)
    log('Osiris get_event id=%s name=%s' % (e.get('id'), e.get('name')))
    return e


@app.route('GET', '/v1/events/{event_id}/participation')
def event_participation(req):
    event_id = req.params.get('event_id')
    e = _event(event_id, req)
    if not e:
        return _not_found(event_id)
    log('Osiris participation GET id=%s' % event_id)
    return {'id': e['id'], 'status': 'participating', 'changed': _utc_text(time.time())}


@app.route('POST', '/v1/events/{event_id}/participation')
def join_event(req):
    event_id = req.params.get('event_id')
    e = _event(event_id, req)
    if not e:
        return _not_found(event_id)
    log('Osiris participation POST id=%s' % event_id)
    return {'id': e['id'], 'status': 'participating', 'changed': _utc_text(time.time())}


@app.route('GET', '/v1/events/{event_id}/leaderboard')
def event_leaderboard(req):
    event_id = req.params.get('event_id')
    e = _event(event_id, req)
    if not e:
        return _not_found(event_id)
    if e.get('id') == CAR_HUNT_ID:
        return {'name': 'Leaderboard_Car_Hunt_470', 'order': 'asc', 'entries': []}
    try:
        import season_v14
        if str(event_id) == str(season_v14.EVENT_ID):
            return {'name': 'Leaderboard_Legend_Pass', 'order': 'asc', 'entries': []}
    except Exception:
        pass
    return {'name': 'Leaderboard_' + str(event_id), 'order': 'asc', 'entries': []}
