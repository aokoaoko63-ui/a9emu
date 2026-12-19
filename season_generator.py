"""Deterministic 100-tier Legend Pass generator for the legacy 4.7.0d client.

The old 50 XP milestones are preserved as odd-numbered levels; one interpolated
level is inserted between each milestone. This doubles the visible tier count
without doubling the total XP grind. Every free and premium level has a reward.
Season packs remain server-internal kind 9 and are displayed as one supported Wild Card marker; claiming still opens the pack and rolls three cards.
"""
import random

TIER_COUNT = 100
FREE_BLUEPRINT_TOTAL = 28            # 20% fewer free-lane direct blueprints; 7 moved to premium
FREE_CREDIT_TOTAL = 700_000          # +40% from 500,000
FREE_IMPORT_PACK_TOTAL = 3           # rounded from 2 * 1.4
FREE_SEASON_PACK_TOTAL = 2           # rounded from 1 * 1.4
PREMIUM_BLUEPRINT_TOTAL = 74         # +7 direct BPs moved from free lane; total pass BP count preserved
PREMIUM_CREDIT_TOTAL = 3_125_000     # 15 x 75k + 20 x 100k; final tier adds 1M
PREMIUM_TOKEN_TOTAL = 2_255          # 13 x 135 plus final-tier 500
PREMIUM_SEASON_PACK_TOTAL = 56       # unchanged; server-side Gacha opens
PREMIUM_IMPORT_PACK_TOTAL = 4        # unchanged
PREMIUM_COSMETIC_TOTAL = 17          # preserve only real GDB-verified parts
PREMIUM_BONUS_BP_TOTAL = 15          # 8 double-tier + 2 triple-tier + 5 final-tier BPs
PREMIUM_DOUBLE_TIERS = (12, 24, 36, 48, 60, 72, 84, 96)
PREMIUM_TRIPLE_BONUS_TIER = 80
PREMIUM_FINAL_TIER = 100
MAIN_PRIZE_BLUEPRINT_SHARE_MIN = 0.50
MAIN_PRIZE_BLUEPRINT_SHARE_MAX = 0.60  # exact per-season share of all direct car blueprints
PACK_MILESTONES = (8, 16, 24, 32, 40, 48, 56, 64, 72, 80, 88, 96)
PACK_COUNTS = (5, 5, 5, 5, 5, 5, 5, 5, 4, 4, 4, 4)  # exactly 56; claim handler limit is 5

WILDCARD_REWARDS = ((14,1,1),(38,0,1),(62,2,1),(74,3,1),(86,4,1))
LAMBORGHINI_ROSTER = [(31, 'Lamborghini Centenario', 4, 'epic'), (32, 'Lamborghini Egoista', 4, 'epic'), (33, 'Lamborghini Aventador SV Coupé', 0, 'epic'), (34, 'Lamborghini Asterion', 1, 'rare'), (63, 'Lamborghini Terzo Millennio', 4, 'epic'), (77, 'Lamborghini Huracán EVO Spyder', 1, 'rare'), (80, 'Lamborghini Aventador J', 0, 'epic'), (114, 'Lamborghini Gallardo LP 560-4', 2, 'uncommon'), (115, 'Lamborghini Veneno', 4, 'epic'), (118, 'Lamborghini SC18', 0, 'epic'), (150, 'Lamborghini Essenza SCV12', 1, 'rare'), (161, 'Lamborghini Aventador SVJ Roadster', 0, 'epic'), (165, 'Lamborghini SC20', 0, 'epic'), (191, 'Lamborghini Countach LPI 800-4', 0, 'epic'), (192, 'Lamborghini Sesto Elemento', 1, 'rare'), (194, 'Lamborghini Miura Concept', 2, 'uncommon'), (196, 'Lamborghini Countach 25th Anniversary', 3, 'uncommon'), (244, 'Lamborghini Revuelto', 1, 'rare'), (272, 'Lamborghini Invencible', 1, 'rare'), (275, 'Lamborghini Huracan STO', 1, 'rare')]
LAMBORGHINI_RARITY_WEIGHTS = {'epic':20000,'rare':30000,'uncommon':50000}


def _lamborghini_pack_pool():
    try:
        import cardb
        db=cardb.load()
    except Exception as exc:
        raise RuntimeError('cannot validate Lamborghini pool against game GDB: %r' % (exc,))
    groups={k:[] for k in ('epic','rare','uncommon')}
    for cid,name,expected_class,rarity in LAMBORGHINI_ROSTER:
        rec=db.get(cid)
        if not rec or rec.get('class')!=expected_class:
            raise ValueError('Lamborghini car definition/class mismatch: %s %r' % (cid,rec))
        groups[rarity].append((cid,name,expected_class,rarity))
    pool=[]
    for rarity in ('epic','rare','uncommon'):
        q,r=divmod(LAMBORGHINI_RARITY_WEIGHTS[rarity],len(groups[rarity]))
        for i,(cid,name,cls,rar) in enumerate(groups[rarity]):
            pool.append({'id':cid,'name':name,'class':cls,'rarity':rar,'weight':q+(1 if i<r else 0)})
    if sum(x['weight'] for x in pool)!=100000:
        raise AssertionError('Lamborghini pack-pool weights do not total 100000')
    return pool

def expand_xp_thresholds(xp_thresholds):
    """Expand original 50 thresholds to 100 strictly increasing thresholds.

    Original milestones remain at levels 1,3,...,99. Inserted even milestones
    split the XP distance to the next original milestone. Level 100 adds half
    of the final observed interval so the last milestone stays reachable.
    """
    values = [int(x) for x in xp_thresholds]
    if len(values) == TIER_COUNT:
        if any(values[i] >= values[i+1] for i in range(len(values)-1)):
            raise ValueError('100 XP thresholds must be strictly increasing')
        return values
    if len(values) != 50:
        raise ValueError('expected 50 source XP thresholds or 100 expanded thresholds')
    if any(values[i] >= values[i+1] for i in range(len(values)-1)):
        raise ValueError('50 source XP thresholds must be strictly increasing')
    out = []
    for i, value in enumerate(values):
        out.append(value)
        if i < len(values)-1:
            nxt = values[i+1]
            middle = value + max(1, (nxt-value)//2)
        else:
            step = values[-1]-values[-2]
            middle = value + max(1, step//2)
        out.append(middle)
    if len(out) != TIER_COUNT or any(out[i] >= out[i+1] for i in range(TIER_COUNT-1)):
        raise AssertionError('expanded XP thresholds are not 100 strictly increasing values')
    return out

def _weighted_cars(rng, cars, count, main_car=None, main_count=None):
    """Build an exact-count blueprint assignment; the caller may pin a season-wide share."""
    cars=list(cars)
    if not cars or count<=0:
        return []
    if main_car in cars and main_count is not None:
        others=[car for car in cars if car != main_car]
        if not others and int(main_count) != int(count):
            raise ValueError('cannot assign non-main blueprints without support cars')
        main_count=max(0,min(int(count),int(main_count)))
        out=[main_car]*main_count
        if count-main_count:
            out.extend(rng.choice(others) for _ in range(count-main_count))
        rng.shuffle(out)
        return out
    if main_car in cars:
        others=[car for car in cars if car != main_car]
        return rng.choices(cars,weights=[0.55 if c==main_car else 0.45/max(1,len(others)) for c in cars],k=count)
    return rng.choices(cars,k=count)

# All 13 Porsche car records below are present in the supplied 4.7.0d GDB and
# have a decoded car blueprint/upgrades record. Class values are checked at build/runtime.
PORSCHE_PACK_ROSTER = (
    (41,  'Porsche 718 Cayman',                  '718 Cayman',                  3),
    (53,  'Porsche 918 Spyder',                  '918 Spyder',                  0),
    (85,  'Porsche 911 Targa 4S',                '911 Targa 4S',                3),
    (93,  'Porsche 911 GT3 RS',                  '911 GT3 RS',                  1),
    (108, 'Porsche 718 Cayman GT4 Clubsport',    '718 Cayman GT4 Clubsport',    2),
    (109, 'Porsche 911 GT2 RS Clubsport',        '911 GT2 RS Clubsport',        0),
    (110, 'Porsche Carrera GT',                  'Carrera GT',                  1),
    (111, 'Porsche Taycan Turbo S',              'Taycan Turbo S',              3),
    (112, 'Porsche 911 GT1 Evolution',            '911 GT1 Evolution',            1),
    (218, 'Porsche Boxster 25th',                'Boxster 25th',                2),
    (251, 'Porsche 935 (2019)',                  '935 (2019)',                  0),
    (252, 'Porsche Panamera Turbo S',            'Panamera Turbo S',            2),
    (283, 'Porsche 911 Carrera RS 3.8',          '911 Carrera RS 3.8',          3),
)

BONUS_BLUEPRINT_ROSTER = (
    ('BMW M4 GTS', 9), ('BMW 3.0 CSL Hommage', 11), ('BMW i8 Roadster', 138),
    ('Nissan GT-R Nismo', 51), ('McLaren Senna', 94), ('Ferrari F12tdf', 21),
    ('Aston Martin DB11', 47), ('Bugatti Chiron', 12),
)


def _porsche_pack_pool():
    import cardb
    db=cardb.load()
    for cid, display_name, db_name, expected_class in PORSCHE_PACK_ROSTER:
        rec=db.get(cid)
        if not rec or rec.get('name') != db_name or int(rec.get('class',-1)) != expected_class:
            raise ValueError('Porsche GDB roster mismatch for %s id=%d record=%r' % (display_name,cid,rec))
    q,r=divmod(100000,len(PORSCHE_PACK_ROSTER))
    return [{'id':cid,'name':name,'class':cls,'weight':q+(1 if i<r else 0)}
            for i,(cid,name,_db_name,cls) in enumerate(PORSCHE_PACK_ROSTER)]


def _featured_fallback_pool(ids, cars):
    if len(ids)==3:
        weights=(45000,35000,20000)
    else:
        q,r=divmod(100000,len(ids)); weights=tuple(q+(1 if i<r else 0) for i in range(len(ids)))
    return [{'id':int(cid),'name':str(name),'weight':int(weights[i])}
            for i,(cid,name) in enumerate(zip(ids,cars))]


def _random_spread_pack_tiers(rng):
    # Three milestones in each quarter of the pass; the exact levels vary by season seed.
    bands=(range(4,26),range(26,51),range(51,76),range(76,100))
    tiers=[]
    for band in bands:
        tiers.extend(rng.sample(list(band),3))
    rng.shuffle(tiers)
    return tiers


def generate(catalog,preset_key,seed,xp_thresholds,cosmetics,pack_ids=(50058,50000,49965)):
    all_presets=(list(catalog.get('generated_brand_seasons',[]))+list(catalog.get('official_inspirations',[]))+list(catalog.get('historical_specials',[])))
    preset=next((x for x in all_presets if x.get('key')==preset_key),None)
    if preset is None: raise KeyError('unknown season preset: '+str(preset_key))
    ids=[int(x) for x in preset['local_cars']]
    cars=list(preset['car_names'])
    if not (3 <= len(ids) <= 5) or len(cars)!=len(ids) or len(set(ids))!=len(ids):
        raise ValueError('season needs three to five unique featured cars')
    thresholds=expand_xp_thresholds(xp_thresholds)
    if len(cosmetics)>PREMIUM_COSMETIC_TOTAL:
        raise ValueError('at most 17 cosmetic rewards are supported')
    if not pack_ids: raise ValueError('at least one valid season pack ID is required')
    rng=random.Random(str(seed)+'|'+preset_key+'|100-tier-random-layout-v2')
    tiers=[[n,int(thresholds[n-1]),[],[]] for n in range(1,TIER_COUNT+1)]
    by={r[0]:r for r in tiers}
    def add(track,n,r): by[n][2 if track=='free' else 3].append(r)

    brand=str(preset['main_brand']).lower()
    main_prize = preset.get('main_prize_car') or {}
    main_prize_name = str(main_prize.get('name') or cars[0])
    main_prize_id = int(main_prize.get('id') or ids[0])
    # Direct blueprints are restricted to the featured season cars; pack contents
    # may still include a broader seasonal pool.
    reward_cars=list(cars)
    if main_prize_name not in reward_cars:
        reward_cars.insert(0, main_prize_name)
    # Keep the combined free+premium direct-blueprint count fixed at 120 while
    # varying the exact main-prize share between 50% and 60% per season.
    # Nine direct BPs are fixed main-prize bonuses (tier 1, free bonus,
    # two premium bonus cells and the five-BP final reward).
    total_direct_blueprints = FREE_BLUEPRINT_TOTAL + 1 + PREMIUM_BLUEPRINT_TOTAL + 8 + 2 + 2 + 5
    fixed_main_blueprints = 1 + 1 + 2 + 5
    if total_direct_blueprints != 120 or fixed_main_blueprints != 9:
        raise AssertionError('unexpected free/premium blueprint accounting')
    main_share_percent = rng.randint(50, 60)
    target_main_blueprints = round(total_direct_blueprints * main_share_percent / 100.0)
    weighted_blueprint_count = (FREE_BLUEPRINT_TOTAL - 1) + PREMIUM_BLUEPRINT_TOTAL + 10
    weighted_main_count = target_main_blueprints - fixed_main_blueprints
    non_main_reward_cars=[car for car in reward_cars if car != main_prize_name]
    if not non_main_reward_cars:
        raise ValueError('season requires at least one support car for blueprint variety')
    explicit_pack_cars=preset.get('pack_pool_cars')
    if explicit_pack_cars:
        import cardb
        db=cardb.load()
        if not (8 <= len(explicit_pack_cars) <= 20):
            raise ValueError('explicit generated-season pack pool must contain 8 to 20 cars')
        seen_pool=set(); rows=[]
        for item in explicit_pack_cars:
            cid=int(item['id']); display=str(item['name']); rec=db.get(cid)
            if not rec or cid in seen_pool:
                raise ValueError('unknown or duplicate car in explicit season pack pool: %r' % item)
            seen_pool.add(cid)
            rows.append((cid,display,int(rec['class'])))
        q,r=divmod(100000,len(rows))
        pack_pool=[{'id':cid,'name':display,'class':cls,'weight':q+(1 if i<r else 0)}
                   for i,(cid,display,cls) in enumerate(rows)]
    elif brand=='lamborghini':
        pack_pool=_lamborghini_pack_pool()
    elif brand=='porsche':
        pack_pool=_porsche_pack_pool()
    else:
        pack_pool=_featured_fallback_pool(ids,cars)

    # FREE LANE: preserve the same reward totals, but vary blueprint/credit/import positions.
    free_bp_tiers=[1]+rng.sample(list(range(2,TIER_COUNT+1)),FREE_BLUEPRINT_TOTAL-1)
    free_credit_tiers=sorted(set(range(1,TIER_COUNT+1))-set(free_bp_tiers))
    if len(free_credit_tiers)!=72:
        raise AssertionError('free credit placement must contain 72 cells')
    for n in free_bp_tiers: add('free',n,['bp',1,main_prize_name if n==1 else '__PENDING_BP__'])
    # Preserve the original 700k free-credit total across the two extra credit cells.
    credit_amounts=[10_000]*68+[5_000]*4
    rng.shuffle(credit_amounts)
    for n,amount in zip(free_credit_tiers,credit_amounts): add('free',n,['credits',1,amount])
    # Six separate free-lane bonus cells are placed only on single-reward levels,
    # so no free tier exceeds two simultaneous rewards.
    free_bonus_slots=[n for n in range(1,100) if len(by[n][2])==1]
    if len(free_bonus_slots)<6: raise AssertionError('not enough free single-reward cells for bonus placement')
    free_bonus_slots=rng.sample(free_bonus_slots,6)
    free_pack_tiers=free_bonus_slots[:2]
    for n in free_pack_tiers: add('free',n,['season_pack',1,int(pack_ids[0])])
    free_import_tiers=free_bonus_slots[2:5]
    for n in free_import_tiers: add('free',n,['import_pack',1,'D Class Import Parts'])

    # PREMIUM LANE: every tier has a primary reward category, with randomized pack milestones.
    pack_tiers=_random_spread_pack_tiers(rng)
    pack_counts=[5]*8+[4]*4
    rng.shuffle(pack_counts)
    remaining=[n for n in range(1,TIER_COUNT+1) if n not in pack_tiers and n != PREMIUM_FINAL_TIER]
    credit_tiers=rng.sample(remaining,35)
    remaining=[n for n in remaining if n not in credit_tiers]
    token_tiers=rng.sample(remaining,13)
    remaining=[n for n in remaining if n not in token_tiers]
    import_tiers=rng.sample(remaining,PREMIUM_IMPORT_PACK_TOTAL)
    remaining=[n for n in remaining if n not in import_tiers]
    cosmetic_rows=list(cosmetics)
    cosmetic_tiers=rng.sample(remaining,min(len(cosmetic_rows),PREMIUM_COSMETIC_TOTAL))
    remaining=[n for n in remaining if n not in cosmetic_tiers]
    bp_tiers=remaining
    if not bp_tiers:
        raise AssertionError('premium schedule has no direct blueprint cells')

    for i,n in enumerate(credit_tiers): add('premium',n,['credits',1,75_000 if i < 15 else 100_000])
    for n in token_tiers: add('premium',n,['tokens',135,'tokens'])
    for n,count in zip(pack_tiers,pack_counts): add('premium',n,['season_pack',count,int(pack_ids[0])])
    for n in import_tiers: add('premium',n,['import_pack',1,'D Class Import Parts'])
    for n,cosmetic in zip(cosmetic_tiers,cosmetic_rows):
        car,brand_name,slot,part_id=cosmetic
        if int(car) not in ids: raise ValueError('cosmetic car is outside the active featured car set')
        add('premium',n,['custo',1,f"{cars[ids.index(int(car))]} {brand_name} {slot} body part"])

    q,r=divmod(PREMIUM_BLUEPRINT_TOTAL,len(bp_tiers))
    if q < 1: raise AssertionError('blueprint distribution cannot fill remaining premium levels')
    bp_amounts=[q+1]*r+[q]*(len(bp_tiers)-r)
    for n,amount in zip(bp_tiers,bp_amounts):
        add('premium',n,['bp',amount,'__PENDING_BP__'])

    # Randomized mixed-reward positions: eight doubles, five genuine Wild Cards, and one triple bonus.
    reserved=set(pack_tiers)
    available=[n for n in range(2,100) if n not in reserved]
    double_tiers=rng.sample(available,8); reserved.update(double_tiers)
    wildcard_tiers=rng.sample([n for n in available if n not in reserved],5); reserved.update(wildcard_tiers)
    triple_bonus_tier=rng.choice([n for n in available if n not in reserved]); reserved.add(triple_bonus_tier)
    for n in double_tiers: add('premium',n,['bp',1,'__PENDING_BP__'])
    add('premium',triple_bonus_tier,['bp',1,'__PENDING_BP__'])
    add('premium',triple_bonus_tier,['bp',1,'__PENDING_BP__'])
    wildcard_classes=[(1,1),(0,1),(2,1),(3,1),(4,1)]
    rng.shuffle(wildcard_classes)
    wildcard_rows=list(zip(wildcard_tiers,[x[0] for x in wildcard_classes],[x[1] for x in wildcard_classes]))
    for n,car_class,star_tier in wildcard_rows:
        add('premium',n,['wildcard',1,[car_class,star_tier]])

    # The three bonus blueprint cells now reinforce the featured prize rather than
    # injecting unrelated cars into an otherwise themed pass.
    free_bonus_tier=free_bonus_slots[5]
    add('free',free_bonus_tier,['bp',1,main_prize_name])
    bonus_premium_candidates=[n for n in range(2,100) if n not in reserved and n not in pack_tiers and n != free_bonus_tier and len(by[n][3])==1]
    bonus_premium_tiers=rng.sample(bonus_premium_candidates,2)
    for n in bonus_premium_tiers:
        add('premium',n,['bp',1,main_prize_name])

    # Final level remains the fixed capstone and is always three separate rewards.
    add('premium',PREMIUM_FINAL_TIER,['bp',5,main_prize_name])
    add('premium',PREMIUM_FINAL_TIER,['tokens',500,'tokens'])
    add('premium',PREMIUM_FINAL_TIER,['credits',1,1_000_000])

    # Allocate exact blueprint quantities, not just tier-entry probabilities.
    # This matters because premium blueprint cells may contain 2-3 BPs each.
    weighted_slots=[]
    for row in tiers:
        for track in (row[2],row[3]):
            for reward in track:
                if reward[0]=='bp' and reward[2]=='__PENDING_BP__':
                    weighted_slots.append((reward,int(reward[1])))
    if sum(amount for _reward,amount in weighted_slots)!=weighted_blueprint_count:
        raise AssertionError('weighted blueprint slot total mismatch')
    slot_order=list(range(len(weighted_slots))); rng.shuffle(slot_order)
    reachable={0:[]}
    for idx in slot_order:
        amount=weighted_slots[idx][1]
        for total,chosen in list(reachable.items()):
            new_total=total+amount
            if new_total<=weighted_main_count and new_total not in reachable:
                reachable[new_total]=chosen+[idx]
    if weighted_main_count not in reachable:
        raise AssertionError('cannot realize exact main-prize blueprint share')
    main_slot_ids=set(reachable[weighted_main_count])
    for idx,(reward,_amount) in enumerate(weighted_slots):
        reward[2]=main_prize_name if idx in main_slot_ids else rng.choice(non_main_reward_cars)

    if len(tiers)!=TIER_COUNT or any(not row[2] for row in tiers) or any(not row[3] for row in tiers):
        raise AssertionError('both reward lanes must be occupied at all 100 tiers')
    if any(len(row[2])>3 or len(row[3])>3 for row in tiers):
        raise AssertionError('a tier contains more than three rewards on one track')
    premium_pack_total=sum(r[1] for row in tiers for r in row[3] if r[0]=='season_pack')
    free_pack_total=sum(r[1] for row in tiers for r in row[2] if r[0]=='season_pack')
    assert premium_pack_total==PREMIUM_SEASON_PACK_TOTAL and free_pack_total==FREE_SEASON_PACK_TOTAL
    assert sum(r[1] for row in tiers for r in row[3] if r[0]=='bp')==PREMIUM_BLUEPRINT_TOTAL+PREMIUM_BONUS_BP_TOTAL+2
    assert sum(r[1] for row in tiers for r in row[2] if r[0]=='bp')==FREE_BLUEPRINT_TOTAL+1
    actual_main_blueprints = sum(r[1] for row in tiers for track in (row[2],row[3])
                                 for r in track if r[0]=='bp' and r[2]==main_prize_name)
    if actual_main_blueprints != target_main_blueprints:
        raise AssertionError('main prize blueprint share mismatch: %d != %d' %
                             (actual_main_blueprints,target_main_blueprints))
    assert sum(r[2] for row in tiers for r in row[3] if r[0]=='credits')==PREMIUM_CREDIT_TOTAL+1_000_000
    assert sum(r[1] for row in tiers for r in row[3] if r[0]=='tokens')==PREMIUM_TOKEN_TOTAL
    assert all(int(x['weight'])>0 for x in pack_pool) and sum(int(x['weight']) for x in pack_pool)==100000
    premium_multi=[row[0] for row in tiers if len(row[3])>1]
    premium_triple=[row[0] for row in tiers if len(row[3])==3]
    if len(premium_multi)!=17 or len(premium_triple)!=2:
        raise AssertionError('unexpected randomized premium multi-reward distribution: %r %r' % (premium_multi,premium_triple))
    if len(set([free_bonus_tier] + bonus_premium_tiers)) != 3:
        raise AssertionError('three main-prize bonus blueprint cells must use unique tiers')

    pack_weights={str(x['id']):int(x['weight']) for x in pack_pool}
    return {
      '_source':'Historical official-season adaptation / deterministic branded 100-tier Legend Pass; not an original Gameloft reward table.',
      '_important':'100 levels. Every free and premium level has a reward. Season packs remain server-opened rewards and are separate from genuine Wild Cards. Each pack grants three cards from the season pool. Reward positions are randomized deterministically by the unique season seed. The exact main-prize share is randomized per season from 50% to 60% of all 120 direct blueprints; off-theme direct blueprint surprises are disabled.',
      '_tier_count':TIER_COUNT,'_generator':{'version':6,'preset':preset_key,'seed':str(seed),'main_brand':preset['main_brand']},
      '_official_inspiration':next((x for x in catalog.get('official_inspirations',[]) if x.get('key')==preset_key),None),
      '_season_cars':[{'name':cars[i],'id':ids[i]} for i in range(len(ids))],
      '_season_pack_pool':pack_pool,
      '_bonus_blueprint_drops':{'free':{'tier':free_bonus_tier,'car':main_prize_name,'id':main_prize_id},
                                'premium':[{'tier':n,'car':main_prize_name,'id':main_prize_id} for n in bonus_premium_tiers]},
      '_reward_balance':{
        'free':{'direct_blueprints':FREE_BLUEPRINT_TOTAL+1,'credits':FREE_CREDIT_TOTAL,'tokens':0,
                'import_packs':FREE_IMPORT_PACK_TOTAL,'season_packs':FREE_SEASON_PACK_TOTAL},
        'premium':{'direct_blueprints':PREMIUM_BLUEPRINT_TOTAL+PREMIUM_BONUS_BP_TOTAL+2,'wildcard_cards':len(wildcard_rows),
                   'credits':PREMIUM_CREDIT_TOTAL+1_000_000,'tokens':PREMIUM_TOKEN_TOTAL,'every_tier_occupied':True,
                   'season_packs':PREMIUM_SEASON_PACK_TOTAL,'cards_per_pack':3,
                   'total_pack_cards':PREMIUM_SEASON_PACK_TOTAL*3,'import_packs':PREMIUM_IMPORT_PACK_TOTAL,
                   'cosmetics':len(cosmetic_rows)},
        'total_claimable_credits':FREE_CREDIT_TOTAL+PREMIUM_CREDIT_TOTAL+1_000_000,
        'premium_reward_entries':sum(len(row[3]) for row in tiers),
        'premium_multi_reward_tiers':len(premium_multi),
        'premium_double_reward_tiers':[row[0] for row in tiers if len(row[3])==2],
        'premium_triple_reward_tiers':premium_triple,
        'wildcard_cards':len(wildcard_rows),
        'final_tier':{'tier':100,'featured_car_blueprints':5,'car':main_prize_name,'tokens':500,'credits':1_000_000},
        'card_pool_weights':pack_weights,
        'pack_pool_car_count':len(pack_pool),
        'featured_car_count':len(cars),
        'random_off_theme_blueprint_drops':0,
        'main_prize_blueprint_share_target':main_share_percent/100.0,
        'main_prize_blueprint_share_actual':actual_main_blueprints/total_direct_blueprints,
        'total_direct_blueprints':total_direct_blueprints,
        'randomized_pack_tiers':sorted(pack_tiers)},
      'tiers':tiers}
