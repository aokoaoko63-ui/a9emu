"""Prototype autonome de progression XP Legend Pass pour le serveur local Asphalt 9.

Il ENREGISTRE l'XP dans data/legendpass_xp_<fed>.json après une course de campagne.
Il NE modifie PAS les profils save_*.bin, l'exécutable, ou les reactions client.
L'XP n'est pas encore synchronisée avec l'écran Legend Pass ; c'est l'étape suivante.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re

# Active season ID is resolved dynamically from season_v14.EVENT_TYPE.
XP_BY_SECONDS = {30: 15, 60: 30, 90: 45, 120: 60}  # valeurs de TEST, adaptables
MIN_SECONDS = 10.0
MAX_SECONDS = 600.0


def xp_for_times(times):
    """Retourne (xp, tranche, duree_reelle_s) ou None si chronométrage invalide.

    Le premier u32 de times est le temps écoulé en microsecondes, déjà décodé
    par business.act_CareerFinishRace().
    """
    if not times:
        return None
    try:
        micros = int(times[0])
    except (TypeError, ValueError):
        return None
    seconds = micros / 1_000_000.0
    if not MIN_SECONDS <= seconds <= MAX_SECONDS:
        return None
    bracket = min(120, max(30, math.ceil(seconds / 30.0) * 30))
    return XP_BY_SECONDS[bracket], bracket, seconds


def _safe_path(project_dir, fed):
    # Identifiant utilisé uniquement pour construire un nom de fichier local.
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', str(fed)):
        raise ValueError('fed_id invalide pour nom de fichier')
    import season_v14
    return Path(season_v14.xp_ledger_path(str(fed)))



# Barème de référence des courses de campagne : indépendant du chrono du joueur.
# Les durées sont déduites des catégories de tracés; elles restent configurables.
# Pour les types spéciaux, nous utilisons des valeurs prudentes que les
# observations de logs pourront affiner. Ce ne sont PAS des durées officielles.
from functools import lru_cache

REFERENCE_SECONDS = (30, 60, 90, 120)


@lru_cache(maxsize=1)
def _race_config_names(project_dir):
    path = Path(project_dir) / 'gamedata' / 'race_configs.json'
    with path.open(encoding='utf-8-sig') as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError('race_configs.json doit etre un objet JSON')
    return data


def _duration_from_track_name(name):
    """Estimation d'une tranche de référence à partir du tracé d'origine."""
    name = str(name)
    # Une poursuite _Chase_S peut avoir une longueur réellement différente de
    # sa base _AB_L, comme dans les logs de l'événement 220.
    if '_Chase_S' in name:
        return 60, 'chase_S'
    if '_Chase_M' in name:
        return 90, 'chase_M'
    if '_Chase_L' in name:
        return 120, 'chase_L'
    if 'Time_Attack' in name or 'TimeAttack' in name:
        return 60, 'time_attack'
    if '_AB_S_' in name:
        return 30, 'track_S'
    if '_AB_M_' in name:
        return 60, 'track_M'
    if '_AB_L_' in name:
        return 120, 'track_L'
    # TrackDef_01..04 (sans S/M/L) : les courses classiques observées sont
    # le plus souvent proches de 90s; valeur configurable par événement.
    return 90, 'standard_estime_90s'


def reference_duration_for_event(project_dir, event_id):
    """Retourne (tranche, source, track_name) sans lire le chrono du joueur.

    data/legendpass_race_durations.json peut surcharger un événement précis
    ou l'identifiant du race-config. En cas de données absentes/invalides,
    le calculateur utilise l'ancien barème sur le chrono comme secours.
    """
    try:
        import careerdb
        events = careerdb.load()['events']
        entry = events.get(int(event_id))
        if not entry:
            return None
        track_id = int(entry[1]['track'])
        name = str(_race_config_names(str(project_dir)).get(str(track_id), ''))
        duration, source = _duration_from_track_name(name)
        conf = Path(project_dir) / 'data' / 'legendpass_race_durations.json'
        if conf.is_file():
            with conf.open(encoding='utf-8-sig') as fh:
                overrides = json.load(fh)
            if not isinstance(overrides, dict):
                raise ValueError('legendpass_race_durations.json invalide')
            for group, key in [('tracks', str(track_id)), ('events', str(int(event_id)))]:
                mapping = overrides.get(group, {})
                if not isinstance(mapping, dict):
                    raise ValueError('Groupe %s invalide' % group)
                if key in mapping:
                    override = mapping[key]
                    if type(override) is not int or override not in REFERENCE_SECONDS:
                        raise ValueError('%s[%s] doit etre 30, 60, 90 ou 120' % (group, key))
                    duration, source = override, 'config_' + group
        return duration, source, name or 'race_config_%d_non_nomme' % track_id
    except (OSError, ValueError, KeyError, TypeError, ImportError, json.JSONDecodeError):
        return None


def xp_for_event(project_dir, event_id, times):
    """(xp, reference_seconds, player_seconds, source, name), ou None."""
    measured = xp_for_times(times)
    if measured is None:
        return None
    _old_xp, old_bracket, player_seconds = measured
    reference = reference_duration_for_event(project_dir, event_id)
    if reference is None:
        # Compatibilité avec les installations sans careerdb/config :
        # ne jamais bloquer une course ni toucher au compte existant.
        return XP_BY_SECONDS[old_bracket], old_bracket, player_seconds, 'ancien_chrono_secours', ''
    duration, source, track_name = reference
    return XP_BY_SECONDS[duration], duration, player_seconds, source, track_name


def record_campaign_finish(project_dir, fed, event_id, position, times,
                           race_nonce, failed=False, multiplier=1.0):
    """Attribue une seule fois l'XP d'une course terminée et validée.

    race_nonce est un jeton UNIQUE créé par le serveur au démarrage de la course,
    puis consommé au premier CareerFinishRace accepté. Cela évite de créditer
    deux fois le même résultat. Retourne les données d'attribution ou None.
    """
    if failed or not race_nonce or not (0 <= int(position) <= 10):
        return None
    reward = xp_for_event(project_dir, event_id, times)
    if reward is None:
        return None
    amount, bracket, seconds, source, track_name = reward
    try:
        amount = max(0, int(round(amount * float(multiplier))))
    except (TypeError, ValueError):
        pass
    path = _safe_path(project_dir, fed)
    import season_v14
    season_id = int(season_v14.EVENT_TYPE)
    current = {'version': 1, 'season_id': season_id, 'experience': 0,
               'races': 0, 'recent_nonces': []}
    try:
        with path.open(encoding='utf-8') as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict) and loaded.get('season_id') in (season_id, 0xB7010D33):
            current = loaded
    except FileNotFoundError:
        pass
    nonce = str(race_nonce)
    history = list(current.get('recent_nonces', []))
    if nonce in history:
        return None
    previous_xp = max(0, int(current.get('experience', 0)))
    new_xp = min(0xFFFFFFFF, previous_xp + amount)
    current.update(version=1, season_id=season_id, experience=new_xp,
                   races=int(current.get('races', 0)) + 1,
                   recent_nonces=(history + [nonce])[-128:],
                   last_race={'event_id': int(event_id), 'duration_seconds': round(seconds, 3),
                              'bracket_seconds': bracket, 'xp_awarded': amount,
                              'duration_source': source, 'track_name': track_name})
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    try:
        with tmp.open('w', encoding='utf-8') as fh:
            json.dump(current, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()
    return {'previous_xp': previous_xp, 'experience': new_xp,
            'earned_xp': new_xp - previous_xp, 'bracket_seconds': bracket,
            'duration_seconds': seconds, 'ledger': str(path)}
