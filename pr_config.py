# -*- coding: utf-8 -*-
"""Config voor de promo-radar: bonuskalender (ontdekkingsbron) -> eigen promoties in de CMS."""
import os

# Ontdekkingsbron: alleen gebruikt om te zien WELKE acties er lopen. Feiten, data en
# banners komen van de promotiepagina's van de bookmaker zelf (zie BOOKMAKERS).
CALENDAR_URL = "https://www.onlinecasinoground.nl/casino-bonussen/"

PROMOTIES = "65e6fb5b08aed95b983b590f"
BOOKMAKERS_COLL = "64ff0fbd5a8f205b05d54686"

# Afbeeldingen: de Webflow-token mist 'assets:write', dus we hosten de WebP in de publieke
# repo en laten Webflow 'm via {"url": ...} ingesten (komt op de Webflow-CDN met onze naam).
ASSET_DIR = "assets/promos"
RAW_BASE = "https://raw.githubusercontent.com/BetExperts/bet-experts-superodd/main/assets/promos/"
IMG_MAX = 800          # max. breedte/hoogte in px
IMG_QUALITY = 76       # WebP-kwaliteit (doel < 40 KB)

# Kalender-operator (uit de logo-bestandsnaam) -> bookmaker-id in onze CMS + officiële promo-pagina's.
# Operators die hier niet staan (geen deal) worden overgeslagen.
BOOKMAKERS = {
    "jacks.nl":      {"id": "64ff0fbd5a8f205b05d5465c", "name": "JACKS.NL",  "pages": ["https://jacks.nl/promoties"]},
    "oranje-palace": {"id": "6aad0c21a14e9435daf42e79", "name": "Oranje Palace", "pages": ["https://www.oranjepalace.nl/nl/promoties", "https://www.oranjepalace.nl/nl/toernooien"]},
    "circus":        {"id": None, "name": "Circus",    "pages": ["https://www.circus.nl/nl/promoties", "https://www.circus.nl/nl/promoties/casino",
                                                                  "https://www.circus.nl/nl/promoties/sport", "https://www.circus.nl/nl/promoties/toernooien"]},
    "leovegas":      {"id": None, "name": "LeoVegas",  "pages": ["https://www.leovegas.nl/promoties", "https://www.leovegas.nl/promoties/wedden"]},
    "betmgm":        {"id": None, "name": "BetMGM",    "pages": ["https://www.betmgm.nl/promoties", "https://www.betmgm.nl/promoties/casino",
                                                                  "https://www.betmgm.nl/promoties/wedden"]},
    "toto":          {"id": "669ab9f5aceb8b717cea24c3", "name": "TOTO",      "pages": ["https://www.toto.nl/acties"]},
    "hard-rock":     {"id": None, "name": "Hard Rock Casino", "pages": ["https://hardrockcasino.nl/promoties"]},
    "888":           {"id": None, "name": "888",       "pages": ["https://www.888.nl/nl/promotions"]},
    "vbet":          {"id": None, "name": "Vbet",      "pages": ["https://www.vbet.nl/nl/promotions"]},
    "tonybet":       {"id": None, "name": "Tonybet",   "pages": ["https://tonybet.nl/promotions"]},
    "unibet":        {"id": None, "name": "Unibet",    "pages": ["https://www.unibet.nl/promotions", "https://www.unibet.nl/promotions/betting",
                                                                  "https://www.unibet.nl/promotions/casino"]},
    "one":           {"id": None, "name": "One Casino", "pages": ["https://nl.onecasino.com/promotions"]},
    "711":           {"id": None, "name": "711",       "pages": ["https://www.711.nl/promoties"]},
    "comeon":        {"id": None, "name": "ComeOn!",   "pages": ["https://www.comeon.nl/nl/promoties"]},
    "bet365":        {"id": None, "name": "Bet365",    "pages": []},     # promo's zitten achter de app/login
    # Directe bron (niet in de kalender): starcasino.nl/bonussen via pr_starcasino.py
    "starcasino":    {"id": "6a7afdaa4a7453c17d31cab5", "name": "Starcasino", "pages": []},
}
# Vaste affiliatelink per operator (gaat vóór de automatische keuze uit de welkomstbonussen)
# TOTO (directe bron toto.nl/acties): sport- en casinolink apart
TOTO_AFFILIATE = {
    "SPORT": "https://www.bet-experts.nl/go/toto",
    "CASINO": "https://www.bet-experts.nl/go/toto-casino",
}
# Acties (geen welkomstbonus) van deze bookmakers -> algemene promotiepagina-link i.p.v. de welkomstbonus-link.
# Oranje Palace (16-10-2026): één promotiepagina voor casino en sport; Lucky's Quest heeft per editie een andere URL.
PROMOTIE_LINK = {
    "6aad0c21a14e9435daf42e79": "https://www.bet-experts.nl/go/oranjepalace-quest",
}
AFFILIATE_OVERRIDE = {
    "starcasino": "https://www.bet-experts.nl/go/starcasino-casino",
}
# id None -> wordt bij de start opgezocht op naam in de Bookmakers-collectie.

# Kalender-types -> onze labels (voor het veld bonus-types en de filters)
TYPE_LABELS = {
    "welcomeBonus": "welkomstbonus", "sportBonus": "sport", "freeBetsBonus": "free-bets",
    "freeSpinsBonus": "free-spins", "betAndGetBonus": "bet-and-get", "noDepositBonus": "no-deposit",
    "depositBonus": "stortingsbonus", "cashDropBonus": "cash-drop", "tournamentBonus": "toernooi",
    "loyaltyBonus": "loyaliteit", "casinoAppsBonus": "casino-app", "liveCasinoBonus": "live-casino",
    "jackpotBonus": "jackpot", "bingoBonus": "bingo", "pokerBonus": "poker", "bonusCodeBonus": "bonuscode",
}
SPORT_TYPES = {"sportBonus", "freeBetsBonus", "betAndGetBonus"}

# Promotie-rubrieken
RUBRIEK = {
    "welkomstbonus": "65e7184eac16c5708f019c90", "free-bets": "65f1b2b7726eafb3921efdd5",
    "no-deposit": "65e718dc381280c80e7b6e8b", "stortingsbonus": "65e718905cce36906ffc6a34",
    "casino": "65e718ae4d11a64bccab872e", "specials": "65eb24f2e8d4c04e87892eab",
    "100x": "65e7186a56e4d824ad5f1787",
}
GELDIG_SPORT = "9c0fbc22d905260428d1de2988b86dea"
GELDIG_CASINO = "149fd8f57ae471590f6553417235ec74"

# Welkomstbonussen beheert de gebruiker zelf met exacte deal-cijfers -> altijd als draft.
WELCOME_AS_DRAFT = True
# kalenderkaarten met welkomst-tag die de gebruiker tóch als promo wil (key = card_key)
WELCOME_TOEGESTAAN = {"hard-rock|zet-20-in-en-krijg-20-live-casino-tegoed|altijd-geldig"}

STATE_FILE = "state/promo_radar.json"
DISCLAIMER = "Wat kost gokken jou? Stop op tijd. 18+ | Speel bewust."

# Filter "Nieuw": promo's die korter dan NIEUW_DAGEN geleden zijn aangemaakt krijgen de rubriek 'nieuw'.
# De eerste bulk (24-09-2026) telt niet mee -> pas vanaf NIEUW_VANAF.
NIEUW_DAGEN = 3
NIEUW_VANAF = "2026-09-25"

# Handmatig 'Nieuw' tot en met deze datum (item-id -> YYYY-MM-DD), naast de automatische 3-dagenregel.
NIEUW_HANDMATIG = {
    "66c5cc4307ddceb00c519f75": "2026-09-27",   # ComeOn! Dubbele Casino Welkomstbonus
    "6ab5284c35713b17e2523870": "2026-09-27",   # 888 Casino Welkomstbonus Special
}

# Opruiming: alleen BEKENDE eenmalige promo's (radar-promo's + state-status 'einddatum') waarvan 'Geldig tot' langer dan OPRUIM_MARGE_UUR voorbij is, wordt
# offline gehaald + verwijderd (met 301). Uitgezonderd: evergreen pagina's die agents hergebruiken
# voor de volgende boost/wedstrijd (hun 'Geldig tot' schuift steeds mee).
OPRUIM_MARGE_UUR = 2
EVERGREEN_SLUGS = {
    "bet365-super-odd",                              # Bet365 Super Odd (so-agent)
    "oranje-palace-luckys-boost",                    # Oranje Palace Lucky's Boost (op-agent)
    "toto-50x-je-inzet",                             # TOTO 50x (toto-agent)
    "888sport-odd-boosts-pak-60-00x-je-inzet",       # 888sport 60x (s888-agent)
    "toto-lekker-man",                               # TOTO Lekker Man (toto_lekkerman.py)
    "unibet-uniboost",                               # Unibet Uniboost (Super Boost van Unibet, handmatig bijwerken)
    "toto-maandag-gratis-spins",                     # TOTO Maandag: elke maandag (handmatig, spel wisselt per week)
    "jacks-nl-superboost",                           # JACKS.NL Superboost (jacks_superboost.py, specials-pagina)
    "jacks-nl-odds-boost",                           # JACKS.NL Odds Boost (homepage-boost, handmatig bijwerken; state/jacks_oddsboost.json)
    "betmgm-odds-boost",                             # BetMGM Odds Boost (handmatig via betmgm_boost.py, geen bron om te scrapen)
    "jacks-nl-100x-je-inzet",                        # JACKS.NL 100x (vaste pagina, bij elke nieuwe 100x-actie bijwerken)
    "711-super-boost",                               # 711 Super Boost (s7-agent)
    "starcasino-gouden-boost",                       # Starcasino Gouden Boost (sc_goudenboost.py, elk uur)
    # Terugkerende acties: blijven staan en worden bijgewerkt zodra ze terugkomen (gebruiker, 24-09)
    "comeon-welkomstbonus-dubbel-casino-400-free-spins-bij-comeon",
    "888-casino-welkomstbonus-special-400-free-spins",
    "toto-exclusief-speel-25-en-krijg-20-free-spins",   # wekelijks (woe+do), wordt bijgewerkt via RECURRING
    "711-super-early-payout---win-al-bij-een-doelpunt-voorsprong-van-nederland",  # komt bij elke Oranje-wedstrijd terug (gebruiker, 25-09)
}

# Wekelijks terugkerende acties met een wisselend spel: de radar werkt ze bij vanuit de kalender.
# days = weekdagen (ma=0) waarop de actie loopt; slot_re haalt het spel uit de kalender-bullets.
RECURRING = [
    {"item_id": "6ab53f21ed7e65c979c56788", "op": "toto", "title_re": r"exclusief.*20 free spins",
     "days": [2, 3], "slot_re": r"geldig op (?:het spel )?(.+?)\.?$", "naam": "TOTO Exclusief"},
]
