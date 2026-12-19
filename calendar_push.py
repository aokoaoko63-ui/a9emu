"""Calendrier des evenements Osiris (PushMessage CalendarEventsLoaded).

Pourquoi : le client ne fabrique pas son calendrier tout seul.  Le vrai serveur le lui POUSSE apres le login
avec un message serveur de type 9 (PushMessage), sous-type 0 = CalendarEventsLoaded.  Chaque evenement
transporte sa propre petite base (dbRawData) : pour le Legend Pass, c'est la base qui contient la definition
de la saison (record 0xD90F9B23 = seasonPassId de seasonPassSystem).  Sans ce message, le calendrier du client
reste vide (pas de dossier Cache\\calendar, pas de calendarCache.toc) et l'etat seasonPassSystem pointe vers
un evenement que le client ne connait pas.

Format lu par Asphalt9 4.7.0 (verifie dans l'executable, ClientMessageDispatcher) :

    u8   9                      message serveur PushMessage (0 LogInResult ... 6 ActionResult ... 9 PushMessage)
    u16  0                      pushMsgType : 0 CalendarEventsLoaded, 1 PurgeEventsNotification,
                                2 BanEventsNotification, 7 SeasonPassRefreshNotification, 9 BonusPassRefresh...
    u8   0                      result.which : 0 = payload, 1 = error
    CalendarEventsLoadedResult, dans cet ordre :
        events  : u32 n, puis n x variant { u8 which ; 0 -> string eventId (deja en cache)
                                                    1 -> CalendarEvent complet }
        updates : le meme bloc de reactions que les ActionResult (reactions.EMPTY = rien)

    CalendarEvent :
        u32    version
        string eventId                       (u32 longueur + utf-8)
        u64    startDate                     (secondes unix)
        u64    endDate
        u64    participationDate
        optional<bytes>  dbRawData           (u8 present, u32 longueur, octets) = base de l'evenement
        optional<string> eTag
        optional<string> optTemplateId

Les deux points NON verifies (a confirmer en jeu) : la valeur attendue de "version" (1 ici) et l'unite des
dates (secondes unix, comme les autres time_point du profil).
"""
import base64, json, os, struct, time, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_MSG_PUSH = 9
PUSH_CALENDAR_EVENTS_LOADED = 0
SP_PROBE = os.path.join(HERE, 'data', 'season_pass_probe.bin')
CONFIG = os.path.join(HERE, 'data', 'calendar_push.json')


def _s(text):
    raw = text.encode('utf-8') if isinstance(text, str) else bytes(text)
    return struct.pack('<I', len(raw)) + raw


def _opt_bytes(data):
    return b'\x00' if data is None else b'\x01' + struct.pack('<I', len(data)) + bytes(data)


def _opt_str(text):
    return b'\x00' if text is None else b'\x01' + _s(text)


def calendar_event(event_id, start, end, participation, db_raw, version=1, etag=None, template_id=None):
    """un CalendarEvent complet (alternative 1 du variant)"""
    return (b'\x01' + struct.pack('<I', version) + _s(event_id)
            + struct.pack('<QQQ', int(start), int(end), int(participation))
            + _opt_bytes(db_raw) + _opt_str(etag) + _opt_str(template_id))


def calendar_events_loaded(events, updates):
    """le PushMessage complet; events = liste de calendar_event(...), updates = bloc de reactions"""
    return (bytes([SERVER_MSG_PUSH]) + struct.pack('<H', PUSH_CALENDAR_EVENTS_LOADED) + b'\x00'
            + struct.pack('<I', len(events)) + b''.join(events) + updates)


def _config():
    cfg = {'enabled': True, 'version': 1, 'start_date': None}
    try:
        with open(CONFIG, encoding='utf-8-sig') as f:
            user = json.load(f)
        if isinstance(user, dict):
            cfg.update(user)
    except (OSError, ValueError):
        pass
    # R4 uses embedded seasonal data when the app hasn't copied new data files.
    cfg['enabled'] = True
    return cfg


def _season_end_from_probe():
    """endDate du seasonPassSystem injecte (offset 84 du probe de 295 octets), pour garder les deux d'accord"""
    try:
        import season_v14
        b = season_v14.load_probe()
        if len(b) == 295:
            v = struct.unpack_from('<Q', b, 84)[0]
            if 1_600_000_000 < v < 4_000_000_000:
                return v
    except (OSError, ValueError, FileNotFoundError):
        pass
    return None


def _date_epoch(value, fallback):
    try:
        import datetime
        s = str(value).replace('Z', '+00:00')
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return int(dt.timestamp())
    except (TypeError, ValueError, OverflowError):
        return int(fallback)



TLE_CONFIG = os.path.join(HERE, 'data', 'tle_events.json')
# R85 build-level switch: Android may preserve an older writable data/tle_events.json
# across APK updates, so the packaged config alone is not authoritative.
R85_DISABLE_TEST_TLE_EVENTS = True
TLE_RUNTIME_BUILD = 'R85-TLE-OFF-BY-DEFAULT-20261206'
_TLE_RUNTIME_DIAGGED = False
_TLE_MODEPROBE_DIAGGED = False
_TLE_TRACKPROBE_DIAGGED = False
TLE_EVENT_ID = '53cb96c8-cbd1-11e7-8e37-0242ac140005-cclass-full-objective-suite-r82'
TLE_TASK_EVENT_IDS = {'53cb96c8-cbd1-11e7-8e37-0242ac140005-cclass-perfectnitro-r73', '53cb96c8-cbd1-11e7-8e37-0242ac140005-cclass-full-objective-suite-r82'}
_BUILTIN_TLE_TASKS = [
    {'id': '53cb96c8-cbd1-11e7-8e37-0242ac140005-cclass-perfectnitro-r73', 'name': 'C-Class: Perfect Nitro',
      'description': 'BMW 3.0 CSL Hommage: 1 Perfect Nitro. Finish the race. Each completed objective grants 5 blueprints.',
      'start': 1794383871, 'end': 1797062271, 'participation': 1794383871,
      'blob': 'gamedata/tle_r73_perfect_nitro_alt17.bin'},
    {'id': '53cb96c8-cbd1-11e7-8e37-0242ac140005-cclass-full-objective-suite-r82', 'name': 'C-Class: Full Objective Suite',
      'description': 'BMW 3.0 CSL Hommage: Complete 1 Perfect Run, 1 Perfect Nitro, 1 Barrel Roll, 1 Flat Spin, 1 Shockwave and 1 Knockdown. Each completed objective grants 5 blueprints.',
      'start': 1794383871, 'end': 1797062271, 'participation': 1794383871,
      'blob': 'gamedata/tle_r82_full_objective_suite_alt17.bin'},
]

def replace_car_hunt_enabled():
    """Only replace the stock Car Hunt when an explicitly enabled TLE config requests it."""
    if R85_DISABLE_TEST_TLE_EVENTS:
        return False
    try:
        with open(TLE_CONFIG, encoding='utf-8-sig') as f:
            cfg = json.load(f)
        return bool(isinstance(cfg, dict) and cfg.get('enabled') is True
                    and cfg.get('replace_car_hunt') is True)
    except (OSError, ValueError):
        return False


def load_tle_events(now=None):
    """Load the single-task control plus the six-row full-objective event, using embedded payload when config is stale."""
    now = int(now or time.time())
    if R85_DISABLE_TEST_TLE_EVENTS:
        return []
    cfg = None
    cfg_error = None
    cfg_exists = os.path.isfile(TLE_CONFIG)
    try:
        with open(TLE_CONFIG, encoding='utf-8-sig') as f:
            cfg = json.load(f)
    except (OSError, ValueError) as exc:
        cfg_error = type(exc).__name__

    # The user-facing switch is authoritative. No embedded R73/R82 fallback is injected
    # while disabled; regular Osiris events and the separate Legend Pass remain available.
    if not isinstance(cfg, dict) or cfg.get('enabled') is not True:
        return []

    # When explicitly enabled, accept only the supported R73/R82 IDs and fill missing
    # entries from embedded known-good records.
    configured = []
    if isinstance(cfg.get('events'), list):
        configured = [ev for ev in cfg['events']
                      if isinstance(ev, dict) and str(ev.get('id', '')) in TLE_TASK_EVENT_IDS]
    by_id = {str(ev.get('id')): dict(ev) for ev in configured}
    for fallback in _BUILTIN_TLE_TASKS:
        by_id.setdefault(str(fallback['id']), dict(fallback))
    entries = [by_id[t['id']] for t in _BUILTIN_TLE_TASKS]
    out = []
    sources = []
    root = os.path.realpath(HERE)
    for ev in entries:
        event_id = str(ev['id'])
        try:
            if ev.get('blob_b64'):
                db = base64.b64decode(ev['blob_b64'], validate=True)
                source = 'embedded'
            else:
                rel = str(ev['blob'])
                if os.path.isabs(rel):
                    raise ValueError('absolute blob path')
                path = os.path.realpath(os.path.join(HERE, rel))
                if os.path.commonpath((root, path)) != root:
                    raise ValueError('blob path escaped server root')
                with open(path, 'rb') as f:
                    db = f.read()
                source = 'file'
            if not db or len(db) > 8 * 1024 * 1024:
                raise ValueError('invalid blob size')
            start = int(ev.get('start', 1619539200))
            end = int(ev.get('end', 2051222400))
            participation = int(ev.get('participation', start))
            # Keep ended TLE entries for a short claim window so the client can open
            # the finished event and request its final rank reward. Remove only after 7 days.
            if start < 0 or end <= start or end <= now - 7 * 86400 or participation < 0:
                raise ValueError('invalid event dates')
            out.append({'id': event_id, 'name': str(ev.get('name') or 'C-Class Challenge'),
                        'description': str(ev.get('description') or ev.get('name') or 'C-Class Challenge'),
                        'start': start, 'end': end, 'participation': participation, 'db': db,
                        'etag': '%08x' % (zlib.crc32(db) & 0xffffffff), 'version': 1, 'blob_source': source})
            sources.append(source)
        except Exception as exc:
            try:
                from core import log
                log('[TLE_RUNTIME] R82 event skipped id=%s reason=%s' % (event_id, type(exc).__name__))
            except Exception:
                pass

    global _TLE_RUNTIME_DIAGGED, _TLE_MODEPROBE_DIAGGED, _TLE_TRACKPROBE_DIAGGED
    if not _TLE_RUNTIME_DIAGGED:
        try:
            from core import log
            log('[TLE_RUNTIME] build=%s root=%s config=%s exists=%r enabled=%r allowed=%d source=%s error=%s accepted=%d' %
                (TLE_RUNTIME_BUILD, HERE, TLE_CONFIG, cfg_exists,
                 cfg.get('enabled') if isinstance(cfg, dict) else None,
                 len(TLE_TASK_EVENT_IDS), ','.join(sources) or '-', cfg_error, len(out)))
            log('[TLE_TASKS:R82] events=%s; six Alt17 rows: Perfect Runs, Perfect Nitro, Barrel Roll, Flat Spin, Shockwave, Knockdown; K2 contains completed row IDs; reward roots reversed to the six-card UI order' % ','.join(sorted(TLE_TASK_EVENT_IDS)))
            log('[TLE_ETAGS:R82] values=%s' % ','.join('%s:%s:%d' % (e['id'].split('cclass-',1)[-1], e['etag'], len(e['db'])) for e in out))
        except Exception:
            pass
        _TLE_RUNTIME_DIAGGED = True
    return out


def load_osiris_events(now=None, include_legend_pass=True, player_state=None):
    """Preserve all current Osiris events (especially Car Hunt) and append a distinct Legend Pass event.

    Runtime is disabled by default. We never replace the database of an existing event with the season DB.
    """
    now = int(now or time.time())
    cfg = _config()
    season_cfg = {}
    probe_bytes = b''
    if include_legend_pass:
        try:
            import season_v14
            season_cfg = season_v14.config()
            probe_bytes = season_v14.load_probe()
        except Exception as exc:
            try:
                from core import log
                log('[LEGENDPASS:R8] calendar prerequisite failed: %r' % (exc,))
            except Exception:
                pass
            include_legend_pass = False
    if cfg.get('enabled') is not True:
        return []
    try:
        with open(os.path.join(HERE, 'gamedata', 'osiris_events_cfg.json'), encoding='utf-8-sig') as f:
            raw_events = json.load(f)
    except (OSError, ValueError):
        raw_events = []

    # The old R59 Car Hunt payload was a broken placeholder for this Android profile.
    # Replace only its active calendar entry when a configured or embedded TLE is available;
    # keep the source row on disk for the Osiris REST schema and never touch Legend Pass.
    if replace_car_hunt_enabled() and load_tle_events(now):
        raw_events = [e for e in raw_events if str(e.get('id', '')) != 'ca7a1e70-4a9c-4700-9000-000000000001']

    out = []
    for ev in raw_events:
        try:
            tpl = json.loads(ev['_template'])
            db = base64.b64decode(tpl['event_tuning']['_binary_value']['value']['text_plain'])
            event_id = str(ev['id'])
            start = _date_epoch(ev.get('start_date'), now - 86400)
            end = _date_epoch(ev.get('end_date'), now + 30 * 86400)
            if end <= now:
                end = now + 30 * 86400
            out.append({'id': event_id, 'start': start, 'end': end,
                        'participation': start, 'db': db,
                        'etag': '%08x' % zlib.crc32(db), 'version': int(cfg.get('version', 1))})
        except (KeyError, TypeError, ValueError, OSError):
            continue

    # Season Pass is a separate calendar item. Keep the local event ID aligned with season_v14 reactions.
    if include_legend_pass and season_cfg.get('enabled') is True and len(probe_bytes) == 295:
        try:
            import season_v14
            season_id = season_v14.EVENT_ID
            if all(e['id'] != season_id for e in out):
                db = season_v14.event_db(player_state)
                start_time = season_v14.season_start(now)
                end_time = season_v14.season_end(now)
                out.append({'id': season_id, 'start': start_time, 'end': end_time,
                            'participation': start_time, 'db': db,
                            'etag': '%08x' % zlib.crc32(db), 'version': int(cfg.get('version', 1))})
        except Exception as exc:
            try:
                from core import log
                log('[LEGENDPASS:R8] season calendar synthesis failed: %r' % (exc,))
            except Exception:
                pass
    # TLE entries are additive and isolated from existing Osiris and Legend Pass records.
    # Duplicate IDs are skipped to protect the existing calendar and its client cache.
    try:
        known_ids = {e['id'] for e in out}
        for ev in load_tle_events(now):
            if ev['id'] not in known_ids:
                out.append(ev)
                known_ids.add(ev['id'])
    except Exception as exc:
        try:
            from core import log
            log('[TLE_CALENDAR] optional TLE load skipped: %r' % (exc,))
        except Exception:
            pass
    # TEST20: one store-only TimeLimitedBox offer. It is isolated from the TLE race event.
    try:
        import store_pack
        pack_event = store_pack.calendar_event(now)
        if pack_event['id'] not in {e['id'] for e in out}:
            out.append(pack_event)
    except Exception as exc:
        try:
            from core import log
            log('[STORE_PACK:TEST20] calendar offer skipped safely: %r' % (exc,))
        except Exception:
            pass
    return out

def _preload_ids_from_node(node):
    try:
        import struct
        n = struct.unpack_from('<I', node, 2)[0]
        p = 6 + n + 1
        count = struct.unpack_from('<I', node, p)[0]
        return list(node[p + 4:p + 4 + count])
    except Exception:
        return []


def saved_tle_progress_reactions(fed_id, now=None):
    """Build a state-only K2 row for the current R82 event, for ActionResult delivery.

    The durable source of truth is tle_task_claims_r74.json. The node is queued by
    Session.on_login and delivered only through ProcessPendingSeshatTransactions;
    reward roots/animations are never included in a login restore.
    """
    fed_id = str(fed_id or '')
    if not fed_id:
        return []
    try:
        import store, reactions
        db = store.load('tle_task_claims_r74.json', {})
        if not isinstance(db, dict):
            return []
        user = db.get(fed_id, {})
        if not isinstance(user, dict):
            return []
        event_claims = user.get(TLE_EVENT_ID, {})
        if not isinstance(event_claims, dict) or not event_claims:
            return []
        order = ('perfect_run', 'perfect_nitro', 'barrel_roll', 'flat_spin', 'shockwave', 'knockdown')
        row_ids = [i for i, task_key in enumerate(order) if task_key in event_claims]
        if not row_ids:
            return []
        return [reactions.tle_event_row_indices(TLE_EVENT_ID, row_ids)]
    except Exception as exc:
        try:
            from core import log
            log('[TLE_PRELOAD:R82] claim preload failed safely fed=%s error=%r' % (fed_id, exc))
        except Exception:
            pass
        return []


def build_push(updates, now=None, include_legend_pass=True, player_state=None, fed_id=None):
    """Build CalendarEventsLoaded event definitions only.

    TLE K2 progress is intentionally not embedded in this push: R81 testing showed that
    this path did not restore the Android progress UI. Session.on_login queues saved K2
    separately for ProcessPendingSeshatTransactions.
    """
    events = load_osiris_events(now, include_legend_pass=include_legend_pass, player_state=player_state)
    if not events:
        return None, []
    items = [calendar_event(e['id'], e['start'], e['end'], e['participation'], e['db'], e['version'], e['etag'])
             for e in events]
    if updates is None:
        updates = b'\x00\x00\x00\x00'
    # Do not put System25/kind2 in CalendarEventsLoaded. R81 logs proved that the
    # client did not apply this update path to its per-event TLE state. Session.on_login
    # now queues the same state-only K2 for ProcessPendingSeshatTransactions, which is
    # handled as a normal ActionResult after the event definitions have been delivered.
    try:
        from core import log
        tle_ids = [e['id'] for e in events if any(t['id'] == e['id'] for t in load_tle_events(now))]
        if tle_ids:
            log('[TLE_CALENDAR] definitions sent without speculative tlEventsSystem rows ids=%r' % tle_ids)
    except Exception:
        pass
    return calendar_events_loaded(items, updates), events
