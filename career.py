"""Career progression: the server side of CareerStartRace / CareerFinishRace.

Rules come from the game database (careerdb.py); the player's progress lives in the profile (profile.read_career /
write_career) and every change is mirrored to the client with career reactions (reactions.py).

  * an event gives one flag per goal; a goal is a list of conditions on the race result
  * an event opens when its season has collected `flags_needed` flags
  * a season opens when the event named in its requirement is completed (= its first goal is achieved)
  * a chapter opens together with its first season
States: 0 = locked, 1 = open (verified on the career screens).
"""
import struct
import careerdb, profile, reactions

LOCKED, OPEN, COMPLETED = 0, 1, 2      # event state 2: ALL its flags obtained (the client then says every
#                                        goal of the event is done)
CREDITS = 0
DAILY_TASK_FEATURES = {0: 'OFF_GACHA_LOCKED', 3: 'OFF_TLE_LOCKED', 4: 'OFF_MP_LOCKED'}   # task index -> feature lock
# time statistics of CareerFinishRace (7 x u32 microseconds): 0 race time, 1 nitro total, 2 nitro longest,
# 3 air total, 4 air longest, 5 drift total, 6 drift longest (read off logged races).  goal stat id -> index
TIME_STATS = {13: 1, 14: 3, 15: 0}
# counter goals.  Goal ids (the client's text switch, rva f37600): 0 stunts, 1 drift metres, 2 jumps, 3 wrecks
# ("no wreck" = at most 0), 4 perfect runs, 5 perfect nitros, 6 shockwaves, 7 flat spins (360), 8 flat spins in one
# stunt, 9 barrel rolls, 10 barrel rolls in one stunt, 11 takedowns, 12 nitro bottles.
# The 36 counters of CareerFinishRace are numbered differently (read off ~30 logged races): 0 stunts, 1 drift
# metres, 2 distance, 3 jumps, 4 wrecks, 5 perfect runs, 6 perfect nitros, 7 shockwaves, 8 flat spins, 9 double /
# 10 triple+ spins, 11 most spins in one stunt, 12..15 the same four for barrel rolls, 16 takedowns (17.. by
# kind), 32 nitro bottles (a guess: 31 is the other candidate).
# goal stat ids (from the user's flag texts): 1 drift metres, 2 jumps, 8 360 spins, 9 barrel rolls, 11 knockdowns,
# 12 nitro bottles (-> ints[31], counts up to ~40 a race; ints[32] stays small), 15 race time (TIME_STATS)
INT_STATS = {0: 0, 1: 1, 2: 3, 3: 4, 4: 5, 5: 6, 6: 7, 7: 8, 8: 11, 9: 12, 10: 15, 11: 16, 12: 31}
UNLOCK_TLE_FLAGS = 15        # daily events (the client's own lock text)
UNLOCK_VAULT_FLAGS = 50      # showroom (the client's own lock text)
UNLOCK_MP_FLAGS = 20         # multiplayer opens at 20 career flags
UNLOCK_SHOP_FLAGS = 5        # card packs open at 5 career flags (the client's own lock text); the legend
#                              shop is opened together with them - its real condition is not known
SAT_CLAIMABLE, SAT_CLAIMED = 2, 3      # satelliteRewardState: 2 verified (the node sends ClaimSatelliteReward), 3 is a guess


def initial():
    """career of a player who has just finished the tutorial: first season of the first chapter, first event(s)"""
    db = careerdb.load()
    chapter = min(db['chapters'], key=lambda c: c['order'])
    season = min(chapter['seasons'], key=lambda s: s['order'])
    c = {'flags': 0, 'seasons': {season['id']: [OPEN, 0]}, 'chapters': {chapter['id']: [OPEN, 0]}, 'events': {}}
    for e in season['events']:
        if e['flags_needed'] == 0:
            c['events'][e['id']] = [OPEN, [], None]
    return c


def _condition_met(cond, event, position, stats, car=None):
    kind = cond[0]
    if kind == 4:                       # driven with this car
        return car is not None and car == cond[1]
    if kind == 3:                       # driven with a car of this class
        import cardb
        return car is not None and (cardb.load().get(car) or {}).get('class') == cond[1]
    if kind == 0:                       # 1 = "win the race", 0 = "finish the race": the client picks its text
        # (STR_RACE_CONDITION_WIN_/FINISH_) from this byte alone; in a time attack the client words the same
        # goal "finish the race" (no rivals) - 0 is accepted too in case it reports no place there
        return position <= 1 if cond[1] else True
    if kind == 1:                       # finish at this position or better
        return position <= cond[1]
    if kind == 2:                       # race statistic compared with an amount: op 1 = at least, op 0 = at most
        stat_id, op, amount = cond[1], cond[2], cond[3]
        ints, times = stats if isinstance(stats, tuple) else (stats, ())
        if stat_id in TIME_STATS:       # goals in milliseconds, the client reports microseconds
            idx = TIME_STATS[stat_id]
            if idx >= len(times):
                return False
            value = times[idx] // 1000
        elif INT_STATS.get(stat_id, 99) < len(ints):
            value = ints[INT_STATS[stat_id]]
        else:
            return False
        return value >= amount if op else value <= amount
    return False




def _grant_part_reward(state, what, amount, log=lambda *a: None):
    """Apply one career's direct kind-5 import-part reward and return its inventory reaction.

    `what` is (form, part_stat_or_car_id, class_or_None): form 0 = uncommon, 1 = rare,
    2 = car-specific epic part. These values are decoded from the career GDB's compact
    fixed-point descriptor by careerdb._event().
    """
    form, item, car_class = what
    amount = int(amount)
    if amount <= 0:
        raise ValueError('career part reward has non-positive amount')
    if form == 0:
        stat = int(item)
        old = profile.get_parts(state, stat, None)
        new = old + amount
        profile.set_parts(state, stat, None, new)
        log('career: +%d uncommon import part(s): stat=%d (%d -> %d)' % (amount, stat, old, new))
        return reactions.upgrade_items(stat, None, old, new)
    if form == 1:
        stat = int(item); cls = int(car_class)
        old = profile.get_parts(state, stat, cls)
        new = old + amount
        profile.set_parts(state, stat, cls, new)
        log('career: +%d rare import part(s): stat=%d class=%d (%d -> %d)' %
            (amount, stat, cls, old, new))
        return reactions.upgrade_items(stat, cls, old, new)
    if form == 2:
        car = int(item)
        # Epic imports are stored inside a car record. Create a blank, not-owned record
        # when the player has not acquired the car yet; this does not grant blueprints or ownership.
        if profile.find_car(state, car) is None:
            profile.add_blueprints(state, car, 0)
            log('career: created non-owned car inventory record for epic import car=%d' % car)
        old = profile.get_epic_parts(state, car)
        new = old + amount
        profile.set_epic_parts(state, car, new)
        log('career: +%d epic import part(s) for car %d (%d -> %d)' % (amount, car, old, new))
        return bytes([reactions.SYS_INVENTORY, 0x20, 2]) + struct.pack('<III', car, old, new)
    raise ValueError('unsupported career part reward form=%d' % form)


def finish_race(state, event_id, position, stats, log=lambda *a: None, car=None, failed=False):
    """apply a finished race to the profile blob; returns the reactions for the client.  failed = the race was
    lost without a place (caught in a police chase): no flags, no credits"""
    shown = position
    if failed:
        position = 0xff
    db = careerdb.load()
    if event_id not in db['events']:
        log('career: event %d is not in the parsed database - nothing to do' % event_id)
        return []
    season_id, event = db['events'][event_id]
    season = db['seasons'][season_id]
    c = profile.read_career(state)
    was_completed = _completed(db, c, event_id)
    flag_rs, flag_kids, root_kids = [], [], []
    ev = c['events'].setdefault(event_id, [OPEN, [], None])
    gained = 0
    for flag in event['flags']:
        if flag['id'] in ev[1]:
            continue
        if not failed and all(_condition_met(cd, event, position, stats, car) for cd in flag['conditions']):
            ev[1].append(flag['id']); gained += 1
            flag_rs.append(reactions.career_event_flag(event_id, flag['id'], True))
    log('career: event %d position %d -> %d new flag(s), event has %d/%d' % (
        event_id, position, gained, len(ev[1]), len(event['flags'])))
    if gained:
        s = c['seasons'].setdefault(season_id, [OPEN, 0])
        flag_kids.append(reactions.career_season_flags(season_id, s[1], s[1] + gained)); s[1] += gained
        ch = c['chapters'].setdefault(season['chapter'], [OPEN, 0])
        flag_kids.append(reactions.career_chapter_flags(season['chapter'], ch[1], ch[1] + gained)); ch[1] += gained
        flag_kids.append(reactions.career_flags(c['flags'], c['flags'] + gained)); c['flags'] += gained
        if c['flags'] >= UNLOCK_SHOP_FLAGS:
            if profile.get_u8(state, profile.OFF_GACHA_LOCKED):
                profile.set_u8(state, profile.OFF_GACHA_LOCKED, 0)
                flag_kids.append(reactions.gacha_locked(True, False))
                flag_kids.append(_unlock_task(state, 0))
            if profile.get_u8(state, profile.OFF_BM_LOCKED):
                profile.set_u8(state, profile.OFF_BM_LOCKED, 0)
                flag_kids.append(reactions.black_market_locked(True, False))
        if s[0] == OPEN and _season_done(season, s[1]):
            s[0] = COMPLETED
            flag_kids.append(reactions.career_season_state(season_id, OPEN, COMPLETED))
            log('career: season %d completed' % season_id)
        if c['flags'] >= UNLOCK_TLE_FLAGS and profile.get_u8(state, profile.OFF_TLE_LOCKED):
            profile.set_u8(state, profile.OFF_TLE_LOCKED, 0)
            flag_kids.append(reactions.tle_locked(True, False))
            flag_kids.append(_unlock_task(state, 3))
        if c['flags'] >= UNLOCK_VAULT_FLAGS and profile.get_u8(state, profile.OFF_VAULT_LOCKED):
            profile.set_u8(state, profile.OFF_VAULT_LOCKED, 0)     # no reaction known: visible after a restart
        if c['flags'] >= UNLOCK_MP_FLAGS and profile.get_u8(state, profile.OFF_MP_LOCKED):
            profile.set_u8(state, profile.OFF_MP_LOCKED, 0)
            flag_kids.append(reactions.multiplayer_locked(True, False))
            flag_kids.append(_unlock_task(state, 4))
        # events of this season that now have enough flags
        for e in season['events']:
            if e['id'] not in c['events'] and e['flags_needed'] <= s[1]:
                c['events'][e['id']] = [OPEN, [], None]
                flag_kids.append(reactions.career_event_state(e['id'], LOCKED, OPEN))
    flag_kids += _open_seasons(db, c)
    profile.write_career(state, c)
    result = reactions.career_race_result(event_id, shown, not failed, was_completed)
    if ev[0] != COMPLETED and _all_flags(event, ev):
        root_kids.append(reactions.career_event_state(event_id, ev[0], COMPLETED))
        ev[0] = COMPLETED
        profile.write_career(state, c)
    # rewards: credits for the place, the event's blueprints on the first completion
    # User-requested career economy adjustment: triple race-place credits only.
    # Token/currency rewards for first completion and other reward types stay unchanged.
    credits = event['credits'][position - 1] if 1 <= position <= len(event['credits']) else 0
    credits *= 5
    if credits:
        old = profile.get_balance(state, CREDITS)
        profile.set_balance(state, CREDITS, old + credits)
        root_kids.append(reactions.wallet_balance(CREDITS, old, old + credits))
    if not was_completed and _completed(db, c, event_id) and event.get('blueprints'):
        car, amount = event['blueprints']
        o, n, to, tn, created = profile.give_blueprints(state, car, amount)
        flag_kids.append(reactions.car_blueprints(car, o, n, to, tn))
        if created:
            flag_kids.append(reactions.car_tiers(car, 0, 1, n))
        flag_kids += profile.ready_reactions(state, car, to, tn)
        log('career: reward %d blueprint(s) of car %d' % (amount, car))
    first = event.get('first')                   # other first-completion rewards: currency, a card pack
    if first and not was_completed and _completed(db, c, event_id):
        kind, what, amount = first
        if kind == 2:
            amount *= 4
            old = profile.get_balance(state, what)
            profile.set_balance(state, what, old + amount)
            flag_kids.append(reactions.wallet_balance(what, old, old + amount))
        elif kind == 9:
            flag_kids.append(('pack', what, amount))  # opened by the caller (business.py), like the satellite packs
        elif kind == 5:
            flag_kids.append(_grant_part_reward(state, what, amount, log))
        log('career: first-completion reward kind %d (%r x %d)' % (kind, what, amount))
    flag_kids += open_satellites(state)
    log('career: %d credits' % credits)
    # tree for the end-of-race screens: result -> {position credits, flag -> {flag bonus, what the flag brought}}
    kids = [(r, []) for r in root_kids]
    # Triple the credit bonus paid for each newly earned career flag; do not multiply tokens.
    bonus = event.get('flag_bonus', 0) * 5
    for i, fr in enumerate(flag_rs):
        sub = [(r, []) for r in flag_kids] if i == 0 else []
        if bonus:
            old = profile.get_balance(state, CREDITS)
            profile.set_balance(state, CREDITS, old + bonus)
            sub.insert(0, (reactions.wallet_balance(CREDITS, old, old + bonus), []))
        kids.append((fr, sub))
    if not flag_rs:
        kids += [(r, []) for r in flag_kids]
    if flag_rs and bonus:
        log('career: flag bonus %d x %d' % (bonus, len(flag_rs)))
    return (result, kids)


def open_satellites(state):
    """the extra reward node of an event can be taken as soon as the event is open"""
    db = careerdb.load()
    c = profile.read_career(state)
    out = []
    for eid, ev in c['events'].items():
        if ev[0] >= OPEN and ev[2] is None and eid in db['events'] and db['events'][eid][1].get('satellite'):
            ev[2] = SAT_CLAIMABLE
            out.append(reactions.career_event_satellite_reward(eid, 0, SAT_CLAIMABLE))
    if out:
        profile.write_career(state, c)
    return out


def claim_satellite(state, event_id, log=lambda *a: None):
    db = careerdb.load()
    c = profile.read_career(state)
    ev = c['events'].get(event_id)
    if not ev or ev[2] != SAT_CLAIMABLE or event_id not in db['events']:
        log('career: satellite reward of event %d is not claimable (%r)' % (event_id, ev))
        return []
    kind, what, amount = db['events'][event_id][1]['satellite']
    if kind == 2:
        amount *= 4
    ev[2] = SAT_CLAIMED
    profile.write_career(state, c)
    done = reactions.career_event_satellite_reward(event_id, SAT_CLAIMABLE, SAT_CLAIMED)
    if kind == 2:
        old = profile.get_balance(state, what)
        profile.set_balance(state, what, old + amount)
        log('career: satellite reward of event %d: +%d of currency %d' % (event_id, amount, what))
        return [done, reactions.wallet_balance(what, old, old + amount)]
    if kind == 0:
        o, n, to, tn, created = profile.give_blueprints(state, what, amount)
        log('career: satellite reward of event %d: +%d blueprint(s) of car %d' % (event_id, amount, what))
        return ([done, reactions.car_blueprints(what, o, n, to, tn)] + ([reactions.car_tiers(what, 0, 1, n)] if created else [])
                + profile.ready_reactions(state, what, to, tn))
    log('career: satellite reward of event %d: kind %d (%d x %d) is handled by the caller' % (event_id, kind, what, amount))
    return [done, ('pack', what, amount)] if kind == 9 else [done]


def _all_flags(event, ev):
    flags = [f['id'] for f in event['flags']]
    return bool(flags) and all(f in ev[1] for f in flags)


def _completed(db, c, event_id):
    """an event counts as completed when its finishing-position goal is achieved (it is not always the first goal
    in the list); events without such a goal: any goal"""
    if event_id not in c['events'] or event_id not in db['events']:
        return False
    flags = db['events'][event_id][1]['flags']
    got = c['events'][event_id][1]
    if not got:
        return False
    main = [f['id'] for f in flags if all(cd[0] in (0, 1) for cd in f['conditions'])]
    return any(i in got for i in main) if main else True


def _open_seasons(db, c):
    out = []
    for season in db['seasons'].values():
        if season['id'] in c['seasons'] or not season['requires']:
            continue
        if all(_completed(db, c, ev) for ev, _ in season['requires']):
            c['seasons'][season['id']] = [OPEN, 0]
            out.append(reactions.career_season_state(season['id'], LOCKED, OPEN))
            if season['chapter'] not in c['chapters']:
                c['chapters'][season['chapter']] = [OPEN, 0]
                out.append(reactions.career_chapter_state(season['chapter'], LOCKED, OPEN))
            for e in season['events']:
                if e['id'] not in c['events'] and e['flags_needed'] == 0:
                    c['events'][e['id']] = [OPEN, [], None]
                    out.append(reactions.career_event_state(e['id'], LOCKED, OPEN))
            if not season['events']:            # season the parser could not read: nothing can open its events
                pass
    return out


def _unlock_task(state, task):
    d = profile.daily_get(state)
    d['tasks'][task]['locked'] = 0
    profile.daily_set(state, d)
    return reactions.daily_task_unlocked(task)


def _season_done(season, flags):
    """all flags of the season collected (only for seasons whose events were all read from the DB)"""
    if len(season['events']) != season.get('n_events') or not all(e['flags'] for e in season['events']):
        return False
    return flags >= sum(len(e['flags']) for e in season['events'])


def migrate(state):
    """saves from before event state 2 existed: completed events still marked as merely open"""
    db = careerdb.load()
    c = profile.read_career(state)
    n = 0
    owed = []
    for eid, ev in c['events'].items():
        if eid not in db['events']:
            continue
        done = _all_flags(db['events'][eid][1], ev)
        if ev[0] == COMPLETED and not done:            # earlier versions: "completed" already with the main goal
            ev[0] = OPEN; n += 1
        elif ev[0] == OPEN and done:
            ev[0] = COMPLETED; n += 1
    if _open_seasons(db, c):
        n += 1
    for sid, sv in c['seasons'].items():
        if sv[0] == OPEN and sid in db['seasons'] and _season_done(db['seasons'][sid], sv[1]):
            sv[0] = COMPLETED; n += 1
    if n:
        profile.write_career(state, c)
    for car, amount in owed:
        profile.add_blueprints(state, car, amount)
    return n


def apply_locks(state):
    """login-time: shops locked until enough career flags (normal mode only)"""
    locked = 1 if profile.read_career(state)['flags'] < UNLOCK_SHOP_FLAGS else 0
    profile.set_u8(state, profile.OFF_GACHA_LOCKED, locked)
    profile.set_u8(state, profile.OFF_BM_LOCKED, locked)
    profile.set_u8(state, profile.OFF_MP_LOCKED, 1 if profile.read_career(state)['flags'] < UNLOCK_MP_FLAGS else 0)
    flags = profile.read_career(state)['flags']
    d = profile.daily_get(state)
    for task, off in DAILY_TASK_FEATURES.items():
        d['tasks'][task]['locked'] = 0          # set below, once the feature locks are final
    profile.daily_set(state, d)
    profile.set_u8(state, profile.OFF_TLE_LOCKED, 1 if flags < UNLOCK_TLE_FLAGS else 0)
    profile.set_u8(state, profile.OFF_VAULT_LOCKED, 1 if flags < UNLOCK_VAULT_FLAGS else 0)


def sync_task_locks(state):
    """daily-task rows are locked while their feature is"""
    d = profile.daily_get(state)
    for task, off in DAILY_TASK_FEATURES.items():
        d['tasks'][task]['locked'] = 1 if profile.get_u8(state, getattr(profile, off)) else 0
    profile.daily_set(state, d)


def complete_all(state):
    """cheat profile: every event finished with all its flags, satellite rewards taken, seasons completed.
    Events the DB parser could not read stay merely open."""
    db = careerdb.load()
    c = profile.read_career(state)
    total = 0
    per_chapter = {}
    for sid, season in db['seasons'].items():
        n = 0
        for e in season['events']:
            flags = [f['id'] for f in e['flags']]
            c['events'][e['id']] = [COMPLETED if flags else OPEN, flags, SAT_CLAIMED if e.get('satellite') else None]
            n += len(flags)
        st = COMPLETED if _season_done(season, n) else OPEN
        c['seasons'][sid] = [st, n]
        per_chapter[season['chapter']] = per_chapter.get(season['chapter'], 0) + n
        total += n
    for ch, n in per_chapter.items():
        c['chapters'][ch] = [c['chapters'].get(ch, [OPEN, 0])[0] or OPEN, n]
    c['flags'] = total
    profile.write_career(state, c)
    return total
