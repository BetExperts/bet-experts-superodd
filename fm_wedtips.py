# -*- coding: utf-8 -*-
"""Wedtips voor nieuwe voorbeschouwingen uit FootyMetrics (gebruiker, 22-10-2026).

Voor elke voorbeschouwing (Nieuws-collectie, 'wedtips' in de slug) met een lege 'Wedtip 1' en een
aftrap in de toekomst zoekt dit script de wedstrijd op FootyMetrics en verzamelt kandidaat-tips uit:
  - team trends van de wedstrijd (hit rate, hits tegen de tegenstander, H2H-hits, odds per bookmaker)
  - player trends van de wedstrijd (hit rate + AI-modelkans, odds per bookmaker)
  - de AI-kansen van de wedstrijd (over/under, BTTS, teamgoals, corners)
Per kandidaat een geschatte kans (model + trend + tegenstander + H2H) en value = kans × odd − 1.
Daaruit max. 4 tips, beste eerst (Wedtip 1 = beste), elke odd ≥ 1.45, max. 2 spelers-tips, één tip
per markt. Eén NL-bookmaker per artikel (die de meeste van de beste tips aanbiedt); de quoteringen
zijn van die bookmaker. Kambi-odds → vaste keuze uit Jaspers Kambi-partners, nooit BetCity.

Schrijft ALLEEN staged (PATCH /items/{id}): drafts blijven draft, ingeplande items blijven ingepland,
niets gaat live. Velden die al gevuld zijn worden nooit overschreven. Jasper controleert alles.

Draaien (Mac, gebruikt een kopie van het FootyMetrics-scannerprofiel):
    .venv/bin/python fm_wedtips.py --dry            # voorstellen tonen
    .venv/bin/python fm_wedtips.py                  # velden invullen
    .venv/bin/python fm_wedtips.py --slug <slug>    # één voorbeschouwing (ook --dry)
"""
import argparse, html, json, os, re, shutil, statistics, tempfile, time, unicodedata, urllib.request, zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import urlencode

from playwright.sync_api import sync_playwright

import fm_value as fv   # gedeelde bekerregel (beker_ok)

PROFILE = Path.home() / "Library" / "Application Support" / "betexperts-footymetrics-chrome"
BASE = "https://www.footymetrics.com"
TOKEN = os.environ.get("WEBFLOW_TOKEN", "")
NIEUWS = "64ff0fbd5a8f205b05d54656"

MIN_ODD, MIN_HIT, MIN_KANS, MAX_TIPS, MAX_SPELERS = 1.40, 70, 0.72, 3, 1
# Jasper 4-11 (na goede resultaten): "het mogen er ook 3 zijn, als ze allemaal maar goed zijn" → max. 3, eisen gelijk
# Jasper 3-11: "liever 2 goede tips of 1 i.p.v. 4 tips waarvan meerdere fout" → max. 2, kans ≥72%, value ≥8%
# Jasper 3-11: wedtips alleen tussen 1.40 en 1.70. Is een lijn van 2+ goed, dan de veiligere lijn eronder die wél in het
# bereik valt (die staat als eigen kandidaat in de trends). Daarom sorteren op kans + value: de zekerdere lijn wint.
MAX_ODD = 1.70
# Geen enkele tip voldoet? Dan toch de beste losse tip (Jasper 22-10: "1 wedtip is ook goed, als het maar de beste is").
FALLBACK_KANS, FALLBACK_ODD, FALLBACK_VALUE = 0.70, 1.40, 0.05  # 3-11: liever geen tip dan een zwakke
# Super sub (invalregel bij bookmakers, bv. Wissel+/Gouden Wissel) alleen in topcompetities; lagere competities hebben
# dat niet (Jasper 22-10). FootyMetrics-league-ids: PL, La Liga, Serie A, Bundesliga, Ligue 1, Eredivisie, CL, EL, ECL.
SUPER_SUB_LEAGUES = {8, 564, 384, 82, 301, 72, 2, 5, 2286}
MIN_VALUE = 0.08     # geschatte value ≥ 8% (3-11: eerst 0, daarna max. 2 sterke tips)
MIN_VAN = 5          # trend over minstens 5 wedstrijden ('thuis 4/4' is te dun)
# --parels (Jasper, 23-10): alleen de echte parels, anders niets invullen. Het model zelf moet de tip dragen.
PAREL_MODEL, PAREL_VALUE, PAREL_HIT, PAREL_OPP, PAREL_H2H_PCT = 0.60, 0.08, 75, 2, 0.60   # H2H: geen, of ≥60% raak
# Teammarkten zoals Jasper ze tipt
# (Jaspers selectie 22-10: BTTS, goals, shots, shots on target, tackles, saves; geen corners/kaarten/fouls/offsides.)
TEAM_KEYS = {"goals", "btts", "sh", "sot", "tackles", "saves"}
ALLE_BK = "1,2,3,4,5,101,102,104,105,106,107,109,110,111,112,113,114,115,116,117,118,120,122"   # 122 = Vbet (29-10)

# NL-merkgroepen: FootyMetrics-id's met dezelfde odds → (Webflow Bookmakers-item)
GROEPEN = {
    "bet365": {"ids": (1,), "item": ("Bet365", "651bd6728c40de720bd8072a")},
    "toto": {"ids": (104, "toto"), "item": ("TOTO", "669ab9f5aceb8b717cea24c3")},   # "toto" = sport-api.toto.nl (26-11)
    "starcasino": {"ids": (5, 105), "item": ("Starcasino", "6a7afdaa4a7453c17d31cab5")},
    "kambi": {"ids": (2, 101), "item": None},     # → Kambi-partner, zie kambi_partner()
    # niet bij FootyMetrics; odds van hun eigen site via nl_extra.py (23-10-2026)
    "888": {"ids": ("888",), "item": ("888sport", "6909dcf78e3c22a32d06e2ad")},
    "comeon": {"ids": ("comeon",), "item": ("ComeOn", "66a24463b6de25483eec85e9")},
    "vbet": {"ids": ("vbet", 122), "item": ("Vbet", "67c9acaf7db0b29e5b03370d")},
    "circus": {"ids": ("circus",), "item": ("Circus", "64ff0fbd5a8f205b05d54670")},
    "onecasino": {"ids": ("onecasino",), "item": ("One Casino", "67974cf05b546fe28ef78cdc")},   # 27-10-2026
    # Kambi-bookmakers apart (29-10-2026): elk eigen odds; 'kambi' (FootyMetrics 2/101) valt weg zodra deze bekend zijn
    "oranjepalace": {"ids": ("oranjepalace",), "item": ("Oranje Palace", "6aad0c21a14e9435daf42e79")},
    "jacks": {"ids": ("jacks",), "item": ("JACKS.NL", "64ff0fbd5a8f205b05d5465c")},
    "unibet": {"ids": ("unibet",), "item": ("Unibet", "64ff0fbd5a8f205b05d54687")},
    "leovegas": {"ids": ("leovegas",), "item": ("LeoVegas", "6526a08a94d8631739581743")},
    "betmgm": {"ids": ("betmgm",), "item": ("BetMGM", "66bb685ec057aa8c4337ceea")},
    "bingoal": {"ids": ("bingoal",), "item": ("Bingoal", "68dd287867de5cd59d44dc39")},
    "711": {"ids": ("711",), "item": ("711", "66a8a87062108480763b7309")},
}
KAMBI_GROEPEN = ("oranjepalace", "jacks", "unibet", "leovegas", "betmgm", "bingoal", "711")


def beste_groep(odds, sleutel=""):
    """(groep, odd) met de hoogste odd; bij gelijke odd tussen Kambi-bookmakers afwisselen (vast per tip)."""
    g, top = max(odds.items(), key=lambda x: x[1])
    gelijk = sorted(x for x, v in odds.items() if v >= top - 1e-9 and x in KAMBI_GROEPEN)
    if len(gelijk) > 1:
        g = gelijk[zlib.crc32(str(sleutel).encode()) % len(gelijk)]
    return g, top
KAMBI_PARTNERS = [("JACKS.NL", "64ff0fbd5a8f205b05d5465c"), ("Bingoal", "68dd287867de5cd59d44dc39"),
                  ("BetMGM", "66bb685ec057aa8c4337ceea"), ("LeoVegas", "6526a08a94d8631739581743"),
                  ("Oranje Palace", "6aad0c21a14e9435daf42e79")]


# ---------------------------------------------------------------- webflow
def _req(method, url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Bearer " + TOKEN, "accept": "application/json", "content-type": "application/json"})
    for _ in range(5):
        try:
            return json.load(urllib.request.urlopen(r, timeout=60))
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                time.sleep(int(e.headers.get("Retry-After", "5")) + 1)
                continue
            raise
    raise RuntimeError("Webflow blijft weigeren")


WEDTIP_VELDEN = [f"wedtip-{i}-2" for i in range(1, 5)] + [f"quotering-wedtip-{i}" for i in range(1, 5)] \
    + ["bookmaker-wedtips"] + [f"bookmaker-wedtip-{i}" for i in range(1, 5)]
# Keuzevelden 'Bookmaker wedtip 1-4' (23-10-2026; referentievelden kon niet: max. 10 per collectie).
# Optie-id's per veld: state/wedtip_bm_opties.json. Optienaam = naam in site-static/bookmakers.json.
OPTIES = json.loads((Path(__file__).resolve().parent / "state" / "wedtip_bm_opties.json").read_text())
GROEP_NAAM = {"bet365": "Bet365", "toto": "TOTO", "starcasino": "Starcasino", "888": "888sport",
              "comeon": "ComeOn!", "vbet": "Vbet", "circus": "Circus", "onecasino": "One Casino",
              "oranjepalace": "Oranje Palace", "jacks": "JACKS.NL", "unibet": "Unibet", "leovegas": "LeoVegas",
              "betmgm": "BetMGM", "bingoal": "Bingoal", "711": "711"}
STATE = Path(__file__).resolve().parent / "state" / "fm_wedtips.json"   # wat de agent zelf invulde


def load_state():
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {}


def eigen_invulling(it, state):
    """True als de wedtipvelden nog precies zo staan als de agent ze invulde (Jasper heeft niets aangepast)."""
    oud = state.get(it["id"])
    fd = it["fieldData"]
    return bool(oud) and all((fd.get(k) or "") == (oud.get(k) or "") for k in WEDTIP_VELDEN)


def voorspelling(fd):
    """Voorspelde uitslag van de preview-agent: velden thuisteam-score/uitteam-score, anders 'Eindvoorspelling: 2-1'."""
    a, b = fd.get("thuisteam-score"), fd.get("uitteam-score")
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return int(a), int(b)
    tekst = re.sub(r"<[^>]+>", "", " ".join(fd.get(v) or "" for v in ("content", "content-2", "content-3")))
    m = re.search(r"Eindvoorspelling:\s*(\d+)\s*-\s*(\d+)", html.unescape(tekst))
    return (int(m.group(1)), int(m.group(2))) if m else None


def voorbeschouwingen(slug=None, herzien=False, state=None):
    """Staged items (dus ook drafts/ingepland) met lege Wedtip 1 en aftrap in de toekomst.
    herzien: ook items die de agent eerder invulde en die Jasper nog niet heeft aangepast."""
    now = datetime.now(timezone.utc)
    items = []
    for off in range(0, 400, 100):
        b = _req("GET", f"https://api.webflow.com/v2/collections/{NIEUWS}/items?limit=100&offset={off}"
                        f"&sortBy=createdOn&sortOrder=desc").get("items") or []
        items += b
        if len(b) < 100:
            break
    uit = []
    for it in items:
        fd = it["fieldData"]
        # rubriek Voorbeschouwing (switch) = altijd een wedtip-artikel; teams uit de titel 'Wedtips X – Y: …'
        if not fd.get("voorbeschouwing-2") or not teams(fd.get("name"))[0] or (slug and fd["slug"] != slug):
            continue
        if not slug and (fd.get("wedtip-1-2") or "").strip() \
                and not (herzien and eigen_invulling(it, state or {})):
            continue
        ko = fd.get("datum-tijd-van-wedstrijd")
        if not ko or ts(ko) < now:
            continue
        # Jasper 10-11: jeugdinterlands (Jong Oranje, U21/U19 …) krijgen geen wedtips; daar mag in NL niet op gewed worden.
        # Niet op 'Jong' filteren: Jong PSV/Ajax/AZ/Utrecht spelen in de KKD en daar mag wél op gewed worden.
        if re.search(r"(?i)\bu ?(17|19|20|21|23)\b|onder[ -]?(17|19|20|21|23)\b|jong oranje",
                     f"{fd.get('name')} {fd.get('league-slug')}".replace("-", " ")):
            continue
        thuis, uitteam = teams(fd.get("name"))
        if thuis:
            uit.append({"item": it, "ko": ts(ko), "thuis": thuis, "uit": uitteam, "score": voorspelling(fd)})
    return uit


# ---------------------------------------------------------------- helpers
def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# æ/ø/ß vallen bij NFKD weg ('Nordsjælland' werd 'nordsjlland', 30-10); eerst uitschrijven.
LETTERS = str.maketrans({"æ": "ae", "Æ": "ae", "ø": "o", "Ø": "o", "ß": "ss", "ı": "i", "đ": "d", "ł": "l"})
# Zelfde club, andere naam bij FootyMetrics (aftraptijd wordt daarnaast nog gecontroleerd)
ALIAS = {"man united": "manchester united", "man utd": "manchester united", "psg": "paris saint germain", "paris sg": "paris saint germain", "atletico de madrid": "atletico madrid", "fc copenhagen": "fc kobenhavn", "copenhagen": "kobenhavn", "athletic bilbao": "athletic club", "atletico mg": "atletico mineiro", "athletico pr": "atletico paranaense",
         "athletico paranaense": "atletico paranaense", "m gladbach": "monchengladbach", "mgladbach": "monchengladbach",
         "borussia monchengladbach": "monchengladbach",
         "heart of midlothian": "hearts", "aarhus": "agf", "agf aarhus": "agf", "rode ster belgrado": "crvena zvezda",
         "fk crvena zvezda": "crvena zvezda", "red star belgrade": "crvena zvezda",
         "nottm forest": "nottingham forest", "man city": "manchester city",
         "sint truidense": "sint truiden", "st truiden": "sint truiden", "stvv": "sint truiden",
         # 24-11: Nederlandse/andere spelling in de voorbeschouwing
         "olympiakos piraeus": "olympiacos", "olympiakos": "olympiacos", "union sint gillis": "union st gilloise",
         "fc kopenhagen": "fc kobenhavn", "kopenhagen": "kobenhavn", "al diriyah": "al diraiyah fc",
         "al qadisiyah": "al qadsiah"}  # 25-11
# Landen: Nederlandse naam in de voorbeschouwing → Engelse naam bij FootyMetrics (interlands, 10-11-2026)
ALIAS.update({
    "turkije": "turkiye", "belgie": "belgium", "tsjechie": "czech republic", "spanje": "spain", "italie": "italy",
    "frankrijk": "france", "engeland": "england", "kroatie": "croatia", "wit rusland": "belarus", "letland": "latvia",
    "albanie": "albania", "armenie": "armenia", "somalie": "somalia", "guinee": "guinea", "guinee bissau": "guinea bissau",
    "madagaskar": "madagascar", "soedan": "sudan", "ivoorkust": "cote d ivoire", "kameroen": "cameroon",
    "namibie": "namibia", "centraal afrikaanse republiek": "central african republic", "dr congo": "congo dr",
    "equatoriaal guinea": "equatorial guinea", "nederland": "netherlands", "duitsland": "germany", "noorwegen": "norway",
    "zweden": "sweden", "denemarken": "denmark", "polen": "poland", "oostenrijk": "austria", "zwitserland": "switzerland",
    "schotland": "scotland", "ierland": "republic of ireland", "noord ierland": "northern ireland", "hongarije": "hungary",
    "roemenie": "romania", "bulgarije": "bulgaria", "griekenland": "greece", "oekraine": "ukraine", "rusland": "russia",
    "servie": "serbia", "slowakije": "slovakia", "slovenie": "slovenia", "bosnie en herzegovina": "bosnia and herzegovina",
    "bosnie herzegovina": "bosnia and herzegovina", "zuid soedan": "south sudan", "noord macedonie": "north macedonia", "ijsland": "iceland",
    "georgie": "georgia", "azerbeidzjan": "azerbaijan", "kazachstan": "kazakhstan", "litouwen": "lithuania",
    "estland": "estonia", "moldavie": "moldova", "luxemburg": "luxembourg", "faeroer": "faroe islands",
    "marokko": "morocco", "egypte": "egypt", "algerije": "algeria", "tunesie": "tunisia", "zuid afrika": "south africa",
    "kaapverdie": "cape verde", "oeganda": "uganda", "kenia": "kenya", "libie": "libya", "mauritanie": "mauritania",
    "brazilie": "brazil", "argentinie": "argentina", "colombia": "colombia", "verenigde staten": "usa",
    "zuid korea": "south korea", "noord korea": "north korea", "saudi arabie": "saudi arabia", "australie": "australia",
    "nieuw zeeland": "new zealand", "oezbekistan": "uzbekistan", "maleisie": "malaysia", "indonesie": "indonesia",
    "comoren": "comoros", "congo brazzaville": "congo", "ethiopie": "ethiopia", "denemarken u21": "denmark u21",
    "nederland u21": "netherlands u21", "duitsland u21": "germany u21", "engeland u21": "england u21", "belgie u21": "belgium u21",
    "japan": "japan", "china": "china", "india": "india", "chili": "chile", "peru": "peru", "uruguay": "uruguay",
})


def norm(s):
    s = unicodedata.normalize("NFKD", html.unescape(s or "").translate(LETTERS)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s).strip()
    return ALIAS.get(s, s)


STOP = {"fc", "sc", "ac", "afc", "cf", "sv", "vfb", "rb", "as", "us", "ss", "sk", "kv", "club", "de", "real",
        "atletico", "borussia", "manchester", "sporting", "united", "city", "inter", "racing", "madrid",
        "milan", "athletic", "olympique", "paris", "saint", "royal", "union", "young", "jong", "tc", "lp",
        "u21", "u23", "saudi", "top"}


def zelfde_team(a, b):
    a, b = norm(a), norm(b)
    if not a or not b:
        return False
    if a == b or a in b or b in a:
        return True
    wa = {w for w in a.split() if len(w) >= 3 and w not in STOP}
    wb = {w for w in b.split() if len(w) >= 3 and w not in STOP}
    return bool(wa & wb)


def teams(naam):
    m = re.search(r"Wedtips\s+(.*?)\s*:", html.unescape(naam or ""))
    p = re.split(r"\s+[–—-]+\s+", m.group(1).strip()) if m else []
    return (p[0].strip(), p[-1].strip()) if len(p) >= 2 else (None, None)


def fl(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- footymetrics
class FM:
    """Headless Chrome op een kopie van het scannerprofiel (de LaunchAgent gebruikt het origineel)."""

    def __enter__(self):
        self.tmp = Path(tempfile.mkdtemp()) / "p"
        shutil.copytree(PROFILE, self.tmp, ignore=shutil.ignore_patterns(
            "Singleton*", "*.lock", "Cache", "Code Cache", "GPUCache", "Service Worker", "RunningChromeVersion"),
            ignore_dangling_symlinks=True)   # Chrome-symlinks die alleen bestaan terwijl de scanner draait
        self.pw = sync_playwright().start()
        self.ctx = self.pw.chromium.launch_persistent_context(str(self.tmp), channel="chrome", headless=True)
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.page.goto(f"{BASE}/trends/player-all", wait_until="domcontentloaded", timeout=60000)
        self.page.wait_for_timeout(3000)
        return self

    def __exit__(self, *a):
        self.ctx.close()
        self.pw.stop()
        shutil.rmtree(self.tmp.parent, ignore_errors=True)

    def get(self, path, params=None, verplicht=False):
        url = path + ("?" + urlencode(params) if params else "")
        for poging in range(4):
            res = self.page.evaluate("""async (u) => {
                const r = await fetch(u, {credentials: 'include'});
                return {s: r.status, b: r.ok ? await r.json() : null};
            }""", url)
            time.sleep(0.8)
            if res["s"] == 200:
                return res["b"]
            if res["s"] not in (429, 500, 502, 503, 504):
                break
            time.sleep(10 * (poging + 1))            # afgeremd: rustig opnieuw
        if verplicht:
            raise RuntimeError(f"FootyMetrics gaf {res['s']} op {path}")
        return None

    def fixtures(self, datum):
        lijst = self.get("/api/front/fixtures", {"date": datum, "tz": "Europe/Amsterdam", "late": 1}) or []
        uit = [f for l in (lijst if isinstance(lijst, list) else []) if isinstance(l, dict) for f in l.get("fixtures") or []]
        fv.markeer_bekende_duels(self.get, uit)   # bekerduel tussen bekende tegenstanders = gewone regels (29-10)
        fv.onthoud_namen(uit)                     # namen voor het VIP-portaal
        return uit

    def alle_paginas(self, path, params):
        uit, page, pages = [], 1, 1
        while page <= min(pages, 6):
            b = self.get(path, {**params, "page": page}, verplicht=True) or {}
            uit += b.get("data") or []
            pages = (b.get("pagination") or {}).get("pages") or 1
            page += 1
        return uit

    def team_trends(self, apid):
        return self.alle_paginas(f"/api/front/trends/fixtures/{apid}/teams", {
            "sort": "hr-h", "min_opp_hits": 0, "min_h2h_hits": 0, "min_hit": 70, "min_matches": 4,
            "directions": "over,under,yes,no,most", "parties": "match,team",
            "markets": "1,2,3,4,5,6,7,8,9,10", "bookmakers": ALLE_BK, "league_only": "false"})

    def speler_trends(self, apid, super_sub=False):
        return self.alle_paginas(f"/api/front/trends/fixtures/{apid}/players", {
            # zelfde als Jaspers filter (22-10): Started only (so), Super sub (ss), inactieve spelers en
            # niet-starters uitsluiten (xin/xnrs). Zonder 'so' telden invalbeurten mee en vielen o.a. Canales weg.
            "sort": "hr-h", "min_hit": 70, "min_matches": 4, "lineup": "all", "lines": "", "pos": "1,2,3,4",
            "so": "true", "xin": "true", "xnrs": "true", **({"ss": "true"} if super_sub else {}),
            "bookmakers": ALLE_BK, "markets": "1,2,3,4,5,14,6,12,7,8,9,10,15,11,13", "league_only": "false"})

    def ai(self, apid):
        return (self.get(f"/api/front/predictions/{apid}/premium") or {}).get("matchProbability") or {}


def zoek_fixture(fm, v, cache):
    datum = v["ko"].astimezone(timezone(timedelta(hours=2))).strftime("%Y-%m-%d")
    for d in {datum, (v["ko"] - timedelta(hours=12)).strftime("%Y-%m-%d"), v["ko"].strftime("%Y-%m-%d")}:
        if d not in cache:
            cache[d] = fm.fixtures(d)
        for f in cache[d]:
            if abs((ts(f["timestamp"]) - v["ko"]).total_seconds()) <= 900 \
                    and zelfde_team((f.get("Home") or {}).get("name"), v["thuis"]) \
                    and zelfde_team((f.get("Away") or {}).get("name"), v["uit"]):
                return f
    return None


# ---------------------------------------------------------------- kandidaten
def odds_per_groep(odds, kant):
    """{'bet365': 1.85, 'kambi': 1.80, ...} — hoogste odd per NL-merkgroep voor deze kant."""
    uit, alle = {}, []
    echte_toto = any(o.get("bk") == "toto" and fl(o.get(kant)) for o in odds or [])
    for o in odds or []:
        v = fl(o.get(kant))
        if not v or v <= 1:
            continue
        if echte_toto and o.get("bk") == 104:      # echte TOTO-prijs (sport-api.toto.nl) wint van FootyMetrics' TOTO (26-11)
            continue
        alle.append((o.get("bk"), v))
        for g, info in GROEPEN.items():
            if o.get("bk") in info["ids"]:
                uit[g] = max(v, uit.get(g, 0))
    # Uitschieters weg: een odd ≥1.35× de mediaan van de andere bookmakers is bijna altijd een verkeerd gekoppelde markt
    # (22-10-2026: TOTO 'schot op doel' 2.20 stond bij FootyMetrics als 'schoten' terwijl de rest 1.15-1.20 bood).
    if any(g in uit for g in KAMBI_GROEPEN):
        uit.pop("kambi", None)                     # algemene FootyMetrics-Kambi-odd niet naast de echte bookmakers
    kambi_ids = {i for g in KAMBI_GROEPEN + ("kambi",) for i in GROEPEN[g]["ids"]}
    for g in list(uit):
        is_kambi = any(i in kambi_ids for i in GROEPEN[g]["ids"])
        rest = [v for bk, v in alle if bk not in GROEPEN[g]["ids"] and bk not in kambi_ids]
        kambi = [v for bk, v in alle if bk in kambi_ids]
        if kambi and not is_kambi:
            rest.append(max(kambi))                # alle Kambi-bookmakers tellen samen als één
        if len(rest) >= 2 and uit[g] >= 1.35 * statistics.median(rest):
            del uit[g]
    return uit


def lijn_sleutel(line):
    """2.5 → '25' (voor prob_over25)."""
    return str(line).replace(".", "")


def ai_kans(ai, fx, t):
    """AI-kans van de wedstrijd voor een team trend, als die markt in de AI-voorspelling zit."""
    if not ai:
        return None
    m, d, l = t.get("market") or "", t.get("direction"), lijn_sleutel(t.get("line"))
    k = None
    if m == "total_goals":
        k = f"prob_{d}{l}"
    elif m in ("home_goals", "away_goals"):
        k = f"prob_{m.split('_')[0]}_{d}{l}"
    elif m == "btts" or t.get("key") == "btts":
        k = "prob_btts" if d == "yes" else "prob_btts_no"
    elif m == "total_corners":
        k = f"prob_{d}{l}_corners"
    v = ai.get(k) if k else None
    if v is None and k:
        v = fx.get(k)          # de wedstrijdlijst heeft een deel van de kansen ook
    return v / 100 if v is not None else None


def schat(hit, van, opp=None, h2h=None, model=None):
    """Geschatte kans: modelkans weegt het zwaarst, daarna de trend (gekrompen naar 50%),
    hits tegen deze tegenstander-categorie en de onderlinge duels."""
    delen = [((hit * van / 100 + 2) / (van + 4), 3)]
    if model is not None:
        delen.append((model, 4))
    if opp is not None:
        delen.append((opp, 2))
    if h2h is not None:
        delen.append((h2h, 1))
    return sum(p * w for p, w in delen) / sum(w for _, w in delen)


EENHEID = {"goals": ("doelpunt", "doelpunten"), "corners": ("hoekschop", "hoekschoppen"),
           "cards": ("kaart", "kaarten"), "sh": ("schot", "schoten"), "sot": ("schot op doel", "schoten op doel"),
           "tackles": ("tackle", "tackles"), "foulsc": ("overtreding", "overtredingen"),
           "foulsC": ("overtreding", "overtredingen"), "foulsD": ("overtreding ondergaan", "overtredingen ondergaan"),
           "offsides": ("buitenspel", "keer buitenspel"), "saves": ("redding", "reddingen"),
           "assists": ("assist", "assists"), "sotob": ("schot op doel van buiten de zestien",
                                                     "schoten op doel van buiten de zestien"),
           "shotsCreated": ("gecreëerde kans", "gecreëerde kansen"), "passes": ("pass", "passes")}


def lijn_tekst(richting, line, key):
    line = fl(line)
    enk, mv = EENHEID.get(key, (key, key))
    woord = "Meer dan" if richting == "over" else "Minder dan"
    return f"{woord} {line:g} {enk if line == 0.5 else mv}"


def team_tip_tekst(t, fx, v):
    """Tekst in Jaspers stijl, met de teamnamen uit het artikel."""
    m, key, d = t.get("market") or "", t.get("key"), t.get("direction")
    if key == "btts" or m == "btts":
        return "Beide teams scoren" if d == "yes" else "Beide teams scoren | NEE"     # Jaspers notatie
    if d not in ("over", "under"):
        return None
    if m.startswith("total_"):
        return lijn_tekst(d, t["line"], key)
    if m.startswith("home_") or m.startswith("away_"):
        team = v["thuis"] if m.startswith("home_") else v["uit"]
        if key == "goals" and d == "over" and fl(t["line"]) == 0.5:
            return f"{team} - Scoort"
        return f"{team} - {lijn_tekst(d, t['line'], key)}"
    return None


OND_VELDEN = ["wedstrijd-1", "wedstrijd-2", "wedstrijd-3", "onderbouwing-wedtip-4-2"]   # 'Onderbouwing wedtip 1-4'
STAT_NAAM = {"sh": "schoten", "sot": "schoten op doel", "goals": "doelpunten", "saves": "reddingen", "tackles": "tackles"}
TOTAAL_WERKW = {"sh": "werden er {} {} schoten gelost", "sot": "kwamen er {} {} schoten op doel",
                "goals": "vielen er {} {} doelpunten", "saves": "werden er {} {} reddingen verricht",
                "tackles": "werden er {} {} tackles gemaakt"}


def _onderbouwing_markt(r, kans):
    """Onderbouwing voor 1X2 / dubbele kans / BTTS / O2.5 uit uitslag_kandidaten (vorm op locatie + kans)."""
    vt, vu, th, ui, c = r.get("vorm_thuis") or [], r.get("vorm_uit") or [], r["thuis"], r["uit"], r["code"]
    def n(rij, f):
        return sum(1 for a, b in rij if f(a, b))
    if c in ("1", "1X"):
        w, g, l = n(vt, lambda a, b: a > b), n(vt, lambda a, b: a == b), n(vt, lambda a, b: a < b)
        zin = (f"{th} won {w} van de laatste {len(vt)} thuisduels" if c == "1" else
               f"{th} verloor {'geen' if l == 0 else 'maar ' + str(l)} van de laatste {len(vt)} thuisduels ({w} zeges, {g} gelijk)") + "."
        lu = n(vu, lambda a, b: a < b)
        if vu and lu >= len(vu) / 2:
            zin += f" {ui} verloor {lu} van zijn laatste {len(vu)} uitduels."
    elif c in ("2", "X2"):
        w, g, l = n(vu, lambda a, b: a > b), n(vu, lambda a, b: a == b), n(vu, lambda a, b: a < b)
        zin = (f"{ui} won {w} van de laatste {len(vu)} uitduels" if c == "2" else
               f"{ui} verloor {'geen' if l == 0 else 'maar ' + str(l)} van de laatste {len(vu)} uitduels ({w} zeges, {g} gelijk)") + "."
        lt = n(vt, lambda a, b: a < b)
        if vt and lt >= len(vt) / 2:
            zin += f" {th} verloor {lt} van zijn laatste {len(vt)} thuisduels."
    elif c == "btts":
        zin = (f"Beide ploegen scoorden in {n(vt, lambda a, b: a and b)} van de laatste {len(vt)} thuisduels van {th} "
               f"en in {n(vu, lambda a, b: a and b)} van de laatste {len(vu)} uitduels van {ui}.")
    elif c == "o15":
        zin = (f"In {n(vt, lambda a, b: a + b > 1)} van de laatste {len(vt)} thuisduels van {th} en "
               f"{n(vu, lambda a, b: a + b > 1)} van de laatste {len(vu)} uitduels van {ui} vielen minstens 2 doelpunten.")
    else:
        zin = (f"In {n(vt, lambda a, b: a + b > 2)} van de laatste {len(vt)} thuisduels van {th} en "
               f"{n(vu, lambda a, b: a + b > 2)} van de laatste {len(vu)} uitduels van {ui} vielen minstens 3 doelpunten.")
    return zin + (f" Geschatte kans: {kans * 100:.0f}%." if kans else "")


def onderbouwing(ruw, thuis, uit, kans=None, tekst=""):
    """Korte onderbouwing van één wedtip voor het CMS-veld 'Onderbouwing wedtip N' (Jasper 3-11): de reeks van het
    team of de speler, wat de tegenstander toelaat, de onderlinge duels en de geschatte kans."""
    if ruw and ruw.get("bron") == "combi":           # bet builder: onderbouwing per been + kans samen (5-11)
        zinnen = [onderbouwing(r, thuis, uit, None, t) for r, t in zip(ruw["benen"], ruw["teksten"])]
        return " ".join(z for z in zinnen if z) + (f" Geschatte kans (beide benen): {kans * 100:.0f}%." if kans else "")
    if ruw and ruw.get("bron") == "markt":
        return _onderbouwing_markt(ruw, kans)
    if not ruw or not ruw.get("bestTotal"):
        return ""
    c, n = ruw.get("bestCount"), ruw.get("bestTotal")
    oc, ot, hc, ht = ruw.get("oppCount") or 0, ruw.get("oppTotal") or 0, ruw.get("h2hCount") or 0, ruw.get("h2hTotal") or 0
    key, m, d, line = ruw.get("key"), ruw.get("market") or "", ruw.get("direction"), fl(ruw.get("line"))
    duels = {"home": "thuisduels", "away": "uitduels"}.get(ruw.get("loc"), "wedstrijden")
    vergelijk = "meer dan" if d == "over" else "minder dan"
    # spelers: markt zonder home_/away_/total_ (bv. 'shots'); naam uit de tiptekst ('B. Nii Armah - Meer dan 0.5 schot')
    if not m.startswith(("home_", "away_", "total_")) and m != "btts" and key != "btts":
        speler = tekst.split(" - ")[0].strip() if " - " in tekst else ruw.get("speler")
        if d != "over" or key not in STAT_NAAM or not speler:
            return ""
        enk = {"sh": "schot", "sot": "schot op doel", "goals": "doelpunt", "saves": "redding", "tackles": "tackle"}[key]
        aantal = f"minstens {line + 0.5:g} {enk if line == 0.5 else STAT_NAAM[key]}"
        zin = f"{speler} had in {c} van de laatste {n} {duels} als basisspeler {aantal}."
        return zin + (f" Geschatte kans: {kans * 100:.0f}%." if kans else "")
    team_fm = ruw.get("team") or ruw.get("name") or ""
    if m.startswith("home_") or m.startswith("away_"):
        team, tegen = (thuis, uit) if m.startswith("home_") else (uit, thuis)
    else:
        team, tegen = (uit, thuis) if zelfde_team(team_fm, uit) and not zelfde_team(team_fm, thuis) else (thuis, uit)
    if key == "btts" or m == "btts":
        wat = "scoorden beide ploegen" if d == "yes" else "bleef minstens één ploeg zonder doelpunt"
        zin = f"In {c} van de laatste {n} {duels} van {team} {wat}."
        if ot >= 3 and oc / ot >= 0.5:
            zin += f" Bij {tegen} was dat {oc} van de {ot} keer zo."
    elif m.startswith("total_"):
        if key not in TOTAAL_WERKW:
            return ""
        zin = f"In {c} van de laatste {n} {duels} van {team} {TOTAAL_WERKW[key].format(vergelijk, f'{line:g}')}."
        if ot >= 3 and oc / ot >= 0.5:
            zin += f" Bij {tegen} was dat {oc} van de {ot} keer zo."
    else:
        if key not in STAT_NAAM:
            return ""
        if key == "goals" and d == "over" and line == 0.5:
            zin = f"{team} scoorde in {c} van de laatste {n} {duels}."
        else:
            zin = f"{team} {'maakte' if key == 'goals' else 'had'} in {c} van de laatste {n} {duels} {vergelijk} {line:g} {STAT_NAAM[key]}."
        if ot >= 3 and oc / ot >= 0.5:   # wat de tegenstander toelaat (bij reddingen: wat hij afdwingt)
            zin += (f" {tegen} dwong in {oc} van de {ot} duels {vergelijk} {line:g} reddingen af." if key == "saves" else
                    f" {tegen} kreeg in {oc} van de {ot} duels meer dan {line:g} doelpunten tegen." if key == "goals" and d == "over" else
                    f" {tegen} gaf in {oc} van de {ot} duels meer dan {line:g} {STAT_NAAM[key]} weg." if d == "over" else
                    f" {tegen} hield tegenstanders in {oc} van de {ot} duels op minder dan {line:g} {STAT_NAAM[key]}.")
    if ht >= 3 and hc / ht >= 0.5:
        zin += f" Onderling: {hc} van de {ht}."
    return zin + (f" Geschatte kans: {kans * 100:.0f}%." if kans else "")


def speler_tip_tekst(t):
    key, d, line = t.get("key"), t.get("direction"), fl(t.get("line"))
    if d != "over":
        return None
    if key == "goals" and line == 0.5:
        return f"{t['shortName']} - Scoort"
    if key == "assists" and line == 0.5:
        return f"{t['shortName']} - Geeft een assist"
    if key == "gi" and line == 0.5:
        return f"{t['shortName']} - Scoort of geeft een assist"
    if key not in EENHEID:
        return None
    return f"{t['shortName']} - {lijn_tekst(d, line, key)}"


def past_bij(t, score, speler=False):
    """Sluit de tip aan op de voorspelde uitslag van de voorbeschouwing? (Jasper, 22-10-2026)
    Doelpunten- en BTTS-tips moeten met die uitslag uitkomen; schoten/tackles/reddingen zijn neutraal."""
    if not score:
        return True
    a, b = score
    key, d, m = t.get("key"), t.get("direction"), t.get("market") or ""
    if speler:
        if key in ("goals", "gi", "assists") and d == "over":
            eigen = a if (t.get("Fixture") or {}).get("h") else b
            return eigen > 0
        return True
    if key == "btts" or m == "btts":
        beide = a > 0 and b > 0
        return beide if d == "yes" else not beide
    if key != "goals":
        return True
    waarde = {"total_goals": a + b, "home_goals": a, "away_goals": b}.get(m)
    line = fl(t.get("line"))
    if waarde is None or line is None:
        return True
    return waarde > line if d == "over" else waarde < line


def extra_odds(fx, team_trends, speler_trends):
    """Odds van 888/ComeOn/Vbet/Circus (nl_extra.py) toevoegen aan dezelfde markt in de trends."""
    import nl_extra as nx
    try:
        aanbod = nx.haal([((fx.get("Home") or {}).get("name"), (fx.get("Away") or {}).get("name"),
                           ts(fx["timestamp"]))], log=lambda m: None).get(0) or []
    except Exception as e:
        print(f"  ! extra NL-bookmakers: {e}")
        return
    for t in team_trends:
        key, m, d = t.get("key"), t.get("market") or "", t.get("direction")
        if key == "btts" or m == "btts":
            spec = ("btts", "goals", 0, d, None)
        elif key in ("goals", "sh", "sot") and d in ("over", "under"):
            kant = "home" if m.startswith("home_") else ("away" if m.startswith("away_") else None)
            spec = ("team" if kant else "totaal", key, float(t.get("line") or 0), d, kant)
        else:
            continue
        soort, stat, line, richting, kant = spec
        for bk, odd in nx.beste(aanbod, soort, stat, line, richting, kant=kant).items():
            if fv.al_bij_fm(t.get("odds"), bk, d):
                continue
            t.setdefault("odds", []).append({"bk": bk, d: odd})
    for t in speler_trends:
        if t.get("key") not in ("sh", "sot", "saves", "tackles", "goals", "assists", "gi"):
            continue
        d = t.get("direction")
        for bk, odd in nx.beste(aanbod, "speler", t["key"], float(t.get("line") or 0), d,
                                speler=t.get("shortName")).items():
            if fv.al_bij_fm(t.get("odds"), bk, d):
                continue
            t.setdefault("odds", []).append({"bk": bk, d: odd})
        if t.get("key") == "saves":   # Kambi: keeperreddingen per team
            kant = "home" if _logo_id(t.get("Team")) == _logo_id(fx.get("Home")) else "away"
            al = {o.get("bk") for o in t.get("odds") or []}
            for bk, odd in nx.beste(aanbod, "keeper", "saves", float(t.get("line") or 0), d, kant=kant).items():
                if bk not in al:
                    t.setdefault("odds", []).append({"bk": bk, d: odd})


# Les 24-10 (Boluspor scoort @1.45: 11/11 maar tegenstander 3/10 → 0 goals; Vitesse–Emmen O2.5: 8/10 maar geen
# value → 0-2): bij doelpuntenmarkten moet de tegenstander het ook toelaten. Eis: tegenstander-hits ≥50% en,
# als er ≥3 H2H zijn, H2H ≥50%.
DOEL_OPP_PCT, DOEL_H2H_PCT = 0.50, 0.50


def doelpunten_ok(t):
    """Team-scoort/over-under/BTTS alleen als de tegenstander-trend en de H2H meedoen."""
    if t.get("key") not in ("goals", "btts") and t.get("market") != "btts":
        return True
    if (t.get("oppTotal") or 0) >= 4 and (t.get("oppCount") or 0) / t["oppTotal"] < DOEL_OPP_PCT:
        return False
    if (t.get("h2hTotal") or 0) >= 3 and (t.get("h2hCount") or 0) / t["h2hTotal"] < DOEL_H2H_PCT:
        return False
    return True


# Zelfde regel als fm_team.op_doel_ok (25-10): schoten op doel van een uitploeg alleen bij model ≥75% én
# tegenstander ≥80%; anders kiest de agent de schoten-markt van dat team (eigen kandidaat).
OP_DOEL_UIT_P, OP_DOEL_UIT_OPP = 0.75, 0.80


def op_doel_ok(t, model):
    if t.get("key") != "sot" or not (t.get("market") or "").startswith("away_"):
        return True
    opp = (t.get("oppCount") or 0) / t["oppTotal"] if t.get("oppTotal") else 0.0
    return (model or 0) >= OP_DOEL_UIT_P and opp >= OP_DOEL_UIT_OPP


# Zelfde lessen als fm_value.variant_past/vorm_ok (26-10, America Mineiro): alleen de thuis/uit-variant die bij de
# wedstrijd past, en minstens 3 van de laatste 5 duels in de trend raak.
def _logo_id(team):
    m = re.search(r"/teams/(\d+)\.webp", (team or {}).get("logo") or "")
    return m.group(1) if m else None


def variant_past(t, fx):
    if t.get("party") == "against":       # trend van de tegenstander (die weggeeft): telt al als tegenstander-hits
        return False
    loc = t.get("loc")
    if loc in (None, "all"):
        return True
    tid = _logo_id(t.get("Team"))
    kant = ("home" if tid and tid == _logo_id(fx.get("Home")) else
            "away" if tid and tid == _logo_id(fx.get("Away")) else None)
    return kant is None or loc == kant


def vorm_ok(t, n=5, min_raak=3):
    laatste = [h.get("met") for h in (t.get("history") or [])[:n]]
    return len(laatste) < n or sum(bool(x) for x in laatste) >= min_raak


def _ruw(t, model):
    """Onderbouwing per tip voor de voorbeschouwing-layout (state/fm_uitleg.json, 2-11-2026)."""
    r = {k: t.get(k) for k in ("bestCount", "bestTotal", "oppCount", "oppTotal", "h2hCount", "h2hTotal", "percentage",
                               "direction", "line", "key", "market", "variant", "name", "speler", "loc")}
    r["model"] = model
    r["team"] = (t.get("Team") or {}).get("name") if isinstance(t.get("Team"), dict) else t.get("Team")
    return r


def kandidaten(fm, fx, v, alle_markten=False):
    apid = fx["apid"]
    ai = {**{k: v_ for k, v_ in fx.items() if k.startswith("prob_")}, **fm.ai(apid)}
    uit = []
    team_trends = fm.team_trends(apid)
    speler_trends = fm.speler_trends(apid, fx.get("leagueApid") in SUPER_SUB_LEAGUES)
    extra_odds(fx, team_trends, speler_trends)
    for t in team_trends:
        tekst = team_tip_tekst(t, fx, v)
        kant = t.get("direction")
        odds = odds_per_groep(t.get("odds"), kant)
        if not tekst or not odds or (t.get("percentage") or 0) < MIN_HIT or (t.get("bestTotal") or 0) < MIN_VAN:
            continue
        if not alle_markten and t.get("key") not in TEAM_KEYS and t.get("market") != "btts":
            continue
        if not past_bij(t, v.get("score")) or not doelpunten_ok(t) or not variant_past(t, fx) or not vorm_ok(t):
            continue
        opp = (t["oppCount"] / t["oppTotal"]) if (t.get("oppTotal") or 0) >= 5 else None
        h2h = (t["h2hCount"] / t["h2hTotal"]) if (t.get("h2hTotal") or 0) >= 3 else None
        model = (t.get("model") or {}).get("p") or ai_kans(ai, fx, t)
        if not op_doel_ok(t, model):
            continue
        tid = _logo_id(t.get("Team"))
        kant_team = ("home" if tid and tid == _logo_id(fx.get("Home")) else
                     "away" if tid and tid == _logo_id(fx.get("Away")) else None) if (t.get("market") or "")[:5] in ("home_", "away_") else None
        if not fv.beker_ok(fx, kant_team, t.get("key"), t.get("direction"), model,
                           (model or 0) * max(odds.values()) - 1)[0]:
            continue   # strengere bekerregel (27-10)
        if not fv.under_vorm_ok(fx, kant_team, t.get("key"), t.get("direction"))[0]:
            continue   # vormregel unders (29-10, Al Khaleej)
        kans = schat(t["percentage"], t.get("bestTotal") or 0, opp, h2h, model)
        uit.append({"tekst": tekst, "odds": odds, "kans": kans, "soort": "team",
                    "markt": (t.get("market"), t.get("key")), "model": model,
                    "pct": t.get("percentage") or 0, "oppc": t.get("oppCount") or 0, "h2hc": t.get("h2hCount") or 0,
                    "h2ht": t.get("h2hTotal") or 0, "ruw": _ruw(t, model),
                    "uitleg": f"{t.get('bestCount')}/{t.get('bestTotal')}"
                              + (f", tegenstander {t['oppCount']}/{t['oppTotal']}" if opp is not None else "")
                              + (f", H2H {t['h2hCount']}/{t['h2hTotal']}" if h2h is not None else "")
                              + (f", model {model*100:.0f}%" if model is not None else "")})
    for t in speler_trends:
        tekst = speler_tip_tekst(t)
        odds = odds_per_groep(t.get("odds"), t.get("direction"))
        model = (t.get("model") or {}).get("p")
        if (not tekst or not odds or (t.get("percentage") or 0) < MIN_HIT or model is None
                or (t.get("bestTotal") or 0) < MIN_VAN):
            continue   # spelers alleen mét modelkans (anders te dun)
        if not past_bij(t, v.get("score"), speler=True) or not variant_past(t, fx) or not vorm_ok(t):
            continue
        if isinstance(t.get("rf"), str) and t["rf"] and t["rf"].count("S") < 3:
            continue   # ≥3× gestart in de laatste 5 (Jasper 27-10; eerder: niet 0×)
        if (t.get("bestCount") or 0) / (t.get("bestTotal") or 1) < 0.80:
            continue   # spelers: ≥80% raak (Jasper 27-10); ≥5 duels via MIN_VAN
        tid = _logo_id(t.get("Team"))
        kant_sp = ("home" if tid and tid == _logo_id(fx.get("Home")) else
                   "away" if tid and tid == _logo_id(fx.get("Away")) else None)
        if not fv.beker_ok(fx, kant_sp, t.get("key"), t.get("direction"), model,
                           model * max(odds.values()) - 1, speler=True, lineup=t.get("lineup"))[0]:
            continue   # strengere bekerregel (27-10)
        kans = schat(t["percentage"], t.get("bestTotal") or 0, model=model)
        uit.append({"tekst": tekst, "odds": odds, "kans": kans, "soort": "speler",
                    "markt": (t.get("apid"), t.get("key")), "model": model, "pct": t.get("percentage") or 0,
                    "ruw": {**_ruw(t, model), "speler": t.get("shortName") or t.get("speler")},
                    "uitleg": f"{t.get('bestCount')}/{t.get('bestTotal')}, model {model*100:.0f}%"})
    # dubbelen (zelfde tekst uit 'alle'/'thuis'/'uit'-varianten): beste schatting houden
    beste = {}
    for k in uit:
        if k["tekst"] not in beste or k["kans"] > beste[k["tekst"]]["kans"]:
            beste[k["tekst"]] = k
    return list(beste.values())


def is_parel(k, odd):
    """Echte parel: het model zelf ≥60% met ≥ +8% value, trend ≥75%; bij teams ≥2 tegenstander-hits en
    H2H óf afwezig óf ≥60% raak (Jasper, 23-10)."""
    if k.get("model") is None or odd < MIN_ODD:
        return False
    if k["model"] < PAREL_MODEL or k["model"] * odd - 1 < PAREL_VALUE or k.get("pct", 0) < PAREL_HIT:
        return False
    if k["soort"] == "speler":
        return True
    h2h_ok = not k.get("h2ht") or k.get("h2hc", 0) / k["h2ht"] >= PAREL_H2H_PCT
    return k.get("oppc", 0) >= PAREL_OPP and h2h_ok



# ---------------------------------------------------------------- 1X2, dubbele kans, BTTS, O2.5 (Jasper 4-11)
# "Kijk ook naar 1x2, dubbele kans, btts en over 2.5 doelpunten voor tips, niet alleen team trends en player picks."
# Kans = gemiddelde van het FootyMetrics-model en de eerlijke marktkans (consensus van ±16 NL-feeds, marge eruit;
# tips-agent/tp_odds). Odds: hoogste NL-odd uit de tubeemate-feeds + de Kambi-merken (nl_extra, ook dubbele kans).
# Vormcheck op de eigen thuis-/uitreeks (laatste 5) i.p.v. alleen het model. Daarna gelden dezelfde eisen als voor
# alle wedtips (odd 1.40-1.70, kans ≥72%, value ≥8%, max. 2, geen gekoppelde tips).
TP = None
TUBE_GROEP = {"circus": "circus", "unibet": "unibet", "onecasino": "onecasino", "bet365": "bet365", "leovegas": "leovegas",
              "betmgm": "betmgm", "888sports": "888", "comeon": "comeon", "bingoal": "bingoal", "711sports": "711",
              "toto": "toto", "jacks": "jacks", "vbet": "vbet", "starcasino": "starcasino", "goldrun": "oranjepalace"}


def tp_laden():
    """tips-agent/tp_odds: alle NL-feeds 1x2/over_under_2.5/btts (1x per run)."""
    global TP
    if TP is None:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tips-agent"))
        import tp_odds
        try:
            tp_odds.load_all()
            TP = tp_odds
        except Exception as e:
            print(f"  ! odds-feed: {e}")
            TP = False
    return TP or None


def _tube_odds(tp, thuis, uit, markt, kies):
    uit_ = {}
    for bm, events in tp._CACHE.items():
        g = TUBE_GROEP.get(bm)
        if not g:
            continue
        for ev in events:
            if tp.team_match(ev.get("home", ""), thuis) and tp.team_match(ev.get("away", ""), uit):
                o = tp._all_outcomes(ev, markt, thuis, uit).get(kies)
                if o:
                    uit_[g] = max(o, uit_.get(g, 0))
                break
    return uit_


def _vorm(data, tid, thuis):
    """Laatste 5 duels van team tid op deze locatie: [(voor, tegen), ...] (nieuwste eerst)."""
    kop = "Home" if thuis else "Away"
    rij = []
    for x in sorted((x for x in (data.get("home") or []) + (data.get("away") or [])
                     if isinstance(x, dict) and x.get("homeGoals") is not None), key=lambda x: x.get("timestamp") or "", reverse=True):
        if _logo_id(x.get(kop)) != tid or any(x.get("slug") == s for s, *_ in rij):
            continue
        hg, ag = x["homeGoals"], x["awayGoals"]
        rij.append((x.get("slug"), hg if thuis else ag, ag if thuis else hg))
        if len(rij) == 5:
            break
    return [(a, b) for _, a, b in rij]


def uitslag_kandidaten(fm, fx, v, ai):
    tp = tp_laden()
    import nl_extra as nx
    try:
        aanbod = nx.haal([((fx.get("Home") or {}).get("name"), (fx.get("Away") or {}).get("name"), ts(fx["timestamp"]))],
                         log=lambda m: None).get(0) or []
    except Exception:
        aanbod = []
    fair = tp.market_fair(v["thuis"], v["uit"])[0] if tp else {}
    if isinstance(fair, tuple):
        fair = fair[0]
    hid, aid = _logo_id(fx.get("Home")), _logo_id(fx.get("Away"))
    data = fm.get("/api/front/fixtures/h2h", {"home": hid, "away": aid}) or {}
    vt, vu = _vorm(data, hid, True), _vorm(data, aid, False)
    def tel(rij, f):
        return sum(1 for a, b in rij if f(a, b)), len(rij)
    th, ui = v["thuis"], v["uit"]
    defs = [  # code, tekst, model-key, fair, (kambi soort, richting), tube (markt, kies), vormcheck
        ("1", f"{th} wint", "prob_1", fair.get("home"), ("1x2", "1"), ("1x2", "home"), tel(vt, lambda a, b: a > b), 3),
        ("2", f"{ui} wint", "prob_2", fair.get("away"), ("1x2", "2"), ("1x2", "away"), tel(vu, lambda a, b: a > b), 3),
        ("1X", f"{th} of gelijkspel", "prob_1x", (fair.get("home") or 0) + (fair.get("draw") or 0) if fair.get("home") else None,
         ("dc", "1X"), None, tel(vt, lambda a, b: a >= b), 4),
        ("X2", f"{ui} of gelijkspel", "prob_x2", (fair.get("away") or 0) + (fair.get("draw") or 0) if fair.get("away") else None,
         ("dc", "X2"), None, tel(vu, lambda a, b: a >= b), 4),
        ("btts", "Beide teams scoren", "prob_btts", fair.get("btts_yes"), ("btts", "yes"), ("btts", "btts_yes"),
         tel(vt + vu, lambda a, b: a > 0 and b > 0), 6),
        ("o25", "Meer dan 2.5 doelpunten", "prob_over25", fair.get("over25"), ("totaal", "over"), ("over_under_2.5", "over25"),
         tel(vt + vu, lambda a, b: a + b > 2), 6),
        # over 1.5 (Jasper 5-11): los meestal < 1.40, vooral als been van een combi; vorm ≥8/10 met 2+ doelpunten
        ("o15", "Meer dan 1.5 doelpunten", "prob_over15", None, ("totaal", "over"), ("over_under_1.5", "over15"),
         tel(vt + vu, lambda a, b: a + b > 1), 8),
    ]
    uit = []
    for code, tekst, mkey, mfair, (ksoort, krichting), tube, (raak, van), min_raak in defs:
        model = ai.get(mkey)
        model = model / 100 if model and model > 1 else model
        if not model and not mfair:
            continue
        kans = statistics.mean([x for x in (model, mfair) if x])
        if van < 4 or raak < min_raak * van / (5 if code in ("1", "2", "1X", "X2") else 10):
            continue                                   # vorm past er niet bij
        sc = v.get("score")                            # 12-11: markttip moet ook kloppen met de voorspelde uitslag
        if sc and not {"1": sc[0] > sc[1], "2": sc[1] > sc[0], "1X": sc[0] >= sc[1], "X2": sc[1] >= sc[0],
                       "btts": sc[0] > 0 and sc[1] > 0, "o25": sum(sc) > 2, "o15": sum(sc) > 1}.get(code, True):
            continue                                   # (VVV/Almere: O2.5 bij voorspelling 2-0)
        odds = {}
        stat = "goals" if code in ("btts", "o25", "o15") else "uitslag"
        for bk, o in nx.beste(aanbod, ksoort, stat, {"o25": 2.5, "o15": 1.5}.get(code, 0), krichting).items():
            if bk in GROEPEN:
                odds[bk] = o
        if tube and tp:
            for g, o in _tube_odds(tp, v["thuis"], v["uit"], *tube).items():
                odds[g] = max(o, odds.get(g, 0))
        if not odds:
            continue
        markt = {"btts": ("btts", "btts"), "o25": ("total_goals", "goals"), "o15": ("total_goals_15", "goals")}.get(code, (code, "uitslag"))
        richting = {"btts": "yes", "o25": "over", "o15": "over"}.get(code)
        ruw = {"bron": "markt", "code": code, "key": markt[1], "market": markt[0], "direction": richting,
               "line": {"o25": "2.5", "o15": "1.5"}.get(code), "model": model, "markt": mfair,
               "vorm_thuis": vt, "vorm_uit": vu, "thuis": th, "uit": ui}
        uit.append({"tekst": tekst, "odds": odds, "kans": kans, "soort": "team", "markt": markt, "model": model,
                    "pct": 0, "oppc": 0, "h2hc": 0, "h2ht": 0, "ruw": ruw,
                    "uitleg": ", ".join(x for x in (f"model {model*100:.0f}%" if model else "",
                                                    f"markt {mfair*100:.0f}%" if mfair else "", f"vorm {raak}/{van}") if x)})
    return uit

def kies(kands, slug, parels=False):
    """Bookmaker + max. 4 tips (beste eerst). parels=True: alleen echte parels, zonder terugval."""
    def value(k, g):
        if parels:
            return k["model"] * k["odds"][g] - 1        # bij parels telt de value volgens het model zelf
        return k["kans"] * k["odds"][g] - 1

    goed = [k for k in kands if k["kans"] >= MIN_KANS] if not parels else kands
    beste_g, beste_tips, beste_score = None, [], -9
    for g in GROEPEN:
        if parels:
            tips = [k for k in goed if is_parel(k, k["odds"].get(g, 0))]
        else:
            tips = [k for k in goed if k["odds"].get(g, 0) >= MIN_ODD and value(k, g) >= MIN_VALUE]
        tips.sort(key=lambda k: -value(k, g))
        gekozen, markten, spelers = [], set(), 0
        for k in tips:
            if k["markt"] in markten or (k["soort"] == "speler" and spelers >= MAX_SPELERS):
                continue
            gekozen.append(k)
            markten.add(k["markt"])
            spelers += k["soort"] == "speler"
            if len(gekozen) == MAX_TIPS:
                break
        score = sum(value(k, g) + 0.1 for k in gekozen) + 0.05 * len(gekozen)
        if score > beste_score:
            beste_g, beste_tips, beste_score = g, gekozen, score
    if not beste_tips and not parels:                   # terugval: 1 tip, de beste die er is
        for g in GROEPEN:
            for k in kands:
                o = k["odds"].get(g, 0)
                if k["kans"] >= FALLBACK_KANS and o >= FALLBACK_ODD and value(k, g) >= FALLBACK_VALUE:
                    sc = value(k, g) + k["kans"]               # kans telt mee: liever zeker dan net iets meer waarde
                    if sc > beste_score:
                        beste_g, beste_tips, beste_score = g, [k], sc
    if not beste_tips:
        return None, []
    item = GROEPEN[beste_g]["item"] or KAMBI_PARTNERS[zlib.crc32(slug.encode()) % len(KAMBI_PARTNERS)]
    return (beste_g, item), [{**k, "odd": k["odds"][beste_g], "value": value(k, beste_g)} for k in beste_tips]


def kies_per_tip(kands, slug, parels=False):
    """Max. 3 tips (MAX_TIPS), beste eerst; elke tip met de hoogste NL-odd bij zijn eigen bookmaker (Jasper, 23-10).
    Kambi-odds → vaste Kambi-partner per artikel (crc32 slug), nooit BetCity."""
    partner = KAMBI_PARTNERS[zlib.crc32(slug.encode()) % len(KAMBI_PARTNERS)]

    def value(k, odd):
        return (k["model"] if parels else k["kans"]) * odd - 1

    pool = []
    for k in kands:
        if not k["odds"]:
            continue
        g, odd = beste_groep(k["odds"], slug + k["tekst"])
        ok = is_parel(k, odd) if parels else (k["kans"] >= MIN_KANS and MIN_ODD <= odd <= MAX_ODD and value(k, odd) >= MIN_VALUE)
        if ok:
            pool.append({**k, "groep": g, "odd": odd, "value": value(k, odd)})
    pool.sort(key=lambda k: -k["value"] if parels else -(k["kans"] + k["value"]))
    gekozen, markten, spelers, soorten, lijnen = [], set(), 0, set(), set()
    for k in pool:
        if k["markt"] in markten or (k["soort"] == "speler" and spelers >= MAX_SPELERS):
            continue
        # teams: max. 1 tip per statistiek + richting (3-11): 'Celta minder dan 15.5 schoten' en 'minder dan 30.5 schoten'
        # in de wedstrijd gaan samen goed of samen fout
        ruw = k.get("ruw") or {}
        soort = (k["markt"][1], ruw.get("direction")) if k["soort"] == "team" else None
        if soort and soort in soorten:
            continue
        # en geen 'minder dan 8.5' naast 'meer dan 8.5' op dezelfde statistiek (Atalanta–Kairat 3-11: oogt tegenstrijdig)
        lijn = (k["markt"][1], str(ruw.get("line"))) if k["soort"] == "team" else None
        if lijn and lijn in lijnen:
            continue
        # schoten, op doel en doelpunten van hetzelfde team (of de wedstrijd) in dezelfde richting hangen samen:
        # 'Getafe meer dan 8.5 schoten' + 'Getafe meer dan 2.5 op doel' gaan samen fout (3-11, max. 2 sterke tips)
        aanval = ((k["markt"][0] or "").split("_")[0], ruw.get("direction")) \
            if k["soort"] == "team" and k["markt"][1] in ("sh", "sot", "goals") else None
        # max. 3 tips (4-11): 'beide teams scoren' hangt samen met meer doelpunten/schoten in de wedstrijd (BTTS + O2.5
        # gaan samen goed of fout). 'X wint' + 'X of gelijkspel' blokkeert de regel 'max. 1 per statistiek' al ('uitslag').
        if k["soort"] == "team" and k["markt"][1] == "btts":
            aanval = ("total", "over")
        # reddingen van keeper X = schoten op doel van de tegenstander (12-11: 'Wales meer dan 6.5 schoten' +
        # 'Noorwegen meer dan 1.5 reddingen' gaan samen goed of fout)
        if k["soort"] == "team" and k["markt"][1] == "saves":
            zijde = (k["markt"][0] or "").split("_")[0]
            aanval = ({"home": "away", "away": "home"}.get(zijde, zijde), ruw.get("direction"))
        # een teamstat zit ook in het wedstrijdtotaal: 'Celta minder dan 5.5 op doel' + 'minder dan 30.5 schoten' samen ook niet
        if aanval and (aanval in soorten or (aanval[0] == "total" and any(
                isinstance(x[0], str) and x[0] in ("home", "away") and x[1] == aanval[1] for x in soorten))
                or (aanval[0] in ("home", "away") and ("total", aanval[1]) in soorten)):
            continue
        gekozen.append(k)
        markten.add(k["markt"])
        soort and soorten.add(soort)
        aanval and soorten.add(aanval)
        lijn and lijnen.add(lijn)
        spelers += k["soort"] == "speler"
        if len(gekozen) == MAX_TIPS:
            break
    if not gekozen and not parels:                       # terugval: 1 tip, de beste die er is
        beste = None
        for k in kands:
            if not k["odds"]:
                continue
            g, odd = beste_groep(k["odds"], slug + k["tekst"])
            if k["kans"] >= FALLBACK_KANS and FALLBACK_ODD <= odd <= MAX_ODD and value(k, odd) >= FALLBACK_VALUE:
                sc = value(k, odd) + k["kans"]
                if not beste or sc > beste[0]:
                    beste = (sc, {**k, "groep": g, "odd": odd, "value": value(k, odd)})
        gekozen = [beste[1]] if beste else []
    for k in gekozen:
        k["bk_naam"], k["bk_id"] = partner if k["groep"] == "kambi" else GROEPEN[k["groep"]]["item"]
        k["bk_optie"] = GROEP_NAAM.get(k["groep"], k["bk_naam"])
    return gekozen


LIVE_BIJGEWERKT = []
RUIM_ODD, RUIM_KANS = (1.45, 1.75), 0.55
# Jasper 10-11: "vul ook de lege, minimale odd van 1.45, vul altijd iets in ergens, dan maar met minder kans."
# Trapsgewijs: eerst 1.45-1.75 met kans ≥55%, dan 1.45-1.75 zonder kansgrens, dan 1.45-2.20. Nooit onder 1.45.
RUIM_TRAPPEN = ((1.45, 1.75, 0.55), (1.45, 1.75, 0.0), (1.45, 2.20, 0.0))


def ruime_tip(kands, slug):
    """--aanvullen (Jasper 4-11: 'voeg de tips toe die nog zonder tip zitten'): de tip met de hoogste kans uit álle
    kandidaten (trends, spelers, 1X2/DC/BTTS/O2.5), odd ≥1.45 (10-11), trapsgewijs ruimer (RUIM_TRAPPEN). Geen value-eis."""
    partner = KAMBI_PARTNERS[zlib.crc32(slug.encode()) % len(KAMBI_PARTNERS)]
    pool = []
    for lo, hi, mk in RUIM_TRAPPEN:
        for k in kands:
            if not k["odds"]:
                continue
            g, odd = beste_groep(k["odds"], slug + k["tekst"])
            if lo <= odd <= hi and k["kans"] >= mk:
                pool.append({**k, "groep": g, "odd": odd, "value": k["kans"] * odd - 1})
        if pool:
            break
    if not pool:
        return []
    k = max(pool, key=lambda k: (round(k["kans"], 2), k["value"]))
    k["bk_naam"], k["bk_id"] = partner if k["groep"] == "kambi" else GROEPEN[k["groep"]]["item"]
    k["bk_optie"] = GROEP_NAAM.get(k["groep"], k["bk_naam"])
    k["uitleg"] += " · aangevuld"
    return [k]


# Markttip (Jasper 4-11, 'Markttip van ±60%'): krijgt een voorbeschouwing géén tip uit de normale eisen, dan 1 tip uit
# 1X2 / dubbele kans / BTTS / O2.5 met de hoogste kans, odd 1.40-1.70, kans ≥58% en vorm in orde (uitslag_kandidaten).
# Bewust zonder value-eis: deze markten zijn scherp (beste NL-odd ligt rond/onder de eerlijke odd).
MARKTTIP_KANS = 0.58


def markttip(kands, slug):
    partner = KAMBI_PARTNERS[zlib.crc32(slug.encode()) % len(KAMBI_PARTNERS)]
    pool = []
    for k in kands:
        if (k.get("ruw") or {}).get("bron") != "markt" or not k["odds"]:
            continue
        g, odd = beste_groep(k["odds"], slug + k["tekst"])
        if MIN_ODD <= odd <= MAX_ODD and k["kans"] >= MARKTTIP_KANS:
            pool.append({**k, "groep": g, "odd": odd, "value": k["kans"] * odd - 1})
    if not pool:
        return []
    k = max(pool, key=lambda k: (k["kans"], k["value"]))
    k["bk_naam"], k["bk_id"] = partner if k["groep"] == "kambi" else GROEPEN[k["groep"]]["item"]
    k["bk_optie"] = GROEP_NAAM.get(k["groep"], k["bk_naam"])
    k["uitleg"] += " · markttip"
    return [k]


# Combi / bet builder (Jasper 5-11: "Je mag ook betbuilder toevoegen bij de wedtips, of bijvoorbeeld een 1.4 combineren
# met dubbele kans of 1x2 of over 1.5"). Twee sterke, niet-gekoppelde benen bij één bookmaker met bet builder (Bet365 of
# een Kambi-merk). Builder-odd = product × COMBI_CORR (schatting zoals betbuilder.py; de app kort iets), kans = product
# van de beenkansen. Samen dezelfde eisen als een losse tip: odd 1.40-1.70, kans ≥72%, value ≥5% (terugval-niveau).
COMBI_GROEPEN = ("bet365",) + KAMBI_GROEPEN + ("kambi",)
COMBI_BEEN_KANS, COMBI_BEEN_ODD, COMBI_BEEN_VALUE, COMBI_CORR, COMBI_VALUE = 0.80, (1.05, 1.45), -0.04, 0.95, 0.05
# Terugval-combi (i.p.v. de markttip, alleen als er geen sterke tip is): op 7-11 haalde geen enkele combi 72% + 5% value;
# de beste lagen op 60-68% (markttip-niveau). Dan de combi alleen als hij een hogere kans heeft dan de markttip.
COMBI_LOS = dict(been_kans=0.75, kans=0.62, value=-0.08, been_value=-0.10)


def _tags(k):
    ruw, t = k.get("ruw") or {}, {("m", k["markt"])}
    if k["soort"] == "speler":
        t.add(("p", k["markt"][0]))
        return t
    t.add(("s", k["markt"][1], ruw.get("direction")))
    t.add(("l", k["markt"][1], str(ruw.get("line"))))
    if k["markt"][1] in ("sh", "sot", "goals"):
        t.add(("a", (k["markt"][0] or "").split("_")[0], ruw.get("direction")))
    if k["markt"][1] == "btts":
        t.add(("a", "total", "over"))
    if k["markt"][1] == "saves":                      # reddingen = aanval van de tegenstander (12-11)
        zijde = (k["markt"][0] or "").split("_")[0]
        t.add(("a", {"home": "away", "away": "home"}.get(zijde, zijde), ruw.get("direction")))
    return t


def _botst(a, b):
    """True als twee benen/tips samenhangen of elkaar tegenspreken (zelfde regels als kies_per_tip)."""
    ta, tb = _tags(a), _tags(b)
    if ta & tb:
        return True
    aa, ab = {x[1:] for x in ta if x[0] == "a"}, {x[1:] for x in tb if x[0] == "a"}
    if any(d1 == d2 and "total" in (s1, s2) for s1, d1 in aa for s2, d2 in ab):
        return True                                   # teamstat zit ook in het wedstrijdtotaal
    if any(d1 != d2 and "total" in (s1, s2) and s1 != s2 for s1, d1 in aa for s2, d2 in ab):
        return True                                   # 'meer dan 7.5 op doel' + 'Antwerp minder dan 2.5 doelpunten' werkt tegen elkaar in (5-11)
    for x, y in ((a, b), (b, a)):                     # 'A wint' + 'B meer dan … schoten/doelpunten' spreekt elkaar tegen
        if x["markt"][1] == "uitslag":
            tegen = "away" if x["markt"][0] in ("1", "1X") else "home"
            if y["soort"] == "team" and (y["markt"][0] or "").startswith(tegen + "_") \
                    and (y.get("ruw") or {}).get("direction") == "over":
                return True
    return False


def combi_tip(kands, slug, gekozen=(), los=False):
    partner = KAMBI_PARTNERS[zlib.crc32(slug.encode()) % len(KAMBI_PARTNERS)]
    been_kans, min_kans, min_value, been_value = ((COMBI_LOS["been_kans"], COMBI_LOS["kans"], COMBI_LOS["value"], COMBI_LOS["been_value"])
                                                  if los else (COMBI_BEEN_KANS, MIN_KANS, COMBI_VALUE, COMBI_BEEN_VALUE))
    benen = [k for k in kands if k["kans"] >= been_kans and k.get("soort") in ("team", "speler")
             and not any(_botst(k, c) for c in gekozen)]
    beste = None
    for i, a in enumerate(benen):
        for b in benen[i + 1:]:
            if (a["soort"] == "speler" and b["soort"] == "speler") or _botst(a, b):
                continue
            kans = a["kans"] * b["kans"]
            if kans < min_kans:
                continue
            for g in COMBI_GROEPEN:
                oa, ob = a["odds"].get(g), b["odds"].get(g)
                if not oa or not ob or not all(COMBI_BEEN_ODD[0] <= o <= COMBI_BEEN_ODD[1] for o in (oa, ob)):
                    continue
                if a["kans"] * oa - 1 < been_value or b["kans"] * ob - 1 < been_value:
                    continue
                odd = round(oa * ob * COMBI_CORR, 2)
                value = kans * odd - 1
                if not (MIN_ODD <= odd <= MAX_ODD) or value < min_value:
                    continue
                sc = kans + value + (0.01 if g == "bet365" else 0)
                if not beste or sc > beste[0]:
                    beste = (sc, a, b, g, odd, kans, value, oa, ob)
    if not beste:
        return None
    _, a, b, g, odd, kans, value, oa, ob = beste
    # uitslag-/marktbeen eerst ('Dortmund wint + J. Bellingham - Meer dan 0.5 schot')
    if b["soort"] == "team" and a["soort"] == "speler":
        a, b, oa, ob = b, a, ob, oa
    k = {"tekst": f"Bet builder: {a['tekst']} + {b['tekst']}", "odds": {g: odd}, "kans": kans, "soort": "combi",
         "markt": ("combi", a["markt"], b["markt"]), "model": None, "pct": 0, "oppc": 0, "h2hc": 0, "h2ht": 0,
         "ruw": {"bron": "combi", "benen": [a.get("ruw"), b.get("ruw")], "teksten": [a["tekst"], b["tekst"]],
                 "kansen": [a["kans"], b["kans"]], "odds": [oa, ob]},
         "uitleg": f"bet builder: {a['tekst']} @{oa:.2f} ({a['kans']*100:.0f}%; {a['uitleg']}) + {b['tekst']} @{ob:.2f} "
                   f"({b['kans']*100:.0f}%; {b['uitleg']}); odd ≈ {oa:.2f}×{ob:.2f}×{COMBI_CORR}",
         "groep": g, "odd": odd, "value": value}
    if los:
        k["uitleg"] += " · combi-terugval"
    k["bk_naam"], k["bk_id"] = partner if g == "kambi" else GROEPEN[g]["item"]
    k["bk_optie"] = GROEP_NAAM.get(g, k["bk_naam"])
    return k


# ---------------------------------------------------------------- etalage (Jasper 25-11)
# Wedtip 1 = 'Beste wedtip' in de meta description, het kort-antwoordblok en de FAQ, dus wat de zoeker in Google ziet.
# Iemand die 'inter stuttgart wedtips' googelt wil weten wie er wint; 'Inter minder dan 8.5 schoten op doel' kent hij
# niet en daar klikt hij niet op. Daarom is tip 1 altijd een begrijpelijke markt: 1X2, dubbele kans, beide teams scoren
# of doelpunten (wedstrijd of team, over/under). Schoten-, spelers-, reddingen- en bet-builder-tips schuiven naar 2/3.
ETALAGE_TRAPPEN = ((None, None, 0.58), (None, 1.90, 0.55))   # (min, max, kans); None = MIN_ODD / MAX_ODD van dat moment
ETALAGE_RE = re.compile(r"(?i)^(?!bet builder)(.* wint$|.* of gelijkspel$|beide teams scoren|.* - scoort$|.*\b(meer|minder) dan [\d.]+ doelpunten?$)")


def is_etalage(k):
    if isinstance(k, str):
        return bool(ETALAGE_RE.match(k.strip()))
    return k.get("soort") == "team" and (k.get("markt") or (None, None))[1] in ("uitslag", "btts", "goals")


def etalage_kandidaat(kands, slug, tips):
    """Beste begrijpelijke tip die niet botst met de al gekozen tips (kans eerst). None als er geen is."""
    partner = KAMBI_PARTNERS[zlib.crc32(slug.encode()) % len(KAMBI_PARTNERS)]
    al = {t["tekst"] for t in tips}
    for lo, hi, mk in ETALAGE_TRAPPEN:
        lo, hi = lo or MIN_ODD, hi or MAX_ODD
        pool = []
        for k in kands:
            if not k.get("odds") or not is_etalage(k) or k["tekst"] in al:
                continue
            g, odd = beste_groep(k["odds"], slug + k["tekst"])
            if lo <= odd <= hi and k["kans"] >= mk and not any(_botst(k, t) for t in tips if t.get("markt")):
                pool.append({**k, "groep": g, "odd": odd, "value": k["kans"] * odd - 1})
        if pool:
            k = max(pool, key=lambda k: (round(k["kans"], 2), k["value"]))
            k["bk_naam"], k["bk_id"] = partner if k["groep"] == "kambi" else GROEPEN[k["groep"]]["item"]
            k["bk_optie"] = GROEP_NAAM.get(k["groep"], k["bk_naam"])
            k["uitleg"] += " · etalage"
            return k
    return None


# Statistiek-terugval (Jasper 25-11: "Als er geen tip uit FM kan komen, baseer het dan op de statistieken"): geen
# begrijpelijke FM-kandidaat ≥ MIN_ODD → API-Football. Prijs = Bet365, eerlijke kans = Pinnacle zonder marge, plus de
# thuisreeks (thuisploeg thuis) en uitreeks (uitploeg uit) van de laatste 8. Score = (marktkans + vorm) / 2; eisen:
# odd MIN_ODD–2.10, past bij de voorspelling, vorm ≥50%, marktkans ≥45%. Geen 'niet beide teams scoren' (13-11).
STAT_MAX_ODD, STAT_MIN_VORM, STAT_MIN_KANS = 2.10, 0.50, 0.45
# (27-11) Niets begrijpelijks vanaf MIN_ODD (1.55)? Dan voor tip 1 nog een tweede ronde vanaf 1.40, de onderkant van het
# huisbereik 1.40-1.70. Zelfde eisen (past bij de voorspelling, vorm ≥50%, kans ≥45%). Fortuna/Auxerre/Porto 29-11.
STAT_NOOD_ODD = 1.40


def _af(pad):
    req = urllib.request.Request("https://v3.football.api-sports.io/" + pad,
                                 headers={"x-apisports-key": os.environ["APISPORTS_KEY"]})
    return json.load(urllib.request.urlopen(req, timeout=30)).get("response") or []


def stat_etalage(v, al=()):
    if not os.environ.get("APISPORTS_KEY") or not v.get("score"):
        return None
    sc, nl = v["score"], v["ko"].astimezone(ZoneInfo("Europe/Amsterdam"))
    try:
        fxs = _af(f"fixtures?date={nl:%Y-%m-%d}&timezone=Europe/Amsterdam")
    except Exception:
        return None
    f = next((f for f in fxs if not re.search(r"(?i)\bu ?(17|19|20|21|23)\b", f["teams"]["home"]["name"])
              and abs(ts(f["fixture"]["date"]) - v["ko"]).total_seconds() <= 3700
              and zelfde_team(f["teams"]["home"]["name"], v["thuis"]) and zelfde_team(f["teams"]["away"]["name"], v["uit"])), None)
    if not f:
        return None
    try:
        o = _af(f"odds?fixture={f['fixture']['id']}")
        def reeks(tid, kant):
            rij = []
            for x in _af(f"fixtures?team={tid}&last=20"):
                if x["teams"][kant]["id"] == tid and x["goals"]["home"] is not None:
                    gh, ga = x["goals"]["home"], x["goals"]["away"]
                    rij.append((gh, ga) if kant == "home" else (ga, gh))      # (eigen, tegen)
            return rij[:8]
        rt, ru = reeks(f["teams"]["home"]["id"], "home"), reeks(f["teams"]["away"]["id"], "away")
    except Exception:
        return None
    bks = {b["name"]: {x["name"]: dict((str(y["value"]), float(y["odd"])) for y in x["values"]) for x in b["bets"]}
           for b in (o[0]["bookmakers"] if o else [])}
    b365, pin = bks.get("Bet365") or {}, bks.get("Pinnacle") or {}
    if not b365 or len(rt) < 5 or len(ru) < 5:
        return None
    def fair(bet, keys):
        src = pin.get(bet) if all(k in (pin.get(bet) or {}) for k in keys) else b365.get(bet)
        if not src or not all(k in src for k in keys):
            return None
        s_ = sum(1 / src[k] for k in keys)
        return {k: (1 / src[k]) / s_ for k in keys}
    th, ui = v["thuis"], v["uit"]
    k = []   # (tekst, odd, kans, raak_thuis, raak_uit, past, zin)
    mw = fair("Match Winner", ("Home", "Draw", "Away"))
    if mw:
        for val, tk, f_t, f_u, past, zin in (
                ("Home", f"{th} wint", lambda e, t: e > t, lambda e, t: e < t, sc[0] > sc[1],
                 f"{th} won {{a}} van de laatste {{n1}} thuisduels, {ui} verloor {{b}} van de laatste {{n2}} uitduels."),
                ("Away", f"{ui} wint", lambda e, t: e < t, lambda e, t: e > t, sc[1] > sc[0],
                 f"{ui} won {{b}} van de laatste {{n2}} uitduels, {th} verloor {{a}} van de laatste {{n1}} thuisduels.")):
            if val in b365.get("Match Winner", {}):
                k.append((tk, b365["Match Winner"][val], mw[val], f_t, f_u, past, zin))
        for val, tk, ks, f_t, f_u, past, zin in (
                ("Home/Draw", f"{th} of gelijkspel", ("Home", "Draw"), lambda e, t: e >= t, lambda e, t: e <= t, sc[0] >= sc[1],
                 f"{th} verloor maar {{na}} van de laatste {{n1}} thuisduels, {ui} won maar {{nb}} van de laatste {{n2}} uitduels."),
                ("Draw/Away", f"{ui} of gelijkspel", ("Draw", "Away"), lambda e, t: e <= t, lambda e, t: e >= t, sc[1] >= sc[0],
                 f"{ui} verloor maar {{nb}} van de laatste {{n2}} uitduels, {th} won maar {{na}} van de laatste {{n1}} thuisduels.")):
            if val in b365.get("Double Chance", {}):
                k.append((tk, b365["Double Chance"][val], sum(mw[x] for x in ks), f_t, f_u, past, zin))
    bt = fair("Both Teams Score", ("Yes", "No"))
    if bt and "Yes" in b365.get("Both Teams Score", {}):
        f_ = lambda e, t: e > 0 and t > 0
        k.append(("Beide teams scoren", b365["Both Teams Score"]["Yes"], bt["Yes"], f_, f_, sc[0] > 0 and sc[1] > 0,
                  f"Beide ploegen scoorden in {{a}} van de laatste {{n1}} thuisduels van {th} en in {{b}} van de laatste {{n2}} uitduels van {ui}."))
    for bet, wie in (("Goals Over/Under", None), ("Total - Home", th), ("Total - Away", ui)):
        for val, odd in (b365.get(bet) or {}).items():
            r, _, line = val.partition(" ")
            try:
                line = float(line)
            except ValueError:
                continue
            if line != int(line) + 0.5:
                continue
            fr = fair(bet, (f"Over {line:g}", f"Under {line:g}"))
            if not fr:
                continue
            over = r == "Over"
            ok = lambda x, line=line, over=over: (x > line) == over
            woord = f"{'meer' if over else 'minder'} dan {line:g}"
            if wie is None:
                f_t = f_u = lambda e, t, ok=ok: ok(e + t); w_ = sum(sc)
                zin = (f"In {{a}} van de laatste {{n1}} thuisduels van {th} en {{b}} van de laatste {{n2}} uitduels van {ui} "
                       f"vielen {'minstens' if over else 'hooguit'} {int(line + 0.5) if over else int(line - 0.5)} doelpunten.")
            elif wie == th:
                f_t, f_u, w_ = (lambda e, t, ok=ok: ok(e)), (lambda e, t, ok=ok: ok(t)), sc[0]
                zin = f"{th} maakte in {{a}} van de laatste {{n1}} thuisduels {woord} doelpunten; {ui} kreeg er uit in {{b}} van de {{n2}} {woord} tegen."
            else:
                f_t, f_u, w_ = (lambda e, t, ok=ok: ok(t)), (lambda e, t, ok=ok: ok(e)), sc[1]
                zin = f"{ui} maakte in {{b}} van de laatste {{n2}} uitduels {woord} doelpunten; {th} kreeg er thuis in {{a}} van de {{n1}} {woord} tegen."
            if wie and line == 0.5 and not over:
                continue                                 # 'X maakt geen doelpunt' is geen etalage-tip
            tk = f"{wie} - Scoort" if wie and line == 0.5 else \
                (f"{wie} - " if wie else "") + f"{'Meer' if over else 'Minder'} dan {line:g} doelpunten"
            k.append((tk, odd, fr[f"Over {line:g}" if over else f"Under {line:g}"], f_t, f_u, ok(w_), zin))
    for onder in (MIN_ODD, STAT_NOOD_ODD):
        r = _stat_kies(k, al, onder, rt, ru, sc)
        if r:
            return r
    return None


def _stat_kies(k, al, onder, rt, ru, sc):
    beste = None
    for tk, odd, kans, f_t, f_u, past, zin in k:
        if tk in al or not past or not (onder <= odd <= STAT_MAX_ODD) or kans < STAT_MIN_KANS:
            continue
        a, b = sum(1 for e, t in rt if f_t(e, t)), sum(1 for e, t in ru if f_u(e, t))
        vorm = (a + b) / (len(rt) + len(ru))
        if vorm < STAT_MIN_VORM:
            continue
        score = (kans + vorm) / 2
        if not beste or score > beste[0]:
            n1, n2 = len(rt), len(ru)
            ond = zin.format(a=a, b=b, n1=n1, n2=n2, na=n1 - a, nb=n2 - b) + \
                f" De markt schat de kans op ±{kans*100:.0f}%; past bij onze voorspelling {sc[0]}-{sc[1]}."
            beste = (score, {"tekst": tk, "odd": f"{odd:.2f}", "bk": "Bet365", "ond": ond, "kans": kans,
                             "uitleg": f"markt {kans*100:.0f}%, vorm {a}/{n1} + {b}/{n2} · statistiek (API-Football)"})
    return beste[1] if beste else None


def etalage_eerst(tips, kands, slug, v=None):
    """Zet een begrijpelijke tip op plek 1: een bestaande naar voren, anders de beste etalage-kandidaat ervoor."""
    if tips and is_etalage(tips[0]):
        return tips
    # (27-11) ook als er helemaal geen tip is: dan de statistiek-tip als enige tip (Jasper 25-11: "als er geen tip uit FM
    # kan komen, baseer het dan op de statistieken"; Volendam/Viking 29-11 bleven leeg)
    for i, t in enumerate(tips):
        if is_etalage(t):
            return [t] + tips[:i] + tips[i + 1:]
    k = etalage_kandidaat(kands, slug, tips)
    if not k and v is not None:                       # statistiek-terugval (25-11)
        st = stat_etalage(v, {t["tekst"] for t in tips})
        if st:
            k = {"tekst": st["tekst"], "odd": float(st["odd"]), "kans": st["kans"], "value": st["kans"] * float(st["odd"]) - 1,
                 "soort": "team", "markt": ("stat", "uitslag"), "uitleg": st["uitleg"], "ond_vast": st["ond"],
                 "bk_optie": "Bet365", "bk_naam": "Bet365", "bk_id": GROEPEN["bet365"]["item"][1], "groep": "bet365",
                 "ruw": {"bron": "statistiek"}}
    return ([k] + tips)[:MAX_TIPS] if k else tips


def odds_per_tekst(fm, fx, v):
    """{tiptekst: {groep: odd}} voor alle team- en spelerstrends van de wedstrijd (zonder selectie-eisen),
    in dezelfde tekstvorm als de agent schrijft. Voor --per-tip: bestaande tips opnieuw prijzen."""
    team = fm.team_trends(fx["apid"])
    spelers = fm.speler_trends(fx["apid"], fx.get("leagueApid") in SUPER_SUB_LEAGUES)
    extra_odds(fx, team, spelers)
    uit = {}
    for t in team:
        tekst = team_tip_tekst(t, fx, v)
        if tekst:
            for g, o in odds_per_groep(t.get("odds"), t.get("direction")).items():
                uit.setdefault(tekst, {})[g] = max(o, uit.get(tekst, {}).get(g, 0))
    for t in spelers:
        tekst = speler_tip_tekst(t)
        if tekst:
            for g, o in odds_per_groep(t.get("odds"), t.get("direction")).items():
                uit.setdefault(tekst, {})[g] = max(o, uit.get(tekst, {}).get(g, 0))
    return uit


def per_tip_prijs(tekst, prijzen):
    """(groep, odd) met de hoogste NL-odd voor een bestaande tip; betbuilder 'A & B' = product per groep
    (alleen groepen die beide benen hebben). None als de tip niet in de trends staat."""
    benen = [b.strip() for b in tekst.split(" & ")]
    if not all(b in prijzen for b in benen):
        return None
    groepen = set.intersection(*(set(prijzen[b]) for b in benen))
    if not groepen:
        return None
    best = max(groepen, key=lambda g: __import__("math").prod(prijzen[b][g] for b in benen))
    return best, round(__import__("math").prod(prijzen[b][best] for b in benen), 2)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--slug")
    ap.add_argument("--alle-markten", action="store_true", help="ook hoekschoppen/kaarten/schoten/reddingen")
    ap.add_argument("--herzien", action="store_true",
                    help="ook eerder door de agent ingevulde items opnieuw doen (alleen als Jasper niets aanpaste)")
    ap.add_argument("--drafts-van", metavar="JJJJ-MM-DD",
                    help="alleen drafts die op deze dag zijn aangemaakt (geen ingeplande of live artikelen)")
    ap.add_argument("--aftrap", metavar="JJJJ-MM-DD", help="alleen wedstrijden met aftrap op deze dag (NL-tijd)")
    ap.add_argument("--aanvullen", action="store_true",
                    help="(Jasper 4-11) ook voorbeschouwingen zonder tip na markttip vullen: hoogste kans, odd 1.25-1.75, "
                         "kans ≥55%%; live artikelen ook live bijwerken")
    ap.add_argument("--per-tip", action="store_true",
                    help="bestaande tips niet wijzigen, alleen per tip bookmaker + hoogste NL-odd invullen")
    ap.add_argument("--parels", action="store_true",
                    help="alleen echte parels (model ≥60%%, +8%% value, trend ≥75%%, teams ≥2 tegenst./H2H); anders niets")
    ap.add_argument("--etalage", action="store_true",
                    help="(25-11) bestaande tips laten staan, alleen tip 1 begrijpelijk maken (1X2/DC/BTTS/doelpunten)")
    ap.add_argument("--uitleg", action="store_true",
                    help="onderbouwing van bestaande tips opzoeken voor de voorbeschouwing-layout (schrijft niets in Webflow)")
    a = ap.parse_args()
    if a.uitleg:
        return uitleg_ophalen(a)
    state = load_state()
    if a.etalage:
        return etalage_bestaand(a, state)
    if a.per_tip:
        return per_tip_bijwerken(a, state)
    lijst = voorbeschouwingen(a.slug, a.herzien, state)
    if a.drafts_van:
        lijst = [v for v in lijst if v["item"].get("isDraft") and not v["item"].get("lastPublished")
                 and (v["item"].get("createdOn") or "").startswith(a.drafts_van)]
    if a.aftrap:
        lijst = [v for v in lijst if v["ko"].astimezone(ZoneInfo("Europe/Amsterdam")).strftime("%Y-%m-%d") == a.aftrap]
    print(f"{len(lijst)} voorbeschouwingen zonder wedtips")
    if not lijst:
        return
    gevuld = 0
    with FM() as fm:
        cache = {}
        for v in sorted(lijst, key=lambda v: v["ko"]):
            it, fd = v["item"], v["item"]["fieldData"]
            status = "draft" if it.get("isDraft") else ("live" if it.get("lastPublished") else "ingepland")
            sc = f", voorspelling {v['score'][0]}-{v['score'][1]}" if v.get("score") else ", geen voorspelling gevonden"
            print(f"\n▶ {v['thuis']} – {v['uit']} ({v['ko'].astimezone(ZoneInfo('Europe/Amsterdam')):%d-%m %H:%M}, {status}{sc})")
            try:
                fx = zoek_fixture(fm, v, cache)
                kands, uk = (kandidaten(fm, fx, v, a.alle_markten) if fx else []), []
                if fx and not a.parels:          # 1X2 / dubbele kans / BTTS / O2.5 erbij (Jasper 4-11)
                    ai = {**{k: v_ for k, v_ in fx.items() if k.startswith("prob_")}, **fm.ai(fx["apid"])}
                    per = {k["tekst"]: k for k in kands}
                    uk = uitslag_kandidaten(fm, fx, v, ai)
                    for k in uk:
                        if k["tekst"] not in per or k["kans"] > per[k["tekst"]]["kans"]:
                            per[k["tekst"]] = k
                    kands = list(per.values())
                tips = kies_per_tip(kands, fd["slug"], a.parels) if fx else []
                if fx and not a.parels and len(tips) < MAX_TIPS:   # bet builder van 2 sterke benen (Jasper 5-11)
                    c = combi_tip(kands, fd["slug"], tips)
                    if c:
                        tips.append(c)
                if fx and not tips and not a.parels:
                    tips = markttip(uk, fd["slug"])        # terugval: 1 markttip van ±60% (Jasper 4-11)
                    c = combi_tip(kands, fd["slug"], los=True)   # combi i.p.v. markttip als die zekerder is (5-11)
                    if c and (not tips or c["kans"] > tips[0]["kans"]):
                        tips = [c]
                if fx and not tips and a.aanvullen:
                    tips = ruime_tip(kands + uk, fd["slug"])   # laatste terugval op verzoek (--aanvullen)
                if fx and not a.parels and (tips or a.aanvullen):   # leeg + --aanvullen: statistiek-tip (27-11)
                    tips = etalage_eerst(tips, kands + uk, fd["slug"], v)   # tip 1 = begrijpelijke markt (25-11)
            except RuntimeError as e:
                print(f"  ! {e} — overgeslagen, draai later opnieuw")
                continue
            if not fx:
                print("  · niet gevonden op FootyMetrics")
                continue
            if not tips and not a.dry and a.herzien and eigen_invulling(it, state):
                # eigen eerdere (zwakkere) tips weghalen: liever geen tip dan een zwakke (3-11)
                _req("PATCH", f"https://api.webflow.com/v2/collections/{NIEUWS}/items/{it['id']}",
                     {"fieldData": {k: None if k.startswith("bookmaker-") else "" for k in WEDTIP_VELDEN + OND_VELDEN}})
                state[it["id"]] = {k: "" for k in WEDTIP_VELDEN}
                STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False))
                print("  · eerdere tips weggehaald")
            if not tips:
                print("  · geen parel → niets ingevuld" if a.parels else f"  · geen tips die aan de eisen voldoen (odd {MIN_ODD:.2f}–{MAX_ODD:.2f}, kans ≥ {MIN_KANS*100:.0f}%)")
                continue
            # algemene 'Bookmaker wedtips' (terugval in de template) = de bookmaker die het vaakst voorkomt
            ids = [k["bk_id"] for k in tips]
            velden = {"bookmaker-wedtips": max(ids, key=ids.count)}
            for i, k in enumerate(tips, 1):
                print(f"  {i}. {k['tekst']} @ {k['odd']:.2f} {k['bk_naam']}  (kans {k['kans']*100:.0f}%, "
                      f"value {k['value']*100:+.0f}%; {k['uitleg']})")
                velden[f"wedtip-{i}-2"] = k["tekst"]
                velden[f"quotering-wedtip-{i}"] = f"{k['odd']:.2f}"
                velden[f"bookmaker-wedtip-{i}"] = OPTIES[f"bookmaker-wedtip-{i}"][k["bk_optie"]]
                velden[OND_VELDEN[i - 1]] = k.get("ond_vast") or onderbouwing(k.get("ruw"), v["thuis"], v["uit"], k.get("kans"), k["tekst"])   # 3-11
            if a.dry:
                continue
            # Alleen staged: status blijft zoals hij is, niets gaat live. Gevulde velden niet overschrijven.
            if eigen_invulling(it, state):
                # eigen eerdere invulling vervangen; overgebleven tipvelden leegmaken
                velden = {k: velden.get(k, None if k.startswith("bookmaker-") else "") for k in WEDTIP_VELDEN + OND_VELDEN}
            else:
                velden = {k: w for k, w in velden.items() if not (fd.get(k) or "").strip()}
            _req("PATCH", f"https://api.webflow.com/v2/collections/{NIEUWS}/items/{it['id']}",
                 {"fieldData": velden})
            if a.aanvullen and not it.get("isDraft") and it.get("lastPublished"):
                time.sleep(1.1)                             # al live: tips ook live zetten (Jasper 4-11)
                _req("PATCH", f"https://api.webflow.com/v2/collections/{NIEUWS}/items/{it['id']}/live", {"fieldData": velden})
                LIVE_BIJGEWERKT.append(fd["slug"])
            state[it["id"]] = {k: (velden.get(k) if k in velden else fd.get(k)) or "" for k in WEDTIP_VELDEN}
            STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False))
            bewaar_uitleg(it["id"], tips)
            gevuld += 1
            time.sleep(1.1)
    print(f"\n{gevuld} voorbeschouwingen ingevuld (staged)." + (f" Live bijgewerkt: {LIVE_BIJGEWERKT}" if LIVE_BIJGEWERKT else ""))


UITLEG = Path(__file__).resolve().parent / "state" / "fm_uitleg.json"   # onderbouwing per tip (voorbeschouwing-layout)


def etalage_bestaand(a, state):
    """--etalage (Jasper 25-11): bestaande tips níét opnieuw berekenen, alleen zorgen dat tip 1 begrijpelijk is.
    Staat er al een 1X2/DC/BTTS/doelpunten-tip tussen, dan gaat die naar voren; anders komt de beste etalage-kandidaat
    vooraan en vervalt (bij 3 tips) de laatste. Alleen staged (drafts/ingepland); live artikelen worden overgeslagen."""
    now = datetime.now(timezone.utc)
    items = []
    for off in range(0, 400, 100):
        b = _req("GET", f"https://api.webflow.com/v2/collections/{NIEUWS}/items?limit=100&offset={off}"
                        f"&sortBy=createdOn&sortOrder=desc").get("items") or []
        items += b
        if len(b) < 100:
            break
    lijst = []
    for it in items:
        fd = it["fieldData"]
        ko = fd.get("datum-tijd-van-wedstrijd")
        if not fd.get("voorbeschouwing-2") or not (fd.get("wedtip-1-2") or "").strip() or not ko or ts(ko) < now:
            continue
        if (a.slug and fd["slug"] != a.slug) or (a.aftrap and ts(ko).astimezone(ZoneInfo("Europe/Amsterdam"))
                                                 .strftime("%Y-%m-%d") != a.aftrap):
            continue
        thuis, uit = teams(fd.get("name"))
        if thuis:
            lijst.append({"item": it, "ko": ts(ko), "thuis": thuis, "uit": uit, "score": voorspelling(fd)})
    print(f"{len(lijst)} voorbeschouwingen met tips")
    naam_van = {veld: {oid: n for n, oid in opt.items()} for veld, opt in OPTIES.items()}
    gewijzigd = 0
    with FM() as fm:
        cache = {}
        for v in sorted(lijst, key=lambda v: v["ko"]):
            it, fd = v["item"], v["item"]["fieldData"]
            oud = []
            for i in range(1, 5):
                t = (fd.get(f"wedtip-{i}-2") or "").strip()
                if t:
                    oud.append({"tekst": t, "odd": fd.get(f"quotering-wedtip-{i}") or "",
                                "bk": naam_van[f"bookmaker-wedtip-{i}"].get(fd.get(f"bookmaker-wedtip-{i}")),
                                "ond": fd.get(OND_VELDEN[i - 1]) or ""})
            if is_etalage(oud[0]["tekst"]):
                continue
            print(f"\n▶ {v['thuis']} – {v['uit']}  (nu tip 1: {oud[0]['tekst']} @ {oud[0]['odd']})")
            if it.get("lastPublished") and not it.get("isDraft"):
                print("  · live artikel — overgeslagen")
                continue
            nieuw = None
            for i, t in enumerate(oud):
                if is_etalage(t["tekst"]):
                    nieuw = [t] + oud[:i] + oud[i + 1:]
                    print(f"  → {t['tekst']} van plek {i + 1} naar voren")
                    break
            if not nieuw:
                try:
                    fx = zoek_fixture(fm, v, cache)
                    if not fx:
                        print("  · niet gevonden op FootyMetrics — blijft zo")
                        continue
                    kands = kandidaten(fm, fx, v)
                    ai = {**{k: x for k, x in fx.items() if k.startswith("prob_")}, **fm.ai(fx["apid"])}
                    kands += uitslag_kandidaten(fm, fx, v, ai)
                except RuntimeError as e:
                    print(f"  ! {e} — overgeslagen")
                    continue
                per = {k["tekst"]: k for k in kands}
                bestaand = []
                for t in oud:                        # bestaande tips als kandidaat-dict voor de botsregels
                    if t["tekst"] in per:
                        bestaand.append(per[t["tekst"]])
                    elif t["tekst"].startswith("Bet builder: "):
                        bestaand += [per[x] for x in t["tekst"][13:].split(" + ") if x in per]
                k = etalage_kandidaat(kands, fd["slug"], bestaand)
                if not k:
                    st = stat_etalage(v, {t["tekst"] for t in oud})      # statistiek-terugval (25-11)
                    if not st:
                        print("  · geen begrijpelijke tip gevonden die past — blijft zo")
                        continue
                    nieuw = ([{k_: st[k_] for k_ in ("tekst", "odd", "bk", "ond")}] + oud)[:MAX_TIPS]
                    print(f"  → nieuwe tip 1 (statistiek): {st['tekst']} @ {st['odd']} Bet365 ({st['uitleg']})")
                    k = None
            if not nieuw:
                ond = onderbouwing(k.get("ruw"), v["thuis"], v["uit"], k.get("kans"), k["tekst"])
                nieuw = ([{"tekst": k["tekst"], "odd": f"{k['odd']:.2f}", "bk": k["bk_optie"], "ond": ond}] + oud)[:MAX_TIPS]
                nieuw[0]["k"] = k
                print(f"  → nieuwe tip 1: {k['tekst']} @ {k['odd']:.2f} {k['bk_naam']}  (kans {k['kans']*100:.0f}%, "
                      f"value {k['value']*100:+.0f}%; {k['uitleg']})" + (f"; vervalt: {oud[-1]['tekst']}" if len(oud) >= MAX_TIPS else ""))
            if a.dry:
                continue
            velden = {}
            for i in range(1, 5):
                t = nieuw[i - 1] if i <= len(nieuw) else None
                velden[f"wedtip-{i}-2"] = t["tekst"] if t else ""
                velden[f"quotering-wedtip-{i}"] = t["odd"] if t else ""
                velden[f"bookmaker-wedtip-{i}"] = OPTIES[f"bookmaker-wedtip-{i}"].get(t["bk"]) if t and t["bk"] else None
                velden[OND_VELDEN[i - 1]] = t["ond"] if t else ""
            _req("PATCH", f"https://api.webflow.com/v2/collections/{NIEUWS}/items/{it['id']}", {"fieldData": velden})
            if nieuw[0].get("k"):                        # onderbouwing nieuwe tip erbij voor vb_layout
                try:
                    alles = json.loads(UITLEG.read_text())
                except Exception:
                    alles = {}
                k = nieuw[0]["k"]
                alles.setdefault(it["id"], {})[k["tekst"]] = {"odd": k.get("odd"), "bk": k.get("bk_naam"),
                                                            "kans": k.get("kans"), "soort": k.get("soort"), "ruw": k.get("ruw")}
                UITLEG.write_text(json.dumps(alles, indent=1, ensure_ascii=False))
            if eigen_invulling(it, state):
                state[it["id"]] = {k: (velden.get(k) if k in velden else fd.get(k)) or "" for k in WEDTIP_VELDEN}
                STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False))
            gewijzigd += 1
            time.sleep(1.1)
    print(f"\n{gewijzigd} voorbeschouwingen aangepast (staged).")


def bewaar_uitleg(item_id, tips):
    """{item-id: {tiptekst: {odd, bk, kans, ruw}}} voor vb_layout.py (de kaarten met 'x van y raak')."""
    try:
        alles = json.loads(UITLEG.read_text())
    except Exception:
        alles = {}
    alles[item_id] = {k["tekst"]: {"odd": k.get("odd"), "bk": k.get("bk_naam"), "kans": k.get("kans"),
                                   "soort": k.get("soort"), "ruw": k.get("ruw")} for k in tips}
    UITLEG.write_text(json.dumps(alles, indent=1, ensure_ascii=False))


def uitleg_ophalen(a):
    """--uitleg: voor voorbeschouwingen MET tips (live of staged) de onderbouwing opzoeken en bewaren.
    Schrijft niets naar Webflow."""
    alle = []
    for off in range(0, 400, 100):
        b = _req("GET", f"https://api.webflow.com/v2/collections/{NIEUWS}/items?limit=100&offset={off}"
                        f"&sortBy=createdOn&sortOrder=desc").get("items") or []
        alle += b
        if len(b) < 100:
            break
    lijst = []
    for it in alle:
        fd = it["fieldData"]
        thuis, uit = teams(fd.get("name"))
        if not (fd.get("voorbeschouwing-2") and thuis and (fd.get("wedtip-1-2") or "").strip()
                and fd.get("datum-tijd-van-wedstrijd")):
            continue
        if a.slug and fd["slug"] != a.slug:
            continue
        ko = ts(fd["datum-tijd-van-wedstrijd"])
        if a.aftrap and ko.astimezone(ZoneInfo("Europe/Amsterdam")).strftime("%Y-%m-%d") != a.aftrap:
            continue
        lijst.append({"item": it, "ko": ko, "thuis": thuis, "uit": uit, "score": voorspelling(fd)})
    print(f"{len(lijst)} voorbeschouwingen met tips")
    with FM() as fm:
        cache = {}
        for v in sorted(lijst, key=lambda v: v["ko"]):
            fd = v["item"]["fieldData"]
            print(f"\n▶ {v['thuis']} – {v['uit']}")
            try:
                fx = zoek_fixture(fm, v, cache)
                kands = kandidaten(fm, fx, v, alle_markten=True) if fx else []
            except RuntimeError as e:
                print(f"  ! {e}")
                continue
            per = {k["tekst"]: k for k in kands}
            tips = []
            for i in range(1, 5):
                t = (fd.get(f"wedtip-{i}-2") or "").strip()
                if not t:
                    continue
                k = per.get(t)
                print(f"  {i}. {t}: {k['uitleg'] if k else 'niet (meer) in de trends'}")
                if k:
                    tips.append({**k, "odd": fl(fd.get(f"quotering-wedtip-{i}")), "bk_naam": None})
            if tips and not a.dry:
                bewaar_uitleg(v["item"]["id"], tips)


def per_tip_bijwerken(a, state):
    """Drafts met tips: per tip 'Bookmaker wedtip N' + quotering = hoogste NL-odd. Tiptekst blijft. Staged."""
    alle = []
    for off in range(0, 400, 100):
        b = _req("GET", f"https://api.webflow.com/v2/collections/{NIEUWS}/items?limit=100&offset={off}"
                        f"&sortBy=createdOn&sortOrder=desc").get("items") or []
        alle += b
        if len(b) < 100:
            break
    lijst = []
    for it in alle:
        fd = it["fieldData"]
        thuis, uit = teams(fd.get("name"))
        if not (fd.get("voorbeschouwing-2") and thuis and (fd.get("wedtip-1-2") or "").strip()
                and fd.get("datum-tijd-van-wedstrijd")):
            continue
        if not it.get("isDraft") or it.get("lastPublished"):
            continue                                       # alleen drafts
        if a.drafts_van and not (it.get("createdOn") or "").startswith(a.drafts_van):
            continue
        ko = ts(fd["datum-tijd-van-wedstrijd"])
        if a.aftrap and ko.astimezone(ZoneInfo("Europe/Amsterdam")).strftime("%Y-%m-%d") != a.aftrap:
            continue
        if a.slug and fd["slug"] != a.slug:
            continue
        lijst.append({"item": it, "ko": ko, "thuis": thuis, "uit": uit, "score": voorspelling(fd)})
    print(f"{len(lijst)} drafts met tips")
    with FM() as fm:
        cache = {}
        for v in sorted(lijst, key=lambda v: v["ko"]):
            it, fd = v["item"], v["item"]["fieldData"]
            print(f"\n▶ {v['thuis']} – {v['uit']}")
            fx = zoek_fixture(fm, v, cache)
            prijzen = odds_per_tekst(fm, fx, v) if fx else {}
            partner = KAMBI_PARTNERS[zlib.crc32(fd["slug"].encode()) % len(KAMBI_PARTNERS)]
            # huidige algemene bookmaker als terugval voor tips die niet (meer) in de trends staan
            alg_id = fd.get("bookmaker-wedtips")
            alg_naam = next((n for g, x in GROEPEN.items() if x["item"] and x["item"][1] == alg_id for n in [GROEP_NAAM[g] if g in GROEP_NAAM else x["item"][0]]), None) \
                or next((n for n, i in KAMBI_PARTNERS if i == alg_id), None)
            alg_groep = next((g for g, x in GROEPEN.items() if x["item"] and x["item"][1] == alg_id), None) \
                or ("kambi" if any(i == alg_id for _, i in KAMBI_PARTNERS) else None)
            velden, ids = {}, []
            for i in range(1, 5):
                tekst = (fd.get(f"wedtip-{i}-2") or "").strip()
                if not tekst:
                    continue
                prijs = per_tip_prijs(tekst, prijzen)
                oud = float((fd.get(f"quotering-wedtip-{i}") or "0").replace(",", ".") or 0)
                if prijs and prijs[1] < oud - 0.02 and alg_groep and all(
                        alg_groep not in prijzen.get(b.strip(), {}) for b in tekst.split(" & ")):
                    # huidige bookmaker ontbreekt nu in de data (niet: lager geprijsd) → niets verslechteren
                    print(f"  {i}. {tekst}: {alg_naam} ontbreekt nu, alternatief {prijs[1]:.2f} lager → {alg_naam} @ {oud:.2f} (ongewijzigd)")
                    prijs = None
                if prijs:
                    g, odd = prijs
                    naam, bk_id = partner if g == "kambi" else GROEPEN[g]["item"]
                    optie = GROEP_NAAM.get(g, naam)
                    velden[f"quotering-wedtip-{i}"] = f"{odd:.2f}"
                else:
                    optie, bk_id = alg_naam, alg_id
                    if not per_tip_prijs(tekst, prijzen):
                        print(f"  {i}. {tekst}: niet in de trends → {optie or '?'} @ {fd.get(f'quotering-wedtip-{i}')} (ongewijzigd)")
                if optie and optie in OPTIES[f"bookmaker-wedtip-{i}"]:
                    velden[f"bookmaker-wedtip-{i}"] = OPTIES[f"bookmaker-wedtip-{i}"][optie]
                    ids.append(bk_id)
                if prijs:
                    oud = fd.get(f"quotering-wedtip-{i}")
                    print(f"  {i}. {tekst}: {oud} → {velden[f'quotering-wedtip-{i}']} {optie}")
            if ids:
                velden["bookmaker-wedtips"] = max(ids, key=ids.count)
            if a.dry or not velden:
                continue
            r = _req("PATCH", f"https://api.webflow.com/v2/collections/{NIEUWS}/items/{it['id']}", {"fieldData": velden})
            if eigen_invulling(it, state):                 # eigen invulling: state meenemen
                state[it["id"]] = {k: r["fieldData"].get(k) or "" for k in WEDTIP_VELDEN}
                STATE.write_text(json.dumps(state, indent=1, ensure_ascii=False))
            time.sleep(1.1)


if __name__ == "__main__":
    main()
