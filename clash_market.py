"""Boutique du Clash (Club Wars market) : produits lus dans A9-business.gdb, achat (action ClubWarsMarketBuy).

Record 0xE6587D1B (2068 octets dans la 4.7.0d), lu en emulation par le client :
    @60 u32 nombre de produits, puis chaque produit :
        u64 numero de produit
        01, u8 genre : 1 = cle de voiture, 0 = plans, 5 = piece (suivi de 01, u8 forme : 2 = piece importee epique
            de la voiture)
        u64 voiture, u64 voiture (voiture choisie dans "CHOISIR VOITURE" pour laquelle le produit s'affiche)
        opt u64 quantite (00 = absent, pour une cle)
        u64 prix, u64 monnaie (4 = pieces dorees, 5 = pieces violettes du Clash), f32 hausse de prix, u64 categorie
        pieces : 01 {opt bool, opt {u8 0, u64 (3 ou 4)}} puis 2 octets ; cles et plans : 00 puis 1 octet
    Le client affiche les produits de la voiture choisie (7 voitures dans la 4.7.0d) et calcule lui-meme le prix.
Achat (verifie dans un log) : params u32 produit, u32 monnaie, u32 prix (calcule par le client), u32 voiture.
"""
import os
import struct

HERE = os.path.dirname(os.path.abspath(__file__))
RECORD_TYPE = 0xE6587D1B
KEY, BLUEPRINTS, PART = 1, 0, 5
_cache = None


def parse(rec):
    """octets du record -> (liste de produits, position de fin de la liste)"""
    n = struct.unpack_from('<I', rec, 60)[0]
    p = 64
    out = []
    for _ in range(n):
        start = p
        pid = struct.unpack_from('<Q', rec, p)[0]; p += 8
        if rec[p] != 1:
            raise ValueError('produit %d illisible' % pid)
        kind = rec[p + 1]; p += 2
        form = None
        if kind == PART:
            form = rec[p + 1]; p += 2
        car, shown = struct.unpack_from('<QQ', rec, p); p += 16
        amount = 1
        if rec[p]:
            amount = struct.unpack_from('<Q', rec, p + 1)[0]; p += 9
        else:
            p += 1
        price, currency = struct.unpack_from('<QQ', rec, p); p += 16
        mult = struct.unpack_from('<f', rec, p)[0]; p += 4
        cat = struct.unpack_from('<Q', rec, p)[0]; p += 8
        limit = None
        if rec[p]:                               # pieces : bloc {opt bool, opt {u8 0, u64}} puis 2 octets (drapeaux)
            p += 1
            p += 2 if rec[p] else 1
            if rec[p]:
                if rec[p + 1] != 0:
                    raise ValueError('produit %d : variante %d inconnue' % (pid, rec[p + 1]))
                limit = struct.unpack_from('<Q', rec, p + 2)[0]; p += 10
            else:
                p += 1
            p += 2
        else:                                    # cles et plans : 1 octet
            p += 2
        out.append({'id': pid, 'kind': kind, 'form': form, 'car': car, 'shown': shown, 'amount': amount,
                    'price': price, 'currency': currency, 'mult': round(mult, 3), 'cat': cat, 'limite': limit,
                    'start': start, 'end': p})
    return out, p


def _toc(b):
    """table des records de la base : [(cle, position, taille, type)] (autonome : marche sans les autres modules)"""
    end = struct.unpack_from('<Q', b, 16)[0]
    p = end
    ns = struct.unpack_from('<I', b, p)[0]; p += 4
    for _ in range(ns):
        c = struct.unpack_from('<I', b, p + 8)[0]
        p += 12 + 8 * c + 4
    nr = struct.unpack_from('<I', b, p)[0]; p += 4
    return [struct.unpack_from('<QQQQ', b, p + 32 * i) for i in range(nr)]


def _original_record():
    with open(os.path.join(HERE, 'gamedata', 'A9-business.gdb'), 'rb') as f:
        b = f.read()
    e = next(x for x in _toc(b) if x[3] == RECORD_TYPE)
    return b[e[1]:e[1] + e[2]]


def products():
    """{numero: produit} de la boutique : produits du jeu + voitures ajoutees (data/clash_market.json)"""
    global _cache
    if _cache is None:
        prods, _ = parse(shop_record())
        _cache = {x['id']: x for x in prods}
    return _cache


def describe(p):
    import cardb
    name = (cardb.load().get(p['car']) or {}).get('name', p['car'])
    what = {KEY: 'cle', BLUEPRINTS: '%d plans' % p['amount'], PART: '%d piece(s) epique(s)' % p['amount']}
    return '%s %s (%d en monnaie %d)' % (what.get(p['kind'], 'genre %d' % p['kind']), name, p['price'], p['currency'])


# ---- voitures ajoutees a la boutique (data/clash_market.json) ------------------------------------------------------
# Chaque voiture ajoutee recoit jusqu'a 5 produits, copies des produits du jeu (Electric R) : 0 cle (pieces violettes),
# 1 plans (pieces dorees), 2 plans (pieces violettes), 3 piece epique (dorees, a 4 etoiles), 4 piece epique (violettes,
# a 3 etoiles).  Prix et nombre de plans : le bareme de la classe de la voiture, sauf ce que la voiture precise
# elle-meme ("prix", "plans").  Un prix a 0 = produit pas vendu.  Numero de produit : 1000 + 10 x voiture + emplacement.
CONFIG = os.path.join(HERE, 'data', 'clash_market.json')

# Packaged fallback: the Android app may import a9emu.zip without extracting its data/ directory.
_DEFAULT_CONFIG_JSON = '{\n  "actif": true,\n  "_note": "Voitures a cle ajoutees a la boutique du Clash (64, dont la C7.R ; Electric R et Jesko y sont deja, W12 et Miura Concept se gagnent en showroom). Prix pris dans le bareme de la classe de la voiture ; une voiture peut avoir ses propres prix avec \\"prix\\": {...} (seulement ce qui change) et son nombre de plans avec \\"plans\\". Prix a 0 = pas vendu. actif false = voiture retiree.",\n  "_note_bareme": "cle, piece_violette, plans_violets : pieces violettes (bleues) ; plans_dores, piece_doree : pieces dorees (jaunes). plans = plans par achat.",\n  "bareme": {\n    "D": {\n      "cle": 1000,\n      "plans": 1,\n      "plans_dores": 150,\n      "plans_violets": 80,\n      "piece_doree": 500,\n      "piece_violette": 250\n    },\n    "C": {\n      "cle": 1250,\n      "plans": 1,\n      "plans_dores": 160,\n      "plans_violets": 85,\n      "piece_doree": 500,\n      "piece_violette": 250\n    },\n    "B": {\n      "cle": 1500,\n      "plans": 1,\n      "plans_dores": 170,\n      "plans_violets": 90,\n      "piece_doree": 500,\n      "piece_violette": 250\n    },\n    "A": {\n      "cle": 1750,\n      "plans": 1,\n      "plans_dores": 180,\n      "plans_violets": 95,\n      "piece_doree": 500,\n      "piece_violette": 250\n    },\n    "S": {\n      "cle": 2000,\n      "plans": 1,\n      "plans_dores": 200,\n      "plans_violets": 100,\n      "piece_doree": 500,\n      "piece_violette": 250\n    }\n  },\n  "bareme_voitures_du_jeu": true,\n  "_note_jeu": "true = le bareme s\'applique aussi aux 7 voitures d\'origine de la boutique (Electric R, Jesko, F40, N, 918 Spyder, Agera RS, 650S GT3), false = prix du jeu.",\n  "hausse_prix": false,\n  "_note_hausse": "false = prix fixes (le jeu ne les augmente plus a chaque achat), true = hausse du jeu (x1.25 / x1.1 par achat).",\n  "cle_apres_etoiles": "max",\n  "_note_cle": "La cle d\'une voiture (du jeu ou ajoutee) n\'apparait qu\'une fois cette etoile atteinte ou ses plans reunis : \\"max\\" = toutes les etoiles de la voiture (tous ses plans, quelle que soit la voiture : 4, 5 ou 6 etoiles), ou un nombre (2 = 2e etoile), 0 = cle toujours visible. Le profil est relu a chaque lancement du jeu.",\n  "voitures": [\n    {\n      "voiture": 210,\n      "nom": "004C (D)"\n    },\n    {\n      "voiture": 121,\n      "nom": "C7.R (D)"\n    },\n    {\n      "voiture": 129,\n      "nom": "Continental GT3 (D)"\n    },\n    {\n      "voiture": 274,\n      "nom": "Giulia GTAm (D)"\n    },\n    {\n      "voiture": 117,\n      "nom": "Huracán Super Trofeo EVO (D)"\n    },\n    {\n      "voiture": 267,\n      "nom": "Mustang Mach-E1400 (D)"\n    },\n    {\n      "voiture": 280,\n      "nom": "Vantage V12 2022 (D)"\n    },\n    {\n      "voiture": 273,\n      "nom": "296 GTB (C)"\n    },\n    {\n      "voiture": 134,\n      "nom": "599XX EVO (C)"\n    },\n    {\n      "voiture": 108,\n      "nom": "718 Cayman GT4 Clubsport (C)"\n    },\n    {\n      "voiture": 224,\n      "nom": "AMG GT Black Series (C)"\n    },\n    {\n      "voiture": 189,\n      "nom": "BT62 (C)"\n    },\n    {\n      "voiture": 151,\n      "nom": "Corsa RRTurbo (C)"\n    },\n    {\n      "voiture": 276,\n      "nom": "Daytona SP3 (C)"\n    },\n    {\n      "voiture": 201,\n      "nom": "Eb110 (C)"\n    },\n    {\n      "voiture": 241,\n      "nom": "MC12 (C)"\n    },\n    {\n      "voiture": 287,\n      "nom": "MC20 GT2 (C)"\n    },\n    {\n      "voiture": 146,\n      "nom": "NSX GT3 EVO (C)"\n    },\n    {\n      "voiture": 252,\n      "nom": "Panamera Turbo S (C)"\n    },\n    {\n      "voiture": 158,\n      "nom": "R.S. 01 (C)"\n    },\n    {\n      "voiture": 220,\n      "nom": "S1_Ares (C)"\n    },\n    {\n      "voiture": 135,\n      "nom": "488 Challenge EVO (B)"\n    },\n    {\n      "voiture": 187,\n      "nom": "AF8 Falcon Edition (B)"\n    },\n    {\n      "voiture": 286,\n      "nom": "E-R9 (B)"\n    },\n    {\n      "voiture": 150,\n      "nom": "Essenza SCV12 (B)"\n    },\n    {\n      "voiture": 100,\n      "nom": "F1LM (B)"\n    },\n    {\n      "voiture": 123,\n      "nom": "GT MK II (B)"\n    },\n    {\n      "voiture": 208,\n      "nom": "R390 GT1 (B)"\n    },\n    {\n      "voiture": 193,\n      "nom": "Reventón Roadster (B)"\n    },\n    {\n      "voiture": 244,\n      "nom": "Revuelto (B)"\n    },\n    {\n      "voiture": 282,\n      "nom": "SC63 (B)"\n    },\n    {\n      "voiture": 257,\n      "nom": "Solus GT (B)"\n    },\n    {\n      "voiture": 157,\n      "nom": "TSR-S (B)"\n    },\n    {\n      "voiture": 172,\n      "nom": "007S (A)"\n    },\n    {\n      "voiture": 109,\n      "nom": "911 GT2 RS Clubsport (A)"\n    },\n    {\n      "voiture": 251,\n      "nom": "935 (2019) (A)"\n    },\n    {\n      "voiture": 98,\n      "nom": "AT96 Track Version (A)"\n    },\n    {\n      "voiture": 281,\n      "nom": "Asfanè (A)"\n    },\n    {\n      "voiture": 191,\n      "nom": "Countach LPI 800-4 (A)"\n    },\n    {\n      "voiture": 254,\n      "nom": "P72 (A)"\n    },\n    {\n      "voiture": 118,\n      "nom": "SC18 (A)"\n    },\n    {\n      "voiture": 165,\n      "nom": "SC20 (A)"\n    },\n    {\n      "voiture": 278,\n      "nom": "Utopia Coupé (A)"\n    },\n    {\n      "voiture": 246,\n      "nom": "XJR-9 (A)"\n    },\n    {\n      "voiture": 163,\n      "nom": "Zonda HP Barchetta (A)"\n    },\n    {\n      "voiture": 176,\n      "nom": "Zonda R (A)"\n    },\n    {\n      "voiture": 214,\n      "nom": "Bolide (S)"\n    },\n    {\n      "voiture": 261,\n      "nom": "CC850 (S)"\n    },\n    {\n      "voiture": 245,\n      "nom": "CCXR (S)"\n    },\n    {\n      "voiture": 200,\n      "nom": "Centodieci (S)"\n    },\n    {\n      "voiture": 268,\n      "nom": "Chiron Super Sport 300+ (S)"\n    },\n    {\n      "voiture": 178,\n      "nom": "Gemera (S)"\n    },\n    {\n      "voiture": 136,\n      "nom": "La Voiture Noire (S)"\n    },\n    {\n      "voiture": 279,\n      "nom": "Lykan Neon (S)"\n    },\n    {\n      "voiture": 104,\n      "nom": "Nevera (S)"\n    },\n    {\n      "voiture": 179,\n      "nom": "RS (S)"\n    },\n    {\n      "voiture": 260,\n      "nom": "S7 Twin Turbo (S)"\n    },\n    {\n      "voiture": 269,\n      "nom": "Sixteen (S)"\n    },\n    {\n      "voiture": 243,\n      "nom": "Sorpasso GT3 (S)"\n    },\n    {\n      "voiture": 222,\n      "nom": "Super Sport (S)"\n    },\n    {\n      "voiture": 166,\n      "nom": "Tachyon Speed (S)"\n    },\n    {\n      "voiture": 119,\n      "nom": "Tuatara (S)"\n    },\n    {\n      "voiture": 264,\n      "nom": "Vayanne (S)"\n    },\n    {\n      "voiture": 181,\n      "nom": "XJ220S TWR (S)"\n    }\n  ],\n  "_note_plans": "One blueprint per purchase; prices remain unchanged."\n}\n'
_CONFIG_SOURCE = 'not-loaded'
PRICE_KEYS = {0: 'cle', 1: 'plans_dores', 2: 'plans_violets', 3: 'piece_doree', 4: 'piece_violette'}
TEMPLATES = {0: 14, 1: 25, 2: 26, 3: 27, 4: 28}      # produits du jeu recopies (Electric R)
CLASS_NAMES = {3: 'D', 2: 'C', 1: 'B', 0: 'A', 4: 'S'}


def config():
    """Load the external catalog when available; always fall back to the copy packaged in this module."""
    global _CONFIG_SOURCE
    import json
    try:
        with open(CONFIG, encoding='utf-8-sig') as f:
            cfg = json.load(f)
        _CONFIG_SOURCE = 'filesystem'
    except (OSError, ValueError, TypeError):
        try:
            cfg = json.loads(_DEFAULT_CONFIG_JSON)
            _CONFIG_SOURCE = 'embedded-fallback'
        except (ValueError, TypeError):
            _CONFIG_SOURCE = 'invalid'
            return {'actif': False, 'voitures': []}
    if not isinstance(cfg, dict):
        _CONFIG_SOURCE = 'invalid'
        return {'actif': False, 'voitures': []}
    cfg.setdefault('actif', True)
    cfg.setdefault('voitures', [])
    return cfg


def car_prices(v, cfg=None):
    """(prix par emplacement, plans par achat) d'une voiture de la liste"""
    import cardb
    cfg = cfg or config()
    cls = CLASS_NAMES.get((cardb.load().get(int(v['voiture'])) or {}).get('class'))
    base = dict((cfg.get('bareme') or {}).get(cls) or {})
    base.update(v.get('prix') or {})
    plans = int(v.get('plans', base.get('plans', 5)))
    return {cat: int(base.get(key, 0) or 0) for cat, key in PRICE_KEYS.items()}, plans


def _added(rec, prods):
    """octets des produits ajoutes"""
    cfg = config()
    if not cfg.get('actif'):
        return []
    byid = {p['id']: p for p in prods}
    have = {p['car'] for p in prods}
    out = []
    for v in cfg['voitures']:
        car = int(v['voiture'])
        if not v.get('actif', True) or car in have:
            continue                              # voiture deja dans la boutique du jeu : pas de doublon
        prices, plans = car_prices(v, cfg)
        for cat, price in prices.items():
            src = byid.get(TEMPLATES[cat])
            if price <= 0 or src is None:
                continue
            raw = bytearray(rec[src['start']:src['end']])
            q = 8 + 2 + (2 if src['kind'] == PART else 0)
            struct.pack_into('<Q', raw, 0, 1000 + 10 * car + cat)
            struct.pack_into('<QQ', raw, q, car, car)
            q += 16
            if raw[q]:
                if src['kind'] == BLUEPRINTS:
                    struct.pack_into('<Q', raw, q + 1, plans)
                q += 9
            else:
                q += 1
            struct.pack_into('<Q', raw, q, price)
            struct.pack_into('<Q', raw, q + 20, cat)       # categorie = emplacement
            _no_rise(raw, src['kind'], cfg)
            out.append(bytes(raw))
    return out


def key_stars(car):
    """etoile a atteindre avant que la cle apparaisse (reglage cle_apres_etoiles : un nombre, ou "max" = toutes les
    etoiles de la voiture, donc tous ses plans), 0 = cle toujours visible"""
    import cardb
    v = config().get('cle_apres_etoiles', 0) or 0
    info = cardb.load().get(int(car)) or {}
    if str(v).lower() == 'max':
        return int(info.get('stars') or 0)
    return min(int(v), int(info.get('stars') or 0))


def key_blueprints_needed(car):
    """plans a reunir en tout avant que la cle apparaisse (0 = cle toujours visible)"""
    import cardb
    stars = key_stars(car)
    info = cardb.load().get(int(car)) or {}
    return sum((info.get('bp') or [])[:stars]) if stars > 1 else 0


def key_hidden(state, car):
    """la cle n'apparait pas encore : voiture pas possedee, etoile pas atteinte et pas assez de plans en tout
    (plans des etoiles deja montees + plans en attente)"""
    need = key_blueprints_needed(car)
    if not need or state is None:
        return False
    import sys
    import cardb
    profile = sys.modules['business'].profile
    v = profile.find_car(state, car)
    if v is not None and (state[v + profile.CAR_OWNED] or state[v + profile.CAR_UNLOCK_ITEM_OWNED]):
        return False                              # voiture ou cle deja possedee : le jeu la met en rupture
    if v is None:
        return True
    tiers = state[v + profile.CAR_UNLOCKED_TIERS]
    if tiers >= key_stars(car):
        return False                              # etoile deja montee (le star up marche sans la cle)
    bp = (cardb.load().get(int(car)) or {}).get('bp') or []
    have = sum(bp[:max(1, tiers)]) + struct.unpack_from('<I', state, v + profile.CAR_BLUEPRINTS)[0]
    return have < need


def _price_at(raw, kind):
    """position du prix dans les octets d'un produit (suivi de la monnaie, de la hausse de prix f32, de la categorie)"""
    q = 8 + 2 + (2 if kind == PART else 0) + 16
    return q + 9 if raw[q] else q + 1


def _no_rise(raw, kind, cfg):
    """hausse de prix a chaque achat ramenee a x1 (reglage hausse_prix, faux par defaut : prix fixes)"""
    if not cfg.get('hausse_prix', False):
        struct.pack_into('<f', raw, _price_at(raw, kind) + 16, 1.0)


def _game_price(rec, p):
    """octets d'un produit du jeu, avec le prix et le nombre de plans du bareme de sa classe (reglage
    bareme_voitures_du_jeu, vrai par defaut) et sans hausse de prix"""
    raw = bytearray(rec[p['start']:p['end']])
    cfg = config()
    if not cfg.get('actif'):
        return bytes(raw)
    _no_rise(raw, p['kind'], cfg)
    if not cfg.get('bareme_voitures_du_jeu', True):
        return bytes(raw)
    prices, plans = car_prices({'voiture': p['car']}, cfg)
    cat = {(KEY, 5): 0, (KEY, 4): 0, (BLUEPRINTS, 4): 1, (BLUEPRINTS, 5): 2, (PART, 4): 3, (PART, 5): 4}.get(
        (p['kind'], p['currency']))
    if cat is None or prices.get(cat, 0) <= 0:
        return bytes(raw)
    q = _price_at(raw, p['kind'])
    if p['kind'] == BLUEPRINTS:
        struct.pack_into('<Q', raw, q - 8, plans)
    struct.pack_into('<Q', raw, q, prices[cat])
    return bytes(raw)


def shop_record(rec=None, state=None):
    """record de la boutique avec les voitures ajoutees (et sans les cles pas encore debloquees pour ce profil)"""
    rec = rec if rec is not None else _original_record()
    prods, end = parse(rec)
    items = [_game_price(rec, p) for p in prods if not (p['kind'] == KEY and key_hidden(state, p['car']))]
    for raw in _added(rec, prods):
        x = parse(bytes(60) + struct.pack('<I', 1) + raw)[0][0]
        if not (x['kind'] == KEY and key_hidden(state, x['car'])):
            items.append(raw)
    if items == [rec[p['start']:p['end']] for p in prods] and len(prods) == len(items):
        return rec                                # rien de change
    out = bytearray(rec[:64]) + b''.join(items) + rec[end:]
    struct.pack_into('<I', out, 60, len(items))
    return bytes(out)


def patch_gdb(gdb, log=print, state=None):
    """base du jeu -> base avec les voitures ajoutees a la boutique du Clash (ou la base recue en cas de souci)"""
    try:
        end = struct.unpack_from('<Q', gdb, 16)[0]
        p = end
        ns = struct.unpack_from('<I', gdb, p)[0]; p += 4
        s0 = p
        for _ in range(ns):
            c = struct.unpack_from('<I', gdb, p + 8)[0]
            p += 12 + 8 * c + 4
        secs = gdb[s0:p]
        nr = struct.unpack_from('<I', gdb, p)[0]; p += 4
        ents = [list(struct.unpack_from('<QQQQ', gdb, p + 32 * i)) for i in range(nr)]
        e = next(x for x in ents if x[3] == RECORD_TYPE)
        old = gdb[e[1]:e[1] + e[2]]
        old_products, _ = parse(old)
        new = shop_record(old, state)
        new_products, _ = parse(new)
        cfg = config()
        visible_cars = len({x['car'] for x in new_products})
        added_count = max(0, len(new_products) - len(old_products))
        log('[CLASH:CATALOG] source=%s active=%r configured_cars=%d original_products=%d visible_products=%d added_net=%d visible_cars=%d record_bytes=%d changed=%r' % (
            _CONFIG_SOURCE, cfg.get('actif'), len(cfg.get('voitures') or []), len(old_products),
            len(new_products), added_count, visible_cars, len(new), new != old))
        if new == old:
            return gdb
        data = bytearray(gdb[:end])
        e[1], e[2] = len(data), len(new); data += new
        struct.pack_into('<Q', data, 16, len(data))
        out = data + struct.pack('<I', ns) + secs + struct.pack('<I', len(ents))
        out += b''.join(struct.pack('<QQQQ', *x) for x in ents)
        import cardb
        name = lambda c: str((cardb.load().get(c) or {}).get('name', c))
        cars = sorted({int(v['voiture']) for v in config()['voitures'] if v.get('actif', True)}) \
            if config().get('actif') else []
        hidden = sorted({p['car'] for p in products().values() if p['kind'] == KEY and key_hidden(state, p['car'])})
        log('Clash : boutique, voitures ajoutees : %s ; cles pas encore visibles : %s'
            % (', '.join(map(name, cars)) or '-',
               ', '.join('%s (%d plans)' % (name(c), key_blueprints_needed(c)) for c in hidden) or '-'))
        return bytes(out)
    except Exception as ex:
        log('Clash : voitures non ajoutees a la boutique (%r)' % (ex,))
        return gdb


# ---- installation dans n'importe quel business.py (une ligne a la fin : import clash_market; clash_market.install()) --
def install():
    """Register only the Clash purchase action; GDB patching is called per session by business.load_gamedata."""
    import sys
    bz = sys.modules.get('business')
    if bz is None:
        import business as bz
    cls = getattr(bz, 'Session')
    current = getattr(cls, 'act_ClubWarsMarketBuy', None)
    if not getattr(current, '_clash', False):
        cls.act_ClubWarsMarketBuy = _buy
    if not hasattr(cls, 'give_car_key'):
        cls.give_car_key = _give_key


def _mods():
    import sys
    bz = sys.modules['business']
    return bz, bz.profile, bz.reactions, bz.gachadb, bz.cardb, getattr(bz, 'log', print)


def _buy(self, r):
    """params u32 produit, u32 monnaie, u32 prix (calcule par le jeu), u32 voiture choisie"""
    bz, profile, reactions, gachadb, cardb, log = _mods()
    pid = r.u32(); cur = r.u32(); price = r.u32(); chosen = r.u32()
    p = products().get(pid)
    if not p or p['currency'] != cur or price < p['price']:
        log('Clash : achat refuse (produit %d, monnaie %d, prix %d, voiture %d)' % (pid, cur, price, chosen))
        return None
    if p['kind'] == KEY:                         # cle d'une voiture deja possedee : refusee, rien n'est debite
        v = profile.find_car(self.state, p['car'])
        if v is not None and (self.state[v + profile.CAR_OWNED] or self.state[v + profile.CAR_UNLOCK_ITEM_OWNED]):
            log('Clash : cle de la voiture %d refusee (voiture ou cle deja possedee)' % p['car'])
            return None
        if key_hidden(self.state, p['car']):
            log('Clash : cle de la voiture %d refusee (pas assez de plans)' % p['car'])
            return None
    try:
        have = profile.get_balance(self.state, cur)
    except KeyError:
        log('Clash : pas de portefeuille pour la monnaie %d' % cur)
        return None
    if have < price:
        log('Clash : pas assez de monnaie %d (%d < %d)' % (cur, have, price))
        return None
    profile.set_balance(self.state, cur, have - price)
    car, amount = p['car'], p['amount']
    if p['kind'] == KEY:
        kids = self.give_car_key(car)
    elif p['kind'] == BLUEPRINTS:
        kids = self.give([{'kind': gachadb.BLUEPRINTS, 'id': car, 'amount': amount}])
    else:
        kids = []
        if profile.find_car(self.state, car) is None:   # voiture pas encore dans le profil : sa fiche d'abord
            profile.give_blueprints(self.state, car, 0)
            kids.append(reactions.car_blueprints(car, 0, 0, 0, 0))
        n = profile.get_epic_parts(self.state, car) or 0
        profile.set_epic_parts(self.state, car, n + amount)
        kids.append(bytes([reactions.SYS_INVENTORY, 0x20, 2]) + struct.pack('<III', car, n, n + amount))
    log('Clash : %s, paye %d' % (describe(p), price))
    return reactions.forest((reactions.wallet_balance(cur, have, have - price), [(k, []) for k in kids]))


_buy._clash = True


def _give_key(self, car):
    """Grant the key item, then let the normal BuyCar action perform the unlock."""
    bz, profile, reactions, gachadb, cardb, log = _mods()
    old_key, new_key, created = profile.give_car_key(self.state, car)
    kids = [reactions.car_ready_to_unlock(car)]
    if created:
        # Match the already-working Legend Store key path: a new car record must be announced
        # before the client sends BuyCar. Do not set CAR_OWNED here.
        kids.append(reactions.car_tiers(car, 0, 1, 0))
    log('Clash key obtained for car %d (%d -> %d; car record created=%s)' %
        (car, old_key, new_key, created))
    return kids
