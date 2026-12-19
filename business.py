"""Business-logic ("fuel actions") session: messages exchanged over the encrypted binary connection."""
import struct, os, time, uuid, zlib, json, importlib, random, hashlib, copy
from core import log
import profile, reactions, careerdb, career, cardb, gachadb, sponsordb, market, missions, vaultdb, store
import season_v14, legendpass_xp, calendar_push
importlib.reload(profile); importlib.reload(reactions); importlib.reload(careerdb); importlib.reload(career); importlib.reload(missions); importlib.reload(market); importlib.reload(vaultdb); importlib.reload(season_v14); importlib.reload(legendpass_xp); importlib.reload(calendar_push)


def hexdump(b, limit=4096):
    out = []
    for i in range(0, min(len(b), limit), 32):
        chunk = b[i:i + 32]
        out.append('%04x  %-64s  %s' % (i, chunk.hex(), ''.join(chr(c) if 32 <= c < 127 else '.' for c in chunk)))
    if len(b) > limit:
        out.append('... (%d bytes total)' % len(b))
    return '\n'.join(out)


class Reader:
    def __init__(self, data):
        self.d = data; self.p = 0

    def u8(self):
        v = self.d[self.p]; self.p += 1; return v

    def u32(self):
        v = struct.unpack_from('<I', self.d, self.p)[0]; self.p += 4; return v

    def u64(self):
        v = struct.unpack_from('<Q', self.d, self.p)[0]; self.p += 8; return v

    def string(self):
        n = self.u32(); s = self.d[self.p:self.p + n]; self.p += n
        return s.decode('utf-8', 'replace')

    def rest(self):
        return self.d[self.p:]


class Writer:
    def __init__(self):
        self.b = bytearray()

    def u8(self, v): self.b.append(v & 0xff); return self
    def u32(self, v): self.b += struct.pack('<I', v & 0xffffffff); return self
    def u64(self, v): self.b += struct.pack('<Q', v & 0xffffffffffffffff); return self
    def string(self, s):
        s = s.encode() if isinstance(s, str) else s
        self.u32(len(s)); self.b += s; return self
    def raw(self, b): self.b += b; return self
    def bytes(self): return bytes(self.b)


HERE = os.path.dirname(os.path.abspath(__file__))


def legendpass_enabled():
    """R4: use the embedded original probe if app data files were not copied into runtime storage."""
    try:
        cfg = season_v14.config()
        return bool(cfg.get('enabled', False)) and len(season_v14.load_probe()) == 295
    except Exception as exc:
        log('[LEGENDPASS:R9] enabled check failed: %r' % (exc,))
        return False


LEGENDPASS_BUILD = "R59.2.9_CAREER_SATELLITE_PACK_DECODER"

# These two cars are present as zero-BP-unlock records in the local parser but are not
# valid separate-key products in the 4.7.0d key shop. Keep them out of the 68-car pool.
KEY_STORE_EXCLUDED_CARS = {12, 50}  # Chiron and Porsche 911 GTS are not separate-key offers

# Career blueprint packs keep the legacy 3-6 draws from the full 253-car roster.
# Import-part packs are deliberately excluded and continue to use their dedicated GDB pools.
CAREER_BLUEPRINT_PACK_IDS = {72, 73, 183, 184, 267}

def log_legendpass_diag(stage):
    """Log config/probe gates and whether the live Osiris API can resolve the pass ID."""
    try:
        cfg = season_v14.config()
        try:
            probe = season_v14.load_probe()
            probe_exists, probe_size, probe_source = True, len(probe), 'embedded-or-file'
        except Exception as probe_exc:
            probe_exists, probe_size, probe_source = False, -1, 'missing'
            log('[LEGENDPASS:R9] probe load error: %r' % (probe_exc,))
        pass_id = season_v14.EVENT_ID
        try:
            with open(os.path.join(HERE, 'data', 'events.json'), encoding='utf-8-sig') as f:
                participation = [str(x.get('id', '')) for x in json.load(f)]
        except Exception:
            participation = []
        try:
            with open(os.path.join(HERE, 'gamedata', 'osiris_events_cfg.json'), encoding='utf-8-sig') as f:
                osiris_cfg_ids = [str(x.get('id', '')) for x in json.load(f)]
        except Exception:
            osiris_cfg_ids = []
        try:
            import services.osiris as osiris_api
            osiris_api_has_pass = any(str(x.get('id', '')) == pass_id for x in osiris_api._events())
        except Exception as api_exc:
            osiris_api_has_pass = False
            log('[LEGENDPASS:SAFE_R6] Osiris API diagnostic error: %r' % (api_exc,))
        active = bool(cfg.get('enabled', False)) and probe_exists and probe_size == 295
        log('[LEGENDPASS:SAFE_R6] stage=%s enabled=%r probe=%r size=%d active=%r source=%s' % (
            stage, cfg.get('enabled', False), probe_exists, probe_size, active, probe_source))
        log('[LEGENDPASS:SAFE_R6] participation=%r osiris_cfg=%r api=%r root=%s' % (
            pass_id in participation, pass_id in osiris_cfg_ids, osiris_api_has_pass, HERE))
    except Exception as exc:
        log('[LEGENDPASS:SAFE_R6] diagnostic failed at %s: %r' % (stage, exc))


PREMIUM_PACK_TOKENS = 25   # price of one premium card pack (not in the game DB: the shop gets it from the server)
COMP_LZ4 = 2      # 0 is rejected ("Unknown compression type 0"), 2 is run through an LZ4 block decoder


DB_FILES = ['A9-business.gdb', None]     # which game database goes into which server_dbs slot


def load_gamedata(name, state=None):
    try:
        with open(os.path.join(HERE, 'gamedata', name), 'rb') as f:
            data = f.read()
    except OSError:
        return None
    if name == 'A9-business.gdb':
        try:
            import garage60
            if garage60.enabled():
                patched = garage60.patch(data, log)
                if patched == data:
                    log('[GARAGE60] GDB patch returned the original database; check garage60 diagnostics')
                else:
                    data = patched
        except Exception as exc:
            log('[GARAGE60] GDB patch skipped safely: %r' % (exc,))
        # Clash catalogue is patched after Garage 60 so both changes are applied to the
        # same in-memory GDB. Pass this session's profile directly; no global profile
        # wrapper is used, so concurrent sessions cannot hide/show each other's keys.
        try:
            import clash_market
            patched = clash_market.patch_gdb(data, log, state=state)
            if patched != data:
                data = patched
        except Exception as exc:
            log('[CLASH:SAFE] GDB patch skipped safely: %r' % (exc,))
    return data


def load_client_config(include_legend_pass=False):
    with open(os.path.join(HERE, 'gamedata', 'clientconfig_client_mock.json'), 'rb') as f:
        raw = f.read()
    # data/events.json (optional): [{"id": ..., "changed": "YYYY-MM-DD HH:MM:SSZ"}] = calendar events the player
    # takes part in; the client then asks the event service (services/osiris.py) for their details
    try:
        try:
            with open(os.path.join(HERE, 'data', 'events.json'), encoding='utf-8-sig') as f:
                events = json.load(f)
        except (OSError, ValueError):
            events = []
        if not isinstance(events, list):
            events = []
        # Car Hunt remains available as before. Legend Pass participation is per-profile and
        # follows the normal 4.7.0d card-pack/Legend Pass gate (5 career flags).
        from season_v14 import EVENT_ID as LEGEND_PASS_ID
        CAR_HUNT_ID = 'ca7a1e70-4a9c-4700-9000-000000000001'
        events = [e for e in events if isinstance(e, dict) and str(e.get('id', '')) != LEGEND_PASS_ID]
        try:
            _replace_car_hunt = (calendar_push.replace_car_hunt_enabled()
                                 and bool(calendar_push.load_tle_events()))
        except Exception:
            _replace_car_hunt = False
        if _replace_car_hunt:
            events = [e for e in events if str(e.get('id', '')) != CAR_HUNT_ID]
        known = {str(e.get('id', '')) for e in events}
        if not _replace_car_hunt and CAR_HUNT_ID not in known:
            events.append({'id': CAR_HUNT_ID, 'changed': time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime())})
            known.add(CAR_HUNT_ID)
        if include_legend_pass and legendpass_enabled():
            events.append({'id': LEGEND_PASS_ID, 'changed': time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime())})
            known.add(LEGEND_PASS_ID)
        # TEST20 limited store pack participates in Groupware as a TimeLimitedBox event.
        try:
            import store_pack
            if store_pack.EVENT_ID not in known:
                events.append({'id': store_pack.EVENT_ID, 'changed': time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime())})
                known.add(store_pack.EVENT_ID)
        except Exception as _sp_event_exc:
            log('[STORE_PACK:TEST20] participation entry skipped: %r' % (_sp_event_exc,))
        # Active TLE entries must be present in Groupware participation as well as in the
        # unsolicited CalendarEventsLoaded push.  Otherwise the Android client never asks
        # /v1/events/{id}, and the event UI has no REST metadata/participation record.
        tle_entries = calendar_push.load_tle_events()
        now_text = time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime())
        tle_ids = []
        for tle in tle_entries:
            tid = str(tle.get('id', ''))
            if tid and tid not in known:
                events.append({'id': tid, 'changed': now_text})
                known.add(tid)
            if tid:
                tle_ids.append(tid)
        cfg = json.loads(raw)
        cfg.setdefault('groupware', {}).setdefault('events', {})['participation'] = events
        tags = cfg.setdefault('tags', [])
        for tid in tle_ids:
            tag = 'SEM_%s_participation' % tid
            if tag not in tags:
                tags.append(tag)
        raw = json.dumps(cfg).encode()
        log('[CALENDAR:R60] client participation count=%d TLE=%r LP=%r' %
            (len(events), tle_ids, bool(include_legend_pass and legendpass_enabled())))
    except Exception as exc:
        log('[LEGENDPASS:R9] client participation setup failed: %r' % (exc,))
    try:                                    # prices of the premium card packs (product "gacha_gl_prem_<garage level>")
        cfg = json.loads(raw)
        prices = cfg.setdefault('offline_store', {}).setdefault('prices', [])
        names = ['gacha_gl_prem_%d' % level for level in range(0, len(gachadb.load()['premium']) + 3)]
        names += ['gacha_box_%d' % pack['id'] for pack in gachadb.load()['premium']]
        for name in names:
            prices.append({'category': [], 'hidden': False, 'replaced_quantity': None, 'item': name, '_id': name, 'quantity': 1,
                           'billing_methods': [{'replaced_price': None, 'type': 'offline', 'name': 'offline',
                                                'key': '%08x' % zlib.crc32(name.encode()),
                                                'price': [{'currency': 'tokens', 'price': PREMIUM_PACK_TOKENS}, {'currency': 'credits', 'price': 10000}]}]})
        # TEST20: offline-only C-Class blueprint pack. Existing products are preserved.
        try:
            import store_pack
            prices[:] = [p for p in prices if not (isinstance(p, dict) and str(p.get('_id') or p.get('item') or '') == store_pack.PRODUCT)]
            prices.append(store_pack.price_entry())
            log('[STORE_PACK:TEST20] catalog descriptor added product=%s price=%d tokens' % (store_pack.PRODUCT, store_pack.PRICE_TOKENS))
        except Exception as _sp_price_exc:
            log('[STORE_PACK:TEST20] catalog descriptor skipped safely: %r' % (_sp_price_exc,))
        # Stable Legend Pass offer: expose only the product that has a verified server-side
        # Action 92 transaction handler. Keep checkout in offline_store (tokens); do not clone
        # IAP/iOS display descriptors or advertise unsupported bundle products.
        if include_legend_pass and legendpass_enabled():
            product_id = season_v14.PRODUCT_LEGEND
            pass_price = season_v14.pass_price_tokens()
            unsupported_ids = {season_v14.PRODUCT_BUNDLE, season_v14.PRODUCT_BUNDLE_UPGRADE}
            offer_ids = unsupported_ids | {product_id}
            prices[:] = [p for p in prices if not (
                isinstance(p, dict) and str(p.get('_id') or p.get('item') or '') in offer_ids)]
            prices.append({
                'category': [], 'hidden': False, 'replaced_quantity': None,
                'item': product_id, '_id': product_id, 'quantity': 1,
                'billing_methods': [{
                    'replaced_price': None, 'type': 'offline', 'name': 'offline',
                    'key': '%08x' % zlib.crc32(product_id.encode()),
                    'price': [{'currency': 'tokens', 'price': pass_price}],
                }],
            })
            log('[LEGENDPASS:R85_OFFER] product=%s price=%d tokens; season-bound offline checkout' %
                (product_id, pass_price))
        raw = json.dumps(cfg).encode()
    except Exception as e:
        log('card pack prices not added:', repr(e))
    return raw


def lz4_store(data: bytes) -> bytes:
    """A valid LZ4 *block* that contains only literals (no compression, no dependency on an lz4 module)."""
    n = len(data)
    if n < 15:
        return bytes([n << 4]) + data
    out = bytearray([0xF0])
    n -= 15
    while n >= 255:
        out.append(255); n -= 255
    out.append(n)
    return bytes(out) + data


def write_versioned_blob(w, data):
    """u64 id (0 = absent) followed by {u8 compression, vector<u8> data, u64 original_size}"""
    if not data:
        w.u64(0); return
    packed = lz4_store(data)
    w.u64(zlib.crc32(data) or 1)
    w.u8(COMP_LZ4)
    w.u32(len(packed)); w.raw(packed)
    w.u64(len(data))


def _action_names():
    try:
        with open(os.path.join(HERE, 'gamedata', 'action_names.json')) as f:
            return {int(k): v for k, v in json.load(f).items()}
    except (OSError, ValueError):
        return {}


ACTION_NAMES = _action_names()


def experiment():
    try:
        with open(os.path.join(HERE, 'data', 'exp.txt')) as f:
            return f.read().strip()
    except OSError:
        return ''


ADULT_AGE = 25       # profiles that skip the age screen (cheat / skip_tutorial): see on_login


class Session:
    def _legendpass_owned_path(self):
        suffix = season_v14.season_file_suffix()
        return os.path.join(HERE, 'data', 'legendpass_owned_%s%s.json' % (self.fed, suffix))

    def _legendpass_pending_path(self):
        suffix = season_v14.season_file_suffix()
        return os.path.join(HERE, 'data', 'legendpass_purchase_pending_%s%s.json' % (self.fed, suffix))

    @staticmethod
    def _write_json_atomic(path, data):
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)

    def _recover_legendpass_purchase(self):
        """Recover a purchase interrupted between the atomic profile save and entitlement commit."""
        pending_path = self._legendpass_pending_path()
        try:
            with open(pending_path, encoding='utf-8') as f:
                pending = json.load(f)
            old_balance = int(pending['old_tokens'])
            new_balance = int(pending['new_tokens'])
            product_id = str(pending.get('product_id', ''))
            pending_season = int(pending.get('season_id', season_v14.PORSCHE_EVENT_TYPE))
            if product_id != season_v14.PRODUCT_LEGEND or pending_season not in (int(season_v14.EVENT_TYPE), 0xB7010D33):
                raise ValueError('pending purchase belongs to another season or product')
            current = profile.get_balance(self.state, CURRENCY_TOKENS)
            if current == new_balance:
                self._write_json_atomic(self._legendpass_owned_path(), {
                    'owned': True, 'product_id': product_id,
                    'price_tokens': int(pending.get('price_tokens', 1500)),
                    'transaction_id': str(pending.get('transaction_id', 'recovered')),
                    'purchased_at': int(pending.get('created_at', time.time())),
                    'season_id': int(season_v14.EVENT_TYPE),
                    'season_key': str(season_v14.SEASON_KEY),
                })
                os.remove(pending_path)
                log('[LEGENDPASS:R13] recovered committed purchase from pending journal')
                return True
            if current == old_balance:
                os.remove(pending_path)
                log('[LEGENDPASS:R13] discarded uncommitted purchase journal; wallet was not debited')
                return False
            log('[LEGENDPASS:R13] pending purchase is ambiguous: wallet=%d old=%d new=%d; no entitlement granted' %
                (current, old_balance, new_balance))
        except FileNotFoundError:
            return False
        except (OSError, ValueError, TypeError, KeyError) as exc:
            log('[LEGENDPASS:R13] purchase recovery failed: %r' % (exc,))
        return False

    def legendpass_premium_owned(self):
        """Per-user entitlement, only after a successful server-authoritative token purchase."""
        try:
            path = self._legendpass_owned_path()
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
            marker_season = int(data.get('season_id', season_v14.PORSCHE_EVENT_TYPE))
            if (data.get('owned') and data.get('product_id') == season_v14.PRODUCT_LEGEND
                    and marker_season in (int(season_v14.EVENT_TYPE), 0xB7010D33)):
                return True
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        return self._recover_legendpass_purchase()

    def legendpass_premium_owned_for_season(self, event_id, season_key):
        """Check the entitlement marker belonging to this exact completed season UUID."""
        try:
            path = season_v14.owned_ledger_path_for(self.fed, event_id, season_key)
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
            marker_season = int(data.get('season_id', season_v14.PORSCHE_EVENT_TYPE))
            return bool(data.get('owned') and data.get('product_id') == season_v14.PRODUCT_LEGEND
                        and marker_season in (int(season_v14.EVENT_TYPE), 0xB7010D33))
        except (OSError, ValueError, TypeError, AttributeError):
            return False

    def give_archived_season_customization(self, car, which, item, candidates, featured_ids):
        """Grant an old-season cosmetic using that season's own duplicate fallback pool."""
        target = (int(car), int(which), int(item))
        if not self._season_owns_customization(*target):
            return self.give_customization(*target)
        ordered = ([c for c in candidates if c[0] == target[0] and c[1] == target[1] and c != target] +
                   [c for c in candidates if c[0] != target[0] and c[1] == target[1] and c != target] +
                   [c for c in candidates if c[1] != target[1] and c != target])
        for alt in ordered:
            if not self._season_owns_customization(*alt):
                log('[LEGENDPASS:ARCHIVE] duplicate cosmetic substituted %r -> %r' % (target, alt))
                return self.give_customization(*alt)
        fallback_car = target[0] if target[0] in featured_ids else featured_ids[0]
        log('[LEGENDPASS:ARCHIVE] old cosmetic pool exhausted for %r; granting 4 blueprints for car %d' %
            (target, fallback_car))
        return self.give([{'kind': gachadb.BLUEPRINTS, 'id': fallback_car, 'amount': 4}])

    def vault_path(self):
        return os.path.join(HERE, 'data', 'vault_%s.json' % self.fed) if getattr(self, 'save_path', None) else None

    def load_vault(self):
        try:
            with open(self.vault_path(), encoding='utf-8') as f:
                return json.load(f)
        except (OSError, TypeError, ValueError):
            return {'events': {}}

    def save_vault(self, vdata):
        path = self.vault_path()
        if path:
            with open(path + '.tmp', 'w', encoding='utf-8') as f:
                json.dump(vdata, f, indent=2)
            os.replace(path + '.tmp', path)

    def _stage_normal_conds_done(self, stage_id, st_prog):
        stage_goals = vaultdb.load().get(int(stage_id), [])
        return sum(int(st_prog.get(str(g['index']), 0)) for g in stage_goals if g['variants'])

    def _event_normal_conds_done(self, ev_info):
        stages_map = ev_info.get('stages', {})
        return sum(self._stage_normal_conds_done(int(st_str), g_map) for st_str, g_map in stages_map.items())

    @staticmethod
    def _vault_uses_cumulative_milestones(event_id):
        """Some legacy GDB Showrooms spread milestone thresholds over multiple event runs.

        Most events have milestone requirements within one run's total condition count and keep
        their existing reset/replay behavior. If the GDB milestone maximum exceeds the event's
        one-run condition total, preserve milestone progress across successful replay runs.
        """
        meta = vaultdb.load_events().get(int(event_id)) or {}
        reqs = [int(x.get('req', 0)) for x in meta.get('milestones', [])]
        return bool(reqs) and max(reqs) > int(meta.get('total_conditions', 0))

    def _record_vault_milestone_progress(self, event_id, ev_info, newly_completed):
        if not self._vault_uses_cumulative_milestones(event_id):
            return self._event_normal_conds_done(ev_info)
        if 'milestone_progress' not in ev_info:
            # Migration for a profile updated mid-run: the just-updated current run is
            # already reflected in stages, so do not add newly_completed a second time.
            total = self._event_normal_conds_done(ev_info)
        else:
            total = int(ev_info.get('milestone_progress', 0)) + max(0, int(newly_completed))
        ev_info['milestone_progress'] = total
        return total

    def _event_duration_minutes(self, event_id, ev_info=None):
        ev_meta = vaultdb.load_events().get(int(event_id)) or {}
        days = max(1, int(ev_meta.get('days', 7)))
        extra_mins = int((ev_info or {}).get('extra_mins', 0))
        return days * 1440 + extra_mins

    def vault_sync_reactions(self):
        if getattr(self, 'vault_synced', False):
            return []
        self.vault_synced = True
        vdata = self.load_vault()
        events_db = vaultdb.load_events()
        rs = []
        dirty = False
        now = int(time.time())

        # Conditions de déblocage obtenues (Kind 13 -> déverrouille ex: Renault TreZor id=28)
        for u_id in vdata.get('unlocked_conditions', []):
            rs.append(reactions.vault_accomplish_event(int(u_id)))

        # Événements terminés à 100% : on n'envoie plus Kind 12 pour les laisser rejouables à l'infini

        # Slot timestamps are wall-clock timestamps. Never move them forward on login:
        # the old behavior paused offline time and made Showroom never expire.
        slots_by_event = {int(x['event_id']): (int(x['timestamp']), int(x['slot_id']))
                          for x in profile.get_vault_slots(self.state)}

        for ev_str, ev_info in list(vdata.get('events', {}).items()):
            ev_id = int(ev_str)
            if ev_id not in slots_by_event:
                continue
            runs = max(1, int(ev_info.get('runs', 1)))
            dur_mins = self._event_duration_minutes(ev_id, ev_info)
            start_ts, slot_id = slots_by_event[ev_id]
            if start_ts <= 0:
                start_ts = int(ev_info.get('start_ts', 0)) or now
                profile.set_vault_slot(self.state, slot_id, ev_id, start_ts)
                dirty = True
            if start_ts + dur_mins * 60 <= now:
                removed_slot, removed_event = profile.remove_vault_slot(self.state, slot_id)
                if removed_event == ev_id:
                    vdata.setdefault('events', {}).pop(ev_str, None)
                    rs.append(reactions.vault_deoccupy_slot(removed_slot, ev_id))
                    rs.append(reactions.vault_reset_event(ev_id))
                    if getattr(self, 'vault_current_event_id', None) == ev_id:
                        self.vault_current_event_id = None
                    loan = getattr(self, 'vault_loan_car', None)
                    if loan and len(loan) > 8 and int(loan[8]) == ev_id:
                        rs.extend(self._vault_revoke_temporary_car())
                    dirty = True
                    log('[SHOWROOM_EXPIRED] event=%d slot=%d start=%d duration_min=%d expired_at=%d; deoccupied without timer reset' %
                        (ev_id, slot_id, start_ts, dur_mins, start_ts + dur_mins * 60))
                continue
            if 'start_ts' not in ev_info:
                ev_info['start_ts'] = start_ts
                dirty = True

            for _ in range(runs):
                rs.append(reactions.vault_event_start(ev_id, start_ts, dur_mins))

            for st_str, goals_map in ev_info.get('stages', {}).items():
                st_id = int(st_str)
                indices = []
                for g_str, cnt in sorted(goals_map.items(), key=lambda x: int(x[0])):
                    indices.extend([int(g_str)] * int(cnt))
                if indices:
                    rs.append(reactions.vault_stage_conditions(ev_id, st_id, indices))
                st_conds = self._stage_normal_conds_done(st_id, goals_map)
                if st_conds > 0:
                    rs.append(reactions.vault_stage_progress(ev_id, st_id, st_conds))

            total_conds = self._event_normal_conds_done(ev_info)
            ev_meta = events_db.get(ev_id)
            claimed_ms = set(int(x) for x in ev_info.get('milestones', []))
            if ev_meta:
                for ms_idx, ms in enumerate(ev_meta.get('milestones', [])):
                    if total_conds >= int(ms['req']) and ms_idx not in claimed_ms:
                        claimed_ms.add(ms_idx)
                        dirty = True
                if claimed_ms:
                    ev_info['milestones'] = sorted(claimed_ms)
                    rs.append(reactions.vault_milestones(ev_id, sorted(claimed_ms), 2))

        if dirty:
            self.save_vault(vdata)
            self.save()
        return rs

    def _vault_temporary_car_reactions(self, event_id):
        """Give the active Showroom event car a session-only, one-star test-drive loan.

        The client needs the usual owned/tier reactions, while the server must also expose
        CAR_UNLOCKED_LEVELS or act_UpgradeCarStatLevel rejects every stat upgrade. The profile's
        owned flag remains false; save() strips all temporary tier/level/stat changes before disk I/O.
        """
        meta = vaultdb.load_events().get(int(event_id)) or {}
        car_id = int(meta.get('car_id') or 0)
        if not car_id:
            log('Showroom test-drive: no featured car for event=%d' % int(event_id))
            return []

        current_loan = getattr(self, 'vault_loan_car', None)
        if (current_loan and int(current_loan[0]) == car_id and len(current_loan) > 8
                and int(current_loan[8]) == int(event_id)):
            # Do not reset temporary upgrades if the client requests the same event state again.
            return []

        rs = []
        if current_loan:
            rs.extend(self._vault_revoke_temporary_car())

        v = profile.find_car(self.state, car_id)
        created_record = False
        if v is None:
            old_bp, new_bp, old_tier_bp, new_tier_bp, created_record = profile.give_blueprints(self.state, car_id, 0)
            v = profile.find_car(self.state, car_id)
            if created_record:
                rs.append(reactions.car_blueprints(car_id, old_bp, new_bp, old_tier_bp, new_tier_bp))
                log('Showroom test-drive: created temporary unowned record for car=%d' % car_id)
        if v is None or self.state[v + profile.CAR_OWNED]:
            return rs

        bp = struct.unpack_from('<I', self.state, v + profile.CAR_TIER_BLUEPRINTS)[0]
        old_tiers = int(self.state[v + profile.CAR_UNLOCKED_TIERS])
        old_levels = int(self.state[v + profile.CAR_UNLOCKED_LEVELS])
        old_stats = tuple(profile.get_stat_level(self.state, car_id, stat) for stat in range(4))
        loan_tiers = max(old_tiers, 1)
        loan_levels = max(old_levels, cardb.unlocked_levels(car_id, loan_tiers))

        # Keep the existing Showroom loan model: the car remains unowned and temporary.
        # Paid tune levels are stored with this event (not in the permanent garage profile),
        # so they survive reconnects and subsequent races without granting ownership.
        vdata = self.load_vault()
        ev_info = vdata.setdefault('events', {}).setdefault(str(int(event_id)),
                    {'runs': 1, 'stages': {}, 'milestones': []})
        saved_trial = ev_info.get('trial_car')
        saved_stats = old_stats
        if isinstance(saved_trial, dict) and int(saved_trial.get('car_id', 0)) == car_id:
            values = saved_trial.get('stats', [])
            if isinstance(values, list) and len(values) == 4:
                saved_stats = tuple(min(loan_levels, max(0, int(x))) for x in values)

        # Mirror the temporary unlock in server memory as well as the client. The owned flag
        # deliberately stays false; ordinary garage ownership is never granted by Showroom.
        self.state[v + profile.CAR_UNLOCKED_TIERS] = loan_tiers
        self.state[v + profile.CAR_UNLOCKED_LEVELS] = loan_levels
        stat_reactions = []
        for stat, target_level in enumerate(saved_stats):
            current_level = profile.get_stat_level(self.state, car_id, stat)
            if current_level is not None and int(target_level) > int(current_level):
                profile.set_stat_level(self.state, car_id, stat, int(target_level))
                stat_reactions.append(reactions.car_stat_level(car_id, stat, current_level, int(target_level)))
        # Keep the original first eight tuple fields for existing cleanup/save code; append event id.
        self.vault_loan_car = (car_id, bp, old_tiers, old_levels, loan_tiers, loan_levels,
                               old_stats, created_record, int(event_id))

        rs.append(reactions.car_owned(car_id, bp, bp, owned=True))
        if old_tiers != loan_tiers or old_levels != loan_levels:
            rs.append(reactions.car_tiers(car_id, old_tiers, loan_tiers, bp,
                                          old_levels, loan_levels, old_tier_blueprints=bp))
        rs.extend(stat_reactions)
        log('Showroom temporary loan: car=%d event=%d bp=%d tiers=%d->%d levels=%d->%d saved_tune=%r' % (
            car_id, event_id, bp, old_tiers, loan_tiers, old_levels, loan_levels, tuple(saved_stats)))
        return rs

    def _vault_revoke_temporary_car(self):
        loan = getattr(self, 'vault_loan_car', None)
        if not loan:
            return []
        car_id, bp, old_tiers, old_levels, loan_tiers, loan_levels = loan[:6]
        old_stats = loan[6] if len(loan) > 6 else (0, 0, 0, 0)
        created_record = bool(loan[7]) if len(loan) > 7 else False
        self.vault_loan_car = None
        rs = []
        v = profile.find_car(self.state, car_id)
        if v is not None:
            # Restore in-memory state before the ordinary save/next action can persist it.
            for stat, original in enumerate(old_stats):
                current = profile.get_stat_level(self.state, car_id, stat)
                if original is not None and current is not None and current != original:
                    profile.set_stat_level(self.state, car_id, stat, original)
                    rs.append(reactions.car_stat_level(car_id, stat, current, original))
            self.state[v + profile.CAR_UNLOCKED_TIERS] = old_tiers
            self.state[v + profile.CAR_UNLOCKED_LEVELS] = old_levels
        removed_record = (profile.remove_pristine_unowned_car_record(self.state, car_id)
                          if created_record else False)
        if removed_record:
            log('Showroom test-drive: discarded empty temporary car record car=%d' % car_id)
        if loan_tiers != old_tiers or loan_levels != old_levels:
            rs.append(reactions.car_tiers(car_id, loan_tiers, old_tiers, bp,
                                          loan_levels, old_levels, old_tier_blueprints=bp))
        rs.append(reactions.car_owned(car_id, bp, bp, owned=False))
        log('Showroom test-drive loan returned: car=%d; original tiers=%d levels=%d and stat levels restored' % (
            car_id, old_tiers, old_levels))
        return rs

    def act_VaultGetRemoteVaultEventState(self, r):
        """ActionRequest 249: synchronise l'état de l'événement Showroom avec le client"""
        event_id = r.u32()
        self.vault_current_event_id = int(event_id)
        log('VaultGetRemoteVaultEventState event=%d' % event_id)
        # Some clients retain the QA event in their local Showroom cache. Force-reset it
        # whenever queried, even if the server profile no longer has an occupied slot.
        if event_id == 12:
            self.vault_current_event_id = None
            rs = []
            try:
                removed = []
                for slot in list(profile.get_vault_slots(self.state)):
                    if int(slot['event_id']) == 12:
                        sid, eid = profile.remove_vault_slot(self.state, int(slot['slot_id']))
                        removed.append((sid, eid or 12))
                vdata = self.load_vault()
                vdata.setdefault('events', {}).pop('12', None)
                if isinstance(vdata.get('accomplished_events'), list):
                    vdata['accomplished_events'] = [x for x in vdata['accomplished_events'] if int(x) != 12]
                self.save_vault(vdata)
                for sid, eid in removed:
                    rs.append(reactions.vault_deoccupy_slot(sid, eid))
                self.save()
            except Exception as e:
                log('VaultGetRemoteVaultEventState QA cleanup warning: %s' % e)
            rs.append(reactions.vault_reset_event(12))
            log('VaultGetRemoteVaultEventState forced QA/CRISTIAN event 12 reset')
            return reactions.updates(*rs)
        rs = self.vault_sync_reactions()
        old_loan = getattr(self, 'vault_loan_car', None)
        new_car = int((vaultdb.load_events().get(event_id) or {}).get('car_id') or 0)
        if old_loan and (int(old_loan[0]) != new_car or
                         (len(old_loan) > 8 and int(old_loan[8]) != int(event_id))):
            rs.extend(self._vault_revoke_temporary_car())
        # Some client versions only request remote Showroom state on event open; others do it at activation.
        rs.extend(self._vault_temporary_car_reactions(event_id))
        return reactions.updates(*rs) if rs else reactions.EMPTY

    def act_VaultRefillTickets(self, r):
        """ActionRequest 240: recharge les tickets Showroom à 10"""
        now = int(time.time())
        old_t, _ = profile.set_vault_tickets(self.state, 10, now)
        log('VaultRefillTickets: %d -> 10' % old_t)
        return reactions.updates(reactions.vault_tickets(old_t, 10, now))

    act_IncreaseVaultTicketCheat = act_VaultRefillTickets
    act_TriggerRefillVaultTicketByTimeCheat = act_VaultRefillTickets

    def act_VaultEventClaimProgressionRewards(self, r):
        """ActionRequest 246: réclamation des récompenses de paliers Showroom"""
        rem = r.d[r.p:]
        event_id = int.from_bytes(rem[:4], 'little') if len(rem) >= 4 else 0
        log('VaultEventClaimProgressionRewards event=%d raw=%s' % (event_id, rem.hex()))
        vdata = self.load_vault()
        ev_info = vdata.get('events', {}).get(str(event_id), {})
        claimed_ms = sorted(set(int(x) for x in ev_info.get('milestones', [])))
        if claimed_ms:
            return reactions.updates(reactions.vault_milestones(event_id, claimed_ms, 2))
        return reactions.EMPTY

    def act_VaultEventSkipSoloRewardConditions(self, r):
        """ActionRequest 248: passer une condition d'objectif contre des jetons (bouton PASSER 30)"""
        rem = r.d[r.p:]
        log('VaultEventSkipSoloRewardConditions raw=%s' % rem.hex())
        if len(rem) < 9:
            return reactions.EMPTY

        a = int.from_bytes(rem[0:4], 'little')
        b = int.from_bytes(rem[4:8], 'little')
        events_db = vaultdb.load_events()
        stages_db = vaultdb.load()
        if b in events_db and a in stages_db:
            stage_id, event_id = a, b
        else:
            event_id, stage_id = a, b

        goal_idx = rem[8] if rem[8] < 32 else int.from_bytes(rem[8:12], 'little')
        stage_goals = stages_db.get(stage_id, [])
        target_goal = next((g for g in stage_goals if g['index'] == goal_idx), None)
        if not target_goal or not target_goal.get('variants'):
            log('VaultEventSkipSoloRewardConditions: goal %d introuvable dans stage %d' % (goal_idx, stage_id))
            return reactions.EMPTY
        cost = int(target_goal['variants'][0].get('skip_cost') or 30)

        vdata = self.load_vault()
        ev_info = vdata.setdefault('events', {}).setdefault(str(event_id), {'runs': 1, 'stages': {}, 'milestones': []})
        st_prog = ev_info.setdefault('stages', {}).setdefault(str(stage_id), {})
        is_replay = int(ev_info.get('runs', 1)) not in (0, 1)

        v0 = target_goal['variants'][0]
        v1 = target_goal['variants'][1] if len(target_goal['variants']) > 1 else None
        max_c = int(v0.get('max_claims', 1))
        cur_cnt = int(st_prog.get(str(goal_idx), 0))
        if cur_cnt >= max_c:
            return reactions.EMPTY

        tokens = profile.get_balance(self.state, CURRENCY_TOKENS)
        if cost > 0 and tokens < cost:
            log('VaultEventSkipSoloRewardConditions: pas assez de jetons (%d < %d)' % (tokens, cost))
            return reactions.EMPTY

        roots = []
        packs = []
        if cost > 0:
            profile.set_balance(self.state, CURRENCY_TOKENS, tokens - cost)
            roots.append((reactions.wallet_balance(CURRENCY_TOKENS, tokens, tokens - cost), []))

        # 1. Valider +1 sur la condition passée et donner sa récompense
        st_prog[str(goal_idx)] = cur_cnt + 1
        chosen_v = v1 if (is_replay and v1) else v0
        if is_replay and chosen_v.get('first_run_only'):
            rw_kids = []
            log('Showroom first-run-only reward suppressed on replay: event=%d stage=%d goal=%d' %
                (event_id, stage_id, goal_idx))
        else:
            rw_kids = self._safe_give_vault_reward(chosen_v.get('reward'), packs, vdata, 'goal:%s' % goal_idx)
        roots.append((reactions.vault_stage_conditions(event_id, stage_id, [goal_idx]), rw_kids))

        # 2. Si toutes les conditions de l'étape sont terminées, donner la récompense de fin d'étape (index 0)
        cond_goals = [g for g in stage_goals if g['variants']]
        all_done = bool(cond_goals) and all(
            int(st_prog.get(str(g['index']), 0)) >= int(g['variants'][0].get('max_claims', 1))
            for g in cond_goals
        )
        if all_done:
            for el in stage_goals:
                if el['finish_reward'] and not el['variants']:
                    f_idx = el['index']
                    if int(st_prog.get(str(f_idx), 0)) == 0:
                        st_prog[str(f_idx)] = 1
                        f_kids = self._give_vault_reward(el['finish_reward'], packs, vdata)
                        roots.append((reactions.vault_stage_conditions(event_id, stage_id, [f_idx]), f_kids))

        # 3. Mettre à jour le compteur de conditions de l'étape (Kind 7)
        st_conds = self._stage_normal_conds_done(stage_id, st_prog)
        roots.append((reactions.vault_stage_progress(event_id, stage_id, st_conds), []))

        # 4. Vérifier si un palier de progression (45, 95, 125...) est atteint (Kind 8)
        total_conds = self._record_vault_milestone_progress(event_id, ev_info, 1)
        ev_meta = events_db.get(event_id)
        if ev_meta:
            claimed_ms = set(int(x) for x in ev_info.get('milestones', []))
            new_ms = []
            ms_kids = []
            for ms_idx, ms in enumerate(ev_meta.get('milestones', [])):
                if total_conds >= int(ms['req']) and ms_idx not in claimed_ms:
                    claimed_ms.add(ms_idx)
                    new_ms.append(ms_idx)
                    rws = ms.get('rewards', [])
                    if rws:
                        chosen_ms_rw = rws[1] if (is_replay and len(rws) > 1) else rws[0]
                        if not chosen_ms_rw.get('first_only') or not is_replay:
                            ms_kids.extend(self._safe_give_vault_reward(chosen_ms_rw.get('reward'), packs, vdata, 'milestone:%s' % ms_idx))
            if new_ms:
                ev_info['milestones'] = sorted(claimed_ms)
                roots.append((reactions.vault_milestones(event_id, new_ms, 2), ms_kids))
                log('Showroom milestones reached via skip for ev=%d (total=%d): %r' % (event_id, total_conds, new_ms))

            if total_conds >= int(ev_meta.get('total_conditions', 999999)):
                acc = vdata.setdefault('accomplished_events', [])
                if event_id not in acc:
                    acc.append(event_id)
                pass

        self.save_vault(vdata)
        log('VaultEventSkipSoloRewardConditions: ev=%d stage=%d goal=%d (%d/%d) total=%d' % (
            event_id, stage_id, goal_idx, cur_cnt + 1, max_c, total_conds))
        return reactions.forest(*roots, *packs)

    def act_VaultEventCancelRace(self, r):
        """ActionRequest 245: cancel only the current race; keep the event's temporary car available."""
        log('VaultEventCancelRace: keeping Showroom loan active for this occupied event')
        return reactions.EMPTY

    def act_VaultOccupySlot(self, r):
        """ActionRequest 241: u16 slotId, u32 assignedEventId"""
        slot_id = int.from_bytes(r.d[r.p:r.p + 2], 'little'); r.p += 2
        event_id = r.u32()
        self.vault_current_event_id = int(event_id)
        now = int(time.time())
        log('VaultOccupySlot slot=%d event=%d' % (slot_id, event_id))
        # Never allow the non-physical QA/CRISTIAN duplicate to occupy a slot.
        # Deoccupy as well as reset: reset alone can leave the client-side slot visible.
        events_db = vaultdb.load_events()
        ev_car = int((events_db.get(event_id) or {}).get('car_id') or 0)
        if event_id in (5, 12) or (ev_car == 138 and event_id != 0):
            self.vault_current_event_id = None
            log('VaultOccupySlot rejected QA/duplicate i8 event=%d car=%d; valid i8 event is 0' % (event_id, ev_car))
            try:
                current = next((x for x in profile.get_vault_slots(self.state) if int(x['slot_id']) == slot_id), None)
                if current:
                    profile.remove_vault_slot(self.state, slot_id)
                vdata = self.load_vault()
                vdata.setdefault('events', {}).pop(str(event_id), None)
                if isinstance(vdata.get('accomplished_events'), list):
                    vdata['accomplished_events'] = [x for x in vdata['accomplished_events'] if int(x) != event_id]
                self.save_vault(vdata)
            except Exception as e:
                log('VaultOccupySlot fake-event cleanup warning: %s' % e)
            return reactions.updates(reactions.vault_deoccupy_slot(slot_id, event_id), reactions.vault_reset_event(event_id))
        existing_slot = next((x for x in profile.get_vault_slots(self.state)
                              if int(x['slot_id']) == int(slot_id) and int(x['event_id']) == int(event_id)), None)
        if existing_slot:
            # OccupySlot may be repeated by the client when reopening the Showroom page.
            # For the same occupied slot/event, restore state; do not reset timer or progress.
            vdata = self.load_vault()
            ev_entry = vdata.setdefault('events', {}).setdefault(str(event_id),
                {'runs': 1, 'stages': {}, 'milestones': []})
            start_ts = int(existing_slot.get('timestamp') or ev_entry.get('start_ts') or now)
            ev_entry.setdefault('start_ts', start_ts)
            dur_mins = self._event_duration_minutes(event_id, ev_entry)
            sync_nodes = [reactions.vault_occupy_slot(slot_id, event_id, start_ts),
                          reactions.vault_event_start(event_id, start_ts, dur_mins)]
            for st_str, goals_map in ev_entry.get('stages', {}).items():
                st_id = int(st_str)
                indices = []
                for goal_str, count in sorted(goals_map.items(), key=lambda x: int(x[0])):
                    indices.extend([int(goal_str)] * max(0, int(count)))
                if indices:
                    sync_nodes.append(reactions.vault_stage_conditions(event_id, st_id, indices))
                done = self._stage_normal_conds_done(st_id, goals_map)
                if done > 0:
                    sync_nodes.append(reactions.vault_stage_progress(event_id, st_id, done))
            claimed_ms = sorted(set(int(x) for x in ev_entry.get('milestones', [])))
            if claimed_ms:
                sync_nodes.append(reactions.vault_milestones(event_id, claimed_ms, 2))
            self.vault_current_event_id = int(event_id)
            sync_nodes.extend(self._vault_temporary_car_reactions(event_id))
            log('[SHOWROOM_OCCUPY] restored existing slot=%d event=%d run=%d stages=%d milestones=%r' %
                (slot_id, event_id, int(ev_entry.get('runs', 1)), len(ev_entry.get('stages', {})), claimed_ms))
            return reactions.updates(*sync_nodes)

        profile.set_vault_slot(self.state, slot_id, event_id, now)
        vdata = self.load_vault()
        ev_entry = vdata.setdefault('events', {}).setdefault(str(event_id), {'runs': 0, 'stages': {}, 'milestones': []})
        completed_events = set(int(x) for x in vdata.get('accomplished_events', []))
        previous_runs = max(1, int(ev_entry.get('runs', 1)))
        replay_run = previous_runs + 1 if event_id in completed_events else 1
        ev_entry['runs'] = replay_run
        ev_entry['start_ts'] = now
        ev_entry['extra_mins'] = 0
        ev_entry['stages'] = {}
        if self._vault_uses_cumulative_milestones(event_id) and replay_run > 1:
            # Keep already-paid milestone indices and total condition count across replays.
            # Older profile data did not persist milestone_progress; recover the count from
            # the highest already-claimed GDB threshold where possible.
            if 'milestone_progress' not in ev_entry:
                ms = (events_db.get(event_id) or {}).get('milestones', [])
                claimed = [int(x) for x in ev_entry.get('milestones', [])]
                reached = [int(ms[i]['req']) for i in claimed if 0 <= i < len(ms)]
                ev_entry['milestone_progress'] = max(reached, default=0)
        else:
            ev_entry['milestones'] = []
            if self._vault_uses_cumulative_milestones(event_id):
                ev_entry['milestone_progress'] = 0
            else:
                ev_entry.pop('milestone_progress', None)
        dur_mins = self._event_duration_minutes(event_id, ev_entry)
        self.save_vault(vdata)
        log('Showroom event run initialized: event=%d run=%d replay=%r' % (event_id, replay_run, replay_run > 1))
        loan_rs = self._vault_temporary_car_reactions(event_id)
        return reactions.updates(
            reactions.vault_occupy_slot(slot_id, event_id, now),
            reactions.vault_event_start(event_id, now, dur_mins),
            *loan_rs,
        )

    def act_VaultDeoccupySlot(self, r):
        """ActionRequest 242: retire l'événement Showroom actif du slot (bouton Poubelle / Retirer)"""
        rem = r.d[r.p:]
        slot_id = int.from_bytes(rem[:2], 'little') if len(rem) >= 2 else 0
        slot_id, ev_id = profile.remove_vault_slot(self.state, slot_id)
        if not ev_id and len(rem) >= 6:
            ev_id = int.from_bytes(rem[2:6], 'little')
        if getattr(self, 'vault_current_event_id', None) == int(ev_id):
            self.vault_current_event_id = None
        log('VaultDeoccupySlot slot=%d event=%d raw=%s' % (slot_id, ev_id, rem.hex()))
        vdata = self.load_vault()
        if str(ev_id) in vdata.get('events', {}):
            vdata['events'].pop(str(ev_id), None)
            self.save_vault(vdata)
        rs = [reactions.vault_deoccupy_slot(slot_id, ev_id)]
        if ev_id:
            rs.append(reactions.vault_reset_event(ev_id))
        loan = getattr(self, 'vault_loan_car', None)
        if loan:
            if len(loan) > 8:
                # Event IDs 0 and repeated-car events are valid; match the exact loaned event,
                # not just its car ID, so removing one Monza/Speedtail event cannot reset another.
                revoke_this_loan = int(loan[8]) == int(ev_id)
            else:
                revoke_this_loan = int((vaultdb.load_events().get(int(ev_id)) or {}).get('car_id') or 0) == int(loan[0])
            if revoke_this_loan:
                rs.extend(self._vault_revoke_temporary_car())
        return reactions.updates(*rs)

    act_VaultCleanCorruptSlot = act_VaultDeoccupySlot

    def act_VaultExtendEvent(self, r):
        """ActionRequest 247: prolonge la durée de l'événement Showroom (+5, +10 ou +15 jours)"""
        rem = r.d[r.p:]
        log('VaultExtendEvent raw=%s' % rem.hex())
        slots = profile.get_vault_slots(self.state)
        if not slots:
            return reactions.EMPTY
        slot = slots[0]
        slot_id, event_id = int(slot['slot_id']), int(slot['event_id'])
        now = int(time.time())
        profile.set_vault_slot(self.state, slot_id, event_id, now)
        vdata = self.load_vault()
        ev_info = vdata.setdefault('events', {}).setdefault(str(event_id), {'runs': 1, 'stages': {}, 'milestones': []})
        ev_info['start_ts'] = now
        ev_info['extra_mins'] = int(ev_info.get('extra_mins', 0)) + 5 * 1440
        dur_mins = self._event_duration_minutes(event_id, ev_info)
        self.save_vault(vdata)
        return reactions.updates(
            reactions.vault_occupy_slot(slot_id, event_id, now),
            reactions.vault_event_start(event_id, now, dur_mins),
        )

    def act_VaultNotifyAccomplishedEvent(self, r):
        """ActionRequest 251: notification d'événement terminé"""
        event_id = r.u32()
        log('VaultNotifyAccomplishedEvent event=%d' % event_id)
        vdata = self.load_vault()
        acc = vdata.setdefault('accomplished_events', [])
        if event_id not in acc:
            acc.append(event_id)
            self.save_vault(vdata)
        return reactions.EMPTY

    def act_VaultEventStartRace(self, r):
        """ActionRequest 243: validate event/stage and its GDB unlock threshold before a race."""
        # Clear previous Showroom and LP race snapshots before validating this request.
        self.vault_race = None
        self._vault_pass_race_nonce = None
        self._vault_pass_race_event = None
        self._vault_pass_race_tracking = False
        event_id = r.u32()
        stage_id = r.u32()
        car_id = r.u32()
        stage_idx = r.u32()

        event_meta = vaultdb.load_events().get(event_id)
        if not event_meta or stage_id not in event_meta.get('stages', []):
            log('VaultEventStartRace rejected: unknown event/stage event=%d stage=%d' % (
                event_id, stage_id))
            return reactions.EMPTY

        # Honour the threshold actually authored in A9-business.gdb. A threshold
        # of zero is intentional data and is not rewritten into an invented lock.
        required = vaultdb.load_stage_unlocks().get(stage_id)
        if required is not None and int(required) > 0:
            vdata = self.load_vault()
            ev_info = vdata.get('events', {}).get(str(event_id), {})
            completed = self._event_normal_conds_done(ev_info)
            if completed < int(required):
                log('VaultEventStartRace rejected: stage locked event=%d stage=%d progress=%d required=%d' % (
                    event_id, stage_id, completed, int(required)))
                return reactions.EMPTY

        self.vault_race = (event_id, stage_id, car_id, stage_idx)
        try:
            track_lp = bool(legendpass_enabled() and season_v14.season_is_active())
        except Exception as exc:
            track_lp = False
            log('[LEGENDPASS:SHOWROOM] start eligibility check failed: %r' % (exc,))
        self._vault_pass_race_event = int(event_id) if track_lp else None
        self._vault_pass_race_nonce = uuid.uuid4().hex if track_lp else None
        self._vault_pass_race_tracking = track_lp
        log('VaultEventStartRace accepted: event=%d stage=%d car=%d idx=%d pass_xp_tracking=%r' % (
            event_id, stage_id, car_id, stage_idx, track_lp))
        return None

    def _give_vault_reward(self, rw, packs, vdata=None):
        """Applique une récompense d'objectif ou de palier Showroom et retourne les noeuds enfants."""
        if not rw:
            return []
        kind = rw['kind']
        amt = int(rw.get('amount', 1))
        if kind == 0:
            car = int(rw['id'])
            if car not in cardb.load():
                raise ValueError('Showroom blueprint reward references unknown car %d' % car)
            return [(k, []) for k in self.give([{'kind': gachadb.BLUEPRINTS, 'id': car, 'amount': amt}])]
        if kind == 1:
            car = int(rw['id'])
            kids = []
            loan = getattr(self, 'vault_loan_car', None)
            if loan and int(loan[0]) == car:
                # A permanent Showroom key reward must supersede a temporary test-drive loan.
                kids.extend((reaction, []) for reaction in self._vault_revoke_temporary_car())
            v = profile.find_car(self.state, car)
            if v is None:
                profile.give_blueprints(self.state, car, 0)
                kids.append((reactions.car_blueprints(car, 0, 0, 0, 0), []))
                v = profile.find_car(self.state, car)
            if v is not None:
                old_tier = struct.unpack_from('<I', self.state, v + profile.CAR_TIER_BLUEPRINTS)[0]
                old_tiers = self.state[v + profile.CAR_UNLOCKED_TIERS]
                old_levels = self.state[v + profile.CAR_UNLOCKED_LEVELS]
                was_owned = bool(self.state[v + profile.CAR_OWNED])
                if was_owned or self.state[v + profile.CAR_UNLOCK_ITEM_OWNED]:
                    log('Showroom Key already owned for car %d (ignored)' % car)
                    return []
                self.state[v + profile.CAR_OWNED] = 1
                self.state[v + profile.CAR_UNLOCK_ITEM_OWNED] = 1
                tiers = max(1, old_tiers)
                levels = cardb.unlocked_levels(car, tiers)
                self.state[v + profile.CAR_UNLOCKED_TIERS] = tiers
                self.state[v + profile.CAR_UNLOCKED_LEVELS] = levels
                add = garage_value_of(car) if not was_owned else 0
                log('Showroom Key obtained for car %d (stars=%d, levels=%d)' % (car, tiers, levels))
                kids += [
                    (reactions.car_owned(car, old_tier, old_tier), []),
                    (reactions.car_tiers(car, old_tiers, tiers, old_tier, old_levels, levels, old_tier), []),
                    (reactions.car_ready_to_unlock(car), []),
                    *[(x, []) for x in (self.add_garage_value(add) if add else [])],
                ]
            return kids
        if kind == 3:
            car = int(rw['id'])
            which = int(rw.get('which', -1))
            item = int(rw.get('item', 0))
            if which not in (0, 1) or item <= 0:
                log('Showroom customization reward malformed; not applied: %r' % rw)
                return []
            if which == 1 and item not in cardb.custom_parts().get(car, []):
                log('Showroom custom-part reward %d does not belong to car %d; not applied' % (item, car))
                return []
            log('Showroom customization/decal reward: car=%d which=%d item=%d' % (car, which, item))
            return [(k, []) for k in self.give_customization(car, which, item)]
        if kind == 8:
            item = int(rw['id'])
            owners = [int(car) for car, part_ids in cardb.custom_parts().items() if item in part_ids]
            if len(owners) != 1:
                log('Showroom standalone custom-part reward %d has %d owner cars; not applied' % (item, len(owners)))
                return []
            car = owners[0]
            log('Showroom standalone custom-part reward: car=%d item=%d' % (car, item))
            return [(k, []) for k in self.give_customization(car, 1, item)]
        if kind == 2:
            cur_id = int(rw['id'])
            old_b = profile.get_balance(self.state, cur_id)
            profile.set_balance(self.state, cur_id, old_b + amt)
            return [(reactions.wallet_balance(cur_id, old_b, old_b + amt), [])]
        if kind == 9:
            gacha_id = int(rw['id'])
            # This function is called only for rewards decoded from Showroom stages/milestones.
            # Some legacy Showroom packs have numeric STR_GACHA_BOX_TITLE_0268..0273 names,
            # not the newer SHOWROOM_GACHA prefix. Route every event pack through its exact
            # GDB reward table. Never fall back to pack_node(), which intentionally substitutes
            # 3-6 random all-garage blueprints for Career-season map packs.
            showroom_pack = gachadb.pack_by_id(gacha_id)
            if not showroom_pack or not showroom_pack.get('slots'):
                log('Showroom GDB reward pack %d missing/empty; reward not substituted' % gacha_id)
                return []
            count = max(1, min(10, amt))
            rewards = [rw_item for _ in range(count) for rw_item in gachadb.open_pack(showroom_pack)]
            title = str(showroom_pack.get('title', ''))
            bp_rewards = sum(1 for item in rewards if item.get('kind') == gachadb.BLUEPRINTS)
            log('Showroom GDB reward pack %d (%s) x%d; slots=%d; cards=%d; blueprint_cards=%d' %
                (gacha_id, title, count, len(showroom_pack.get('slots', [])), len(rewards), bp_rewards))
            pn = (reactions.gacha_boxes_opened(gacha_id, count), [(k, []) for k in self.give(rewards)])
            if pn:
                packs.append(pn)
            return []
        if kind == 5:
            if rw.get('form') == 2:
                car = int(rw['id'])
                n = profile.get_epic_parts(self.state, car)
                profile.set_epic_parts(self.state, car, n + amt)
                return [(bytes([reactions.SYS_INVENTORY, 0x20, 2]) + struct.pack('<III', car, n, n + amt), [])]
            return [(k, []) for k in self.give([{'kind': gachadb.PART, 'stat': int(rw.get('stat', 0)),
                                                 'class': rw.get('class'), 'amount': amt}])]
        if kind == 10:
            unlock_ev = int(rw['id'])
            if vdata is not None:
                unlocked = vdata.setdefault('unlocked_conditions', [])
                if unlock_ev not in unlocked:
                    unlocked.append(unlock_ev)
            log('Showroom unlock condition achieved for event_id=%d' % unlock_ev)
            return [(reactions.vault_accomplish_event(unlock_ev), [])]
        return []

    def _safe_give_vault_reward(self, rw, packs, vdata=None, context='stage'):
        """Apply one Showroom reward atomically so a malformed item cannot roll back the race.

        Snapshot only the state immediately before this single reward. On failure, restore this
        snapshot and continue processing other valid goals/milestones from the same finish.
        """
        before_state = bytes(self.state)
        before_vdata = copy.deepcopy(vdata) if isinstance(vdata, dict) else None
        before_packs = len(packs)
        try:
            bp_before = bp_after = None
            trade_before = None
            bp_car = None
            if rw and int(rw.get('kind', -1)) == 0:
                bp_car = int(rw['id'])
                bp_pos = profile.find_car(self.state, bp_car)
                if bp_pos is not None:
                    bp_before = profile._u32(self.state, bp_pos + profile.CAR_TIER_BLUEPRINTS)
                try:
                    trade_before = profile.get_balance(self.state, self.CURRENCY_TRADE_COINS)
                except Exception:
                    trade_before = None
            nodes = self._give_vault_reward(rw, packs, vdata)
            if bp_car is not None:
                bp_pos = profile.find_car(self.state, bp_car)
                if bp_pos is not None:
                    bp_after = profile._u32(self.state, bp_pos + profile.CAR_TIER_BLUEPRINTS)
                try:
                    trade_after = profile.get_balance(self.state, self.CURRENCY_TRADE_COINS)
                except Exception:
                    trade_after = None
                log('[SHOWROOM_BP] context=%s car=%s requested=%s inventory=%s->%s trade_coins=%s->%s nodes=%d' % (
                    context, bp_car, rw.get('amount', 1), bp_before, bp_after,
                    trade_before, trade_after, len(nodes)))
            elif rw and int(rw.get('kind', -1)) == 9:
                log('[SHOWROOM_PACK] context=%s pack=%s amount=%s queued=%d' % (
                    context, rw.get('id'), rw.get('amount', 1), len(packs) - before_packs))
            return nodes
        except Exception as exc:
            self.state = bytearray(before_state)
            if before_vdata is not None:
                vdata.clear()
                vdata.update(before_vdata)
            del packs[before_packs:]
            log('[SHOWROOM_REWARD] isolated failure context=%s reward=%r error=%r; other race rewards continue' % (
                context, rw, exc))
            return []

    def act_VaultEventFinishRace(self, r):
        """ActionRequest 244: fin de course Showroom dynamique pour les 164 étapes"""
        r.u32()
        position = r.u8()
        n = r.u32()
        ints = [r.u32() for _ in range(min(n, 64))]
        nt = r.u32() if n in range(65) else 0
        times = [r.u32() for _ in range(min(nt, 16))]
        stats = (ints, times)
        failed = self.chase_failed(r)

        vr = getattr(self, 'vault_race', None)
        self.vault_race = None
        if not vr:
            self._vault_pass_race_nonce = None
            self._vault_pass_race_event = None
            self._vault_pass_race_tracking = False
            log('VaultEventFinishRace ignored: no accepted Showroom race is active')
            return None
        pass_nonce = getattr(self, '_vault_pass_race_nonce', None)
        pass_event = getattr(self, '_vault_pass_race_event', None)
        pass_tracking = bool(getattr(self, '_vault_pass_race_tracking', False))
        self._vault_pass_race_nonce = None
        self._vault_pass_race_event = None
        self._vault_pass_race_tracking = False
        event_id, stage_id, car_id, stage_idx = vr

        races = []
        if car_id is not None and profile.find_car(self.state, car_id) is not None:
            cnt = profile.get_car_races(self.state, car_id, 0)
            profile.set_car_races(self.state, car_id, 0, cnt + 1)
            races = [reactions.car_races(car_id, 0, cnt, min(cnt + 1, 0xffff))]

        root_kids = []
        packs = []

        credits_table = [1200, 800, 500, 300]
        pos_credits = credits_table[position - 1] if (not failed and position in range(1, 5)) else 0
        if pos_credits:
            old_c = profile.get_balance(self.state, CURRENCY_CREDITS)
            profile.set_balance(self.state, CURRENCY_CREDITS, old_c + pos_credits)
            root_kids.append((reactions.wallet_balance(CURRENCY_CREDITS, old_c, old_c + pos_credits), []))

        if not failed:
            stage_goals = vaultdb.load().get(stage_id, [])
            vdata = self.load_vault()
            ev_info = vdata.setdefault('events', {}).setdefault(str(event_id), {'runs': 1, 'stages': {}, 'milestones': []})
            st_prog = ev_info.setdefault('stages', {}).setdefault(str(stage_id), {})
            is_replay = int(ev_info.get('runs', 1)) not in (0, 1)
            achieved = []

            # 1. Vérifier d'abord les défis à conditions de l'étape
            for el in stage_goals:
                if not el['variants']:
                    continue
                idx = el['index']
                cur_cnt = int(st_prog.get(str(idx), 0))
                v0 = el['variants'][0]
                v1 = el['variants'][1] if len(el['variants']) in range(2, 10) else None
                max_c = int(v0.get('max_claims', 1))
                if cur_cnt in range(max_c):
                    condition_ok = vaultdb.check_conditions(v0['conds'], self.state, car_id, position, stats, failed)
                    if not condition_ok and any(c[0] == 'stat' and c[1] == 12 for c in v0['conds']):
                        details = vaultdb.explain_conditions(v0['conds'], self.state, car_id, position, stats)
                        missing = ['%r observed=%r' % (c, value) for c, value, ok in details if not ok]
                        log('Showroom nitro/stat objective not met: event=%d stage=%d goal=%d missing=%s' % (
                            event_id, stage_id, idx, '; '.join(missing)))
                    if condition_ok:
                        st_prog[str(idx)] = cur_cnt + 1
                        achieved.append(idx)
                        chosen_v = v1 if (is_replay and v1) else v0
                        if is_replay and chosen_v.get('first_run_only'):
                            rw_kids = []
                            log('Showroom first-run-only reward suppressed on replay: event=%d stage=%d goal=%d' %
                                (event_id, stage_id, idx))
                        else:
                            rw_kids = self._safe_give_vault_reward(chosen_v.get('reward'), packs, vdata, 'goal:%s' % idx)
                        c_node = reactions.vault_stage_conditions(event_id, stage_id, [idx])
                        root_kids.append((c_node, rw_kids))

            # 2. Donner la récompense d'achèvement d'étape (Indice 0) UNIQUEMENT si tous les défis sont au max
            cond_goals = [g for g in stage_goals if g['variants']]
            all_done = bool(cond_goals) and all(
                int(st_prog.get(str(g['index']), 0)) >= int(g['variants'][0].get('max_claims', 1))
                for g in cond_goals
            )
            if all_done:
                for el in stage_goals:
                    if el['finish_reward'] and not el['variants']:
                        idx = el['index']
                        if int(st_prog.get(str(idx), 0)) == 0:
                            st_prog[str(idx)] = 1
                            achieved.append(idx)
                            rw_kids = self._safe_give_vault_reward(el['finish_reward'], packs, vdata, 'finish:%s' % idx)
                            c_node = reactions.vault_stage_conditions(event_id, stage_id, [idx])
                            root_kids.append((c_node, rw_kids))

            if achieved:
                # 3. Mettre à jour le compteur global de l'étape (Kind 7) pour les paliers et le pourcentage
                st_conds = self._stage_normal_conds_done(stage_id, st_prog)
                root_kids.append((reactions.vault_stage_progress(event_id, stage_id, st_conds), []))

                # 4. Vérifier les paliers de progression globale de l'événement (Kind 8)
                # Stage finish-reward rows also appear in `achieved`, but are not
                # normal objective conditions and must not advance cumulative milestones.
                new_condition_count = sum(1 for goal in stage_goals
                                          if goal.get('variants') and goal.get('index') in achieved)
                total_conds = self._record_vault_milestone_progress(event_id, ev_info, new_condition_count)
                ev_meta = vaultdb.load_events().get(event_id)
                if ev_meta:
                    claimed_ms = set(int(x) for x in ev_info.get('milestones', []))
                    new_ms = []
                    ms_kids = []
                    for ms_idx, ms in enumerate(ev_meta.get('milestones', [])):
                        if total_conds >= int(ms['req']) and ms_idx not in claimed_ms:
                            claimed_ms.add(ms_idx)
                            new_ms.append(ms_idx)
                            rws = ms.get('rewards', [])
                            if rws:
                                chosen_ms_rw = rws[1] if (is_replay and len(rws) > 1) else rws[0]
                                if not chosen_ms_rw.get('first_only') or not is_replay:
                                    ms_kids.extend(self._safe_give_vault_reward(chosen_ms_rw.get('reward'), packs, vdata, 'milestone:%s' % ms_idx))
                    if new_ms:
                        ev_info['milestones'] = sorted(claimed_ms)
                        root_kids.append((reactions.vault_milestones(event_id, new_ms, 2), ms_kids))
                        log('Showroom milestones reached for ev=%d (total_conds=%d): %r' % (
                            event_id, total_conds, new_ms))

                    if total_conds >= int(ev_meta.get('total_conditions', 999999)):
                        acc = vdata.setdefault('accomplished_events', [])
                        if event_id not in acc:
                            acc.append(event_id)
                        pass

                self.save_vault(vdata)
            log('VaultEventFinishRace: ev=%d stage=%d car=%d achieved=%r' % (
                event_id, stage_id, car_id, achieved))

        sp_nodes = []
        if pass_tracking and pass_nonce and pass_event == event_id and not failed:
            try:
                award = legendpass_xp.record_campaign_finish(
                    HERE, self.fed, event_id, position, stats[1], pass_nonce,
                    failed=failed, multiplier=season_v14.config().get('xp_multiplier', 1.0))
                if award:
                    log('[LEGENDPASS:SHOWROOM_XP] event=%d stage=%d earned=%d total=%d duration=%.3f bracket=%s ui_available=%r' %
                        (event_id, stage_id, award['earned_xp'], award['experience'],
                         award.get('duration_seconds', 0.0), award.get('bracket_seconds'),
                         getattr(self, '_legendpass_available', False)))
                    if getattr(self, '_legendpass_available', False):
                        sp_nodes = season_v14.progress_reactions(
                            award['previous_xp'], award['experience'], season_v14.load_claims(self.fed),
                            premium_owned=self.legendpass_premium_owned())
                else:
                    log('[LEGENDPASS:SHOWROOM_XP] no award: duplicate nonce, invalid time/position or failed race; event=%d times=%r' %
                        (event_id, stats[1]))
            except Exception as exc:
                log('LegendPass Showroom XP skipped; normal Showroom result preserved: %r' % (exc,))

        ms = missions.race(self.state, 0xff if failed else position, stats) + missions.sync(self.state)
        extra = [(x, []) for x in self.daily_progress(self.TASK_RACE) + ms + races]
        result = reactions.vault_race_result(event_id, stage_id, 0xff if failed else position, not failed)
        # The loan belongs to the occupied Showroom event, not to one race. Keep its paid
        # tune until the player removes/switches the event; deoccupying still restores the
        # original unowned profile record in _vault_revoke_temporary_car().
        if sp_nodes:
            return reactions.forest_hidden(sp_nodes, (result, root_kids), *packs, *extra) + bytes(2)
        return reactions.forest((result, root_kids), *packs, *extra) + bytes(2)

    def __init__(self, conn):
        self.conn = conn
        self.n = 0
        # A push-triggered reconnect can arrive on a fresh TCP session before LogInRequest.
        self.fed = None
        self.state = None
        self.save_path = None
        self._legendpass_available = False
        self._pass_race_nonce = None
        self._pass_race_event = None
        self._pass_race_tracking = False
        self._vault_pass_race_nonce = None
        self._vault_pass_race_event = None
        self._vault_pass_race_tracking = False
        self.pending = []
        self.tle_pending = []
        self.vault_loan_car = None
        self.vault_current_event_id = None
        self._login_rotation_now = None
        self._login_rotation_pinned = False

    async def send(self, payload, note=''):
        log('BL >> %s (%d bytes)\n%s' % (note, len(payload), hexdump(payload, 512)))
        await self.conn.send(payload)

    def _release_login_rotation_snapshot(self):
        if getattr(self, '_login_rotation_pinned', False):
            self._login_rotation_pinned = False
            season_v14.unpin_login_rotation()

    async def on_message(self, payload):
        self.n += 1
        kind = payload[0]
        if kind != 3:      # action requests are logged in one line by on_action
            log('BL << msg #%d (%d bytes)\n%s' % (self.n, len(payload), hexdump(payload)))
        if kind == 0:
            try:
                await self.on_login(Reader(payload[1:]))
            finally:
                # Covers exceptions during login preparation before the first socket await.
                self._release_login_rotation_snapshot()
        elif kind == 2:
            await self.on_reconnect(Reader(payload[1:]))
        elif kind == 3:
            await self.on_action(Reader(payload[1:]))
        else:
            log('BL unhandled client message type %d' % kind)

    async def on_reconnect(self, r):
        """A ReconnectRequest (client message 2) follows SeasonPassRefreshNotification.

        R20 logs showed the client sends a one-byte message (type only). Reply with the
        matching ReconnectResult success variant; the client may then send a normal login
        request to reload the saved profile. No wallet or entitlement mutation happens here.
        """
        extra = r.rest()
        if extra:
            log('[LEGENDPASS:R21_RECONNECT] unexpected request tail bytes=%d hex=%s' %
                (len(extra), extra[:32].hex()))
        # Server message 2 = ReconnectResult; result.which 0 = success payload.
        # ReconnectResult is an empty success object in this client build.
        await self.conn.send(b'\x02\x00')
        log('[LEGENDPASS:R21_RECONNECT] ReconnectResult sent; bytes=2 state_loaded=%r' %
            (getattr(self, 'save_path', None) is not None))

    def _bind_tle_action_profile(self, action_fed):
        """Bind a post-ReconnectRequest TLE action to its already-saved profile.

        A reconnect can create a fresh Session before another LogInRequest is sent.  In that
        path on_reconnect() only acknowledges the reconnect; it does not hydrate profile state.
        The ActionRequest itself carries the fed id, so use it to reopen ONLY an existing save.
        Never create a new profile or switch an already-authenticated Session to another user.
        """
        fed = str(action_fed or '').strip()
        if fed.startswith('fed_id:'):
            fed = fed.split(':', 1)[1]
        if not fed or len(fed) > 128 or not all(ch.isalnum() or ch in '_-' for ch in fed):
            log('[TLE_ACTION_PROFILE] rejected invalid/missing action fed id=%r' % (action_fed,))
            return False

        current = str(getattr(self, 'fed', '') or '')
        if current and current != fed:
            log('[TLE_ACTION_PROFILE] rejected fed mismatch session=%s action=%s' % (current, fed))
            return False

        # Normal logged-in sessions already have state. Only fresh reconnect sessions need
        # this disk rebind; do not reload over a live in-memory profile.
        if self.state is not None and current == fed:
            return True

        save_path = os.path.join(HERE, 'data', 'save_%s.bin' % fed)
        if not os.path.isfile(save_path):
            log('[TLE_ACTION_PROFILE] no existing profile save for reconnect fed=%s path=%s' % (fed, save_path))
            return False
        try:
            with open(save_path, 'rb') as fh:
                state = bytearray(fh.read())
            profile.Layout(state)  # Validate the exact persisted profile before binding it.
        except Exception as exc:
            log('[TLE_ACTION_PROFILE] profile reload failed fed=%s error=%r' % (fed, exc))
            return False

        self.fed = fed
        self.credential = 'fed_id:' + fed
        self.state = state
        self.save_path = save_path
        self.vault_loan_car = None
        self.pending = []
        self.tle_pending = []
        self.vault_current_event_id = None
        self.vault_synced = False
        log('[TLE_ACTION_PROFILE] rehydrated saved profile after reconnect fed=%s bytes=%d' % (fed, len(state)))
        return True

    async def on_action(self, r):
        """ActionRequest: u32 action id, string fed id, u16 action type, action specific params.
        ActionResult: msg 6, {u32 next_action_id, u32 last_committed_action_id, u64 server_time},
        u16 action type, result<payload, error> (u8 which = 0, then the payload).
        The profile is server-authoritative: a handler changes self.state (saved to disk) and returns the
        reactions that make the client apply the same change to its copy.  Unknown actions get an empty
        success, i.e. nothing changes."""
        action_id = r.u32(); fed = r.string(); action_type = struct.unpack_from('<H', r.d, r.p)[0]; r.p += 2
        params = r.rest()
        name = ACTION_NAMES.get(action_type, '?')
        log('ActionRequest id=%d type=%d %s params=%s' % (action_id, action_type, name, params[:64].hex()))
        # ReconnectResult alone does not restore profile state. TLE start/finish/claim actions
        # carry the authenticated fed id in the ActionRequest envelope, so rehydrate the
        # existing save before any event handler touches wallet, garage, or replay state.
        tle_action = name in ('TLEventStartRace', 'TLEventFinishRace',
                              'TLEventClaimRankRewards', 'TLEventAutoclaimRewards',
                              'TLEventRefreshClaimState')
        tle_profile_ready = True
        if tle_action:
            tle_profile_ready = self._bind_tle_action_profile(fed or getattr(self, 'fed', None))
            if not tle_profile_ready:
                log('[TLE_ACTION_PROFILE] action blocked safely name=%s action_id=%d' % (name, action_id))
        if name in ('PurchaseOfflineProduct', 'SeasonPassValidateProductPurchase'):
            # R12: decode the leading length-prefixed string and print the opaque tail in short lines.
            # This is diagnostic only: it does not change the wallet, purchase state, or entitlement.
            try:
                probe_reader = Reader(params)
                primary = probe_reader.string()
                tail = probe_reader.rest()
                log('[LEGENDPASS:R12_REQUEST] id=%d type=%d action=%s total_bytes=%d primary=%r primary_bytes=%d tail_bytes=%d' %
                    (action_id, action_type, name, len(params), primary, len(primary.encode('utf-8')), len(tail)))
                for off in range(0, len(tail), 12):
                    log('[LEGENDPASS:R12_TAIL] id=%d type=%d offset=%d hex=%s' %
                        (action_id, action_type, off, tail[off:off+12].hex()))
            except Exception as probe_exc:
                log('[LEGENDPASS:R12_REQUEST_PARSE_ERROR] id=%d type=%d action=%s total_bytes=%d error=%r raw_prefix=%s' %
                    (action_id, action_type, name, len(params), probe_exc, params[:32].hex()))
        elif name in ('SeasonPassBuyTier', 'SeasonPassClaimPendingRewards'):
            log('[LEGENDPASS:R12_ACTION] id=%d type=%d action=%s bytes=%d' %
                (action_id, action_type, name, len(params)))
        payload = None
        handler = getattr(self, 'act_' + name, None)
        if name in ('TLEventStartRace', 'TLEventFinishRace', 'TLEventClaimRankRewards',
                    'TLEventAutoclaimRewards', 'TLEventRefreshClaimState') and not tle_profile_ready:
            handler = None
        exp = experiment() if name == 'ProcessPendingSeshatTransactions' and not getattr(self, 'exp_done', False) else ''
        self.exp_done = self.exp_done if hasattr(self, 'exp_done') else False
        if exp:
            self.exp_done = True   # research hook: data/exp.txt = reactions as hex, space separated
        if exp.startswith('raw:'):                    # the whole updates block as hex
            payload = bytes.fromhex(exp[4:])
        elif exp and all(ch in '0123456789abcdefABCDEF ' for ch in exp):
            payload = reactions.updates(*[bytes.fromhex(x) for x in exp.split()])
        elif handler:
            before = bytes(self.state)
            try:
                payload = handler(Reader(params))
            except Exception as e:
                log('action %s failed: %r' % (name, e))
                self.state = bytearray(before)
            if bytes(self.state) != before:
                self.save()
        if payload is None and getattr(self, 'pending', None):     # held-back reactions ride on an empty answer
            payload = reactions.updates(*self.pending)
            log('delivering %d held-back reaction(s) with %s' % (len(self.pending), name))
            self.pending = []
        if payload is None:
            payload = reactions.EMPTY
        if name in ('PurchaseOfflineProduct', 'SeasonPassValidateProductPurchase'):
            log('[LEGENDPASS:R12_RESPONSE] id=%d type=%d action=%s result_payload_bytes=%d wallet_mutated=%r entitlement=%r' %
                (action_id, action_type, name, len(payload), bytes(self.state) != before if 'before' in locals() else False,
                 self.legendpass_premium_owned() if hasattr(self, 'fed') else False))
        w = Writer()
        w.u8(6)
        w.u32(action_id + 1).u32(action_id).u64(int(time.time()))
        w.raw(struct.pack('<H', action_type))
        w.u8(0)                       # result.which = payload
        w.raw(payload); w.raw(bytes(256))
        await self.conn.send(w.bytes())

    def save(self):
        # TCP sessions can close before the first LogInRequest. In that case these
        # attributes are intentionally unset and there is no profile to flush.
        save_path = getattr(self, 'save_path', None)
        state = getattr(self, 'state', None)
        if not save_path or state is None:  # experiment / pre-login session: never stored
            return False
        # A Showroom test-drive is a session-only loan. Persist all ordinary profile changes,
        # but never persist the loan's temporary star/level/stat upgrades.
        persisted = state
        loan = getattr(self, 'vault_loan_car', None)
        if loan:
            try:
                car_id, _bp, old_tiers, old_levels, _loan_tiers, _loan_levels = loan[:6]
                old_stats = loan[6] if len(loan) > 6 else (0, 0, 0, 0)
                created_record = bool(loan[7]) if len(loan) > 7 else False
                persisted = bytearray(state)
                v = profile.find_car(persisted, car_id)
                if v is not None:
                    persisted[v + profile.CAR_UNLOCKED_TIERS] = old_tiers
                    persisted[v + profile.CAR_UNLOCKED_LEVELS] = old_levels
                    for stat, original in enumerate(old_stats):
                        if original is not None:
                            profile.set_stat_level(persisted, car_id, stat, original)
                if created_record and profile.remove_pristine_unowned_car_record(persisted, car_id):
                    log('Showroom test-drive save: discarded empty temporary car record car=%d' % car_id)
            except Exception as exc:
                # Fail closed: do not write a profile containing unverified temporary upgrades.
                log('Showroom test-drive save blocked: could not sanitize loaned car: %r' % (exc,))
                return False
        tmp = save_path + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(persisted)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, save_path)
        return True


    def _legendpass_autoclaim_journal_path(self):
        """One small transaction journal per profile, independent of the active season."""
        fed = str(self.fed)
        if not fed or not all(ch.isalnum() or ch in '_-' for ch in fed):
            raise ValueError('invalid fed id for Legend Pass auto-claim journal')
        return os.path.join(HERE, 'data', 'legendpass_autoclaim_%s.json' % fed)

    @staticmethod
    def _legendpass_autoclaim_remove_journal(path):
        try:
            os.remove(path)
        except FileNotFoundError:
            pass

    def _recover_legendpass_autoclaim_journal(self):
        """Finish or roll back the tiny gap between profile save and claims-ledger save."""
        try:
            path = self._legendpass_autoclaim_journal_path()
            with open(path, encoding='utf-8') as f:
                journal = json.load(f)
            if int(journal.get('version', 0)) != 1:
                raise ValueError('unsupported auto-claim journal version')
            event_id = str(journal['event_id'])
            season_key = str(journal['season_key'])
            expected = journal['claims']
            expected_claims = {
                'free': set(int(x) for x in expected.get('free', [])),
                'legend': set(int(x) for x in expected.get('legend', [])),
            }
            current_claims = season_v14.load_claims_for_event(self.fed, event_id, season_key)
            if (expected_claims['free'].issubset(current_claims['free']) and
                    expected_claims['legend'].issubset(current_claims['legend'])):
                self._legendpass_autoclaim_remove_journal(path)
                log('[LEGENDPASS:R59.2_AUTOCLAIM] recovered journal: claims were already committed event=%s' % event_id)
                return True

            state_hash = hashlib.sha256(bytes(self.state)).hexdigest()
            if state_hash == str(journal.get('after_sha256') or ''):
                season_v14.save_claims_for_event(self.fed, event_id, season_key, expected_claims)
                self._legendpass_autoclaim_remove_journal(path)
                log('[LEGENDPASS:R59.2_AUTOCLAIM] recovered journal: profile save succeeded; claims finalized event=%s' % event_id)
                return True
            if state_hash == str(journal.get('before_sha256') or ''):
                self._legendpass_autoclaim_remove_journal(path)
                log('[LEGENDPASS:R59.2_AUTOCLAIM] recovered journal: profile save never committed; event will be retried event=%s' % event_id)
                return True

            log('[LEGENDPASS:R59.2_AUTOCLAIM] BLOCKED: journal/profile hash mismatch; no rewards re-applied event=%s' % event_id)
            return False
        except FileNotFoundError:
            return True
        except Exception as exc:
            log('[LEGENDPASS:R59.2_AUTOCLAIM] journal recovery failed closed: %r' % (exc,))
            return False

    def _grant_archived_reward_without_reaction(self, archived, tier, kind, what, amount):
        """Apply an archived reward to the persistent profile; login state reflects it directly."""
        amount = int(amount)
        if kind == 0:
            self.give([{'kind': gachadb.BLUEPRINTS, 'id': int(what), 'amount': amount}])
        elif kind == 1:
            self._give_vault_reward({'kind': 1, 'id': int(what), 'amount': amount}, [])
        elif kind == 2:
            self.give([{'kind': gachadb.CURRENCY, 'id': int(what), 'amount': amount}])
        elif kind == 5 and int(what[0]) == 2:
            self._give_vault_reward({'kind': 5, 'form': 2, 'id': int(what[1]), 'amount': amount}, [])
        elif kind == 5:
            self.give([{'kind': gachadb.PART, 'stat': int(what[1]), 'class': int(what[2]), 'amount': amount}])
        elif kind == 3:
            self.give_archived_season_customization(
                *what, archived['cosmetic_candidates'], archived['featured_ids'])
        elif kind == 7:
            car_class, star_tier = int(what[0]), int(what[1])
            if not (0 <= car_class <= 4 and 1 <= star_tier <= 5):
                raise ValueError('invalid archived wildcard class=%d tier=%d' % (car_class, star_tier))
            self.give([{'kind': gachadb.WILDCARD, 'class': car_class,
                        'tier': star_tier, 'amount': amount}])
        elif kind == 9:
            gacha_id = int(what)
            count = max(1, min(5, amount))
            if gacha_id not in season_v14.SEASON_CARD_PACK_IDS or not gachadb.pack_by_id(gacha_id):
                raise ValueError('unknown archived season pack id %d' % gacha_id)
            # No client claim popup exists for an expired pass. Grant the pack's cards
            # directly to the account from that season's preserved card pool.
            cards = [gachadb.roll(archived['pack_pool'])
                     for _ in range(count * season_v14.SEASON_CARDS_PER_PACK)]
            self.give(cards)
        elif kind == 10:
            # Passive season perks have no standalone wallet/profile item in this server.
            log('[LEGENDPASS:R59.2_AUTOCLAIM] passive tier benefit recorded as settled tier=%d' % tier)
        else:
            raise ValueError('unsupported archived reward kind=%s tier=%d' % (kind, tier))

    def _auto_claim_completed_seasons_on_login(self):
        """Automatically settle every eligible expired pass before the login state is serialized."""
        if not getattr(self, 'save_path', None) or self.state is None:
            return 0
        if not legendpass_enabled():
            return 0
        if not self._recover_legendpass_autoclaim_journal():
            return 0
        try:
            season_v14.ensure_active_season()
        except Exception as exc:
            log('[LEGENDPASS:R59.2_AUTOCLAIM] rotation refresh failed; auto-claim skipped: %r' % (exc,))
            return 0

        processed = 0
        skipped_ids = set()
        # Rotation history is bounded; this guard also protects against malformed state.
        for _ in range(64):
            try:
                archived = season_v14.pending_completed_season(
                    self.fed, self.state, skip_event_ids=skipped_ids)
            except Exception as exc:
                log('[LEGENDPASS:R59.2_AUTOCLAIM] archive scan failed safely; login continues: %r' % (exc,))
                return processed
            if not archived:
                break
            event_id = str(archived.get('event_id') or '')
            if not event_id:
                log('[LEGENDPASS:R59.2_AUTOCLAIM] invalid archive entry without event UUID; stopping')
                break
            if archived.get('archive_missing'):
                log('[LEGENDPASS:R59.2_AUTOCLAIM] archive unavailable; no rewards granted event=%s season=%s' %
                    (event_id, archived.get('season_name', '')))
                skipped_ids.add(event_id)
                continue

            premium_owned = self.legendpass_premium_owned_for_season(
                archived['event_id'], archived['season_key'])
            claims = {
                'free': set(archived['claims']['free']),
                'legend': set(archived['claims']['legend']),
            }
            grant_rows = []
            locked_premium_tiers = []
            for tier, track, rewards in archived['todo']:
                if track == 'free':
                    grant_rows.append((tier, track, rewards))
                    claims['free'].add(int(tier))
                elif premium_owned:
                    grant_rows.append((tier, track, rewards))
                    claims['legend'].add(int(tier))
                else:
                    # The season has expired and had no matching purchase. Finalize the
                    # locked lane without granting it, so it cannot attach to the next pass.
                    claims['legend'].add(int(tier))
                    locked_premium_tiers.append(int(tier))

            if not grant_rows:
                try:
                    season_v14.save_claims_for_event(
                        self.fed, archived['event_id'], archived['season_key'], claims)
                except Exception as exc:
                    log('[LEGENDPASS:R59.2_AUTOCLAIM] could not finalize locked premium lane; will retry next login event=%s error=%r' %
                        (event_id, exc))
                    return processed
                log('[LEGENDPASS:R59.2_AUTOCLAIM] finalized expired unowned premium lane only event=%s tiers=%d' %
                    (event_id, len(locked_premium_tiers)))
                skipped_ids.add(event_id)
                continue

            before_state = bytearray(self.state)
            # The recovery comparison runs immediately after load_state(), before migrations.
            # Hash the on-disk profile (not this session's migrated in-memory copy), so a
            # crash before save is distinguishable from a completed profile write.
            try:
                with open(self.save_path, 'rb') as profile_file:
                    before_hash = hashlib.sha256(profile_file.read()).hexdigest()
            except OSError:
                before_hash = hashlib.sha256(bytes(before_state)).hexdigest()
            journal_path = None
            profile_saved = False
            try:
                applied = 0
                for tier, track, rewards in grant_rows:
                    for kind, what, amount in rewards:
                        self._grant_archived_reward_without_reaction(
                            archived, int(tier), int(kind), what, int(amount))
                        applied += 1
                after_hash = hashlib.sha256(bytes(self.state)).hexdigest()
                if after_hash != before_hash:
                    journal = {
                        'version': 1,
                        'event_id': event_id,
                        'season_key': str(archived['season_key']),
                        'season_name': str(archived.get('season_name') or ''),
                        'before_sha256': before_hash,
                        'after_sha256': after_hash,
                        'claims': {
                            'free': sorted(claims['free']),
                            'legend': sorted(claims['legend']),
                        },
                        'created_utc': int(time.time()),
                    }
                    journal_path = self._legendpass_autoclaim_journal_path()
                    os.makedirs(os.path.dirname(journal_path), exist_ok=True)
                    self._write_json_atomic(journal_path, journal)
                    if not self.save():
                        raise OSError('profile save did not complete')
                    profile_saved = True
                    # If this atomic claims write fails, leave the journal in place. The next
                    # login will detect the saved profile hash and finish claims without re-granting.
                    season_v14.save_claims_for_event(
                        self.fed, archived['event_id'], archived['season_key'], claims)
                    self._legendpass_autoclaim_remove_journal(journal_path)
                else:
                    # Passive-only tiers have no inventory representation; no profile delta exists.
                    season_v14.save_claims_for_event(
                        self.fed, archived['event_id'], archived['season_key'], claims)
                log('[LEGENDPASS:R59.2_AUTOCLAIM] SUCCESS fed=%s season=%s event=%s premium_owned=%r rewards=%d tiers=%d locked_premium=%d' %
                    (self.fed, archived.get('season_name', ''), event_id, premium_owned,
                     applied, len(grant_rows), len(locked_premium_tiers)))
                processed += 1
            except Exception as exc:
                if profile_saved:
                    # The rewards are already on disk. Do not roll them back in memory or
                    # delete the journal; stop here so a retry cannot duplicate the grant.
                    log('[LEGENDPASS:R59.2_AUTOCLAIM] profile saved; claim-ledger finalization deferred to next login event=%s error=%r' %
                        (event_id, exc))
                    return processed
                self.state = before_state
                log('[LEGENDPASS:R59.2_AUTOCLAIM] FAILED before profile commit; event can be retried event=%s error=%r' %
                    (event_id, exc))
                if journal_path:
                    try:
                        self._legendpass_autoclaim_remove_journal(journal_path)
                    except Exception:
                        pass
                skipped_ids.add(event_id)
                continue
            skipped_ids.add(event_id)
        return processed

    # ---- action handlers: return the result payload (default: empty updates) ----------------------------
    def act_MiscellaneousCheckUniqueUserName(self, r):
        return reactions.EMPTY + b'\x01'              # {updates, isUniqueUserName = true}: nobody else is here

    def act_MiscellaneousSetUniqueUserName(self, r):
        new = r.string(); old = profile.get_name(self.state)
        profile.set_name(self.state, new)
        log('user name %r -> %r' % (old, new))
        return reactions.updates(reactions.user_name(old, new))

    act_MiscellaneousSetUserName = act_MiscellaneousSetUniqueUserName

    def act_ChangeMenuTutorialState(self, r):
        index = r.u32(); new = r.u32(); old = profile.get_tutorial(self.state, index)
        if old is None or old == new:
            return None
        profile.set_tutorial(self.state, index, new)
        tut = reactions.menu_tutorial(index, old, new)
        if index == 20 and new == profile.TUTORIAL_DONE:
            # the store tutorial's "buy": the client sends no purchase, only this step.  The whole stock of its
            # Camaro LT slot is given for free (the slot shows the normal price)
            m = market.load(self.fed, self.market_offer)
            sl = m['slots'][market.TUTORIAL_SLOT]
            if sl['item'] == ['bp', market.TUTORIAL_CAR] and sl['remaining'] > 0:
                n = sl['remaining']; sl['remaining'] = 0
                market.save(self.fed, m)
                log('store tutorial: %d free Camaro LT blueprints' % n)
                kids = self.give([{'kind': gachadb.BLUEPRINTS, 'id': market.TUTORIAL_CAR, 'amount': n}])
                return reactions.forest((tut, []), (market.slot_amount_reaction(market.TUTORIAL_SLOT, n, 0),
                                                    [(k, []) for k in kids]),
                                        *[(x, []) for x in self.daily_progress(self.TASK_LEGEND_STORE)])
        if index in (self.TUTORIAL_FIRST_FREE_PACK, self.TUTORIAL_FIRST_PREMIUM_PACK) and new == profile.TUTORIAL_DONE:
            # "get 1 for free" of the shop tutorials: the client sends no purchase, only this tutorial step, and
            # expects the opened pack in the answer (confirmed by the user for both packs)
            pack = gachadb.pack_for(gachadb.TYPE_RETENTION if index == self.TUTORIAL_FIRST_FREE_PACK else gachadb.TYPE_PREMIUM,
                                    profile.get_garage_level(self.state))
            if pack and pack['pools'] and pack['pools'][0]:
                log('tutorial %d: free pack %d' % (index, pack['id']))
                kids = [(x, []) for x in self.give([gachadb.roll(pack['pools'][0])])]
                timer = []
                if index == self.TUTORIAL_FIRST_FREE_PACK:
                    now = int(time.time()); ready = profile.get_next_free_box(self.state)
                    nxt = now + 60 * pack.get('minutes', 240)
                    profile.set_next_free_box(self.state, nxt)
                    timer = [(reactions.gacha_next_free_box(ready, nxt), [])]
                return reactions.forest((tut, []), (reactions.gacha_boxes_opened(pack['id'], 1), kids), *timer,
                                        *[(x, []) for x in self.daily_progress(self.TASK_PACKS)])
        return reactions.updates(tut)

    def act_ChangeGameplayTutorialState(self, r):
        index = r.u32(); new = r.u32()
        old = profile.get_tutorial(self.state, index, gameplay=True)
        if old is None or old == new:
            return None
        profile.set_tutorial(self.state, index, new, gameplay=True)
        # without the reaction the client keeps "not done" and later offers the driving tutorial again
        return reactions.updates(reactions.gameplay_tutorial(index, old, new))

    def act_MiscellaneousSetUserOnlinePrivacyPolicy(self, r):
        accepted = bool(r.u8())
        old = profile.get_gdpr(self.state)
        if old == accepted:
            return None
        profile.set_gdpr(self.state, accepted)
        return reactions.updates(reactions.gdpr_compliance(old, accepted, int(time.time())))

    TLE_SINGLE_EVENT_ID = '53cb96c8-cbd1-11e7-8e37-0242ac140005-cclass-perfectnitro-r73'
    TLE_MULTI_EVENT_ID = '53cb96c8-cbd1-11e7-8e37-0242ac140005-cclass-full-objective-suite-r82'
    TLE_TASK_EVENT_ID = TLE_MULTI_EVENT_ID
    TLE_TASK_EVENT_IDS = frozenset((TLE_SINGLE_EVENT_ID, TLE_MULTI_EVENT_ID))
    TLE_TASK_ORDER_BY_EVENT = {
        TLE_SINGLE_EVENT_ID: ('perfect_nitro',),
        TLE_MULTI_EVENT_ID: ('perfect_run', 'perfect_nitro', 'barrel_roll', 'flat_spin', 'shockwave', 'knockdown'),
    }
    TLE_TASK_DEFS_BY_EVENT = {
        TLE_SINGLE_EVENT_ID: {'perfect_nitro': ('Perfect Nitro', 6)},
        TLE_MULTI_EVENT_ID: {
            'perfect_run': ('Perfect Runs', 5),
            'perfect_nitro': ('Perfect Nitro', 6),
            'barrel_roll': ('Barrel Roll', 12),
            'flat_spin': ('Flat Spin', 8),
            'shockwave': ('Shockwave', 7),
            'knockdown': ('Knockdown', 16),
        },
    }
    TLE_TASK_ORDER = TLE_TASK_ORDER_BY_EVENT[TLE_MULTI_EVENT_ID]

    def _tle_task_claim_map(self, event_id):
        """Load only claims for this exact event revision.

        R61 deliberately does not migrate claims from r1/r2: the new event ID is
        a clean reset so each of the six objective rows can pay once in this run.
        """
        fed_id = str(getattr(self, 'fed', '') or '')
        db = store.load('tle_task_claims_r74.json', {})
        if not isinstance(db, dict):
            db = {}
        if not fed_id:
            return {}
        user = db.setdefault(fed_id, {})
        if not isinstance(user, dict):
            user = {}
            db[fed_id] = user
        current = user.get(str(event_id))
        if not isinstance(current, dict):
            current = {}
            user[str(event_id)] = current
        return current

    def _tle_task_counts(self, event_id):
        claims = self._tle_task_claim_map(event_id)
        return [1 if key in claims else 0 for key in self.TLE_TASK_ORDER_BY_EVENT.get(str(event_id), ())]

    def _tle_completed_row_indices(self, event_id):
        """Return completed Solo Reward row keys in the event's serialized row order."""
        claims = self._tle_task_claim_map(event_id)
        return [row_index for row_index, key in enumerate(
            self.TLE_TASK_ORDER_BY_EVENT.get(str(event_id), ())) if key in claims]

    def _tle_event_row_reaction(self, event_id):
        """Full durable claim state for refresh/login-style state restoration only."""
        if str(event_id) == self.TLE_MULTI_EVENT_ID:
            return reactions.tle_event_row_indices(
                event_id, self._tle_completed_row_indices(event_id))
        # Preserve R73's previously working single-task payload and every other event path.
        return reactions.tle_event_row(event_id, self._tle_task_counts(event_id))

    def _tle_finish_row_reaction(self, event_id, newly_paid_row_indices):
        """Return only row IDs paid in this FinishRace; never replay historical claims."""
        if str(event_id) == self.TLE_MULTI_EVENT_ID:
            row_ids = [int(i) for i in (newly_paid_row_indices or ())]
            return reactions.tle_event_row_indices(event_id, row_ids) if row_ids else None
        return self._tle_event_row_reaction(event_id)

    def _tle_migrate_legacy_board(self, event_id):
        """R63 starts a clean leaderboard for the new event revision."""
        return

    def _tle_rank_snapshot(self, event_id):
        """Return event, ordered board, player rank, population, percentile and tier."""
        now = int(time.time())
        event = next((e for e in calendar_push.load_tle_events(now) if str(e.get('id')) == event_id), None)
        if not event:
            return None, [], None, 0, None, None
        self._tle_migrate_legacy_board(event_id)
        board = 'Leaderboard_' + event_id
        db = store.load('leaderboards.json', {})
        rows = db.get(board, {}) if isinstance(db, dict) else {}
        ordered = sorted(((str(k), v) for k, v in (rows or {}).items() if isinstance(v, dict)),
                         key=lambda kv: float(kv[1].get('score', float('inf'))))
        credential = 'fed_id:' + str(getattr(self, 'fed', '') or '')
        rank = next((i + 1 for i, (key, _v) in enumerate(ordered) if key == credential), None)
        population = max(len(ordered), 1000)
        percentile = 100.0 * rank / population if rank else None
        tier = (0 if percentile <= 5.0 else (1 if percentile <= 25.0 else (2 if percentile <= 50.0 else None))) if percentile is not None else None
        return event, ordered, rank, population, percentile, tier

    def act_TLEventRefreshClaimState(self, r):
        event_id = r.string()
        try:
            event, ordered, rank, population, percentile, tier = self._tle_rank_snapshot(event_id)
            if not event:
                return reactions.EMPTY
            mine = next((v for k, v in ordered if k == 'fed_id:' + str(getattr(self, 'fed', '') or '')), None)
            end = int(event.get('end', 0))
            now = int(time.time())
            claims = store.load('tle_rank_claims_test20.json', {})
            old_claim = (claims.get('fed_id:' + str(getattr(self, 'fed', '') or ''), {}) or {}).get(event_id) if isinstance(claims, dict) else None
            if now < end:
                state = 0
            elif old_claim:
                state = 2
            else:
                state = 1 if tier is not None else 2
            # Do not create an empty per-event row before the first finish. K2 is insert-only;
            # seed it only when we have durable completed task state or a recorded result.
            nodes = []
            task_counts = self._tle_task_counts(event_id)
            has_task_state = any(task_counts)
            if has_task_state or mine:
                nodes.append(self._tle_event_row_reaction(event_id))
                nodes.append(reactions.tle_event_state(event_id, state, tier if tier is not None else 255))
            if mine and rank:
                car = int(mine.get('car') or 11)
                best_us = int(float(mine.get('score', 0)) * 1000)
                car_rank = int((cardb.load().get(car) or {}).get('rank') or 0)
                stamp = int(mine.get('updated') or now)
                nodes.append(reactions.tle_leaderboard_result(event_id, rank, population, stamp))
                nodes.append(reactions.tle_best_race(event_id, best_us, car, car_rank, False, stamp))
            log('[TLE_RANK:R61] refresh event=%s rank=%s population=%d tier=%s state=%d tasks=%r result_nodes=%d' % (
                event_id, rank, population, tier, state, task_counts, len(nodes)))
            return reactions.updates(*nodes) if nodes else reactions.EMPTY
        except Exception as exc:
            log('[TLE_RANK:R61] refresh failed: %r' % (exc,))
            return reactions.EMPTY

    def act_TLEventClaimRankRewards(self, r):
        """Finalize and pay the rank bundle once, only after the calendar event end time."""
        try:
            event_id = r.string()
            event, ordered, rank, population, percentile, tier = self._tle_rank_snapshot(event_id)
            if not event:
                log('[TLE_RANK:TEST21] claim rejected unknown/expired event=%r' % event_id)
                return reactions.EMPTY
            now = int(time.time())
            end = int(event.get('end', 0))
            if now < end:
                log('[TLE_RANK:TEST21] claim rejected before event end event=%s remaining=%d' % (event_id, end - now))
                return reactions.updates(self._tle_event_row_reaction(event_id), reactions.tle_event_state(event_id, 0, tier if tier is not None else 255))
            if not rank or tier is None:
                log('[TLE_RANK:TEST21] no final reward tier event=%s rank=%s population=%d percentile=%s' %
                    (event_id, rank, population, '%.4f' % percentile if percentile is not None else '-'))
                return reactions.updates(self._tle_event_row_reaction(event_id), reactions.tle_event_state(event_id, 2, 255))

            # Reuse TEST20 claim ledger. A player who already received an interim TEST20
            # payout gets only a positive difference if their final tier improves; no double pay.
            claims = store.load('tle_rank_claims_test20.json', {})
            if not isinstance(claims, dict): claims = {}
            user_claims = claims.setdefault('fed_id:' + str(getattr(self, 'fed', '') or ''), {})
            # R61 rank claims are also isolated to this fresh event revision.
            old_claim = user_claims.get(event_id)
            tier_data = ((10, 150, 100000), (5, 100, 50000), (3, 50, 25000))[tier]
            old_tier = int(old_claim.get('tier', 3)) if isinstance(old_claim, dict) else 3
            old_bp = int(old_claim.get('blueprints', 0)) if isinstance(old_claim, dict) else 0
            old_tokens = int(old_claim.get('tokens', 0)) if isinstance(old_claim, dict) else 0
            old_credits = int(old_claim.get('credits', 0)) if isinstance(old_claim, dict) else 0
            if isinstance(old_claim, dict) and tier >= old_tier:
                log('[TLE_RANK:TEST21] final claim already satisfied event=%s previous_tier=%d final_tier=%d' % (event_id, old_tier, tier))
                return reactions.updates(reactions.tle_event_state(event_id, 2, tier))

            bp_amount = max(0, tier_data[0] - old_bp)
            token_amount = max(0, tier_data[1] - old_tokens)
            credit_amount = max(0, tier_data[2] - old_credits)
            nodes = []
            if bp_amount:
                nodes.extend(self.give([{'kind': gachadb.BLUEPRINTS, 'id': 11, 'amount': bp_amount}]))
            if token_amount:
                before = profile.get_balance(self.state, CURRENCY_TOKENS)
                profile.set_balance(self.state, CURRENCY_TOKENS, before + token_amount)
                nodes.append(reactions.wallet_balance(CURRENCY_TOKENS, before, before + token_amount))
            if credit_amount:
                before = profile.get_balance(self.state, CURRENCY_CREDITS)
                profile.set_balance(self.state, CURRENCY_CREDITS, before + credit_amount)
                nodes.append(reactions.wallet_balance(CURRENCY_CREDITS, before, before + credit_amount))
            user_claims[event_id] = {'at': now, 'tier': tier, 'rank': rank, 'population': population,
                'percentile': percentile, 'blueprints': tier_data[0], 'tokens': tier_data[1], 'credits': tier_data[2]}
            store.save('tle_rank_claims_test20.json', claims)
            log('[TLE_RANK:TEST21] final reward paid event=%s rank=%d population=%d percentile=%.4f tier=%d delta_bp=%d delta_tokens=%d delta_credits=%d' %
                (event_id, rank, population, percentile, tier, bp_amount, token_amount, credit_amount))
            nodes.extend([self._tle_event_row_reaction(event_id), reactions.tle_event_state(event_id, 2, tier)])
            return reactions.updates(*nodes)
        except Exception as exc:
            log('[TLE_RANK:TEST21] final claim failed: %r' % (exc,))
            return reactions.EMPTY

    def act_TLEventAutoclaimRewards(self, r):
        # The auto-claim action uses the same event-id prefix in known client traces.
        return self.act_TLEventClaimRankRewards(r)

    TLE_ACTIVE_CONTEXT_FILE = 'tle_active_races_r74.json'
    TLE_FINISH_REPLAY_FILE = 'tle_finish_replay_r74.json'
    TLE_CONTEXT_MAX_AGE_SECONDS = 4 * 60 * 60

    def _tle_fed_key(self):
        return 'fed_id:' + str(getattr(self, 'fed', '') or '')

    def _tle_load_active_context(self):
        db = store.load(self.TLE_ACTIVE_CONTEXT_FILE, {})
        return db if isinstance(db, dict) else {}

    def _tle_restore_active_context(self):
        """Restore the active event race if the client reconnected on a new TCP session."""
        fed_key = self._tle_fed_key()
        if fed_key == 'fed_id:':
            return None
        db = self._tle_load_active_context()
        ctx = db.get(fed_key)
        if not isinstance(ctx, dict):
            return None
        now = int(time.time())
        started = int(ctx.get('started_at') or 0)
        if started <= 0 or now - started > self.TLE_CONTEXT_MAX_AGE_SECONDS:
            db.pop(fed_key, None)
            store.save(self.TLE_ACTIVE_CONTEXT_FILE, db)
            log('[TLE_CONTEXT] stale context discarded fed=%s age=%d' % (fed_key, now - started))
            return None
        event_id = str(ctx.get('event_id') or '')
        valid_ids = {str(x.get('id', '')) for x in calendar_push.load_tle_events(now)}
        if event_id not in valid_ids:
            log('[TLE_CONTEXT] stored event is no longer valid fed=%s event=%s' % (fed_key, event_id))
            return None
        self.tle_tile = event_id
        self.tle_car = int(ctx.get('car_id') or 0)
        self.tle_mode = int(ctx.get('mode') or 0)
        self.tle_start_flag = int(ctx.get('flag') or 0)
        self.tle_raw = event_id
        self.tle_race_nonce = str(ctx.get('nonce') or '')
        log('[TLE_CONTEXT] restored across TCP reconnect fed=%s event=%s car=%d nonce=%s' % (
            fed_key, event_id, self.tle_car, self.tle_race_nonce[:8]))
        return ctx

    def _tle_clear_active_context(self, nonce=None):
        fed_key = self._tle_fed_key()
        if fed_key == 'fed_id:':
            return
        db = self._tle_load_active_context()
        ctx = db.get(fed_key)
        if isinstance(ctx, dict) and (nonce is None or str(ctx.get('nonce') or '') == str(nonce)):
            db.pop(fed_key, None)
            store.save(self.TLE_ACTIVE_CONTEXT_FILE, db)

    def _tle_replay_if_duplicate_finish(self, request_digest):
        """Replay the prior ActionResult payload if the client retries after a lost reply."""
        import base64
        fed_key = self._tle_fed_key()
        if fed_key == 'fed_id:':
            return None
        db = store.load(self.TLE_FINISH_REPLAY_FILE, {})
        rec = db.get(fed_key) if isinstance(db, dict) else None
        if not isinstance(rec, dict) or rec.get('request_digest') != request_digest:
            return None
        age = int(time.time()) - int(rec.get('at') or 0)
        if age < 0 or age > 10 * 60:
            return None
        try:
            payload = base64.b64decode(rec.get('payload_b64') or '', validate=True)
            if not payload:
                return None
        except Exception:
            return None
        log('[TLE_FINISH_REPLAY] exact duplicate result replayed fed=%s event=%s age=%d bytes=%d' % (
            fed_key, rec.get('event_id'), age, len(payload)))
        return payload

    def act_TLEventStartRace(self, r):
        """Daily Event start; persist race context because each controller TCP reconnect
        creates a new Session instance. No career, LP, Showroom or garage data is changed."""
        event_id = r.string()
        flag = r.u8()
        car_id = r.u32()
        mode = r.u32()
        valid_ids = {str(x.get('id', '')) for x in calendar_push.load_tle_events()}
        if event_id not in valid_ids:
            log('[TLE_START] rejected unknown event=%r car=%d mode=%d' % (event_id, car_id, mode))
            return reactions.EMPTY
        nonce = uuid.uuid4().hex
        self.tle_tile = event_id
        self.tle_car = car_id
        self.tle_mode = mode
        self.tle_start_flag = flag
        self.tle_raw = event_id
        self.tle_race_nonce = nonce
        fed_key = self._tle_fed_key()
        if fed_key != 'fed_id:':
            db = self._tle_load_active_context()
            db[fed_key] = {'event_id': event_id, 'car_id': int(car_id), 'flag': int(flag),
                           'mode': int(mode), 'started_at': int(time.time()), 'nonce': nonce}
            store.save(self.TLE_ACTIVE_CONTEXT_FILE, db)
            replay = store.load(self.TLE_FINISH_REPLAY_FILE, {})
            if isinstance(replay, dict) and fed_key in replay:
                replay.pop(fed_key, None)
                store.save(self.TLE_FINISH_REPLAY_FILE, replay)
        log('[TLE_START:R74] accepted event=%s car=%d flag=%d mode=%d nonce=%s context_persisted=%r; returned System25/Kind0 lock only; no K2 preseed' % (
            event_id, car_id, flag, mode, nonce[:8], fed_key != 'fed_id:'))
        # StartRace must return a valid non-empty ActionResult. Returning EMPTY in R60
        # was followed by an immediate client disconnect/crash on the next attempt.
        # This idempotent System25/kind0 false->false update does not create the event row.
        return reactions.updates(reactions.tle_locked(False, False))

    # TEST12: ported minimal finish handler, based on the measured desktop TLEventFinishRace payload.
    def act_TLEventFinishRace(self, r):
        import time as _tle_time
        request_digest = hashlib.sha256(bytes(r.d)).hexdigest()
        tile = getattr(self, 'tle_tile', None)
        if not tile:
            self._tle_restore_active_context()
            tile = getattr(self, 'tle_tile', None)
            if not tile:
                replay = self._tle_replay_if_duplicate_finish(request_digest)
                if replay is not None:
                    return replay
                log('[TLE_FINISH] missing race context after reconnect fed=%s request_bytes=%d digest=%s' % (
                    self._tle_fed_key(), len(r.d), request_digest[:16]))
                return reactions.EMPTY
        race_nonce = str(getattr(self, 'tle_race_nonce', '') or '')
        if not race_nonce:
            race_nonce = 'legacy-' + uuid.uuid4().hex
            self.tle_race_nonce = race_nonce
        log('[TLE_FINISH] handling event=%s car=%d nonce=%s request_bytes=%d' % (
            tile, int(getattr(self, 'tle_car', 0) or 0), race_nonce[:8], len(r.d)))

        try:
            r.u32()  # reserved field
            place = r.u8()
            count = r.u32()
            if count > 64:
                raise ValueError('race counter count out of range: %d' % count)
            counters = [r.u32() for _ in range(count)]
            times = []
            if r.p + 4 <= len(r.d):
                time_count = r.u32()
                if time_count > 16:
                    raise ValueError('race time count out of range: %d' % time_count)
                times = [r.u32() for _ in range(time_count)]
        except (IndexError, struct.error, ValueError) as exc:
            log('[TLE_FINISH] malformed race stats event=%s error=%r' % (tile, exc))
            return reactions.EMPTY

        # ANGIE playback starts with version byte 1/2 followed by the fixed magic. The
        # desktop trace locates it after the mode-specific block rather than assuming an offset.
        angie_magic = bytes.fromhex('afea616e676965')
        playback = None
        magic_at = r.d.find(angie_magic, r.p)
        if magic_at >= 5:
            try:
                payload_len = struct.unpack_from('<I', r.d, magic_at - 5)[0]
                version = r.d[magic_at - 1]
                end = magic_at - 1 + payload_len
                if version in (1, 2) and payload_len >= 8 and end <= len(r.d):
                    playback = bytes(r.d[magic_at - 1:end])
            except struct.error:
                playback = None

        car_id = int(getattr(self, 'tle_car', 0) or 0)
        credential = 'fed_id:' + str(getattr(self, 'fed', '') or '')
        elapsed_us = int(times[0]) if times else 0
        elapsed_ms = elapsed_us / 1000.0 if elapsed_us > 0 else 0.0
        board = 'Leaderboard_' + str(tile)
        now = int(_tle_time.time())

        # These persistence operations are isolated and best-effort; a leaderboard or ghost
        # write error must not suppress the authoritative race-credit payout.
        if playback and playback[:8] in (bytes.fromhex('01afea616e676965'), bytes.fromhex('02afea616e676965')):
            try:
                store.write_bytes('storage/playback-tle-ghost-%s' % tile, playback)
                log('[TLE_FINISH] stored player playback event=%s bytes=%d' % (tile, len(playback)))
            except Exception as exc:
                log('[TLE_FINISH] playback save failed event=%s error=%r' % (tile, exc))

        if elapsed_ms > 0 and credential != 'fed_id:':
            try:
                self._tle_migrate_legacy_board(tile)
                db = store.load('leaderboards.json', {})
                if not isinstance(db, dict):
                    db = {}
                rows = db.setdefault(board, {})
                if not isinstance(rows, dict):
                    rows = {}
                    db[board] = rows
                old_row = rows.get(credential)
                if not isinstance(old_row, dict) or elapsed_ms < float(old_row.get('score', float('inf'))):
                    try:
                        display_name = profile.get_name(self.state) or 'Player'
                    except Exception:
                        display_name = 'Player'
                    rows[credential] = {
                        'score': float(elapsed_ms), 'display_name': str(display_name),
                        'updated': now, 'car': car_id, 'overclock': False
                    }
                    store.save('leaderboards.json', db)
                    log('[TLE_FINISH] leaderboard updated board=%s time_ms=%.3f car=%d' %
                        (board, elapsed_ms, car_id))
                else:
                    log('[TLE_FINISH] leaderboard kept previous best board=%s previous_ms=%s run_ms=%.3f' %
                        (board, old_row.get('score'), elapsed_ms))
            except Exception as exc:
                log('[TLE_FINISH] leaderboard save failed event=%s error=%r' % (tile, exc))

        credits_by_place = (500, 400, 300, 250)
        credits = credits_by_place[place - 1] if 1 <= place <= len(credits_by_place) else credits_by_place[-1]
        old_balance = profile.get_balance(self.state, career.CREDITS)
        new_balance = old_balance + credits
        profile.set_balance(self.state, career.CREDITS, new_balance)
        spins = counters[8] if len(counters) > 8 else -1
        task_reward_nodes = []
        completed_tasks = []
        newly_paid_row_indices = []
        completed_row_indices = []
        fed_id = str(getattr(self, 'fed', '') or '')
        task_counts = []
        task_defs = self.TLE_TASK_DEFS_BY_EVENT.get(str(tile))
        task_order = self.TLE_TASK_ORDER_BY_EVENT.get(str(tile), ())
        if task_defs is not None:
            if place >= 1 and car_id == 11 and fed_id:
                claims = store.load('tle_task_claims_r74.json', {})
                if not isinstance(claims, dict): claims = {}
                user_claims = claims.setdefault(fed_id, {})
                if not isinstance(user_claims, dict):
                    user_claims = {}; claims[fed_id] = user_claims
                event_claims = user_claims.setdefault(str(tile), {})
                if not isinstance(event_claims, dict):
                    event_claims = {}; user_claims[str(tile)] = event_claims
                for row_index, (task_key, (task_name, counter_idx)) in enumerate(task_defs.items()):
                    observed = counters[counter_idx] if len(counters) > counter_idx else 0
                    if observed >= 1:
                        completed_row_indices.append(row_index)
                    if observed >= 1 and task_key not in event_claims:
                        completed_tasks.append(task_key)
                        newly_paid_row_indices.append(row_index)
                        event_claims[task_key] = {
                            'at': now, 'progress': observed, 'required': 1,
                            'car': 11, 'blueprints': 5,
                        }
                    log('[TLE_TASK:R82] event=%s row=%d task=%s counter[%d]=%d/1 claimed=%r newly_paid=%r' % (
                        tile, row_index, task_name, counter_idx, observed,
                        task_key in event_claims, task_key in completed_tasks))
                if completed_tasks:
                    reward_groups = []
                    reward_node_groups = []
                    for task_key in completed_tasks:
                        before_nodes = len(task_reward_nodes)
                        old_bp, new_bp, old_tier, new_tier, created = profile.give_blueprints(self.state, 11, 5)
                        task_reward_nodes.append(reactions.car_blueprints(11, old_bp, new_bp, old_tier, new_tier))
                        if created:
                            task_reward_nodes.append(reactions.car_tiers(11, 0, 1, new_bp))
                        task_reward_nodes += profile.ready_reactions(self.state, 11, old_tier, new_tier)
                        reward_slice = task_reward_nodes[before_nodes:]
                        reward_node_groups.append((task_key, list(reward_slice)))
                        reward_groups.append((task_key, ['%d:%d' % (x[0], x[1]) for x in reward_slice]))
                    if str(tile) == self.TLE_MULTI_EVENT_ID:
                        # The card carousel renders the event's six Solo Reward rows
                        # in reverse visual order: Knockdown, Shockwave, Flat Spin, Barrel Roll, Perfect Nitro, Perfect Runs.
                        # The server task/data order remains Perfect Runs, Perfect Nitro, Barrel Roll, Flat Spin, Shockwave, Knockdown. Reverse WHOLE reward groups (not individual nodes)
                        # so all per-objective reaction groups align with visible cards.
                        reward_node_groups_ui = list(reversed(reward_node_groups))
                        task_reward_nodes = [node for _key, group in reward_node_groups_ui for node in group]
                        log('[TLE_ROOT_ORDER:R82] data_order=%r ui_order=%r reward_order=%r reversed_groups=True' % (
                            [key for key, _group in reward_node_groups],
                            ['knockdown', 'shockwave', 'flat_spin', 'barrel_roll', 'perfect_nitro', 'perfect_run'],
                            [key for key, _group in reward_node_groups_ui]))
                    log('[TLE_ANIM:R82] objective_roots=%r' % (reward_groups,))
                    log('[TLE_TASK:R82] paid split rewards tasks=%r total_blueprints=%d car=11' % (
                        completed_tasks, 5 * len(completed_tasks)))
                task_counts = [1 if key in event_claims else 0 for key in task_order]
                store.save('tle_task_claims_r74.json', claims)
                log('[TLE_INDICES:R82] event=%s completed_rows=%r newly_paid_rows=%r task_order=%r' % (
                    tile, completed_row_indices, newly_paid_row_indices, list(task_order)))
                log('[TLE_TASK:R82] obtainedRewardCounts=%r event=%s fed=%s' % (task_counts, tile, fed_id))
            else:
                log('[TLE_TASK:R82] no payment event=%s car=%d place=%d fed=%r' % (
                    tile, car_id, place, bool(fed_id)))
                task_counts = self._tle_task_counts(tile)

        # TEST21: compute provisional rank for the event page only. Rank rewards are NOT paid here.
        # The game may send several TLEventFinishRace actions during the event; a current top-5
        # position is not a final placement. Payout is deferred to TLEventClaimRankRewards after end.
        rank_index = None
        rank = None
        entry_count = None
        best_us = elapsed_us if elapsed_us > 0 else None
        best_car = car_id
        mine = None
        try:
            if str(tile) in self.TLE_TASK_EVENT_IDS and elapsed_ms > 0 and credential != 'fed_id:':
                board_db = store.load('leaderboards.json', {})
                board_rows = board_db.get(board, {}) if isinstance(board_db, dict) else {}
                ordered = sorted(((str(k), v) for k, v in board_rows.items() if isinstance(v, dict)),
                                 key=lambda kv: float(kv[1].get('score', float('inf'))))
                rank = next((i + 1 for i, (cred, _) in enumerate(ordered) if cred == credential), None)
                entry_count = max(len(ordered), 1000)
                mine = next((v for k, v in ordered if k == credential), None)
                if mine:
                    best_us = int(float(mine.get('score', elapsed_ms)) * 1000)
                    best_car = int(mine.get('car', car_id) or car_id)
                if rank:
                    percentile = 100.0 * rank / entry_count
                    if percentile <= 5.0: rank_index = 0
                    elif percentile <= 25.0: rank_index = 1
                    elif percentile <= 50.0: rank_index = 2
                    log('[TLE_RANK:TEST21] provisional only event=%s rank=%d population=%d percentile=%.4f tier=%r; no payout before event end' %
                        (tile, rank, entry_count, percentile, rank_index))
        except Exception as exc:
            log('[TLE_RANK:TEST21] provisional calculation failed event=%s error=%r' % (tile, exc))

        # K2 creates a fresh client row with the current obtainedRewardCounts. K4 sets rank-claim state;
        # K3 restores the leaderboard position and K10 restores the named-event best-race result.
        rank_nodes = []
        result_nodes = []
        if str(tile) in self.TLE_TASK_EVENT_IDS:
            try:
                counts_for_client = self._tle_task_counts(tile)
                if fed_id and place >= 1 and car_id == 11:
                    # Include newly completed counts computed above, even if task claim migration
                    # was not needed. The row is absent because this revision has a new event ID.
                    counts_for_client = task_counts
                persisted_row_ids = (self._tle_completed_row_indices(tile)
                                     if str(tile) == self.TLE_MULTI_EVENT_ID else None)
                row_ids_for_client = (list(newly_paid_row_indices)
                                      if str(tile) == self.TLE_MULTI_EVENT_ID else None)
                result_nodes = []
                finish_k2 = self._tle_finish_row_reaction(tile, newly_paid_row_indices)
                if finish_k2 is not None:
                    result_nodes.append(finish_k2)
                result_nodes.append(reactions.tle_event_state(
                    tile, 0, rank_index if rank_index is not None else 255))
                if rank and best_us:
                    car_rank = int((cardb.load().get(best_car) or {}).get('rank') or 0)
                    stamp = int((mine or {}).get('updated') or now)
                    result_nodes.extend([
                        reactions.tle_leaderboard_result(tile, rank, entry_count, stamp),
                        reactions.tle_best_race(tile, best_us, best_car, car_rank, False, stamp),
                    ])
                log('[TLE_RESULT:R82] event=%s position=%s population=%s best_us=%s car=%s rank_tier=%r claim_bitmap=%r finish_row_ids=%r persisted_row_ids=%r nodes=%d K2_current_finish_delta_only=True' % (
                    tile, rank, entry_count, best_us, best_car, rank_index, counts_for_client,
                    row_ids_for_client, persisted_row_ids, len(result_nodes)))
            except Exception as exc:
                log('[TLE_RESULT:R64] event state update failed: %r' % (exc,))

        log('[TLE_FINISH:R82] accepted event=%s place=%d spins=%d time_us=%s ghost=%s reward_credits=%d balance=%d->%d' %
            (tile, place, spins, elapsed_us or '-', len(playback) if playback else 0,
             credits, old_balance, new_balance))

        wallet = reactions.wallet_balance(career.CREDITS, old_balance, new_balance)
        if str(tile) in self.TLE_TASK_EVENT_IDS and result_nodes:
            # R64 regression fix: the post-race reward strip reads m_rootReactions,
            # not every descendant of a generic event-row node. K2/K4/K3/K10 remain
            # independent status roots; each newly paid task reward must also be a
            # root so the client can render and animate it as its own reward card.
            # This restores the flat root topology used by the earlier working TLE
            # finish response. Reward amounts, task claims, counters and Showroom are
            # unchanged.
            response_roots = [wallet, *result_nodes, *rank_nodes, *task_reward_nodes]
            response = reactions.updates(*response_roots) + bytes(2)
            log('[TLE_ROOTS:R82] event=%s roots=%d status_roots=%d rank_roots=%d task_reward_roots=%d; flat roots; reverse reward groups for visible card order; K2 newly-paid row IDs only at FinishRace' % (
                tile, len(response_roots), len(result_nodes), len(rank_nodes), len(task_reward_nodes)))
        else:
            response = reactions.updates(wallet, *task_reward_nodes, *rank_nodes, *result_nodes) + bytes(2)

        # Flush the authoritative profile before caching the response. An identical retry after
        # a dropped TCP reply receives the same ActionResult payload, without duplicate rewards.
        try:
            if getattr(self, 'save_path', None) and self.state is not None:
                if not self.save():
                    log('[TLE_CONTEXT] profile flush returned false before finish acknowledgement')
        except Exception as exc:
            log('[TLE_CONTEXT] profile flush failed before finish acknowledgement: %r' % (exc,))
        fed_key = self._tle_fed_key()
        if fed_key != 'fed_id:':
            try:
                import base64
                replay = store.load(self.TLE_FINISH_REPLAY_FILE, {})
                if not isinstance(replay, dict): replay = {}
                replay[fed_key] = {'event_id': str(tile), 'nonce': race_nonce, 'at': int(time.time()),
                                   'request_digest': request_digest,
                                   'payload_b64': base64.b64encode(response).decode('ascii')}
                store.save(self.TLE_FINISH_REPLAY_FILE, replay)
                self._tle_clear_active_context(race_nonce)
                log('[TLE_FINISH] replay receipt saved event=%s nonce=%s digest=%s' % (
                    tile, race_nonce[:8], request_digest[:16]))
            except Exception as exc:
                log('[TLE_CONTEXT] could not persist finish receipt; result returned normally: %r' % (exc,))

        self.tle_tile = None
        self.tle_car = 0
        self.tle_mode = 0
        self.tle_race_nonce = None
        return response

    def act_CareerStartRace(self, r):
        self.race_event = r.u32(); self.race_car = r.u32()
        try:
            track_pass_xp = bool(legendpass_enabled() and season_v14.season_is_active())
        except Exception as exc:
            track_pass_xp = False
            log('[LEGENDPASS:CAREER] start eligibility check failed: %r' % (exc,))
        self._pass_race_event = self.race_event if track_pass_xp else None
        self._pass_race_nonce = uuid.uuid4().hex if track_pass_xp else None
        self._pass_race_tracking = track_pass_xp
        log('career race start: event %d car %d pass_xp_tracking=%r ui_available=%r' % (
            self.race_event, self.race_car, track_pass_xp, getattr(self, '_legendpass_available', False)))
        return None

    @staticmethod
    def chase_failed(r):
        """raceStats.gameModeSpecificStats after the time stats: optional (u8 flag) variant (u8 index); index 2 =
        the police-chase ("escape") result {hasEscaped ...}: 5 bytes, all zero when the player was caught (seen in
        a failed escape: 01 02 00 00 00 00 00).  Normal races send index 1, time attack index 0."""
        d = r.d[r.p:]
        if len(d) < 7 or d[0] != 1 or d[1] != 2:
            return False
        payload = d[2:7]
        log('chase result payload', payload.hex())
        return not (payload[0] == 1 or payload[4] == 1)

    def act_CareerFinishRace(self, r):
        """params: u32 ?, u8 finishing position, u32 count + u32 race statistics, ...  (position/statistics layout is
        measured, not confirmed by the client's own names)"""
        log('CareerFinishRace full params:', r.d[r.p:].hex())
        r.u32(); position = r.u8(); n = r.u32()
        stats = [r.u32() for _ in range(min(n, 64))]
        nt = r.u32() if n <= 64 else 0
        times = [r.u32() for _ in range(min(nt, 16))]
        stats = (stats, times)
        failed = self.chase_failed(r)
        event = getattr(self, 'race_event', None)
        if event is None:
            return None
        bm_locked = profile.get_u8(self.state, profile.OFF_BM_LOCKED)
        races = []                               # career races with this car (customization sections open by them)
        car = getattr(self, 'race_car', None)
        if car is not None and profile.find_car(self.state, car) is not None:
            n = profile.get_car_races(self.state, car, 0)
            profile.set_car_races(self.state, car, 0, n + 1)
            races = [reactions.car_races(car, 0, n, min(n + 1, 0xffff))]
        rs = career.finish_race(self.state, event, position, stats, log, getattr(self, 'race_car', None),
                                failed=failed)
        if not rs:
            self._pass_race_nonce = None
            self._pass_race_event = None
            self._pass_race_tracking = False
            return None
        # Clash coins are awarded server-side after a valid career result. A helper failure
        # must never suppress the normal career result or revert profile progression.
        try:
            import clash_rewards
            clash_nodes = clash_rewards.campaign(self.state, event, failed, log)
            if clash_nodes:
                rs = (rs[0], rs[1] + [(node, []) for node in clash_nodes])
        except Exception as exc:
            log('Clash campaign reward skipped; career result preserved: %r' % (exc,))

        sp_nodes = []
        pass_nonce = getattr(self, '_pass_race_nonce', None)
        pass_event = getattr(self, '_pass_race_event', None)
        pass_tracking_active = bool(getattr(self, '_pass_race_tracking', False))
        self._pass_race_nonce = None
        self._pass_race_event = None
        self._pass_race_tracking = False
        # Use the eligibility snapshot from CareerStartRace. Rechecking the season clock
        # at finish could drop a valid race if rotation crossed the boundary mid-race.
        # XP is persisted even while the LP UI is hidden by the career unlock gate.
        if pass_tracking_active and pass_nonce and pass_event == event and not failed:
            try:
                award = legendpass_xp.record_campaign_finish(
                    HERE, self.fed, event, position, stats[1], pass_nonce,
                    failed=failed, multiplier=season_v14.config().get('xp_multiplier', 1.0))
                if award:
                    log('[LEGENDPASS:CAREER_XP] event=%d earned=%d total=%d bracket=%s duration=%.3f source=%s track=%s ui_available=%r' %
                        (event, award['earned_xp'], award['experience'], award.get('bracket_seconds'),
                         award.get('duration_seconds', 0.0), award.get('duration_source'), award.get('track_name'),
                         getattr(self, '_legendpass_available', False)))
                    if getattr(self, '_legendpass_available', False):
                        sp_nodes = season_v14.progress_reactions(
                            award['previous_xp'], award['experience'], season_v14.load_claims(self.fed),
                            premium_owned=self.legendpass_premium_owned())
                    old_t = season_v14.tiers_reached(award['previous_xp'])
                    new_t = season_v14.tiers_reached(award['experience'])
                    if new_t > old_t:
                        log('[LEGENDPASS:CAREER_XP] reached tier=%d' % new_t)
                else:
                    log('[LEGENDPASS:CAREER_XP] no award: duplicate nonce, invalid time/position or failed race; event=%d times=%r' %
                        (event, stats[1]))
            except Exception as exc:
                log('LegendPass XP skipped; normal race result preserved: %r' % (exc,))
        # the legend store opened with this race: its goods come along, else the client shows every slot "sold"
        # until the next session
        store = []
        if bm_locked and not profile.get_u8(self.state, profile.OFF_BM_LOCKED):
            store = self.market_reactions()
            self.market_sent = True
        variant = ''
        try:                                   # research switch, normally absent/empty
            with open(os.path.join(HERE, 'data', 'race_variant.txt')) as f:
                variant = f.read().strip()
        except OSError:
            pass
        result, kids = rs
        is_flag = lambda k: k[0][:2] == bytes([2, 7])
        if variant == 'flagroots':             # flags as separate roots
            return reactions.forest((result, [k for k in kids if not is_flag(k)]), *[k for k in kids if is_flag(k)]) + bytes(2)
        if variant == 'allroots':              # everything flat, every node a root
            flat = []
            def walk(n):
                flat.append(n[0])
                for ch in n[1]:
                    walk(ch)
            walk(rs)
            return reactions.updates(*flat) + bytes(2)
        if variant == 'flagfirst':             # flag root first, then the result
            return reactions.forest(*[k for k in kids if is_flag(k)], (result, [k for k in kids if not is_flag(k)])) + bytes(2)
        ms = missions.race(self.state, 0xff if failed else position, stats) + missions.sync(self.state)
        if variant == 'mskids':                # test: missions below the race result (no end-race missions screen seen)
            result, kids = rs
            rs = (result, kids + [(x, []) for x in ms])
            ms = []
        packs = self.take_packs(rs)
        extra_roots = [(x, []) for x in self.daily_progress(self.TASK_RACE) + ms + store + races]
        if sp_nodes:
            return reactions.forest_hidden(sp_nodes, rs, *packs, *extra_roots) + bytes(2)
        return reactions.forest(rs, *packs, *extra_roots) + bytes(2)

    def pack_node(self, gacha_id, amount):
        """Open career packs using the established legacy blueprint pool, while keeping
        dedicated import-part career packs on their exact GDB reward tables.

        Career blueprint packs 72/73/183/184/267 historically granted 3-6 single
        blueprints selected from the complete 253-car roster. Do not replace that
        behaviour with the much smaller weighted blueprint lists embedded in those
        GDB pack records. Dedicated part packs 269/270/272/273 still use their GDB
        pools so uncommon/rare/epic import parts are preserved.
        """
        pack = gachadb.pack_by_id(gacha_id)
        if not pack:
            log('career pack %d is not in the game DB' % gacha_id)
            return None
        amount = max(1, min(20, int(amount)))
        if gacha_id in CAREER_BLUEPRINT_PACK_IDS:
            roster = sorted(cardb.load())
            if not roster:
                log('career blueprint pack %d: 253-car roster unavailable; using GDB pool' % gacha_id)
                rewards = [rw for _ in range(amount) for rw in gachadb.open_pack(pack)]
                source = 'gdb-fallback'
            else:
                rewards = []
                cards_per_pack = []
                for _ in range(amount):
                    count = random.randint(3, 6)
                    cards_per_pack.append(count)
                    for _card in range(count):
                        car_id = random.choice(roster)
                        rewards.append({'kind': gachadb.BLUEPRINTS, 'id': car_id, 'amount': 1, 'weight': 1})
                source = 'legacy-253-car-pool'
                log('career blueprint pack %d x%d; roster=%d; cards_per_pack=%s' %
                    (gacha_id, amount, len(roster), cards_per_pack))
        else:
            rewards = [rw for _ in range(amount) for rw in gachadb.open_pack(pack)]
            source = 'gdb'
        kind_names = {gachadb.BLUEPRINTS: 'blueprints', gachadb.CURRENCY: 'currency',
                      gachadb.PART: 'import_parts', gachadb.WILDCARD: 'wildcards'}
        kind_counts = {}
        for reward in rewards:
            name = kind_names.get(reward.get('kind'), 'other')
            kind_counts[name] = kind_counts.get(name, 0) + 1
        log('career pack %d (%s) x%d; source=%s; rewards=%s' %
            (gacha_id, pack.get('title', 'unknown'), amount, source, kind_counts))
        return (reactions.gacha_boxes_opened(gacha_id, amount), [(k, []) for k in self.give(rewards)])

    def take_packs(self, tree):
        """remove the ('pack', id, n) placeholders from a reaction tree; -> their opened-box trees (separate roots)"""
        out = []
        def walk(node):
            keep = []
            for ch in node[1]:
                if isinstance(ch[0], tuple):
                    n = self.pack_node(ch[0][1], ch[0][2])
                    if n:
                        out.append(n)
                else:
                    walk(ch); keep.append(ch)
            node[1][:] = keep
        walk(tree)
        return out

    def owned_cars(self):
        return [c for c in profile.car_ids(self.state) if self.state[profile.find_car(self.state, c) + profile.CAR_OWNED]]

    def act_TutorialFinishRace(self, r):
        """end of the driving tutorial: the player gets the blueprints of the starter car (the game then walks
        him through unlocking it - the unlock itself is part of this answer)"""
        log('TutorialFinishRace params:', r.d[r.p:].hex())
        if self.owned_cars():
            return None
        # The game shows the blueprints in a tutorial pack and then plays the unlock by itself, without another
        # request (seen in its log: TUTORIAL_CAR_BOX, then UNLOCK_CAR_POPUP): the car has to be owned by this answer.
        log('tutorial: blueprints of the starter car %d and its unlock' % STARTER_CAR)
        return self.act_BuyCar(Reader(struct.pack('<I', STARTER_CAR)))

    def act_BuyCar(self, r):
        """unlock a car whose blueprints are complete (the client checks the count itself)"""
        car = r.u32()
        # If the player acquires the currently loaned test-drive car, remove the temporary
        # overlay first so the real purchase is processed against its true persisted state.
        pre = []
        loan = getattr(self, 'vault_loan_car', None)
        if loan and int(loan[0]) == car:
            pre.extend(self._vault_revoke_temporary_car())
        v = profile.find_car(self.state, car)
        if not self.owned_cars():
            # the very first car (end of the driving tutorial): its blueprints come with the unlock
            amount = (cardb.load().get(car) or {}).get('unlock') or 5
            have = struct.unpack_from('<I', self.state, v + profile.CAR_TIER_BLUEPRINTS)[0] if v is not None else 0
            if have < amount:
                o, n, to, tn, created = profile.give_blueprints(self.state, car, amount - have)
                pre = [reactions.car_blueprints(car, o, n, to, tn)]
                if created:
                    pre.append(reactions.car_tiers(car, 0, 1, n))
                v = profile.find_car(self.state, car)
        if v is None or self.state[v + profile.CAR_OWNED]:
            log('BuyCar %d: no record or already owned' % car)
            return reactions.updates(*pre) if pre else None
        # Reject the client unlock prompt unless the profile really has enough blueprints or a valid unlock item.
        # Tutorial handling above still grants the starter-car blueprints before this check.
        info = cardb.load().get(car) or {}
        required_bp = int(info.get('unlock') or 0)
        available_bp = profile._u32(self.state, v + profile.CAR_TIER_BLUEPRINTS)
        has_unlock_item = bool(self.state[v + profile.CAR_UNLOCK_ITEM_OWNED])
        if (required_bp <= 0 or available_bp < required_bp) and not has_unlock_item:
            log('BuyCar %d rejected: %d/%d blueprints and no unlock item' %
                (car, available_bp, required_bp))
            return reactions.updates(*pre) if pre else None
        old_tier = struct.unpack_from('<I', self.state, v + profile.CAR_TIER_BLUEPRINTS)[0]
        # A key is the unlock payment. Keep all collected blueprints so they can count
        # toward the first star-up after the car is permanently owned.
        consumed_bp = 0 if has_unlock_item else required_bp
        new_tier = max(0, old_tier - consumed_bp)
        struct.pack_into('<I', self.state, v + profile.CAR_TIER_BLUEPRINTS, new_tier)
        if has_unlock_item:
            self.state[v + profile.CAR_UNLOCK_ITEM_OWNED] = 0
        self.state[v + profile.CAR_OWNED] = 1
        self.state[v + profile.CAR_UNLOCKED_TIERS] = max(1, self.state[v + profile.CAR_UNLOCKED_TIERS])
        self.state[v + profile.CAR_UNLOCKED_LEVELS] = cardb.unlocked_levels(car, self.state[v + profile.CAR_UNLOCKED_TIERS])
        # Customization is always unlocked for a newly acquired car, even in normal mode.
        # The 9999 counters only satisfy the client's customization gate; they do not grant
        # cars, currency, stars, career flags or progression rewards.
        unlock_car_customization(self.state, car)
        add = garage_value_of(car)
        log('BuyCar %d: owned via %s; blueprints %d->%d (consumed=%d); garage value +%d' % (
            car, 'key' if has_unlock_item else 'blueprints', old_tier, new_tier, consumed_bp, add))
        tiers = self.state[v + profile.CAR_UNLOCKED_TIERS]; levels = self.state[v + profile.CAR_UNLOCKED_LEVELS]
        # the tiers reaction opens the upgrade levels of the first star at once (else the client asks for a star
        # up until the next login)
        ready_after_unlock = profile.ready_inventory_reactions(self.state, car)
        return reactions.updates(*pre, reactions.car_owned(car, old_tier, new_tier),
                                 reactions.car_tiers(car, tiers, tiers, new_tier, 0, levels),
                                 *self.add_garage_value(add), *ready_after_unlock)

    CURRENCY_TRADE_COINS = 2

    def car_maxed(self, car):
        v = profile.find_car(self.state, car)
        info = cardb.load().get(car)
        return bool(v is not None and info and self.state[v + profile.CAR_OWNED]
                    and self.state[v + profile.CAR_UNLOCKED_TIERS] >= info['stars'])

    # trade coins as the client shows them in its sell dialog (read off the game by the user, 2026-10-14):
    # import parts uncommon / rare / epic; wildcard blueprints per car class (game DB numbers: 3 D, 2 C, 1 B, 0 A,
    # 4 S) and star 1..; stars without a price show 0 in the client
    PART_TRADE_COINS = {0: 15, 1: 20, 2: 100}
    WILDCARD_TRADE_COINS = {3: [10, 20, 30, 40], 2: [15, 25, 35, 50], 1: [20, 30, 40, 55, 60],
                            0: [30, 40, 50, 65, 70], 4: [35, 45, 60, 70, 80]}

    def act_ConvertWildcardBlueprints(self, r):
        """wildcard blueprints -> blueprints of a car.  params: u32 car, u32 amount.  The wildcards used are those of
        the car's class and of the car's current star (seen in game); the car must be unlocked."""
        car = r.u32(); amount = r.u32()
        info = cardb.load().get(car)
        v = profile.find_car(self.state, car)
        if not info:
            log('ConvertWildcardBlueprints: car %d unknown' % car)
            return None
        if v is None or not self.state[v + profile.CAR_OWNED]:
            log('ConvertWildcardBlueprints: car %d is not unlocked' % car)       # the wiki: only unlocked cars
            return None
        stars = self.state[v + profile.CAR_UNLOCKED_TIERS]
        if stars >= info['stars']:
            log('ConvertWildcardBlueprints: car %d already has all its stars' % car)
            return None
        cls, tier = info['class'], max(1, stars)      # wildcards of the car's current star
        n = profile.get_wildcards(self.state, cls).get(tier, 0)
        have = struct.unpack_from('<I', self.state, v + profile.CAR_TIER_BLUEPRINTS)[0]
        # not more than the next star still needs (the client says so too)
        amount = min(amount, n, max(0, info['bp'][stars] - have))
        if amount < 1:
            log('ConvertWildcardBlueprints: no wildcards of class %d star %d' % (cls, tier))
            return None
        profile.set_wildcards(self.state, cls, tier, n - amount)
        o, m, to, tn, created = profile.give_blueprints(self.state, car, amount)
        rs = [reactions.wildcards(cls, tier, n, n - amount), reactions.car_blueprints(car, o, m, to, tn)]
        if created:
            rs.append(reactions.car_tiers(car, 0, 1, m))
        rs += profile.ready_reactions(self.state, car, to, tn)
        log('converted %d wildcard(s) class %d star %d into blueprints of car %d (%d -> %d)' % (amount, cls, tier, car, o, m))
        return reactions.updates(*rs)

    LEVELUP_PACKS = 5           # premium packs of the new garage level for every level up (the user's info)

    def act_ClaimLevelUpGachaBoxes(self, r):
        """the reward of a garage level up: five premium packs of that level (params logged, not decoded)"""
        log('ClaimLevelUpGachaBoxes params: %s' % r.d[r.p:].hex())
        if profile.get_levelup_claimed(self.state):
            log('level-up reward already claimed')
            return None
        pack = gachadb.pack_for(gachadb.TYPE_PREMIUM, profile.get_garage_level(self.state))
        if not pack or not pack['pools'] or not pack['pools'][0]:
            return None
        profile.set_levelup_claimed(self.state, True)
        rewards = []
        for i in range(self.LEVELUP_PACKS):
            pool = pack['pools'][0]
            if i == self.LEVELUP_PACKS - 1 and len(pack['pools']) > 1 and pack['pools'][1]:
                pool = pack['pools'][1]        # like a bulk buy: the last pack holds the guaranteed card
            reward = dict(gachadb.roll(pool))
            # Garage-level-up free packs: set blueprint quantity to 4-8 only;
            # leave reward selection weights, guaranteed-card slot and currencies untouched.
            if reward.get('kind') == gachadb.BLUEPRINTS:
                reward['amount'] = random.randint(3, 6)
            rewards.append(reward)
        log('level-up reward: %d premium packs %d' % (self.LEVELUP_PACKS, pack['id']))
        kids = [(x, []) for x in self.give(rewards)]
        return reactions.forest((reactions.gacha_boxes_opened(pack['id'], self.LEVELUP_PACKS), kids),
                                (reactions.levelup_reward_claimed(False, True), []),
                                *[(x, []) for x in self.daily_progress(self.TASK_PACKS, self.LEVELUP_PACKS)])

    def act_ProcessPendingSeshatTransactions(self, r):
        """the client sends this every now and then: used to deliver reactions held back from an earlier answer"""
        pending = list(getattr(self, 'pending', []))
        tle_pending = list(getattr(self, 'tle_pending', []))
        if not pending and not tle_pending:
            return None
        # Serialize first, then clear both queues. TLE row creation must be
        # delivered by THIS action only, never by the generic empty-response
        # fallback attached to GetBlockedUsers or another unrelated action.
        payload = reactions.updates(*(pending + tle_pending))
        self.pending = []
        self.tle_pending = []
        if pending:
            log('delivering %d held-back reaction(s)' % len(pending))
        if tle_pending:
            log('[TLE_PRELOAD:R82] delivered %d state-only System25/kind2 row(s) via ProcessPendingSeshatTransactions' %
                len(tle_pending))
        return payload

    NOTIFICATIONS_REWARD_TOKENS = 25        # the client's popup: "turn on push notifications - get 25 tokens"
    OFF_NOTIFICATIONS_CLAIMED = 715          # u8 miscellaneous.claimedEnableSystemNotificationsReward: between the
    # player's gender (709) and optGPDRCompliance (717) the client keeps four one-byte fields in this order:
    # alias (optional, absent), deviceCountry (optional, absent), this flag, channelName (optional, absent)

    def act_ClaimEnableNotificationsReward(self, r):
        """the reward for allowing push notifications (mobile): tokens once; reaction misc 7 {u8 hasClaimed}"""
        p = profile.Layout(self.state).at(self.OFF_NOTIFICATIONS_CLAIMED)
        if self.state[p]:
            log('notifications reward: already claimed')
            return reactions.updates(bytes([reactions.SYS_MISC, 7, 1]))
        self.state[p] = 1
        old = profile.get_balance(self.state, CURRENCY_TOKENS)
        profile.set_balance(self.state, CURRENCY_TOKENS, old + self.NOTIFICATIONS_REWARD_TOKENS)
        log('notifications reward: +%d tokens' % self.NOTIFICATIONS_REWARD_TOKENS)
        return reactions.updates(bytes([reactions.SYS_MISC, 7, 1]),
                                 reactions.wallet_balance(CURRENCY_TOKENS, old, old + self.NOTIFICATIONS_REWARD_TOKENS))

    LEGENDPASS_TOKEN_PRICE = 1500  # Legacy/default price; active season price is resolved by season_v14.
    LEGENDPASS_PRICE_SCALE = 256  # Q8.8-style client quote; multiplied by the active season price.

    def legendpass_activation_reactions(self):
        """Build current-session SeasonPass reactions from the persisted premium entitlement.

        Reaction 22/6 carries the unchanged XP plus optLegendPassType=0 (the Legend Pass
        enum observed in the login state). Reaction 22/10 updates the already-earned Legend
        reward lane only. This mirrors state_block() without changing XP or claim records.
        """
        xp = season_v14.load_xp(self.fed)
        claims = season_v14.load_claims(self.fed)
        states = season_v14.tier_states(xp, claims, premium_owned=True)
        result = [season_v14.r_experience(xp, xp, legend_pass_type=0)]
        for tier, (_free_state, legend_state) in sorted(states.items()):
            result.append(season_v14.r_tier_state(
                tier, season_v14.TRACK_LEGEND, legend_state))
        log('[LEGENDPASS:R14_REFRESH] fed=%s xp=%d earned_tiers=%d premium_reactions=%d' %
            (self.fed, xp, len(states), len(result) - 1))
        return result

    def act_SeasonPassValidateProductPurchase(self, r):
        """Pre-purchase validation request: {season calendar UUID, product id}. It does not grant ownership."""
        try:
            season_id = r.string()
            product_id = r.string()
            extra = r.rest()
        except Exception as exc:
            log('[LEGENDPASS:R14_VALIDATE] malformed request: %r' % (exc,))
            return None
        valid = (getattr(self, '_legendpass_available', False) and
                 season_id == season_v14.EVENT_ID and
                 product_id == season_v14.PRODUCT_LEGEND and not extra)
        owned = self.legendpass_premium_owned() if valid else False
        log('[LEGENDPASS:R14_VALIDATE] season=%r product=%r valid=%r already_owned=%r extra_bytes=%d' %
            (season_id, product_id, valid, owned, len(extra)))
        # R12 showed the 4.7.0d client accepts the empty updates result and then sends action 92.
        # Keep validation side-effect free; only PurchaseOfflineProduct can debit tokens/grant entitlement.
        return reactions.EMPTY if valid else None

    def act_PurchaseOfflineProduct(self, r):
        """Purchase the active Legend Pass at its server-authoritative season price.

        R12 capture: primary product string, followed by a 40-byte request tail. The tail repeats
        the product id and carries a Q8.8-style quote based on the active pass price. The client
        quote is checked for consistency but is never trusted as the debit amount.
        """
        try:
            product_id = r.string()
            tail = r.rest()
        except Exception as exc:
            log('[LEGENDPASS:R14_PURCHASE] malformed request: %r' % (exc,))
            return None

        if product_id != season_v14.PRODUCT_LEGEND:
            log('[LEGENDPASS:R14_PURCHASE] rejected unexpected product=%r' % product_id)
            return None
        pass_price = season_v14.pass_price_tokens()
        if not getattr(self, '_legendpass_available', False):
            log('[LEGENDPASS:R14_PURCHASE] rejected: career gate or season disabled')
            return None
        if self.legendpass_premium_owned():
            log('[LEGENDPASS:R14_PURCHASE] already owned; no additional debit; refreshing current SeasonPass')
            return reactions.updates(*self.legendpass_activation_reactions())
        if not self.save_path:
            log('[LEGENDPASS:R14_PURCHASE] rejected: profile is not persistent')
            return None

        expected_name = product_id.encode('utf-8')
        try:
            if len(tail) != 40:
                raise ValueError('expected 40 tail bytes, received %d' % len(tail))
            quote_q8 = struct.unpack_from('<I', tail, 4)[0]
            nested_len = struct.unpack_from('<I', tail, 13)[0]
            nested_product = tail[17:17 + nested_len]
            if (tail[12] != 0 or nested_len != len(expected_name) or
                    nested_product != expected_name or tail[35] != 1 or tail[36:40] != bytes(4)):
                raise ValueError('nested product / optional-field markers do not match captured client layout')
            if quote_q8 != pass_price * self.LEGENDPASS_PRICE_SCALE:
                raise ValueError('client price quote mismatch: got %d expected %d' %
                                 (quote_q8, pass_price * self.LEGENDPASS_PRICE_SCALE))
        except Exception as exc:
            log('[LEGENDPASS:R14_PURCHASE] rejected malformed/unexpected request tail: %r tail=%s' %
                (exc, tail.hex()))
            return None

        old_tokens = profile.get_balance(self.state, CURRENCY_TOKENS)
        price = pass_price
        if old_tokens < price:
            log('[LEGENDPASS:R14_PURCHASE] insufficient tokens: have=%d need=%d' % (old_tokens, price))
            return None
        new_tokens = old_tokens - price
        pending_path = self._legendpass_pending_path()
        transaction_id = '%s-%d-%d' % (self.fed, int(time.time()), int(old_tokens))
        pending = {
            'product_id': product_id, 'price_tokens': price,
            'old_tokens': old_tokens, 'new_tokens': new_tokens,
            'transaction_id': transaction_id, 'created_at': int(time.time()),
            'season_id': int(season_v14.EVENT_TYPE), 'season_key': str(season_v14.SEASON_KEY),
        }
        try:
            # Two-phase local journal: after a crash, login can determine from the saved wallet
            # whether the debit committed and then finish the entitlement marker exactly once.
            self._write_json_atomic(pending_path, pending)
            profile.set_balance(self.state, CURRENCY_TOKENS, new_tokens)
            self.save()
            self._write_json_atomic(self._legendpass_owned_path(), {
                'owned': True, 'product_id': product_id, 'price_tokens': price,
                'transaction_id': transaction_id, 'purchased_at': int(time.time()),
                'season_id': int(season_v14.EVENT_TYPE), 'season_key': str(season_v14.SEASON_KEY),
            })
            try:
                os.remove(pending_path)
            except FileNotFoundError:
                pass
        except Exception as exc:
            # Roll back the in-memory wallet and persistent profile when the entitlement commit fails.
            profile.set_balance(self.state, CURRENCY_TOKENS, old_tokens)
            try:
                self.save()
            except Exception as rollback_exc:
                log('[LEGENDPASS:R14_PURCHASE] rollback save failed: %r' % (rollback_exc,))
            try:
                os.remove(pending_path)
            except OSError:
                pass
            log('[LEGENDPASS:R14_PURCHASE] transaction failed and was rolled back where possible: %r' % (exc,))
            return None

        log('[LEGENDPASS:R14_PURCHASE] SUCCESS product=%s price_tokens=%d wallet=%d->%d tx=%s; refreshing current SeasonPass' %
            (product_id, price, old_tokens, new_tokens, transaction_id))
        # Send the wallet delta and the entitlement/tier updates in the same ActionResult.
        # The persisted marker remains authoritative; the login-state builder is unchanged.
        return reactions.updates(
            reactions.wallet_balance(CURRENCY_TOKENS, old_tokens, new_tokens),
            *self.legendpass_activation_reactions())

    def act_SeasonPassClaimPendingRewards(self, r):
        """Claim completed-season rewards first, then the active season on a later request."""
        if not getattr(self, '_legendpass_available', False):
            log('SeasonPassClaimPendingRewards ignored: Legend Pass locked by career flags or disabled')
            return None

        # Refresh rotation before resolving the history entry; this makes a just-expired
        # season available to the archive branch even if the maintenance tick has not run.
        season_v14.ensure_active_season()

        # A generic ClaimPendingRewards action contains no season UUID. After rotation,
        # the client can still be displaying the completed pass while the active globals
        # already point at the next UUID. Resolve the newest completed season from history
        # and settle its own XP/claims/wiki before considering the new pass.
        skipped_archive_ids = set()
        while True:
            archived = season_v14.pending_completed_season(
                self.fed, self.state, skip_event_ids=skipped_archive_ids)
            if not archived:
                break
            if archived.get('archive_missing'):
                log('[LEGENDPASS:ARCHIVE] claim stopped safely: cannot identify exact reward table for completed season=%s event=%s; active tier-1 will not be substituted' %
                    (archived.get('season_name', ''), archived.get('event_id', '')))
                return None
            archived_premium = self.legendpass_premium_owned_for_season(
                archived['event_id'], archived['season_key'])
            archived_todo = list(archived['todo'])
            log('[LEGENDPASS:ARCHIVE] selected fed=%s season=%s event=%s xp=%d source=%s todo=%d' %
                (self.fed, archived['season_name'], archived['event_id'], archived['xp'],
                 archived.get('xp_source', 'xp_ledger'), len(archived_todo)))
            if not archived_premium:
                blocked = sum(1 for _tier, track, _rewards in archived_todo if track == 'legend')
                archived_todo = [row for row in archived_todo if row[1] != 'legend']
                if blocked:
                    log('[LEGENDPASS:ARCHIVE] filtered %d old premium tier claim(s): pass was not owned for %s' %
                        (blocked, archived['season_name']))
            if not archived_todo:
                skipped_archive_ids.add(archived['event_id'])
                continue
            if archived_todo:
                cfg = season_v14.config()
                claims = archived['claims']
                hidden, roots, pack_roots = [], [], []
                for tier, track, rewards in archived_todo:
                    for kind, what, amount in rewards:
                        if kind == 0:
                            roots.extend((node, []) for node in self.give([{
                                'kind': gachadb.BLUEPRINTS, 'id': what, 'amount': amount}]))
                        elif kind == 1:
                            roots.extend(self._give_vault_reward({'kind': 1, 'id': what, 'amount': amount}, []))
                        elif kind == 2:
                            roots.extend((node, []) for node in self.give([{
                                'kind': gachadb.CURRENCY, 'id': what, 'amount': amount}]))
                        elif kind == 5 and what[0] == 2:
                            roots.extend(self._give_vault_reward(
                                {'kind': 5, 'form': 2, 'id': what[1], 'amount': amount}, []))
                        elif kind == 5:
                            roots.extend((node, []) for node in self.give([{
                                'kind': gachadb.PART, 'stat': what[1], 'class': what[2], 'amount': amount}]))
                        elif kind == 3:
                            roots.extend((node, []) for node in self.give_archived_season_customization(
                                *what, archived['cosmetic_candidates'], archived['featured_ids']))
                        elif kind == 7:
                            car_class, star_tier = int(what[0]), int(what[1])
                            if 0 <= car_class <= 4 and 1 <= star_tier <= 5:
                                roots.extend((node, []) for node in self.give([{
                                    'kind': gachadb.WILDCARD, 'class': car_class,
                                    'tier': star_tier, 'amount': amount}]))
                            else:
                                log('[LEGENDPASS:ARCHIVE] rejected invalid wildcard class=%s tier=%s' %
                                    (car_class, star_tier))
                        elif kind == 9:
                            gacha_id = int(what)
                            count = max(1, min(5, int(amount)))
                            if gacha_id not in season_v14.SEASON_CARD_PACK_IDS or not gachadb.pack_by_id(gacha_id):
                                log('[LEGENDPASS:ARCHIVE] rejected unknown GDB pack id %d' % gacha_id)
                            else:
                                cards = [gachadb.roll(archived['pack_pool'])
                                         for _ in range(count * season_v14.SEASON_CARDS_PER_PACK)]
                                card_reactions = self.give(cards)
                                pack_roots.append((reactions.gacha_boxes_opened(gacha_id, count),
                                                   [(node, []) for node in card_reactions]))
                                log('[LEGENDPASS:ARCHIVE] opened old season pack=%d count=%d cards=%d season=%s' %
                                    (gacha_id, count, len(cards), archived['season_name']))
                        elif kind == 10:
                            log('[LEGENDPASS:ARCHIVE] passive reward claimed at tier %d; active benefit wiring unchanged' % tier)
                        else:
                            log('[LEGENDPASS:ARCHIVE] unsupported reward kind=%s at tier=%d; claim state follows legacy behavior' %
                                (kind, tier))
                    claims[track].add(tier)
                    hidden.append(season_v14.r_tier_state_for_event(
                        archived['event_id'], tier,
                        cfg['track_free'] if track == 'free' else cfg['track_legend'],
                        cfg['state_claimed']))
                    log('[LEGENDPASS:ARCHIVE] old season tier %d track %s claimed (%s)' %
                        (tier, track, archived['season_name']))
                season_v14.save_claims_for_event(
                    self.fed, archived['event_id'], archived['season_key'], claims)
                log('[LEGENDPASS:ARCHIVE] completed-season claim committed fed=%s season=%s event=%s tiers=%d xp=%d' %
                    (self.fed, archived['season_name'], archived['event_id'], len(archived_todo), archived['xp']))
                return reactions.forest_hidden(hidden, *roots, *pack_roots)

        current_xp = season_v14.load_xp(self.fed)
        claims = season_v14.load_claims(self.fed)
        todo = season_v14.pending(self.fed, self.state)
        premium_owned = self.legendpass_premium_owned()
        free_todo = sum(1 for _tier, track, _rewards in todo if track == 'free')
        legend_todo = sum(1 for _tier, track, _rewards in todo if track == 'legend')
        next_free = next(((tier, need) for tier, need, free, _legend in season_v14.tiers()
                          if free and tier not in claims['free'] and current_xp < need), None)
        log('[LEGENDPASS:R11_CLAIM_STATE] xp=%d premium_owned=%r free_pending=%d legend_pending=%d next_free=%r' %
            (current_xp, premium_owned, free_todo, legend_todo, next_free))
        if not premium_owned:
            blocked = sum(1 for _tier, track, _rewards in todo if track == 'legend')
            todo = [row for row in todo if row[1] != 'legend']
            if blocked:
                log('[LEGENDPASS:R9] filtered %d premium tier claim(s): pass not owned' % blocked)
        if not todo:
            log('LegendPass: nothing to claim')
            return None
        cfg = season_v14.config()
        claims = season_v14.load_claims(self.fed)
        hidden, roots, pack_roots = [], [], []
        for tier, track, rewards in todo:
            for kind, what, amount in rewards:
                if kind == 0:
                    roots.extend((node, []) for node in self.give([{'kind': gachadb.BLUEPRINTS, 'id': what, 'amount': amount}]))
                elif kind == 1:
                    roots.extend(self._give_vault_reward({'kind': 1, 'id': what, 'amount': amount}, []))
                elif kind == 2:
                    roots.extend((node, []) for node in self.give([{'kind': gachadb.CURRENCY, 'id': what, 'amount': amount}]))
                elif kind == 5 and what[0] == 2:
                    roots.extend(self._give_vault_reward({'kind': 5, 'form': 2, 'id': what[1], 'amount': amount}, []))
                elif kind == 5:
                    roots.extend((node, []) for node in self.give([{'kind': gachadb.PART, 'stat': what[1], 'class': what[2], 'amount': amount}]))
                elif kind == 3:
                    roots.extend((node, []) for node in self.give_season_customization(*what))
                elif kind == 7:
                    car_class, star_tier = int(what[0]), int(what[1])
                    if not (0 <= car_class <= 4 and 1 <= star_tier <= 5):
                        log('LegendPass wildcard rejected: class=%d tier=%d' % (car_class, star_tier))
                    else:
                        roots.extend((node, []) for node in self.give([{
                            'kind': gachadb.WILDCARD, 'class': car_class,
                            'tier': star_tier, 'amount': amount,
                        }]))
                        log('LegendPass genuine Wild Card granted: class=%d star=%d amount=%d' %
                            (car_class, star_tier, amount))
                elif kind == 9:
                    gacha_id = int(what)
                    count = max(1, min(5, int(amount)))
                    if gacha_id not in season_v14.SEASON_CARD_PACK_IDS or not gachadb.pack_by_id(gacha_id):
                        log('LegendPass season pack rejected: unknown GDB pack id %d' % gacha_id)
                    else:
                        cards = []
                        for _ in range(count * season_v14.SEASON_CARDS_PER_PACK):
                            cards.append(gachadb.roll(season_v14.SEASON_CARD_POOL))
                        card_reactions = self.give(cards)
                        pack_roots.append((reactions.gacha_boxes_opened(gacha_id, count), [(node, []) for node in card_reactions]))
                        log('LegendPass Career GDB pack opened id=%d count=%d cards=%d cards_per_pack=%d active_pool=%r' %
                            (gacha_id, count, len(cards), season_v14.SEASON_CARDS_PER_PACK, season_v14.SEASON_PACK_CARS))
                elif kind == 10:
                    # Passive rewards do not map to wallet items; economy multiplier wiring is deliberately deferred.
                    log('LegendPass passive benefit claimed at tier %d; multiplier wiring remains separate' % tier)
                else:
                    log('LegendPass unsupported reward kind %s at tier %d; claim state still updated' % (kind, tier))
            claims[track].add(tier)
            hidden.append(season_v14.r_tier_state(
                tier, cfg['track_free'] if track == 'free' else cfg['track_legend'], cfg['state_claimed']))
            log('LegendPass tier %d track %s claimed' % (tier, track))
        season_v14.save_claims(self.fed, claims)
        return reactions.forest_hidden(hidden, *roots, *pack_roots)

    def _season_owns_customization(self, car, which, item):
        v = profile.find_car(self.state, int(car))
        if v is None:
            return False
        if int(which) == 0:
            p = v + profile.CAR_OWNED_DECALS_COUNT
            n = struct.unpack_from('<I', self.state, p)[0]
            have = [struct.unpack_from('<I', self.state, p + 4 + 4 * i)[0] for i in range(n)]
        else:
            p = v + profile.CAR_OWNED_CUSTOM_PARTS_COUNT
            n = struct.unpack_from('<I', self.state, p)[0]
            have = [struct.unpack_from('<H', self.state, p + 4 + 2 * i)[0] for i in range(n)]
        return int(item) in have

    def give_season_customization(self, car, which, item):
        """Give the advertised item if missing; otherwise substitute another missing season cosmetic."""
        target = (int(car), int(which), int(item))
        if not self._season_owns_customization(*target):
            return self.give_customization(*target)
        candidates = season_v14.cosmetic_fallback_candidates()
        # Prefer a different item of the same category on the same car, then same category elsewhere,
        # then any other missing cosmetic from the season catalogue.
        ordered = ([c for c in candidates if c[0] == target[0] and c[1] == target[1] and c != target] +
                   [c for c in candidates if c[0] != target[0] and c[1] == target[1] and c != target] +
                   [c for c in candidates if c[1] != target[1] and c != target])
        for alt in ordered:
            if not self._season_owns_customization(*alt):
                log('LegendPass duplicate cosmetic substituted: %r -> %r' % (target, alt))
                return self.give_customization(*alt)
        # All advertised cosmetics are already owned: convert the duplicate into useful cards,
        # never send a duplicate-only inventory reaction.
        fallback_car = target[0] if target[0] in season_v14.SEASON_CARD_CARS else season_v14.SEASON_CARD_CARS[0]
        log('LegendPass cosmetic pool exhausted for %r; granting 4 blueprints for car %d' % (target, fallback_car))
        return self.give([{'kind': gachadb.BLUEPRINTS, 'id': fallback_car, 'amount': 4}])

    def give_customization(self, car, which, item):
        """Grant a decal (which=0) or custom part (which=1) using the current profile format."""
        car = int(car); item = int(item)
        v = profile.find_car(self.state, car)
        out = []
        if v is None:
            old, new, old_tier, new_tier, created = profile.give_blueprints(self.state, car, 0)
            if created:
                out.append(reactions.car_blueprints(car, old, new, old_tier, new_tier))
            v = profile.find_car(self.state, car)
        if v is None:
            log('LegendPass customization skipped: cannot create record for car %d' % car)
            return out
        if int(which) == 0:
            p = v + profile.CAR_OWNED_DECALS_COUNT
            n = struct.unpack_from('<I', self.state, p)[0]
            have = [struct.unpack_from('<I', self.state, p + 4 + 4 * i)[0] for i in range(n)]
            duplicate = item in have
            if not duplicate:
                profile.set_decals(self.state, car, sorted(have + [item]))
            out.append(bytes([reactions.SYS_INVENTORY, 24]) + struct.pack('<IIBB', car, item, int(duplicate), 1))
        else:
            p = v + profile.CAR_OWNED_CUSTOM_PARTS_COUNT
            n = struct.unpack_from('<I', self.state, p)[0]
            have = [struct.unpack_from('<H', self.state, p + 4 + 2 * i)[0] for i in range(n)]
            duplicate = item in have
            if not duplicate:
                profile.set_custom_parts(self.state, car, sorted(have + [item]))
            out.append(bytes([reactions.SYS_INVENTORY, 25]) + struct.pack('<IHBB', car, item, int(duplicate), 1))
        return out

    def act_ClaimMissionReward(self, r):
        """take the reward of a mission's next milestone.  params: u32 mission (assumed - logged raw)"""
        log('ClaimMissionReward params: %s' % r.d[r.p:].hex())
        m = r.u32()
        res = missions.claim(self.state, m)
        if not res:
            log('mission %d: nothing to claim %r' % (m, missions.get(self.state, m) if 0 <= m < 32 else None))
            return None
        rs, (currency, amount) = res
        old = profile.get_balance(self.state, currency)
        profile.set_balance(self.state, currency, old + amount)
        log('mission %d (%s): reward %d of currency %d' % (m, missions.NAMES[m], amount, currency))
        return reactions.updates(*rs, reactions.wallet_balance(currency, old, old + amount))

    def act_TrashItem(self, r):
        """trade items for trade coins.  params: u8 item kind, item, u32 amount.
        kind 0: car blueprints {u32 car} (the client offers them for every car, coins = x of the car's trade triple);
        kind 1: import part {u8 0, u32 stat | u8 1, u32 stat, u32 class | u8 2, u32 car (epic)};
        kind 6: wildcard blueprints {u32 car class, u8 tier}"""
        kind = r.u8()
        if kind == 0:
            car = r.u32(); amount = r.u32()
            v = profile.find_car(self.state, car)
            info = cardb.load().get(car) or {}
            if v is None or not info.get('trade'):
                log('TrashItem: car %d unknown or without a trade value' % car)
                return None
            have = struct.unpack_from('<I', self.state, v + profile.CAR_TIER_BLUEPRINTS)[0]
            total = struct.unpack_from('<I', self.state, v + profile.CAR_BLUEPRINTS)[0]
            amount = min(amount, have)
            if amount < 1:
                return None
            struct.pack_into('<I', self.state, v + profile.CAR_TIER_BLUEPRINTS, have - amount)
            struct.pack_into('<I', self.state, v + profile.CAR_BLUEPRINTS, total - amount)
            coins = info['trade'][0] * amount
            item = reactions.car_blueprints(car, total, total - amount, have, have - amount)
            what = '%d blueprint(s) of car %d' % (amount, car)
        elif kind == 1:
            form = r.u8()
            if form == 2:
                car = r.u32(); amount = r.u32()
                n = profile.get_epic_parts(self.state, car)
                amount = min(amount, n)
                if amount < 1:
                    return None
                profile.set_epic_parts(self.state, car, n - amount)
                item = bytes([reactions.SYS_INVENTORY, 0x20, 2]) + struct.pack('<III', car, n, n - amount)
                what = '%d epic part(s) of car %d' % (amount, car)
            else:
                stat = r.u32(); cls = r.u32() if form == 1 else None; amount = r.u32()
                n = profile.get_parts(self.state, stat, cls)
                amount = min(amount, n)
                if amount < 1:
                    return None
                profile.set_parts(self.state, stat, cls, n - amount)
                item = reactions.upgrade_items(stat, cls, n, n - amount)
                what = '%d part(s) stat %d class %s' % (amount, stat, cls)
            coins = self.PART_TRADE_COINS.get(form, 50) * amount
        elif kind == 6:
            # wildcard blueprints {u32 car class, u8 tier (star)} (seen: 06 04000000 01 01000000)
            cls = r.u32(); tier = r.u8(); amount = r.u32()
            n = profile.get_wildcards(self.state, cls).get(tier, 0)
            prices = self.WILDCARD_TRADE_COINS.get(cls, [])
            amount = min(amount, n)
            if amount < 1 or not 1 <= tier <= len(prices):
                log('TrashItem: wildcard class %d star %d: have %d, price known: %s' % (cls, tier, n, tier <= len(prices)))
                return None
            profile.set_wildcards(self.state, cls, tier, n - amount)
            item = reactions.wildcards(cls, tier, n, n - amount)
            coins = prices[tier - 1] * amount
            what = '%d wildcard blueprint(s) class %d star %d' % (amount, cls, tier)
        else:
            log('TrashItem: item kind %d not supported: %s' % (kind, r.d.hex()))
            return None
        old = profile.get_balance(self.state, self.CURRENCY_TRADE_COINS)
        profile.set_balance(self.state, self.CURRENCY_TRADE_COINS, old + coins)
        log('traded %s for %d trade coins' % (what, coins))
        return reactions.updates(item, reactions.wallet_balance(self.CURRENCY_TRADE_COINS, old, old + coins))

    def act_InstallUpgradeItem(self, r):
        """put an import part into a slot of an upgrade level.  params: u32 car, u32 stat, u8 level, u32 slot id,
        u8 ?.  Which part the slot takes comes from the game DB: an uncommon part of that stat, a rare part of that
        stat and the car's class, or one of the car's own epic parts."""
        car = r.u32(); stat = r.u32(); level = r.u8(); slot = r.u32()
        v = profile.find_car(self.state, car)
        info = cardb.slot_info(car, slot)
        if v is None or not info or info[0] != stat or not self.state[v + profile.CAR_OWNED]:
            log('install part: car %d has no slot %d for stat %d' % (car, slot, stat))
            return None
        if slot in profile.get_items(self.state, car, stat):
            log('install part: slot %d of car %d is already filled' % (slot, car))
            return None
        kind = info[2]
        if kind == 2:
            have = profile.get_epic_parts(self.state, car)
        else:
            cls = cardb.load()[car]['class'] if kind == 1 else None
            have = profile.get_parts(self.state, stat, cls)
        if have < 1:
            log('install part: no part of kind %d for car %d stat %d' % (kind, car, stat))
            return None
        part = cardb.part_info(car, stat, kind) or {'rank': 0, 'cost': 0}
        credits = profile.get_balance(self.state, CURRENCY_CREDITS)
        if credits < part['cost']:
            log('install part: not enough credits (%d < %d)' % (credits, part['cost']))
            return None
        rs = []
        if part['cost']:
            profile.set_balance(self.state, CURRENCY_CREDITS, credits - part['cost'])
            rs.append(reactions.wallet_balance(CURRENCY_CREDITS, credits, credits - part['cost']))
        val = (cardb.load().get(car) or {}).get('value')
        rs += self.add_garage_value(int(val['parts'][kind]) if val else round(part['rank'] * 307 / 5))
        if kind == 2:
            profile.set_epic_parts(self.state, car, have - 1)
        else:
            profile.set_parts(self.state, stat, cls, have - 1)
            rs.append(reactions.upgrade_items(stat, cls, have, have - 1))
        profile.add_item(self.state, car, stat, slot)
        log('install part: car %d stat %d level %d slot %d (kind %d, %d left)' % (car, stat, level + 1, slot, kind, have - 1))
        # daily task "apply import parts to a car"
        return reactions.updates(reactions.upgrade_item_applied(car, stat, slot, True), *rs,
                                 *self.daily_progress(self.TASK_IMPORT_PARTS), *missions.sync(self.state))

    def act_UnlockUpgradeTier(self, r):
        """star up: params u32 car, u8 ?.  Costs the blueprints the game DB asks for the next star, opens that
        star's upgrade levels and raises the garage value."""
        car = r.u32()
        v = profile.find_car(self.state, car)
        info = cardb.load().get(car)
        if v is None or not info or not self.state[v + profile.CAR_OWNED]:
            log('star up car %d: not owned or unknown' % car)
            return None
        stars = self.state[v + profile.CAR_UNLOCKED_TIERS]
        if stars >= info['stars']:
            log('star up car %d: already has %d stars' % (car, stars))
            return None
        need = info['bp'][stars]
        have = struct.unpack_from('<I', self.state, v + profile.CAR_TIER_BLUEPRINTS)[0]
        if have < need:
            log('star up car %d: %d of %d blueprints' % (car, have, need))
            return None
        old_levels = self.state[v + profile.CAR_UNLOCKED_LEVELS]
        new_levels = cardb.unlocked_levels(car, stars + 1)
        struct.pack_into('<I', self.state, v + profile.CAR_TIER_BLUEPRINTS, have - need)
        self.state[v + profile.CAR_UNLOCKED_TIERS] = stars + 1
        self.state[v + profile.CAR_UNLOCKED_LEVELS] = new_levels
        add = blueprint_value(car, need)
        if add is None:
            add = garage_value_for_rank(cardb.max_rank(car, stars + 1)) - garage_value_for_rank(cardb.max_rank(car, stars))
        log('star up car %d: %d -> %d stars for %d blueprints, levels %d -> %d, garage +%d' % (
            car, stars, stars + 1, need, old_levels, new_levels, add))
        ready_after_star = profile.ready_inventory_reactions(self.state, car)
        return reactions.updates(reactions.car_tiers(car, stars, stars + 1, have - need, old_levels, new_levels, have),
                                 *self.add_garage_value(max(0, add)), *ready_after_star)

    def act_SponsorshipSelectContract(self, r):
        contract = struct.unpack_from('<H', r.d, r.p)[0]
        now = int(time.time())
        profile.set_contract(self.state, contract, now)
        log('sponsorship contract %d selected' % contract)
        return reactions.updates(reactions.sponsorship_contract(contract, now))

    def act_SponsorshipContractClaim(self, r):
        """the contract's rewards, once the player has logged in on enough days (game DB: sponsordb.py)"""
        contract = struct.unpack_from('<H', r.d, r.p)[0]
        c = profile.get_contract(self.state)
        info = sponsordb.load().get(contract)
        if not c or c[0] != contract or not info:
            log('sponsorship claim: contract %d is not the active one' % contract)
            return None
        if c[1] < info['logins']:
            log('sponsorship claim: contract %d has %d of %d logins' % (contract, c[1], info['logins']))
            return None
        rewards = [{'kind': k, 'id': what, 'amount': amount} for k, what, amount in info['rewards'] if k in (0, 2)]
        profile.clear_contract(self.state)
        profile.add_completed_contract(self.state, contract)
        log('sponsorship: contract %d completed' % contract)
        return reactions.forest((reactions.sponsorship_contract_done(contract), [(x, []) for x in self.give(rewards)]))

    def act_SponsorshipContractFail(self, r):
        """the contract ran out before enough logins"""
        contract = struct.unpack_from('<H', r.d, r.p)[0]
        c = profile.get_contract(self.state)
        if c and c[0] == contract:
            profile.clear_contract(self.state)
        log('sponsorship: contract %d failed' % contract)
        kind = 3
        try:
            with open(os.path.join(HERE, 'data', 'fail_kind.txt')) as f:
                kind = int(f.read().strip())
        except (OSError, ValueError):
            pass
        # answered even when the contract is already gone: the client repeats the request until it gets this
        return reactions.updates(reactions.sponsorship_contract_done(contract, kind))

    def act_ClaimSponsorshipGachaBox(self, r):
        """the sponsors' daily pack (one a day while a contract is running)"""
        c = profile.get_contract(self.state)
        now = int(time.time())
        ready = profile.get_next_sponsor_box(self.state)
        pack = gachadb.pack_for('sponsor', profile.get_garage_level(self.state))
        if not c or ready > now or not pack or not pack['pools'] or not pack['pools'][0]:
            log('sponsor pack: not available (contract %r, ready in %d s)' % (c and c[0], ready - now))
            return None
        nxt = now - now % 86400 + 86400
        profile.set_next_sponsor_box(self.state, nxt)
        log('sponsor pack %d' % pack['id'])
        kids = [(x, []) for x in self.give([gachadb.roll(pack['pools'][0])])]
        return reactions.forest((reactions.gacha_boxes_opened(pack['id'], 1), kids),
                                (reactions.gacha_next_sponsor_box(ready, nxt), []))

    def act_ProcessSponsorshipDailyLogin(self, r):
        """one "login day" of the active contract.  The client derives the next login time (its local midnight)
        from the timestamp in the reaction; until it gets one it repeats this action in a tight loop."""
        c = profile.get_contract(self.state)
        now = int(time.time())
        if not c or now < c[3]:
            return None
        profile.set_contract_login(self.state, c[1] + 1, now - now % 86400 + 86400)
        log('sponsorship: login day %d of contract %d' % (c[1] + 1, c[0]))
        return reactions.updates(reactions.sponsorship_daily_login(now))

    def act_SaveGameSettings(self, r):
        raw = r.rest()
        if profile.set_game_settings(self.state, raw):
            log('game settings saved (%d bytes)' % len(raw))
        else:
            log('game settings NOT saved: unexpected layout, %d bytes: %s' % (len(raw), raw.hex()))
        return None

    def visuals_path(self):
        return os.path.join(HERE, 'data', 'visuals_%s.json' % self.fed) if self.save_path else None

    def load_visuals(self):
        try:
            with open(self.visuals_path(), encoding='utf-8') as f:
                return {int(k): bytes.fromhex(v) for k, v in json.load(f).items()}
        except (OSError, TypeError, ValueError):
            return {}

    def save_visuals(self, vis):
        path = self.visuals_path()
        if path:
            with open(path + '.tmp', 'w', encoding='utf-8') as f:
                json.dump({str(k): v.hex() for k, v in vis.items()}, f)
            os.replace(path + '.tmp', path)

    def state_with_visuals(self):
        """the profile as sent at login: a car's visualConfiguration with optional parts (custom paint, body
        parts, rims, calipers, neon...) has a variable length and is kept in data/visuals_<fed>.json; the save
        holds the plain 10-byte form, so the server's fixed offsets stay valid.  Spliced in from the last car
        to the first, so the positions found before the splice stay right."""
        vis = self.load_visuals()
        blob = bytearray(self.state)
        if getattr(self, '_legendpass_available', False):
            sp_off = profile.Layout(self.state).at(1572)
            prefix = bytes(blob[sp_off:sp_off + 13])
            if prefix == bytes(13):
                try:
                    probe = season_v14.load_probe()
                    if len(probe) != 295:
                        raise ValueError('season_pass_probe.bin must be the original 295-byte client state')
                    premium_owned = self.legendpass_premium_owned()
                    sp_bytes, xp, n_tiers = season_v14.state_block(
                        self.fed, probe=probe, premium_owned=premium_owned)
                    probe_tiers = struct.unpack_from('<I', probe, 100)[0]
                    expected_size = len(probe) + 3 * (n_tiers - probe_tiers)
                    if len(sp_bytes) != expected_size:
                        raise ValueError('generated season state has unexpected size %d (expected %d)' %
                                         (len(sp_bytes), expected_size))
                    blob[sp_off:sp_off + 13] = sp_bytes
                    log('[LEGENDPASS:R9] state injected xp=%d tiers=%d/%d premium_owned=%r active_pass_type_present=%d old_prefix=%s' %
                        (xp, n_tiers, len(season_v14.tiers()), premium_owned, sp_bytes[-8], prefix.hex()))
                except Exception as exc:
                    log('[LEGENDPASS:SAFE_R6] state injection failed; profile kept: %r' % (exc,))
            else:
                log('[LEGENDPASS:SAFE_R6] state injection skipped; non-empty prefix=%s offset=%d' %
                    (prefix.hex(), sp_off))
        else:
            log_legendpass_diag('state-injection-disabled')
        at = []
        for cid, raw in vis.items():
            v = profile.find_car(self.state, cid)
            if v is not None:
                at.append((v + profile.CAR_VISUAL_WHICH, raw))
        for p, raw in sorted(at, reverse=True):
            blob[p:p + 10] = raw
        return blob

    def act_SetPreferredCarVisual(self, r):
        car = r.u32(); raw = r.rest()
        ok = profile.set_car_visual(self.state, car, raw)
        vis = self.load_visuals()
        if ok:
            if vis.pop(car, None) is not None:
                self.save_visuals(vis)
        elif profile.find_car(self.state, car) is not None:
            vis[car] = bytes(raw)
            self.save_visuals(vis)
        log('car %d visual saved%s: %s' % (car, '' if ok else ' (with optional parts)', raw.hex()))
        # the client shows the new look only after this reaction (same serialisation as the request)
        return reactions.updates(reactions.car_visual(car, raw))

    # daily tasks, by index (order of the client's list): 0 claim card packs, 1 play any race, 2 upgrade cars,
    # 3 play daily events, 4 play multiplayer races, 5..9 not identified yet
    TASK_PACKS, TASK_RACE, TASK_UPGRADE = 0, 1, 2

    TASK_LEGEND_STORE, TASK_CLUB_REPUTATION, TASK_IMPORT_PARTS, TASK_SEASONAL = 5, 6, 7, 8
    DAILY_GOALS = {0: 3, 1: 3, 2: 1, 3: 3, 4: 3, 5: 1, 6: 50, 7: 1, 8: 3}       # counts needed (read off the client's screen)

    def daily_progress(self, task, amount=1):
        """count an activity; when the task's goal is reached the task counts as completed (notification in the
        client, one step of the goal combo).  Returns the reactions to add to the action's answer."""
        d = profile.daily_get(self.state)
        t = d['tasks'][task]
        if t.get('locked'):
            return []
        goal = self.DAILY_GOALS.get(task, 3)
        before = t['count']
        t['count'] += amount
        rs = [reactions.daily_progress(task, amount)]
        if before < goal <= t['count']:
            d['done'] += 1
            rs.append(reactions.daily_combo_progress(task))
            log('daily task %d completed (%d/%d)' % (task, d['done'], d['goal']))
            if d['done'] == d['goal']:          # the goal combo becomes claimable (verified: client UI state 1)
                rs.append(reactions.daily_combo_ready())
        profile.daily_set(self.state, d)
        return rs

    def add_garage_value(self, add):
        """raise the garage value (and the garage level when a threshold is crossed); returns the reactions"""
        gv = profile.get_garage_value(self.state)
        profile.set_garage_value(self.state, gv + add)
        rs = [reactions.garage_value(gv, gv + add)]
        old = profile.get_garage_level(self.state); new = garage_level_for(gv + add)
        if new > old:
            profile.set_garage_level(self.state, new)
            rs.append(reactions.garage_level(old, new))
            log('garage level %d -> %d (value %d)' % (old, new, gv + add))
            if profile.get_levelup_claimed(self.state):      # the level-up reward (premium packs) is waiting
                profile.set_levelup_claimed(self.state, False)
                rs.append(reactions.levelup_reward_claimed(True, False))
        # every change of the garage value comes with a car change: bring the missions about cars up to date
        return rs + missions.sync(self.state)

    def _vault_event_for_trial_car(self, car_id):
        """Find the active Showroom event that lends this car, including reconnect recovery."""
        car_id = int(car_id)
        events = vaultdb.load_events()
        current_event = getattr(self, 'vault_current_event_id', None)
        candidates = []
        if current_event is not None:
            candidates.append(int(current_event))
        try:
            candidates.extend(int(slot['event_id']) for slot in profile.get_vault_slots(self.state))
        except Exception as exc:
            log('Showroom upgrade: could not inspect occupied slots: %r' % (exc,))
        seen = set()
        for event_id in candidates:
            if event_id in seen:
                continue
            seen.add(event_id)
            meta = events.get(event_id) or {}
            if int(meta.get('car_id') or 0) == car_id:
                return event_id
        return None

    def act_UpgradeCarStatLevel(self, r):
        """Upgrade a regular or borrowed Showroom car; trial loans are initialized lazily on reconnect."""
        car = r.u32(); stat = r.u32()
        trial_reactions = []
        v = profile.find_car(self.state, car)
        owned = bool(v is not None and self.state[v + profile.CAR_OWNED])
        loan = getattr(self, 'vault_loan_car', None)

        # Older clients may send UpgradeCarStatLevel immediately after opening a Showroom,
        # without first requesting VaultGetRemoteVaultEventState on this TCP session. In that
        # case the event slot is already in the profile, but the session-only loan has not been
        # hydrated yet. Recreate the *same* temporary loan before checking CAR_UNLOCKED_LEVELS.
        if not owned:
            event_id = self._vault_event_for_trial_car(car)
            loan_matches_event = bool(
                loan and int(loan[0]) == car and len(loan) > 8 and
                event_id is not None and int(loan[8]) == int(event_id)
            )
            if event_id is not None and not loan_matches_event:
                trial_reactions = self._vault_temporary_car_reactions(event_id)
                loan = getattr(self, 'vault_loan_car', None)
                v = profile.find_car(self.state, car)
                owned = bool(v is not None and self.state[v + profile.CAR_OWNED])
                log('Showroom upgrade bootstrap: car=%d event=%d loan_ready=%r' % (
                    car, event_id, bool(loan and int(loan[0]) == car and len(loan) > 8 and int(loan[8]) == event_id)))

        level = profile.get_stat_level(self.state, car, stat)
        v = profile.find_car(self.state, car)
        if level is None or v is None:
            log('upgrade car %d stat %d rejected: car/stat record missing' % (car, stat))
            return None
        info = cardb.level_info(car, level)
        if not info or level >= self.state[v + profile.CAR_UNLOCKED_LEVELS]:
            log('upgrade car %d stat %d: level %d is not available' % (car, stat, level + 1))
            return None
        loan = getattr(self, 'vault_loan_car', None)
        if loan and int(loan[0]) == car and not self.state[v + profile.CAR_OWNED]:
            # A Showroom loan remains unowned, but tuning it follows the normal credit price.
            # Store only the four temporary stat levels in this event's vault state; the normal
            # profile save continues to sanitize the borrowed car so no permanent garage car is created.
            credits = profile.get_balance(self.state, CURRENCY_CREDITS)
            cost = int(info['cost'])
            if credits < cost:
                log('Showroom upgrade car %d stat %d rejected: not enough credits (%d < %d)' % (
                    car, stat, credits, cost))
                return None
            profile.set_balance(self.state, CURRENCY_CREDITS, credits - cost)
            profile.set_stat_level(self.state, car, stat, level + 1)
            event_id = int(loan[8]) if len(loan) > 8 else None
            if event_id is None:
                # Compatibility with a loan created before the event id was appended.
                event_id = next((int(x['event_id']) for x in profile.get_vault_slots(self.state)
                                 if int((vaultdb.load_events().get(int(x['event_id'])) or {}).get('car_id') or 0) == car), None)
            if event_id is None:
                # Fail closed: revert the debit and stat change rather than losing a paid tune.
                profile.set_balance(self.state, CURRENCY_CREDITS, credits)
                profile.set_stat_level(self.state, car, stat, level)
                log('Showroom upgrade car %d rejected: active event could not be identified' % car)
                return None
            vdata = self.load_vault()
            ev_info = vdata.setdefault('events', {}).setdefault(str(event_id),
                      {'runs': 1, 'stages': {}, 'milestones': []})
            trial = ev_info.get('trial_car')
            if not isinstance(trial, dict) or int(trial.get('car_id', 0)) != car:
                trial = {'car_id': car, 'stats': [int(x or 0) for x in loan[6]]}
            trial['stats'] = [int(profile.get_stat_level(self.state, car, i) or 0) for i in range(4)]
            ev_info['trial_car'] = trial
            self.save_vault(vdata)
            log('Showroom paid temporary upgrade car %d stat %d -> level %d for %d credits; event=%d tune=%r' % (
                car, stat, level + 1, cost, event_id, trial['stats']))
            return reactions.updates(*trial_reactions,
                                     reactions.car_stat_level(car, stat, level, level + 1),
                                     reactions.wallet_balance(CURRENCY_CREDITS, credits, credits - cost))
        credits = profile.get_balance(self.state, CURRENCY_CREDITS)
        if credits < info['cost']:
            log('upgrade car %d: not enough credits (%d < %d)' % (car, credits, info['cost']))
            return None
        profile.set_balance(self.state, CURRENCY_CREDITS, credits - info['cost'])
        profile.set_stat_level(self.state, car, stat, level + 1)
        val = (cardb.load().get(car) or {}).get('value')
        add = round(info['cost'] * val['credit']) if val else 5 * info['rank'][min(stat, len(info['rank']) - 1)]
        log('upgrade car %d stat %d -> level %d for %d credits, garage +%d' % (car, stat, level + 1, info['cost'], add))
        return reactions.updates(reactions.car_stat_level(car, stat, level, level + 1),
                                 reactions.wallet_balance(CURRENCY_CREDITS, credits, credits - info['cost']),
                                 *self.add_garage_value(add), *self.daily_progress(self.TASK_UPGRADE))

    DAILY_TASK_TOKENS = 50      # reward of one daily task (user-requested balance change)
    DAILY_COMBO_CAR, DAILY_COMBO_BLUEPRINTS = 34, 5      # Lamborghini Asterion x5 for the goal combo

    def act_ClaimDailyTasks(self, r):
        """params: vector<u32> task indexes, u8 combo (1 = also claim the goal combo).  The client only offers a
        claim when its own goal is reached; the server just requires some progress and no double claim."""
        n = r.u32(); tasks = [r.u32() for _ in range(min(n, 16))]; combo = r.u8()
        d = profile.daily_get(self.state)
        rs = []
        for task in tasks:
            if not 0 <= task < len(d['tasks']) or d['tasks'][task]['claimed'] or d['tasks'][task]['count'] < 1:
                log('daily task %d: not claimable' % task)
                continue
            d['tasks'][task]['claimed'] = 1
            tokens = profile.get_balance(self.state, CURRENCY_TOKENS)
            profile.set_balance(self.state, CURRENCY_TOKENS, tokens + self.DAILY_TASK_TOKENS)
            rs.append((reactions.daily_task_claimed(task),
                       [(reactions.wallet_balance(CURRENCY_TOKENS, tokens, tokens + self.DAILY_TASK_TOKENS), [])]))
            log('daily task %d claimed' % task)
        if combo:
            if d['combo_claimed'] or d['done'] < d['goal']:
                log('daily combo: not claimable (%d/%d, claimed %d)' % (d['done'], d['goal'], d['combo_claimed']))
            else:
                d['combo_claimed'] = 1
                profile.daily_set(self.state, d)
                o, m, to, tn, created = profile.give_blueprints(self.state, self.DAILY_COMBO_CAR, self.DAILY_COMBO_BLUEPRINTS)
                kids = [(reactions.car_blueprints(self.DAILY_COMBO_CAR, o, m, to, tn), [])]
                if created:
                    kids.append((reactions.car_tiers(self.DAILY_COMBO_CAR, 0, 1, m), []))
                kids += [(x, []) for x in profile.ready_reactions(self.state, self.DAILY_COMBO_CAR, to, tn)]
                rs.append((reactions.daily_combo_claimed(), kids))
                log('daily combo claimed: %d Asterion blueprints (%d -> %d)' % (self.DAILY_COMBO_BLUEPRINTS, o, m))
        profile.daily_set(self.state, d)
        return reactions.forest(*rs) if rs else None

    def act_DailyTasksReset(self, r):
        """the client asks for it when its reset timer runs out during a session"""
        d = profile.daily_get(self.state)
        if d['reset'] > time.time():
            return None
        d.update(reset=int(time.time()) + 86400, done=0, combo_claimed=0,
                 tasks=[{'locked': t.get('locked', 0), 'claimed': 0, 'count': 0} for t in d['tasks']])
        profile.daily_set(self.state, d)
        log('daily tasks reset (takes full effect in the client after a restart)')
        return None

    def give(self, rewards):
        """put pack rewards (gachadb pool entries) into the profile; returns the reactions, one per kind of item"""
        merged = {}
        for rw in rewards:                      # same item twice = one card with the sum
            key = (rw['kind'], rw.get('id', rw.get('tier')), rw.get('stat'), rw.get('class'))
            merged[key] = merged.get(key, 0) + rw['amount']
        rs = []
        for (kind, what, stat, cls), amount in merged.items():
            # blueprints of a car at its last star are exchanged for trade coins at once (the client then shows
            # its "you have reached your capacity... exchanged for trade coins" screen); they never reach the inventory
            if kind == gachadb.BLUEPRINTS and self.car_maxed(what) and (cardb.load().get(what) or {}).get('trade'):
                coins = cardb.load()[what]['trade'][0] * amount
                o = profile.get_balance(self.state, self.CURRENCY_TRADE_COINS)
                profile.set_balance(self.state, self.CURRENCY_TRADE_COINS, o + coins)
                rs.append(reactions.item_obtained_blueprints(what, amount))
                rs.append(reactions.wallet_balance(self.CURRENCY_TRADE_COINS, o, o + coins))
                log('  + %d blueprint(s) of car %d at its last star -> %d trade coins' % (amount, what, coins))
            elif kind == gachadb.BLUEPRINTS:
                o, n, to, tn, created = profile.give_blueprints(self.state, what, amount)
                rs.append(reactions.car_blueprints(what, o, n, to, tn))
                if created:
                    rs.append(reactions.car_tiers(what, 0, 1, n))
                rs += profile.ready_reactions(self.state, what, to, tn)
                log('  + %d blueprint(s) of car %d (%d -> %d)' % (amount, what, o, n))
            elif kind == gachadb.CURRENCY:
                o = profile.get_balance(self.state, what)
                profile.set_balance(self.state, what, o + amount)
                rs.append(reactions.wallet_balance(what, o, o + amount))
                log('  + %d of currency %d' % (amount, what))
            elif kind == gachadb.WILDCARD:            # what = tier; over the storage limit the rest is lost
                o, n = profile.give_wildcards(self.state, cls, what, amount)
                rs.append(reactions.wildcards(cls, what, o, n))
                log('  + %d wildcard blueprint(s) class %d star %d (%d -> %d)' % (amount, cls, what, o, n))
            elif kind == gachadb.PART:
                o = profile.get_parts(self.state, stat, cls)
                profile.set_parts(self.state, stat, cls, o + amount)
                rs.append(reactions.upgrade_items(stat, cls, o, o + amount))
                log('  + %d upgrade part(s): stat %d class %s (%d -> %d)' % (amount, stat, cls, o, o + amount))
        return rs

    TUTORIAL_FIRST_FREE_PACK = 22          # menu tutorial GachaFirstFreePack
    TUTORIAL_FIRST_PREMIUM_PACK = 23       # menu tutorial GachaFirstPremiumPack

    def act_BuyTimeLimitedGachaBox(self, r):
        """TEST20 offline-only C-Class pack. Require the exact product/Gacha marker in the request."""
        import store_pack
        state_before = bytes(self.state)
        params = r.rest() if hasattr(r, 'rest') else bytes(r.d[r.p:])
        if not store_pack.request_matches(params):
            log('[STORE_PACK:TEST20] rejected unknown Action28 params=%s' % bytes(params).hex())
            return reactions.EMPTY
        old_tokens = profile.get_balance(self.state, CURRENCY_TOKENS)
        if old_tokens < store_pack.PRICE_TOKENS:
            log('[STORE_PACK:TEST20] rejected insufficient tokens balance=%d price=%d' %
                (old_tokens, store_pack.PRICE_TOKENS))
            return reactions.EMPTY
        try:
            rewards = store_pack.roll_rewards()
            profile.set_balance(self.state, CURRENCY_TOKENS, old_tokens - store_pack.PRICE_TOKENS)
            reward_nodes = self.give(rewards)
            opened = reactions.gacha_boxes_opened(store_pack.GACHA_ID, 1)
            wallet = reactions.wallet_balance(CURRENCY_TOKENS, old_tokens, old_tokens - store_pack.PRICE_TOKENS)
            log('[STORE_PACK:TEST20] purchased product=%s cost=%d tokens draws=%r' %
                (store_pack.PRODUCT, store_pack.PRICE_TOKENS, [(x['id'],x['amount']) for x in rewards]))
            return reactions.forest((opened, [(node, []) for node in reward_nodes]), (wallet, [])) + bytes(2)
        except Exception as exc:
            self.state = bytearray(state_before)
            log('[STORE_PACK:TEST20] purchase rolled back error=%r' % (exc,))
            return reactions.EMPTY

    def act_BuyGachaBox(self, r):
        """open card packs.  params: u32 type (0 = free pack, 1 = premium pack), u32 boxes to open,
        u8 compactRewards, u8 doCriticalRoll, optional wallet event id.  Which pack of that type it is depends on
        the garage level; its contents are rolled by the weights of the game DB (gachadb.py)."""
        box_type = r.u32(); count = max(1, min(r.u32(), 10))
        if profile.get_u8(self.state, profile.OFF_GACHA_LOCKED):
            log('BuyGachaBox: card packs are still locked')
            return None
        level = profile.get_garage_level(self.state)
        pack = gachadb.pack_for(box_type, level)
        if not pack or not pack['pools'] or not pack['pools'][0]:
            log('BuyGachaBox: no pack of type %d in the game DB' % box_type)
            return None
        now = int(time.time())
        try:                                   # research switch, normally absent/empty
            with open(os.path.join(HERE, 'data', 'gacha_variant.txt')) as f:
                variant = f.read().strip()
        except OSError:
            variant = ''
        extra = []
        if box_type == gachadb.TYPE_RETENTION:
            count = 1
            ready = profile.get_next_free_box(self.state)
            if ready > now and not variant:
                log('BuyGachaBox: the free pack is ready in %d s' % (ready - now))
                return None
            if not variant:
                profile.set_next_free_box(self.state, now + 60 * pack.get('minutes', 240))
                extra.append((reactions.gacha_next_free_box(ready, now + 60 * pack.get('minutes', 240)), []))
        else:
            price = PREMIUM_PACK_TOKENS * count
            tokens = profile.get_balance(self.state, CURRENCY_TOKENS)
            credits = profile.get_balance(self.state, CURRENCY_CREDITS)
            # Currency selection is not present in the base BuyGachaBox request;
            # support credits as a safe fallback when the token balance is short.
            if tokens >= price:
                profile.set_balance(self.state, CURRENCY_TOKENS, tokens - price)
                extra.append((reactions.wallet_balance(CURRENCY_TOKENS, tokens, tokens - price), []))
            else:
                credit_price = 10000 * count
                if credits < credit_price:
                    log('BuyGachaBox: not enough tokens or credits')
                    return None
                profile.set_balance(self.state, CURRENCY_CREDITS, credits - credit_price)
                extra.append((reactions.wallet_balance(CURRENCY_CREDITS, credits, credits - credit_price), []))
        rewards = []
        for i in range(count):
            pool = pack['pools'][0]
            reward = gachadb.roll(pool)
            # Premium pack blueprint/card quantity: 4-8.
            if box_type == gachadb.TYPE_PREMIUM and reward.get('kind') == gachadb.BLUEPRINTS:
                reward = dict(reward)
                reward['amount'] = random.randint(3, 6)
            rewards.append(reward)
        log('BuyGachaBox: type %d x%d at garage level %d = pack %d' % (box_type, count, level, pack['id']))
        kids = [(x, []) for x in self.give(rewards)]
        opened = reactions.gacha_boxes_opened(pack['id'], count)
        tasks = [(x, []) for x in self.daily_progress(self.TASK_PACKS, count)]
        if variant == 'flat':                  # every reward a root of its own
            return reactions.forest(*kids, (opened, []), *extra, *tasks)
        if variant == 'none':                  # only the rewards, no opened-box reaction
            return reactions.forest(*kids, *extra, *tasks)
        if variant == 'second':                # like the tutorial's answer: another root first, then the box
            return reactions.forest(*(extra + tasks)[:1], (opened, kids), *(extra + tasks)[1:])
        if variant == 'hide':                  # rewards are the roots, the counter hides under the first one
            return reactions.forest((kids[0][0], [(opened, [])]), *kids[1:], *extra, *tasks)
        if variant == 'under':                 # one technical root, everything below it
            return reactions.forest(((extra + tasks)[0][0], [(opened, kids)]), *tasks[1:])
        if variant == 'six':                   # opened -> box -> rewards
            return reactions.forest((opened, [(bytes([8, 6]) + struct.pack('<I', pack['id']), kids)]), *extra, *tasks)
        if variant == 'sixroot':
            return reactions.forest((bytes([8, 6]) + struct.pack('<I', pack['id']), kids), (opened, []), *extra, *tasks)
        if variant == 'orphan':                # cards are the roots; the box node is sent but no root leads to it
            body = reactions.forest(*kids, *extra, *tasks)
            n = struct.unpack_from('<I', body, 0)[0]
            roots_at = len(body) - 4 * (len(kids) + len(extra) + len(tasks)) - 4
            return struct.pack('<I', n + 1) + body[4:roots_at] + opened + struct.pack('<I', 0) + body[roots_at:]
        if variant == 'clean':                 # roots: the box and the daily task; timer / price are orphan nodes
            body = reactions.forest((opened, kids), *tasks)
            n = struct.unpack_from('<I', body, 0)[0]
            roots_at = len(body) - 4 * (1 + len(tasks)) - 4
            orphans = b''.join(x[0] + struct.pack('<I', 0) for x in extra)
            return struct.pack('<I', n + len(extra)) + body[4:roots_at] + orphans + body[roots_at:]
        if variant in ('gain', 'gainbox', 'gainkid'):   # 'item obtained' reactions (inventory 0x1f) carry the cards
            gains = []
            for k in kids:
                rc = k[0]
                if rc[:2] == bytes([11, 5]):
                    car, o, n = struct.unpack_from('<III', rc, 2)
                    gains.append((bytes([11, 0x1f, 0]) + struct.pack('<II', car, n - o), [k]))
                else:
                    gains.append(k)
            if variant == 'gainbox':
                return reactions.forest(*gains, (opened, []), *extra, *tasks)
            if variant == 'gainkid':
                return reactions.forest((opened, gains), *extra, *tasks)
            body = reactions.forest(*gains, *extra, *tasks)
            n = struct.unpack_from('<I', body, 0)[0]
            roots_at = len(body) - 4 * (len(gains) + len(extra) + len(tasks)) - 4
            return struct.pack('<I', n + 1) + body[4:roots_at] + opened + struct.pack('<I', 0) + body[roots_at:]
        if variant in ('twin', 'twin2') and pack.get(variant):       # the pack's plain twin as the opened box
            return reactions.forest((reactions.gacha_boxes_opened(pack[variant], count), kids), *extra, *tasks)
        if variant in ('twinkid', 'twin2kid') and pack.get(variant[:-3]):    # shop pack -> its twin -> cards
            inner = reactions.gacha_boxes_opened(pack[variant[:-3]], count)
            return reactions.forest((opened, [(inner, kids)]), *extra, *tasks)
        if variant == 'multi':                 # box plus other roots: the client lists "box + items" instead
            return reactions.forest((opened, kids), *extra, *tasks)
        # shaped like the answers whose animation is right (tutorial and sponsor packs): the opened box with the
        # cards as one root, the free-pack timer and the daily task as roots of their own.  The token price is
        # applied but reachable from no root (a root would be listed as an obtained item).  Earlier answers hung
        # the timer / price / task below the first card, which made the client show a "stacked" map-pack reveal.
        timer = [x for x in extra if x[0][:2] == bytes([8, 2])]
        price = [x for x in extra if x not in timer]
        if variant == 'holdback':                # test of 2026-10-14 (no effect: the client picks the screen itself)
            # shaped exactly like the level-up reward (ClaimLevelUpGachaBoxes), which plays the pack opening: only
            # the box and the daily task.  The token price / free-pack timer reach the client with the next
            # ProcessPendingSeshatTransactions (test of 2026-10-14: is it them that make the client pick the plain
            # rewards screen?)
            self.pending = getattr(self, 'pending', []) + [x[0] for x in extra]
            return reactions.forest((opened, kids), *tasks)
        body = reactions.forest((opened, kids), *timer, *tasks)
        if not price:
            return body
        n = struct.unpack_from('<I', body, 0)[0]
        roots_at = len(body) - 4 * (1 + len(timer) + len(tasks)) - 4
        orphans = b''.join(x[0] + struct.pack('<I', 0) for x in price)
        return struct.pack('<I', n + len(price)) + body[4:roots_at] + orphans + body[roots_at:]

    def market_offer(self):
        """new goods of the legend store for this player"""
        level = profile.get_garage_level(self.state)
        cars = {}             # every car of the card packs up to this garage level: (class, level it appears at)
        for lv, pack in enumerate(gachadb.load()['premium'][:max(1, level)], 1):
            for rw in (pack['pools'][0] if pack['pools'] else []):
                if rw['kind'] == gachadb.BLUEPRINTS and rw['id'] in cardb.load() and rw['id'] not in cars:
                    cars[rw['id']] = (cardb.load()[rw['id']]['class'], lv)
        owned = [c for c in self.owned_cars() if c in cardb.load()]
        # A car's separate unlock-item flag must not remove its ordinary blueprint offer.
        # It only indicates that the car's unlock item/key has been obtained; an already
        # unlocked car may still need blueprints for star upgrades. Filtering this pool
        # emptied all normal blueprint slots for profiles with blanket unlock-item flags.
        # The separate key_cars pool below continues to exclude owned cars and owned keys.
        tutorial = profile.get_tutorial(self.state, 20) != profile.TUTORIAL_DONE     # BlackMarketFirstPurchase
        # epic import parts only for cars that have them (the game DB gives such a part a garage value; the ten
        # starter-level cars like Lancer or 370Z Nismo have none - matches the wiki's list)
        epic = [c for c in owned if (cardb.load()[c].get('value') or {}).get('parts', [0, 0, 0])[2] > 0]
        # Key-only cars are identified in the business database by having no ordinary blueprint-unlock count.
        # Keep the car class alongside each key-only car so the store can set the
        # key price by class (D 500, C 750, B 1000, A 1250, S 1500 tokens).
        # Only cars that genuinely require a separate unlock key belong in this pool.
        # Exclude both cars already owned and keys already present in the player's inventory.
        key_cars = {}
        for cid, info in cardb.load().items():
            if cid in KEY_STORE_EXCLUDED_CARS:
                continue
            if info.get('unlock') or info.get('class') is None:
                continue
            rec = profile.find_car(self.state, cid)
            if rec is not None and (
                    self.state[rec + profile.CAR_OWNED] or
                    self.state[rec + profile.CAR_UNLOCK_ITEM_OWNED]):
                continue
            key_cars[cid] = info['class']
        return market.new_offer(cars, epic, [cardb.load()[c]['class'] for c in owned], tutorial=tutorial, key_cars=key_cars)

    def _sanitize_market_key_slot(self, m):
        """Replace a stale key offer if the player already owns that car or its key."""
        changed = False
        for slot_index, slot in enumerate(m.get('slots', [])):
            item = slot.get('item') or []
            if len(item) != 2 or item[0] != 'key':
                continue
            car_id = int(item[1])
            rec = profile.find_car(self.state, car_id)
            excluded = car_id in KEY_STORE_EXCLUDED_CARS
            already_owned = rec is not None and (
                self.state[rec + profile.CAR_OWNED] or
                self.state[rec + profile.CAR_UNLOCK_ITEM_OWNED])
            if excluded or already_owned:
                replacement = self.market_offer()
                if slot_index < len(replacement):
                    m['slots'][slot_index] = replacement[slot_index]
                    changed = True
                    why = 'excluded from key pool' if excluded else 'already owned'
                    log('legend store: removed stale key offer for car %d (%s)' % (car_id, why))
        if changed:
            market.save(self.fed, m)
        return changed

    def market_reactions(self):
        """the legend store's current goods (nothing while the store is locked)"""
        if profile.get_u8(self.state, profile.OFF_BM_LOCKED):
            return []
        self.market = market.load(self.fed, self.market_offer, garage_level=profile.get_garage_level(self.state))
        self._sanitize_market_key_slot(self.market)
        if profile.get_tutorial(self.state, 20) != profile.TUTORIAL_DONE and not market.tutorial_ok(self.market):
            self.market['slots'] = self.market_offer()       # the tutorial needs its free Camaro LT blueprints
            market.save(self.fed, self.market)
        rs = [market.slots_reaction(self.market)]
        if self.market.get('refreshes'):
            rs.append(market.refreshes_reaction(0, self.market['refreshes']))
        return rs

    def _vault_active_trial_car_reactions(self):
        """Restore the active Showroom test-drive tune as part of login synchronization.

        The old implementation restored only the special BMW i8 event (ID 0). Other
        borrowed Showroom cars were restored lazily by UpgradeCarStatLevel, which made
        their garage panel show base stats after login and caused the first upgrade click
        to appear to jump back to the saved tune. Restore the currently active slot here,
        before the player can interact with its upgrade buttons.
        """
        try:
            slots = profile.get_vault_slots(self.state)
        except Exception as e:
            log('Showroom login restore: cannot read active slots: %s' % e)
            return []
        if not slots:
            return []

        events = vaultdb.load_events()
        valid = []
        for slot in slots:
            ev_id = int(slot['event_id'])
            # Match the same server-side exclusions used by VaultOccupySlot.
            if ev_id in (5, 12):
                continue
            meta = events.get(ev_id) or {}
            car_id = int(meta.get('car_id') or 0)
            if car_id:
                valid.append((ev_id, car_id, int(slot.get('timestamp') or 0), int(slot['slot_id'])))

        if not valid:
            return []

        # If a Showroom event was already selected in this session, restore that exact
        # event. On a fresh login, choose the most recently occupied valid slot. The
        # client can still switch to another occupied event; action 249 restores it then.
        current_event = getattr(self, 'vault_current_event_id', None)
        selected = next((x for x in valid if current_event is not None and x[0] == int(current_event)), None)
        if selected is None:
            selected = max(valid, key=lambda x: (x[2], x[3]))

        ev_id, car_id, _timestamp, slot_id = selected
        self.vault_current_event_id = ev_id
        log('Showroom login restore: slot=%d event=%d car=%d' % (slot_id, ev_id, car_id))
        return self._vault_temporary_car_reactions(ev_id)

    def act_ClubWarsMarketRefresh(self, r):
        """First session request: market plus Showroom sync; clear the unavailable QA event."""
        if getattr(self, 'market_sent', False):
            return None
        rs = self.market_reactions() + self.vault_sync_reactions()
        for slot_id, ev_id in list(getattr(self, 'vault_removed_fake_i8_slots', [])):
            rs.append(reactions.vault_deoccupy_slot(slot_id, ev_id))
            rs.append(reactions.vault_reset_event(ev_id))
        rs.append(reactions.vault_reset_event(12))
        self.vault_removed_fake_i8_slots = []
        rs.extend(self._vault_active_trial_car_reactions())
        self.market_sent = bool(rs)
        return reactions.updates(*rs) if rs else None

    def act_BlackMarketGetStatus(self, r):
        rs = self.market_reactions()
        return reactions.updates(*rs) if rs else None

    def act_BlackMarketRefresh(self, r):
        """new goods right now: up to three times a day, for 20 / 80 / 200 tokens"""
        if profile.get_u8(self.state, profile.OFF_BM_LOCKED):
            return None
        m = market.load(self.fed, self.market_offer, garage_level=profile.get_garage_level(self.state))
        used = m.get('refreshes', 0)
        if used >= len(market.REFRESH_TOKENS):
            log('legend store: no refreshes left today')
            return None
        price = market.REFRESH_TOKENS[used]
        tokens = profile.get_balance(self.state, CURRENCY_TOKENS)
        if tokens < price:
            log('legend store: refresh costs %d tokens, the player has %d' % (price, tokens))
            return None
        profile.set_balance(self.state, CURRENCY_TOKENS, tokens - price)
        m['slots'] = self.market_offer(); m['refreshes'] = used + 1
        market.save(self.fed, m)
        self.market = m
        log('legend store refreshed for %d tokens (%d of %d today)' % (price, used + 1, len(market.REFRESH_TOKENS)))
        return reactions.updates(market.slots_reaction(m), market.refreshes_reaction(used, used + 1),
                                 reactions.wallet_balance(CURRENCY_TOKENS, tokens, tokens - price))

    def act_BlackMarketBuy(self, r):
        """Legend Store purchase.  params: u8 slot, the slot's item, u8 amount, u32 currency, u32 unit price
        (read as u32 amount before: with currency 1/2 that gave 257/513 and the whole stock was sold)"""
        slot = r.u8()
        try:
            market.skip_item(r)
            amount = max(1, r.u8())
        except (ValueError, struct.error) as e:
            log('BlackMarketBuy: unexpected params (%s): %s' % (e, r.d.hex()))
            amount = 1
        m = market.load(self.fed, self.market_offer)
        self.market = m
        if not 0 <= slot < len(m['slots']):
            return None
        sl = m['slots'][slot]
        if sl.get('item', [None])[0] == 'key':
            car_id = int(sl['item'][1])
            rec = profile.find_car(self.state, car_id)
            excluded = car_id in KEY_STORE_EXCLUDED_CARS
            already_owned = rec is not None and (
                self.state[rec + profile.CAR_OWNED] or
                self.state[rec + profile.CAR_UNLOCK_ITEM_OWNED])
            if excluded or already_owned:
                self._sanitize_market_key_slot(m)
                why = 'excluded from key pool' if excluded else 'already owned'
                log('legend store: blocked stale key purchase for car %d (%s) in slot %d' % (car_id, why, slot))
                return reactions.updates(market.slots_reaction(m))
        amount = min(amount, sl['remaining'])
        price = sl['price'] * amount
        have = profile.get_balance(self.state, sl['currency'])
        if amount < 1 or have < price:
            log('legend store: slot %d not buyable (left %d, price %d of currency %d, the player has %d)' % (
                slot, sl['remaining'], price, sl['currency'], have))
            return None
        profile.set_balance(self.state, sl['currency'], have - price)
        old = sl['remaining']; sl['remaining'] = old - amount
        market.save(self.fed, m)
        item = sl['item']
        if item[0] == 'key':
            old_key, new_key, created = profile.give_car_key(self.state, item[1])
            # Sync the profile flag and explicitly notify the client that this car's unlock item was obtained.
            # car_ready_to_unlock is the known inventory reaction; it does not unlock/own the car by itself.
            kids = [reactions.car_ready_to_unlock(item[1])]
            if created:
                kids.append(reactions.car_tiers(item[1], 0, 1, 0))
            log('  + car key for car %d (%d -> %d; car record created=%s)' % (item[1], old_key, new_key, created))
        elif item[0] == 'bp':
            kids = self.give([{'kind': gachadb.BLUEPRINTS, 'id': item[1], 'amount': amount}])
        elif item[0] == 'epic':
            n = profile.get_epic_parts(self.state, item[1])
            profile.set_epic_parts(self.state, item[1], n + amount)
            kids = [bytes([reactions.SYS_INVENTORY, 0x20, 2]) + struct.pack('<III', item[1], n, n + amount)]
        else:
            kids = self.give([{'kind': gachadb.PART, 'stat': item[1], 'class': item[2], 'amount': amount}])
        log('legend store: slot %d (%s) x%d for %d of currency %d' % (slot, item, amount, price, sl['currency']))
        return reactions.forest((market.slot_amount_reaction(slot, old, sl['remaining']), [(k, []) for k in kids]),
                                (reactions.wallet_balance(sl['currency'], have, have - price), []),
                                *[(x, []) for x in self.daily_progress(self.TASK_LEGEND_STORE)])

    def act_ClaimSatelliteReward(self, r):
        event = r.u32()
        # Validate a pack reward before career.claim_satellite marks its node as claimed.
        db_event = careerdb.load()['events'].get(event)
        satellite = db_event[1].get('satellite') if db_event else None
        if satellite and satellite[0] == 9 and not gachadb.pack_by_id(satellite[1]):
            log('career satellite claim refused: pack %d is missing from the GDB; reward state left claimable' % satellite[1])
            return None
        rs = career.claim_satellite(self.state, event, log)
        if not rs:
            return None
        roots = []
        for x in rs:
            if isinstance(x, tuple):               # ('pack', gacha id, amount): use actual career-pack GDB pool
                node = self.pack_node(x[1], x[2])
                if node:
                    roots.append(node)
            else:
                roots.append((x, []))
        return reactions.forest(*roots)

    def act_MiscellaneousSetUserAgeAndGender(self, r):
        age = r.u8(); gender = r.u32()
        profile.set_age(self.state, age, gender)
        return None

    async def on_login(self, r):
        version = r.string(); db_rev = r.u64(); client_id = r.string(); dc = r.string(); user_token = r.string()
        cred = r.string()
        device_id = r.string(); model = r.string(); country = r.string(); language = r.string()
        self.fed = cred.split(':', 1)[-1]
        log('[LEGENDPASS:BUILD] %s' % LEGENDPASS_BUILD)
        # Hold one immutable season instant across login config, profile block, and calendar DB.
        self._login_rotation_now = int(time.time())
        season_v14.pin_login_rotation(self._login_rotation_now)
        self._login_rotation_pinned = True
        log('[LEGENDPASS:R59.2.1_SNAPSHOT] pinned now=%d event=%s season=%s window=%d..%d' %
            (self._login_rotation_now, season_v14.EVENT_ID, season_v14.SEASON_NAME,
             season_v14.SEASON_START_TS, season_v14.SEASON_END_TS))
        self.state, self.save_path = load_state(self.fed, country, language)
        # R59.2: recover a just-saved auto-claim before migrations can change the profile hash.
        self._recover_legendpass_autoclaim_journal()
        profile.init_vault(self.state)
        career.migrate(self.state)
        flags_for_gate = profile.read_career(self.state)['flags']
        settings_mode = load_settings()['mode']
        self._legendpass_available = bool(legendpass_enabled() and season_v14.season_is_active() and
                                          (settings_mode != 'normal' or flags_for_gate >= career.UNLOCK_SHOP_FLAGS))
        # Expired-season rewards are applied directly to the profile; the active season's
        # purchase/XP state is intentionally left untouched.
        self._auto_claim_completed_seasons_on_login()
        log('LogInRequest version=%s db=%016x client=%s dc=%s userToken=%s cred=%s' % (version, db_rev, client_id, dc, user_token, cred))
        log('[LEGENDPASS:R9] login gate flags=%d required=%d mode=%s available=%r' %
            (flags_for_gate, career.UNLOCK_SHOP_FLAGS, settings_mode, self._legendpass_available))
        log_legendpass_diag('login-request')
        w = Writer()
        w.u8(0)                       # server message 0 = LogInResponse
        w.u8(0)                       # result.which: 0 = payload (LogInResult), 1 = error{what, code}
        w.string(str(uuid.uuid4()))   # user_session_id
        w.string('1')                 # revision
        w.u32(1)                      # last_action_response_params.next_action_id
        w.u32(0)                      #                            .last_committed_action_id
        w.u64(int(time.time()))       #                            .server_time
        w.u32(0)                      # last_server_action_seq
        # everything below is zero-filled for now: login_reactions (empty), config_data (empty blob),
        # server_dbs (2 x absent), server_syslog_ident "", build_id "", 4 flags, user state
        login_reactions_at = len(w.b)   # login_reactions: filled in below, once the profile is loaded
        config_blob = load_client_config(include_legend_pass=self._legendpass_available)
        log('LOGIN_DIAG config bytes=%d sha256=%s' % (len(config_blob), hashlib.sha256(config_blob).hexdigest()))
        write_versioned_blob(w, config_blob)   # config_data
        # server_dbs: 2 x optional blob.  Without a pushed game DB the client dereferences a null DB.
        for slot in range(2):
            data = load_gamedata(DB_FILES[slot], state=self.state) if DB_FILES[slot] else None
            if data:
                log('LOGIN_DIAG db slot=%d bytes=%d sha256=%s' % (slot, len(data), hashlib.sha256(data).hexdigest()))
                w.u8(1); write_versioned_blob(w, data)
            else:
                w.u8(0)
        w.string('')                  # server_syslog_ident
        w.string('')                  # build_id
        w.u8(0).u8(0).u8(0).u8(0)     # did_maintenance_free_refill, remind_new_garage_level_UPD8,
        #                               is_client_reload_needed, is_vip_player
        # state: the stored profile (already contains the _@sig/_@ver wrapper); trailing zeros are harmless
        # and let the tolerant deserializer default anything a short/old blob does not cover.
        # Profile was preloaded before client config serialization so the career-flag gate can
        # control whether this account receives Legend Pass participation and season data.
        # Clean stale/forged QA Showroom state. Real BMW i8 event ID 0 is preserved.
        self.vault_removed_fake_i8_slots = []
        try:
            events_db = vaultdb.load_events()
            removed_ids = {5, 12}
            for slot in list(profile.get_vault_slots(self.state)):
                ev_id0 = int(slot['event_id'])
                car_id0 = int((events_db.get(ev_id0) or {}).get('car_id') or 0)
                if ev_id0 in (5, 12) or (car_id0 == 138 and ev_id0 != 0):
                    slot_id, ev_id = profile.remove_vault_slot(self.state, int(slot['slot_id']))
                    ev_id = int(ev_id or ev_id0)
                    self.vault_removed_fake_i8_slots.append((int(slot_id), ev_id))
                    removed_ids.add(ev_id)
                    log('repair: removed QA/duplicate BMW i8 Showroom event=%d from slot=%d' % (ev_id, int(slot_id)))
            vd = self.load_vault()
            evmap = vd.setdefault('events', {})
            changed = False
            for bad_id in removed_ids:
                if str(bad_id) in evmap:
                    evmap.pop(str(bad_id), None); changed = True
            if isinstance(vd.get('accomplished_events'), list):
                kept = [x for x in vd['accomplished_events'] if int(x) not in removed_ids]
                if kept != vd['accomplished_events']:
                    vd['accomplished_events'] = kept; changed = True
            if changed or self.vault_removed_fake_i8_slots:
                self.save_vault(vd)
                self.save()
        except Exception as e:
            log('repair: could not remove fake QA/CRISTIAN Showroom slot: %s' % e)
        # Protect against a stale client-side unlock being submitted for an i8 with too few blueprints.
        i8_id = 138
        i8 = profile.find_car(self.state, i8_id)
        i8_info = cardb.load().get(i8_id) or {}
        i8_unlock = int(i8_info.get('unlock') or 0)
        if i8 is not None and self.state[i8 + profile.CAR_OWNED]:
            total_bp = profile._u32(self.state, i8 + profile.CAR_BLUEPRINTS)
            has_key = bool(self.state[i8 + profile.CAR_UNLOCK_ITEM_OWNED])
            if i8_unlock > 0 and total_bp < i8_unlock and not has_key:
                self.state[i8 + profile.CAR_OWNED] = 0
                self.state[i8 + profile.CAR_UNLOCK_ITEM_OWNED] = 0
                self.state[i8 + profile.CAR_UNLOCKED_TIERS] = 1
                self.state[i8 + profile.CAR_UNLOCKED_LEVELS] = cardb.unlocked_levels(i8_id, 1)
                struct.pack_into('<I', self.state, i8 + profile.CAR_TIER_BLUEPRINTS,
                                 min(total_bp, max(0, i8_unlock - 1)))
                for stat in range(4):
                    self.state[i8 + profile.CAR_STATS + stat * 5] = 0
                log('repair: reverted accidental BMW i8 unlock; owned=false, blueprints=%d/%d' %
                    (min(total_bp, max(0, i8_unlock - 1)), i8_unlock))
        if profile.get_gdpr(self.state) is None and load_settings()['mode'] != 'normal':
            profile.set_gdpr(self.state, True)      # cheat profile: no permissions screen
        if profile.get_age(self.state)[0] < 0 and load_settings()['mode'] != 'normal':
            # a cheat profile skips the age screen; an unknown age (-1) makes the client treat the player as a
            # child (AgeRestricted): no name change, clubs, account login, news
            profile.set_age(self.state, ADULT_AGE, 0)
        profile.fix_daily_tasks(self.state)
        profile.fix_unowned_cars(self.state)
        if profile.get_u8(self.state, profile.OFF_TLE_BAD) == 1:     # repair, see profile.OFF_TLE_BAD
            profile.set_u8(self.state, profile.OFF_TLE_BAD, 0)
        profile.fix_contract_v1(self.state)
        gv = garage_value_total(self.state)          # earlier versions estimated the garage value
        stored_level = profile.get_garage_level(self.state)
        if gv is not None:
            # Never demote a garage because the local car-value table cannot score every owned car.
            # Keep the stored level's minimum cumulative value, then allow normal progression upward.
            floor_index = max(0, min(stored_level, len(GARAGE_LEVELS)) - 1)
            floor_value = GARAGE_LEVELS[floor_index]
            if gv < floor_value:
                log('garage recount %d is below stored level %d; preserving minimum value %d' % (gv, stored_level, floor_value))
                gv = floor_value
            if gv != profile.get_garage_value(self.state):
                log('garage value %d -> %d (recounted with the game DB values; level floor applied if needed)' % (profile.get_garage_value(self.state), gv))
                profile.set_garage_value(self.state, gv)
        lvl = max(stored_level, garage_level_for(profile.get_garage_value(self.state)))
        if lvl != stored_level:
            log('garage level %d -> %d' % (stored_level, lvl))
            profile.set_garage_level(self.state, lvl)
        for cid in profile.car_ids(self.state):          # upgrade levels allowed by the car's stars (from the game DB)
            v = profile.find_car(self.state, cid)
            n = cardb.unlocked_levels(cid, self.state[v + profile.CAR_UNLOCKED_TIERS])
            if n:
                self.state[v + profile.CAR_UNLOCKED_LEVELS] = n
        fixed = fix_blueprint_counts(self.state)
        if fixed:
            log('blueprint counters repaired for cars', fixed)
        missions.sync(self.state)                    # missions that follow the profile (cars, flags, levels)
        coins = 0                                     # blueprints of maxed cars left in the inventory -> trade coins
        for cid in profile.car_ids(self.state):
            info = cardb.load().get(cid) or {}
            v = profile.find_car(self.state, cid)
            have = struct.unpack_from('<I', self.state, v + profile.CAR_TIER_BLUEPRINTS)[0]
            if have and info.get('trade') and self.car_maxed(cid):
                total = struct.unpack_from('<I', self.state, v + profile.CAR_BLUEPRINTS)[0]
                struct.pack_into('<I', self.state, v + profile.CAR_TIER_BLUEPRINTS, 0)
                struct.pack_into('<I', self.state, v + profile.CAR_BLUEPRINTS, max(0, total - have))
                coins += info['trade'][0] * have
        if coins:
            profile.set_balance(self.state, self.CURRENCY_TRADE_COINS,
                                profile.get_balance(self.state, self.CURRENCY_TRADE_COINS) + coins)
            log('surplus blueprints of maxed cars -> %d trade coins' % coins)
        flag = os.path.join(HERE, 'data', 'reset_store_tutorial.txt')     # one-shot test switch
        if os.path.exists(flag):
            profile.set_tutorial(self.state, 20, 0)
            os.remove(flag)
            log('store tutorial reset for a test')
        flag = os.path.join(HERE, 'data', 'grant_tokens.txt')            # one-shot test switch: tokens to add
        if os.path.exists(flag):
            try:
                with open(flag) as f:
                    n = int(f.read().strip() or 0)
            except ValueError:
                n = 0
            os.remove(flag)
            profile.set_balance(self.state, CURRENCY_TOKENS, profile.get_balance(self.state, CURRENCY_TOKENS) + n)
            log('test: +%d tokens' % n)
        if load_settings()['mode'] == 'normal':
            career.apply_locks(self.state)          # retain the original career-flag gate for Showroom
        else:                                        # cheat profile: nothing is locked
            for off in (profile.OFF_GACHA_LOCKED, profile.OFF_BM_LOCKED, profile.OFF_MP_LOCKED,
                        profile.OFF_TLE_LOCKED, profile.OFF_VAULT_LOCKED):
                profile.set_u8(self.state, off, 0)
        if profile.get_tutorial(self.state, 21) != profile.TUTORIAL_DONE:    # BlackMarketFirstRefresh: refreshing
            profile.set_tutorial(self.state, 21, profile.TUTORIAL_DONE)      # the store is not implemented
        career.open_satellites(self.state)
        d = profile.daily_get(self.state)
        if d['reset'] < time.time():             # a new day: fresh daily tasks
            d.update(done=0, combo_claimed=0, tasks=[{'locked': t.get('locked', 0), 'claimed': 0, 'count': 0} for t in d['tasks']])
            profile.daily_set(self.state, d)
        career.sync_task_locks(self.state)
        profile.refresh_timers(self.state)
        # Remove blank non-owned rows from the earlier blanket-catalogue patch before the final unlock pass.
        cosmetic_records_removed = remove_empty_unowned_customization_records(self.state)
        if cosmetic_records_removed:
            log('customization cleanup: removed %d empty non-owned car record(s)' % cosmetic_records_removed)
        # Final pass immediately before serialization, after migrations and all profile repairs.
        customization_cars = unlock_customization(self.state)
        log('CUSTOMIZATION_UNLOCK_LEGACY cars=%d decals=1..999 per_car_catalog_parts=1 global_part_cleanup=1 races=9999' %
            customization_cars)
        for diagnostic_car in (STARTER_CAR,):
            v = profile.find_car(self.state, diagnostic_car)
            if v is not None:
                dp = v + profile.CAR_OWNED_DECALS_COUNT
                cp = v + profile.CAR_OWNED_CUSTOM_PARTS_COUNT
                locks = sum(self.state[v + profile.CAR_LOCKED_FLAGS:v + profile.CAR_LOCKED_FLAGS + 23])
                decal_n = profile._u32(self.state, dp)
                part_n = profile._u32(self.state, cp)
                decal_ids = list(struct.unpack_from('<%dI' % decal_n, self.state, dp + 4)) if decal_n else []
                part_ids = list(struct.unpack_from('<%dH' % part_n, self.state, cp + 4)) if part_n else []
                catalog_ids = list(cardb.custom_parts().get(int(diagnostic_car), ()))
                log('CUSTOMIZATION_DETAIL car=%d owned=%d decals=%d decal_ids=%s parts=%d part_ids=%s catalog_parts=%s lock_flag_sum=%d races=%s' %
                    (diagnostic_car, self.state[v + profile.CAR_OWNED], decal_n, decal_ids[:80], part_n, part_ids[:80], catalog_ids[:80], locks,
                     [profile.get_car_races(self.state, diagnostic_car, mode) for mode in profile.CAR_RACES]))
        try:
            self.pending = profile.ready_inventory_reactions(self.state)
            if self.pending:
                log('[GARAGE_READY_SYNC] queued %d persisted unlock/star-up prompt(s) for post-login delivery' %
                    len(self.pending))
        except Exception as exc:
            self.pending = []
            log('[GARAGE_READY_SYNC] skipped safely: %r' % (exc,))
        self.save()
        lr = reactions.EMPTY
        try:                                         # research switch: data/login_exp.txt = hex reactions
            with open(os.path.join(HERE, 'data', 'login_exp.txt')) as f:
                lr = reactions.updates(*[bytes.fromhex(x) for x in f.read().split()])
        except (OSError, ValueError):
            pass          # (the client does not apply login reactions to the profile: the legend store's goods go
            #                out with the first action of the session, see act_ClubWarsMarketRefresh)
        w.b[login_reactions_at:login_reactions_at] = lr
        state_blob = bytes(self.state_with_visuals())
        visuals_count = len(self.load_visuals())
        log('LOGIN_DIAG profile fed=%s bytes=%d sha256=%s visuals=%d' %
            (self.fed, len(state_blob), hashlib.sha256(state_blob).hexdigest(), visuals_count))
        w.raw(state_blob)
        w.raw(bytes(4096))
        response_blob = w.bytes()
        log('LOGIN_DIAG response bytes=%d sha256=%s' % (len(response_blob), hashlib.sha256(response_blob).hexdigest()))

        # Calendar delivery is independent from Legend Pass availability.  The latter controls only
        # whether the season-pass record is included; it must never gate unrelated Daily/TLE events.
        push = None
        push_summary = ''
        include_calendar_legend_pass = bool(getattr(self, '_legendpass_available', False))
        try:
            _tle_login_events = calendar_push.load_tle_events(self._login_rotation_now)
            _career_flags = profile.read_career(self.state)['flags']
            _tle_locked = bool(profile.get_u8(self.state, profile.OFF_TLE_LOCKED))
            log('[TLE_CALENDAR] login configured=%d ids=%r career_flags=%d tle_locked=%r LP_available=%r' %
                (len(_tle_login_events), [e['id'] for e in _tle_login_events], _career_flags,
                 _tle_locked, include_calendar_legend_pass))
        except Exception as _tle_diag_exc:
            log('[TLE_CALENDAR] login diagnostic failed: %r' % (_tle_diag_exc,))
        try:
            push, events = calendar_push.build_push(
                reactions.EMPTY, now=self._login_rotation_now,
                include_legend_pass=include_calendar_legend_pass, player_state=self.state)
            # R81 emitted the saved K2 in CalendarEventsLoaded, but the Android UI still
            # displayed 0/1 after login. Queue it for ProcessPendingSeshatTransactions,
            # whose response is a normal ActionResult and is explicitly polled by this client.
            self.tle_pending = list(calendar_push.saved_tle_progress_reactions(
                str(getattr(self, 'fed', '') or ''), self._login_rotation_now))
            if self.tle_pending:
                row_ids = calendar_push._preload_ids_from_node(self.tle_pending[0])
                log('[TLE_PRELOAD:R82] queued event=%s row_ids=%r for ProcessPendingSeshatTransactions; state-only, no reward roots' % (
                    calendar_push.TLE_EVENT_ID, row_ids))
            else:
                log('[TLE_PRELOAD:R82] no saved rows for current event=%s; no K2 queued' % calendar_push.TLE_EVENT_ID)
            if push:
                push_summary = ', '.join('%s (%d bytes, etag=%s)' %
                                          (e['id'], len(e['db']), e.get('etag', '-')) for e in events)
                log('[CALENDAR:R82] prepared bytes=%d legendpass=%r events=%s' %
                    (len(push), include_calendar_legend_pass, push_summary))
            else:
                log('[CALENDAR:R60] no calendar events to send (legendpass=%r)' %
                    include_calendar_legend_pass)
        except Exception as exc:
            self.tle_pending = []
            log('[CALENDAR:R82] push/preload FAILED during login preparation: %r' % (exc,))

        log_legendpass_diag('login-response-prepared')
        # The active season can rotate after this point, but both payloads are already frozen.
        self._release_login_rotation_snapshot()
        await self.conn.send(response_blob)
        log('LogInResponse sent (%d bytes)' % len(response_blob))
        if push:
            await self.send(push, 'CalendarEventsLoaded additive events: ' + push_summary)
            log('[CALENDAR:R60] push sent bytes=%d legendpass=%r events=%s' %
                (len(push), include_calendar_legend_pass, push_summary))



DEFAULT_SETTINGS = {
    'mode': 'normal',       # 'normal' = a real new game, 'cheat' = everything below under "cheat" applies
    'name': 'Player',       # player name shown in the profile
    'age': None,            # null = the game asks for the age on the first start
    'skip_tutorial': False,  # normal mode: true = start after the tutorial with the starter car owned
    'language': '',         # two letters, '' = by country
    'control': '',          # control mode of a new profile: 'manual' / 'touchdrive'; '' = manual on PC, touchdrive on Android
    'start_credits': 5000, 'start_tokens': 50,     # normal mode: what a new profile starts with
    'cheat': {
        'cars': 'all',          # 'all', 'starter' or a list of car ids
        'car_stars': 1,
        'credits': 99999999, 'tokens': 999999, 'other_currencies': 99999,
        'career': 'all',        # 'all' = every chapter/season/event is open, 'complete' = also finished with all flags
        'cars_max': False,      # true = every car with all its stars, upgrade levels and import parts
    },
}
CURRENCY_CREDITS, CURRENCY_TOKENS = 0, 1
STARTER_CAR = 37            # Mitsubishi Lancer Evolution: the car the tutorial gives
STARTER_GARAGE_VALUE = 1911  # see garage_value_of()


def load_settings():
    """a9emu/settings.json (created on first use), read when a new profile is made"""
    path = os.path.join(HERE, 'settings.json')
    cfg = json.loads(json.dumps(DEFAULT_SETTINGS))
    try:
        with open(path, encoding='utf-8-sig') as f:
            user = json.load(f)
        for k, v in user.items():
            if k == 'cheat' and isinstance(v, dict):
                cfg['cheat'].update(v)
            elif k in cfg:
                cfg[k] = v
    except OSError:
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
    except ValueError as e:
        log('settings.json is broken, using defaults:', e)
    return cfg


# Garage value each level costs on top of the previous one (table in A9-business.gdb at 0x4168): level 2 needs
# 4000, level 3 another 8000 (12000 in all), level 4 another 20000 ...  The client shows "value - total of the
# current level"; treating the table as totals gave levels too early and a negative (garbage) progress.
GARAGE_LEVEL_STEPS = [0, 4000, 8000, 20000, 40000, 80000, 100000, 150000, 250000, 400000, 600000, 1000000, 1500000,
                      2000000, 2500000, 3000000, 3500000, 4000000, 5000000]
GARAGE_LEVELS = [sum(GARAGE_LEVEL_STEPS[:i + 1]) for i in range(len(GARAGE_LEVEL_STEPS))]


GARAGE_MAX_LEVEL = 18           # native game default; overridden by the optional 60-level extension
try:
    import garage60
    if garage60.enabled():
        GARAGE_LEVEL_STEPS = garage60.steps()
        GARAGE_LEVELS = [sum(GARAGE_LEVEL_STEPS[:i + 1]) for i in range(len(GARAGE_LEVEL_STEPS))]
        GARAGE_MAX_LEVEL = garage60.LEVELS
except Exception as exc:
    log('[GARAGE60] level extension disabled safely: %r' % (exc,))


def garage_level_for(value):
    return min(GARAGE_MAX_LEVEL, max(1, sum(1 for t in GARAGE_LEVELS if value >= t)))


# Garage value a car adds.  The client computes it itself (it showed +2120 for the BMW Z4, rank 518) and the
# formula is not known: values are scaled from that one sample by the car's 1-star rank.
CAR_RANK_1STAR = {37: 467, 10: 518}


def fix_blueprint_counts(state):
    """The client shows the progress to the next star as  all blueprints ever received - what the unlock and the
    stars already cost.  Keep both counters of an owned car in that relation (the starter car never "paid" its
    unlock, and older versions dropped the blueprints left over after an unlock)."""
    fixed = []
    for cid in profile.car_ids(state):
        v = profile.find_car(state, cid)
        info = cardb.load().get(cid)
        if not info or not state[v + profile.CAR_OWNED]:
            continue
        stars = max(1, state[v + profile.CAR_UNLOCKED_TIERS])
        used = info['unlock'] + sum(info['bp'][1:stars])
        total = struct.unpack_from('<I', state, v + profile.CAR_BLUEPRINTS)[0]
        tier = struct.unpack_from('<I', state, v + profile.CAR_TIER_BLUEPRINTS)[0]
        if total < used + tier:
            struct.pack_into('<I', state, v + profile.CAR_BLUEPRINTS, used + tier); fixed.append(cid)
        elif total > used + tier:
            struct.pack_into('<I', state, v + profile.CAR_TIER_BLUEPRINTS, total - used); fixed.append(cid)
    return fixed


def garage_value_for_rank(max_rank):
    """fallback for cars whose record could not be read: a cube of the best rank, fitted to two samples"""
    return round(2120 * (max_rank / 793.0) ** 3)


def blueprint_value(car, blueprints):
    """garage value of blueprints spent on a car (unlock or star up); the client rounds down"""
    info = cardb.load().get(car) or {}
    if info.get('value'):
        return int(info['value']['bp'] * blueprints)
    return None


def garage_value_of(car):
    """garage value the unlock of a car gives"""
    info = cardb.load().get(car) or {}
    v = blueprint_value(car, info.get('unlock') or 0)
    if v:
        return v
    rank = cardb.max_rank(car, 1)
    return garage_value_for_rank(rank) if rank else round(CAR_RANK_1STAR.get(car, 500) * 2120 / 518)


def garage_value_total(state):
    """the whole garage value from what the profile owns: unlocks, stars, upgrade levels, installed parts.
    """
    total = 0.0
    for cid in profile.car_ids(state):
        v = profile.find_car(state, cid)
        if not state[v + profile.CAR_OWNED]:
            continue
        info = cardb.load().get(cid)
        if not info or not info.get('value'):
            continue                    # a car the table does not know adds nothing
        val = info['value']
        stars = max(1, state[v + profile.CAR_UNLOCKED_TIERS])
        total += int(val['bp'] * info['unlock']) + sum(int(val['bp'] * n) for n in info['bp'][1:stars])
        for stat in range(4):
            for level in range(profile.get_stat_level(state, cid, stat)):
                lv = cardb.level_info(cid, level)
                total += round(lv['cost'] * val['credit']) if lv else 0
            for slot in profile.get_items(state, cid, stat):
                si = cardb.slot_info(cid, slot)
                total += int(val['parts'][si[2]]) if si else 0
    return int(total)


def max_car_spec(car):
    """car_record arguments of a fully upgraded car: all stars, every upgrade level, every import-part slot"""
    info = cardb.load().get(car)
    if not info:
        return {'stars': 1}
    levels = sum(len(t) for t in info['tiers'])
    items = [[], [], [], []]
    for t in info['tiers']:
        for lv in t:
            for stat, slots in enumerate(lv.get('slots', [])[:4]):
                items[stat] += [sid for sid, kind in slots]
    return {'stars': info['stars'], 'stat_levels': (levels,) * 4, 'items': items,
            'blueprints': info['unlock'] + sum(info['bp'][1:])}


def wanted_cars(v):
    if isinstance(v, list):
        return [int(x) for x in v] or [profile.STARTER_CAR]
    v = str(v).strip().lower()
    if v == 'starter':
        return [STARTER_CAR]
    if v == 'all':
        try:
            with open(os.path.join(HERE, 'gamedata', 'car_ids.json')) as f:
                return json.load(f)
        except OSError:
            return [profile.STARTER_CAR]
    return [int(x) for x in v.split(',') if x.strip().isdigit()] or [profile.STARTER_CAR]


_ALL_CUSTOM_PART_IDS = None


def all_known_custom_part_ids():
    """IDs of every customization part present in this server's current GDB."""
    global _ALL_CUSTOM_PART_IDS
    if _ALL_CUSTOM_PART_IDS is None:
        _ALL_CUSTOM_PART_IDS = sorted({int(part_id)
                                       for ids in cardb.custom_parts().values()
                                       for part_id in ids if 0 < int(part_id) <= 0xffff})
    return _ALL_CUSTOM_PART_IDS




def remove_empty_unowned_customization_records(data):
    # Only remove records with no ownership, no blueprint progress, and no unlock key.
    # These are the blank rows inserted by the previous all-catalogue patch; real progress is preserved.
    lay = profile.Layout(data)
    count_pos = lay.at(profile.OFF_CARS_COUNT)
    count = profile._u32(data, count_pos)
    start = count_pos + 4
    records = []
    removed = 0
    for key_pos, v in profile._walk_cars(data, start, count):
        end = key_pos + 4 + profile.car_len(data, v)
        owned = bool(data[v + profile.CAR_OWNED])
        total_bp = profile._u32(data, v + profile.CAR_BLUEPRINTS)
        tier_bp = profile._u32(data, v + profile.CAR_TIER_BLUEPRINTS)
        has_key = bool(data[v + profile.CAR_UNLOCK_ITEM_OWNED])
        if not owned and total_bp == 0 and tier_bp == 0 and not has_key:
            removed += 1
        else:
            records.append(bytes(data[key_pos:end]))
    if removed:
        data[:] = (data[:count_pos] + struct.pack('<I', len(records)) + b''.join(records)
                   + data[start + lay.cars_bytes:])
    return removed


def unlock_car_customization(data, car_id):
    """Unlock customization using the previously working client-compatible profile layout."""
    v = profile.find_car(data, car_id)
    if v is None:
        return False

    # The client treats zero as open for the 23 per-car customization section flags.
    data[v + profile.CAR_LOCKED_FLAGS:v + profile.CAR_LOCKED_FLAGS + 23] = bytes(23)

    # Keep the race counters used by the client customization gate at 9999; no career flags/rewards are granted.
    for mode in profile.CAR_RACES:
        if profile.get_car_races(data, car_id, mode) != 9999:
            profile.set_car_races(data, car_id, mode, 9999)

    # The working build uses the legacy client-compatible 1..999 decal-visual ownership range.
    # Do not shrink this to the 26 IDs that happen to occur in GDB reward pools: many selectable visuals
    # are present in the client catalog but not represented by those reward records.
    v = profile.find_car(data, car_id)
    dp = v + profile.CAR_OWNED_DECALS_COUNT
    decal_count = profile._u32(data, dp)
    existing_decals = {struct.unpack_from('<I', data, dp + 4 + 4 * i)[0]
                       for i in range(decal_count)}
    merged_decals = sorted(existing_decals | set(range(1, 1000)))
    if merged_decals != sorted(existing_decals):
        profile.set_decals(data, car_id, merged_decals)

    # Custom parts must remain car-specific. Clean foreign IDs introduced by the prior all-car global list,
    # retain pre-existing non-global entries, and add all parts cataloged for this exact car.
    v = profile.find_car(data, car_id)
    cp = v + profile.CAR_OWNED_CUSTOM_PARTS_COUNT
    part_count = profile._u32(data, cp)
    existing_parts = {struct.unpack_from('<H', data, cp + 4 + 2 * i)[0]
                       for i in range(part_count)}
    catalog_parts = set(int(x) for x in cardb.custom_parts().get(int(car_id), ()))
    foreign_global_parts = set(all_known_custom_part_ids()) - catalog_parts
    existing_parts.difference_update(foreign_global_parts)
    merged_parts = sorted(existing_parts | catalog_parts)
    if merged_parts != sorted(existing_parts) or part_count != len(merged_parts):
        profile.set_custom_parts(data, car_id, merged_parts)
    return True

def unlock_customization(data):
    """Unlock all car records already in the profile; newly bought cars are handled in BuyCar."""
    processed = 0
    for car_id in profile.car_ids(data):
        if unlock_car_customization(data, car_id):
            processed += 1
    return processed

def new_state(country, language):
    """A fresh profile.  normal mode: the state right after the tutorial - the tutorial car in the garage (the main
    menu crashes with an empty garage), first career season open, menu hints not seen yet.
    cheat mode: all cars, lots of money, whole career open."""
    cfg = load_settings()
    cheat = cfg['mode'] == 'cheat'
    spec = None
    if cheat:
        ch = cfg['cheat']
        cars = wanted_cars(ch['cars'])
        balances = {c: ch['other_currencies'] for c in (2, 4, 5, 7)}
        balances[CURRENCY_CREDITS] = ch['credits']; balances[CURRENCY_TOKENS] = ch['tokens']
        stars = ch['car_stars']
        if ch.get('cars_max'):
            spec = max_car_spec
    else:
        # a real first start: no car yet (the driving tutorial gives the blueprints of the starter car and the
        # game then unlocks it itself), tutorials not done, age and privacy screens not answered
        skip = bool(cfg.get('skip_tutorial'))
        cars = [STARTER_CAR] if skip else []
        balances = {CURRENCY_CREDITS: cfg['start_credits'], CURRENCY_TOKENS: cfg['start_tokens']}
        stars = 1
    data, lang = profile.build(country, cfg['language'] or language, tutorials_done=cheat or skip,
                               menu_tutorials_done=cheat,
                               cars=cars, name=cfg['name'], age=(cfg['age'] or ADULT_AGE) if cheat or skip else None,
                               balances=balances, car_stars=stars, car_spec=spec)
    data = bytearray(data)
    # Apply customization unlocks in normal and cheat modes alike. In a normal fresh
    # profile there may be no car record until the tutorial awards the first car; act_BuyCar
    # applies the same unlock immediately when that record is created.
    customization_cars = unlock_customization(data)
    if customization_cars:
        log('new profile customization unlock: %d car record(s), race counters=9999' % customization_cars)
    if cheat:
        if cfg['cheat']['career'] in ('all', 'complete'):
            profile.unlock_career(data)
        if cfg['cheat']['career'] == 'complete':
            log('career completed: %d flags' % career.complete_all(data))
    else:
        profile.write_career(data, career.initial())
        if skip:
            profile.set_garage_value(data, garage_value_of(STARTER_CAR))
            profile.set_gdpr(data, True)
    control = cfg.get('control') or ('touchdrive' if 'ANDROID_ROOT' in os.environ else 'manual')
    profile.set_control_mode(data, 0 if control == 'touchdrive' else 1)
    log('new %s profile: language %s, %d car(s)' % (cfg['mode'], lang, len(cars)))
    return bytes(data)


def load_state(fed, country='', language=''):
    """-> (profile blob as bytearray, path it is saved to or None).
    data/state_probe.bin (experiments, never saved) > data/save_<fed>.bin (the player's save, rewritten after
    every action that changes it) > a new profile built from settings.json.  Delete the save to start over."""
    data_dir = os.path.join(HERE, 'data')
    try:
        with open(os.path.join(data_dir, 'state_probe.bin'), 'rb') as f:
            data = f.read()
        log('state from state_probe.bin', len(data))
        return bytearray(data), None
    except OSError:
        pass
    path = os.path.join(data_dir, 'save_%s.bin' % fed)
    try:
        with open(path, 'rb') as f:
            data = f.read()
        profile.Layout(data)             # raises on a damaged file
        log('save loaded:', os.path.basename(path), len(data))
        return bytearray(data), path
    except OSError:
        pass
    except Exception as e:
        log('save %s is damaged (%r), kept as .bad' % (path, e))
        os.replace(path, path + '.bad')
    os.makedirs(data_dir, exist_ok=True)
    return bytearray(new_state(country, language)), path

# Add the separate Clash-market purchase action without replacing existing business handlers.
import clash_market; clash_market.install()
