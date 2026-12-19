"""Décodeur automatique des étapes Showroom depuis gamedata/A9-business.gdb."""
import os
import cardb, career, gachadb, profile

HERE = os.path.dirname(os.path.abspath(__file__))
_cache = None
_unlock_cache = None

# Stat IDs du Showroom -> index dans le tableau `ints` ou `times` de fin de course
TIME_STATS = {13: 1, 14: 3, 15: 0}
# Nitro-bottle counter verified from live CareerFinishRace / VaultEventFinishRace samples:
# 5 bottles collected -> ints[32] == 5; ints[31] counts destructible objects.
# Keep this map Showroom-specific; career.py owns the separate Career handler.
INT_STATS = {0: 0, 1: 1, 2: 3, 3: 4, 4: 5, 5: 6, 6: 7, 7: 8, 8: 11, 9: 12, 10: 15, 11: 16, 12: 32}


def _u32(b, off):
    return int.from_bytes(b[off:off + 4], "little")


def _u64(b, off):
    return int.from_bytes(b[off:off + 8], "little")


def _parse_reward(rec, p):
    if p + 2 > len(rec) or rec[p] != 1:
        return None, p
    kind = rec[p + 1]
    p += 2
    if kind == 3:
        if p + 26 > len(rec):
            return None, p
        car_id = _u64(rec, p)
        present = rec[p + 8]
        which = rec[p + 9]
        item_id = _u64(rec, p + 10)
        amount = _u64(rec, p + 18)
        if present != 1 or which not in (0, 1) or item_id <= 0:
            return None, p
        return {"kind": 3, "id": car_id, "which": which, "item": item_id, "amount": amount}, p + 26
    if kind in (0, 1, 2, 7, 9, 10, 11):
        if p + 16 > len(rec):
            return None, p
        return {"kind": kind, "id": _u64(rec, p), "amount": _u64(rec, p + 8)}, p + 16
    if kind == 8:
        if p + 8 > len(rec):
            return None, p
        return {"kind": 8, "id": _u64(rec, p), "amount": 1}, p + 8
    if kind == 5 and p + 2 <= len(rec) and rec[p] == 1:
        form = rec[p + 1]
        p += 2
        if form == 1:
            if p + 24 > len(rec):
                return None, p
            return {"kind": 5, "form": 1, "stat": _u64(rec, p), "class": _u64(rec, p + 8), "amount": _u64(rec, p + 16)}, p + 24
        if p + 16 > len(rec):
            return None, p
        return {"kind": 5, "form": form, "id": _u64(rec, p), "amount": _u64(rec, p + 8)}, p + 16
    return None, p


def _parse_cond_list(rec, p):
    if p + 4 > len(rec):
        return None, p
    nc = _u32(rec, p)
    if nc not in range(0, 8):
        return None, p
    q = p + 4
    conds = []
    for _ in range(nc):
        if q + 2 > len(rec) or rec[q] != 1:
            return None, p
        ctype = rec[q + 1]
        q += 2
        if ctype == 0:
            conds.append(("win_finish", rec[q])); q += 1
        elif ctype in (1, 3, 4, 5):
            name = {1: "position", 3: "car_class", 4: "car_id", 5: "car_stars"}[ctype]
            conds.append((name, _u64(rec, q))); q += 8
        elif ctype == 2:
            conds.append(("stat", _u64(rec, q), _u64(rec, q + 8), _u64(rec, q + 16))); q += 24
        else:
            return None, p
    if q < len(rec) and rec[q] == 1:
        if q + 26 > len(rec) or rec[q + 17] != 1:
            return None, p
        skip_cost = _u64(rec, q + 1)
        max_c = _u64(rec, q + 18)
        if max_c not in range(1, 500):
            return None, p
        return {"conds": conds, "skip_cost": skip_cost, "max_claims": max_c}, q + 26
    if q < len(rec) and rec[q] == 0:
        if q + 9 > len(rec):
            return None, p
        max_c = _u64(rec, q + 1)
        if max_c not in range(1, 500):
            return None, p
        return {"conds": conds, "skip_cost": 0, "max_claims": max_c}, q + 9
    return None, p


def _parse_stage_goals(rec, count_pos, stage_end):
    n_elems = _u32(rec, count_pos)
    if n_elems not in range(1, 15):
        return None, count_pos
    p = count_pos + 4
    elements = []
    for idx in range(n_elems):
        if p + 4 > stage_end:
            return None, p
        n_variants = _u32(rec, p)
        if n_variants not in range(0, 6):
            return None, p
        p += 4
        variants = []
        for _ in range(n_variants):
            rw, p = _parse_reward(rec, p)
            if rw is None or p >= stage_end:
                return None, p
            first_run_only = rec[p]
            p += 1
            c_info, p = _parse_cond_list(rec, p)
            if c_info is None:
                return None, p
            variants.append({"reward": rw, "first_run_only": first_run_only, **c_info})
        if p >= stage_end:
            return None, p
        present = rec[p]
        p += 1
        finish_rw = None
        if present == 1:
            finish_rw, p = _parse_reward(rec, p)
            if finish_rw is None or p >= stage_end:
                return None, p
            p += 1
        elif present != 0:
            return None, p
        elements.append({"index": idx, "variants": variants, "finish_reward": finish_rw})
    return (elements, p) if p == stage_end else (None, p)


def _find_stage_id(rec, prev_end, cand):
    for p in range(max(prev_end, cand - 450), cand - 60):
        st_id = _u64(rec, p)
        v1 = _u64(rec, p + 8)
        v2 = _u64(rec, p + 16)
        if st_id in range(100, 1000) and v1 in (1, 2) and v2 in (1, 2, 3, 4, 6, 8):
            return st_id
    return None


def load():
    """Retourne {stage_id: [liste des objectifs de l'étape]} pour les étapes Showroom."""
    global _cache
    if _cache is not None:
        return _cache
    gdb_path = os.path.join(HERE, "gamedata", "A9-business.gdb")
    with open(gdb_path, "rb") as f:
        b = f.read()
    rec = b[3460266:3460266 + 183189]
    marker = bytes.fromhex("0101d002000000000000")
    stage_ends = []
    pos = rec.find(marker)
    while pos != -1:
        stage_ends.append(pos)
        pos = rec.find(marker, pos + 10)

    stages = {}
    prev_end = 0
    last_st_id = None
    for s_end in stage_ends:
        for cand in range(max(prev_end, s_end - 3500), s_end - 6):
            elems, end_p = _parse_stage_goals(rec, cand, s_end)
            if elems is not None and end_p == s_end:
                st_id = _find_stage_id(rec, prev_end, cand)
                if st_id is None and last_st_id is not None:
                    st_id = last_st_id + 1
                last_st_id = st_id
                stages[st_id] = elems
                break
        prev_end = s_end + 10
    _cache = stages
    return _cache


def load_stage_unlocks():
    """Retourne {stage_id: nombre de conditions requis pour ouvrir l'etape.

    Le seuil est stocke dans le record Showroom juste apres le marqueur de fin
    des objectifs (offset +11), comme dans les donnees originales du client.
    Les seuils a zero sont conserves : certains evenements autorisent bien
    l'acces a toutes leurs etapes des le depart.
    """
    global _unlock_cache
    if _unlock_cache is not None:
        return _unlock_cache

    gdb_path = os.path.join(HERE, "gamedata", "A9-business.gdb")
    with open(gdb_path, "rb") as f:
        b = f.read()
    rec = b[3460266:3460266 + 183189]
    marker = bytes.fromhex("0101d002000000000000")
    stage_ends = []
    pos = rec.find(marker)
    while pos != -1:
        stage_ends.append(pos)
        pos = rec.find(marker, pos + 10)

    stage_ids = list(load().keys())
    if len(stage_ids) != len(stage_ends):
        # Fail open for compatibility if a future GDB format changes; the race
        # handler still validates event/stage membership.
        _unlock_cache = {}
        return _unlock_cache

    unlocks = {}
    for stage_id, marker_pos in zip(stage_ids, stage_ends):
        if marker_pos + 19 > len(rec):
            _unlock_cache = {}
            return _unlock_cache
        unlocks[int(stage_id)] = _u64(rec, marker_pos + 11)
    _unlock_cache = unlocks
    return _unlock_cache


def check_conditions(conds, state, car_id, position, stats, chased=False):
    """Vérifie si toutes les conditions d'un objectif Showroom sont remplies."""
    ints, times = stats
    for cond in conds:
        kind = cond[0]
        if kind == "win_finish":
            if cond[1] == 1 and position != 1:
                return False
        elif kind == "position":
            if position not in range(1, int(cond[1]) + 1):
                return False
        elif kind == "car_id":
            if car_id != cond[1]:
                return False
        elif kind == "car_class":
            c_info = cardb.load().get(car_id) or {}
            if c_info.get("class") != cond[1]:
                return False
        elif kind == "car_stars":
            v = profile.find_car(state, car_id) if car_id else None
            stars = state[v + profile.CAR_UNLOCKED_TIERS] if v is not None else 1
            if stars not in range(int(cond[1]), 10):
                return False
        elif kind == "stat":
            stat_id, op, amount = cond[1], cond[2], cond[3]
            if stat_id in TIME_STATS:
                t_idx = TIME_STATS[stat_id]
                if t_idx not in range(len(times)):
                    return False
                val = times[t_idx] // 1000
            else:
                i_idx = INT_STATS.get(stat_id)
                # Unknown or absent counters must never become a false success for
                # an "at most" condition (where a synthetic zero would pass).
                if i_idx is None or i_idx not in range(len(ints)):
                    return False
                val = ints[i_idx]
            if op == 1 and val not in range(int(amount), 10**9):
                return False
            if op == 0 and val not in range(0, int(amount) + 1):
                return False
    return True


def explain_conditions(conds, state, car_id, position, stats):
    """Valeur observee et resultat de chaque condition Showroom (diagnostic serveur)."""
    ints, times = stats
    out = []
    for cond in conds:
        kind = cond[0]
        if kind == "stat":
            stat_id = cond[1]
            if stat_id in TIME_STATS:
                t_idx = TIME_STATS[stat_id]
                value = times[t_idx] // 1000 if t_idx in range(len(times)) else None
            else:
                i_idx = INT_STATS.get(stat_id)
                value = ints[i_idx] if i_idx is not None and i_idx in range(len(ints)) else None
        elif kind in ("car_id", "car_class", "car_stars"):
            value = car_id
        else:
            value = position
        out.append((cond, value, check_conditions([cond], state, car_id, position, stats)))
    return out


_events_cache = None


def _parse_milestones_at(rec, p):
    if p + 4 > len(rec):
        return None, p
    n_ms = _u32(rec, p)
    if n_ms == 0 and p + 6 <= len(rec) and rec[p + 4] == 1 and rec[p + 5] in (1, 2, 3):
        return [], p + 4
    if n_ms not in range(1, 40):
        return None, p
    q = p + 4
    ms_list = []
    for _ in range(n_ms):
        if q + 4 > len(rec):
            return None, p
        n_rw = _u32(rec, q)
        if n_rw not in range(1, 10):
            return None, p
        q += 4
        rws = []
        for _ in range(n_rw):
            rw, q = _parse_reward(rec, q)
            if rw is None or q >= len(rec):
                return None, p
            first_only = rec[q]
            if first_only not in (0, 1):
                return None, p
            q += 1
            rws.append({"reward": rw, "first_only": first_only})
        if q + 8 > len(rec):
            return None, p
        req = _u64(rec, q)
        if req not in range(1, 5000):
            return None, p
        q += 8
        ms_list.append({"req": req, "rewards": rws})
    return ms_list, q


def load_events():
    """Retourne {event_id: {'car_id', 'days', 'type', 'stages', 'total_conditions', 'milestones'}}."""
    global _events_cache
    if _events_cache is not None:
        return _events_cache
    stages_db = load()
    stage_ids_in_order = list(stages_db.keys())
    gdb_path = os.path.join(HERE, "gamedata", "A9-business.gdb")
    with open(gdb_path, "rb") as f:
        b = f.read()
    rec = b[3460266:3460266 + 183189]
    marker = bytes.fromhex("0101d002000000000000")
    stage_ends = []
    pos = rec.find(marker)
    while pos != -1:
        stage_ends.append(pos)
        pos = rec.find(marker, pos + 10)

    events = {}
    ev_start_idx = 0
    prev_end = 0
    for idx, s_end in enumerate(stage_ends):
        after_stage = s_end + 28
        ms, end_q = _parse_milestones_at(rec, after_stage)
        if ms is not None:
            ev_stages = stage_ids_in_order[ev_start_idx:idx + 1]
            first_st_id = ev_stages[0]
            first_st_pos = None
            for p in range(prev_end, stage_ends[ev_start_idx]):
                if _u32(rec, p) == len(ev_stages) and _u64(rec, p + 4) == first_st_id:
                    first_st_pos = p + 4
                    break
            if first_st_pos is not None and first_st_pos >= 72:
                hdr = first_st_pos - 72
                ev_id = int(_u64(rec, hdr))
                dur_days = int(_u64(rec, hdr + 24) // 1440)
                ev_type = int(_u64(rec, hdr + 52))
                car_id = int(_u64(rec, hdr + 60))
                conds = sum(
                    int(g["variants"][0].get("max_claims", 1))
                    for sid in ev_stages
                    for g in stages_db.get(sid, [])
                    if g["variants"]
                )
                events[ev_id] = {
                    "event_id": ev_id,
                    "car_id": car_id,
                    "days": dur_days,
                    "type": ev_type,
                    "stages": ev_stages,
                    "total_conditions": conds,
                    "milestones": ms,
                }
            prev_end = end_q
            ev_start_idx = idx + 1
    _events_cache = events
    return _events_cache


if __name__ == "__main__":
    s = load()
    print("Étapes Showroom chargées :", len(s))
    print("Exemple Stage 304 (Civic) :", len(s.get(304, [])), "objectifs")