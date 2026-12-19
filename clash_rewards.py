"""Server-authoritative Clash Market currency rewards for completed career races.

Currency ids: 4 = gold Clash tokens, 5 = purple Clash tokens. Values are configurable
in data/clash_rewards.json and keyed to the reference track duration (30/60/90/120s).
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, 'data', 'clash_rewards.json')
GOLD, PURPLE = 4, 5
DEFAULTS = {
    'actif': True,
    'dorees_60s': 15,
    'violettes_60s': 15,
    'multiplicateurs': {'30': 0.5, '60': 1, '90': 1.5, '120': 2},
    'bonus_chapitre_pourcent': 10,
    'campagne': True,
    'showroom': False,
}


def config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG, encoding='utf-8-sig') as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            cfg.update(loaded)
    except (OSError, ValueError, TypeError):
        pass
    return cfg


def chapter_of(event_id):
    """Return campaign chapter order (1..N) when careerdb contains this event."""
    try:
        import careerdb
        db = careerdb.load()
        season_id = db['events'][int(event_id)][0]
        chapter_id = db['seasons'][season_id]['chapter']
        return next(int(c['order']) for c in db['chapters'] if c['id'] == chapter_id)
    except (KeyError, StopIteration, TypeError, ValueError, ImportError):
        return None


def amounts(seconds, chapter=None):
    cfg = config()
    if not cfg.get('actif') or not seconds:
        return []
    mult = float((cfg.get('multiplicateurs') or {}).get(str(int(seconds)), 1))
    if chapter and chapter > 1:
        mult *= 1 + float(cfg.get('bonus_chapitre_pourcent', 0)) * (chapter - 1) / 100.0
    out = []
    for currency, key in ((GOLD, 'dorees_60s'), (PURPLE, 'violettes_60s')):
        value = int(float(cfg.get(key, 0)) * mult + 0.5)
        if value > 0:
            out.append((currency, value))
    return out


def _give(state, seconds, log, chapter=None):
    import profile
    import reactions
    got = amounts(seconds, chapter)
    nodes = []
    paid = []
    for currency, count in got:
        try:
            old = profile.get_balance(state, currency)
            profile.set_balance(state, currency, old + count)
            nodes.append(reactions.wallet_balance(currency, old, old + count))
            paid.append((currency, count))
        except Exception as exc:
            log('Clash reward skipped for currency %d: %r' % (currency, exc))
    if paid:
        log('Clash campaign reward: duration=%ss%s -> %s' % (
            seconds, ', chapter=%d' % chapter if chapter else '',
            ', '.join('+%d %s' % (count, 'gold' if cur == GOLD else 'purple')
                      for cur, count in paid)))
    return nodes


def campaign(state, event_id, failed, log=print):
    """Return wallet reactions for one completed campaign race; never reward a failed chase."""
    cfg = config()
    if failed or not cfg.get('actif') or not cfg.get('campagne', True):
        return []
    try:
        import legendpass_xp
        reference = legendpass_xp.reference_duration_for_event(HERE, event_id)
        seconds = reference[0] if reference else 60
        return _give(state, seconds, log, chapter_of(event_id))
    except Exception as exc:
        log('Clash campaign reward calculation failed for event %s: %r' % (event_id, exc))
        return []
