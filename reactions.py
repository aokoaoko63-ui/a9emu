"""Reactions: how an ActionResult tells the client what changed in the profile.

    updates = { m_statusUpdates: u32 count + nodes, m_rootReactions: u32 count + u32 node indices }
    node    = reaction, u32 count + u32 indices of its child nodes
    The client applies every node to its profile, but the UI (reward screens) only walks the roots.
    reaction = u8 system, u8 kind, fields                   (fields in the order given here)

System numbers are the reaction variant's alternatives (alphabetical system order, not the profile order):
0 blackMarket, 1 bonusPass, 2 career, 3 championship, 5 club, 6 clubWars, 7 dailyTasks, 8 gacha, 10 inbox,
11 inventory, 12 legendFund, 13 miscellaneous, 18 playerStats.  Field lists come from the client's
deserializer (tools: des.py on rva 2edcdd0); the client applies a reaction to its own copy of the profile.
"""
import struct

SYS_CAREER, SYS_INVENTORY, SYS_MISC, SYS_PLAYER_STATS = 2, 11, 13, 18

SYS_VAULT = 28
SYS_CAREER, SYS_INVENTORY, SYS_MISC, SYS_PLAYER_STATS = 2, 11, 13, 18

def _u16(v):
    return int(v).to_bytes(2, 'little')

def _u32(v):
    return int(v).to_bytes(4, 'little')

def _u64(v):
    return int(v).to_bytes(8, 'little')

def vault_tickets(old_tickets, new_tickets, refill_time, reason=0):
    return bytes([SYS_VAULT, 0]) + _u32(reason) + _u32(0) + _u64(refill_time) + _u32(old_tickets) + _u32(new_tickets)

def vault_occupy_slot(slot_id, event_id, timestamp):
    return bytes([SYS_VAULT, 1]) + _u16(slot_id) + _u32(event_id) + _u64(timestamp)

def vault_deoccupy_slot(slot_id, event_id=0):
    return bytes([SYS_VAULT, 2]) + _u16(slot_id) + _u32(event_id)

def vault_locked(old, new):
    return bytes([SYS_VAULT, 4, 1 if old else 0, 1 if new else 0])

def vault_event_start(event_id, timestamp, duration_minutes=10080):
    return bytes([SYS_VAULT, 5]) + _u32(event_id) + _u64(timestamp) + _u32(duration_minutes)

def vault_stage_conditions(event_id, stage_id, cond_indices):
    out = bytes([SYS_VAULT, 6]) + _u32(event_id) + _u32(stage_id) + _u32(len(cond_indices))
    for idx in cond_indices:
        out += _u32(idx)
    return out

def vault_stage_progress(event_id, stage_id, cond_count):
    return bytes([SYS_VAULT, 7]) + _u32(event_id) + _u32(stage_id) + _u32(cond_count)

def vault_milestones(event_id, milestone_indices, state=2):
    return bytes([SYS_VAULT, 8]) + _u32(event_id) + _u32(len(milestone_indices)) + bytes(milestone_indices) + _u32(state)

def vault_race_result(event_id, stage_id, position, finished=True):
    return bytes([SYS_VAULT, 9]) + _u32(event_id) + _u32(stage_id) + bytes([1 if finished else 0, position])

def vault_reset_event(event_id):
    return bytes([SYS_VAULT, 10]) + _u32(event_id)

def vault_unlock_condition(unlock_id):
    return bytes([SYS_VAULT, 13]) + _u32(unlock_id)

def vault_unlock_event(event_id):
    return bytes([SYS_VAULT, 12]) + _u32(event_id)

def vault_accomplish_event(event_id):
    return bytes([SYS_VAULT, 13]) + _u32(event_id)
    


def _s(text):
    raw = text.encode('utf-8')
    return struct.pack('<I', len(raw)) + raw


def updates(*reactions):
    """every reaction is a root (no children)"""
    out = struct.pack('<I', len(reactions))
    for r in reactions:
        out += r + struct.pack('<I', 0)
    return out + struct.pack('<I', len(reactions)) + b''.join(struct.pack('<I', i) for i in range(len(reactions)))


def tree(root, children):
    """one root reaction whose children are the others (e.g. race result -> flags, credits, blueprints):
    the end-of-race screens walk the roots and their children"""
    n = len(children)
    out = struct.pack('<I', n + 1)
    out += root + struct.pack('<I', n) + b''.join(struct.pack('<I', i + 1) for i in range(n))
    for r in children:
        out += r + struct.pack('<I', 0)
    return out + struct.pack('<II', 1, 0)


def forest(*roots):
    """roots: (reaction, [children as (reaction, [children...])]) nested tuples"""
    nodes = []          # [reaction bytes, [child indices]]

    def add(node):
        reaction, children = node
        i = len(nodes); nodes.append([reaction, []])
        nodes[i][1] = [add(ch) for ch in children]
        return i
    root_ids = [add(r) for r in roots]
    out = struct.pack('<I', len(nodes))
    for reaction, kids in nodes:
        out += reaction + struct.pack('<I', len(kids)) + b''.join(struct.pack('<I', k) for k in kids)
    return out + struct.pack('<I', len(root_ids)) + b''.join(struct.pack('<I', k) for k in root_ids)


def forest_hidden(hidden, *roots):
    """Serialize non-root reactions that the client applies but does not show as reward cards."""
    nodes = [[r, []] for r in hidden]

    def add(node):
        reaction, children = node
        i = len(nodes)
        nodes.append([reaction, []])
        nodes[i][1] = [add(ch) for ch in children]
        return i

    root_ids = [add(r) for r in roots]
    out = struct.pack('<I', len(nodes))
    for reaction, kids in nodes:
        out += reaction + struct.pack('<I', len(kids)) + b''.join(struct.pack('<I', k) for k in kids)
    return out + struct.pack('<I', len(root_ids)) + b''.join(struct.pack('<I', k) for k in root_ids)


EMPTY = updates()


def user_name(old, new):                       # verified against the client's dump
    return bytes([SYS_MISC, 0]) + _s(old) + _s(new)


def menu_tutorial(index, old, new):
    return bytes([SYS_PLAYER_STATS, 9]) + struct.pack('<III', index, old, new)


def gameplay_tutorial(index, old, new):          # same layout as the menu tutorial, one kind further
    return bytes([SYS_PLAYER_STATS, 10]) + struct.pack('<III', index, old, new)


def _opt_bool(v):
    return b'\x00' if v is None else bytes([1, 1 if v else 0])


def gdpr_compliance(old, new, changed_time=0):  # verified: sets the optional at profile offset 717
    return bytes([SYS_MISC, 3]) + _opt_bool(old) + _opt_bool(new) + struct.pack('<Q', changed_time)


def underage_disclaimer_shown(old, new):       # verified: profile offset 745
    return bytes([SYS_MISC, 1, 1 if old else 0, 1 if new else 0])


# ---- career (system 2); all verified against the client's dump ------------------------------------------
def career_flags(old, new):
    return bytes([SYS_CAREER, 0]) + struct.pack('<II', old, new)


def career_chapter_state(chapter, old, new):
    return bytes([SYS_CAREER, 1]) + struct.pack('<III', chapter, old, new)


def career_chapter_flags(chapter, old, new):
    return bytes([SYS_CAREER, 2]) + struct.pack('<III', chapter, old, new)


def career_season_state(season, old, new):
    return bytes([SYS_CAREER, 3]) + struct.pack('<III', season, old, new)


def career_season_flags(season, old, new):
    return bytes([SYS_CAREER, 4]) + struct.pack('<III', season, old, new)


def career_event_satellite_reward(event, old, new):
    return bytes([SYS_CAREER, 5]) + struct.pack('<III', event, old, new)


def career_event_state(event, old, new):
    return bytes([SYS_CAREER, 6]) + struct.pack('<III', event, old, new)


def career_event_flag(event, flag_id, obtained=True):
    """flag_id must be a flag of that event in the game DB - anything else crashes the client"""
    return bytes([SYS_CAREER, 7]) + struct.pack('<II', event, flag_id) + bytes([1 if obtained else 0])


def career_race_result(event, position, finished=True, was_completed=False):
    """shown by the end-of-race screens; does not change the profile by itself"""
    import os
    if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'alt8.txt')):   # experiment
        return bytes([SYS_CAREER, 8, 1 if was_completed else 0]) + struct.pack('<I', event) + bytes([1 if finished else 0, position])
    return bytes([SYS_CAREER, 8, position]) + struct.pack('<I', event) + bytes([1 if finished else 0, 1 if was_completed else 0])


# ---- inventory (system 11); verified against the client's dump -------------------------------------------
def wallet_balance(currency, old, new):
    # + three absent optionals: optSeasonPassBonus, optBonusPassExtra, optEventId
    return bytes([SYS_INVENTORY, 14]) + struct.pack('<III', currency, old, new) + bytes(3)


def car_blueprints(car, old, new, old_tier=None, new_tier=None):
    """also creates the (not owned) car record on the client when it has none"""
    old_tier = old if old_tier is None else old_tier
    new_tier = new if new_tier is None else new_tier
    return bytes([SYS_INVENTORY, 5]) + struct.pack('<IIIII', car, old, new, old_tier, new_tier)


def item_obtained_blueprints(car, amount):
    """inventory 0x1f {item, u32 amount}, item = generic item variant 0 {u32 car}: "item obtained", no profile
    change; sent with the trade coins of blueprints of a maxed car so the client can show the card being traded"""
    return bytes([SYS_INVENTORY, 0x1f, 0]) + struct.pack('<II', car, amount)


def car_races(car, mode, old, new):
    """inventory 6 {u32 car, u32 mode, u16 old, u16 new}: races driven with the car in a mode (0 career)"""
    return bytes([SYS_INVENTORY, 6]) + struct.pack('<IIHH', car, mode, old, new)


def car_ready_to_unlock(car):
    """inventory 0 {u32 carId}: no profile change; the screens after the rewards then offer the unlock popup"""
    return bytes([SYS_INVENTORY, 0]) + struct.pack('<I', car)


def car_ready_to_star_up(car, tier):
    """inventory 1 {u32 carId, u8 tier}: the same for the next star"""
    return bytes([SYS_INVENTORY, 1]) + struct.pack('<IB', car, tier)


def car_tiers(car, old_tiers, new_tiers, tier_blueprints, old_levels=0, new_levels=0, old_tier_blueprints=None):   # verified
    old_tier_blueprints = tier_blueprints if old_tier_blueprints is None else old_tier_blueprints
    return bytes([SYS_INVENTORY, 7]) + struct.pack('<IBBBBII', car, old_tiers, new_tiers, old_levels, new_levels,
                                                   old_tier_blueprints, tier_blueprints)


def gacha_locked(old, new):            # verified
    return bytes([8, 0, 1 if old else 0, 1 if new else 0])


def black_market_locked(old, new):     # verified
    return bytes([0, 0, 1 if old else 0, 1 if new else 0])


def car_owned(car, old_tier_blueprints, new_tier_blueprints=0, owned=True):    # verified: sets owned + tier blueprints
    return bytes([SYS_INVENTORY, 3]) + struct.pack('<IBII', car, 1 if owned else 0, old_tier_blueprints, new_tier_blueprints)


def levelup_reward_claimed(old, new):        # playerStats 5: levelUpRewardForCurrentLevelClaimed {u8 old, u8 new}
    return bytes([SYS_PLAYER_STATS, 5, 1 if old else 0, 1 if new else 0])


def garage_value(old, new):                                                    # verified
    return bytes([SYS_PLAYER_STATS, 4]) + struct.pack('<II', old, new)


def sponsorship_contract(contract_id, timestamp):          # verified: creates activeContract on the client
    return bytes([24, 1]) + struct.pack('<HQ', contract_id, timestamp)


def sponsorship_daily_login(timestamp):                    # verified: loginCount + 1, next login = end of that day
    return bytes([24, 0]) + struct.pack('<Q', timestamp)


def car_visual(car, raw_configuration):                    # verified for the form without optional parts
    return bytes([SYS_INVENTORY, 0x16]) + struct.pack('<I', car) + raw_configuration


def car_stat_level(car, stat, old, new):                   # verified
    return bytes([SYS_INVENTORY, 8]) + struct.pack('<IIBB', car, stat, old, new)


def multiplayer_locked(old, new):                          # verified
    return bytes([15, 0, 1 if old else 0, 1 if new else 0])


def tle_locked(old, new):                                  # verified (daily events)
    return bytes([25, 0, 1 if old else 0, 1 if new else 0])


def tle_event_row(event_id, obtained_reward_counts=None):
    """System 25 / kind 2: insert the per-event TLE state row.

    The client only seeds this row while the event ID is absent. The u8 vector
    populates soloData.obtainedRewardCounts in the exact Solo Reward row order.
    """
    counts = [1 if value else 0 for value in (obtained_reward_counts or ())]
    if len(counts) > 255:
        raise ValueError('too many TLE obtained-reward counters')
    return (bytes([25, 2]) + _s(event_id) + b'\x00' +
            struct.pack('<I', len(counts)) + bytes(counts) + bytes(4))


def tle_event_row_indices(event_id, completed_row_indices):
    """System 25/kind 2 carrying completed Solo Reward row IDs as u8 values.

    The ARM64 EndRaceTLEventRewardsWidget callback iterates the supplied byte
    vector and compares each byte for equality with the current row's key. This
    is a membership list, not a row-aligned 0/1 bitmap. Therefore all three R78
    rows are encoded as [0,1,2], and a single completed middle row as [1].
    """
    indices = [int(value) for value in (completed_row_indices or ())]
    if len(indices) > 255 or any(value < 0 or value > 255 for value in indices):
        raise ValueError('TLE completed row IDs must be u8 values')
    if len(set(indices)) != len(indices):
        raise ValueError('duplicate TLE completed row ID')
    return (bytes([25, 2]) + _s(event_id) + b'\x00' +
            struct.pack('<I', len(indices)) + bytes(indices) + bytes(4))


def tle_event_state(event_id, state, rank_reward_idx=0):
    """System 25 / kind 4: update rank claim state for an existing event row."""
    return bytes([25, 4]) + _s(event_id) + b'\x00' + struct.pack('<IB', state, rank_reward_idx)


def tle_leaderboard_result(event_id, position, entry_count, timestamp=0):
    """System 25 / kind 3: per-event leaderboard position and population."""
    return (bytes([25, 3]) + _s(event_id) + b'\x00' +
            struct.pack('<IIQ', int(position) & 0xffffffff,
                        int(entry_count) & 0xffffffff,
                        int(timestamp) & 0xffffffffffffffff))


def tle_best_race(event_id, us, car_id=0, car_rank=0, overclocked=False, timestamp=0):
    """System 25 / kind 10: named-event best-race record (not kind 1 ticket balance)."""
    return (bytes([25, 10]) + _s(event_id) + b'\x00' +
            struct.pack('<IIHBQ', int(us) & 0xffffffff, int(car_id) & 0xffffffff,
                        int(car_rank) & 0xffff, 1 if overclocked else 0,
                        int(timestamp) & 0xffffffffffffffff))


def tle_best_time(event_id, us, car_id=0, car_rank=0, overclocked=False, timestamp=0):
    """System 25 / kind 1 best-time setter.

    event_id=None emits the measured no-ID wire form: the event is resolved from
    the active race context on the client. The ID-bearing form is retained for
    callers that explicitly need it, but TLE finish uses the no-ID form because
    the desktop protocol investigation found the ID-bearing finish node aborts
    while the client parses its container length.
    """
    node = b'' if event_id is None else _s(event_id)
    return (bytes([25, 1]) + node + b'\x00' +
            struct.pack('<IIHBQ', us, car_id, car_rank, 1 if overclocked else 0, timestamp))



# ---- daily tasks (system 7); verified against the client's dump ---------------------------------------------
def daily_progress(task, amount=1):            # task count += amount
    return bytes([7, 2]) + struct.pack('<II', task, amount)


def daily_task_unlocked(task):                 # task.isLocked = false (verified)
    return bytes([7, 1]) + struct.pack('<I', task)


def daily_combo_progress(task):                # task completed: completedTaskCount += 1 and the client's
    #                                            "daily goal completed" notification
    return bytes([7, 3]) + struct.pack('<I', task)


def daily_task_claimed(task):                  # task.isClaimed = true
    return bytes([7, 4]) + struct.pack('<I', task)


def daily_combo_claimed():                     # state.isClaimed = true
    return bytes([7, 7])


def garage_level(old, new):                    # verified
    return bytes([SYS_PLAYER_STATS, 3]) + struct.pack('<HH', old, new)


def daily_combo_ready():                       # all daily goals done: the combo row offers its reward
    return bytes([7, 6])


# ---- card packs (gacha, system 8) and upgrade parts ------------------------------------------------------------
def gacha_boxes_opened(gacha_id, amount=1):    # openedGachaBoxes[gachaId].openedCount += amount
    return bytes([8, 7]) + struct.pack('<II', gacha_id, amount)


def gacha_next_free_box(old, new):             # verified: nextRetentionBoxReadyTime (the free pack timer)
    return bytes([8, 2]) + struct.pack('<QQ', old, new)


def upgrade_item(stat, car_class=None):
    """the "upgrade item" variant: 0 = uncommon part of a stat, 1 = rare part of a stat and car class"""
    if car_class is None:
        return bytes([0]) + struct.pack('<I', stat)
    return bytes([1]) + struct.pack('<II', stat, car_class)


def upgrade_items(stat, car_class, old, new):  # amount of parts in the inventory
    return bytes([SYS_INVENTORY, 0x20]) + upgrade_item(stat, car_class) + struct.pack('<II', old, new)


def wildcards(car_class, tier, old, new):      # inventory 0x11: wildcard blueprints of a car class and star
    return bytes([SYS_INVENTORY, 0x11]) + struct.pack('<IBII', car_class, tier, old, new)


def upgrade_item_applied(car, stat, slot_id, applied=True):   # an import part put into a slot of a car
    return bytes([SYS_INVENTORY, 9]) + struct.pack('<IIIB', car, stat, slot_id, 1 if applied else 0)


def sponsorship_contract_done(contract_id, kind=2):        # kind 2: the contract's reward was claimed
    return bytes([24, kind]) + struct.pack('<H', contract_id)


def gacha_next_sponsor_box(old, new):                      # nextSponsorshipRetentionBoxReadyTime
    return bytes([8, 3]) + struct.pack('<QQ', old, new)
