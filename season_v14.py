"""Saison du Legend Pass au format que lit Asphalt 9 4.7.0 (version 14 du type "saison") + son etat joueur.

Active season: the historical 2020 Porsche Season ("Ferdinand's Legacy") adapted to 100 tiers; its original 50-tier
source table remains archived in gamedata/porsche_season_wiki.json.  Les objets que le serveur ne sait pas donner (pieces de carrosserie,
jantes, pneus, autocollants, essence...) sont remplaces par des plans de la voiture concernee (voir convert()).

Format releve en faisant tourner le lecteur de l'exe dans un emulateur :
  recompense de palier = u8 1, u8 genre, contenu du genre, u64 quantite
      genre 0 plans          u64 voiture
      genre 1 voiture        u64 voiture (voiture complete)
      genre 2 monnaie        u64 monnaie (0 credits, 1 jetons, 2 pieces d'echange)
      genre 5 piece          u8 1, u8 forme, forme 2 = piece importee epique : u64 voiture
  palier = u64 PL cumules pour l'atteindre, vec recompenses gratuites, vec recompenses Legende, 2 x opt vide

Reactions du systeme seasonPass (n 22 de l'alternative "systeme" des reactions, noms lus dans l'exe) :
  6  {eventId, oldExperience, newExperience, origin, optLegendPassType, optLegendPassExtraExperience}
  10 {eventId, tier (u8), type (u32 : piste), newState (u32)}
Base d'evenement = mini-GDB : en-tete (u64 revision, u64 24, u64 position de la table), un enregistrement, table.
"""
import json, os, struct, time, base64, zlib, uuid, hashlib, threading, datetime, re

HERE = os.path.dirname(os.path.abspath(__file__))
MOCK = os.path.join(HERE, 'gamedata', 'mock_event.bin')
WIKI = os.path.join(HERE, 'gamedata', 'porsche_season_100tier_wiki.json')
CONFIG = os.path.join(HERE, 'data', 'legendpass_config.json')
PROBE = os.path.join(HERE, 'data', 'season_pass_probe.bin')

# Runtime-safe embedded fallbacks: the Android app may execute Python modules from its live bundle
# without copying newly-added data/ and gamedata/ files into the writable server directory.
_EMBEDDED_PROBE = bytes.fromhex('2400000063333161396634302d376232312d346338352d396436302d316632613662306532303236010000002400000063333161396634302d376232312d346338352d396436302d316632613662306532303236d944076b00000000239b0fd9000000001c0000000101010201010301010401010501010601010701010801010901010a01010b01010c01010d01010e01010f01011001011101011201011301011401011501011601011701011801011901011a01011b01011c0101000000000200040000000a0000000a0000000a00000032000000000000000000000000000000000000000001000000239b0fd92400000063333161396634302d376232312d346338352d396436302d316632613662306532303236239b0fd9881300000100000000010001')
_EMBEDDED_WIKI_ZLIB_B64 = 'eNqtGmtvm8j2r4z4sltpnGVewGQ/pUnbXWn7UJOr1b1VZBGYJNza4Au4rbfKf7/nDGDjB9iQ5EvwcOa8XzOcn860yJZ5ZJxz54+kKLM8icIZ+ZTlRfRoyLUJiyw9J29NHidpmMa/FOQv8xBGK/Ird7n7ioRxuChNTMqMlLCBue6kTExO5Jl/5sYIbNKYfAqLghRlvozKZW7OyMc8eQB8M1IRJ2V4NzMkN2WYpIAsLMlDODdxWIa/LSpWpoVlZfo9+Zqc/ReezhzqTJM5vC7DtAT2gTSZmW9mVpyRN99MviL3uTEEmCaL3MyT5bx6TR7DgoRA7HuYx2e1iGQRRl8LWJwDB6QwOSCYZAuD3FSQhcUU5gbeLsI8LA3gz+YE5FsC0+TvZBaTSwQE8mH0aDGShxyYK0A1yEpk0dhdqKuippxlszPy2RKBH0VSJllaWEqwOc7myT/ARGxKk8+TFGyEFpqtyN3KYlmmyf+Wa2SFMbHVDBphGmVLVA1oBlaAUQNsZ7lz/tMB8Qog45wr6oB2CoMabFQ9sxYGLIgN1t0gugu1UdJIKc2dupNGw1tU1fQOeQSY2mPsJuAnRY8S1IlW0QyeGEBnMTrZ49rJajJT60EhCu08AZvZ/X0SJfA6SYtFklcvgOOvZoUsJj/MbLpY5sUyKYHYGjoFf0E28D35tP9+YfIkQ0bBbb2JG0xY8Fv1qCdMdUszy5BVsFzhnH+RjCpBA0WZG1DG3FsQMMwtbXzdbCM+C8AVVvMwBQzNoobF68UqNvnWIiM3Yf4QEnndWt4gIO9uJLmcLe8K9PQWCLhaDvaE9w6wUQBAmZRL1NY0zUqri4vLyfuLD+tgNrF1LZIUBCAI+HkJ1iDvrl7/DrEJgqMDtignhXWwEOI0e1gadKt7E2IAx6iQxrvQg8DVp+jH0zwrwE8xGgUinoCfJfcJ+G/DBGyEgIoyiARr7jqsawX/dBo71uA34SoCVm6W+V1GUEMJmIcx9kT3QLeUjmDyENSWFRBKiV5ce/q3DLjBgU0tizR8uk+3GxnXWrKCVhzSXimiGeRNG0ffTfLwCMr2PW35rTinvdLVu93Du8GL93dvOWM/dS0O7n93I8jn1m52eDcG0ACl18j4FjK+QaY7eOHAyyFEbgci5tJeqx4UqrV93557DnxQqy0UvEMUBkUtm9kAP8oIZ/vafZ39wNAkXJWPRzXK1b4kWigs+ky/OqpHrval+BTiAihyTxVdPASHPawxCFhWnAXdGsXIu8vSZTG9my3NIk/Schrn2aLAaoKtAf7HMglqVDaRA6HX7/8mSUA+Z2FsE1kdyALi3am7CBu91T4eNPsuoKql5H2Yl5BWr14z1uQgH8WpoD2vgX4f/QXlPYXeI03DGlLLp1tMiFW3Mb0LZ6Etohte4wQSZ7mRBmVGlDkmdvjhu/hHnTL7atLKOFV/ZDNPpaFWKkLNt6U6SCCQoFXobLB1mdr+xSb8NU3JuNoiyrmC9wb7r6oHyaJouUiwj4D2z+xyoCqdxAUWaLto2SyzEms2JsyaKPOCXXGAtSgr5gYaIpT2qdkG/pDMsaGcbtgMajZraRstm7TME6zdjOnNy/lyViYNCAqBAP7mfZwtEfs2wBdOFdWUCwpeITSVPlWSgs19l/oeBUVCxoWkqeXtBhNQX+xjguCDlu32oObvsW2eVg61dl+UbKs0t0249u3OlNTYTiGetc6YdSdUq2XBlvcqwGwESVZldOoo0TwFqnnS6zXI9FVA4qNePzJ388g2j7x5hBS2flRs87gBCESTL1r9R6svYaKzX6n6amw1p9DhzM1+hhANEDbflSM21vEo8yhnlHtUKCoVBYf3GPXAwAHVHtU+xnED/YVRl3754twtHMpolw1ubxsY3gMDQJwGFl1jJWpdBZzFIqgNSRkw1vyAF7vEOwutJSFAvh4aO0z245KUyx5cu6uu3aSo4Id01k2Knk6AHjcFwHhUuj18t3KYA1Evtfa03edTGRxivdWXIQetPGbBrkAYPCH/adehVOZAsk9FAVWe6lWRpbPFJ2v47EarqacGmQtoNDkKV9F3bi0maKR8oU72orZ+7HZGA366E7bPQnY7p9pVR+ywK5KvGjVA5tB6sNsyicfCE6w/MK5qkeDQyfxTUsnGw3ebmREBDKmOcW9MKEDBhDR0mhZbqodztZRqsO41ZUq6RyKiO0fa1OpC4hMneU03DuDKF2PUxTll0KSMyLs1ZQg9zU/SwJEyQ/sxIC1I6y4fHCAgHWfPiGoouJwPrAz7SpdtpfvQr40QJICyxk/Iv8/K8xs77B8uKjag21TipUo1IOKedE9x/xPFQqTQJvnKHZ2JBYduekA3cqiWC+jItf9iapJUuMEh229dyHXRGqA62waNSSVwKBSCqecpzadCiqGtpt0Jpx+lRu3UVHj+0P7jSK4Cjxa+HlqGJIMjHHOPWLlnP4cGckD/s5vqpKCytws/TBVyGx8uK/iO5GMcTUKbrNTg9AknY+kF7qhSt9tw8qbhlAG03mw4L3BQ1yOOKC5Vrn9Sr3BCsMF5X3H2TMcfXsYVp0oM77WUoEoGQ71MSTiyMHVKRPWcDXbNLxvzwxlcHS40e+1PZzegPKqCvvA5PXkrn3ruqPSpAuoxf3yTpOAMJ45mLjryXAYpyYOQHyEX3pB4HeWs96TaaS6PU8+XzytznqBer8mPdN2epH5vnu/MnXB8B2RjPASvFMWLtH2bFLF9IV2R8ak/PMy9gPqeGO++nqa+H4wvvHjZqoU7IjHvpJlBV2Y+o8Hxo38P15wG/MU6eV/QQASDb9CefSnl4xW3UC8lhaKBN7iZwZv2QI4pzDvpcavMsKbM+D7Vrvu884gfUM2UGn6MPSywploM73vAPbR8sUNRwKj2xPOuXwJOta/HZ44AL+1GnTsCvLhj7CUsQvvdDonh8Ag/LVeceJ2/pwkPSEg5/i4p8AHYY6N0GQCY74+piIEGsN5e/IgHgPMwxph7/F7mue2dhn3sRCOe8LVBwymGSeW+UErQAtB5fGg56rjSd5vcpyXeQGv1sudzjffa2h8h+6AKrfEem8lT/bLdZ2qIhv5bwk6X1hANXGp16gfAzrDSGq/hj+Xrk7WBH4zBf4+lCNV7umyYVa3P/4eCy3olDmO0Rv+amdOfzn2C84HO0XFPnOWrh0abL7EQMJu19pfevm/d9bzq+rO+/cA9DaMy+Wam5pvBL8TV/IkjI8/wINaT+0jqiQqCeKJjE010yELl8UjwOMav56sFSuD+uNLuW/2aC2cztvLx8/XlH2/I9ZuL648fzsnbN5+v/vxw8eHql2vy15t3F5f/xnnJEhLLdFlGzXAiYxOX3bjs3OXnwv0PgJg03gLg2wB2bCQr16OSHROY8bKappzG4Qo/ceOsk/lRTuvJzPqjeD0malC0ara0Ust0uUzqIQ6khzOGdubxBmcIE5yoXc/+biY6SXZvZwgbMxFVg2wPGJNf9weMX+G84dvaqjg2WJyTw1alLW+nrRRHO6PAjvJuygdSurTTt3YIeFmYapZZTHBa8eAYIw4b/L411mvndbPZDIAWICCiQrwX9zh0JVzyr5tLgoqnpDEPkcTaHnWXmu+zlZ3ehf3z5IeJJ3YWtR4Brsd7z5zbp/8DDY7Mfg=='
_EMBEDDED_MOCK_ZLIB_B64 = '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'

def load_probe():
    """Return the fixed-size client probe rebound to the active season UUID/end time."""
    ensure_active_season()
    data = bytearray(_EMBEDDED_PROBE)
    if len(data) != 295:
        try:
            with open(PROBE, 'rb') as f:
                data = bytearray(f.read())
        except OSError:
            pass
    if len(data) != 295:
        raise FileNotFoundError('original 295-byte Legend Pass probe is unavailable')
    base_id = _BASE_EVENT_ID.encode('ascii')
    active_id = str(EVENT_ID).encode('ascii')
    if len(active_id) != len(base_id):
        raise ValueError('active season UUID must retain the legacy 36-byte UUID width')
    raw_probe = bytes(data)
    anchor_count = raw_probe.count(base_id)
    if anchor_count < 1:
        raise ValueError('embedded Legend Pass probe does not contain the expected base UUID anchor')
    data = bytearray(raw_probe.replace(base_id, active_id))
    if data.count(active_id) < anchor_count or base_id in data:
        raise ValueError('Legend Pass probe UUID rebind was incomplete')
    struct.pack_into('<Q', data, 84, int(SEASON_END_TS))
    # Best-effort mirror for components that inspect the on-disk probe directly.
    try:
        tmp = PROBE + '.tmp'
        with open(tmp, 'wb') as f:
            f.write(data)
        os.replace(tmp, PROBE)
    except OSError:
        pass
    return bytes(data)

SEASON_NAME = "PORSCHE SEASON: FERDINAND'S LEGACY"  # historical 2020 Porsche Season adapted to 100 tiers
CAR_STARS = 4                # 1er nombre de l'en-tete
VERSION = 14
PORSCHE_EVENT_TYPE = 0xD90F9B23
PORSCHE_EVENT_ID = '53cb96c8-cbd1-11e7-8e37-0242ac140005'
SEASON_KEY = 'porsche_legacy__s3'
EVENT_TYPE = 0xD90F9B23      # fixed SeasonPass event record type required by client 4.7.0d
RECORD_TYPE = 0xAD55B6EB
REVISION = 0xB7010D334F455045
EVENT_ID = '8bbf9e5e-5e39-53b4-b2aa-6d06fb9b9d35'
SEASON_START_TS = 1793494950
SEASON_END_TS = 1796086950
PRODUCT_LEGEND, PRODUCT_BUNDLE = 'SPass_Legends_Pass', 'SPass_Legends_Pass_Bundle'
PRODUCT_BUNDLE_UPGRADE = 'SPass_Legends_Pass_Bundle_Completion'   # noms de la saison d'origine

# etat d'une recompense de palier (u8 dans l'etat, u32 dans les reactions) et pistes
STATE_CLAIMABLE, STATE_CLAIMED = 1, 2
TRACK_FREE, TRACK_LEGEND = 0, 1
SYS_SEASON_PASS = 22

CREDITS, TOKENS, TRADE_COINS = 0, 1, 2
CARS = {'Porsche Taycan Turbo S': 111, 'Porsche 911 Targa 4S': 85, 'Porsche 911 GT1 Evolution': 112,
        'Porsche 911 GT3 RS': 93, 'Porsche 718 Cayman GT4 Clubsport': 108,
        'Porsche 911 GT2 RS Clubsport': 109, 'Porsche Carrera GT': 110,
        'Porsche Boxster 25th': 218, 'Porsche 935 (2019)': 251,
        'Porsche Panamera Turbo S': 252, 'Porsche 911 Carrera RS 3.8': 283,
        'Porsche 718 Cayman GT4 Clubsport': 108, 'Porsche 911 GT2 RS Clubsport': 109,
        'Porsche 918 Spyder': 53, 'Porsche 718 Cayman': 41, 'Bugatti Chiron': 12,
        'Aston Martin Griffith': 89,
        'Mercedes-Benz SLR McLaren': 79, 'McLaren Senna': 94,
        'Lamborghini Huracán EVO Spyder': 77, 'Lamborghini Aventador SV Coupé': 33,
        'Lamborghini Asterion': 34,
        'Lamborghini Centenario': 31, 'Lamborghini Egoista': 32,
        'Lamborghini Terzo Millennio': 63, 'Lamborghini Aventador J': 80,
        'Lamborghini Gallardo LP 560-4': 114, 'Lamborghini Veneno': 115,
        'Lamborghini SC18': 118, 'Lamborghini Essenza SCV12': 150,
        'Lamborghini Aventador SVJ Roadster': 161, 'Lamborghini SC20': 165,
        'Lamborghini Countach LPI 800-4': 191, 'Lamborghini Sesto Elemento': 192,
        'Lamborghini Miura Concept': 194, 'Lamborghini Countach 25th Anniversary': 196,
        'Lamborghini Revuelto': 244, 'Lamborghini Invencible': 272, 'Lamborghini Huracan STO': 275, 'BMW M4 GTS': 9, 'BMW 3.0 CSL Hommage': 11,
        'BMW i8 Roadster': 138, 'Nissan GT-R Nismo': 51, 'Nissan 370Z Nismo': 38,
        'Nissan 370Z Neon Edition': 262, 'Ferrari F12tdf': 21, 'Ferrari 488 GTB': 22,
        'Ferrari LaFerrari': 23, 'Bugatti Divo': 140, 'Bugatti Veyron 16.4 Grand Sport Vitesse': 162,
        'Aston Martin DB11': 47, 'Aston Martin Vantage GT12': 92, 'McLaren P1': 35,
        'McLaren 570S Spider': 69, 'Porsche 911 Targa 4S': 85, 'Pininfarina Battista': 97, 'Pagani Huayra BC': 54, 'Bugatti La Voiture Noire': 136, 'Bugatti Chiron Super Sport 300+': 268, 'Pagani Zonda R': 176}
# Additional GDB-verified historical Season Pass vehicles (R53 catalogue).
CARS.update({'Aston Martin Vulcan': 8, 'BMW M4 GTS': 9, 'BMW 3.0 CSL Hommage': 11, 'Bugatti Chiron': 12, 'Chevrolet Camaro ZL 50th Anniversary Edition': 13, 'Chevrolet Camaro LT': 14, 'Chevrolet Corvette Grand Sport': 15, 'Cadillac Cien Concept': 16, 'Dodge Challenger 392 HEMI Scat Pack Shaker': 18, 'Dodge Viper ACR': 19, 'Ferrari F12tdf': 21, 'Ferrari 488 GTB': 22, 'Ferrari LaFerrari': 23, 'Ferrari FXX K': 24, 'Ford GT': 26, 'Jaguar F-Type SVR': 29, 'Koenigsegg Regera': 30, 'Lamborghini Centenario': 31, 'Lamborghini Egoista': 32, 'Lamborghini Aventador SV Coupé': 33, 'Lamborghini Asterion': 34, 'McLaren P1': 35, 'Mercedes-AMG GT S': 36, 'Mitsubishi Lancer Evolution': 37, 'Nissan 370Z Nismo': 38, 'Porsche 718 Cayman': 41, 'Aston Martin DB11': 47, 'Nissan GT-R Nismo': 51, 'Porsche 918 Spyder': 53, 'Pagani Huayra BC': 54, 'Lamborghini Terzo Millennio': 63, 'Lotus Elise Sprint 220': 64, 'Ferrari J50': 66, 'McLaren 570S Spider': 69, 'Genty Akylone': 70, 'Vencer Sarthe': 73, 'Hyundai N': 74, 'Lamborghini Huracán EVO Spyder': 77, 'Mercedes-Benz SLR McLaren': 79, 'Lamborghini Aventador J': 80, 'Ginetta G60': 82, 'Ferrari 812 Superfast': 83, 'Porsche 911 Targa 4S': 85, 'Koenigsegg Jesko': 86, 'TVR Griffith': 89, 'Aston Martin Vantage GT12': 92, 'Porsche 911 GT3 RS': 93, 'McLaren Senna': 94, 'Aston Martin DBS Superleggera': 96, 'Pininfarina Battista': 97, 'Techrules AT96 Track Version': 98, 'McLaren F1 LM': 100, 'Ferrari Furai': 103, 'Rimac Nevera': 104, 'Lotus Evija': 106, 'Porsche 718 Cayman GT4 Clubsport': 108, 'Porsche 911 GT2 RS Clubsport': 109, 'Porsche Carrera GT': 110, 'Porsche Taycan Turbo S': 111, 'Porsche 911 GT1 Evolution': 112, 'Lamborghini Sián FKP 37': 113, 'Lamborghini Gallardo LP 560-4': 114, 'Lamborghini Veneno': 115, 'Lamborghini Murciélago LP 640 Roadster': 116, 'Lamborghini SC18': 118, 'SSC Tuatara': 119, 'BXR Bailey Blade GT1': 120, 'Chevrolet Corvette C7.R': 121, 'Chevrolet Corvette Stingray': 122, 'Ford GT MK II': 123, 'Aston Martin Valhalla Concept Car': 124, 'Jaguar C-X75': 125, 'McLaren Speedtail': 126, 'Bentley Mulliner Bacalar': 128, 'Bentley Continental GT3': 129, 'Ferrari SF90 Stradale': 130, 'Ferrari F8 Tributo': 131, 'Ferrari Enzo Ferrari': 133, 'Ferrari 488 Challenge EVO': 135, 'Citroën GT by Citroën': 137, 'BMW i8 Roadster': 138, 'Apollo Intensa Emozione': 139, 'Bugatti Divo': 140, 'Peugeot Onyx': 141, 'Infiniti Project Black S': 143, 'Aspark Owl': 144, 'NIO EP9': 145, 'Acura NSX GT3 EVO': 146, 'Pagani Imola': 148, 'Lamborghini Essenza SCV12': 150, 'Aston Martin Valkyrie': 154, 'Volkswagen W12 Coupé': 155, 'Aston Martin V12 Speedster': 156, 'Zenvo TSR-S': 157, 'Aston Martin Victor': 159, 'Hennessey Venom F5': 160, 'Lamborghini Aventador SVJ Roadster': 161, 'Bugatti Veyron 16.4 Grand Sport Vitesse': 162, 'Pagani Zonda HP Barchetta': 163, 'McLaren Elva': 164, 'Lamborghini SC20': 165, 'RAESR Tachyon Speed': 166, 'Volkswagen I.D. R': 167, 'Drako GTE': 168, 'Rimac Concept One': 169, 'Toroidion 1MW': 170, 'Renault TreZor': 171, 'SCG 007S': 172, 'Nissan GT-R50 by Italdesign': 173, 'Saleen S1': 174, 'Arash AF10': 175, 'Pagani Zonda R': 176, 'Naran Hyper Coupe': 177, 'Koenigsegg Gemera': 178, 'Ultima RS': 179, 'Aston Martin One-77': 180, 'Jaguar XJ220S TWR': 181, 'McLaren GT': 182, 'McLaren Senna GTR': 183, 'Lotus Emira': 184, 'Vision 1789': 185, 'Tushek TS 900 Racer Pro': 186, 'Arash AF8 Falcon Edition': 187, 'Puritalia Berlinetta': 188, 'Brabham BT62': 189, 'Bolwell MK X Nagari 500': 190, 'Lamborghini Countach LPI 800-4': 191, 'Lamborghini Sesto Elemento': 192, 'Lamborghini Reventón Roadster': 193, 'Lamborghini Miura Concept': 194, 'Lamborghini Diablo GT': 195, 'Lamborghini Countach 25th Anniversary': 196, 'W Motors Lykan Security': 198, 'Bentley Continental GT Speed (2021)': 199, 'Bugatti Centodieci': 200, 'Bugatti EB110': 201, 'McLaren 765LT': 202, 'Pagani Huayra R': 203, 'Ferrari Monza SP1': 204, 'Jaguar XE SV Project 8': 209, 'Koenigsegg Agera RS': 212, 'Bugatti Bolide': 214, 'Porsche Boxster 25th': 218, 'McLaren 650S GT3': 219, 'Ares S1': 220, 'Mercedes-AMG GT Black Series': 224, 'Ferrari F50': 225, 'McLaren 600LT Spider': 226, 'Donkervoort D8 GTO Individual Series': 227, 'KTM X-Bow GTX': 240, 'Maserati MC12': 241, 'Kepler Motion': 242, 'FV Frangivento Sorpasso GT3': 243, 'Lamborghini Revuelto': 244, 'Jaguar XJR-9': 246, 'Apollo EVO': 247, 'Mercedes-Benz CLK GTR AMG': 250, 'Porsche 935 (2019)': 251, 'Porsche Panamera Turbo S': 252, 'BMW M4 GT3': 253, 'De Tomaso P72': 254, 'Jaguar XJR-15': 256, 'McLaren Solus GT': 257, 'Mercedes-Benz 2022 Showcar Vision AMG': 259, 'Nissan 370Z Neon Edition': 262, 'Rimac Concept S': 263, 'Deus Vayanne': 264, 'Maserati MC20': 265, 'McLaren Artura': 266, 'Ford Mustang Mach-E1400': 267, 'Bugatti Chiron Super Sport 300+': 268, 'Team Fordzilla P1': 270, 'Aston Martin DBS GT Zagato': 271, 'Lamborghini Invencible': 272, 'Ferrari 296 GTB': 273, 'Alfa Romeo Giulia GTAm': 274, 'Lamborghini Huracan STO': 275, 'Ferrari Daytona SP3': 276, 'ATS Automobili GT': 277, 'Pagani Utopia Coupé': 278, 'W Motors Lykan HyperSport Neon Edition': 279, 'Aston Martin Vantage V12 2022': 280, 'FV Frangivento Asfanè': 281, 'Lamborghini SC63': 282, 'Porsche 911 Carrera RS 3.8': 283, 'De Tomaso P900': 284, 'Zenvo Aurora Tur': 285, 'Lotus E-R9': 286, 'Maserati MC20 GT2': 287, 'Aston Martin DB12': 288, 'McMurtry Spéirling': 289, 'Nissan GT-R Neon Edition': 290})


# R85: the exact 2017 Acura NSX is present in this build's vehicle database (car ID 45).
CARS['Acura 2017 NSX'] = 45
CARS.update({'Renault DeZir': 205, 'Trion Nemesis': 57, 'Ferrari F40': 132, 'Ferrari 599XX Evo': 134})

DEFAULTS = {
    'enabled': True,           # R4: enabled by code fallback; runtime data/config files may not be copied
    'season_days': 30,        # la saison se termine toujours dans ce nombre de jours (date de fin glissante)
    'xp_multiplier': 1.0,     # multiplie les PL gagnes par course
    'state_claimable': STATE_CLAIMABLE,
    'state_claimed': STATE_CLAIMED,
    'track_free': TRACK_FREE,
    'track_legend': TRACK_LEGEND,
    'reputation_boost_tier': 47,   # keep the old relative position after doubling the displayed tiers
    'trade_boost_tier': 77,        # keep the old relative position after doubling the displayed tiers
    'boost_percent': 50,
    'benefit_kind': 10,            # genre de recompense des bonus +50 % (10 = bonne valeur, verifiee en jeu ; 0 = 25 jetons)
    'episodes': False,             # episodes de la saison (avec eux le bouton missions reste bloque)
    'extra_gas_slots': 0,          # emplacements d'essence affiches dans "Avantages" (2 dans le modele d'origine)
    'legend_start_car': 0,         # voiture complete au 1er palier Legende (ex. 111 = Taycan Turbo S), 0 = aucune
    'pass_price_tokens': 1500,     # permanent/base Legend Pass price
    'special_price_event_id': '',  # one-event override; ignored by all other season UUIDs
    'special_price_tokens': 1250,  # one-time R85 Christmas discount: 250 tokens off
}

u8 = lambda v: struct.pack('<B', v)
u32 = lambda v: struct.pack('<I', v)
u64 = lambda v: struct.pack('<Q', v)


def config(ensure=True):
    if ensure:
        ensure_active_season()
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG, encoding='utf-8-sig') as f:
            user = json.load(f)
        if isinstance(user, dict):
            cfg.update({k: v for k, v in user.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass
    # R4 recovery: config may not have been copied to the live data directory. Keep this branch enabled.

    cfg['enabled'] = True
    return cfg


def pass_price_tokens():
    """Return the base pass price, or the R85 discount tied to the active season UUID."""
    ensure_active_season()
    cfg = config(ensure=False)
    try:
        base = max(1, int(cfg.get('pass_price_tokens', 1500)))
        # gamedata is refreshed with the APK; unlike data/, it is not meant to inherit
        # stale writable config from an older installation.
        try:
            with open(os.path.join(HERE, 'gamedata', 'season_activation.json'), encoding='utf-8-sig') as f:
                directive = json.load(f)
            special = directive.get('pass_pricing') if isinstance(directive, dict) else None
            if isinstance(special, dict) and str(special.get('event_id') or '') == str(EVENT_ID):
                special_price = max(1, int(special.get('price_tokens', base)))
                if special_price < base:
                    return special_price
        except (OSError, ValueError, TypeError):
            pass
        # Compatibility fallback for installations that already received the config-only form.
        special_event = str(cfg.get('special_price_event_id') or '')
        if special_event and special_event == str(EVENT_ID):
            special_price = max(1, int(cfg.get('special_price_tokens', base)))
            if special_price < base:
                return special_price
        return base
    except (TypeError, ValueError, OverflowError):
        return 1500


# ---- automatic season rotation -------------------------------------------------------------------------------
_BASE_EVENT_ID = 'c31a9f40-7b21-4c85-9d60-1f2a6b0e2026'
_PRODUCTION_ROTATION_STATE = os.path.join(HERE, 'data', 'season_rotation_state.json')
_QA_CONFIG_PATH = os.path.join(HERE, 'gamedata', 'season_rotation_test.json')
try:
    with open(_QA_CONFIG_PATH, encoding='utf-8-sig') as _qf:
        _QA_CONFIG = json.load(_qf)
except (OSError, ValueError, TypeError):
    _QA_CONFIG = {}
_QA_ROTATION_MODE = bool(_QA_CONFIG.get('enabled'))
_QA_ROTATION_DURATION_SECONDS = max(60, int(_QA_CONFIG.get('season_duration_seconds', 120))) if _QA_ROTATION_MODE else 0
_QA_ROTATION_STATE = os.path.join(HERE, str(_QA_CONFIG.get('isolated_state_file', 'data/season_rotation_state_qa.json')))
_ROTATION_STATE = _QA_ROTATION_STATE if _QA_ROTATION_MODE else _PRODUCTION_ROTATION_STATE
_ROTATION_ACTIVE_POINTER = os.path.join(HERE, 'data', 'season_generator_active_qa.json' if _QA_ROTATION_MODE else 'season_generator_active.json')
_ACTIVATION_MANIFEST = os.path.join(HERE, 'gamedata', 'season_activation.json')
_ROTATION_CATALOG = os.path.join(HERE, str(_QA_CONFIG.get('isolated_catalog_file', 'gamedata/season_generator_catalog.json')))
_ROTATION_LOCK = threading.RLock()
_LOGIN_ROTATION_CONTEXT = threading.local()
_ACTIVE_WIKI_CACHE = None
_ACTIVE_WIKI_ID = None
ROTATION_INTERVAL_SECONDS = max(5, int(_QA_CONFIG.get('maintenance_interval_seconds', 5))) if _QA_ROTATION_MODE else 30
ROTATION_SEASON_DAYS = 30

def _effective_rotation_now(now=None):
    """Use one wall-clock instant for every season-dependent part of a login response."""
    if now is not None:
        return int(now)
    pinned = getattr(_LOGIN_ROTATION_CONTEXT, 'now', None)
    return int(pinned if pinned is not None else time.time())

def pin_login_rotation(now=None):
    """Freeze rotation state while a synchronous LogInResponse and its calendar push are built.

    The lock is re-entrant because season helpers also acquire it. Call unpin_login_rotation()
    before the first network await; Session.on_message also releases it in a finally block.
    """
    if getattr(_LOGIN_ROTATION_CONTEXT, 'pinned', False):
        raise RuntimeError('login season snapshot is already pinned on this thread')
    _ROTATION_LOCK.acquire()
    value = _effective_rotation_now(now)
    _LOGIN_ROTATION_CONTEXT.now = value
    _LOGIN_ROTATION_CONTEXT.pinned = True
    try:
        ensure_active_season(value)
    except Exception:
        try:
            del _LOGIN_ROTATION_CONTEXT.now
            del _LOGIN_ROTATION_CONTEXT.pinned
        finally:
            _ROTATION_LOCK.release()
        raise
    return value

def unpin_login_rotation():
    """Release the per-login rotation snapshot/lock; safe to call more than once."""
    if not getattr(_LOGIN_ROTATION_CONTEXT, 'pinned', False):
        return False
    try:
        del _LOGIN_ROTATION_CONTEXT.now
        del _LOGIN_ROTATION_CONTEXT.pinned
    finally:
        _ROTATION_LOCK.release()
    return True

def _rotation_duration_seconds():
    return _QA_ROTATION_DURATION_SECONDS if _QA_ROTATION_MODE else ROTATION_SEASON_DAYS * 86400


def _utc_text(epoch):
    return datetime.datetime.fromtimestamp(int(epoch), datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _epoch(value, fallback):
    try:
        dt = datetime.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if dt.tzinfo is None: dt = dt.replace(tzinfo=datetime.timezone.utc)
        return int(dt.timestamp())
    except (TypeError, ValueError, OverflowError):
        return int(fallback)


def _atomic_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.write('\n')
        f.flush()
        try: os.fsync(f.fileno())
        except OSError: pass
    os.replace(tmp, path)


def _load_rotation_state():
    # QA mode is deliberately isolated. Prefer an existing QA state, then clone the
    # current production state. On fresh installs / Android bundle refreshes, data/
    # may not have been extracted yet; in that case bootstrap from the immutable
    # gamedata activation manifest instead of requiring data/season_rotation_state.json.
    if _QA_ROTATION_MODE:
        try:
            with open(_QA_ROTATION_STATE, encoding='utf-8-sig') as qf:
                qstate = json.load(qf)
            qactive = qstate.get('active') if isinstance(qstate, dict) else None
            if isinstance(qactive, dict) and qactive.get('event_id') and qactive.get('wiki_file'):
                return qstate
        except (OSError, ValueError, AttributeError):
            pass

        bootstrap_source = 'production_state'
        production = None
        try:
            with open(_PRODUCTION_ROTATION_STATE, encoding='utf-8-sig') as pf:
                production = json.load(pf)
            if not isinstance(production, dict) or not isinstance(production.get('active'), dict):
                production = None
        except (OSError, ValueError, TypeError):
            production = None

        if production is not None:
            active = dict(production['active'])
        else:
            # The activation manifest is packaged under gamedata/ because Android
            # preserves writable data/ between updates and may not extract its seed files.
            bootstrap_source = 'activation_manifest'
            try:
                with open(_ACTIVATION_MANIFEST, encoding='utf-8-sig') as mf:
                    directive = json.load(mf)
                target = directive.get('active') if isinstance(directive, dict) else None
                if not isinstance(target, dict) or not target.get('event_id') or not target.get('wiki_file'):
                    raise ValueError('activation manifest has no valid active season')
                active = dict(target)
                production = {
                    'version': 5,
                    'sequence': int(active.get('sequence', 1)),
                    'cycle': int(active.get('cycle', 1)),
                    'active': dict(active),
                    'history': [],
                    'last_observed_utc': int(time.time()),
                    'applied_activation_id': str(directive.get('activation_id') or ''),
                    'official_pool_used_keys': [],
                    'official_pool_cycle': 1,
                    'policy': {'season_days': 30, 'next_rotation': 'alternating_official_generated'},
                }
            except (OSError, ValueError, TypeError, KeyError) as exc:
                try:
                    from core import log
                    log('[QA_ROTATION] activation-manifest bootstrap failed: %r' % (exc,))
                except Exception:
                    pass
                raise FileNotFoundError('QA rotation needs either a production state or a valid gamedata/season_activation.json') from exc

        source_wiki = active.get('wiki_path') or os.path.join('gamedata', active['wiki_file'])
        source_path = os.path.join(HERE, source_wiki)
        with open(source_path, encoding='utf-8') as wf:
            seed_wiki = json.load(wf)
        now_ts = int(time.time())
        # Give the QA seed a unique event ID and wiki file, preventing it from
        # sharing the live season's claim/XP ledger key.
        qa_seed = hashlib.sha256(('A9-R57-QA|' + str(active.get('event_id')) + '|' + str(now_ts)).encode()).hexdigest()[:20]
        qa_event_id = str(uuid.uuid5(uuid.NAMESPACE_URL, 'a9server://qa/seed/' + qa_seed))
        active['event_id'] = qa_event_id
        active['season_key'] = str(active.get('season_key') or active.get('preset_key') or 'qa') + '__qa'
        active['start_ts'] = now_ts
        active['end_ts'] = now_ts + _rotation_duration_seconds()
        active['start_utc'] = _utc_text(active['start_ts'])
        active['end_utc'] = _utc_text(active['end_ts'])
        active['wiki_file'] = 'season_qa_seed_%s.json' % qa_seed
        active['wiki_path'] = os.path.join('data', active['wiki_file'])
        active['mode'] = str(active.get('mode') or 'qa_seed')
        seed_wiki['_active_event'] = dict(seed_wiki.get('_active_event') or {})
        seed_wiki['_active_event'].update({'id': qa_event_id, 'name': active.get('season_name', 'QA SEED'),
                                           'start_utc': active['start_utc'], 'end_utc': active['end_utc']})
        seed_wiki['_qa_rotation_test'] = {'build': 'R57', 'duration_seconds': _rotation_duration_seconds(),
                                          'bootstrap_source': bootstrap_source}
        _atomic_json(os.path.join(HERE, active['wiki_path']), seed_wiki)
        qstate = dict(production)
        qstate.update({'version': 6, 'active': active, 'history': [], 'last_observed_utc': now_ts,
                       'applied_activation_id': production.get('applied_activation_id', ''),
                       'policy': {'season_days': 30, 'qa_mode': True,
                                  'season_duration_seconds': _rotation_duration_seconds(),
                                  'next_rotation': 'alternating_official_generated'},
                       'official_pool_used_keys': list(production.get('official_pool_used_keys', [])),
                       'official_pool_cycle': int(production.get('official_pool_cycle', 1)),
                       'last_rotation_kind': _active_rotation_kind(active)})
        _atomic_json(_QA_ROTATION_STATE, qstate)
        try:
            from core import log
            log('[QA_ROTATION] isolated QA mode enabled duration=%ss interval=%ss state=%s seed=%s bootstrap=%s' %
                (_rotation_duration_seconds(), ROTATION_INTERVAL_SECONDS, _QA_ROTATION_STATE,
                 active['season_name'], bootstrap_source))
        except Exception:
            pass
        return qstate

    try:
        with open(_ROTATION_STATE, encoding='utf-8-sig') as f:
            state = json.load(f)
        active = state.get('active') if isinstance(state, dict) else None
        if isinstance(active, dict) and active.get('event_id') and active.get('wiki_file'):
            # One-shot build activation overrides stale persistent state once. Subsequent
            # restarts preserve the active season and its XP/claim/entitlement ledgers.
            try:
                with open(_ACTIVATION_MANIFEST, encoding='utf-8-sig') as mf:
                    directive = json.load(mf)
                activation_id = str(directive.get('activation_id') or '')
                target = directive.get('active')
                if activation_id and activation_id != str(state.get('applied_activation_id') or '') and isinstance(target, dict):
                    previous = dict(active)
                    history = list(state.get('history', []))
                    history.append({'sequence':int(previous.get('sequence',state.get('sequence',0))),
                                    'preset_key':previous.get('preset_key','unknown'), 'event_id':previous.get('event_id',''),
                                    'season_name':previous.get('season_name',''), 'start_utc':previous.get('start_utc',''),
                                    'end_utc':previous.get('end_utc',''), 'completed':False,
                                    'manual_switch_to':target.get('preset_key'), 'mode':'build_activation'})
                    now_ts = int(time.time())
                    state = {'version':4,'sequence':int(target['sequence']),'cycle':int(target.get('cycle',1)),
                             'active':target,'history':history,'last_observed_utc':now_ts,
                             'applied_activation_id':activation_id,'_last_saved_minute':now_ts//60,
                             'policy':state.get('policy',{'season_days':ROTATION_SEASON_DAYS,'next_rotation':'random_generated'})}
                    _atomic_json(_ROTATION_STATE,state)
                    _atomic_json(_ROTATION_ACTIVE_POINTER,{
                        'active_preset':target['preset_key'],'event_id':target['event_id'],
                        'season_name':target['season_name'],'start_utc':target['start_utc'],
                        'end_utc':target['end_utc'],'sequence':target['sequence'],'cycle':target.get('cycle',1),
                        'generator':'season_generator.py','catalog':'gamedata/season_generator_catalog.json'})
                    try:
                        from core import log
                        log('[SEASON_ACTIVATION] applied build=%s id=%s season=%s event=%s window=%s..%s' % (
                            directive.get('build','unknown'), activation_id, target.get('season_name','unknown'),
                            target.get('event_id',''), target.get('start_utc',''), target.get('end_utc','')))
                    except Exception:
                        pass
            except (OSError, ValueError, TypeError, KeyError) as exc:
                try:
                    from core import log
                    log('[SEASON_ACTIVATION] failed to apply gamedata directive: %r' % (exc,))
                except Exception:
                    pass
            return state
    except (OSError, ValueError, AttributeError):
        pass
    # First boot / migration from R31: retain the currently advertised Lamborghini season.
    try:
        with open(_ROTATION_ACTIVE_POINTER, encoding='utf-8-sig') as f:
            old = json.load(f)
    except (OSError, ValueError):
        old = {}
    start = _epoch(old.get('start_utc'), SEASON_START_TS)
    end = _epoch(old.get('end_utc'), SEASON_END_TS)
    key = str(old.get('active_preset') or SEASON_KEY)
    event_id = str(old.get('event_id') or EVENT_ID)
    name = str(old.get('season_name') or SEASON_NAME)
    wiki_file = os.path.basename(WIKI)
    active = {'sequence': 1, 'preset_key': key, 'season_key': key + '__s1',
              'event_id': event_id, 'season_name': name,
              'start_ts': start, 'end_ts': end,
              'start_utc': _utc_text(start), 'end_utc': _utc_text(end),
              'seed': 'R31-INITIAL', 'wiki_file': wiki_file}
    state = {'version': 1, 'sequence': 1, 'cycle': 1, 'active': active,
             'history': [], 'last_observed_utc': int(time.time())}
    _atomic_json(_ROTATION_STATE, state)
    return state

def _load_wiki():
    global _ACTIVE_WIKI_CACHE, _ACTIVE_WIKI_ID
    ensure_active_season()
    if _ACTIVE_WIKI_CACHE is not None and _ACTIVE_WIKI_ID == EVENT_ID:
        return _ACTIVE_WIKI_CACHE
    try:
        with open(WIKI, encoding='utf-8') as f:
            wiki = json.load(f)
    except (OSError, ValueError):
        wiki = json.loads(zlib.decompress(base64.b64decode(_EMBEDDED_WIKI_ZLIB_B64)).decode('utf-8'))
    _ACTIVE_WIKI_CACHE, _ACTIVE_WIKI_ID = wiki, EVENT_ID
    return wiki


def _apply_legendpass_reward_policy(wiki):
    """Apply the current Legend Pass reward policy to one active season wiki.

    - Doubles every direct premium-lane car blueprint amount, without changing free-lane BPs.
    - Adds ten car-specific Epic Import Parts to premium tiers that already contain a car BP.
    - Never replaces or removes an existing reward; the source BP reward stays on its tier.

    This runs when the active season wiki is loaded, before it is serialized to the client or
    archived for post-season claims. A version marker makes the transformation idempotent.
    Historical completed-season snapshots are deliberately not passed through this function.
    """
    if not isinstance(wiki, dict) or not isinstance(wiki.get('tiers'), list):
        return False
    marker = wiki.get('_legendpass_reward_policy')
    if isinstance(marker, dict) and int(marker.get('version', 0) or 0) >= 1:
        return False

    featured = wiki.get('_season_cars') or []
    if not (3 <= len(featured) <= 5):
        raise ValueError('Legend Pass reward policy requires three to five featured cars')
    featured_names = [str(x.get('name') or '') for x in featured if isinstance(x, dict)]
    if len(featured_names) != len(featured) or any(not name or name not in CARS for name in featured_names):
        raise ValueError('Legend Pass reward policy found an unsupported featured car name')

    premium_before = 0
    for row in wiki['tiers']:
        if not isinstance(row, list) or len(row) < 4 or not isinstance(row[3], list):
            raise ValueError('malformed premium reward lane in tier table')
        for reward in row[3]:
            if isinstance(reward, list) and len(reward) >= 3 and reward[0] == 'bp':
                premium_before += int(reward[1])
    if premium_before <= 0:
        raise ValueError('active season contains no premium car blueprint rewards')

    # Double every premium car-BP stack. This includes ordinary and final/bonus BPs,
    # but intentionally leaves free rewards and wildcard blueprint cards unchanged.
    for row in wiki['tiers']:
        for reward in row[3]:
            if isinstance(reward, list) and len(reward) >= 3 and reward[0] == 'bp':
                reward[1] = int(reward[1]) * 2

    # Select ten premium tiers that already contain a direct car blueprint and have
    # at least one free reward slot. This adds import parts without displacing BPs.
    candidates = [row for row in wiki['tiers']
                  if isinstance(row, list) and len(row) >= 4 and
                  any(isinstance(r, list) and len(r) >= 3 and r[0] == 'bp' for r in row[3]) and
                  len(row[3]) < 3]
    if len(candidates) < 10:
        raise ValueError('not enough premium blueprint tiers to place ten Import Parts')
    seed_text = str((wiki.get('_active_event') or {}).get('id') or
                    (wiki.get('_generator') or {}).get('seed') or
                    (wiki.get('_generator') or {}).get('preset') or 'legend-pass')
    import random
    rng = random.Random(seed_text + '|LEGENDPASS_EPIC_IMPORT_PARTS_V1')
    selected = rng.sample(candidates, 10)
    # Spread the parts evenly over the 3–5 featured season cars.
    for i, row in enumerate(selected):
        row[3].append(['import_part', 1, featured_names[i % len(featured_names)]])

    premium_after = 0
    import_parts = 0
    for row in wiki['tiers']:
        if len(row[3]) > 3:
            raise AssertionError('Legend Pass premium tier exceeds the client three-reward limit')
        for reward in row[3]:
            if isinstance(reward, list) and len(reward) >= 3 and reward[0] == 'bp':
                premium_after += int(reward[1])
            elif isinstance(reward, list) and len(reward) >= 3 and reward[0] == 'import_part':
                import_parts += int(reward[1])
    if premium_after != premium_before * 2 or import_parts != 10:
        raise AssertionError('Legend Pass reward policy totals failed: bp=%d/%d parts=%d' %
                             (premium_after, premium_before * 2, import_parts))

    balance = wiki.setdefault('_reward_balance', {})
    premium_balance = balance.setdefault('premium', {})
    premium_balance['direct_blueprints_before_policy'] = premium_before
    premium_balance['direct_blueprints'] = premium_after
    premium_balance['epic_import_parts'] = import_parts
    wiki['_legendpass_reward_policy'] = {
        'version': 1,
        'premium_car_blueprint_multiplier': 2,
        'premium_car_blueprints_before': premium_before,
        'premium_car_blueprints_after': premium_after,
        'premium_epic_import_parts': import_parts,
        'parts_are_additive': True,
        'free_blueprints_unchanged': True,
    }
    notes = wiki.setdefault('_notes', [])
    if isinstance(notes, list):
        notes.append('Legend Pass policy v1: premium car blueprints x2; ten additive car-specific Epic Import Parts; free blueprint totals unchanged.')
    return True


def cars_db_ids_from_wiki(wiki):
    # A season pack roster may include more than the three featured cars; every ID must
    # still be grounded in the active season's declared/approved pool metadata.
    allowed = {int(x['id']) for x in wiki.get('_season_pack_pool', []) if isinstance(x, dict) and 'id' in x}
    allowed.update(int(x['id']) for x in wiki.get('_season_cars', []) if isinstance(x, dict) and 'id' in x)
    return allowed


def _apply_rotation_active(active):
    global SEASON_NAME, SEASON_KEY, EVENT_ID, SEASON_START_TS, SEASON_END_TS, WIKI
    global SEASON_CARD_CARS, SEASON_CARD_POOL, SEASON_PACK_CARS, _ACTIVE_WIKI_CACHE, _ACTIVE_WIKI_ID
    SEASON_NAME = str(active['season_name'])
    SEASON_KEY = str(active.get('season_key') or active['preset_key'])
    EVENT_ID = str(active['event_id'])
    SEASON_START_TS = int(active['start_ts'])
    SEASON_END_TS = int(active['end_ts'])
    rel_wiki = active.get('wiki_path') or os.path.join('gamedata', os.path.basename(active['wiki_file']))
    WIKI = os.path.join(HERE, rel_wiki)
    try:
        with open(WIKI, encoding='utf-8') as f:
            wiki = json.load(f)
        _apply_legendpass_reward_policy(wiki)
        _ACTIVE_WIKI_CACHE, _ACTIVE_WIKI_ID = wiki, EVENT_ID
        cars = [int(x['id']) for x in wiki.get('_season_cars', [])]
        if not (3 <= len(cars) <= 5) or len(set(cars)) != len(cars):
            raise ValueError('active season must declare three to five unique featured cars')
        SEASON_CARD_CARS = tuple(cars)
        pool_rows = wiki.get('_season_pack_pool')
        if isinstance(pool_rows, list) and pool_rows:
            if not (8 <= len(pool_rows) <= 20):
                raise ValueError('explicit season pack pool must contain 8 to 20 cars')
            pool = []
            seen_pool = set()
            allowed = cars_db_ids_from_wiki(wiki)
            for item in pool_rows:
                cid, weight = int(item['id']), int(item['weight'])
                if cid not in allowed or cid in seen_pool or weight <= 0:
                    raise ValueError('invalid or duplicate season-specific card pool entry')
                seen_pool.add(cid)
                pool.append({'kind': 0, 'id': cid, 'amount': 1, 'weight': weight})
            if sum(x['weight'] for x in pool) != 100000:
                raise ValueError('season-specific card pool weights must total 100000')
            SEASON_PACK_CARS = tuple(x['id'] for x in pool)
            SEASON_CARD_POOL = pool
        elif 3 <= len(SEASON_CARD_CARS) <= 5:
            weights = wiki.get('_reward_balance', {}).get('card_pool_weights', {})
            fallback = (45000, 35000, 20000) if len(SEASON_CARD_CARS) == 3 else None
            if fallback is None:
                q, r = divmod(100000, len(SEASON_CARD_CARS))
                fallback = tuple(q + (1 if i < r else 0) for i in range(len(SEASON_CARD_CARS)))
            SEASON_PACK_CARS = tuple(SEASON_CARD_CARS)
            SEASON_CARD_POOL = [
                {'kind': 0, 'id': int(car), 'amount': 1,
                 'weight': int(weights.get(str(car), fallback[i]))}
                for i, car in enumerate(SEASON_CARD_CARS)
            ]
            if sum(x['weight'] for x in SEASON_CARD_POOL) != 100000:
                raise ValueError('fallback season card pool weights must total 100000')
        else:
            raise ValueError('active season lacks a valid card pool')
    except (OSError, ValueError, TypeError, KeyError):
        _ACTIVE_WIKI_CACHE, _ACTIVE_WIKI_ID = None, None


def _roman(value):
    table=((1000,'M'),(900,'CM'),(500,'D'),(400,'CD'),(100,'C'),(90,'XC'),
           (50,'L'),(40,'XL'),(10,'X'),(9,'IX'),(5,'V'),(4,'IV'),(1,'I'))
    out=''
    for number, symbol in table:
        while value >= number:
            out += symbol; value -= number
    return out or 'I'


def _season_cosmetics(car_ids):
    """Collect up to 17 real legacy GDB body parts belonging to this season's cars."""
    slots={0:'front',3:'rear',6:'side',9:'hood',10:'trunk',8:'spoiler',5:'roof'}
    preferred=('MAINPOWER','CARBON')
    rows=[]; seen=set()
    for car in car_ids:
        entries=[]
        for (part_car, brand, slot), part_id in part_table().items():
            if int(part_car)==int(car) and int(slot) in slots and int(part_id) not in seen:
                entries.append((0 if brand in preferred else 1, slots[int(slot)] not in ('front','rear','side','hood','trunk','spoiler'),
                                preferred.index(brand) if brand in preferred else 9, int(slot), brand, int(part_id)))
        entries.sort()
        for _p,_s,_b,slot,brand,part_id in entries:
            if part_id in seen: continue
            seen.add(part_id); rows.append((int(car),str(brand),slots[int(slot)],part_id))
            if len(rows)>=17: return rows
    return rows


def _car_brand_from_display_name(display_name):
    name=str(display_name).strip()
    for brand in ('Automobili Pininfarina','Aston Martin','Mercedes-Benz','Mercedes-AMG',
                  'De Tomaso','FV Frangivento','W Motors','Alfa Romeo','Team Fordzilla'):
        if name == brand or name.startswith(brand + ' '):
            return brand
    parts=name.split()
    return parts[0] if parts else 'Unknown'


def _supported_season_roster(min_stars=0):
    """Build a GDB-verified car roster; optional star floor is for new season selection only.

    The default deliberately preserves the legacy roster for archived-season reconstruction.
    New random seasons use min_stars=4; official historical lineups replace cars with 3 stars or fewer by nearest class/rank alternatives.
    """
    import cardb
    db=cardb.load()
    rows=[]; seen=set()
    for display_name,cid in CARS.items():
        cid=int(cid); rec=db.get(cid)
        if not rec or cid in seen:
            continue
        stars=int(rec.get('stars',0) or 0)
        if stars < int(min_stars):
            continue
        brand=_car_brand_from_display_name(display_name)
        rows.append({'id':cid,'name':str(display_name),'brand':brand,
                     'class':int(rec['class']),'stars':stars})
        seen.add(cid)
    if len(rows)<10:
        raise ValueError('fewer than ten CARS-mapped vehicles meet the GDB roster criteria')
    return rows


def _quality_official_inspirations(catalog):
    """Keep all authentic official inspirations; replace cars with 3 stars or fewer.

    Replacement order preserves class first, then stock rank proximity, then brand.
    Existing 3+ star cars remain untouched and in their original positions.
    """
    import cardb
    db=cardb.load()
    roster=_supported_season_roster(min_stars=4)
    result=[]
    for preset in catalog.get('official_inspirations', []):
        if not isinstance(preset, dict):
            continue
        ids=list(preset.get('local_cars') or [])
        names=list(preset.get('car_names') or [])
        if not ids or len(ids)!=len(names) or len(ids)<3:
            continue
        clone=dict(preset)
        new_ids=[]; new_names=[]; used=set(); replacements=[]
        for raw_id,raw_name in zip(ids,names):
            cid=int(raw_id); rec=db.get(cid)
            if rec and int(rec.get('stars',0) or 0)>=4:
                chosen_id=cid; chosen_name=str(raw_name)
            else:
                source_class=int(rec.get('class',2)) if rec else 2
                source_rank=int(rec.get('rank',0) or 0) if rec else 0
                source_brand=_car_brand_from_display_name(str(raw_name))
                candidates=[x for x in roster if int(x['id']) not in used and int(x['id']) not in set(int(v) for v in ids if int(v) in db and int(db[int(v)].get('stars',0) or 0)>=3)]
                if not candidates:
                    candidates=[x for x in roster if int(x['id']) not in used]
                if not candidates:
                    raise ValueError('cannot replace low-star car in official preset %s' % preset.get('key'))
                def replacement_score(row):
                    target=db.get(int(row['id']),{})
                    rank=int(target.get('rank',0) or 0)
                    rank_delta=abs(rank-source_rank) if rank and source_rank else 10**9
                    return (abs(int(row['class'])-source_class), rank_delta,
                            0 if row['brand'].lower()==source_brand.lower() else 1,
                            -int(row['stars']), int(row['id']))
                replacement=min(candidates,key=replacement_score)
                chosen_id=int(replacement['id']); chosen_name=str(replacement['name'])
                replacements.append({'old_id':cid,'old_name':str(raw_name),'new_id':chosen_id,
                                      'new_name':chosen_name,'class':int(replacement['class']),
                                      'stars':int(replacement['stars'])})
            if chosen_id in used:
                # Avoid duplicate featured cars by selecting the nearest unused same-class car.
                source=db.get(chosen_id,{})
                source_class=int(source.get('class',2)); source_rank=int(source.get('rank',0) or 0)
                alternatives=[x for x in roster if int(x['id']) not in used]
                if not alternatives:
                    raise ValueError('duplicate resolution failed for official preset %s' % preset.get('key'))
                replacement=min(alternatives,key=lambda row:(abs(int(row['class'])-source_class),
                    abs(int(db[int(row['id'])].get('rank',0) or 0)-source_rank) if source_rank else 10**9,
                    -int(row['stars']),int(row['id'])))
                replacements.append({'old_id':chosen_id,'old_name':chosen_name,'new_id':int(replacement['id']),
                                      'new_name':str(replacement['name']),'class':int(replacement['class']),
                                      'stars':int(replacement['stars']),'reason':'duplicate_avoidance'})
                chosen_id=int(replacement['id']); chosen_name=str(replacement['name'])
            used.add(chosen_id); new_ids.append(chosen_id); new_names.append(chosen_name)
        clone['local_cars']=new_ids; clone['car_names']=new_names
        clone['quality_filter']={'minimum_stars':4,'replacements':replacements,
                                 'original_featured_count':len(ids)}
        # If an explicit main prize was replaced, keep its pointer aligned with the replacement.
        main=dict(clone.get('main_prize_car') or {})
        if main and int(main.get('id',-1)) not in new_ids:
            old_main=int(main.get('id',-1))
            match=next((x for x in replacements if int(x['old_id'])==old_main),None)
            if match:
                main.update({'id':int(match['new_id']),'name':str(match['new_name'])})
                clone['main_prize_car']=main
        result.append(clone)
    return result


def _quality_official_inspirations_v2(catalog):
    """Return forward-rotation official presets with a viable 4+ star reward roster.

    Historical presets remain in the catalog and are still used for legacy archive
    reconstruction. New rotation only uses presets with a 4+ star main car and at
    least three 4+ star featured cars, so starter-car substitutes are not promoted.
    """
    import cardb
    db=cardb.load()
    result=[]
    for preset in catalog.get('official_inspirations', []):
        if not isinstance(preset, dict):
            continue
        ids=list(preset.get('local_cars') or [])
        names=list(preset.get('car_names') or [])
        if not ids or len(ids)!=len(names):
            continue
        main= db.get(int(ids[0]))
        if not main or int(main.get('stars',0) or 0) < 4:
            continue
        kept=[(int(cid),str(name)) for cid,name in zip(ids,names)
              if db.get(int(cid)) and int(db[int(cid)].get('stars',0) or 0) >= 4]
        if len(kept)<3:
            continue
        clone=dict(preset)
        clone['local_cars']=[x[0] for x in kept]
        clone['car_names']=[x[1] for x in kept]
        clone['quality_filter']={'minimum_stars':4,'removed_featured_count':len(ids)-len(kept)}
        result.append(clone)
    return result


def _build_random_preset_legacy(sequence, seed, catalog, avoid_brands=()):
    """Generate a new 3-5 car season; title follows the brand of the tier-100 featured car."""
    rng=__import__('random').Random(str(seed)+'|random-roster-v1')
    roster=_supported_season_roster()
    groups={}
    for row in roster:
        groups.setdefault(row['brand'],[]).append(row)
    brands=sorted(groups)
    avoided=set(str(x) for x in avoid_brands)
    eligible=[b for b in brands if b not in avoided] or brands
    main_brand=rng.choice(eligible)
    main=rng.choice(groups[main_brand])
    featured_count=rng.randint(3,5)
    same=[x for x in groups[main_brand] if x['id']!=main['id']]
    # Use a mixture naturally: at least one same-brand support car when available,
    # with remaining positions filled from either the brand or other manufacturers.
    same_target=rng.randint(1,min(3,featured_count-1,len(same))) if same else 0
    featured=[main]
    if same_target:
        featured.extend(rng.sample(same,same_target))
    other=[x for x in roster if x['brand']!=main_brand and x['id'] not in {y['id'] for y in featured}]
    need=featured_count-len(featured)
    if need:
        if len(other)<need:
            raise ValueError('not enough cross-brand GDB cars for random season')
        featured.extend(rng.sample(other,need))
    if len(featured)!=featured_count or len({x['id'] for x in featured})!=featured_count:
        raise AssertionError('random featured roster must contain three to five unique cars')

    # Build a ten-car pack roster. Featured cars are always included; further drops
    # favor the main brand, then introduce other manufacturers for variety.
    pack=list(featured)
    same_remaining=[x for x in groups[main_brand] if x['id'] not in {y['id'] for y in pack}]
    rng.shuffle(same_remaining)
    same_add=min(len(same_remaining),max(0,rng.randint(4,7)-len(pack)))
    pack.extend(same_remaining[:same_add])
    cross_remaining=[x for x in roster if x['id'] not in {y['id'] for y in pack}]
    rng.shuffle(cross_remaining)
    if len(pack)<10:
        pack.extend(cross_remaining[:10-len(pack)])
    if len(pack)<8:
        raise ValueError('random season cannot build a pack pool of at least eight cars')
    pack=pack[:10]
    if not {x['id'] for x in featured}.issubset({x['id'] for x in pack}):
        raise AssertionError('every featured car must be represented in the seasonal pack pool')

    themes=('APEX RUN','LEGENDS REBORN','RACING DYNASTY','MIDNIGHT CIRCUIT',
            'VELOCITY UNLEASHED','TURBO LEGACY','PRECISION REIGN','ENDLESS PURSUIT')
    title='%s: %s %s' % (main_brand.upper(),rng.choice(themes),_roman(max(1,int(sequence)-3)))
    key='random_%s_%04d' % (re.sub(r'[^a-z0-9]+','_',main_brand.lower()).strip('_'),int(sequence))
    return {
        'key':key,'main_brand':main_brand,'season_name':title,
        'local_cars':[x['id'] for x in featured],
        'car_names':[x['name'] for x in featured],
        'featured_car_count':featured_count,
        'pack_pool_cars':[{'id':x['id'],'name':x['name']} for x in pack],
        'pack_pool_count':len(pack),
        'main_prize_car':{'id':main['id'],'name':main['name'],'brand':main_brand},
        'random_mix':{'same_brand_featured':same_target,'cross_brand_featured':featured_count-1-same_target,
                      'same_brand_pack_cars':sum(1 for x in pack if x['brand']==main_brand),
                      'cross_brand_pack_cars':sum(1 for x in pack if x['brand']!=main_brand)}
    }



def _build_random_preset_v2(sequence, seed, catalog, avoid_brands=()):
    """Generate a diverse 3-5 car season with mixed classes and manufacturers."""
    rng=__import__('random').Random(str(seed)+'|random-roster-v3-diverse')
    roster=_supported_season_roster(min_stars=4)
    groups={}
    for row in roster:
        groups.setdefault(row['brand'],[]).append(row)
    brands=sorted(groups)
    avoided={str(x).strip().lower() for x in avoid_brands if str(x).strip()}
    eligible=[b for b in brands if b.lower() not in avoided] or brands
    main_brand=rng.choice(eligible)
    main=rng.choice(groups[main_brand])
    featured_count=rng.randint(3,5)

    # One main prize plus support cars from distinct manufacturers whenever possible.
    # Classes are deliberately mixed: choose a different D/C/B/A/S class first,
    # then fill remaining slots with the least-repeated class/brand combination.
    featured=[main]; selected_ids={int(main['id'])}
    selected_brands={main_brand}; selected_classes={int(main['class'])}
    recent_penalty=avoided
    while len(featured)<featured_count:
        candidates=[x for x in roster if int(x['id']) not in selected_ids]
        if not candidates:
            raise ValueError('not enough unique cars for generated season')
        def score(row):
            brand=row['brand']; cls=int(row['class'])
            return (1 if brand.lower() in recent_penalty else 0,
                    1 if brand in selected_brands else 0,
                    1 if cls in selected_classes else 0,
                    rng.random())
        candidates.sort(key=score)
        chosen=candidates[0]
        featured.append(chosen); selected_ids.add(int(chosen['id']))
        selected_brands.add(chosen['brand']); selected_classes.add(int(chosen['class']))

    # Ten-car pack pool: maximize distinct brands and classes, cap any brand at two cars.
    pack=list(featured); pack_ids={int(x['id']) for x in pack}
    brand_counts={}
    class_counts={}
    for row in pack:
        brand_counts[row['brand']]=brand_counts.get(row['brand'],0)+1
        class_counts[int(row['class'])]=class_counts.get(int(row['class']),0)+1
    while len(pack)<10:
        candidates=[x for x in roster if int(x['id']) not in pack_ids and brand_counts.get(x['brand'],0)<2]
        if not candidates:
            candidates=[x for x in roster if int(x['id']) not in pack_ids]
        if not candidates: break
        candidates.sort(key=lambda row:(1 if row['brand'].lower() in recent_penalty else 0,
                                        brand_counts.get(row['brand'],0),
                                        class_counts.get(int(row['class']),0),
                                        rng.random()))
        chosen=candidates[0]; pack.append(chosen); pack_ids.add(int(chosen['id']))
        brand_counts[chosen['brand']]=brand_counts.get(chosen['brand'],0)+1
        class_counts[int(chosen['class'])]=class_counts.get(int(chosen['class']),0)+1
    if len(pack)<8:
        raise ValueError('random season cannot build a pack pool of at least eight quality cars')
    pack=pack[:10]
    if not {int(x['id']) for x in featured}.issubset({int(x['id']) for x in pack}):
        raise AssertionError('every featured car must be represented in the seasonal pack pool')

    themes=('APEX RUN','LEGENDS REBORN','RACING DYNASTY','MIDNIGHT CIRCUIT',
            'VELOCITY UNLEASHED','TURBO LEGACY','PRECISION REIGN','ENDLESS PURSUIT')
    title='%s: %s %s' % (main_brand.upper(),rng.choice(themes),_roman(max(1,int(sequence)-3)))
    key='random_%s_%04d' % (re.sub(r'[^a-z0-9]+','_',main_brand.lower()).strip('_'),int(sequence))
    class_names={0:'S',1:'A',2:'B',3:'C',4:'D'}
    return {
        'key':key,'main_brand':main_brand,'season_name':title,
        'local_cars':[x['id'] for x in featured],
        'car_names':[x['name'] for x in featured],
        'featured_car_count':featured_count,
        'pack_pool_cars':[{'id':x['id'],'name':x['name']} for x in pack],
        'pack_pool_count':len(pack),
        'main_prize_car':{'id':main['id'],'name':main['name'],'brand':main_brand},
        'random_mix':{'featured_brands':sorted(selected_brands),
                      'featured_classes':[class_names.get(int(x['class']),str(x['class'])) for x in featured],
                      'distinct_featured_brands':len(selected_brands),
                      'distinct_featured_classes':len(selected_classes),
                      'pack_distinct_brands':len({x['brand'] for x in pack}),
                      'pack_distinct_classes':len({int(x['class']) for x in pack}),
                      'recent_brands_avoided':sorted(avoided)}
    }


def _build_random_preset_v2_legacy(sequence, seed, catalog, avoid_brands=()):
    """Generate a new 3-5 car season; title follows the brand of the tier-100 featured car."""
    rng=__import__('random').Random(str(seed)+'|random-roster-v2-quality')
    # New generated seasons exclude three-star beginner/starter vehicles.
    # Archived seasons still rebuild through the unfiltered legacy roster above.
    roster=_supported_season_roster(min_stars=4)
    groups={}
    for row in roster:
        groups.setdefault(row['brand'],[]).append(row)
    brands=sorted(groups)
    avoided=set(str(x) for x in avoid_brands)
    eligible=[b for b in brands if b not in avoided] or brands
    main_brand=rng.choice(eligible)
    main=rng.choice(groups[main_brand])
    featured_count=rng.randint(3,5)

    # Keep support cars close to the prize car's class. This avoids random
    # mismatches such as a starter-class Mitsubishi appearing beside an S-class
    # Hennessey Venom F5. Same-brand cars of the same class are preferred first.
    featured=[main]
    selected={int(main['id'])}
    def candidate_group(rows):
        out=[x for x in rows if int(x['id']) not in selected]
        rng.shuffle(out)
        return out
    groups_in_priority=(
        [x for x in roster if x['brand']==main_brand and x['class']==main['class']],
        [x for x in roster if x['brand']!=main_brand and x['class']==main['class']],
        [x for x in roster if x['brand']==main_brand],
        [x for x in roster if x['brand']!=main_brand and abs(int(x['class'])-int(main['class']))==1],
        roster,
    )
    need=featured_count-1
    for group in groups_in_priority:
        for row in candidate_group(group):
            if need<=0:
                break
            featured.append(row)
            selected.add(int(row['id']))
            need-=1
        if need<=0:
            break
    if need:
        raise ValueError('not enough quality-filtered GDB cars for random season')
    if len(featured)!=featured_count or len({x['id'] for x in featured})!=featured_count:
        raise AssertionError('random featured roster must contain three to five unique cars')

    # Build a ten-car pack roster from the same quality-filtered pool. Featured
    # cars are always included; same-class and same-brand support cars take priority.
    pack=list(featured)
    pack_ids={int(x['id']) for x in pack}
    pack_groups=(
        [x for x in roster if x['brand']==main_brand and x['class']==main['class']],
        [x for x in roster if x['brand']!=main_brand and x['class']==main['class']],
        [x for x in roster if x['brand']==main_brand],
        [x for x in roster if abs(int(x['class'])-int(main['class']))==1],
        roster,
    )
    for group in pack_groups:
        candidates=[x for x in group if int(x['id']) not in pack_ids]
        rng.shuffle(candidates)
        for row in candidates:
            if len(pack)>=10:
                break
            pack.append(row)
            pack_ids.add(int(row['id']))
        if len(pack)>=10:
            break
    if len(pack)<8:
        raise ValueError('random season cannot build a pack pool of at least eight quality cars')
    pack=pack[:10]
    same_target=sum(1 for x in featured[1:] if x['brand']==main_brand)
    if not {x['id'] for x in featured}.issubset({x['id'] for x in pack}):
        raise AssertionError('every featured car must be represented in the seasonal pack pool')

    themes=('APEX RUN','LEGENDS REBORN','RACING DYNASTY','MIDNIGHT CIRCUIT',
            'VELOCITY UNLEASHED','TURBO LEGACY','PRECISION REIGN','ENDLESS PURSUIT')
    title='%s: %s %s' % (main_brand.upper(),rng.choice(themes),_roman(max(1,int(sequence)-3)))
    key='random_%s_%04d' % (re.sub(r'[^a-z0-9]+','_',main_brand.lower()).strip('_'),int(sequence))
    return {
        'key':key,'main_brand':main_brand,'season_name':title,
        'local_cars':[x['id'] for x in featured],
        'car_names':[x['name'] for x in featured],
        'featured_car_count':featured_count,
        'pack_pool_cars':[{'id':x['id'],'name':x['name']} for x in pack],
        'pack_pool_count':len(pack),
        'main_prize_car':{'id':main['id'],'name':main['name'],'brand':main_brand},
        'random_mix':{'same_brand_featured':same_target,'cross_brand_featured':featured_count-1-same_target,
                      'same_brand_pack_cars':sum(1 for x in pack if x['brand']==main_brand),
                      'cross_brand_pack_cars':sum(1 for x in pack if x['brand']!=main_brand)}
    }


def _build_generated_season(sequence, start_ts, catalog, avoid_brands=()):
    """Build an independently seeded season after the historical Porsche test; rotation stays UTC/30 days."""
    sequence=int(sequence)
    if sequence < 4:
        raise ValueError('random season generator is enabled from rotation sequence 4')
    end_ts=int(start_ts)+_rotation_duration_seconds()
    seed=hashlib.sha256(('A9-LegendPass-Random-v4|%d|%d' % (sequence,start_ts)).encode()).hexdigest()[:20]
    event_id=str(uuid.uuid5(uuid.NAMESPACE_URL,'a9server://legendpass/random/%d/%s' % (sequence,seed)))
    preset=_build_random_preset_v2(sequence,seed,catalog,avoid_brands)
    work_catalog=dict(catalog)
    work_catalog['historical_specials']=list(catalog.get('historical_specials',[]))+[preset]
    base_wiki_path=os.path.join(HERE,'gamedata','brawl_of_the_deep_test_wiki.json')
    with open(base_wiki_path,encoding='utf-8') as f: base_wiki=json.load(f)
    thresholds=[int(row[1]) for row in base_wiki['tiers']]
    cosmetics=_season_cosmetics(preset['local_cars'])
    import season_generator
    wiki=season_generator.generate(work_catalog,preset['key'],seed,thresholds,cosmetics,SEASON_CARD_PACK_IDS)
    cycle=max(1,sequence-3)
    wiki['_generator']['sequence']=sequence
    wiki['_generator']['cycle']=cycle
    wiki['_generator']['mode']='random_mixed_brand'
    wiki['_generator']['main_prize_car']=preset['main_prize_car']
    wiki['_generator']['random_mix']=preset['random_mix']
    wiki['_historical_archive']={'official_inspirations':len(catalog.get('official_inspirations',[])),
                                 'brand_presets':len(catalog.get('generated_brand_seasons',[])),
                                 'special_historical_seasons':len(catalog.get('historical_specials',[]))}
    wiki['_active_event']={'id':event_id,'type':'0xD90F9B23','name':preset['season_name'],
                           'start_utc':_utc_text(start_ts),'end_utc':_utc_text(end_ts)}
    wiki['_rotation']={'sequence':sequence,'cycle':cycle,'duration_days':_rotation_duration_seconds()/86400.0,
                       'unique_event_uuid':True,'next_mode':'random_generated'}
    wiki['_notes']=[
        'Random generated 100-tier season. The brand prefix follows the tier-100 main prize car.',
        'Featured roster contains three to five unique GDB-verified cars with at least four stars, varied D/C/B/A/S classes and distinct brands.',
        'Season pack pool targets ten GDB-verified cars and includes every featured car.',
        'New random seasons exclude cars below four stars; official seasons replace only cars below three stars with nearest GDB rank/class alternatives.',
        'The next season starts automatically after 30 UTC days, with a fresh deterministic seed and UUID.'
    ]
    wiki_file='season_rotation_%s.json' % event_id.replace('-','')
    wiki_path=os.path.join(HERE,'data',wiki_file)
    _atomic_json(wiki_path,wiki)
    active={'sequence':sequence,'preset_key':preset['key'],'season_key':'%s__s%d' % (preset['key'],sequence),
            'event_id':event_id,'season_name':preset['season_name'],
            'start_ts':int(start_ts),'end_ts':int(end_ts),
            'start_utc':_utc_text(start_ts),'end_utc':_utc_text(end_ts),
            'seed':seed,'wiki_file':wiki_file,'wiki_path':os.path.join('data',wiki_file),
            'main_brand':preset['main_brand'],'featured_car_count':len(preset['local_cars']),
            'pack_pool_count':len(preset['pack_pool_cars']),'cycle':int(cycle),'mode':'random_generated',
            'generator_version':3}
    # Persist the newly generated preset in the archive so its exact structure remains inspectable.
    try:
        archive_path=_ROTATION_CATALOG
        current=json.load(open(archive_path,encoding='utf-8'))
        generated=current.setdefault('generated_history',[])
        generated.append({'sequence':sequence,'key':preset['key'],'season_name':preset['season_name'],
                          'main_brand':preset['main_brand'],'main_prize_car':preset['main_prize_car'],
                          'featured_cars':preset['local_cars'],'pack_pool_cars':[x['id'] for x in preset['pack_pool_cars']],
                          'seed':seed,'event_id':event_id,'start_utc':_utc_text(start_ts),'end_utc':_utc_text(end_ts)})
        _atomic_json(archive_path,current)
    except (OSError,ValueError,TypeError):
        pass
    return active


def _active_rotation_kind(active):
    """Return the alternating pool for an active season.

    Only seasons selected from the official inspiration archive count as official.
    Curated one-offs (including Halloween), user brand presets and infinite random
    generator seasons are treated as the generated/custom side of the alternation.
    """
    mode = str((active or {}).get('mode') or '').strip().lower()
    source_kind = str((active or {}).get('source_kind') or '').strip().lower()
    if mode in ('official_random', 'official_archive', 'official_inspiration') or source_kind == 'official':
        return 'official'
    return 'generated'


def _rotation_policy(state):
    policy = dict(state.get('policy') or {})
    policy.update({
        'season_days': ROTATION_SEASON_DAYS,
        'next_rotation': 'alternating_official_generated',
        'alternation': 'official_then_generated_then_official',
        'official_selection': 'random_without_replacement_until_pool_exhausted',
        'generated_selection': 'fresh_random_gdb_season',
        'official_pool': 'gamedata/season_generator_catalog.json:official_inspirations',
        'generated_pool': 'season_generator.py runtime GDB roster',
    })
    return policy


def _build_official_season(sequence, start_ts, catalog, state):
    """Randomly adapt one unused official Season Pass into the 100-tier client format.

    Official inspirations are sampled without replacement within a catalogue cycle.
    Once all official keys have appeared, the used list resets and a new random cycle begins.
    """
    sequence = int(sequence)
    official = _quality_official_inspirations(catalog)
    if not official:
        raise ValueError('official season archive is empty')

    cycle = max(1, int(state.get('official_pool_cycle', 1)))
    used = set(str(x) for x in state.get('official_pool_used_keys', []) if x)
    keys = {str(p['key']) for p in official}
    used.intersection_update(keys)
    remaining = [p for p in official if str(p['key']) not in used]
    if not remaining:
        cycle += 1
        used.clear()
        remaining = list(official)

    seed_material = 'A9-LegendPass-Official-Alternating-v1|%d|%d|%d|%s' % (
        sequence, int(start_ts), cycle, str(state.get('active', {}).get('event_id', '')))
    seed = hashlib.sha256(seed_material.encode('utf-8')).hexdigest()[:20]
    rng = __import__('random').Random(seed)
    chosen = rng.choice(sorted(remaining, key=lambda x: str(x['key'])))
    preset_key = str(chosen['key'])
    event_id = str(uuid.uuid5(uuid.NAMESPACE_URL,
        'a9server://legendpass/official/%d/%d/%d/%s/%s' % (sequence, int(start_ts), cycle, preset_key, seed)))
    end_ts = int(start_ts) + _rotation_duration_seconds()

    base_wiki_path = os.path.join(HERE, 'gamedata', 'brawl_of_the_deep_test_wiki.json')
    with open(base_wiki_path, encoding='utf-8') as f:
        base_wiki = json.load(f)
    thresholds = [int(row[1]) for row in base_wiki['tiers']]
    cosmetics = _season_cosmetics(chosen['local_cars'])
    # The 4.7.0d runtime requires an explicit pack pool of at least eight cars.
    # Build a 10-car GDB-verified pool: all featured cars first, then same-brand
    # support cars where available, followed by a random cross-brand fill.
    roster = _supported_season_roster(min_stars=4)
    roster_by_id = {int(row['id']): row for row in roster}
    featured_ids = [int(x) for x in chosen['local_cars']]
    if any(cid not in roster_by_id for cid in featured_ids):
        raise ValueError('official season contains a featured car missing from the supported GDB roster')
    pack_rng = __import__('random').Random(seed + '|official-pack-pool-v1')
    pack_rows = [roster_by_id[cid] for cid in featured_ids]
    same_brand = [x for x in roster if x['brand'].lower() == str(chosen.get('main_brand','')).lower()
                  and int(x['id']) not in {int(y['id']) for y in pack_rows}]
    pack_rng.shuffle(same_brand)
    same_target = min(len(same_brand), max(0, 7 - len(pack_rows)))
    pack_rows.extend(same_brand[:same_target])
    cross_brand = [x for x in roster if int(x['id']) not in {int(y['id']) for y in pack_rows}]
    pack_rng.shuffle(cross_brand)
    pack_rows.extend(cross_brand[:10 - len(pack_rows)])
    if len(pack_rows) != 10:
        raise ValueError('cannot build a ten-car GDB-verified official pack pool')
    runtime_catalog = dict(catalog)
    runtime_official = []
    for item in catalog.get('official_inspirations', []):
        clone = dict(item)
        if str(clone.get('key')) == preset_key:
            clone['local_cars'] = list(chosen['local_cars'])
            clone['car_names'] = list(chosen['car_names'])
            clone['pack_pool_cars'] = [{'id':int(x['id']),'name':str(x['name'])} for x in pack_rows]
        runtime_official.append(clone)
    runtime_catalog['official_inspirations'] = runtime_official
    import season_generator
    wiki = season_generator.generate(runtime_catalog, preset_key, seed, thresholds, cosmetics, SEASON_CARD_PACK_IDS)
    wiki['_generator']['sequence'] = sequence
    wiki['_generator']['cycle'] = cycle
    wiki['_generator']['mode'] = 'official_random_adaptation'
    wiki['_generator']['official_key'] = preset_key
    wiki['_generator']['official_year'] = int(chosen.get('year', 0) or 0)
    wiki['_generator']['official_native_tier_count'] = int(chosen.get('native_tier_count', 0) or 0)
    wiki['_generator']['official_period'] = str(chosen.get('official_period', ''))
    wiki['_generator']['official_featured_car'] = str(chosen.get('official_featured_car', ''))
    wiki['_active_event'] = {'id': event_id, 'type': '0xD90F9B23',
                             'name': str(chosen.get('season_name') or chosen.get('official_name') or preset_key),
                             'start_utc': _utc_text(start_ts), 'end_utc': _utc_text(end_ts)}
    wiki['_rotation'] = {'sequence': sequence, 'cycle': cycle,
                         'duration_days': _rotation_duration_seconds()/86400.0,
                         'unique_event_uuid': True,
                         'season_kind': 'official',
                         'next_mode': 'random_generated',
                         'official_pool_size': len(official),
                         'official_pool_used_after_this': len(used) + 1}
    wiki['_notes'] = list(wiki.get('_notes', [])) + [
        'Selected randomly from the archived official Season Pass catalogue without replacement within an official cycle.',
        'The original native tier count is metadata only; this legacy client receives a generated 100-tier adaptation.',
        'The next season is an independently generated mixed-brand season.'
    ]

    wiki_file = 'season_official_%s.json' % event_id.replace('-', '')
    wiki_path = os.path.join(HERE, 'data', wiki_file)
    _atomic_json(wiki_path, wiki)
    active = {
        'sequence': sequence,
        'preset_key': preset_key,
        'season_key': '%s__s%d' % (preset_key, sequence),
        'event_id': event_id,
        'season_name': str(chosen.get('season_name') or chosen.get('official_name') or preset_key).upper(),
        'start_ts': int(start_ts), 'end_ts': int(end_ts),
        'start_utc': _utc_text(start_ts), 'end_utc': _utc_text(end_ts),
        'seed': seed, 'wiki_file': wiki_file,
        'wiki_path': os.path.join('data', wiki_file),
        'main_brand': str(chosen.get('main_brand') or 'Unknown'),
        'featured_car_count': len(chosen['local_cars']),
        'pack_pool_count': len(wiki.get('_season_pack_pool', [])),
        'cycle': cycle, 'mode': 'official_random', 'source_kind': 'official',
        'generator_version': 3,
        'official_year': int(chosen.get('year', 0) or 0),
        'official_native_tier_count': int(chosen.get('native_tier_count', 0) or 0),
        'official_period': str(chosen.get('official_period', '')),
    }
    used.add(preset_key)
    progress = {'official_pool_cycle': cycle, 'official_pool_used_keys': sorted(used)}
    return active, progress


def _season_wiki_for_archive(active):
    """Read the exact active wiki without invoking rotation or changing active globals."""
    event_id = str((active or {}).get('event_id') or '')
    if not event_id:
        raise ValueError('active season has no event UUID')
    if _ACTIVE_WIKI_CACHE is not None and str(_ACTIVE_WIKI_ID) == event_id:
        wiki = json.loads(json.dumps(_ACTIVE_WIKI_CACHE, ensure_ascii=False))
        source = 'active_cache'
    else:
        rel = active.get('wiki_path') or os.path.join('gamedata', os.path.basename(str(active.get('wiki_file') or '')))
        path = rel if os.path.isabs(rel) else os.path.join(HERE, rel)
        with open(path, encoding='utf-8-sig') as f:
            wiki = json.load(f)
        source = path
    _apply_legendpass_reward_policy(wiki)
    if not isinstance(wiki, dict) or not isinstance(wiki.get('tiers'), list) or not wiki.get('tiers'):
        raise ValueError('active wiki has no tier table')
    meta = wiki.get('_active_event')
    if isinstance(meta, dict) and meta.get('id') and str(meta.get('id')) != event_id:
        raise ValueError('active wiki UUID does not match rotation state')
    return wiki, source


def _pack_season_wiki_snapshot(wiki, event_id):
    """Compress a self-contained tier table so claims survive loss of loose wiki files."""
    meta = wiki.get('_active_event') if isinstance(wiki, dict) else None
    if not isinstance(meta, dict) or str(meta.get('id') or '') != str(event_id):
        raise ValueError('cannot archive a wiki whose event UUID does not match')
    if not isinstance(wiki.get('tiers'), list) or len(wiki['tiers']) < 1:
        raise ValueError('cannot archive a season without tiers')
    raw = json.dumps(wiki, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    compressed = zlib.compress(raw, 9)
    return {
        'wiki_snapshot_version': 1,
        'wiki_snapshot_sha256': hashlib.sha256(raw).hexdigest(),
        'wiki_snapshot_raw_bytes': len(raw),
        'wiki_snapshot_zlib_b64': base64.b64encode(compressed).decode('ascii'),
    }


def _unpack_season_wiki_snapshot(entry):
    """Decode and authenticate an inline archive snapshot; reject stale/corrupt data."""
    blob = entry.get('wiki_snapshot_zlib_b64')
    if not blob or int(entry.get('wiki_snapshot_version', 0) or 0) != 1:
        return None
    compressed = base64.b64decode(str(blob).encode('ascii'), validate=True)
    raw = zlib.decompress(compressed)
    declared_size = int(entry.get('wiki_snapshot_raw_bytes', len(raw)))
    if len(raw) != declared_size or len(raw) > 2 * 1024 * 1024:
        raise ValueError('archive snapshot size mismatch or exceeds safety limit')
    digest = hashlib.sha256(raw).hexdigest()
    if digest != str(entry.get('wiki_snapshot_sha256') or ''):
        raise ValueError('archive snapshot SHA-256 mismatch')
    wiki = json.loads(raw.decode('utf-8'))
    meta = wiki.get('_active_event') if isinstance(wiki, dict) else None
    if not isinstance(meta, dict) or str(meta.get('id') or '') != str(entry.get('event_id') or ''):
        raise ValueError('archive snapshot event UUID mismatch')
    if not isinstance(wiki.get('tiers'), list) or not wiki['tiers']:
        raise ValueError('archive snapshot has no tiers')
    return wiki


def ensure_active_season(now=None):
    """Advance the queue; a login snapshot pins `now` across profile and calendar serialization."""
    global _ACTIVE_WIKI_CACHE, _ACTIVE_WIKI_ID
    now = _effective_rotation_now(now)
    with _ROTATION_LOCK:
        state = _load_rotation_state()
        if _migrate_rotation_history_snapshots(state):
            try:
                _atomic_json(_ROTATION_STATE, state)
            except OSError as exc:
                try:
                    from core import log
                    log('[LEGENDPASS:ARCHIVE] history snapshot migration could not persist: %r' % (exc,))
                except Exception:
                    pass
        active = state['active']
        # Do not roll the active sequence backwards if Android's clock is corrected backwards.
        now = max(now, int(state.get('last_observed_utc', 0)))
        changed = False
        while now >= int(active['end_ts']):
            history = list(state.get('history', []))
            current_kind = _active_rotation_kind(active)
            try:
                archived_wiki, archive_source = _season_wiki_for_archive(active)
                snapshot_fields = _pack_season_wiki_snapshot(archived_wiki, active['event_id'])
            except Exception as exc:
                # Do not rotate away from a season whose exact rewards cannot be archived.
                # This prevents a later generic claim action from silently falling through
                # to the next season's tier 1.
                try:
                    from core import log
                    log('[SEASON_ROTATION] archive-before-rotation failed; keeping %s (%s): %r' %
                        (active.get('season_name', 'unknown'), active.get('event_id', ''), exc))
                except Exception:
                    pass
                break
            history_row = {
                'sequence': int(active['sequence']),
                'preset_key': active['preset_key'],
                'season_key': active.get('season_key', active['preset_key']),
                'event_id': active['event_id'],
                'season_name': active['season_name'],
                'wiki_file': active.get('wiki_file', ''),
                'wiki_path': active.get('wiki_path', ''),
                'start_utc': active['start_utc'],
                'end_utc': active['end_utc'],
                'completed': True,
                'main_brand': active.get('main_brand'),
                'mode': active.get('mode', 'historical_or_generated'),
                'generator_version': int(active.get('generator_version', 1) or 1),
                'cycle': int(active.get('cycle', 1) or 1),
                'rotation_kind': current_kind,
                'archive_source_at_rotation': archive_source,
                'featured_brands': [_car_brand_from_display_name(str(x.get('name','')))
                                    for x in archived_wiki.get('_season_cars',[])
                                    if isinstance(x,dict) and x.get('name')],
            }
            history_row.update(snapshot_fields)
            history.append(history_row)
            next_sequence = int(state.get('sequence', active['sequence'])) + 1
            try:
                with open(_ROTATION_CATALOG, encoding='utf-8') as f:
                    catalog = json.load(f)
                recent_brands = []
                recent_rows = list(reversed(state.get('history', [])[-3:]))
                recent_rows.append({'main_brand':active.get('main_brand'), 'featured_brands':[
                    _car_brand_from_display_name(str(x.get('name',''))) for x in archived_wiki.get('_season_cars',[])
                    if isinstance(x,dict) and x.get('name')]})
                for recent in recent_rows:
                    season_brands={str(x) for x in recent.get('featured_brands',[]) if x}
                    if recent.get('main_brand'):
                        season_brands.add(str(recent['main_brand']))
                    recent_brands.extend(season_brands)
                # Only suppress overused manufacturers, rather than every brand seen once.
                counts={}
                for brand_name in recent_brands:
                    counts[brand_name.lower()]=counts.get(brand_name.lower(),0)+1
                recent_brands=[brand_name for brand_name,count in counts.items() if count>=2]
                # Current special/custom/generated season is the non-official side.
                # Thus Halloween -> official random; official -> fresh generated random.
                if current_kind == 'official':
                    next_active = _build_generated_season(
                        next_sequence, int(active['end_ts']), catalog, avoid_brands=recent_brands)
                    official_progress = {
                        'official_pool_cycle': max(1, int(state.get('official_pool_cycle', 1))),
                        'official_pool_used_keys': list(state.get('official_pool_used_keys', [])),
                    }
                else:
                    next_active, official_progress = _build_official_season(
                        next_sequence, int(active['end_ts']), catalog, state)
            except Exception as exc:
                # Fail closed: keep the current valid season; never publish a partial event.
                try:
                    from core import log
                    log('[SEASON_ROTATION] alternating selection failed; keeping current season: %r' % (exc,))
                except Exception:
                    pass
                break

            next_kind = _active_rotation_kind(next_active)
            state = {
                'version': 6,
                'archive_snapshot_version': 1,
                'sequence': next_sequence,
                'cycle': int(next_active.get('cycle', state.get('cycle', 1))),
                'active': next_active,
                'history': history,
                'last_observed_utc': now,
                'applied_activation_id': state.get('applied_activation_id', ''),
                '_last_saved_minute': now // 60,
                'policy': _rotation_policy(state),
                'official_pool_cycle': int(official_progress['official_pool_cycle']),
                'official_pool_used_keys': list(official_progress['official_pool_used_keys']),
                'last_rotation_kind': next_kind,
            }
            try:
                _atomic_json(_ROTATION_STATE, state)
                _atomic_json(_ROTATION_ACTIVE_POINTER, {
                    'active_preset': next_active['preset_key'],
                    'event_id': next_active['event_id'],
                    'season_name': next_active['season_name'],
                    'start_utc': next_active['start_utc'],
                    'end_utc': next_active['end_utc'],
                    'sequence': next_sequence,
                    'cycle': state['cycle'],
                    'mode': next_active.get('mode'),
                    'rotation_kind': next_kind,
                    'generator': 'season_generator.py',
                    'generator_version': 3,
                    'catalog': 'gamedata/season_generator_catalog.json',
                })
            except OSError as exc:
                try:
                    from core import log
                    log('[SEASON_ROTATION] cannot persist alternating season state; retaining previous season: %r' % (exc,))
                except Exception:
                    pass
                break
            active = next_active
            changed = True
            try:
                from core import log
                log('[SEASON_ROTATION] activated #%d kind=%s %s id=%s window=%s..%s' % (
                    next_sequence, next_kind, active['season_name'], active['event_id'],
                    active['start_utc'], active['end_utc']))
            except Exception:
                pass

        _apply_rotation_active(active)
        if now > int(state.get('last_observed_utc', 0)):
            state['last_observed_utc'] = now
            if changed or now // 60 != int(state.get('_last_saved_minute', -1)):
                state['_last_saved_minute'] = now // 60
                try:
                    _atomic_json(_ROTATION_STATE, state)
                except OSError:
                    pass
        return changed

def _s(t):
    t = t.encode() if isinstance(t, str) else t
    return u32(len(t)) + t


def _ls_empty():
    return u64(0) + u32(0) + _s(b'')


# ---- recompenses ---------------------------------------------------------------------------------------------
# objets de personnalisation : (voiture, marque, emplacement) -> numero de piece, lu dans A9-business.gdb
SLOTS = {'front': 0, 'rear': 3, 'side': 6, 'hood': 9, 'trunk': 10, 'spoiler': 8, 'roof': 5}
RIMS, TIRES = 4, 7
BRAND_ALIAS = {'AOC': 'OOO', 'VOSSO': 'YOSSO', 'STONEHAVEN': 'STONEHEAVEN', 'RCE': 'MRCE', 'MAXI': 'MAXITIRES',
               'ROYAL': 'ROYALTIRES', 'ROYALTIRES': 'ROYALTIRES'}
DECALS = {'Porsche Taycan Turbo S Decal 1': (111, 67), 'Porsche Taycan Turbo S Decal': (111, 320),
          'McLaren Senna Decal': (94, 332)}
IMPORT_PACK = (2, 3)        # pack de pieces importees -> pieces rares (stat 2, classe D) - contenu reel inconnu
_parts = None


def part_table():
    """{(voiture, MARQUE, emplacement): piece}"""
    global _parts
    if _parts is None:
        import re, cardb, gachadb
        with open(os.path.join(HERE, 'gamedata', 'A9-business.gdb'), 'rb') as f:
            b = f.read()
        idx = gachadb._index(b)
        bykey = {}
        for t, k, o, sz in idx:
            bykey.setdefault(k, (o, sz))
        recs = {}
        for t, k, o, sz in idx:
            if t in cardb.PART_RECORD_TYPES:
                recs[struct.unpack_from('<Q', b, o)[0]] = o
        _parts = {}
        for car, ids in cardb.custom_parts().items():
            for pid in ids:
                o = recs.get(pid)
                if o is None:
                    continue
                slot, ref = struct.unpack_from('<QQ', b, o + 8)
                bo = bykey.get(ref)
                if not bo:
                    continue
                m = re.search(rb'[\x20-\x7e]{3,}', b[bo[0]:bo[0] + min(bo[1], 200)])
                if m:
                    _parts[(car, m.group().decode().upper().replace(' ', ''), slot)] = pid
    return _parts


def _custo(what):
    """'Porsche 918 Spyder Carbon front body part' -> (voiture, piece) ou None"""
    for name, car in sorted(CARS.items(), key=lambda item: len(item[0]), reverse=True):
        if what.startswith(name):
            words = what[len(name):].split()
            break
    else:
        return None
    low = [w.lower() for w in words]
    if low[-2:] == ['body', 'part']:
        slot = SLOTS.get(low[-3]); brand = words[:-3]
    elif low[-1] == 'tires' and len(words) > 1:
        slot = TIRES; brand = words[:-1]
    elif low[-1] in ('rims', 'rim'):
        slot = RIMS; brand = words[:-1]
    else:
        return None
    brand = ''.join(brand).upper()
    brand = BRAND_ALIAS.get(brand, brand)
    pid = part_table().get((car, brand, slot))
    return (car, pid) if pid else None


def convert(rw, ensure_active=True):
    """une recompense du wiki -> liste de (genre, quoi, quantite) ; genre 3 : quoi = (voiture, 0 autocollant |
    1 piece, numero)"""
    kind, amount = rw[0], rw[1]
    what = rw[2] if len(rw) > 2 else ''
    if kind == 'credits':
        # Legacy Brawl rows are ['credits', 1, actual_amount].  Reading field 2 as the
        # quantity silently paid exactly one credit at every milestone.
        credit_amount = what if isinstance(what, (int, float)) else amount
        return [(2, CREDITS, max(0, int(credit_amount)))]
    if kind == 'tokens':
        return [(2, TOKENS, amount)]
    if kind == 'wildcard':
        if not isinstance(what, (list, tuple)) or len(what) != 2:
            raise ValueError('wildcard reward must specify [car_class, star_tier]')
        car_class, star_tier = int(what[0]), int(what[1])
        if not (0 <= car_class <= 4 and 1 <= star_tier <= 5 and int(amount) > 0):
            raise ValueError('wildcard class/tier/amount is outside the supported inventory range')
        return [(7, (car_class, star_tier), int(amount))]
    if kind == 'bp':
        return [(0, CARS[what], amount)]
    if kind == 'import_part':                          # epic import part for the specified season car
        import_car = CARS.get(what, CARS['Porsche 918 Spyder'])
        return [(5, (2, import_car), amount)]
    if kind == 'season_pack':
        return [(9, int(what), max(1, int(amount)))]
    if kind == 'import_pack':
        return [(5, (1,) + IMPORT_PACK, amount)]
    if kind == 'custo':
        found = _custo(what)
        if found:
            return [(3, (found[0], 1, found[1]), 1)]
    if kind == 'decal' and what in DECALS:
        car, vid = DECALS[what]
        return [(3, (car, 0, vid), 1)]
    if kind in ('custo', 'decal'):                     # objet introuvable dans les donnees -> plans de la voiture
        for name, n in (('Porsche 918 Spyder', 2), ('Porsche 718 Cayman', 3), ('Bugatti Chiron', 2),
                        ('Porsche Taycan Turbo S', 2), ('Mercedes-Benz SLR McLaren', 3), ('McLaren Senna', 2),
                        ('Aston Martin Griffith', 3), ('Lamborghini Huracán EVO Spyder', 3),
                        ('Lamborghini Aventador SV Coupé', 3), ('Lamborghini Asterion', 3),
                        ('BMW M4 GTS', 3), ('BMW 3.0 CSL Hommage', 3), ('BMW i8 Roadster', 3),
                        ('Nissan GT-R Nismo', 3), ('Nissan 370Z Nismo', 3), ('Nissan 370Z Neon Edition', 3),
                        ('Ferrari F12tdf', 3), ('Ferrari 488 GTB', 3), ('Ferrari LaFerrari', 3),
                        ('Bugatti Divo', 3), ('Bugatti Veyron 16.4 Grand Sport Vitesse', 3),
                        ('Aston Martin DB11', 3), ('Aston Martin Vantage GT12', 3),
                        ('McLaren P1', 3), ('McLaren 570S Spider', 3), ('Porsche 911 Targa 4S', 3)):
            if what.startswith(name):
                return [(0, CARS[name], n)]
        return [(2, CREDITS, 10000)]
    if kind == 'benefit':
        if 'reputation' in what or 'trade' in what:   # avantage (actif cote serveur dans tous les cas)
            k = int(config(ensure=ensure_active)['benefit_kind'])
            if k:
                # essai d'affichage : genre k, quoi = type de bonus (0 reputation, 1 pieces d'echange : ordre des
                # modeles A9_SEASON_PASS_BENEFIT_REWARD_* du jeu), quantite = pourcentage.  Le genre 6 empeche
                # l'ecran du pass de s'ouvrir.
                return [(k, 0 if 'reputation' in what else 1, int(config()['boost_percent']))]
            return [(2, TOKENS, 25)]
        if 'gas' in what:                              # essence illimitee sur ce serveur
            return [(2, TOKENS, 25 * amount)]
        return [(2, TOKENS, 50)]                       # remise sur le pass suivant
    return []


SEASON_CARD_PACK_IDS = (49969,)  # revision-0 Lamborghini Gacha bundle used for Legend Pass cards
SEASON_CARD_CARS = (111, 41, 53, 108, 110)  # Porsche Season: Taycan Turbo S plus four featured Porsche cars
SEASON_CARD_POOL = [
    {'kind': 0, 'id': 41, 'amount': 1, 'weight': 7693},
    {'kind': 0, 'id': 53, 'amount': 1, 'weight': 7693},
    {'kind': 0, 'id': 85, 'amount': 1, 'weight': 7693},
    {'kind': 0, 'id': 93, 'amount': 1, 'weight': 7693},
    {'kind': 0, 'id': 108, 'amount': 1, 'weight': 7693},
    {'kind': 0, 'id': 109, 'amount': 1, 'weight': 7692},
    {'kind': 0, 'id': 110, 'amount': 1, 'weight': 7692},
    {'kind': 0, 'id': 111, 'amount': 1, 'weight': 7692},
    {'kind': 0, 'id': 112, 'amount': 1, 'weight': 7692},
    {'kind': 0, 'id': 218, 'amount': 1, 'weight': 7692},
    {'kind': 0, 'id': 251, 'amount': 1, 'weight': 7692},
    {'kind': 0, 'id': 252, 'amount': 1, 'weight': 7692},
    {'kind': 0, 'id': 283, 'amount': 1, 'weight': 7692},
]
SEASON_PACK_CARS = tuple(x['id'] for x in SEASON_CARD_POOL)
SEASON_CARDS_PER_PACK = 3
# Client-visible placeholder for a server-opened Season Pass pack: Class B, 1-star Wild Card.
# This is display-only; the internal claim schedule still contains kind 9 and grants the pack's cards.
SEASON_PACK_PREVIEW_WILDCARD = (1, 1)  # game DB class 1 = B; wildcard tier 1 = one star


def cosmetic_fallback_candidates():
    ensure_active_season()
    """Ordered unique (car, which, item) cosmetics that are actually advertised in this season."""
    wiki = _load_wiki()
    found = []
    for _n, _xp, free, legend in wiki.get('tiers', []):
        for rw in list(free) + list(legend):
            if rw and rw[0] in ('custo', 'decal'):
                for kind, what, amount in convert(rw):
                    if kind == 3 and what not in found:
                        found.append(what)
    return found


def _owned_season_cosmetics(player_state, candidates):
    # Read only season-relevant decals/custom parts from the player's binary profile.
    owned = set()
    if player_state is None:
        return owned
    try:
        import profile as profile_module
        for car, which, item in candidates:
            v = profile_module.find_car(player_state, int(car))
            if v is None:
                continue
            if int(which) == 0:
                p = v + profile_module.CAR_OWNED_DECALS_COUNT
                n = struct.unpack_from('<I', player_state, p)[0]
                have = struct.unpack_from('<%dI' % n, player_state, p + 4) if n else ()
            else:
                p = v + profile_module.CAR_OWNED_CUSTOM_PARTS_COUNT
                n = struct.unpack_from('<I', player_state, p)[0]
                have = struct.unpack_from('<%dH' % n, player_state, p + 4) if n else ()
            if int(item) in have:
                owned.add((int(car), int(which), int(item)))
    except (IndexError, struct.error, ValueError, TypeError):
        # On malformed/unreadable profile, retain the normal non-personalized reward table.
        return set()
    return owned


def _cosmetic_alternatives(target, candidates):
    car, which, _item = target
    return ([c for c in candidates if c[0] == car and c[1] == which and c != target] +
            [c for c in candidates if c[0] != car and c[1] == which and c != target] +
            [c for c in candidates if c[1] != which and c != target])


def tiers(player_state=None):
    ensure_active_season()
    # 100-tier schedule; already-owned cosmetics are replaced before display.
    wiki = _load_wiki()
    car = int(config()['legend_start_car'])
    seen, reserved = set(), set()
    candidates = cosmetic_fallback_candidates() if player_state is not None else []
    owned = _owned_season_cosmetics(player_state, candidates)

    def conv(rws):
        out = []
        for rw in rws:
            for x in convert(rw):
                if x[0] == 3:
                    target = tuple(int(v) for v in x[1])
                    if target in seen or target in owned or target in reserved:
                        replacement = next((alt for alt in _cosmetic_alternatives(target, candidates)
                                             if alt not in owned and alt not in reserved and alt not in seen), None)
                        if replacement is not None:
                            x = (3, replacement, x[2])
                            reserved.add(replacement)
                        else:
                            fallback_car = target[0] if target[0] in SEASON_CARD_CARS else SEASON_CARD_CARS[0]
                            x = (0, fallback_car, 4)
                    else:
                        reserved.add(target)
                    seen.add(target)
                    if x[0] == 3:
                        seen.add(tuple(x[1]))
                out.append(x)
        return out

    out = []
    for n, xp, free, legend in wiki['tiers']:
        legend = conv(legend)
        if n == 1 and car:
            legend = [(1, car, 1)] + legend
        out.append((n, xp, conv(free), legend))
    return out


def _display_rewards(rewards, tier=None):
    """Build the client-safe SeasonPass view without exposing native Gacha kind 9.

    The 4.7.0d SeasonPass parser rejects raw kind 9 and can answer that no seasons
    are available. Keep the real pack tuple in the internal tier schedule for the
    server claim handler, but show exactly one supported Class-B 1-star Wild Card
    icon as a visual pack marker. This placeholder is not granted; the claim
    handler still opens the actual server-side pack and rolls its season card pool.
    """
    out = []
    if not (3 <= len(tuple(SEASON_CARD_CARS)) <= 5):
        raise ValueError('active season must define three to five featured cars')
    if not (3 <= len(tuple(SEASON_PACK_CARS)) <= 20):
        raise ValueError('active season card pack pool must contain three to twenty supported cars')
    for kind, what, amount in rewards:
        if kind == 9:
            gacha_id = int(what)
            count = max(1, min(5, int(amount)))
            if int(amount) > 5:
                raise ValueError('Legend Pass pack reward count cannot exceed the claim handler limit of 5')
            if gacha_id not in SEASON_CARD_PACK_IDS or not gachadb_pack_exists(gacha_id):
                raise ValueError('unapproved or missing Legend Pass Gacha ID: %d' % gacha_id)
            # One icon per pack reward cell (not three car-card previews).
            # The real pack count and card drops stay in the internal kind-9 row.
            out.append((7, SEASON_PACK_PREVIEW_WILDCARD, 1))
        else:
            out.append((kind, what, amount))
    if any(kind == 9 for kind, _what, _amount in out):
        raise AssertionError('native SeasonPass kind 9 must never be serialized to 4.7.0d')
    return out


def gachadb_pack_exists(gacha_id):
    """Avoid a hard import cycle while validating the server-only pack reference."""
    try:
        import gachadb
        return bool(gachadb.pack_by_id(int(gacha_id)))
    except Exception:
        return False


def _reward_bytes(kind, what, amount):
    if kind == 9:
        raise ValueError('raw kind-9 rewards are server-internal and cannot enter the client SeasonPass DB')
    if kind == 7:                                      # wildcard blueprint: class, star tier, quantity
        car_class, star_tier = what
        return u8(1) + u8(7) + u64(car_class) + u64(star_tier) + u64(amount)
    if kind == 5:                                      # piece importee : forme 1 (stat, classe) ou 2 (voiture)
        form = what[0]
        return u8(1) + u8(5) + u8(1) + u8(form) + b''.join(u64(x) for x in what[1:]) + u64(amount)
    if kind == 3:                                      # personnalisation : voiture + (0 autocollant | 1 piece, n)
        car, which, n = what
        return u8(1) + u8(3) + u64(car) + u8(1) + u8(which) + u64(n) + u64(amount)
    if kind in (8, 11, 12):                            # genres sans contenu : seulement la quantite
        return u8(1) + u8(kind) + u64(amount)
    return u8(1) + u8(kind) + u64(what) + u64(amount)


# ---- base de la saison ---------------------------------------------------------------------------------------
def _mock_parts():
    try:
        with open(MOCK, 'rb') as f:
            d = f.read()
    except OSError:
        d = zlib.decompress(base64.b64decode(_EMBEDDED_MOCK_ZLIB_B64))
    b = d[0x18 + 10:]

    def ls_end(o):
        n = struct.unpack_from('<I', b, o + 8)[0]; q = o + 12
        for _ in range(n):
            q += 24; q += 4 + struct.unpack_from('<I', b, q)[0]
        return q + 4 + struct.unpack_from('<I', b, q)[0]

    a, bb = struct.unpack_from('<QQ', b, 0)
    o = 0x10; texts = []
    for _ in range(3):
        e = ls_end(o); texts.append(b[o:e]); o = e
    season_id = struct.unpack_from('<Q', b, o)[0]
    n_ep = struct.unpack_from('<I', b, o + 8)[0]
    o += 12; eps = []
    for _ in range(n_ep):
        e = ls_end(o); name = b[o:e]
        idx = struct.unpack_from('<Q', b, e + 1)[0]; colour = b[e + 9:e + 21]
        offset = struct.unpack_from('<Q', b, e + 21)[0]
        eps.append((name, idx, colour, offset))
        nxt = b.find(b'EPISODE %d' % (idx + 1), e)
        if nxt < 0:
            break
        o = nxt - 4 - 24 - 12
    return a, bb, texts, season_id, eps


def _rename(ls_bytes, name):
    lid, n = struct.unpack_from('<QI', ls_bytes, 0); q = 12; out = ls_bytes[:12]
    for _ in range(n):
        out += ls_bytes[q:q + 24]; q += 24
        q += 4 + struct.unpack_from('<I', ls_bytes, q)[0]
        out += _s(name)
    return out + _s(name)


def payload(player_state=None):
    a, bb, texts, season_id, eps = _mock_parts()
    p = u64(a) + u64(bb)
    p += _rename(texts[0], SEASON_NAME) + texts[1] + texts[2] + _ls_empty() + _ls_empty()
    p += u64(CAR_STARS) + u64(EVENT_TYPE)
    # episodes : le bouton missions du jeu attend les missions de l'episode en cours, que le vrai serveur envoyait
    # dans l'etat du joueur (episodes, vide ici).  Sans episode dans la saison, il ne les attend plus.
    # "episodes": true remet les 8 episodes du modele (une mission neutre chacun).
    if not config()['episodes']:
        eps = []
    p += u32(len(eps))
    for name, idx, colour, offset in eps:
        p += name + u8(0) + u64(idx) + colour + u64(offset)
        p += u32(1) + bytes(19)           # une mission neutre (19 octets : variante 0 {u64}, u8, u64, optionnel absent)
        p += u64(0) + u8(0) + u64(0)
    ts = tiers(player_state)
    p += u32(len(ts))
    for n, xp, free, legend in ts:
        p += u64(xp)
        display_free = _display_rewards(free, tier=n)
        display_legend = _display_rewards(legend, tier=n)
        p += u32(len(display_free)) + b''.join(_reward_bytes(*r) for r in display_free)
        p += u32(len(display_legend)) + b''.join(_reward_bytes(*r) for r in display_legend)
        p += u8(0) + u8(0)
    p += u32(0)
    p += u8(0) + u64(0)
    # produits de la boutique : un produit = variant {0: (u64, u64), 1: identifiant de produit (string)}.
    # La boutique lit toujours le produit du Pass de Legende et exige un identifiant (alternative 1) : sans lui,
    # le "+" des credits fait planter le jeu ("You are accessing the wrong type!").
    # Champs lus par la boutique (offsets de l'objet saison) : A 0x2f0 (toujours lu), B 0x2fc, C 0x30c (lot de
    # paliers), D 0x324, E 0x334 (toujours lu), F 0x340.  A et E doivent etre des identifiants.
    p += u8(1) + u8(1) + _s(PRODUCT_LEGEND)                 # A : Pass de Legende
    p += u8(0)                                              # B : absent
    p += u8(0)                                              # C : lot de paliers, absent
    p += u8(0)                                              # D : absent
    p += u8(1) + u8(1) + _s(PRODUCT_BUNDLE)                 # E : Bundle Pass
    p += u8(1) + u8(1) + _s(PRODUCT_BUNDLE_UPGRADE)         # F : Bundle Pass pour qui a deja le Pass de Legende
    p += u64(0) + u64(0)
    p += u32(0)
    p += u64(0) + u8(0) + u64(0)
    return p


def event_db(player_state=None):
    ensure_active_season()
    rec = u64(EVENT_TYPE) + u8(1) + u8(VERSION) + payload(player_state)
    hdr = struct.pack('<QQQ', REVISION, 24, 24 + len(rec))
    tr = u32(1) + struct.pack('<III', EVENT_TYPE, 0, 1) + u64(EVENT_TYPE) + u32(0)
    tr += u32(1) + struct.pack('<QQQQ', EVENT_TYPE, 24, len(rec), RECORD_TYPE)
    return hdr + rec + tr


def season_start(now=None):
    """UTC start timestamp for the active season."""
    ensure_active_season(now)
    return int(SEASON_START_TS)


def season_end(now=None):
    """UTC end timestamp for the active season."""
    ensure_active_season(now)
    return int(SEASON_END_TS)


def season_is_active(now=None):
    now = _effective_rotation_now(now)
    ensure_active_season(now)
    return season_start(now) <= now < season_end(now)


def season_file_suffix_for(event_id, season_key=None):
    # File isolation follows the calendar UUID/season key, not the fixed client event-record type.
    # This also lets the claim handler reopen a completed season without changing global active state.
    return '' if str(season_key or '') in ('porsche_legacy', 'porsche') else '_' + str(event_id).split('-')[0]


def season_file_suffix():
    ensure_active_season()
    return season_file_suffix_for(EVENT_ID, SEASON_KEY)


def xp_ledger_path_for(fed, event_id, season_key=None):
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', str(fed)):
        raise ValueError('fed_id invalide pour nom de fichier')
    return os.path.join(HERE, 'data', 'legendpass_xp_%s%s.json' %
                        (fed, season_file_suffix_for(event_id, season_key)))


def claims_ledger_path_for(fed, event_id, season_key=None):
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', str(fed)):
        raise ValueError('fed_id invalide pour nom de fichier')
    return os.path.join(HERE, 'data', 'legendpass_claims_%s%s.json' %
                        (fed, season_file_suffix_for(event_id, season_key)))


def owned_ledger_path_for(fed, event_id, season_key=None):
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', str(fed)):
        raise ValueError('fed_id invalide pour nom de fichier')
    return os.path.join(HERE, 'data', 'legendpass_owned_%s%s.json' %
                        (fed, season_file_suffix_for(event_id, season_key)))


def seen_seasons_path(fed):
    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}', str(fed)):
        raise ValueError('fed_id invalide pour nom de fichier')
    return os.path.join(HERE, 'data', 'legendpass_seen_seasons_%s.json' % fed)


def mark_season_seen(fed):
    # Persist which season was actually included in this player's login state.
    ensure_active_season()
    path = seen_seasons_path(fed)
    try:
        with open(path, encoding='utf-8-sig') as f:
            data = json.load(f)
        rows = data.get('seasons', []) if isinstance(data, dict) else []
    except (OSError, ValueError, TypeError):
        rows = []
    event_id = str(EVENT_ID)
    rows = [x for x in rows if isinstance(x, dict) and str(x.get('event_id')) != event_id]
    rows.append({'event_id': event_id, 'season_key': str(SEASON_KEY),
                 'season_name': str(SEASON_NAME), 'seen_utc': _utc_text(int(time.time()))})
    # Keep a bounded history; this is an eligibility marker, not player progress.
    _atomic_json(path, {'version': 1, 'seasons': rows[-64:]})
    try:
        from core import log
        log('[LEGENDPASS:SEASON_SEEN] fed=%s event=%s key=%s' % (fed, event_id, SEASON_KEY))
    except Exception:
        pass
    return event_id


def season_was_seen(fed, event_id):
    try:
        with open(seen_seasons_path(fed), encoding='utf-8-sig') as f:
            data = json.load(f)
        rows = data.get('seasons', []) if isinstance(data, dict) else []
        return any(isinstance(x, dict) and str(x.get('event_id')) == str(event_id) for x in rows)
    except (OSError, ValueError, TypeError):
        return False


def xp_ledger_path(fed):
    return xp_ledger_path_for(fed, EVENT_ID, SEASON_KEY)


def claims_ledger_path(fed):
    return claims_ledger_path_for(fed, EVENT_ID, SEASON_KEY)


# ---- progression du joueur -----------------------------------------------------------------------------------
def tiers_reached(xp):
    """paliers atteints avec cette XP (le palier 1 est a 0 PL)"""
    return sum(1 for n, need, f, l in tiers() if int(xp) >= need)


def _claims_path(fed):
    return claims_ledger_path(fed)


def load_claims(fed):
    try:
        with open(_claims_path(fed), encoding='utf-8') as f:
            c = json.load(f)
        if c.get('season') in (EVENT_TYPE, 0xB7010D33):
            return {'free': set(c.get('free', [])), 'legend': set(c.get('legend', []))}
    except (OSError, ValueError, AttributeError):
        pass
    return {'free': set(), 'legend': set()}


def save_claims(fed, claims):
    path = _claims_path(fed)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump({'season': EVENT_TYPE, 'free': sorted(claims['free']), 'legend': sorted(claims['legend'])}, f)
    os.replace(path + '.tmp', path)


def load_claims_for_event(fed, event_id, season_key=None):
    path = claims_ledger_path_for(fed, event_id, season_key)
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        if data.get('season') in (EVENT_TYPE, 0xB7010D33):
            return {'free': set(int(x) for x in data.get('free', [])),
                    'legend': set(int(x) for x in data.get('legend', []))}
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return {'free': set(), 'legend': set()}


def save_claims_for_event(fed, event_id, season_key, claims):
    path = claims_ledger_path_for(fed, event_id, season_key)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'season': EVENT_TYPE, 'free': sorted(claims['free']),
                   'legend': sorted(claims['legend'])}, f)
        f.flush()
        try:
            os.fsync(f.fileno())
        except OSError:
            pass
    os.replace(tmp, path)


def _historical_wiki_path(entry):
    """Locate a previous season's exact wiki without changing the active globals."""
    candidates = []
    for value in (entry.get('wiki_path'), entry.get('wiki_file')):
        if value:
            candidates.append(value if os.path.isabs(value) else os.path.join(HERE, value))
    event_id = str(entry.get('event_id') or '')
    compact = event_id.replace('-', '')
    if compact:
        candidates.extend((
            os.path.join(HERE, 'data', 'season_rotation_%s.json' % compact),
            os.path.join(HERE, 'data', 'season_official_%s.json' % compact),
        ))
    for path in candidates:
        if os.path.isfile(path):
            return path
    # Legacy QA seed / historical builds may have stored a matching wiki under another filename.
    for folder in (os.path.join(HERE, 'data'), os.path.join(HERE, 'gamedata')):
        try:
            names = sorted(n for n in os.listdir(folder) if n.endswith('.json'))
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            try:
                with open(path, encoding='utf-8-sig') as f:
                    data = json.load(f)
                active = data.get('_active_event') if isinstance(data, dict) else None
                if isinstance(active, dict) and str(active.get('id')) == event_id and isinstance(data.get('tiers'), list):
                    return path
            except (OSError, ValueError, TypeError):
                continue
    return None


def _historical_season_key(entry):
    key = str(entry.get('season_key') or '')
    if key:
        return key
    preset_key = str(entry.get('preset_key') or 'season')
    if preset_key in ('porsche_legacy', 'porsche'):
        return preset_key
    if entry.get('sequence'):
        return preset_key + '__s%d' % int(entry['sequence'])
    return preset_key


def _rebuild_historical_wiki_from_catalog(entry, history):
    """Deterministically rebuild generated/official tier data when old loose JSON was lost.

    The UUID is recomputed and must match the archived history row before the rebuilt data
    is accepted. This avoids substituting a merely similar season with a different reward set.
    """
    try:
        with open(_ROTATION_CATALOG, encoding='utf-8-sig') as f:
            catalog = json.load(f)
        sequence = int(entry.get('sequence', 0))
        start_ts = _epoch(entry.get('start_utc'), 0)
        event_id = str(entry.get('event_id') or '')
        preset_key = str(entry.get('preset_key') or '')
        if sequence < 1 or start_ts <= 0 or not event_id or not preset_key:
            return None
        rows = history if isinstance(history, list) else []
        try:
            index = next(i for i, row in enumerate(rows) if row is entry)
        except StopIteration:
            index = next((i for i, row in enumerate(rows)
                          if isinstance(row, dict) and str(row.get('event_id')) == event_id), -1)
        if index < 0:
            return None
        predecessor = rows[index - 1] if index > 0 and isinstance(rows[index - 1], dict) else {}
        start_text = _utc_text(start_ts)
        end_ts = _epoch(entry.get('end_utc'), start_ts + _rotation_duration_seconds())
        end_text = _utc_text(end_ts)
        mode = str(entry.get('mode') or '').lower()
        kind = str(entry.get('rotation_kind') or ('official' if 'official' in mode else 'generated')).lower()
        base_path = os.path.join(HERE, 'gamedata', 'brawl_of_the_deep_test_wiki.json')
        with open(base_path, encoding='utf-8-sig') as f:
            base_wiki = json.load(f)
        thresholds = [int(row[1]) for row in base_wiki['tiers']]

        if kind == 'official' or mode in ('official_random', 'official_archive', 'official_inspiration'):
            generator_version=int(entry.get('generator_version',1) or 1)
            if generator_version >= 3:
                import season_generator as season_gen
            elif generator_version == 2:
                import season_generator_v2 as season_gen
            else:
                import season_generator_legacy as season_gen
            official = ((_quality_official_inspirations(catalog) if generator_version >= 3 else
                         _quality_official_inspirations_v2(catalog)) if generator_version >= 2 else
                        [x for x in catalog.get('official_inspirations', [])
                         if isinstance(x, dict) and x.get('key') and x.get('local_cars')])
            chosen = next((x for x in official if str(x.get('key')) == preset_key), None)
            previous_event_id = str(predecessor.get('event_id') or '')
            if chosen is None or not previous_event_id:
                return None
            official_before = sum(1 for row in rows[:index] if isinstance(row, dict)
                                  and str(row.get('rotation_kind') or '').lower() == 'official')
            stored_cycle = int(entry.get('cycle', 0) or 0)
            if stored_cycle > 0:
                # New history rows persist the exact pool cycle. Older rows use
                # the legacy heuristic, with their version-specific pool size.
                cycles = [stored_cycle]
            else:
                cycle_guess = max(1, official_before // max(1, len(official)) + 1)
                cycle_candidates = [cycle_guess, max(1, cycle_guess - 1), cycle_guess + 1]
                cycle_candidates.extend(range(1, min(8, max(cycle_guess + 2, 3))))
                cycles = sorted(set(cycle_candidates))
            seed = None
            cycle = None
            for c in cycles:
                seed_material = 'A9-LegendPass-Official-Alternating-v1|%d|%d|%d|%s' % (
                    sequence, start_ts, c, previous_event_id)
                candidate_seed = hashlib.sha256(seed_material.encode('utf-8')).hexdigest()[:20]
                candidate_id = str(uuid.uuid5(uuid.NAMESPACE_URL,
                    'a9server://legendpass/official/%d/%d/%d/%s/%s' %
                    (sequence, start_ts, c, preset_key, candidate_seed)))
                if candidate_id == event_id:
                    seed, cycle = candidate_seed, c
                    break
            if seed is None:
                return None

            roster = _supported_season_roster(min_stars=4 if generator_version >= 2 else 0)
            roster_by_id = {int(row['id']): row for row in roster}
            featured_ids = [int(x) for x in chosen['local_cars']]
            if any(cid not in roster_by_id for cid in featured_ids):
                return None
            pack_rng = __import__('random').Random(seed + '|official-pack-pool-v1')
            pack_rows = [roster_by_id[cid] for cid in featured_ids]
            same_brand = [x for x in roster if x['brand'].lower() == str(chosen.get('main_brand', '')).lower()
                          and int(x['id']) not in {int(y['id']) for y in pack_rows}]
            pack_rng.shuffle(same_brand)
            same_target = min(len(same_brand), max(0, 7 - len(pack_rows)))
            pack_rows.extend(same_brand[:same_target])
            cross_brand = [x for x in roster if int(x['id']) not in {int(y['id']) for y in pack_rows}]
            pack_rng.shuffle(cross_brand)
            pack_rows.extend(cross_brand[:10 - len(pack_rows)])
            if len(pack_rows) != 10:
                return None
            runtime_catalog = dict(catalog)
            runtime_official = []
            for item in catalog.get('official_inspirations', []):
                clone = dict(item)
                if str(clone.get('key')) == preset_key:
                    if generator_version >= 2:
                        clone['local_cars'] = list(chosen['local_cars'])
                        clone['car_names'] = list(chosen['car_names'])
                    clone['pack_pool_cars'] = [{'id': int(x['id']), 'name': str(x['name'])} for x in pack_rows]
                runtime_official.append(clone)
            runtime_catalog['official_inspirations'] = runtime_official
            wiki = season_gen.generate(runtime_catalog, preset_key, seed,
                                       thresholds, _season_cosmetics(chosen['local_cars']), SEASON_CARD_PACK_IDS)
            wiki['_generator']['sequence'] = sequence
            wiki['_generator']['cycle'] = cycle
            wiki['_generator']['mode'] = 'official_random_adaptation'
            wiki['_generator']['official_key'] = preset_key
            wiki['_generator']['official_year'] = int(chosen.get('year', 0) or 0)
            wiki['_generator']['official_native_tier_count'] = int(chosen.get('native_tier_count', 0) or 0)
            wiki['_generator']['official_period'] = str(chosen.get('official_period', ''))
            wiki['_generator']['official_featured_car'] = str(chosen.get('official_featured_car', ''))
            wiki['_active_event'] = {'id': event_id, 'type': '0xD90F9B23',
                                     'name': str(chosen.get('season_name') or chosen.get('official_name') or preset_key),
                                     'start_utc': start_text, 'end_utc': end_text}
            wiki['_rotation'] = {'sequence': sequence, 'cycle': cycle,
                                 'duration_days': _rotation_duration_seconds()/86400.0,
                                 'unique_event_uuid': True, 'season_kind': 'official',
                                 'next_mode': 'random_generated', 'official_pool_size': len(official),
                                 'official_pool_used_after_this': (official_before % max(1, len(official))) + 1}
            wiki['_notes'] = list(wiki.get('_notes', [])) + [
                'Reconstructed deterministically from the official season catalogue and matching event UUID.',
                'The original native tier count is metadata only; this legacy client receives a generated 100-tier adaptation.',
                'The next season is an independently generated mixed-brand season.'
            ]
            return wiki

        # Random generated season UUIDs are derived solely from sequence and start timestamp.
        if sequence < 4 or kind != 'generated':
            return None
        generator_version=int(entry.get('generator_version',1) or 1)
        prior_rows=[row for row in rows[max(0,index-3):index] if isinstance(row,dict)]
        seed_namespace='A9-LegendPass-Random-v4' if generator_version >= 3 else 'A9-LegendPass-Random-v3'
        seed = hashlib.sha256((seed_namespace+'|%d|%d' % (sequence, start_ts)).encode()).hexdigest()[:20]
        expected_id = str(uuid.uuid5(uuid.NAMESPACE_URL,
            'a9server://legendpass/random/%d/%s' % (sequence, seed)))
        if expected_id != event_id:
            return None
        if generator_version >= 3:
            prior_rows=[row for row in rows[max(0,index-4):index] if isinstance(row,dict)]
            recent=[]
            for row in prior_rows:
                season_brands={str(x) for x in row.get('featured_brands',[]) if x}
                if row.get('main_brand'): season_brands.add(str(row['main_brand']))
                recent.extend(season_brands)
            counts={}
            for brand_name in recent: counts[brand_name.lower()]=counts.get(brand_name.lower(),0)+1
            avoid_brands=[brand_name for brand_name,count in counts.items() if count>=2]
            import season_generator as season_gen
            preset = _build_random_preset_v2(sequence, seed, catalog, avoid_brands)
        elif generator_version == 2:
            prior_rows=[row for row in rows[max(0,index-3):index] if isinstance(row,dict)]
            avoid_brands=[str(row.get('main_brand') or '') for row in reversed(prior_rows)
                          if row.get('main_brand')]
            import season_generator_v2 as season_gen
            preset = _build_random_preset_v2_legacy(sequence, seed, catalog, avoid_brands)
        else:
            avoid_brands=[str(row.get('main_brand') or '') for row in reversed(prior_rows)
                          if row.get('main_brand')]
            import season_generator_legacy as season_gen
            preset = _build_random_preset_legacy(sequence, seed, catalog, avoid_brands)
        if str(preset.get('key')) != preset_key:
            return None
        work_catalog = dict(catalog)
        work_catalog['historical_specials'] = list(catalog.get('historical_specials', [])) + [preset]
        cosmetics = _season_cosmetics(preset['local_cars'])
        wiki = season_gen.generate(work_catalog, preset['key'], seed, thresholds, cosmetics, SEASON_CARD_PACK_IDS)
        cycle = max(1, sequence - 3)
        wiki['_generator']['sequence'] = sequence
        wiki['_generator']['cycle'] = cycle
        wiki['_generator']['mode'] = 'random_mixed_brand'
        wiki['_generator']['main_prize_car'] = preset['main_prize_car']
        wiki['_generator']['random_mix'] = preset['random_mix']
        wiki['_historical_archive'] = {'official_inspirations': len(catalog.get('official_inspirations', [])),
                                       'brand_presets': len(catalog.get('generated_brand_seasons', [])),
                                       'special_historical_seasons': len(catalog.get('historical_specials', []))}
        wiki['_active_event'] = {'id': event_id, 'type': '0xD90F9B23', 'name': preset['season_name'],
                                 'start_utc': start_text, 'end_utc': end_text}
        wiki['_rotation'] = {'sequence': sequence, 'cycle': cycle,
                             'duration_days': _rotation_duration_seconds()/86400.0,
                             'unique_event_uuid': True, 'next_mode': 'alternating_official_generated'}
        wiki['_notes'] = [
            'Random generated 100-tier season reconstructed from its deterministic event UUID and GDB roster.',
            'Featured roster contains three to five unique GDB-verified cars; mixed manufacturers are allowed.',
            'Season pack pool targets ten GDB-verified cars and includes every featured car.',
            'All existing official inspirations and generated brand presets remain archived in the season catalogue.',
            'The next season starts automatically after the configured rotation duration.'
        ]
        return wiki
    except (OSError, ValueError, TypeError, KeyError, IndexError, ImportError) as exc:
        try:
            from core import log
            log('[LEGENDPASS:ARCHIVE] deterministic wiki reconstruction failed for %s: %r' %
                (entry.get('event_id', ''), exc))
        except Exception:
            pass
        return None


def _load_historical_wiki(entry, history=None):
    """Resolve one season using inline snapshot, existing exact file, then UUID-verified rebuild."""
    try:
        wiki = _unpack_season_wiki_snapshot(entry)
        if wiki is not None:
            return wiki, None, 'embedded_snapshot'
    except (ValueError, TypeError, OSError, zlib.error, base64.binascii.Error) as exc:
        try:
            from core import log
            log('[LEGENDPASS:ARCHIVE] invalid inline snapshot for %s: %r' % (entry.get('event_id', ''), exc))
        except Exception:
            pass
    path = _historical_wiki_path(entry)
    if path:
        try:
            with open(path, encoding='utf-8-sig') as f:
                wiki = json.load(f)
            meta = wiki.get('_active_event') if isinstance(wiki, dict) else None
            if isinstance(meta, dict) and meta.get('id') and str(meta.get('id')) != str(entry.get('event_id') or ''):
                raise ValueError('loose wiki event UUID mismatch')
            if isinstance(wiki, dict) and isinstance(wiki.get('tiers'), list) and wiki['tiers']:
                return wiki, path, 'loose_file'
        except (OSError, ValueError, TypeError) as exc:
            try:
                from core import log
                log('[LEGENDPASS:ARCHIVE] historical file failed validation for %s: %r' %
                    (entry.get('event_id', ''), exc))
            except Exception:
                pass
    rebuilt = _rebuild_historical_wiki_from_catalog(entry, history or [])
    if rebuilt is not None:
        try:
            if str(rebuilt.get('_active_event', {}).get('id')) != str(entry.get('event_id') or ''):
                raise ValueError('rebuilt wiki UUID mismatch')
            return rebuilt, None, 'deterministic_catalog_rebuild'
        except (ValueError, TypeError):
            pass
    return None, None, 'unavailable'


def _migrate_rotation_history_snapshots(state):
    """One-time migration: embed any still-recoverable R58/R57 history wikis."""
    if not isinstance(state, dict) or int(state.get('archive_snapshot_version', 0) or 0) >= 1:
        return False
    history = state.get('history')
    if not isinstance(history, list):
        history = []
        state['history'] = history
    migrated = 0
    unrecoverable = 0
    for entry in history:
        if not isinstance(entry, dict) or not entry.get('completed') or entry.get('wiki_snapshot_zlib_b64'):
            continue
        wiki, _path, source = _load_historical_wiki(entry, history)
        if wiki is None:
            unrecoverable += 1
            continue
        try:
            entry.update(_pack_season_wiki_snapshot(wiki, entry.get('event_id')))
            entry['archive_source_migration'] = source
            migrated += 1
        except (ValueError, TypeError):
            unrecoverable += 1
    state['archive_snapshot_version'] = 1
    state['archive_snapshot_migration'] = {
        'completed_utc': _utc_text(int(time.time())),
        'migrated': migrated,
        'unrecoverable': unrecoverable,
    }
    try:
        from core import log
        log('[LEGENDPASS:ARCHIVE] history snapshot migration done migrated=%d unrecoverable=%d' %
            (migrated, unrecoverable))
    except Exception:
        pass
    return True

def _historical_pack_pool(wiki, featured_ids):
    rows = wiki.get('_season_pack_pool')
    if isinstance(rows, list) and rows:
        if not (8 <= len(rows) <= 20):
            raise ValueError('historical season pack pool must contain 8 to 20 cars')
        allowed = {int(x['id']) for x in rows if isinstance(x, dict) and 'id' in x}
        allowed.update(int(x['id']) for x in wiki.get('_season_cars', []) if isinstance(x, dict) and 'id' in x)
        pool, seen = [], set()
        for item in rows:
            cid, weight = int(item['id']), int(item['weight'])
            if cid not in allowed or cid in seen or weight <= 0:
                raise ValueError('invalid historical pack pool entry')
            seen.add(cid)
            pool.append({'kind': 0, 'id': cid, 'amount': 1, 'weight': weight})
        if sum(x['weight'] for x in pool) != 100000:
            raise ValueError('historical pack pool weights do not total 100000')
        return pool
    if not (3 <= len(featured_ids) <= 5):
        raise ValueError('historical season lacks a valid featured-car list')
    weights = wiki.get('_reward_balance', {}).get('card_pool_weights', {})
    if len(featured_ids) == 3:
        fallback = (45000, 35000, 20000)
    else:
        q, r = divmod(100000, len(featured_ids))
        fallback = tuple(q + (1 if i < r else 0) for i in range(len(featured_ids)))
    pool = [{'kind': 0, 'id': int(car), 'amount': 1,
             'weight': int(weights.get(str(car), fallback[i]))}
            for i, car in enumerate(featured_ids)]
    if sum(x['weight'] for x in pool) != 100000:
        raise ValueError('historical fallback pack weights do not total 100000')
    return pool


def _tiers_from_historical_wiki(wiki, player_state, featured_ids):
    """Convert a saved old-season wiki into the same internal reward tuples as tiers()."""
    car = int(config(ensure=False)['legend_start_car'])
    candidates = []
    for _n, _xp, free, legend in wiki.get('tiers', []):
        for rw in list(free) + list(legend):
            if rw and rw[0] in ('custo', 'decal'):
                for kind, what, _amount in convert(rw, ensure_active=False):
                    if kind == 3 and what not in candidates:
                        candidates.append(what)
    owned = _owned_season_cosmetics(player_state, candidates)
    seen, reserved, out = set(), set(), []

    def conv(rows):
        result = []
        for rw in rows:
            for reward in convert(rw, ensure_active=False):
                if reward[0] == 3:
                    target = tuple(int(v) for v in reward[1])
                    if target in seen or target in owned or target in reserved:
                        replacement = next((alt for alt in _cosmetic_alternatives(target, candidates)
                                            if alt not in owned and alt not in reserved and alt not in seen), None)
                        if replacement is not None:
                            reward = (3, replacement, reward[2])
                            reserved.add(replacement)
                        else:
                            fallback_car = target[0] if target[0] in featured_ids else featured_ids[0]
                            reward = (0, fallback_car, 4)
                    else:
                        reserved.add(target)
                    seen.add(target)
                    if reward[0] == 3:
                        seen.add(tuple(reward[1]))
                result.append(reward)
        return result

    for tier, need, free, legend in wiki.get('tiers', []):
        free_rewards = conv(free)
        legend_rewards = conv(legend)
        if int(tier) == 1 and car:
            legend_rewards = [(1, car, 1)] + legend_rewards
        out.append((int(tier), int(need), free_rewards, legend_rewards))
    return out, candidates


def pending_completed_season(fed, player_state=None, skip_event_ids=None):
    """Return the newest completed season's pending rewards or a fail-closed archive marker."""
    try:
        with open(_ROTATION_STATE, encoding='utf-8-sig') as f:
            state = json.load(f)
    except (OSError, ValueError, TypeError):
        return None
    history = state.get('history', []) if isinstance(state, dict) else []
    history = history if isinstance(history, list) else []
    latest_completed_event_id = next((str(x.get('event_id') or '') for x in reversed(history)
                                      if isinstance(x, dict) and x.get('completed') and x.get('event_id')), '')
    skip_event_ids = set(str(x) for x in (skip_event_ids or ()))
    for entry in reversed(history):
        if not isinstance(entry, dict) or not entry.get('completed'):
            continue
        event_id = str(entry.get('event_id') or '')
        if not event_id or event_id in skip_event_ids:
            continue
        season_key = _historical_season_key(entry)
        xp_path = xp_ledger_path_for(fed, event_id, season_key)
        try:
            with open(xp_path, encoding='utf-8') as f:
                ledger = json.load(f)
            if ledger.get('season_id') not in (EVENT_TYPE, 0xB7010D33):
                continue
            xp_source = 'xp_ledger'
        except FileNotFoundError:
            # Tier 1 has a zero-XP threshold. Profiles upgrading from R57 may not yet
            # have a SEASON_SEEN marker, so the latest completed season is migrated once.
            seen_before_expiry = season_was_seen(fed, event_id)
            # Migrate only a structurally valid real rotation row. A malformed or
            # placeholder history entry must not block claims or create tier 1.
            try:
                valid_latest_row = (int(entry.get('sequence', 0)) > 0 and
                                    bool(entry.get('preset_key')) and
                                    bool(entry.get('start_utc')) and bool(entry.get('end_utc')))
            except (TypeError, ValueError):
                valid_latest_row = False
            latest_r57_migration = (event_id == latest_completed_event_id and valid_latest_row)
            if not seen_before_expiry and not latest_r57_migration:
                continue
            ledger = {'experience': 0}
            xp_source = ('seen_season_zero_xp' if seen_before_expiry
                         else 'latest_completed_zero_xp_migration')
        wiki, wiki_path, wiki_source = _load_historical_wiki(entry, history)
        if wiki is None:
            # Crucial: do not fall through to the currently active pass and grant its tier 1.
            # An eligible previous season exists, but its exact reward table is unavailable.
            try:
                from core import log
                log('[LEGENDPASS:ARCHIVE] BLOCKED claim: previous season archive unavailable fed=%s season=%s event=%s xp_source=%s' %
                    (fed, entry.get('season_name', ''), event_id, xp_source))
            except Exception:
                pass
            return {'archive_missing': True, 'event_id': event_id,
                    'season_name': str(entry.get('season_name') or 'COMPLETED SEASON'),
                    'xp_source': xp_source, 'season_key': season_key}
        try:
            raw_tiers = wiki.get('tiers')
            if not isinstance(raw_tiers, list) or not raw_tiers:
                raise ValueError('historical season has no tiers')
            max_experience = max(0, int(raw_tiers[-1][1]))
            xp = max(0, min(max_experience, int(ledger.get('experience', 0))))
            claims = load_claims_for_event(fed, event_id, season_key)
            featured_ids = [int(x['id']) for x in wiki.get('_season_cars', [])]
            if not (3 <= len(featured_ids) <= 5) or len(set(featured_ids)) != len(featured_ids):
                raise ValueError('historical featured-car table is invalid')
            pack_pool = _historical_pack_pool(wiki, featured_ids)
            old_tiers, cosmetic_candidates = _tiers_from_historical_wiki(wiki, player_state, featured_ids)
            todo = []
            for tier, need, free, legend in old_tiers:
                if xp < need:
                    break
                if free and tier not in claims['free']:
                    todo.append((tier, 'free', free))
                if legend and tier not in claims['legend']:
                    todo.append((tier, 'legend', legend))
            if todo:
                try:
                    from core import log
                    log('[LEGENDPASS:ARCHIVE] resolved event=%s source=%s wiki_source=%s xp=%d pending=%d' %
                        (event_id, xp_source, wiki_source, xp, len(todo)))
                except Exception:
                    pass
                return {
                    'event_id': event_id,
                    'season_key': season_key,
                    'season_name': str(entry.get('season_name') or wiki.get('_active_event', {}).get('name') or 'COMPLETED SEASON'),
                    'wiki_path': wiki_path,
                    'wiki_source': wiki_source,
                    'xp': xp,
                    'xp_source': xp_source,
                    'claims': claims,
                    'todo': todo,
                    'featured_ids': featured_ids,
                    'pack_pool': pack_pool,
                    'cosmetic_candidates': cosmetic_candidates,
                }
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            try:
                from core import log
                log('[LEGENDPASS:ARCHIVE] BLOCKED claim: invalid recovered season %s: %r' % (event_id, exc))
            except Exception:
                pass
            return {'archive_missing': True, 'event_id': event_id,
                    'season_name': str(entry.get('season_name') or 'COMPLETED SEASON'),
                    'xp_source': xp_source, 'season_key': season_key}
    return None

def max_xp():
    """XP du dernier palier : au-dela, la barre du pass reste pleine (comme dans le vrai jeu)"""
    return tiers()[-1][1]


def load_xp(fed):
    try:
        with open(xp_ledger_path(fed), encoding='utf-8') as f:
            ledger = json.load(f)
        if ledger.get('season_id') in (EVENT_TYPE, 0xB7010D33):
            return max(0, min(max_xp(), int(ledger.get('experience', 0))))   # clamped to the 100th tier
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return 0


def tier_states(xp, claims, premium_owned=False):
    """{tier: (free state, Legend state)} for reached tiers.

    The client probe contains premium rewards even for profiles that do not own the pass.
    Such rewards must not be marked claimable: otherwise the UI enables "Claim all", sends
    SeasonPassClaimPendingRewards, and the server correctly filters the premium claim, so the
    button appears to do nothing. Use CLAIMED as the non-claimable state (the format has only
    CLAIMABLE/CLAIMED here); after a verified purchase, premium_owned=True exposes the rewards.
    """
    cfg = config()
    out = {}
    for n, need, free, legend in tiers():
        if xp < need:
            break
        f = cfg['state_claimed'] if (not free or n in claims['free']) else cfg['state_claimable']
        l = cfg['state_claimed'] if (not legend or not premium_owned or n in claims['legend']) else cfg['state_claimable']
        out[n] = (f, l)
    return out


def state_block(fed, now=None, probe=None, premium_owned=False):
    """Build seasonPassSystem using the real probe while keeping ownership profile-specific.

    The supplied PC probe has optActiveLegendPassType already present. That made every fresh
    profile appear to own the premium pass. The field is the optional-u32 at the final 8-byte
    tail (presence byte + enum value); it is absent unless a verified per-profile purchase exists.
    """
    if probe is None:
        probe = load_probe()
    # Record the UUID whose pass state was actually sent to this profile. This lets
    # the claim handler recover old tier 1 (need=0) even when the XP ledger is absent.
    mark_season_seen(fed)
    xp = load_xp(fed)
    states = tier_states(xp, load_claims(fed), premium_owned=premium_owned)
    TIERS_AT = 100                      # u32 nombre de paliers, puis n x {u8 palier, u8 gratuit, u8 Legende}
    n_old = struct.unpack_from('<I', probe, TIERS_AT)[0]
    end = TIERS_AT + 4 + 3 * n_old
    head = bytearray(probe[:TIERS_AT])
    struct.pack_into('<Q', head, 84, season_end(now))                     # endDate
    # dans l'etat (et les reactions), un palier est designe par son rang a partir de 0 : palier 1 -> 0
    body = u32(len(states)) + b''.join(bytes([n - 1, f, l]) for n, (f, l) in sorted(states.items()))
    suffix = bytearray(probe[end:])
    struct.pack_into('<I', suffix, len(suffix) - 12, xp)                  # currentExperience
    if suffix[4] == 2:                     # optBenefits.extraMaintenanceSlots du modele (2 = "+2 essence")
        suffix[4] = int(config()['extra_gas_slots']) & 0xff
    # optBenefits.boosters : u32 n=4 puis 4 pourcentages (modele : 10, 10, 10, 50).  Le jeu calcule lui-meme ses
    # affichages avec (ex. vente d'une piece : prix x (1 + bonus)) : ils doivent valoir les bonus du serveur.
    if struct.unpack_from('<I', suffix, 6)[0] == 4:
        rep, trade = boosts_for_xp(xp)
        for i, v in enumerate((rep, trade, 0)):     # [reputation, echange, XP de saison] ; le 4e (50) est laisse tel quel
            struct.pack_into('<I', suffix, 10 + 4 * i, v)
    # optActiveLegendPassType: optional u32 located after currentExperience in the supplied
    # 295-byte state sample. The author probe has present=1, which falsely marks everyone as owner.
    active_pass_off = len(suffix) - 8
    if active_pass_off < 0 or active_pass_off + 5 > len(suffix):
        raise ValueError('season probe has no room for optActiveLegendPassType')
    suffix[active_pass_off] = 1 if premium_owned else 0
    struct.pack_into('<I', suffix, active_pass_off + 1, 0)
    return bytes(head) + body + bytes(suffix), xp, len(states)


# ---- avantages de saison (actifs cote serveur) ---------------------------------------------------------------
def boosts_for_xp(xp):
    """(bonus de reputation, bonus de pieces d'echange) en pourcentage pour cette XP"""
    cfg = config()
    n = tiers_reached(xp)
    return (int(cfg['boost_percent']) if n >= cfg['reputation_boost_tier'] else 0,
            int(cfg['boost_percent']) if n >= cfg['trade_boost_tier'] else 0)


def boosts(fed):
    """(multiplicateur de reputation, multiplicateur de pieces d'echange) selon les paliers Legende atteints"""
    cfg = config()
    n = tiers_reached(load_xp(fed))
    k = 1 + cfg['boost_percent'] / 100.0
    return (k if n >= cfg['reputation_boost_tier'] else 1.0, k if n >= cfg['trade_boost_tier'] else 1.0)


# ---- reactions -----------------------------------------------------------------------------------------------
def r_experience(old, new, legend_pass_type=None, extra_experience=None):
    ensure_active_season()
    """SeasonPass XP reaction; optional fields use presence byte + u32 when present."""
    out = bytes([SYS_SEASON_PASS, 6]) + _s(EVENT_ID) + struct.pack('<III', old, new, 0)
    out += u8(0) if legend_pass_type is None else u8(1) + u32(legend_pass_type)
    out += u8(0) if extra_experience is None else u8(1) + u32(extra_experience)
    return out


def r_tier_state_for_event(event_id, tier, track, state):
    """Tier-state reaction addressed to a specific calendar UUID, including completed seasons."""
    return bytes([SYS_SEASON_PASS, 10]) + _s(str(event_id)) + u8(tier - 1) + struct.pack('<II', track, state)


def r_tier_state(tier, track, state):
    ensure_active_season()
    """tier = displayed tier number (1..100); the game stores it as a zero-based byte"""
    return r_tier_state_for_event(EVENT_ID, tier, track, state)


def progress_reactions(old_xp, new_xp, claims, premium_owned=False):
    """Return XP/tier reactions without unlocking the premium lane before purchase."""
    top = max_xp()
    old_xp, new_xp = min(old_xp, top), min(new_xp, top)
    if new_xp == old_xp:
        return []
    cfg = config()
    rs = [r_experience(old_xp, new_xp)]
    for n, need, free, legend in tiers():
        if old_xp < need <= new_xp:
            for track, rewards, key in ((cfg['track_free'], free, 'free'), (cfg['track_legend'], legend, 'legend')):
                lane_locked = (key == 'legend' and not premium_owned)
                st = cfg['state_claimable'] if rewards and n not in claims[key] and not lane_locked else cfg['state_claimed']
                rs.append(r_tier_state(n, track, st))
    return rs


def pending(fed, player_state=None):
    """[(palier, 'free'|'legend', [recompenses])] encore a recuperer"""
    xp = load_xp(fed); claims = load_claims(fed)
    out = []
    for n, need, free, legend in tiers(player_state):
        if xp < need:
            break
        if free and n not in claims['free']:
            out.append((n, 'free', free))
        if legend and n not in claims['legend']:
            out.append((n, 'legend', legend))
    return out


if __name__ == '__main__':
    db = event_db()
    ts = tiers()
    print('base V14 : %d octets, %d paliers, fin %s' % (len(db), len(ts), time.strftime('%Y-%m-%d', time.gmtime(season_end()))))
    for n, xp, f, l in ts[:5]:
        print(n, xp, f, l)
