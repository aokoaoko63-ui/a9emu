"""60 niveaux de garage (comme Asphalt Legends Unite) dans la base du jeu 4.7.0, a chaque connexion.

La 4.7.0 decrit ses niveaux de garage dans A9-business.gdb :
  * la configuration principale (record 0xAB447388) se termine par la liste des couts de chaque niveau :
    u32 19, puis 19 x u64 (0, 4000, 8000 ... 4000000, 5000000) ; le cout d'index i fait passer du niveau i au
    niveau i+1 (le client affiche "valeur - total du niveau actuel / cout du niveau suivant") ;
  * la configuration des packs (record 0x74B13ABA) a 5 listes de 18 entrees, une par niveau :
      @16   18 x {ref pack pub (0xEAC35E13), ref pack premium (0x5EF1A3F9), ref pack classique (0x1A8F6DD1),
                  ref pack sponsor (0x1A8F6DD1)}
      @596  18 x ref pack premium, @744 18 x ref pack classique, @892 18 x ref pack pub, @7636 18 x ref pack sponsor
  * un pack premium (422 octets) : u64, u64 identifiant, u64 ordre, titre, description, 3 emplacements de 100
    octets {u64 1, u64 1, ref tirage (0x3B68F99A), ...}, puis la fin (5 = packs par achat groupe, ...) ;
  * un tirage : u8 1, u8 1, u32 n, n x {u8 1, u8 0 (plans), u64 voiture, u64 quantite, u64 poids, 3 x u8 0}.

  * chaque pack premium / classique a un "jumeau" (record 0x4212E29D, titres STR_GACHA_BOX_TITLE_3641 / 3649) de meme
    "ordre" (u64 a +16), dont le tirage est celui du pack ; les jumeaux sont dans la liste de tous les packs
    (configuration des packs @1040, u32 n + n refs).

On allonge tout a 60 niveaux : couts des niveaux 19 a 60, et pour chaque nouveau niveau un pack premium dont les
tirages contiennent en plus les voitures que Unite ajoute a ce niveau.  Les packs classique, pub et sponsor des
niveaux 19 a 60 sont ceux du niveau 18.  Les records modifies sont recopies en fin de base (les anciens octets
restent, plus rien ne les designe) et la table des matieres est reecrite.
"""
import json
import os
import struct

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, 'data', 'garage60.json')


def setting(name, default=None):
    try:
        with open(CONFIG, encoding='utf-8-sig') as f:
            return json.load(f).get(name, default)
    except (OSError, ValueError, AttributeError):
        return default


def enabled():
    """data/garage60.json {"enabled": false} remet les 18 niveaux du jeu"""
    try:
        with open(CONFIG, encoding='utf-8-sig') as f:
            return bool(json.load(f).get('enabled', True))
    except (OSError, ValueError, AttributeError):
        return True


LEVELS = 60
CONFIG_TYPE = 0xAB447388
GACHA_CONFIG_TYPE = 0x74B13ABA
PREMIUM_TYPE = 0x5EF1A3F9
POOL_TYPE = 0x3B68F99A
NEW_KEY = 0x5A9E600000000000          # cles des records ajoutes
NEW_GACHA_ID = 960000                 # identifiants des nouveaux packs premium : 960000 + niveau
# le u64 a +16 des packs n'est pas un ordre unique : c'est le visuel du pack (33 / 57 pour les packs de showroom,
# 89 pour le premium du niveau 18 ...).  Une valeur inconnue (test 3 : 5021) donne un pack invisible, sans animation.
# Les nouveaux packs gardent donc celle du niveau 18 (copie du record).
ORDER = 0

OLD_STEPS = [0, 4000, 8000, 20000, 40000, 80000, 100000, 150000, 250000, 400000, 600000, 1000000, 1500000,
             2000000, 2500000, 3000000, 3500000, 4000000, 5000000]


def _lin(a, b, n):
    return [round((a + (b - a) * i / (n - 1)) / 50000) * 50000 for i in range(n)]


# cout de chaque niveau (index i : du niveau i au niveau i+1).  Jusqu'au 19 : les valeurs du jeu.  Ensuite une
# courbe douce : niveau 20 = 5 M, etape 1 (21-40) de 0,8 a 1,5 M, etape 2 (41-60) de 1 a 1,8 M, plus une derniere
# valeur pour la barre apres le niveau 60.  Total : niveau 20 = 29 M, 40 = 52 M, 60 = 80 M (la valeur de garage
# de toutes les voitures au maximum est d'environ 115 M).
STEPS = OLD_STEPS + [5000000] + _lin(800000, 1500000, 20) + _lin(1000000, 1800000, 20) + [2000000]
assert len(STEPS) == LEVELS + 1

# voitures ajoutees aux packs premium par niveau (Unite, wiki "Garage level (Asphalt 9)").  Les niveaux 1 a 20 de
# Unite redistribuent les voitures des 18 niveaux de la 4.7.0, deja presentes : on garde les packs du jeu.
UNITE_CARS = {
    # niveaux 19 et 20 : absents de Unite (voitures dans EXTRA_CARS)
    19: [],
    20: [],
    21: [143, 196, 32],   # Infiniti Project Black S, Lamborghini Countach 25th Anniversary (+ Egoista, choix de PhilFox)
    22: [152, 184],   # Ferrari Roma, Lotus Emira
    23: [138, 205],   # BMW i8 Roadster, Renault DeZir
    24: [111, 174],   # Porsche Taycan Turbo S, Saleen S1
    25: [122, 168],   # Chevrolet Corvette Stingray, Drako GTE
    26: [164, 195],   # McLaren Elva, Lamborghini Diablo GT
    27: [71, 116],    # SIN R1 550, Lamborghini Murcielago LP 640 Roadster
    28: [83, 127],    # Ferrari 812 Superfast, Apex AP-0
    29: [180, 183],   # Aston Martin One-77, McLaren Senna GTR
    30: [93, 173],    # Porsche 911 GT3 RS, Nissan GT-R50 Italdesign
    31: [161],        # Lamborghini Aventador SVJ Roadster
    32: [126],        # McLaren Speedtail
    33: [137],        # GT by Citroen
    34: [159],        # Aston Martin Victor
    35: [131],        # Ferrari F8 Tributo
    36: [63],         # Lamborghini Terzo Millennio
    37: [185],        # Vision 1789
    38: [124],        # Aston Martin Valhalla Concept Car
    39: [97],         # Automobili Pininfarina Battista
    40: [154],        # Aston Martin Valkyrie
    41: [147, 171],   # Italdesign DaVinci, Renault TreZor
    42: [102, 156],   # Ford Shelby GR-1, Aston Martin V12 Speedster
    43: [145, 190],   # NIO EP9, Bolwell MK X Nagari 500
    44: [112, 199],   # Porsche 911 GT1 Evolution, Bentley Continental GT Speed
    45: [175, 204],   # Arash AF10, Ferrari Monza SP1
    46: [139, 182],   # Apollo IE, McLaren GT
    47: [128, 188],   # Bentley Mulliner Bacalar, Puritalia Berlinetta
    48: [114, 133],   # Lamborghini Gallardo LP 560-4, Enzo Ferrari
    49: [106, 202],   # Lotus Evija, McLaren 765LT
    50: [110, 125],   # Porsche Carrera GT, Jaguar C-X75
    51: [115],        # Lamborghini Veneno
    52: [192],        # Lamborghini Sesto Elemento
    53: [141],        # Peugeot Onyx
    54: [148],        # Pagani Imola
    55: [130],        # Ferrari SF90 Stradale
    56: [169],        # Rimac Concept_One
    57: [94],         # McLaren Senna
    58: [177],        # Naran Hyper Coupe
    59: [162],        # Bugatti Veyron 16.4 Grand Sport Vitesse
    60: [113],        # Lamborghini Sian FKP 37
}

# voitures en plus des niveaux d'Unite (choix de PhilFox) : les 55 voitures debloquables par plans qui ne sont ni
# dans les 18 niveaux du jeu, ni dans ceux d'Unite, ni a cle (boutique du Clash), ni vedettes de nos showrooms ou des
# Starway a venir (Akylone, LaFerrari Aperta, MC20), ni F40 / Agera RS / 650S GT3 (exclusives a la boutique du Clash).
# Triees par rang max (toutes les etoiles), des plus faibles aux plus fortes : 2 par niveau de 19 a 31, puis 1.
EXTRA_CARS = {
    19: [105, 240],  # Leaf Nismo RC, X-Bow GTX
    20: [218, 283],  # Boxster 25th, 911 Carrera RS 3.8
    21: [211, 262],  # SR1, 370Z Neon Edition
    22: [225, 217],  # F50, R1
    23: [107, 227],  # Civic Type-R, D8 GTO Individual Series
    24: [34, 253],   # Asterion, M4 GT3
    25: [275, 266],  # Huracan STO, Artura
    26: [88, 256],   # Gen 2 Asphalt edition, XJR-15
    27: [209, 259],  # XE SV Project 8, 2022 Showcar Vision AMG
    28: [284, 242],  # P900, Motion
    29: [250, 288],  # CLK-GTR, DB12
    30: [79, 271],   # SLR McLaren, DBS GT Zagato
    31: [289, 272],  # Spéirling, Invencible
    32: [247],       # EVO
    33: [226],       # 600LT Spider
    34: [99],        # ZR1
    35: [203],       # Huayra R
    36: [290],       # GT-R Neon Edition
    37: [197],       # Interceptor
    38: [216],       # 9x8
    39: [277],       # atsGT
    40: [213],       # ME412
    41: [75],        # TS1 GT Anniversary
    42: [263],       # Concept S
    43: [223],       # 2015 GTA Spano
    44: [258],       # M600 Speedster
    45: [58],        # Fenyr SuperSport
    46: [270],       # Team Fordzilla P1
    47: [221],       # FFZERO1_RT
    48: [215],       # ZERO1
    49: [120],       # Bailey Blade GT1
    50: [198],       # Lykan security
    51: [186],       # TS 900 H Racer Pro
    52: [207],       # Drakuma
    53: [142],       # Inferno
    54: [149],       # Evantra Millecavalli
    55: [170],       # 1MW
    56: [140],       # Divo
    57: [206],       # Settimo Cerchio
    58: [144],       # Owl
    59: [285],       # Aurora Tur
    60: [160],       # Venom F5
}
for _lv, _cars in EXTRA_CARS.items():
    UNITE_CARS[_lv] = UNITE_CARS.get(_lv, []) + [c for c in _cars if c not in UNITE_CARS.get(_lv, [])]

# 76 voitures restantes de la base 4.7.0d, reparties uniformement sur les niveaux 1-60.
# Les listes UNITE_CARS/EXTRA_CARS ci-dessus restent intactes: ces ajouts ne deplacent
# aucune voiture deja assignee. Tri initial: rarete (etoiles), rang de serie, classe.
SUPPLEMENTAL_CARS = {
    1: [129],
    2: [48],
    3: [16, 123],
    4: [151],
    5: [187],
    6: [274],
    7: [121, 280],
    8: [117],
    9: [167],
    10: [210, 267],
    11: [194],
    12: [108],
    13: [157],
    14: [132, 158],
    15: [146],
    16: [241],
    17: [189],
    18: [134, 220],
    19: [287],
    20: [201],
    21: [208, 252],
    22: [273],
    23: [282],
    24: [224],
    25: [276, 265],
    26: [163],
    27: [150],
    28: [257],
    29: [193, 59],
    30: [135],
    31: [100],
    32: [155, 244],
    33: [286],
    34: [176],
    35: [172],
    36: [109, 165],
    37: [251],
    38: [219],
    39: [118],
    40: [278, 166],
    41: [279],
    42: [281],
    43: [181, 98],
    44: [57],
    45: [246],
    46: [191],
    47: [243, 254],
    48: [260],
    49: [179],
    50: [222],
    51: [86, 200],
    52: [104],
    53: [212],
    54: [119, 268],
    55: [245],
    56: [136],
    57: [264],
    58: [178, 261],
    59: [214],
    60: [269],
}

# (quantite, poids) des deux entrees d'une voiture dans les tirages du pack premium du niveau 18, par etoiles
ENTRIES = {3: [(6, 1004), (3, 3058)], 4: [(4, 995), (2, 909)], 5: [(3, 1016), (1, 650)], 6: [(3, 1016), (1, 650)]}
# pareil pour le pack classique (tirage unique, melange de plans et de pieces, niveau 18)
RET_ENTRIES = {3: [(2, 147), (1, 804)], 4: [(2, 147), (1, 804)], 5: [(2, 83), (1, 333)], 6: [(2, 83), (1, 333)]}
RETENTION_TYPE = 0x1A8F6DD1
TWIN_TYPE = 0x4212E29D
CAR_TYPE = 164890970          # fiche d'une voiture (0x09D40B5A)
GACHA_LIST = 1040            # liste de tous les packs (u32 n + n refs) dans la configuration des packs


def steps():
    return list(STEPS)


def totals():
    """valeur de garage totale pour atteindre chaque niveau (index 0 = niveau 1)"""
    out, s = [], 0
    for v in STEPS:
        s += v
        out.append(s)
    return out


def level_for(value):
    return min(LEVELS, max(1, sum(1 for t in totals() if value >= t)))


# Progression des cartes premium: garder le roster natif 1-18 et les ajouts Unite 19-60,
# puis ajouter les 76 voitures restantes par rang initial + rarete sans reassignment.
PREMIUM_CLASS_WEIGHTS = {0: 12500, 1: 12500, 2: 45000, 3: 15000, 4: 15000}


def _merge_assignments(native, meta):
    assigned = dict(native)
    for level, cars in sorted(UNITE_CARS.items()):
        for cid in cars:
            if cid in meta:
                assigned.setdefault(cid, level)
    for level, cars in sorted(SUPPLEMENTAL_CARS.items()):
        for cid in cars:
            if cid in meta:
                assigned.setdefault(cid, level)
    missing = sorted(set(meta) - set(assigned),
                     key=lambda cid: (meta[cid].get('stars', 4), meta[cid].get('rank', 0),
                                      meta[cid].get('class', 9), cid))
    if missing:
        for i, cid in enumerate(missing):
            level = 1 + int((i * (LEVELS - 1) + max(1, len(missing) - 1) // 2) // max(1, len(missing) - 1))
            assigned[cid] = min(LEVELS, max(1, level))
    return assigned


def _server_premium_pools(car_ids, meta, amounts_main=None, amounts_guaranteed=None):
    amounts_main = amounts_main or {}
    amounts_guaranteed = amounts_guaranteed or {}
    ids = sorted(set(car_ids) & set(meta))
    grouped = {cls: [cid for cid in ids if meta[cid].get('class') == cls] for cls in range(5)}
    main = []
    present = [(cls, group, PREMIUM_CLASS_WEIGHTS.get(cls, 0))
               for cls, group in grouped.items() if group and PREMIUM_CLASS_WEIGHTS.get(cls, 0) > 0]
    class_weight_sum = sum(weight for _, _, weight in present)
    class_totals = {}
    if class_weight_sum:
        remainders = []
        used = 0
        for cls, group, weight in present:
            total = 100000 * weight
            whole, rem = divmod(total, class_weight_sum)
            class_totals[cls] = whole
            used += whole
            remainders.append((rem, cls))
        # Largest-remainder rounding keeps the main pool at exactly 100000 weight.
        for _, cls in sorted(remainders, key=lambda row: (-row[0], row[1]))[:100000 - used]:
            class_totals[cls] += 1
    for cls, group, _ in present:
        base, rem = divmod(class_totals[cls], len(group))
        for i, cid in enumerate(group):
            old = amounts_main.get(cid, [])
            amount = sorted(old)[len(old) // 2] if old else 3
            main.append({'kind': 0, 'id': cid, 'amount': amount, 'weight': base + (1 if i < rem else 0)})
    guaranteed = []
    if ids:
        base, rem = divmod(100000, len(ids))
        for i, cid in enumerate(ids):
            old = amounts_guaranteed.get(cid, [])
            amount = sorted(old)[len(old) // 2] if old else 3
            guaranteed.append({'kind': 0, 'id': cid, 'amount': amount, 'weight': base + (1 if i < rem else 0)})
    return [main, guaranteed]


def _raw_pool_entries(car_ids, meta, amounts_main, amounts_guaranteed):
    pools = _server_premium_pools(car_ids, meta, amounts_main, amounts_guaranteed)
    out = []
    for pool in pools:
        out.append([b'\x01\x00' + struct.pack('<QQQ', int(r['id']), int(r['amount']), int(r['weight'])) + b'\x00\x00\x00'
                    for r in pool])
    return out


def _amount_maps_from_server_packs(base, gachadb):
    main, guaranteed = {}, {}
    for pack in base.get('premium', []):
        pools = pack.get('pools', [])
        for slot, target in ((0, main), (1, guaranteed)):
            if slot >= len(pools):
                continue
            for reward in pools[slot]:
                if reward.get('kind') == gachadb.BLUEPRINTS and reward.get('amount', 0) > 0:
                    target.setdefault(int(reward['id']), []).append(int(reward['amount']))
    return main, guaranteed


# ---- base du jeu ---------------------------------------------------------------------------------------------
def _toc(b):
    rev, start, end = struct.unpack_from('<QQQ', b, 0)
    p = end
    ns = struct.unpack_from('<I', b, p)[0]; p += 4
    secs_start = p
    for _ in range(ns):
        c = struct.unpack_from('<I', b, p + 8)[0]
        p += 12 + 8 * c + 4
    secs = b[secs_start:p]
    nr = struct.unpack_from('<I', b, p)[0]; p += 4
    ents = [list(struct.unpack_from('<QQQQ', b, p + 32 * i)) for i in range(nr)]
    return rev, start, end, ns, secs, ents


def _pool_read(d):
    n = struct.unpack_from('<I', d, 2)[0]; p = 6; out = []
    for _ in range(n):
        out.append(d[p:p + 29]); p += 29
    return d[:2], out


def _pool_append(raw, entries):
    """tirage (octets) + entrees a la fin (le tirage peut contenir des entrees de longueurs differentes)"""
    n = struct.unpack_from('<I', raw, 2)[0]
    return raw[:2] + struct.pack('<I', n + len(entries)) + raw[6:] + b''.join(entries)


def _pool_write(head, entries):
    return head + struct.pack('<I', len(entries)) + b''.join(entries)


def _bp_entry(car, amount, weight):
    return b'\x01\x00' + struct.pack('<QQQ', car, amount, weight) + b'\x00\x00\x00'


def _extend_vec(d, at, n_old, item, new_items):
    """d = bytearray du record ; vecteur u32 n + n x item octets a 'at' ; on ajoute new_items a la fin"""
    assert struct.unpack_from('<I', d, at)[0] == n_old
    end = at + 4 + n_old * item
    d[end:end] = b''.join(new_items)
    struct.pack_into('<I', d, at, n_old + len(new_items))


def _car_with_level(d, level):
    """fiche de voiture avec son niveau de garage, ou None si le champ n'est pas reconnu (ou deja rempli)"""
    found = []
    for o in range(0, len(d) - 33):
        a, a5, a10 = struct.unpack_from('<3Q', d, o)
        if a in (10, 20, 40) and a5 == 5 * a and a10 == 10 * a and d[o + 24] in (0, 1):
            found.append(o + 24)
    if len(found) != 1:
        return None
    o = found[0]
    if d[o] == 1:                       # deja un niveau (pack des niveaux 1 a 18) : on le garde
        return None
    return d[:o] + b'\x01' + struct.pack('<Q', level) + d[o + 1:]


def patch(gdb, log=print):
    """base du jeu (octets) -> base a 60 niveaux de garage.  En cas de souci on rend la base d'origine."""
    try:
        return _patch(bytearray(gdb), log)
    except Exception as e:
        log('Garage 60 niveaux : base non modifiee (%r)' % (e,))
        return gdb


def car_stars():
    import cardb
    meta = cardb.load()
    ids = {c for cars in UNITE_CARS.values() for c in cars}
    ids.update(c for cars in SUPPLEMENTAL_CARS.values() for c in cars)
    return {c: (meta.get(c) or {}).get('stars', 4) for c in ids}


def _native_assignments_from_gdb(b, ents, byk, levels, meta, rec):
    """Find the first native premium level for each car in the untouched 1..18 GDB pools."""
    native = {}
    amounts_main, amounts_guaranteed = {}, {}
    for level, level_row in enumerate(levels, 1):
        pack_ent = byk[level_row[1]]
        pack = rec(pack_ent)
        title_n = struct.unpack_from('<I', pack, 24)[0]
        q = 28 + title_n
        slots_at = q + 4 + struct.unpack_from('<I', pack, q)[0]
        refs = [struct.unpack_from('<Q', pack, slots_at + 100 * slot + 16)[0] for slot in range(2)]
        for slot, ref in enumerate(refs):
            raw = rec(byk[ref])
            _, entries = _pool_read(raw)
            target = amounts_main if slot == 0 else amounts_guaranteed
            for entry in entries:
                if entry[:2] != b'\x01\x00':
                    continue
                cid, amount, weight = struct.unpack_from('<QQQ', entry, 2)
                if cid in meta:
                    # Only the main pool determines first availability. The guaranteed
                    # pool is a duplicate/bonus channel and must not unlock cars early.
                    if slot == 0:
                        native.setdefault(cid, level)
                    if amount > 0:
                        target.setdefault(cid, []).append(amount)
    return native, amounts_main, amounts_guaranteed


def _append_pool_record(key, head, entries, new_recs):
    new_recs.append((key, POOL_TYPE, _pool_write(head, entries)))
    return key


def _patch(b, log):
    rev, start, end, ns, secs, ents = _toc(b)
    byk = {e[0]: e for e in ents}
    rec = lambda e: bytes(b[e[1]:e[1] + e[2]])
    cfg = next(e for e in ents if e[3] == CONFIG_TYPE)
    gcf = next(e for e in ents if e[3] == GACHA_CONFIG_TYPE)

    # 1. couts des niveaux : derniere liste de la configuration principale
    c = bytearray(rec(cfg))
    old = struct.pack('<I', len(OLD_STEPS)) + struct.pack('<%dQ' % len(OLD_STEPS), *OLD_STEPS)
    i = c.rfind(old)
    if i < 0:
        raise ValueError('table des niveaux de garage introuvable')
    c[i:i + len(old)] = struct.pack('<I', len(STEPS)) + struct.pack('<%dQ' % len(STEPS), *STEPS)

    # 2. packs : un pack premium par nouveau niveau, tirages du niveau 18 + voitures de Unite
    g = bytearray(rec(gcf))
    lvl = [struct.unpack_from('<4Q', g, 20 + 32 * k) for k in range(18)]       # (pub, premium, classique, sponsor)
    prem18 = byk[lvl[17][1]]
    p18 = rec(prem18)
    n1 = struct.unpack_from('<I', p18, 24)[0]; q = 28 + n1
    slots_at = q + 4 + struct.unpack_from('<I', p18, q)[0]
    pool_refs = [struct.unpack_from('<Q', p18, slots_at + 100 * slot + 16)[0] for slot in range(2)]
    heads = [_pool_read(rec(byk[ref]))[0] for ref in pool_refs]
    import cardb
    meta = cardb.load()
    stars = {cid: info.get('stars', 4) for cid, info in meta.items()}
    new_recs = []; prem_keys = {}; ret_keys = {}; key = NEW_KEY; packs = []; twins = []
    updated_records = {}
    gl_n = struct.unpack_from('<I', g, GACHA_LIST)[0]
    glist = [struct.unpack_from('<Q', g, GACHA_LIST + 4 + 8 * i)[0] for i in range(gl_n)]

    def twin_of(order):
        for k in glist:
            e = byk.get(k)
            if e and e[3] == TWIN_TYPE:
                d = rec(e)
                if struct.unpack_from('<Q', d, 16)[0] == order:
                    n = struct.unpack_from('<I', d, 24)[0]; q = 28 + n
                    return d, q + 4 + struct.unpack_from('<I', d, q)[0]
        raise ValueError('jumeau du pack d\'ordre %d introuvable' % order)
    twin_p, twin_p_slot = twin_of(struct.unpack_from('<Q', p18, 16)[0])
    # groupe (u64 a +16) : partage par un pack et ses variantes (jumeau 286 octets, variante 292 / sponsor 303).
    # "groupes_uniques" : chaque nouveau niveau a son groupe (5000 + niveau / 5100 + niveau) et ses variantes ;
    # sinon les nouveaux packs reprennent le groupe du niveau 18 (89 / 99), dont le jeu connait le visuel.
    unique = bool(setting('groupes_uniques', False))

    def members(group, skip):
        out = []
        for e in ents:
            if e[3] in (TWIN_TYPE, RETENTION_TYPE) and e[2] > 40 and e[0] not in skip:
                d = rec(e)
                if struct.unpack_from('<Q', d, 16)[0] == group:
                    n = struct.unpack_from('<I', d, 24)[0]; q = 28 + n
                    out.append((e, d, q + 4 + struct.unpack_from('<I', d, q)[0]))
        return out
    # Rebuild the visible premium pools for original levels 1..18 so the client sees
    # exactly the same cumulative roster that the server will roll.
    native, amounts_main, amounts_guaranteed = _native_assignments_from_gdb(b, ents, byk, lvl, meta, rec)
    assigned = _merge_assignments(native, meta)
    for level in range(1, 19):
        pack_ent = byk[lvl[level - 1][1]]
        pack_body = bytearray(rec(pack_ent))
        title_n = struct.unpack_from('<I', pack_body, 24)[0]
        q = 28 + title_n
        level_slots_at = q + 4 + struct.unpack_from('<I', pack_body, q)[0]
        available = [cid for cid, first_level in assigned.items() if first_level <= level]
        server_pools = _server_premium_pools(available, meta, amounts_main, amounts_guaranteed)
        new_pool_keys = []
        for slot in range(2):
            entries = [b'\x01\x00' + struct.pack('<QQQ', int(reward['id']), int(reward['amount']),
                                                 int(reward['weight'])) + b'\x00\x00\x00'
                       for reward in server_pools[slot]]
            key += 1
            new_pool_keys.append(_append_pool_record(key, heads[slot], entries, new_recs))
        struct.pack_into('<Q', pack_body, level_slots_at + 16, new_pool_keys[0])
        struct.pack_into('<Q', pack_body, level_slots_at + 116, new_pool_keys[1])
        updated_records[pack_ent[0]] = (pack_ent, bytes(pack_body))
        group = struct.unpack_from('<Q', pack_body, 16)[0]
        for twin_ent in ents:
            if twin_ent[3] != TWIN_TYPE or twin_ent[2] <= 40:
                continue
            twin_body = bytearray(rec(twin_ent))
            if struct.unpack_from('<Q', twin_body, 16)[0] != group:
                continue
            twin_title_n = struct.unpack_from('<I', twin_body, 24)[0]
            twin_q = 28 + twin_title_n
            twin_slot = twin_q + 4 + struct.unpack_from('<I', twin_body, twin_q)[0]
            struct.pack_into('<Q', twin_body, twin_slot + 16, new_pool_keys[0])
            updated_records[twin_ent[0]] = (twin_ent, bytes(twin_body))
    pgroup = struct.unpack_from('<Q', p18, 16)[0]
    p_extra = [m for m in members(pgroup, set()) if m[0][2] not in (286, 422)]      # variante 292
    new_sponsor = {}
    r18 = rec(byk[lvl[17][2]])
    n1 = struct.unpack_from('<I', r18, 24)[0]; q = 28 + n1
    rslot = q + 4 + struct.unpack_from('<I', r18, q)[0]
    ret_pool = rec(byk[struct.unpack_from('<Q', r18, rslot + 16)[0]])
    twin_r, twin_r_slot = twin_of(struct.unpack_from('<Q', r18, 16)[0])
    rgroup = struct.unpack_from('<Q', r18, 16)[0]
    r_extra = [m for m in members(rgroup, {lvl[17][2]}) if m[0][2] not in (286, 302)]  # sponsor 303
    for level in range(19, LEVELS + 1):
        free_cars = UNITE_CARS.get(level, [])

        # Keep the existing free-pack behavior and roster; supplemental cars are premium/store only.
        if free_cars:
            ret_pool = _pool_append(ret_pool, [_bp_entry(car, amount, weight) for car in free_cars
                                               for amount, weight in RET_ENTRIES.get(stars.get(car, 4), RET_ENTRIES[4])])
            key += 1; rp = key
            new_recs.append((rp, POOL_TYPE, ret_pool))
            t = bytearray(twin_r)
            struct.pack_into('<Q', t, 8, NEW_GACHA_ID + 300 + level)
            struct.pack_into('<Q', t, twin_r_slot + 16, rp)
            key += 1
            new_recs.append((key, TWIN_TYPE, bytes(t))); twins.append(key)
            r = bytearray(r18)
            struct.pack_into('<Q', r, 8, NEW_GACHA_ID + 100 + level)
            struct.pack_into('<Q', r, rslot + 16, rp)
            if unique:
                struct.pack_into('<Q', r, 16, 5100 + level)
                struct.pack_into('<Q', t, 16, 5100 + level)
                new_recs[-1] = (new_recs[-1][0], TWIN_TYPE, bytes(t))
                for e, d, sl in r_extra:
                    x = bytearray(d)
                    struct.pack_into('<QQ', x, 8, NEW_GACHA_ID + 400 + level, 5100 + level)
                    key += 1
                    new_recs.append((key, e[3], bytes(x))); new_sponsor[level] = key
            key += 1
            new_recs.append((key, RETENTION_TYPE, bytes(r)))
            ret_keys[level] = key
        else:
            ret_keys[level] = ret_keys.get(level - 1, lvl[17][2])

        # Premium pool is rebuilt from the full assigned roster for this level.
        available = [cid for cid, first_level in assigned.items() if first_level <= level]
        server_pools = _server_premium_pools(available, meta, amounts_main, amounts_guaranteed)
        keys = []
        for slot in range(2):
            entries = [b'\x01\x00' + struct.pack('<QQQ', int(reward['id']), int(reward['amount']),
                                                 int(reward['weight'])) + b'\x00\x00\x00'
                       for reward in server_pools[slot]]
            key += 1; keys.append(key)
            new_recs.append((key, POOL_TYPE, _pool_write(heads[slot], entries)))

        # Visible twin and premium pack use the same cumulative pool as the server.
        t = bytearray(twin_p)
        struct.pack_into('<Q', t, 8, NEW_GACHA_ID + 200 + level)
        struct.pack_into('<Q', t, twin_p_slot + 16, keys[0])
        key += 1
        new_recs.append((key, TWIN_TYPE, bytes(t))); twins.append(key)
        if unique:
            struct.pack_into('<Q', t, 16, 5000 + level)
            new_recs[-1] = (new_recs[-1][0], TWIN_TYPE, bytes(t))
            for e, d, sl in p_extra:
                x = bytearray(d)
                struct.pack_into('<QQ', x, 8, NEW_GACHA_ID + 500 + level, 5000 + level)
                struct.pack_into('<Q', x, sl + 16, keys[0])
                key += 1
                new_recs.append((key, e[3], bytes(x))); twins.append(key)
        p = bytearray(p18)
        struct.pack_into('<Q', p, 8, NEW_GACHA_ID + level)
        if unique:
            struct.pack_into('<Q', p, 16, 5000 + level)
        for slot in range(2):
            struct.pack_into('<Q', p, slots_at + 100 * slot + 16, keys[slot])
        key += 1
        new_recs.append((key, PREMIUM_TYPE, bytes(p)))
        prem_keys[level] = key
        packs.append(level)
    new_levels = range(19, LEVELS + 1)
    # les listes, de la fin vers le debut pour garder les positions
    spon = {}
    for L in new_levels:
        spon[L] = new_sponsor.get(L, spon.get(L - 1, lvl[17][3]))
    _extend_vec(g, 7636, 18, 8, [struct.pack('<Q', spon[L]) for L in new_levels])
    _extend_vec(g, GACHA_LIST, gl_n, 8, [struct.pack('<Q', k) for k in twins])
    _extend_vec(g, 892, 18, 8, [struct.pack('<Q', lvl[17][0])] * len(new_levels))
    _extend_vec(g, 744, 18, 8, [struct.pack('<Q', ret_keys[L]) for L in new_levels])
    _extend_vec(g, 596, 18, 8, [struct.pack('<Q', prem_keys[L]) for L in new_levels])
    _extend_vec(g, 16, 18, 32, [struct.pack('<4Q', lvl[17][0], prem_keys[L], ret_keys[L], spon[L])
                                for L in new_levels])

    # 3. fiches des voitures : niveau de garage (optionnel) pour "Info niveau garage"
    want = dict(assigned)
    cars_done = []; car_bodies = []
    for e in ents:
        if e[3] != CAR_TYPE or e[2] < 40:
            continue
        cid = struct.unpack_from('<Q', b, e[1])[0]
        if cid not in want:
            continue
        body = _car_with_level(rec(e), want[cid])
        if body is not None:
            car_bodies.append((e, body)); cars_done.append(cid)

    # 4. reecriture : records modifies et nouveaux en fin de donnees, puis la table des matieres
    data = bytearray(b[:end])
    changed_bodies = [(cfg, c), (gcf, g)] + [updated_records[k] for k in sorted(updated_records)] + car_bodies
    for e, body in changed_bodies:
        e[1], e[2] = len(data), len(body); data += body
    for k, t, body in new_recs:
        ents.append([k, len(data), len(body), t]); data += body
    struct.pack_into('<Q', data, 16, len(data))
    out = data + struct.pack('<I', ns) + secs + struct.pack('<I', len(ents))
    out += b''.join(struct.pack('<QQQQ', *e) for e in ents)
    log('Garage 60 niveaux : %d packs premium ajoutes (niveaux %s), %d voitures avec leur niveau, base %d -> %d octets'
        % (len(packs), '%d-%d' % (packs[0], packs[-1]) if packs else '-', len(cars_done), len(b), len(out)))
    missing = sorted(set(want) - set(cars_done))
    if missing:
        log('Garage 60 niveaux : niveau non ecrit pour les voitures %s' % missing)
    return bytes(out)


def server_packs(base):
    """Return cumulative premium/free packs for garage levels 1..60.

    Native assignments 1..18 and the existing Unite/EXTRA_CARS schedule remain unchanged.
    Only previously-unassigned cars are added through SUPPLEMENTAL_CARS.
    """
    import cardb, gachadb
    meta = cardb.load()
    native = {}
    for level, pack in enumerate(base.get('premium', [])[:18], 1):
        pools = pack.get('pools', [])
        if not pools:
            continue
        for reward in pools[0]:
            if reward.get('kind') == gachadb.BLUEPRINTS and reward.get('id') in meta:
                native.setdefault(int(reward['id']), level)
    assigned = _merge_assignments(native, meta)
    amounts_main, amounts_guaranteed = _amount_maps_from_server_packs(base, gachadb)

    premium = []
    template = base['premium'][17]
    for level in range(1, LEVELS + 1):
        available = [cid for cid, first_level in assigned.items() if first_level <= level]
        pools = _server_premium_pools(available, meta, amounts_main, amounts_guaranteed)
        if level <= len(base['premium']):
            pack = dict(base['premium'][level - 1])
        else:
            pack = dict(template)
            pack['id'] = NEW_GACHA_ID + level
            pack['order'] = template.get('order', 89)
        pack['pools'] = pools
        premium.append(pack)

    # Keep the archive's existing free-pack progression for Unite/EXTRA_CARS only;
    # the newly supplemented 76 cars are premium/store unlocks, not free-pack changes.
    retention = list(base['retention'][:18])
    free_template = base['retention'][17]
    free_pool = list(free_template['pools'][0])
    stars = car_stars()
    for level in range(19, LEVELS + 1):
        for car in UNITE_CARS.get(level, []):
            st = stars.get(car, 4)
            free_pool.extend({'kind': gachadb.BLUEPRINTS, 'id': car, 'amount': amount, 'weight': weight}
                             for amount, weight in RET_ENTRIES.get(st, RET_ENTRIES[4]))
        pack = dict(free_template)
        pack['id'] = NEW_GACHA_ID + 100 + level
        pack['pools'] = [list(free_pool)] + [list(x) for x in free_template['pools'][1:]]
        retention.append(pack)
    return premium, retention

