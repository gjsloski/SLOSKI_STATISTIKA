#!/usr/bin/env python3
"""SloSki statistika: zbira uvrstitve slovenskih tekmovalcev v svetovnem pokalu (FIS).

Zimska sezona: alpsko smucanje (AL) in smucarski skoki (JP), posamicne tekme svetovnega pokala (WC).
Poletna sezona: FIS Grand Prix (GP) v smucarskih skokih (JP) in nordijski kombinaciji (NK), od leta 2026 naprej.
Nacini:
  --mode weekly    samo tekoca sezona (petek in sobota 23.59, ponedeljek 5.00, od novembra do marca ob koncih tedna vsakih 30 minut)
  --mode backfill  vse sezone od --from-season (privzeto 1992 = sezona 1991/92) do danes
Izhod: data/races.json, data/meta.json, data/state.json
"""
import argparse
import datetime
import json
import os
import pathlib
import re
import sys
import time
from urllib.parse import parse_qs, quote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

BASE = "https://www.fis-ski.com"
ROOT = pathlib.Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
UA = "Mozilla/5.0 (compatible; SloSkiStatistika/1.0)"
DELAY = 1.0

SPORTS = {
    "alpine": {"code": "AL", "path": "alpine-skiing", "label": "Alpsko smučanje"},
    "jumping": {"code": "JP", "path": "ski-jumping", "label": "Smučarski skoki"},
    "nordic": {"code": "NK", "path": "nordic-combined", "label": "Nordijska kombinacija"},
    "xc": {"code": "CC", "path": "cross-country", "label": "Smučarski teki"},
    "snowboard": {"code": "SB", "path": "snowboard", "label": "Deskanje na snegu"},
    "telemark": {"code": "TM", "path": "telemark", "label": "Telemark"},
    "freestyle": {"code": "FS", "path": "freestyle-ski", "label": "Freestyle"},
}
# koledar FIS: pot za posamezno panogo ni vedno enaka, zato poskusimo se splosno stran
CAL_PATHS_FALLBACK = ["general"]
WINTER_SPORTS = ["alpine", "jumping", "nordic", "xc", "snowboard", "telemark", "freestyle"]
SUMMER_SPORTS = ["jumping", "nordic"]
FIRST_SEASON = 1992  # prva sezona, ki jo zbiramo (1991/92)
SUMMER_FROM = 1992  # prva poletna sezona, ki jo zbiramo (koda 1992 = poletje 1991); ce FIS za zgodnejsa leta nima Grand Prixa, jih skripta preskoci

DISC = [
    ("Alpine Combined", "Kombinacija"),
    ("Combined", "Kombinacija"),
    ("Parallel", "Paralelni slalom"),
    ("Super G", "Superveleslalom"),
    ("Super-G", "Superveleslalom"),
    ("Giant Slalom", "Veleslalom"),
    ("Slalom", "Slalom"),
    ("Downhill", "Smuk"),
    ("Flying", "Letalnica"),
    ("Large Hill", "Velika skakalnica"),
    ("Normal Hill", "Normalna skakalnica"),
    ("Gundersen", "Gundersen"),
]
# Smucarski teki: vrstni red je pomemben (prva ujemajoca beseda v naslovu tekme)
DISC_CC = [
    ("Team Sprint", "Ekipni šprint"),
    ("Relay", "Štafeta"),
    ("Skiathlon", "Skiatlon"),
    ("Duathlon", "Skiatlon"),
    ("Pursuit", "Zasledovanje"),
    ("Mass Start", "Skupinski start"),
    ("Final Climb", "Zadnji vzpon"),
    ("Sprint", "Šprint"),
    ("Interval Start", "Posamični start"),
    ("Individual", "Posamični start"),
]
# Deskanje na snegu: vrstni red je pomemben (prva ujemajoca beseda v naslovu tekme)
DISC_TM = [("Team Parallel Sprint", "Ekipni paralelni sprint"), ("Parallel Sprint", "Paralelni sprint"),
           ("Parallel Giant Slalom", "Paralelni veleslalom"), ("Giant Slalom", "Veleslalom"), ("Sprint", "Sprint"),
           ("Classic", "Klasika")]
DISC_FS = [("Aerials Team", "Ekipni akrobatski skoki"), ("Ski Cross Team", "Ekipni ski cross"), ("Team Ski Cross", "Ekipni ski cross"),
           ("Team Aerials", "Ekipni akrobatski skoki"), ("Dual Moguls", "Vzporedne grbine"), ("Moguls", "Grbine"),
           ("Aerials", "Akrobatski skoki"), ("Ski Cross", "Ski cross"), ("Skicross", "Ski cross"), ("Big Air", "Big air"),
           ("Slopestyle", "Slopestyle"), ("Halfpipe", "Halfpipe"), ("Half-pipe", "Halfpipe"), ("Ballet", "Balet"),
           ("Acro", "Akrobatika"), ("Combined", "Kombinacija")]
DISC_SB = [
    ("Parallel Team", "Ekipni paralelni slalom"),
    ("Snowboard Cross Team", "Ekipni snowboard cross"),
    ("Team Parallel Giant Slalom", "Ekipni paralelni veleslalom"),
    ("Team Parallel Slalom", "Ekipni paralelni slalom"),
    ("Team Snowboard Cross", "Ekipni snowboard cross"),
    ("Parallel Giant Slalom", "Paralelni veleslalom"),
    ("Parallel Slalom", "Paralelni slalom"),
    ("Parallel", "Paralelni slalom"),
    ("Snowboard Cross", "Snowboard cross"),
    ("Snowboardcross", "Snowboard cross"),
    ("Giant Slalom", "Veleslalom"),
    ("Halfpipe", "Halfpipe"),
    ("Half-pipe", "Halfpipe"),
    ("Slopestyle", "Slopestyle"),
    ("Big Air", "Big air"),
    ("Slalom", "Slalom"),
    ("Cross", "Snowboard cross"),
]
DISC.sort(key=lambda kv: 0 if kv[0] == "Gundersen" else 1)  # nordijska kombinacija: ime discipline je Gundersen, ne skakalnica

# FIS zapisuje imena brez strešic; tukaj so popravki za pogosta slovenska imena.
# Lahko jih dopolnis tudi v data/names.json (kljuc = ime kot ga izpise FIS ali FIS competitorid).
NAME_FIX = {
    "Klara Vindisar": "Klara Vindišar",
    "Nika Vindisar": "Nika Vindišar",
    "Matjaz Kladnik": "Matjaž Kladnik",
    "Matjaz Zupan": "Matjaž Zupan",
    "Samo Gostisa": "Samo Gostiša",
    "Robert Meglic": "Robert Meglič",
    "Primoz Peterka": "Primož Peterka",
    "Anja Erzen": "Anja Eržen",
    "Joze Mehle": "Jože Mehle",
    "Joze Poklukar": "Jože Poklukar",
    "Matjaz Poklukar": "Matjaž Poklukar",
    "Kaja Maric": "Kaja Marič",
    "Lili Drcar": "Lili Drčar",
    "Matejka Mohoric": "Matejka Mohorič",
    "Rok Trsan": "Rok Tršan",
    "Simon Kocevar": "Simon Kočevar",
    "Tomas Globocnik": "Tomas Globočnik",
    "Tomaž Globočnik": "Tomas Globočnik",
    "Tomaz Globocnik": "Tomas Globočnik",
    "Tomaz Zemva": "Tomaž Zemva",
    "Urska Dolinar": "Urška Dolinar",
    "Urska Poje": "Urška Poje",
    "Anamarija Lampic": "Anamarija Lampič",
    "Polona Klemencic": "Polona Klemenčič",
    "Ziva Klemencic": "Živa Klemenčič",
    "Miha Dovzan": "Miha Dovžan",
    "Janez Maric": "Janez Marič",
    "Tadeja Brankovic": "Tadeja Brankovič",
    "Bostjan Lekan": "Boštjan Lekan",
    "Uros Velepec": "Uroš Velepec",
    "Janez Ozbolt": "Janez Ožbolt",
    "Kopac P.": "Primoz Kopac",
    "Zan Kranjec": "Žan Kranjec",
    "Stefan Hadalin": "Štefan Hadalin",
    "Ilka Stuhec": "Ilka Štuhec",
    "Marusa Ferk": "Maruša Ferk",
    "Ana Bucik Jogan": "Ana Bucik Jogan",
    "Anze Lanisek": "Anže Lanišek",
    "Ziga Jelar": "Žiga Jelar",
    "Nika Kriznar": "Nika Križnar",
    "Ursa Bogataj": "Urša Bogataj",
    "Spela Rogelj": "Špela Rogelj",
    "Jurij Tepes": "Jurij Tepeš",
    "Bor Pavlovcic": "Bor Pavlovčič",
    "Jernej Damjan": "Jernej Damjan",
    "Rok Justin": "Rok Justin",
    "Bostjan Kline": "Boštjan Kline",
    "Jure Kosir": "Jure Košir",
    "Mitja Kunc": "Mitja Kunc",
    "Tina Maze": "Tina Maze",
}

MONTH_RE = r"(January|February|March|April|May|June|July|August|September|October|November|December)"
DATE_RE = re.compile(r"^" + MONTH_RE + r" \d{1,2}, \d{4}$")
TITLE_RE = re.compile(r"^(Men|Women|Ladies|Mixed|Team)\b")
STOP_RE = re.compile(r"^(Did not|Did Not|Disqualified|Not qualified|DNF|DSQ|DNS|DNQ)", re.I)
SKIP_WORDS = ("Standings",)
TEAM_RE = re.compile(r"\bTeam\b")
TYPE_RE = re.compile(r"\d{1,2}\.\d{1,2}\.\d{4}\s*-\s*[^|]{3,90}\|\s*([A-Za-z]{2,6})\b")
# oznake vrste tekme na FIS: WC = tekma, TRA = trening, COM = etapa kombinacije, kvalifikacije in poskusne serije
CODES_SEEN = {}
BAD_TYPES = {"TRA", "COM", "QUA", "QUAL", "QUF", "Q", "TRI", "TRL", "PRO", "PCR", "TRN", "FIS", "COC", "PR"}
# Slovenski tekmovalci, ki jih FIS pri nekaterih tekmah vodi pod drugo drzavo (JUG v sezoni 1991/92, GER pri Urbanu Francu 1995).
# Vrednost: competitorid. Dodaj samo, ce je to dokazano s stranjo sportnika na FIS.
# Tekme svetovnega pokala, ki jih koledar FIS (kategorija WC) ne navaja, ker so voden kot svetovno prvenstvo v poletih (SFWC + WC):
# Harrachov 1992, Planica 1994, Tauplitz/Bad Mitterndorf 1996 in 1998. Strani so preverjene s probe (naslov in oznaka 'WC').
EXTRA_RACES = ["JP:1823", "JP:1822", "JP:1321", "JP:329", "JP:330", "JP:331", "JP:652", "JP:809"]  # zadnji dve: ekipni tekmi 1992 in 1995 (clani brez leta rojstva)
# Barbara Jezersek: FIS jo je pri Davosu 14.12.2013 vodil pod AUS, ceprav je tekmovala za Slovenijo (kasneje res za Avstralijo, zato
# velja samo za tekme pred datumom). competitorid velja samo za teke.
EXTRA_SLO_CC = {"215895": "2014-07-01"}
INDIV_EXTRA = {
    "CC:39191": [{"n": "Eva Urevc", "r": 30, "id": 154317}],  # Lenzerheide 28.12.2021, sprint (TdS), 30. mesto po strani sportnika
}
# deskanje: competitorid slovenskih tekmovalcev (za strani brez oznake drzave pri vrstici)
SB_NONAT_SLO = {"31083", "32003", "74104", "17438", "72814", "74106", "89328", "74102", "13191", "103356", "80062", "155757",
                "32008", "128945", "119507", "80059", "80058", "90555", "74346"}
EXTRA_SLO = {"68518", "27683", "58901", "18035", "53613", "61013"}  # Zupan, Janus, Stirn, Franc Urban, Sarec Veronika, Tepes Miran
# Strani, ki jih FIS vodi kot tekmo (OWG), a jih na straneh sportnikov NI med uvrstitvami (del olimpijske kombinacije):
# Nagano 13.2.1998, smuk kot del kombinacije. Preverjeno: strani sportnikov Brezavsek in Pen tega raceid nimata.
EXCLUDE_RACES = {"AL:5453"}
QUAL_RE = re.compile(r"\b(Qualification|Qualifying|Training|Trial|Prologue)\b", re.I)


def log(*a):
    print(*a, flush=True)


# ----------------------------------------------------------------- zgodovina (pred sezono 1991/92, Jugoslavija)
HIST_MODE = False
HIST_NAMES = {}      # kljuc imena (brez sumnikov, urejeni deli) -> ime s sumniki, iz scripts/slo_zgodovina.json
HIST_SPORT = {}       # ime s seznama -> panoga (alpsko/skoki/teki/...)
HIST_IDS = {}         # competitorid -> ime s seznama (iz seznama "idji" in sproti)
HIST_ODD = {}        # ime je na seznamu, a ima pri tekmi drugo drzavo: kljuc -> [ime, {drzave}]
HIST_STATS = {}      # status obdelanih tekem po sezoni (ok/skip/empty/fail)
HIST_UNKNOWN = {}    # YUG v top 10, ki ni na seznamu: kljuc -> [ime, competitorid, stevilo, panoge]


def hist_key(name):
    import unicodedata
    t = "".join(c for c in unicodedata.normalize("NFD", name or "") if unicodedata.category(c) != "Mn").lower()
    t = t.replace("\u0111", "d")
    return " ".join(sorted(re.findall(r"[a-z]+", t)))


def hist_name_from_page(cid):
    """Ime tekmovalca s FIS strani sportnika (ko je v vrstici rezultatov namesto imena stevilka)."""
    try:
        html = get(f"{BASE}/DB/general/athlete-biography.html?sectorcode=AL&competitorid={cid}")
        if not html:
            return ""
        soup = BeautifulSoup(html, "lxml") if _has_lxml() else BeautifulSoup(html, "html.parser")
        cands = [h.get_text(" ", strip=True) for h in soup.find_all(["h1", "h2"])]
        t = soup.find("title")
        if t:
            cands.append(t.get_text(" ", strip=True))
        for c in cands:  # FIS zapis: 'Boris STREL' (ime, PRIIMEK)
            m2 = re.fullmatch(r"([A-Z][a-zšžčćđ]+(?: [A-Z][a-zšžčćđ]+)*) ([A-ZŠČŽĆĐ][A-ZŠČŽĆĐ'\-]+(?: [A-ZŠČŽĆĐ][A-ZŠČŽĆĐ'\-]+)*)", c.strip())
            if m2:
                nm = f"{m2.group(1)} {' '.join(w.title() for w in m2.group(2).split())}"
                log(f"  [ime po competitorid {cid}] {nm}")
                return nm
            m = re.search(r"([A-ZŠČŽĆĐ][A-ZŠČŽĆĐ'\-]+(?: [A-ZŠČŽĆĐ][A-ZŠČŽĆĐ'\-]+)*) ([A-Z][a-zšžčćđ]+(?: [A-Z][a-zšžčćđ]+)*)", c)
            if m and m.group(1) not in ("FIS", "IBU"):
                nm = f"{m.group(2)} {' '.join(w.title() for w in m.group(1).split())}"
                log(f"  [ime po competitorid {cid}] {nm}")
                return nm
        log(f"  [ime po competitorid {cid}] ni najdeno ({cands[:2]})")
    except Exception as ex:
        log(f"  [ime po competitorid {cid}] napaka {ex!r}")
    return ""


def hist_match_name(name, nat, cid, sport):
    """Ime s sumniki, ce je tekmovalec YUG na nasem seznamu slovenskih tekmovalcev; sicer None (neznane YUG zapise za pregled)."""
    n = (nat or "").upper()
    if not re.search(r"[A-Za-z]", name or "") and cid:
        if str(cid) not in HIST_IDS:
            HIST_IDS[str(cid)] = hist_name_from_page(cid) or ""
        if HIST_IDS[str(cid)]:
            name = HIST_IDS[str(cid)]  # stare strani: namesto imena stoji stevilka (FIS koda), ime vzamemo po competitorid
    k = hist_key(name)
    if k in HIST_NAMES:
        if cid:
            HIST_IDS.setdefault(str(cid), HIST_NAMES[k])
        if n in ("YUG", "JUG", "SLO", "", "SCG", "SRB", "SRM", "FRY", "CRO", "BIH", "MKD"):  # FIS je pri starih tekmah koda drzave vcasih napacna
            return HIST_NAMES[k]
        HIST_ODD.setdefault(k, [name, set()])[1].add(n)  # ime je na seznamu, a ima drugo drzavo: samo zapisemo za pregled
        return None
    if n == "SLO":  # FIS je pri nekaterih starih tekmah ze zapisal SLO: to je zagotovo Slovenec, tudi ce ni na seznamu
        u = HIST_UNKNOWN.setdefault(k, [name, str(cid or ""), 0, set()])
        u[2] += 1
        u[3].add(sport + " (SLO)")
        return None  # neznanih ne shranjujemo: dodamo jih sele, ko jih uvrstimo na seznam
    if n not in ("YUG", "JUG"):
        return None
    u = HIST_UNKNOWN.setdefault(k, [name, str(cid or ""), 0, set()])
    u[2] += 1
    u[3].add(sport)
    return None


# ----------------------------------------------------------------- HTTP
_session = requests.Session()
_session.headers.update({"User-Agent": UA, "Accept-Language": "en"})


def get(url, tries=4):
    for i in range(tries):
        try:
            r = _session.get(url, timeout=40)
            time.sleep(DELAY)
            if r.status_code == 200:
                return r.text
            log(f"  HTTP {r.status_code} za {url}")
            if r.status_code in (403, 429):
                time.sleep(15 * (i + 1))
        except requests.RequestException as e:
            log(f"  napaka {e} za {url}")
            time.sleep(5 * (i + 1))
    return None


# ----------------------------------------------------------------- pomozne
def season_label(d):
    y, m = int(d[:4]), int(d[5:7])
    s = y if m >= 8 else y - 1
    return f"{s}/{str(s + 1)[2:]}"


def season_code_label(code):
    return f"{code - 1}/{str(code)[2:]}"


def current_season_code(today):
    return today.year + 1 if today.month >= 7 else today.year


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def fix_name(name, cid, extra):
    if str(cid) in extra:
        return extra[str(cid)]
    if name in extra:
        return extra[name]
    return NAME_FIX.get(name, name)


# ----------------------------------------------------------------- razclenjevanje
def parse_calendar(html, cat="WC"):
    """Vrne seznam (eventid, url) za dogodke dane kategorije (WC ali GP) po oznaki v vrstici."""
    soup = BeautifulSoup(html, "lxml") if _has_lxml() else BeautifulSoup(html, "html.parser")
    events = {}
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "event-details" not in href or "eventid=" not in href:
            continue
        eid = parse_qs(urlparse(href).query).get("eventid", [None])[0]
        if not eid:
            continue
        e = events.setdefault(eid, {"url": urljoin(BASE, href), "text": []})
        e["text"].append(a.get_text(" ", strip=True))
    out = []
    for eid, e in events.items():
        if re.search(r"\b" + (r"S?WC" if cat == "WC" else cat) + r"\b", " ".join(e["text"])):
            out.append((eid, e["url"]))
    return out


def parse_event(html, code):
    """Vrne seznam (raceid, url rezultatov) za vse tekme dogodka."""
    soup = BeautifulSoup(html, "lxml") if _has_lxml() else BeautifulSoup(html, "html.parser")
    seen, out = set(), []
    for a in soup.find_all("a", href=True):
        q = parse_qs(urlparse(a["href"]).query)
        rid = q.get("raceid", [None])[0]
        if rid and rid not in seen:
            seen.add(rid)
            out.append((rid, f"{BASE}/DB/general/results.html?sectorcode={code}&raceid={rid}"))
    return out


def _has_lxml():
    try:
        import lxml  # noqa: F401
        return True
    except ImportError:
        return False


def parse_row(text, href, lenient=False):
    tokens = text.split()
    if len(tokens) < 6 or not tokens[0].isdigit():
        return None
    k = 1
    while k < len(tokens) and tokens[k].isdigit():
        k += 1
    if k == 1:
        return None  # vrstica brez startne stevilke
    y = None
    nat_off = 1
    for i in range(k, len(tokens) - 1):
        if re.fullmatch(r"(19|20)\d\d", tokens[i]) and re.fullmatch(r"[A-Z]{3}", tokens[i + 1]):
            y = i
            break
    if y is None:
        # starejse vrstice brez leta rojstva ('5 2864 JEKOVEC Dajan SLO 227.5 -28'): drzava je prva 3-crkovna oznaka,
        # ki sledi imenu (pred njo je ime z malimi crkami), nato pridejo tocke
        for i in range(k + 1, len(tokens)):
            if re.fullmatch(r"[A-Z]{3}", tokens[i]) and (tokens[i - 1] != tokens[i - 1].upper() or tokens[i - 1].endswith(".")) \
                    and (i + 1 >= len(tokens) or re.fullmatch(r"[-+]?[\d'.:]+|DNF\d?|DSQ\d?|DNS\d?", tokens[i + 1])):
                y = i
                nat_off = 0
                break
    if y is None and lenient:
        # deskanje, stare strani (npr. 2001/02): vrstica brez oznake drzave ('6 1202606 KOSIR Dejan 1973 400.00');
        # drzava ostane prazna, slovenski clan se prepozna po competitorid (SB_NONAT_SLO)
        for i in range(k, len(tokens)):
            if re.fullmatch(r"(19|20)\d\d", tokens[i]) and i > k and (i + 1 >= len(tokens) or re.fullmatch(r"[-+]?[\d'.:]+|DNF\d?|DSQ\d?|DNS\d?", tokens[i + 1])):
                y = i
                nat_off = None
                break
    if y is None:
        return None
    name_tokens = tokens[k:y]
    if not name_tokens:
        return None
    sur = []
    for t in name_tokens:
        if t == t.upper() and any(c.isalpha() for c in t):
            sur.append(t)
        else:
            break
    rest = name_tokens[len(sur):]
    given = rest[0] if rest else ""
    surname = " ".join(w.title() for w in sur)
    name = f"{given} {surname}".strip()
    cid = parse_qs(urlparse(href).query).get("competitorid", [None])[0]
    return {"cid": cid, "name": name, "rank": int(tokens[0]), "nat": ("" if nat_off is None else tokens[y + nat_off]), "nums": k}


def parse_member(text, href):
    """Clan ekipe: '11-1 6681 MARUYAMA Nozomi 1998 1 128.0 ...' (skoki) ali '1 31 STJERNESUND Thea Louise 1996 NOR 22.12' (alpsko)."""
    tk = text.split()
    if not tk or not (tk[0].isdigit() or re.fullmatch(r"\d+-\d+", tk[0])):
        return None
    k = 0
    while k < len(tk) and (tk[k].isdigit() or re.fullmatch(r"\d+-\d+", tk[k])):
        k += 1
    y = next((i for i in range(k + 1, len(tk)) if re.fullmatch(r"(19|20)\d\d", tk[i])), None)
    if y is None:  # stari zapis brez leta rojstva ('2809 STRGAR Igor'): ime do prve stevilke
        y = next((i for i in range(k, len(tk)) if re.search(r"\d", tk[i])), len(tk))
    name_tokens = tk[k:y]
    if not name_tokens:
        return None
    sur = []
    for t in name_tokens:
        if t == t.upper() and any(c.isalpha() for c in t):
            sur.append(t)
        else:
            break
    rest = name_tokens[len(sur):]
    if sur:
        name = f"{rest[0] if rest else ''} {' '.join(w.title() for w in sur)}".strip()
    else:  # stari zapis 'Priimek Ime'
        name = " ".join(name_tokens[1:] + name_tokens[:1])
    nat = tk[y + 1] if y + 1 < len(tk) and re.fullmatch(r"[A-Z]{3}", tk[y + 1]) and tk[y + 1] not in STATUS_CODES else None
    cid = parse_qs(urlparse(href).query).get("competitorid", [None])[0]
    return {"cid": cid, "name": name, "nat": nat}


STATUS_CODES = {"DNF", "DSQ", "DNS", "DQ", "DNQ", "LAP", "NPS", "DPO", "DNC", "NQ"}
NUMLIKE_RE = re.compile(r"[+\-]?[\d:.,]+")


def team_nat_index(tk):
    """Indeks oznake drzave v vrstici ekipe ('6 74576 SLOVENIA SLO', '8 7 101876 SLOVENIA SLO 359.9 44:48.5 +7:10.3',
    '1 1 54569 AUSTRIA AUT 480.2'): rang na zacetku, nato ime, oznaka drzave in samo stevilke/casi do konca.
    Vrstice clanov (z letom rojstva pred oznako) niso vrstice ekip."""
    if len(tk) < 4 or not tk[0].isdigit():
        return None
    for i in range(2, len(tk)):
        if (re.fullmatch(r"[A-Z]{3}", tk[i]) and tk[i] not in STATUS_CODES
                and not re.fullmatch(r"(19|20)\d\d", tk[i - 1])
                and all(NUMLIKE_RE.fullmatch(t) for t in tk[i + 1:])):
            return i
    return None


def parse_team_page(soup):
    """Vrne seznam ekip [{'rank','nat','tid','members'}] in seznam vseh clanov [{'cid','name','nat','team'}]."""
    teams, persons, cur = [], [], None
    for a in soup.find_all("a"):
        href = a.get("href", "")
        if "athlete-biography" not in href:
            continue
        text = a.get_text(" ", strip=True)
        tk = text.split()
        cid = parse_qs(urlparse(href).query).get("competitorid", [None])[0]
        ti = team_nat_index(tk)
        if ti is not None:
            cur = next((t for t in teams if t["tid"] == cid and t["nat"] == tk[ti]), None)
            if cur is None:
                cur = {"rank": int(tk[0]), "nat": tk[ti], "tid": cid, "members": [], "name": " ".join(t for t in tk[1:ti] if not t.isdigit())}
                teams.append(cur)
            continue
        m = parse_member(text, href)
        if m:
            m["team"] = cur
            persons.append(m)
            if cur is not None:
                cur["members"].append(m)
    return teams, persons


# Slovaki, ki jih je FIS pri starih ekipnih tekmah vodil pod oznako SLO (Bajcicak, Batory, Malak, Prochazkova, Bukvajova ...)
NOT_SLO_CC = {"2575", "3323", "37158", "70424", "7912", "101716"}


# mesane ekipe 'SLO/RUS' (nat FIS): clani brez drzavljanstva, zato steje samo znan slovenski clan
MIXED_SLO = {"73501"}  # Damjan Vtic, NK ekipna tekma Pragelato 2005 (SLO/RUS, 14. mesto)


def is_mixed_slo(t):
    return "SLO" in [x.strip().upper() for x in str(t.get("name", "")).split("/")]


def is_slo_team(t):
    """FIS je v nekaterih starih tekmah Slovaska zapisal z oznako SLO (npr. Davos 2007: 'SLOVAKIA SLO')."""
    return t["nat"] == "SLO" and not str(t.get("name", "")).upper().startswith("SLOVAK")


def team_result(soup, extra_names):
    """Slovenski clani ekip z mestom ekipe. Vrne seznam {'n','r','id'} ali None, ce strani ni (odpovedana tekma)."""
    teams, persons = parse_team_page(soup)
    if not teams:
        return None
    slo_rank = next((t["rank"] for t in teams if is_slo_team(t)), None)
    res, seen = [], set()
    for m in persons:
        cur = m["team"]
        if m["nat"] is None and cur is not None:
            if is_mixed_slo(cur):
                if m["cid"] not in MIXED_SLO and m["cid"] not in EXTRA_SLO:
                    continue
            elif not is_slo_team(cur) and m["cid"] not in EXTRA_SLO:
                continue
            rank = cur["rank"]
        else:
            if m["nat"] != "SLO" and m["cid"] not in EXTRA_SLO:
                continue
            rank = slo_rank
        if rank is None or rank > 30 or not m["cid"] or m["cid"] in seen or m["cid"] in NOT_SLO_CC:
            continue
        seen.add(m["cid"])
        item = {"n": fix_name(m["name"], m["cid"], extra_names), "r": rank}
        if m["cid"] != "0":  # FIS ima pri redkih clanih povezavo brez competitorid (id 0): brez id, da se ne zdruzijo razlicni ljudje
            item["id"] = int(m["cid"])
        res.append(item)
    return res


def parse_race(html, sport_key, raceid, extra_names, cat="WC", trusted=False):
    """Vrne (status, race). status: ok | skip | empty | fail"""
    cfg = SPORTS[sport_key]
    soup = BeautifulSoup(html, "lxml") if _has_lxml() else BeautifulSoup(html, "html.parser")
    lines = [l for l in soup.get_text("\n", strip=True).split("\n") if l]
    head = lines[:90]
    # Nekatere strani (raceid) so STARTNE LISTE: prva stolpca sta startna stevilka in vrstni red starta, ne uvrstitev
    # (npr. 'FIS | Alpine Skiing Start List - Bormio (ITA) 2007/2008'). Prave rezultate prepozna glava tabele 'Rank'.
    # Taksnih strani ne stejemo.
    has_rank_header = any(l.strip().lower() == "rank" for l in lines)
    is_startlist = (not has_rank_header) and any("start list" in l.lower() for l in lines[:3])
    if is_startlist:
        CODES_SEEN[(cat, "STARTLIST")] = CODES_SEEN.get((cat, "STARTLIST"), 0) + 1
    # Prekinjena tekma (npr. Maribor 15.1.2011): naslov strani je '... Competition ...', v tabeli ni tock ('Cup Points'),
    # FIS je pri sportnikih ne steje. Stran z rezultati ima '... Results ...' in stolpec 'Cup Points'.
    has_cup_points = any("cup points" in l.lower() for l in lines)
    if not is_startlist and not has_cup_points and any("competition" in l.lower() for l in lines[:3]):
        CODES_SEEN[(cat, "NEPOPOLNA")] = CODES_SEEN.get((cat, "NEPOPOLNA"), 0) + 1
        return "skip", None
    needle = "World Cup" if cat == "WC" else "Grand Prix"
    champ = cat not in ("WC", "GP")  # OWG, WSC: koledar kategorije ze zagotavlja vrsto tekmovanja
    if not trusted and not champ and not HIST_MODE and cfg["code"] != "CC" and not any(needle.lower() in l.lower() for l in head):
        return "skip", None
    title = next((l for l in head if TITLE_RE.match(l) and len(l) < 90), None)
    date = None
    for l in head:
        if DATE_RE.match(l):
            date = datetime.datetime.strptime(l, "%B %d, %Y").strftime("%Y-%m-%d")
            break
    h1 = soup.find("h1")
    place = h1.get_text(" ", strip=True) if h1 else ""
    if not title or not date:
        return "fail", None
    if any(w in title for w in SKIP_WORDS):
        return "skip", None
    # Stran vsebuje seznam VSEH sej prireditve ("dd.mm.yyyy - Naslov | oznaka"). Nasa vrstica je tista, ki ima
    # enak datum in tocno enak naslov kot stran sama (kvalifikacije imajo v naslovu se "Qualification").
    own_code = None
    ddmm = datetime.datetime.strptime(date, "%Y-%m-%d").strftime("%d.%m.%Y")
    norm = lambda t: re.sub(r"[^a-z0-9]+", "", t.lower())
    own_codes = []
    for m in TYPE_RE.finditer(" ".join(head)):
        mm = re.match(r"(\d{1,2}\.\d{1,2}\.\d{4})\s*-\s*(.+?)\s*\|", m.group(0))
        if mm and mm.group(1) == ddmm and norm(mm.group(2)) == norm(title):
            own_codes.append(m.group(1).upper())
    # ista seja ima lahko dve oznaki (npr. SFWC + WC pri svetovnem prvenstvu v poletih, ki je hkrati tekma SP):
    # ce je med njimi svetovni pokal / Grand Prix, je to tekma za uvrstitve
    if own_codes:
        own_code = cat if cat in own_codes else own_codes[0]
        if cfg["code"] == "CC":
            # teki: oznake so lahko vec (WC, SWC = etape Tour de Ski / posebne tekme SP, SPWQ, TSPQ ...); svetovno prvenstvo ima oznako FIS
            allowed = {"WC": ("WC", "SWC"), "WSC": ("WSC", "FIS")}.get(cat, (cat,))
            own_code = cat if any(c in allowed for c in own_codes) else own_codes[0]
    if cfg["code"] == "CC" and cat == "WC" and not trusted:
        ch = next((c for c in ("OWG", "WSC") if c in own_codes), None)
        if ch:  # npr. Albertville 1992: stran ima oznako OWG in WC, FIS pa jo pri sportniku vodi kot OI
            return parse_race(html, sport_key, raceid, extra_names, ch, trusted)
    if cfg["code"] == "CC" and not champ and not trusted:
        if own_code is None:
            if not any(needle.lower() in l.lower() for l in head):
                return "skip", None
        elif own_code != cat:
            return "skip", None
    if champ and own_code != cat:
        return "skip", None  # trening, kvalifikacije, del kombinacije ...
    if own_code:
        CODES_SEEN[(cat, own_code)] = CODES_SEEN.get((cat, own_code), 0) + 1
        if own_code in BAD_TYPES or own_code.startswith(("QU", "TR")):
            return "skip", None
    # kvalifikacije, treningi in poskusne serije niso tekme za uvrstitve
    ti = head.index(title)
    if any(QUAL_RE.search(l) for l in head[ti:ti + 3] if len(l) < 90):
        return "skip", None
    is_team = bool(TEAM_RE.search(title)) or title.startswith("Mixed") or "Relay" in title
    gender = "M" if title.startswith("Men") else ("X" if title.startswith(("Mixed", "Team")) else "Ž")
    disc = None
    for key, sl in (DISC_CC if cfg["code"] == "CC" else DISC_SB if cfg["code"] == "SB" else DISC_TM if cfg["code"] == "TM" else DISC_FS if cfg["code"] == "FS" else DISC):
        if key.lower() in title.lower():
            disc = sl
            break
    if disc is None and cfg["code"] == "CC":
        m = re.search(r"(\d+(?:[.,]\d+)?)\s*km", title, re.I)
        disc = f"{m.group(1).replace(',', '.')} km" if m else None  # npr. 10 km, 15 km (tehnika ni del discipline)
    if disc is None:
        disc = re.sub(r"^(Men|Women|Ladies)['’]?s?\s*", "", title).strip() or title

    if is_team:
        # ekipna tekma: vsak slovenski clan dobi mesto svoje ekipe (kot na strani sportnika na FIS)
        if not has_rank_header:
            return "empty", None
        tres = team_result(soup, extra_names)
        for x in TEAM_EXTRA.get(f"{cfg['code']}:{raceid}", []):  # clan ekipe, ki ga FIS vodi pri sportniku, a ni na strani tekme
            if tres is not None and all(y["id"] != x["id"] for y in tres):
                tres.append(dict(x, r=next((y["r"] for y in tres), x["r"])))
        if tres is None:
            return "empty", None  # brez tabele: odpovedana tekma
        race = {
            "id": f"{cfg['code'].lower()}-{raceid}", "fis": int(raceid), "d": date,
            "place": re.sub(r"\s+", " ", place), "sport": cfg["label"], "disc": disc, "g": gender,
            "t": "ekipno", "res": sorted(tres, key=lambda x: x["r"]),
        }
        if cat == "GP":
            race["summer"] = True
        elif champ:
            race["c"] = cat
        if not HIST_MODE and cfg["code"] == "CC" and race["res"] and (champ or "Team Sprint" in title or "Relay" in title):
            v = cc_verified(race, cat, raceid)
            if v is None:
                return "fail", None
            if not v:
                return "skip", None
        return "ok", race

    ranked, stopped, stop_txt = [], False, ""
    for node in soup.descendants:
        if isinstance(node, NavigableString):
            s = str(node).strip()
            if s and ranked and (not stopped or cfg["code"] == "SB") and node.find_parent("a") is None and STOP_RE.match(s):
                stopped = True
                stop_txt = s
            continue
        if isinstance(node, Tag) and node.name == "a":
            href = node.get("href", "")
            if "athlete-biography" not in href:
                continue
            row = parse_row(node.get_text(" ", strip=True), href, lenient=(cfg["code"] == "SB"))
            if row and stopped and cfg["code"] == "SB":
                # deskanje: pod razdelki 'Did not finish / Disqualified / Did not start' FIS pri nekaterih tekmah navede tudi prave
                # uvrstitve (rang, FIS koda, brez startne st.), pri drugih pa gre za DNS. Razlocimo jih na strani sportnika (spodaj).
                if row["nums"] == 2 and row["rank"] <= 30 and all(y["cid"] != row["cid"] for y in ranked):
                    row["unv"] = True
                else:
                    row = None
            elif row and stopped:
                # teki (npr. TdS sprint): FIS za razdelkom 'Did not qualify' navede se vrstice z mestom do 30
                # (rang, startna st., FIS koda); vrstice DNS/DNF imajo samo startno st. in kodo, torej < 3 vodilne stevilke
                if not (cfg["code"] == "CC" and row.get("nums", 0) >= 3 and row["rank"] <= 30):
                    row = None
            if row:
                ranked.append(row)
    if len(ranked) < 5:
        return "empty", None
    if is_startlist and champ:
        return "empty", None
    if is_startlist:
        # Na strani je samo startna lista: prave uvrstitve pridejo s strani posameznega sportnika (fill_from_athletes)
        slo, seen_c = [], set()
        for r in ranked:
            if r["nat"] == "SLO" and r["cid"] and r["cid"] not in seen_c:
                seen_c.add(r["cid"])
                slo.append({"cid": r["cid"], "name": fix_name(r["name"], r["cid"], extra_names)})
        stub = {
            "id": f"{cfg['code'].lower()}-{raceid}", "fis": int(raceid), "d": date,
            "place": re.sub(r"\s+", " ", place), "sport": cfg["label"], "disc": disc, "g": gender,
            "t": "posamicno", "res": [], "_slo": slo, "_sec": cfg["code"], "_cat": cat,
        }
        if cat == "GP":
            stub["summer"] = True
        return "startlist", stub
    res = []
    for r in ranked:
        if HIST_MODE:
            if r["rank"] <= 10:
                hn = hist_match_name(r["name"], r["nat"], r["cid"], cfg["label"])
                if hn:
                    item = {"n": hn, "r": r["rank"]}
                    if r["cid"]:
                        item["id"] = int(r["cid"])
                    if all(y.get("id") != item.get("id") or "id" not in item for y in res):
                        res.append(item)
            continue
        if r["rank"] <= 30 and r["nat"] in ("JUG", "YUG") and r["cid"] not in EXTRA_SLO:
            log(f"  JUG/YUG v top 30: {r['name']} (competitorid {r['cid']}) {r['rank']}. mesto, {date} {place} - ni steto")
        if cfg["code"] == "CC" and any(y.get("id") == int(r["cid"] or 0) for y in res):
            continue  # ista oseba dvakrat (npr. razdelek za 'Did not qualify')
        if (r["nat"] == "SLO" or r["cid"] in EXTRA_SLO or (cfg["code"] == "SB" and r["nat"] == "" and r["cid"] in SB_NONAT_SLO) or (cfg["code"] == "CC" and date < EXTRA_SLO_CC.get(r["cid"], "0000"))) and r["rank"] <= 30:
            if r.get("unv") or cfg["code"] in ("TM", "FS", "NK"):
                # telemark/freestyle: na strani prireditve so skupaj svetovni pokal in mladinski SP (iste strani, isti naslovi),
                # zato vsako slovensko uvrstitev potrdimo na strani sportnika v isti kategoriji (juniorske tekme tam niso)
                ar = athlete_results(cfg["code"], str(r["cid"]), season_code_of(date), cat)
                if ar is None and cfg["code"] in ("TM", "FS", "NK") and not r.get("unv"):
                    pass  # strani sportnika ni bilo mogoce brati - uvrstitev ostane, preverjanje jo bo po potrebi javilo
                else:
                    prow = ar.get(str(raceid)) if ar else None
                    if not (prow and prow["pos"].isdigit() and int(prow["pos"]) == r["rank"]):
                        continue
            item = {"n": fix_name(r["name"], r["cid"], extra_names), "r": r["rank"]}
            if r["cid"]:
                item["id"] = int(r["cid"])
            res.append(item)
    for x in INDIV_EXTRA.get(f"{cfg['code']}:{raceid}", []):  # uvrstitev, ki jo FIS vodi pri sportniku, a je na strani tekme ni mogoce brati
        if all(y.get("id") != x["id"] for y in res):
            res.append(dict(x))
    race = {
        "id": f"{cfg['code'].lower()}-{raceid}",
        "fis": int(raceid),
        "d": date,
        "place": re.sub(r"\s+", " ", place),
        "sport": cfg["label"],
        "disc": disc,
        "g": gender,
        "t": "posamicno",
        "res": sorted(res, key=lambda x: x["r"]),
    }
    if cat == "GP":
        race["summer"] = True
    elif champ:
        race["c"] = cat
    if not HIST_MODE and cfg["code"] == "CC" and champ and race["res"]:
        v = cc_verified(race, cat, raceid)
        if v is None:
            return "fail", None
        if not v:
            return "skip", None
    return "ok", race





ATH_CACHE = {}
FORCE_SEEN = False  # --force-current: tekoca sezona znova prebere tudi ze obdelane tekme
SKIPPED_SEEN = 0
TEAMS_DONE = None  # mnozica kljucev, ki so ze bili ponovno obdelani v nacinu --teams


def cc_verified(race, cat, raceid):
    """Teki: strani z istim naslovom imajo polfinale/kvalifikacije (TSPSF, TSPQ) ali tekme, ki niso prvenstvo (oznaka FIS).
    Stran je tekma za uvrstitve le, ce jo ima slovenski clan na svoji strani FIS v pravi kategoriji (WC/WSC/OWG) z istim mestom.
    Vrne True/False, None ce strani sportnika ni mogoce prebrati."""
    season = season_code_of(race["d"])
    unreadable = False
    for x in race["res"]:
        if not x.get("id"):
            continue
        ar = athlete_results("CC", str(x["id"]), season, cat)
        if ar is None:
            unreadable = True
            continue
        row = ar.get(str(raceid))
        if row and row["pos"].isdigit():
            return True
    return None if unreadable else False


def season_code_of(date):
    y, m = int(date[:4]), int(date[5:7])
    return y + 1 if m >= 7 else y


ATH_ROW_RE = re.compile(
    r"^(?P<date>\d{2}-\d{2}-\d{4})\s+(?P<place>.+?)\s+(?P<nat>[A-Z]{3})\s+(?P<cat>World Cup|Grand Prix)\s+"
    r"(?P<disc>.+?)\s+(?P<pos>\d{1,3}|(?:DNF|DNS|DSQ|DNQ|NPS|DQ|PEN|LAP)\d?)(?:\s+[\d.\-]+)*\s*$")


POS_RE = re.compile(r"^(\d{1,3}(?: \(\d{1,3}\))?|(?:DNF|DNS|DSQ|DNQ|NPS|DQ|PEN|LAP)\d?)$")
CAT_NAMES = {"World Cup": "WC", "Grand Prix": "GP"}


def athlete_row_cells(html):
    """Stran sportnika (type=result): {raceid: [celice vrstice]}. FIS zavije vrstico v eno povezavo (...&raceid=N)."""
    soup = BeautifulSoup(html, "lxml") if _has_lxml() else BeautifulSoup(html, "html.parser")
    groups, order = {}, []
    for a in soup.find_all("a", href=True):
        rid = parse_qs(urlparse(a["href"]).query).get("raceid", [None])[0]
        if not rid:
            continue
        if rid not in groups:
            groups[rid] = []
            order.append(rid)
        groups[rid].extend(c.strip() for c in a.get_text("\n", strip=True).split("\n") if c.strip())
    return {rid: groups[rid] for rid in order}


def parse_athlete_results(html):
    """Vrne {raceid: {"pos", "disc", "date", "cat", "code"}} samo za vrstice World Cup / Grand Prix.
    FIS izpise vrstico z dvojnimi celicami: [datum, kraj, kraj, disciplina, drzava, KODA, KODA, IME KATEGORIJE,
    disciplina, UVRSTITEV, FIS tocke, tocke pokala]; uvrstitev je torej dve celici za imenom kategorije."""
    out = {}
    for rid, cells in athlete_row_cells(html).items():
        if not cells or not re.fullmatch(r"\d{2}-\d{2}-\d{4}", cells[0]):
            continue
        i = next((j for j, c in enumerate(cells) if c in CAT_NAMES), None)
        if i is None:
            # druge kategorije (OWG, WSC ...): ime kategorije stoji za dvema enakima kodama tekme ('OWG', 'OWG', 'Olympic Winter Games')
            i = next((j + 2 for j in range(4, len(cells) - 4)
                      if cells[j] == cells[j + 1] and re.fullmatch(r"[A-Z]{2,5}", cells[j]) and not POS_RE.match(cells[j])), None)
        if i is not None and i >= 1 and i + 2 < len(cells) and POS_RE.match(cells[i + 2]):
            out[rid] = {"date": cells[0], "cat": cells[i], "code": cells[i - 1], "disc": cells[i + 1], "pos": cells[i + 2].split()[0],
                        "place": cells[1] if len(cells) > 1 else "", "nat": next((c for c in cells[2:6] if re.fullmatch(r"[A-Z]{3}", c)), "")}
            continue
        # drugi zapis (vrstica kot eno besedilo: 'datum kraj DRZ World Cup disciplina uvrstitev ...')
        m = ATH_ROW_RE.match(re.sub(r"\s+", " ", " ".join(cells)).strip())
        if m:
            out[rid] = {"date": m.group("date"), "cat": m.group("cat"), "code": "WC" if m.group("cat") == "World Cup" else "GP",
                        "disc": m.group("disc"), "pos": m.group("pos")}
    return out


def athlete_results(sec, cid, season, cat):
    """Uvrstitve sportnika v sezoni (kategorija WC/GP) -> {raceid: polozaj} ali None, ce strani ni bilo mogoce prebrati."""
    key = (sec, cid, season, cat)
    if key in ATH_CACHE:
        return ATH_CACHE[key]
    result = None
    for extra in (f"&categorycode={cat}&sort=&place=&disciplinecode=&position=&limit=100", ""):
        html = get(f"{BASE}/DB/general/athlete-biography.html?sectorcode={sec}&seasoncode={season}"
                   f"&competitorid={cid}&type=result{extra}")
        if html:
            result = parse_athlete_results(html)
            if cat in ("WC", "GP"):
                want = "World Cup" if cat == "WC" else "Grand Prix"
                result = {k: v for k, v in result.items() if want.lower() in v["cat"].lower()}
            else:
                result = {k: v for k, v in result.items() if v["code"] == cat}
            if result:
                break
    if not result:
        log(f"  OPOZORILO: stran sportnika {sec}:{cid} sezona {season} ({cat}) nima prebranih vrstic")
    ATH_CACHE[key] = result
    return result


def fill_from_athletes(stub):
    """Iz strani slovenskih tekmovalcev s startne liste prebere prave uvrstitve. Vrne (tekma, popolno)."""
    season = season_code_of(stub["d"])
    res, complete = [], True
    for a in stub["_slo"]:
        ar = athlete_results(stub["_sec"], a["cid"], season, stub["_cat"])
        if ar is None:
            complete = False
            continue
        row = ar.get(str(stub["fis"]))
        pos = row["pos"] if row else None
        if pos and pos.isdigit() and int(pos) <= 30:
            res.append({"n": a["name"], "r": int(pos), "id": int(a["cid"])})
    race = {k: v for k, v in stub.items() if not k.startswith("_")}
    race["res"] = sorted(res, key=lambda x: x["r"])
    return race, complete


def refilter(races, state, extra_names, deadline):
    """Ponovno preveri ze shranjene tekme (brez novega zbiranja) in odstrani tiste, ki jih filter zdaj zavrne."""
    by_label = {cfg["label"]: (k, cfg) for k, cfg in SPORTS.items()}
    done = set(state.setdefault("refiltered", []))
    removed = 0
    todo = [r for r in races.values() if r["id"] not in done and r["sport"] in by_label]
    log(f"Ponovni pregled: {len(todo)} tekem")
    for i, r in enumerate(sorted(todo, key=lambda r: r["d"])):
        if time.time() > deadline:
            log("Casovna omejitev: ponovni pregled se nadaljuje ob naslednjem zagonu.")
            return False, removed
        sk, cfg = by_label[r["sport"]]
        cat = r.get("c") or ("GP" if r.get("summer") else "WC")
        url = f"{BASE}/DB/general/results.html?sectorcode={cfg['code']}&raceid={r['fis']}"
        html = get(url)
        if not html:
            continue
        status, _ = parse_race(html, sk, r["fis"], extra_names, cat)
        if status == "startlist":
            races.pop(r["id"], None)
            state["seen"].pop(f"{cfg['code']}:{r['fis']}", None)
            removed += 1
            log(f"  startna lista (bo dopolnjena): {r['d']} {r['place']} {r['disc']} {r['g']} (fis {r['fis']})")
        elif status == "skip":
            races.pop(r["id"], None)
            state["seen"][f"{cfg['code']}:{r['fis']}"] = "skip"
            removed += 1
            log(f"  odstranjena: {r['d']} {r['place']} {r['disc']} {r['g']} (fis {r['fis']})")
        done.add(r["id"])
        state["refiltered"] = sorted(done)
        if len(done) >= 100 and removed / len(done) > 0.30:
            raise SystemExit(f"PREKINJENO: filter je odstranil {removed} od {len(done)} tekem (>30 %). Podatki NISO spremenjeni.")
    return True, removed


def _probe_team_race(sec, item, rid):
    html = get(f"{BASE}/DB/general/results.html?sectorcode={sec}&raceid={rid}")
    if not html:
        return
    soup = BeautifulSoup(html, "html.parser")
    anchors = [(a.get_text(" ", strip=True)[:90], a["href"][-60:]) for a in soup.find_all("a", href=True)
               if "athlete-biography" in a["href"]]
    log(f"EKIPE2 {item}: sidrov z athlete-biography: {len(anchors)}; prvih 6: {anchors[:6]}")
    lines = [l for l in soup.get_text("\n", strip=True).split("\n") if l]
    log(f"EKIPE2 {item}: 'Rank' v strani: {any(l.strip().lower() == 'rank' for l in lines)}, vrstic {len(lines)}")
    i0 = next((i for i, l in enumerate(lines) if l.strip().lower() == "rank"), 0)
    log(f"EKIPE2 {item} TABELA: {lines[i0:i0 + 40]}")
    node = soup.find(string=re.compile(r"SLOVENIA", re.I))
    if node:
        par = node.parent
        for _ in range(3):
            if par.parent is not None and par.parent.name not in ("body", "html"):
                par = par.parent
        log(f"EKIPE2 {item} HTML ekipe SLO: {str(par)[:1600]}")
    allA = [a for a in soup.find_all("a", href=True) if "athlete-biography" in a["href"]]
    si = next((i for i, a in enumerate(allA) if "SLOVENIA" in a.get_text(" ", strip=True).upper()
               and not a.get_text(" ", strip=True)[:1].isdigit() is False), None)
    if si is not None:
        log(f"EKIPE2 {item} SLO SIDRA OD ZAPISA EKIPE: {[(a.get_text(' ', strip=True)[:80], a['href'][-45:]) for a in allA[si:si + 9]]}")
        log(f"EKIPE2 {item} SLO HTML clana: {str(allA[si + 1])[:1200] if si + 1 < len(allA) else '-'}")
    log(f"EKIPE2 {item} team_result: {team_result(soup, {})}")
    mem = next((a for a in soup.find_all("a", href=True) if "athlete-biography" in a["href"]), None)
    if mem:
        log(f"EKIPE2 {item} prvi sidro HTML: {str(mem.parent)[:900]}")
        cid = parse_qs(urlparse(mem['href']).query).get("competitorid", [None])[0]
        dm = re.search(r"([A-Z][a-z]+ \d{1,2}, \d{4})", " ".join(lines[:90]))
        if cid and dm:
            d = datetime.datetime.strptime(dm.group(1), "%B %d, %Y").date()
            season = season_code_of(d.isoformat())
            ah = get(f"{BASE}/DB/general/athlete-biography.html?sectorcode={sec}&seasoncode={season}&competitorid={cid}"
                     f"&type=result&categorycode=WC&sort=&place=&disciplinecode=&position=&limit=100")
            if ah:
                cells = athlete_row_cells(ah)
                log(f"EKIPE2 {item} athlete {cid} season {season}: vrstica raceid {rid}: {cells.get(str(rid)) or cells.get(rid)}")
                log(f"EKIPE2 {item} athlete {cid}: raceid-ji: {list(cells)[:12]}")


def probe_team2(spec):
    """JP:7460 -> zgradba HTML ekipne tekme (raceid); AL:S2023 -> ekipni naslovi sezone in zgradba prve ekipne tekme."""
    for item in spec.split(","):
        item = item.strip()
        sec, _, rest = item.partition(":")
        sk = next((k for k, c in SPORTS.items() if c["code"] == sec), None)
        if not sk:
            continue
        cfg = SPORTS[sk]
        if not rest.startswith("S"):
            _probe_team_race(sec, item, rest)
            continue
        season = rest[1:]
        html = get(f"{BASE}/DB/{cfg['path']}/calendar-results.html?sectorcode={sec}&seasoncode={season}&categorycode=WC")
        done = False
        for eid, eurl in (parse_calendar(html, "WC") if html else []):
            ehtml = get(eurl)
            for rid, rurl in (parse_event(ehtml, sec) if ehtml else []):
                rhtml = get(rurl)
                if not rhtml:
                    continue
                lines = [l for l in BeautifulSoup(rhtml, "html.parser").get_text("\n", strip=True).split("\n") if l][:90]
                title = next((l for l in lines if TITLE_RE.match(l) and len(l) < 90), "")
                if re.search(r"Team|Relay", title) and not done:
                    log(f"ALTEAM {item} raceid={rid} {title}")
                    _probe_team_race(sec, f"{sec}:{rid}", rid)
                    done = True


def probe_find(spec):
    """SEKTOR:raceid[:competitorid] - izpise vse povezave na sportnika, ekipe in razclenjene slovenske clane."""
    for item in [x.strip() for x in spec.split(",") if x.strip()]:
        parts = item.split(":")
        sec, rid = parts[0], parts[1]
        cid = parts[2] if len(parts) > 2 else None
        html = get(f"{BASE}/DB/general/results.html?sectorcode={sec}&raceid={rid}")
        if not html:
            log(f"FIND {item}: ni dosegljiva")
            continue
        soup = BeautifulSoup(html, "html.parser")
        lines = [l for l in soup.get_text("\n", strip=True).split("\n") if l][:6]
        log(f"FIND {item}: glava {lines}")
        teams, persons = parse_team_page(soup)
        log(f"FIND {item}: ekip {len(teams)}: " + "; ".join(f"{t['rank']} {t['nat']} clanov {len(t['members'])}" for t in teams if t['nat'] == 'SLO'))
        log(f"FIND {item}: team_result {team_result(soup, {})}")
        for a in soup.find_all("a", href=True):
            if "athlete-biography" not in a["href"]:
                continue
            q = parse_qs(urlparse(a["href"]).query).get("competitorid", [None])[0]
            t = a.get_text(" ", strip=True)
            if (cid and q == cid) or (not cid and (" SLO" in t or "SLOVENIA" in t.upper())):
                log(f"FIND {item}: [{q}] {t}")



IBU_API = "https://biathlonresults.com/modules/sportapi/api"


IBU_KEY = None
KEY_RE = re.compile(r"""ApiKey\s*=\s*["']([0-9a-fA-F-]{36})["']""")
SCRIPT_SRC_RE = re.compile(r"""<script[^>]*\ssrc=["']?([^"'\s>]+\.js)""", re.I)


def ibu_find_key(verbose=False):
    """Javni kljuc, ki ga biathlonresults.com vgradi v zacetno stran (window.ApiKey = '<uuid>'): glava 'apikey'."""
    env = os.environ.get("IBU_API_KEY") or os.environ.get("BIATHLONRESULTS_API_KEY")
    if env:
        return env
    base = "https://biathlonresults.com/"
    html = get(base)
    if not html:
        return None
    m = KEY_RE.search(html)
    if m:
        if verbose:
            log("IBU kljuc najden v HTML strani")
        return m.group(1)
    srcs = SCRIPT_SRC_RE.findall(html)
    # najprej programi aplikacije, potem tuji (vendor)
    srcs = [u for _, u in sorted(enumerate(srcs), key=lambda iu: ("vendor" in iu[1].lower() or "polyfill" in iu[1].lower(), iu[0]))]
    seen = []
    for src in srcs[:40]:
        url = urljoin(base, src)
        txt = get(url)
        seen.append(url)
        if not txt:
            continue
        m = KEY_RE.search(txt)
        if m:
            if verbose:
                log(f"IBU kljuc najden v {url}")
            return m.group(1)
    if verbose:
        log(f"IBU kljuca nisem nasel; skript na strani: {len(srcs)}; pregledanih: {seen}")
        for hit in re.finditer(r"api[-_ ]?key", html, re.I):
            log(f"IBU namig v HTML: ...{html[max(0, hit.start() - 80):hit.end() + 120]!r}")
            break
    return None


def ibu_json(path, retry=True):
    global IBU_KEY
    if IBU_KEY is None:
        IBU_KEY = ibu_find_key() or ""
    try:
        r = _session.get(f"{IBU_API}/{path}", headers={"apikey": IBU_KEY} if IBU_KEY else {}, timeout=40)
        time.sleep(DELAY)
    except requests.RequestException as e:
        log(f"IBU napaka {e} za {path}")
        return None
    if r.status_code == 401 and retry:
        IBU_KEY = ibu_find_key() or ""
        return ibu_json(path, retry=False)
    if r.status_code != 200:
        log(f"  IBU HTTP {r.status_code} za {path}")
        return None
    try:
        return r.json()
    except ValueError:
        log(f"IBU: neveljaven JSON za {path}: {r.text[:200]!r}")
        return None


# ----------------------------------------------------------------- biatlon (IBU: svetovni pokal, svetovna prvenstva, olimpijske igre)
BIATHLON = "Biatlon"
IBU_EVENT_RE = re.compile(r"^BT\d{4}SWRL(CP\d{2}|CH..|OG__)$")
IBU_DISC = {"SP": "Šprint", "PU": "Zasledovanje", "IN": "Individualna", "SI": "Kratka individualna", "MS": "Skupinski start",
            "RL": "Štafeta", "SR": "Enojna mešana štafeta", "TM": "Ekipna tekma"}
IBU_TEAM_DISC = {"RL", "SR", "TM"}
IBU_GENDER = {"SM": "M", "SW": "Ž", "MX": "X"}


def ibu_season_id(code):
    """Koda sezone FIS (koncno leto) -> IBU SeasonId, npr. 2026 -> '2526', 1993 -> '9293'."""
    return f"{(code - 1) % 100:02d}{code % 100:02d}"


def ibu_cat(event_id):
    tag = event_id[len("BT0000SWRL"):]
    return "OWG" if tag.startswith("OG") else ("WSC" if tag.startswith("CH") else "WC")


def ibu_local_date(comp):
    """Datum tekme po krajevnem casu (StartTime je v UTC, LocalUTCOffset v urah)."""
    st = comp.get("StartTime") or ""
    try:
        dt = datetime.datetime.fromisoformat(st.replace("Z", ""))
        if st.endswith("Z"):
            dt += datetime.timedelta(hours=float(comp.get("LocalUTCOffset") or 0))
        return dt.date().isoformat()
    except ValueError:
        return st[:10]


def ibu_race_date(event, comp):
    """Datum tekme; ce je IBU-jev datum izven trajanja dogodka (pri starih sezonah je pogosto 1. 1.), vzamemo zacetek dogodka."""
    d = ibu_local_date(comp)
    start, end = (event.get("StartDate") or "")[:10], (event.get("EndDate") or "")[:10]
    try:
        lo = datetime.date.fromisoformat(start) - datetime.timedelta(days=2)
        hi = datetime.date.fromisoformat(end or start) + datetime.timedelta(days=2)
        if not (lo <= datetime.date.fromisoformat(d) <= hi):
            return start
    except ValueError:
        pass
    return d


def ibu_name(row, extra_names):
    fam = " ".join(w.capitalize() if w.isupper() else w for w in (row.get("FamilyName") or "").split())
    fam = re.sub(r"(?<=[-'])([a-z])", lambda m: m.group(1).upper(), fam)
    name = f"{(row.get('GivenName') or '').strip()} {fam}".strip()
    return fix_name(name, row.get("IBUId"), extra_names)


def ibu_id_ok(i):
    """IBU ponekod vpise nadomestni id (BT00000000000000) - takih vrstic ne moremo pripisati osebi."""
    return bool(i) and not re.fullmatch(r"BT0+", i)


def parse_ibu_race(event, comp, res, extra_names):
    """Vrne tekmo v nasi obliki (samo slovenski tekmovalci z mestom do 30) ali None."""
    rows = res.get("Results") or []
    disc_id, cat_id = comp.get("DisciplineId"), comp.get("catId")
    if disc_id not in IBU_DISC or cat_id not in IBU_GENDER:
        return None
    team = disc_id in IBU_TEAM_DISC
    out, seen = [], set()
    if HIST_MODE:
        if team:
            return None
        for r in rows:
            if r.get("IsTeam") or not r.get("IBUId") or r["IBUId"] in seen or not ibu_id_ok(r["IBUId"]):
                continue
            rk = str(r.get("Rank") or "")
            if not rk.isdigit() or int(rk) > 10:
                continue
            hn = hist_match_name(f"{r.get('GivenName') or ''} {r.get('FamilyName') or ''}", r.get("Nat"), r["IBUId"], BIATHLON)
            if hn:
                seen.add(r["IBUId"])
                out.append({"n": hn, "r": int(rk), "id": r["IBUId"]})
    elif team:
        for t in (r for r in rows if r.get("IsTeam") and r.get("Nat") == "SLO"):
            rk = str(t.get("Rank") or "")
            if not rk.isdigit() or int(rk) > 30:
                continue
            for m in rows:
                if m.get("IsTeam") or m.get("Bib") != t.get("Bib") or not m.get("IBUId") or m["IBUId"] in seen:
                    continue
                if not ibu_id_ok(m["IBUId"]):
                    log(f"  OPOZORILO brez IBU id: {m.get('Name')} v {comp['RaceId']} (mesto {rk})")
                    continue
                seen.add(m["IBUId"])
                out.append({"n": ibu_name(m, extra_names), "r": int(rk), "id": m["IBUId"]})
    else:
        for r in rows:
            if r.get("IsTeam") or r.get("Nat") != "SLO" or not r.get("IBUId") or r["IBUId"] in seen:
                continue
            rk = str(r.get("Rank") or "")
            if not rk.isdigit() or int(rk) > 30:
                continue
            if not ibu_id_ok(r["IBUId"]):
                log(f"  OPOZORILO brez IBU id: {r.get('Name')} v {comp['RaceId']} (mesto {rk})")
                continue
            seen.add(r["IBUId"])
            out.append({"n": ibu_name(r, extra_names), "r": int(rk), "id": r["IBUId"]})
    disc = IBU_DISC[disc_id]
    if cat_id == "MX" and disc_id == "RL":
        disc = "Mešana štafeta"
    nat = (event.get("Nat") or "").strip()
    place = (event.get("ShortDescription") or event.get("Description") or "").strip()
    race = {"id": f"bt-{comp['RaceId']}", "ibu": comp["RaceId"], "d": ibu_race_date(event, comp),
            "place": f"{place} ({nat})" if nat else place, "sport": BIATHLON, "disc": disc, "g": IBU_GENDER[cat_id],
            "t": "ekipno" if team else "posamicno", "res": sorted(out, key=lambda x: (x["r"], x["n"]))}
    c = ibu_cat(event["EventId"])
    if c != "WC":
        race["c"] = c
    return race


def process_biathlon(code, races, state, extra_names, deadline, finished, label):
    """Zbere tekme IBU (svetovni pokal, svetovno prvenstvo, olimpijske igre) ene sezone. Vrne: popolno | delno | v teku | None."""
    events = ibu_json(f"Events?SeasonId={ibu_season_id(code)}&Level=1")
    if events is None:
        log(f"{label} {BIATHLON}: dogodki niso dosegljivi")
        return "delno"
    events = [e for e in events if IBU_EVENT_RE.match(e.get("EventId", ""))]
    log(f"{label} {BIATHLON} (IBU): {len(events)} dogodkov")
    failures = 0
    today_iso = datetime.date.today().isoformat()
    for e in sorted(events, key=lambda e: e.get("StartDate", "")):
        if (e.get("StartDate") or "")[:10] > today_iso:
            continue
        comps = ibu_json(f"Competitions?EventId={e['EventId']}")
        if comps is None:
            failures += 1
            continue
        for comp in comps:
            if time.time() > deadline:
                return None
            key = f"BT:{comp['RaceId']}"
            if state["seen"].get(key) in ("ok", "skip"):
                continue
            if ibu_race_date(e, comp) > today_iso:
                continue
            res = ibu_json(f"Results?RaceId={comp['RaceId']}")
            if res is None:
                failures += 1
                continue
            if not res.get("IsResult") or not (res.get("Results") or []):
                if finished:
                    state["seen"][key] = "skip"
                continue
            race = parse_ibu_race(e, comp, res, extra_names)
            if race is None:
                state["seen"][key] = "skip"
                continue
            if race["res"]:
                races[race["id"]] = race
            state["seen"][key] = "ok"
            log(f"  {race['d']} {race['place']} {race['disc']} {race['g']}"
                f"{' (' + race['c'] + ')' if race.get('c') else ''}: "
                f"{', '.join(str(x['r']) + '. ' + x['n'] for x in race['res']) or '-'}")
    if not finished:
        return "v teku"
    return "popolno" if failures == 0 else "delno"


def list_names(races):
    """Izpise vsa razlicna imena slovenskih tekmovalcev (za popravke sumnikov v data/names.json)."""
    from collections import defaultdict
    by = defaultdict(lambda: {"sports": set(), "n": 0, "first": "9999", "last": "0000"})
    for r in races.values():
        for x in r["res"]:
            k = (str(x.get("id", "")), x["n"])
            e = by[k]
            e["sports"].add(r["sport"][:4])
            e["n"] += 1
            e["first"], e["last"] = min(e["first"], r["d"][:4]), max(e["last"], r["d"][:4])
    rows = sorted(by.items(), key=lambda kv: kv[0][1].split()[-1] + kv[0][1])
    lines = [f"{k[0]}|{k[1]}|{'/'.join(sorted(e['sports']))}|{e['first']}-{e['last']}|{e['n']}" for k, e in rows]
    (DATA / "imena.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    log(f"SEZNAM IMEN: {len(lines)} (id|ime|sport|leta|tekem)")
    for l in lines:
        log("IME " + l)


def probe_ibu(spec):
    """Zgradba IBU API: sezone (npr. 2526,2425,0506,9293). Izpise vse dogodke (Level 1..4), tekme prvega dogodka
    svetovnega pokala in prvenstva (OWG/WCH), rezultate in slovenske vrstice."""
    global IBU_KEY
    key = ibu_find_key(verbose=True)
    log(f"IBU kljuc: {'najden (' + str(len(key)) + ' znakov)' if key else 'NI NAJDEN'}")
    IBU_KEY = key or ""
    for season in [x.strip() for x in spec.split(",") if x.strip()]:
        picked = []
        for level in (1, 2, 3, 4):
            ev = ibu_json(f"Events?SeasonId={season}&Level={level}")
            if not ev:
                log(f"IBU {season} Level {level}: ni dogodkov")
                continue
            log(f"IBU {season} Level {level}: dogodkov {len(ev)}; polja: {sorted(ev[0].keys())}")
            for e in ev:
                log(f"IBU {season} L{level} dogodek: {e.get('EventId')} | {e.get('Description')} | {e.get('ShortDescription')} | "
                    f"{str(e.get('StartDate'))[:10]} | {e.get('Organizer')} | {e.get('Level')}")
            if level == 1:
                picked.append(ev[0])
                picked += [e for e in ev[1:] if re.search(r"champ|olymp|world ch", (e.get("Description") or "") + (e.get("ShortDescription") or ""), re.I)][:2]
        for e in picked:
            comps = ibu_json(f"Competitions?EventId={e['EventId']}")
            if not comps:
                continue
            log(f"IBU {season} {e['EventId']} tekem: {len(comps)}; polja: {sorted(comps[0].keys())}")
            for c in comps:
                log(f"IBU {season} tekma: {json.dumps(c, ensure_ascii=False)[:420]}")
            for c in comps[:3]:
                res = ibu_json(f"Results?RaceId={c['RaceId']}")
                if not res:
                    continue
                rows = res.get("Results") if isinstance(res, dict) else res
                log(f"IBU {season} {c['RaceId']}: kljuci {sorted(res.keys()) if isinstance(res, dict) else 'seznam'}; vrstic {len(rows or [])}")
                for r in (rows or [])[:2]:
                    log(f"IBU {season} {c['RaceId']} vrstica: {json.dumps(r, ensure_ascii=False)[:700]}")
                for r in rows or []:
                    if r.get("Nat") == "SLO":
                        log(f"IBU {season} {c['RaceId']} SLO: {json.dumps(r, ensure_ascii=False)[:500]}")


def probe_cat(spec):
    """Izpise dogodke in tekme drugih kategorij (OWG, WSC, ...): SEKTOR:SEZONA:KATEGORIJA, npr. JP:2022:OWG"""
    for item in [x.strip() for x in spec.split(",") if x.strip()]:
        sec, season, cat = item.split(":")
        path = next((c["path"] for c in SPORTS.values() if c["code"] == sec), None) or {"PAL": "para-snowsports/para-alpine", "PCC": "para-snowsports/para-cross-country"}.get(sec, "general")
        url = (f"{BASE}/DB/{path}/calendar-results.html?sectorcode={sec}&seasoncode={season}&categorycode={cat}")
        html = get(url)
        if not html or "eventid=" not in html:
            for alt in CAL_PATHS_FALLBACK:
                h2 = get(url.replace(f"/DB/{path}/", f"/DB/{alt}/"))
                if h2 and "eventid=" in h2:
                    log(f"KAT {item}: koledar najden na poti /DB/{alt}/")
                    html = h2
                    break
        if not html:
            log(f"KAT {item}: koledar ni dosegljiv")
            continue
        soup = BeautifulSoup(html, "html.parser")
        evs = {}
        for a in soup.find_all("a", href=True):
            if "event-details" in a["href"] and "eventid=" in a["href"]:
                eid = parse_qs(urlparse(a["href"]).query).get("eventid", [None])[0]
                e = evs.setdefault(eid, {"url": urljoin(BASE, a["href"]), "t": []})
                e["t"].append(a.get_text(" ", strip=True)[:50])
        log(f"KAT {item}: dogodkov {len(evs)}")
        for eid, e in evs.items():
            log(f"KAT {item} dogodek {eid}: {' | '.join(e['t'])[:160]}")
            ehtml = get(e["url"])
            if not ehtml:
                continue
            for rid, rurl in parse_event(ehtml, sec):
                rh = get(rurl)
                if not rh:
                    continue
                sp = BeautifulSoup(rh, "html.parser")
                lines = [l for l in sp.get_text("\n", strip=True).split("\n") if l]
                head = lines[:90]
                title = next((l for l in head if TITLE_RE.match(l) and len(l) < 90), "?")
                dt = next((l for l in head if DATE_RE.match(l)), "?")
                codes = [m.group(1) for m in TYPE_RE.finditer(" ".join(head))]
                has_rank = any(l.strip().lower() == "rank" for l in lines)
                slo = []
                if TEAM_RE.search(title) or title.startswith("Mixed") or "Relay" in title:
                    tr = team_result(sp, {})
                    slo = [f"{x['r']}. {x['n']}" for x in (tr or [])]
                else:
                    for a in sp.find_all("a", href=True):
                        if "athlete-biography" in a["href"]:
                            row = parse_row(a.get_text(" ", strip=True), a["href"])
                            if row and row["nat"] == "SLO" and row["rank"] <= 30:
                                slo.append(f"{row['rank']}. {row['name']}")
                log(f"KAT {item} race {rid}: {dt} | {title} | kode {codes[:4]} | rank-glava {has_rank} | SLO: {', '.join(slo) or '-'}")


def probe_team(spec):
    """Izpise ekipne tekme sezone (npr. JP:2026,AL:2026,JP:2024): naslov, datum, raceid, oznako, vrstice SLO in prvih nekaj vrstic tabele."""
    for item in spec.split(","):
        sec, _, season = item.strip().partition(":")
        sk = next((k for k, c in SPORTS.items() if c["code"] == sec), None)
        if not sk:
            continue
        cfg = SPORTS[sk]
        html = get(f"{BASE}/DB/{cfg['path']}/calendar-results.html?sectorcode={sec}&seasoncode={season}&categorycode=WC")
        events = parse_calendar(html, "WC") if html else []
        log(f"EKIPE {item}: {len(events)} dogodkov")
        shown = 0
        for eid, eurl in events:
            ehtml = get(eurl)
            if not ehtml:
                continue
            for rid, rurl in parse_event(ehtml, sec):
                rhtml = get(rurl)
                if not rhtml:
                    continue
                soup = BeautifulSoup(rhtml, "html.parser")
                lines = [l for l in soup.get_text("\n", strip=True).split("\n") if l]
                title = next((l for l in lines[:90] if TITLE_RE.match(l) and len(l) < 90), "")
                if not any(w in title for w in SKIP_WORDS):
                    continue
                h1 = soup.find("h1")
                log(f"EKIPE {item} raceid={rid} {title} | {h1.get_text(' ', strip=True) if h1 else ''}")
                if shown < 4:
                    shown += 1
                    i0 = next((i for i, l in enumerate(lines) if l.strip().lower() == "rank"), 0)
                    log(f"EKIPE {item} {rid} TABELA: {lines[i0:i0 + 45]}")
                    for i, l in enumerate(lines):
                        if l == "SLO":
                            log(f"EKIPE {item} {rid} SLO: {lines[max(0, i - 6):i + 14]}")
                            break


def probe_parse(spec):
    """SEKTOR:raceid[:kategorija] - kaj skripta naredi s to stranjo tekme: glava, seje z oznakami, status razclenitve in rezultat."""
    for item in [x.strip() for x in spec.split(",") if x.strip()]:
        parts = item.split(":")
        sec, rid = parts[0], parts[1]
        cat = parts[2] if len(parts) > 2 else "WC"
        sk = next((k for k, c in SPORTS.items() if c["code"] == sec), None)
        html = get(f"{BASE}/DB/general/results.html?sectorcode={sec}&raceid={rid}")
        if not html or not sk:
            log(f"RAZCLENITEV {item}: ni dosegljiva")
            continue
        soup = BeautifulSoup(html, "html.parser")
        lines = [l for l in soup.get_text("\n", strip=True).split("\n") if l]
        log(f"RAZCLENITEV {item}: glava {lines[:14]}")
        log(f"RAZCLENITEV {item}: seje {[m.group(0)[:90] for m in TYPE_RE.finditer(' '.join(lines[:90]))][:8]}")
        try:
            status, race = parse_race(html, sk, rid, {}, cat)
        except Exception as ex:  # noqa: BLE001
            status, race = f"napaka {ex!r}", None
        log(f"RAZCLENITEV {item}: status={status} tekma={race and {k: race[k] for k in ('d', 'disc', 'g', 't', 'res') if k in race}}")


def probe_ath(spec):
    """SEKTOR:competitorid:sezona[:kategorija] - vse vrstice strani sportnika (celice), da vidimo, kako FIS zapise tekme."""
    for item in [x.strip() for x in spec.split(",") if x.strip()]:
        parts = item.split(":")
        sec, cid, season = parts[0], parts[1], parts[2]
        cat = parts[3] if len(parts) > 3 else ""
        extra = f"&categorycode={cat}&sort=&place=&disciplinecode=&position=&limit=100" if cat else ""
        html = get(f"{BASE}/DB/general/athlete-biography.html?sectorcode={sec}&seasoncode={season}&competitorid={cid}&type=result{extra}")
        if not html:
            log(f"STRAN-SPORTNIKA {item}: ni dosegljiva")
            continue
        cells = athlete_row_cells(html)
        parsed = parse_athlete_results(html)
        log(f"STRAN-SPORTNIKA {item}: vrstic {len(cells)}, razclenjenih {len(parsed)}")
        for rid, c in list(cells.items())[:70]:
            log(f"STRAN-SPORTNIKA {item} raceid={rid} razclenjeno={'da' if rid in parsed else 'NE'} celice={c[:13]}")


def probe_spec(spec):
    """Mesan seznam: PR:CC:4316[:WC] (razclenitev tekme), AT:CC:64404:2019[:WSC] (stran sportnika), PF:CC:33935 (ekipa/clani), PC:CC:2014:OWG (dogodki)."""
    for item in [x.strip() for x in spec.split(",") if x.strip()]:
        kind, _, rest = item.partition(":")
        {"PR": probe_parse, "AT": probe_ath, "PF": probe_find, "PC": probe_cat, "PT": probe_team2}.get(kind.upper(), lambda r: log(f"neznana vrsta {kind}"))(rest)


def probe(spec):
    """Samo bere: za izbrane tekme izpise vse vrstice 'datum - naslov | oznaka' (brez sprememb podatkov)."""
    by_code = {cfg["code"]: cfg for cfg in SPORTS.values()}
    for item in spec.split(","):
        if item.strip().startswith("ATH:"):
            _, sec, cid, season = item.strip().split(":")
            base = f"{BASE}/DB/general/athlete-biography.html?sectorcode={sec}&competitorid={cid}"
            variants = [
                f"&type=result&seasoncode={season}&categorycode=WC&sort=&place=&disciplinecode=&position=&limit=100",
                f"&type=result&seasoncode={season}&categorycode=WC",
                f"&type=result&seasoncode={season}",
                f"&seasoncode={season}&categorycode=WC&type=result",
                "&type=result",
                f"&type=result&seasoncode={season}&categorycode=WC&sort=",
                f"&type=result&seasoncode={season}&categorycode=GP&sort=&place=&disciplinecode=&position=&limit=100",
                f"&type=result&seasoncode={int(season)-1}&categorycode=GP&sort=&place=&disciplinecode=&position=&limit=100",
                f"&type=result&seasoncode={season}&categorycode=OWG&sort=&place=&disciplinecode=&position=&limit=100",
                f"&type=result&seasoncode={season}&categorycode=WSC&sort=&place=&disciplinecode=&position=&limit=100",
            ]
            for v in variants:
                ahtml = get(base + v)
                if not ahtml:
                    log(f"PREIZKUS {item} [{v}]: stran ni dosegljiva")
                    continue
                asoup = BeautifulSoup(ahtml, "html.parser")
                n_anch = sum(1 for x in asoup.find_all("a", href=True) if "raceid=" in x["href"])
                rows = parse_athlete_results(ahtml)
                raw = list(athlete_row_cells(ahtml).items())[:2]
                log(f"PREIZKUS {item} [{v}] CELICE: {raw}")
                al = [l for l in asoup.get_text("\n", strip=True).split("\n") if l]
                log(f"PREIZKUS {item} [{v}]: dolzina={len(ahtml)} povezav_raceid={n_anch} vrstic_rezultatov={len(rows)} "
                    f"VSE={[(k, x['date'], x['code'], x['disc'], x['pos']) for k, x in rows.items()]} besedilo={al[40:70]}")
            continue
        parts = item.strip().split(":")
        sec, rid = parts[0], parts[1]
        find = parts[2].lower() if len(parts) > 2 else None   # npr. JP:643:zupan -> izpise vrstice z tem imenom
        html = get(f"{BASE}/DB/general/results.html?sectorcode={sec}&raceid={rid}")
        if not html:
            log(f"PREIZKUS {item}: stran ni dosegljiva")
            continue
        soup = BeautifulSoup(html, "lxml") if _has_lxml() else BeautifulSoup(html, "html.parser")
        head = [l for l in soup.get_text("\n", strip=True).split("\n") if l][:90]
        found = [m.group(0) for m in TYPE_RE.finditer(" ".join(head))]
        h1 = soup.find("h1")
        wc = any("world cup" in l.lower() for l in head)
        log(f"PREIZKUS {item}: kraj={h1.get_text(' ', strip=True) if h1 else '?'} | World Cup v glavi={wc} | vrstice={found}")
        # vrstice rezultatov: prvih 5 uvrscenih in vsi slovenski tekmovalci (brez sprememb podatkov)
        allv = [l for l in soup.get_text("\n", strip=True).split("\n") if l]
        try:
            i0 = next(i for i, l in enumerate(allv) if l.lower() in ("rank", "rk"))
        except StopIteration:
            i0 = 0
        log(f"PREIZKUS {item} TABELA: {allv[i0:i0+45]}")
        # povezave na strani, ki bi lahko vsebovale rezultate (pdf, results, raceid, type=)
        hrefs = []
        for a in soup.find_all("a", href=True):
            h = a["href"]
            if any(k in h.lower() for k in ("pdf", "result", "raceid", "type=", "download")):
                t = a.get_text(" ", strip=True)[:40]
                if (t, h) not in hrefs:
                    hrefs.append((t, h))
        log(f"PREIZKUS {item} POVEZAVE: {hrefs[:40]}")
        for variant in (f"&type=result", f"&type=results"):
            vh = get(f"{BASE}/DB/general/results.html?sectorcode={sec}&raceid={rid}{variant}")
            if vh:
                vl = [l for l in BeautifulSoup(vh, "html.parser").get_text("\n", strip=True).split("\n") if l]
                log(f"PREIZKUS {item} INACICA {variant}: rank_glava={any(l.lower()=='rank' for l in vl)} prva_vrstica={vl[:1]}")
        for i, l in enumerate(allv):
            if l == "SLO":
                log(f"PREIZKUS {item} SLO: {allv[max(0,i-5):i+6]}")
            if find and find in l.lower():
                log(f"PREIZKUS {item} NAJDI {find}: {allv[max(0,i-4):i+8]}")
        if find:
            nats = {}
            for l in allv:
                if re.fullmatch(r"[A-Z]{3}", l):
                    nats[l] = nats.get(l, 0) + 1
            log(f"PREIZKUS {item} DRZAVE: {nats}")


_SKIP_PAGE = {}


def page_is_skipped(sec, rid):
    """Ali je stran FIS (sec, raceid) ekipna / skupni sestevek turneje ('Overall Standings'): taksnih ne stejemo."""
    k = (sec, rid)
    if k not in _SKIP_PAGE:
        html = get(f"{BASE}/DB/general/results.html?sectorcode={sec}&raceid={rid}")
        title = ""
        if html:
            soup = BeautifulSoup(html, "html.parser")
            lines = [l for l in soup.get_text("\n", strip=True).split("\n") if l][:90]
            title = next((l for l in lines if TITLE_RE.match(l) and len(l) < 90), "")
        _SKIP_PAGE[k] = bool(title) and any(w in title for w in SKIP_WORDS)
    return _SKIP_PAGE[k]


def diagnose_race(sec, rid, cat, cids):
    """Za neskladje izpise, kaj je na FIS strani tekme in kaj iz nje razbere nasa koda (samo bere)."""
    sport_key = next((k for k, c in SPORTS.items() if c["code"] == sec), None)
    html = get(f"{BASE}/DB/general/results.html?sectorcode={sec}&raceid={rid}")
    if not html or not sport_key:
        log(f"  DIAGNOZA {sec}:{rid}: stran ni dosegljiva")
        return
    soup = BeautifulSoup(html, "lxml") if _has_lxml() else BeautifulSoup(html, "html.parser")
    lines = [l for l in soup.get_text("\n", strip=True).split("\n") if l]
    head = lines[:90]
    title = next((l for l in head if TITLE_RE.match(l) and len(l) < 90), None)
    codes = [m.group(0)[:70] for m in TYPE_RE.finditer(" ".join(head))]
    try:
        status, race = parse_race(html, sport_key, rid, {}, cat)
    except Exception as e:  # noqa: BLE001
        status, race = f"napaka {e}", None
    log(f"  DIAGNOZA {sec}:{rid} ({cat}): naslov={title!r} status={status} nas_rezultat="
        f"{[(x['n'], x['r']) for x in race['res']] if race else None}")
    log(f"  DIAGNOZA {sec}:{rid}: seje na strani={codes[:12]}")
    log(f"  DIAGNOZA {sec}:{rid}: razdelki={[l[:40] for l in lines if STOP_RE.match(l)][:8]}")
    teams, persons = parse_team_page(soup)
    log(f"  DIAGNOZA {sec}:{rid}: ekipe={[(t['rank'], t['nat'], t['name']) for t in teams[:40]]}")
    shown = 0
    for a_ in soup.find_all("a", href=True):
        if "athlete-biography" not in a_["href"]:
            continue
        txt = a_.get_text(" ", strip=True)
        cid_ = parse_qs(urlparse(a_["href"]).query).get("competitorid", [None])[0]
        if cid_ in cids or " SLO" in txt:
            log(f"  DIAGNOZA {sec}:{rid}: vrstica [{cid_}] {txt[:90]!r}")
            shown += 1
            if shown >= 14:
                break
    if not shown:
        log(f"  DIAGNOZA {sec}:{rid}: na strani ni nobene slovenske vrstice ali iskanega ID")


def check_races(races, today, deadline):
    """Vsako nasu uvrstitev slovenskega tekmovalca primerja z njegovo stranjo na FIS (po raceid). Zapise data/check.json."""
    by_label = {cfg["label"]: cfg["code"] for cfg in SPORTS.values()}
    ours = {}
    for r in races.values():
        sec = by_label.get(r["sport"])
        if sec is None:
            continue  # biatlon (IBU) preverja loceno preverjanje
        cat = r.get("c") or ("GP" if r.get("summer") else "WC")
        for x in r["res"]:
            if "id" in x:
                ours.setdefault((sec, str(x["id"]), season_code_of(r["d"]), cat), {})[str(r["fis"])] = (x["r"], r, x["n"])
    issues, n_ok, n_na = [], 0, 0
    for key, mine in sorted(ours.items(), key=lambda kv: (kv[0][2], kv[0][0], kv[0][1])):
        if time.time() > deadline:
            log("Preverjanje tekem: casovna omejitev.")
            break
        sec, cid, season, cat = key
        theirs = athlete_results(sec, cid, season, cat)
        if not theirs:
            n_na += 1
            continue
        for rid, (rank, race, name) in mine.items():
            t = theirs.get(rid)
            tp = t["pos"] if t else None
            if not (tp and tp.isdigit() and int(tp) == rank):
                issues.append({"n": name, "sezona": season_code_label(season), "raceid": rid, "d": race["d"],
                               "place": race["place"], "disc": race["disc"], "nase": rank, "fis": tp, "cid": cid, "cat": cat, "sec": sec})
                log(f"  NESKLAD {name} [{sec}:{cid}] {season_code_label(season)} {race['d']} {race['place']} {race['disc']} ({cat}): nase {rank}, FIS {tp} (raceid {rid})")
        for rid, t in theirs.items():
            if rid in mine or not t["pos"].isdigit() or int(t["pos"]) > 30:
                continue
            if any(w.lower() in t["disc"].lower() for w in SKIP_WORDS):
                continue
            if page_is_skipped(sec, rid):
                continue
            issues.append({"n": next((v[2] for v in mine.values()), cid), "sezona": season_code_label(season), "raceid": rid,
                           "d": t["date"], "place": "", "disc": t["disc"], "nase": None, "fis": t["pos"], "cid": cid, "cat": cat, "sec": sec})
            mine_txt = "; ".join(f"{v[1]['d']} {v[1]['place']} {v[1]['disc']} #{v[0]}" for v in list(mine.values())[:3])
            log(f"  MANJKA {next((v[2] for v in mine.values()), cid)} [{sec}:{cid}] {season_code_label(season)} {t['date']} {t['disc']} ({cat}): "
                f"FIS {t['pos']} (raceid {rid}), pri nas ni. Pri nas v sezoni ({len(mine)}): {mine_txt}")
    diag = {}
    for i in issues:
        diag.setdefault((i["sec"], i["raceid"], i["cat"]), set()).add(str(i["cid"]))
    for (sec_, rid, cat_), cids in list(diag.items())[:40]:
        diagnose_race(sec_, rid, cat_, cids)
    n_ok = len(ours) - n_na - len({(i["n"], i["sezona"]) for i in issues})
    out = {"updated": today.isoformat(), "preverjenih_sezon": len(ours) - n_na, "nepreverjenih": n_na, "nesklad": issues}
    (DATA / "check.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    log(f"Preverjanje tekem: preverjenih sezon {len(ours) - n_na}, nepreverjenih {n_na}, neskladij {len(issues)}")


IBU_RACE_RE = re.compile(r"^BT\d{4}SWRL(CP\d\d|CH..|OG__)(SM|SW|MX)(SP|PU|IN|SI|MS|RL|SR|TM)$")


def check_biathlon(races, today, deadline):
    """Vsako nasu biatlonsko uvrstitev primerja z IBU stranjo tekmovalca (AllResults, po RaceId). Zapise data/check_ibu.json."""
    ours = {}
    for r in races.values():
        if r["sport"] != BIATHLON or not r.get("ibu"):
            continue
        for x in r["res"]:
            if x.get("id") and ibu_id_ok(x["id"]):
                ours.setdefault(x["id"], {})[r["ibu"]] = (x["r"], r, x["n"])
    issues, n_ok, n_na = [], 0, 0
    nat_cache = {}

    def nat_of(race_id, ibu_id):
        if race_id not in nat_cache:
            res = ibu_json(f"Results?RaceId={race_id}") or {}
            nat_cache[race_id] = {r.get("IBUId"): r.get("Nat") for r in (res.get("Results") or []) if not r.get("IsTeam")}
        return nat_cache[race_id].get(ibu_id)

    for ibu_id, mine in sorted(ours.items()):
        if time.time() > deadline:
            log("Preverjanje IBU: casovna omejitev.")
            break
        data = ibu_json(f"AllResults?IBUId={ibu_id}")
        rows = (data or {}).get("Results") if isinstance(data, dict) else None
        name = next(iter(mine.values()))[2]
        if not rows:
            n_na += 1
            log(f"  IBU ne vrne rezultatov za {name} ({ibu_id})")
            continue
        theirs = {}
        for t in rows:
            rk = str(t.get("Rank") or "").strip().lstrip("=").rstrip(".").strip()
            theirs.setdefault(t.get("RaceId"), []).append(rk)
        for rid, (rank, race, nm) in mine.items():
            tp = theirs.get(rid)
            if not (tp and str(rank) in tp):
                issues.append({"n": nm, "ibu_id": ibu_id, "raceid": rid, "d": race["d"], "place": race["place"],
                               "disc": race["disc"], "nase": rank, "ibu": ",".join(tp) if tp else None})
                log(f"  NESKLAD {nm} {race['d']} {race['place']} {race['disc']}: nase {rank}, IBU {tp} ({rid})")
        for rid, tp in theirs.items():
            if rid in mine or not rid or not IBU_RACE_RE.match(rid):
                continue
            if not any(v.isdigit() and int(v) <= 30 for v in tp):
                continue
            if nat_of(rid, ibu_id) != "SLO":
                continue  # tekmoval je za drugo drzavo (npr. Jakov Fak pred 2010)
            issues.append({"n": name, "ibu_id": ibu_id, "raceid": rid, "d": "", "place": "", "disc": rid[-4:],
                           "nase": None, "ibu": ",".join(tp)})
            log(f"  MANJKA {name} ({ibu_id}) {rid}: IBU {tp}, pri nas ni")
    out = {"updated": today.isoformat(), "preverjenih": len(ours) - n_na, "nepreverjenih": n_na, "nesklad": issues}
    (DATA / "check_ibu.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    log(f"Preverjanje IBU: preverjenih tekmovalcev {len(ours) - n_na}, nepreverjenih {n_na}, neskladij {len(issues)}")

# ------------------------------------------------------------- preverjanje s FIS
def season_of(date):
    y, m = int(date[:4]), int(date[5:7])
    return y + 1 if m >= 7 else y


def parse_podiums(html):
    """Iz strani FIS 'Podiums' vrne {sezona: [1., 2., 3.]} ali None, ce tabele ni."""
    soup = BeautifulSoup(html, "lxml") if _has_lxml() else BeautifulSoup(html, "html.parser")
    lines = [l for l in soup.get_text("\n", strip=True).split("\n") if l]
    out = {}
    for i, l in enumerate(lines):
        if re.fullmatch(r"(19|20)\d\d", l) and i + 4 < len(lines):
            nums = lines[i + 1:i + 5]
            if all(re.fullmatch(r"\d{1,3}", n) for n in nums):
                a, b, c, tot = (int(n) for n in nums)
                if a + b + c == tot:
                    out[int(l)] = [a, b, c]
    return out or None


def validate(races, today, deadline):
    """Primerja nase stetje 1./2./3. mesta po sezonah s podatki FIS (Podiums) za vsakega sportnika."""
    ours = {}  # (sport_key, athlete_id) -> {sezona: [1,2,3]}, ime
    names = {}
    by_label = {cfg["label"]: k for k, cfg in SPORTS.items()}
    for r in races.values():
        if r.get("summer") or r.get("c") or r.get("t") != "posamicno":
            continue
        sk = by_label.get(r["sport"])
        if not sk:
            continue
        for x in r["res"]:
            if "id" not in x or x["r"] > 3:
                continue
            seas = ours.setdefault((sk, x["id"]), {})
            seas.setdefault(season_of(r["d"]), [0, 0, 0])[x["r"] - 1] += 1
            names[(sk, x["id"])] = x["n"]
    rows, n_ok, n_diff, n_na = [], 0, 0, 0
    for (sk, aid), seas in sorted(ours.items(), key=lambda kv: names[kv[0]]):
        if time.time() > deadline:
            log("Preverjanje: casovna omejitev.")
            break
        url = f"{BASE}/DB/general/athlete-biography.html?sectorcode={SPORTS[sk]['code']}&competitorid={aid}&type=podiums"
        html = get(url)
        fis = parse_podiums(html) if html else None
        if fis is None:
            n_na += 1
            rows.append({"n": names[(sk, aid)], "id": aid, "sport": SPORTS[sk]["label"], "status": "nepreverjeno"})
            continue
        diffs = []
        for season in sorted(set(seas) | set(fis)):
            if season < FIRST_SEASON:
                continue
            a, b = seas.get(season, [0, 0, 0]), fis.get(season, [0, 0, 0])
            if a != b:
                diffs.append({"s": f"{season-1}/{str(season)[2:]}", "nase": a, "fis": b})
        if diffs:
            n_diff += 1
            rows.append({"n": names[(sk, aid)], "id": aid, "sport": SPORTS[sk]["label"], "status": "razlika", "razlike": diffs})
            log(f"  RAZLIKA {names[(sk, aid)]}: " + "; ".join(f"{d['s']} nase {d['nase']} FIS {d['fis']}" for d in diffs))
        else:
            n_ok += 1
    out = {"updated": today.isoformat(), "ujema": n_ok, "razlike": n_diff, "nepreverjeno": n_na,
           "athletes": [r for r in rows if r["status"] != "ok"]}
    (DATA / "validation.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    log(f"Preverjanje s FIS: ujema {n_ok}, razlike {n_diff}, nepreverjeno {n_na}")

# ----------------------------------------------------------------- glavni tok

# ----------------------------------------------------------------- jubileji (10., 20., 30. ... zmaga / 2. / 3. mesto / stopnicke)
SITE_URL = "https://gjsloski.github.io/SLOSKI_STATISTIKA/"
MS_STEP = 10
MS_NEW_DAYS = 14   # tekma, mlajsa od tega, je 'nova' in gre v obvestila; starejsi jubileji so le zgodovina
MS_FEED_DAYS = 30
SCOPE_TXT = {"WC": "v svetovnem pokalu", "GP": "v poletnem Grand Prixu", "WSC": "na svetovnih prvenstvih", "OWG": "na olimpijskih igrah"}
METRIC_TXT = {"1": "zmaga", "2": "drugo mesto", "3": "tretje mesto", "S": "uvrstitev na stopničke"}


def race_scope(r):
    return r.get("c") or ("GP" if r.get("summer") else "WC")


def _sl_stevilo(n, f1, f2, f34, f5):
    """Slovenski sklon ob stevilu (npr. 1 zmaga, 2 zmagi, 3 zmage, 5 zmag)."""
    k = n % 100
    return f1 if k == 1 else f2 if k == 2 else f34 if k in (3, 4) else f5


def _skupaj_txt(tot):
    """'Uvrstitev na zmagovalni oder: 16. Skupaj 10 zmag, 3 druga mesta in 3 tretja mesta.' (dejanski seštevek športnika)."""
    parts = []
    for m, forms in (("1", ("zmaga", "zmagi", "zmage", "zmag")),
                     ("2", ("drugo mesto", "drugi mesti", "druga mesta", "drugih mest")),
                     ("3", ("tretje mesto", "tretji mesti", "tretja mesta", "tretjih mest"))):
        n = tot.get(m, 0)
        if n:
            parts.append(f"{n} {_sl_stevilo(n, *forms)}")
    txt = f" Uvrstitev na zmagovalni oder: {tot.get('S', 0)}."
    if parts:
        txt += " Skupaj " + (", ".join(parts[:-1]) + " in " + parts[-1] if len(parts) > 1 else parts[0]) + "."
    return txt


def compute_milestones(races):
    """Vsi jubileji skozi zgodovino (posamicne tekme): vsak MS_STEP-ti dosezek sportnika, panoge in discipline."""
    from collections import defaultdict
    counts, names, out = defaultdict(int), {}, []
    for r in sorted(races.values(), key=lambda r: (r["d"], r["id"])):
        if r.get("t") == "ekipno":
            continue
        scope = race_scope(r)
        for x in r["res"]:
            if "id" in x:
                names[x["id"]] = x["n"]
            rk = x["r"]
            ms = ([str(rk)] if rk in (1, 2, 3) else []) + (["S"] if rk <= 3 else [])
            hits = []
            for m in ms:
                for level, key in (("sportnik", x.get("id")), ("panoga", r["sport"]), ("disciplina", f"{r['sport']}/{r['disc']}")):
                    if key is None:
                        continue
                    k = (level, key, scope, m)
                    counts[k] += 1
                    if counts[k] % MS_STEP == 0:
                        hits.append((level, key, m, counts[k]))
            for level, key, m, n in hits:  # seštevke beremo, ko so vse uvrstitve tega nastopa že všteté
                e = {"id": f"{level}|{key}|{scope}|{m}|{n}", "level": level, "key": key, "scope": scope,
                     "m": m, "n": n, "d": r["d"], "place": r["place"], "sport": r["sport"], "disc": r["disc"],
                     "race": r["id"]}
                e["tot"] = {mm: counts[(level, key, scope, mm)] for mm in ("1", "2", "3", "S")}
                out.append(e)
    for e in out:
        if e["level"] == "sportnik":
            e["subj"] = names.get(e["key"], str(e["key"]))
        elif e["level"] == "panoga":
            e["subj"] = f"Slovenija – {e['sport']}"
        else:
            e["subj"] = f"Slovenija – {e['sport']}, {e['disc']}"
        dd = datetime.date.fromisoformat(e["d"]).strftime("%-d. %-m. %Y")
        e["title"] = f"Jubilej: {e['subj']} – {e['n']}. {METRIC_TXT[e['m']]}"
        e["text"] = (f"{e['subj']}: {e['n']}. {METRIC_TXT[e['m']]} {SCOPE_TXT[e['scope']]}. "
                     f"Doseženo: {e['sport']}, {e['disc']}, {e['place']}, {dd}.")
        if e.get("tot"):
            e["text"] += _skupaj_txt(e["tot"])
    return out


def update_milestones(races, today):
    """Zapise data/jubileji.json (za stran) in data/jubileji.xml (RSS za Brevo)."""
    from email.utils import format_datetime
    from xml.sax.saxutils import escape
    path = DATA / "jubileji.json"
    prev = {}
    if path.exists():
        try:
            prev = {e["id"]: e for e in json.loads(path.read_text(encoding="utf-8")).get("events", [])}
        except Exception:
            prev = {}
    now = datetime.datetime.now(datetime.timezone.utc)
    new_from = (today - datetime.timedelta(days=MS_NEW_DAYS)).isoformat()
    events = compute_milestones(races)
    for e in events:
        old = prev.get(e["id"])
        if old:
            e["seen"], e["b"] = old.get("seen"), old.get("b", 1)
        elif e["d"] >= new_from:
            e["seen"], e["b"] = now.isoformat(timespec="seconds"), 0
        else:
            e["seen"], e["b"] = e["d"] + "T00:00:00+00:00", 1
    events.sort(key=lambda e: (e["d"], e["id"]))
    path.write_text(json.dumps({"updated": today.isoformat(), "events": events}, ensure_ascii=False) + "\n", encoding="utf-8")
    cutoff = now - datetime.timedelta(days=MS_FEED_DAYS)
    feed = [e for e in events if e["b"] == 0 and datetime.datetime.fromisoformat(e["seen"]) >= cutoff]
    feed.sort(key=lambda e: e["seen"], reverse=True)
    items = "".join(
        f"<item><title>{escape(e['title'])}</title><link>{SITE_URL}#jubileji</link>"
        f"<guid isPermaLink=\"false\">{escape(e['id'])}</guid>"
        f"<pubDate>{format_datetime(datetime.datetime.fromisoformat(e['seen']))}</pubDate>"
        f"<description>{escape(e['text'])}</description></item>\n" for e in feed)
    xml = ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<rss version=\"2.0\"><channel>"
           f"<title>SloSki – jubileji slovenskih smučark in smučarjev</title><link>{SITE_URL}</link>"
           "<description>Jubilejni dosezki slovenskih smučark in smučarjev v svetovnem pokalu</description>"
           f"<language>sl</language><lastBuildDate>{format_datetime(now)}</lastBuildDate>\n{items}</channel></rss>\n")
    (DATA / "jubileji.xml").write_text(xml, encoding="utf-8")
    log(f"Jubileji: {len(events)} skupaj, {len(feed)} v obvestilih")


_MESECI = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
_DATE_RANGE = re.compile(r"^(\d{1,2})\s*([A-Za-z]{3})?\s*-\s*(\d{1,2})\s*([A-Za-z]{3})\s*(\d{4})?$")
_DATE_ONE = re.compile(r"^(\d{1,2})\s*([A-Za-z]{3})\s*(\d{4})?$")
_CAL_SKIP = re.compile(r"[DPCQ](?:\s+[DPCQ])*|[A-Z]{1,3}|(?:[A-Z]{2,3}\s+)?[WM](?:\s+[WM])?")


def parse_calendar_rows(html, cat, season, sport_key):
    """Iz koledarja FIS prebere tekme svetovnega pokala (kategorija WC ali GP): datum, kraj, drzava, discipline, spol.
    Vrstica dogodka ima celice: 'D P C C' | '10-12 Dec 2025' | 'Kraj WC 2xSL' | 'Kraj' | 'Kraj' | 'AUT' | 'PAL' | 'WC 2xSL' | 'PAL W M' | 'W M'."""
    soup = BeautifulSoup(html, "lxml") if _has_lxml() else BeautifulSoup(html, "html.parser")
    groups = {}
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "event-details" not in href or "eventid=" not in href:
            continue
        eid = parse_qs(urlparse(href).query).get("eventid", [None])[0]
        if not eid:
            continue
        g = groups.setdefault(eid, {"url": urljoin(BASE, href), "t": []})
        txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        if txt and txt not in g["t"]:
            g["t"].append(txt)
    cat_re = re.compile(r"\b" + (r"S?WC" if cat == "WC" else cat) + r"\b\s*(.*)$")
    out = []
    for eid, g in groups.items():
        texts = g["t"]
        evt = next((cat_re.search(t) for t in texts if cat_re.search(t)), None)
        if not evt:
            continue
        date = nat = gender = None
        rest = []
        for tt in texts:
            m = _DATE_RANGE.match(tt)
            m1 = _DATE_ONE.match(tt) if not m else None
            if date is None and (m or m1):
                if m:
                    d1, mon1, d2, mon2, yr = m.group(1), (m.group(2) or m.group(4)), m.group(3), m.group(4), m.group(5)
                else:
                    d1, mon1, d2, mon2, yr = m1.group(1), m1.group(2), m1.group(1), m1.group(2), m1.group(3)
                a_m, b_m = _MESECI.get(mon1.lower()[:3]), _MESECI.get(mon2.lower()[:3])
                if not a_m or not b_m:
                    continue
                if yr:
                    yb = int(yr)
                    ya = yb - 1 if a_m > b_m else yb
                else:
                    ya = season - 1 if a_m >= 7 else season
                    yb = season - 1 if b_m >= 7 else season
                date = (datetime.date(ya, a_m, int(d1)).isoformat(), datetime.date(yb, b_m, int(d2)).isoformat())
                continue
            gm = re.fullmatch(r"(?:[A-Z]{2,3}\s+)?([WM](?:\s+[WM])?)", tt)
            if gm:
                gender = gender or gm.group(1)
            elif re.fullmatch(r"[A-Z]{3}", tt) and nat is None and tt not in ("PAL", "PCC"):
                nat = tt
            elif cat_re.search(tt) or _CAL_SKIP.fullmatch(tt):
                continue
            else:
                rest.append(tt)
        if not date or not rest:
            continue
        place = min(rest, key=len)
        disc = " ".join(x for x in evt.group(1).replace("•", " ").split() if x not in ("COM", "TRA"))
        out.append({"s": sport_key, "c": cat, "a": date[0], "b": date[1], "p": place, "n": nat or "",
                    "e": disc, "g": gender or "", "u": g["url"]})
    return out


def build_calendar_biathlon(season):
    """Koledar svetovnega pokala v biatlonu (IBU): ena vrstica na dogodek (kraj, datumi, discipline, spol)."""
    evs = ibu_json(f"Events?SeasonId={ibu_season_id(season)}&Level=1")
    if not evs:
        log("KOLEDAR Biatlon (IBU): dogodki niso dosegljivi")
        return []
    out = []
    for e in evs:
        eid = e.get("EventId", "")
        if not IBU_EVENT_RE.match(eid) or ibu_cat(eid) != "WC":
            continue
        a, b = (e.get("StartDate") or "")[:10], (e.get("EndDate") or e.get("StartDate") or "")[:10]
        if not a:
            continue
        comps = ibu_json(f"Competitions?EventId={eid}") or []
        discs, gens = [], []
        for c in comps:
            d, cat = c.get("DisciplineId"), c.get("catId")
            if d in IBU_DISC and IBU_DISC[d] not in discs:
                discs.append(IBU_DISC[d])
            g = {"SW": "W", "SM": "M"}.get(cat)
            if g and g not in gens:
                gens.append(g)
        place = (e.get("ShortDescription") or e.get("Description") or "").strip()
        out.append({"s": "biathlon", "c": "WC", "a": a, "b": b, "p": place, "n": (e.get("Nat") or "").strip(),
                    "e": ", ".join(discs), "g": " ".join(sorted(gens, reverse=True)) if gens else "W M",
                    "u": "https://biathlonresults.com/"})
    log(f"KOLEDAR v2 Biatlon (WC): {len(out)} tekem")
    return out


def build_calendar(season):
    """Zapise data/koledar.json: koledar svetovnega pokala (WC) za vse panoge + Grand Prix v skokih, urejen po datumu."""
    events = []
    for key, cfg in SPORTS.items():
        for cat in (("WC", "GP") if key == "jumping" else ("WC",)):
            url = f"{BASE}/DB/{cfg['path']}/calendar-results.html?sectorcode={cfg['code']}&seasoncode={season}&categorycode={cat}"
            html = get(url)
            if not html or "eventid=" not in html:  # nekatere panoge (npr. freestyle) imajo koledar na skupni poti
                h2 = get(url.replace(f"/DB/{cfg['path']}/", "/DB/general/"))
                if h2 and "eventid=" in h2:
                    html = h2
            if not html:
                log(f"KOLEDAR {cfg['label']} ({cat}): ni dosegljiv")
                continue
            rows = parse_calendar_rows(html, cat, season, key)
            log(f"KOLEDAR v2 {cfg['label']} ({cat}): {len(rows)} tekem (povezav na dogodke: {html.count('eventid=')}, dolzina strani: {len(html)})")
            events += rows
    try:
        events += build_calendar_biathlon(season)
    except Exception as ex:  # biatlon ne sme podreti koledarja drugih panog
        log(f"KOLEDAR Biatlon: napaka {ex}")
    if not events:
        log("KOLEDAR: nic najdenega, obstojeca datoteka ostane")
        return
    uniq = {(e["s"], e["c"], e["a"], e["p"]): e for e in events}
    events = sorted(uniq.values(), key=lambda e: (e["a"], e["b"], e["s"], e["p"]))
    for e in events:
        e["l"] = BIATHLON if e["s"] == "biathlon" else SPORTS[e["s"]]["label"]
    DATA.mkdir(exist_ok=True)
    body = {"season": season, "updated": datetime.date.today().isoformat(), "ev": events}
    (DATA / "koledar.json").write_text(json.dumps(body, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
    log(f"KOLEDAR: zapisanih {len(events)} tekem")


# ---------- Parasmucanje (FIS: PAL = para alpsko smucanje, PCC = para smucarski teki) ----------
# FIS za para tekmovalce nima ustreznih startnih list, zato uvrstitve beremo s strani tekmovalcev (kategorije WC, WSC, PWG).
PARA_SPORTS = {"PAL": ("Para alpsko smučanje", "pal"), "PCC": ("Para smučarski teki", "pcc")}
PARA_ATHLETES = [  # (sektor, competitorid, ime ali '?Priimek' = ime preberemo s strani, spol ali None = iz naslova tekme)
    ("PAL", "290453", "Jernej Slivnik", "M"),
    ("PAL", "289318", "?Breznik", "M"),
    ("PAL", "289319", "?Jakič", "M"),
    ("PAL", "289320", "?Prušek", "M"),
    ("PCC", "291544", "Tabea Dolžan", "Ž"),
]
PARA_CATS = ("WC", "WSC", "PWG")
PARA_CLASS = {"Sitting": "sedeči", "Standing": "stoječi", "Vision Impaired": "slabovidni"}
PARA_RACE_CACHE = {}


def _ascii(t):
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", t) if unicodedata.category(c) != "Mn").lower()


def para_athlete_name(html, surname):
    """Ime s strani tekmovalca: poiscemo besedilo, ki vsebuje pricakovani priimek (brez sumnikov) in eno ali dve imeni."""
    soup = BeautifulSoup(html, "html.parser")
    cand = [e.get_text(" ", strip=True) for e in soup.select("h1, h2, .athlete-profile__name, .heading")[:12]]
    if soup.title:
        cand.append(soup.title.get_text(" ", strip=True))
    for t in cand:
        w = re.sub(r"\s+", " ", t).strip().split()
        if not 2 <= len(w) <= 4 or _ascii(surname) not in [_ascii(x) for x in w]:
            continue
        first = [x for x in w if _ascii(x) != _ascii(surname)]
        if first and all(re.fullmatch(r"[^\W\d_]+(?:-[^\W\d_]+)*", x) for x in first):
            return " ".join(x.capitalize() for x in first) + " " + surname
    return None


def para_race_info(sec, rid):
    """(spol, razred) iz naslova tekme ('Women's 1.5km Sprint Final Classic Standing')."""
    key = (sec, rid)
    if key in PARA_RACE_CACHE:
        return PARA_RACE_CACHE[key]
    g, cls = None, ""
    html = get(f"{BASE}/DB/general/results.html?sectorcode={sec}&raceid={rid}")
    if html:
        soup = BeautifulSoup(html, "html.parser")
        lines = soup.get_text("\n", strip=True).split("\n")
        # naslov tekme ('Women's 1.5km Sprint Final Classic Standing'); drugje na strani se 'Women's' pojavi tudi v menijih
        title = next((l for l in lines[:120] if re.search(r"\b(Men'?s|Women'?s)\b", l) and re.search(r"\d+(?:\.\d+)?\s*km|Slalom|Super|Downhill|Combined|Sprint|Interval|Mass", l)), "")
        head = title or " ".join(lines[:60])
        if re.search(r"\bWomen'?s\b|\bLadies\b", head):
            g = "Ž"
        elif re.search(r"\bMen'?s\b", head):
            g = "M"
        for k in PARA_CLASS:
            if k in head:
                cls = k
                break
    PARA_RACE_CACHE[key] = (g, cls)
    return g, cls


def collect_para(races, extra_names):
    """Prebere uvrstitve slovenskih para tekmovalcev (top 30) s strani FIS in jih doda med tekme."""
    added = 0
    for sec, cid, name0, gender in PARA_ATHLETES:
        name = extra_names.get(cid, name0)
        label, pre = PARA_SPORTS[sec]
        for cat in PARA_CATS:
            html = get(f"{BASE}/DB/general/athlete-biography.html?sectorcode={sec}&seasoncode=&competitorid={cid}"
                       f"&type=result&categorycode={cat}&sort=&place=&disciplinecode=&position=&limit=100")
            if not html:
                log(f"PARA {sec}:{cid} {cat}: stran ni dosegljiva")
                continue
            if name.startswith("?"):
                found = para_athlete_name(html, name[1:])
                log(f"PARA {sec}:{cid}: ime s strani = {found!r}")
                if not found:
                    log(f"PARA {sec}:{cid}: imena ni bilo mogoce potrditi, tekmovalec preskocen (dodaj ga v data/names.json)")
                    break
                name = found
            cells = athlete_row_cells(html)
            parsed = {k: v for k, v in parse_athlete_results(html).items() if v["code"] == cat}
            finals = {(v["date"], v["disc"].replace("Qualification", "Final")) for v in parsed.values() if "Final" in v["disc"]}
            log(f"PARA {sec}:{cid} {name} {cat}: {len(parsed)} vrstic")
            skip = {"pos": 0, "kval": 0, "spol": 0}
            for rid, v in parsed.items():
                pos = v["pos"]
                if not pos.isdigit() or int(pos) > 30:
                    skip["pos"] += 1
                    continue
                if "Qualification" in v["disc"] and (v["date"], v["disc"].replace("Qualification", "Final")) in finals:
                    skip["kval"] += 1
                    continue  # kvalifikacije in finale sta ena tekma: stejemo finale
                if gender and sec == "PAL":
                    g, cls = gender, ""
                else:
                    g, cls = para_race_info(sec, rid)
                    g = gender or g  # spol tekmovalca (ce je znan) ima prednost pred branjem naslova
                if not g:
                    log(f"PARA {sec}:{cid} raceid={rid}: spola ni bilo mogoce ugotoviti, preskoceno")
                    skip["spol"] += 1
                    continue
                dd, mm, yy = v["date"].split("-")
                disc = None
                table = DISC if sec == "PAL" else DISC_CC
                for en, sl in table:
                    if en.lower() in v["disc"].lower():
                        disc = sl
                        break
                disc = disc or v["disc"]
                if cls:
                    disc += " (" + PARA_CLASS[cls] + ")"
                place = (cells.get(rid) or ["", ""])[1] if len(cells.get(rid) or []) > 1 else ""
                rec_id = f"{pre}-{rid}"
                race = races.get(rec_id) or {"id": rec_id, "fis": int(rid), "d": f"{yy}-{mm}-{dd}", "place": place,
                                             "sport": label, "disc": disc, "g": g, "t": "posamicno", "res": []}
                race["g"], race["disc"] = g, disc  # popravi ze shranjene tekme (npr. napacen spol)
                if cat != "WC":
                    race["c"] = cat
                for x in race["res"]:
                    if x.get("id") == int(cid):
                        x["n"] = name  # popravi ime ze shranjene uvrstitve
                if all(x.get("id") != int(cid) for x in race["res"]):
                    race["res"].append({"n": name, "r": int(pos), "id": int(cid)})
                    race["res"].sort(key=lambda x: x["r"])
                    added += 1
                races[rec_id] = race
            if parsed:
                ex = next(iter(parsed.items()))
                log(f"PARA {sec}:{cid} {cat}: preskoceno {skip}; primer vrstice {ex[0]}: {ex[1]}")
    log(f"PARA: dodanih uvrstitev {added}")


_CAL_DONE = [False]


def save_all(races, state, meta, today):
    DATA.mkdir(exist_ok=True)
    ind = {}
    for r in races.values():
        if r.get("t") == "posamicno":
            for x in r["res"]:
                if "id" in x:
                    ind[x["id"]] = x["n"]
    for r in races.values():  # ekipne tekme: ime po posamicnih tekmah (stare strani zapisujejo 'Priimek Ime')
        if r.get("t") == "ekipno":
            for x in r["res"]:
                if x.get("id") in ind:
                    x["n"] = ind[x["id"]]
    rs = sorted(races.values(), key=lambda r: (r["d"], r["id"]))
    body = "[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in rs) + "\n]\n"
    (DATA / "races.json").write_text(body, encoding="utf-8")
    meta["updated"] = today.isoformat()
    try:  # naslednja osvezitev: petek 23.59, sobota 23.59, ponedeljek 5.00 (slovenski cas)
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/Ljubljana")
        now_l = datetime.datetime.now(tz)
        slots = []
        for dd in range(0, 9):
            day = (now_l + datetime.timedelta(days=dd)).date()
            wd = day.weekday()
            times = []
            if wd in (4, 5, 6):
                times += [datetime.time(h, 0) for h in (12, 15, 17, 19, 21, 23)]
            if wd == 0:
                times.append(datetime.time(6, 0))
            if wd == 3:
                times.append(datetime.time(19, 0))
            for tm in times:
                dt_ = datetime.datetime.combine(day, tm, tzinfo=tz)
                if dt_ > now_l:
                    slots.append(dt_)
        nx = min(slots)
        meta["next"] = nx.date().isoformat()
        meta["next_time"] = nx.strftime("%H:%M")
    except Exception:
        nxt = today + datetime.timedelta(days=(0 - today.weekday()) % 7 or 7)  # naslednji ponedeljek
        meta["next"] = nxt.isoformat()
        meta.pop("next_time", None)
    (DATA / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if not _CAL_DONE[0]:
        _CAL_DONE[0] = True
        try:  # koledar svetovnega pokala za stran; napaka ne sme ustaviti zbiranja
            build_calendar(current_season_code(today))
        except Exception as ex:
            log(f"Koledar: napaka {ex!r}")
    (DATA / "state.json").write_text(json.dumps(state, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        update_milestones(races, today)
    except Exception as ex:  # jubileji ne smejo ustaviti zbiranja podatkov
        log(f"Jubileji: napaka {ex!r}")


def process_season(code, sport_key, races, state, cat, label, finished, extra_names, deadline):
    """Obdela koledar ene sezone/kategorije. Vrne: popolno | delno | v teku | None (cas potekel)."""
    cfg = SPORTS[sport_key]
    cal_url = (f"{BASE}/DB/{cfg['path']}/calendar-results.html?sectorcode={cfg['code']}"
               f"&seasoncode={code}&categorycode={cat}")
    html = get(cal_url)
    events = parse_calendar(html, cat) if html else []
    if not events:
        for alt in CAL_PATHS_FALLBACK:
            if alt == cfg["path"]:
                continue
            alt_url = cal_url.replace(f"/DB/{cfg['path']}/", f"/DB/{alt}/")
            h2 = get(alt_url)
            ev2 = parse_calendar(h2, cat) if h2 else []
            if ev2:
                log(f"  koledar najden na rezervni poti: {alt_url}")
                html, events = h2, ev2
                break
    failures = 0
    if not html:
        log(f"  koledar ni dosegljiv: {cal_url}")
        return "delno"
    log(f"{label} {cfg['label']} ({cat}): {len(events)} dogodkov")
    if not events:
        return "delno" if finished else "v teku"
    for eid, eurl in events:
        if time.time() > deadline:
            return None
        ehtml = get(eurl)
        if not ehtml:
            failures += 1
            continue
        for rid, rurl in parse_event(ehtml, cfg["code"]):
            key = f"{cfg['code']}:{rid}"
            if key in EXCLUDE_RACES:
                state["seen"][key] = "skip"
                continue
            _rec = state.get("recent", {}).get(key)
            _rd = state.setdefault("rdate", {}).get(key)
            _fresh = False
            try:
                if _rec and (datetime.date.today() - datetime.date.fromisoformat(_rec)).days <= 4:
                    _fresh = True
                elif not finished and _rd and (datetime.date.today() - datetime.date.fromisoformat(_rd)).days <= 4:
                    _fresh = True
                elif not finished and not _rd and state["seen"].get(key) == "ok":
                    _fresh = True  # enkratna selitev: datum te tekme se ni zapisan, jo preberemo znova
            except Exception:
                pass
            if _fresh:
                pass  # tekma je sveza (zadnji 4 dnevi) ali brez zapisanega datuma: rezultati so lahko dopolnjeni pozneje
            elif key in state["seen"] and not FORCE_SEEN:
                if TEAMS_DONE is None or key in TEAMS_DONE or state["seen"][key] not in ("skip", "empty"):
                    global SKIPPED_SEEN
                    SKIPPED_SEEN += 1
                    continue
            if TEAMS_DONE is not None:
                TEAMS_DONE.add(key)
                state["teams_done"] = sorted(TEAMS_DONE)
            rhtml = get(rurl)
            if not rhtml:
                failures += 1
                continue
            status, race = parse_race(rhtml, sport_key, rid, extra_names, cat)
            if status == "ok":
                if race["res"]:
                    races[race["id"]] = race
                state["seen"][key] = "ok"
                state.setdefault("rdate", {})[key] = race["d"]
                try:
                    if (datetime.date.today() - datetime.date.fromisoformat(race["d"])).days <= 4:
                        state.setdefault("recent", {})[key] = race["d"]
                    else:
                        state.get("recent", {}).pop(key, None)
                except Exception:
                    pass
                log(f"  {race['d']} {race['place']} {race['disc']} {race['g']}: "
                    f"{', '.join(str(x['r']) + '. ' + x['n'] for x in race['res']) or '-'}")
            elif status == "startlist":
                if race["d"] >= datetime.date.today().isoformat():
                    continue  # tekma se ni bila: poskusimo naslednjic
                filled, complete = fill_from_athletes(race)
                if filled["res"]:
                    races[filled["id"]] = filled
                    log(f"  (s strani sportnikov) {filled['d']} {filled['place']} {filled['disc']} {filled['g']}: "
                        f"{', '.join(str(x['r']) + '. ' + x['n'] for x in filled['res'])}")
                else:
                    log(f"  (s strani sportnikov) {filled['d']} {filled['place']} {filled['disc']} {filled['g']}: brez uvrstitve v top 30")
                age_days = (datetime.date.today() - datetime.date.fromisoformat(filled["d"])).days
                if complete and (filled["res"] or age_days > 21):
                    state["seen"][key] = "ok"
                elif complete:
                    log("  (rezultati se niso objavljeni, poskusimo znova ob naslednjem zagonu)")
                else:
                    failures += 1
                    log(f"  NAPAKA: stran sportnika ni dosegljiva za {rurl}")
            elif status == "skip":
                state["seen"][key] = "skip"
            elif status == "empty":
                if finished:
                    state["seen"][key] = "empty"
            else:
                failures += 1
                log(f"  NAPAKA razclenjevanja: {rurl}")
    log(f"  {cfg['label']}: ze obdelanih tekem preskocenih: {SKIPPED_SEEN}")
    if not finished:
        return "v teku"
    return "popolno" if failures == 0 else "delno"


TEAM_EXTRA = {  # FIS pri sportniku steje ekipni rezultat, na strani tekme pa ga ni med clani
    "CC:41627": [{"n": "Anja Mandeljc", "r": 16, "id": 194004}],  # Lahti 24.3.2023, ekipni sprint Ž: kombinirana ekipa 'FIS', 16. mesto
    "AL:109199": [{"n": "Ana Bucik", "r": 7, "id": 146979}],  # OI Beijing 2022, ekipni paralelni slalom, 7. mesto (potrdil narocnik)
}

REDO_CHAMP_RACES = [  # ekipne tekme OWG/WSC, ki jih je prejsnji razclenjevalnik zgresil
    "JP:338:OWG", "JP:842:WSC", "JP:1294:WSC",
    "NK:1471:WSC", "NK:1469:WSC", "NK:1647:WSC", "NK:1649:WSC", "NK:2305:WSC", "NK:2609:WSC",
    "NK:2948:WSC", "NK:2949:WSC", "NK:3401:WSC", "NK:3536:OWG",
    "AL:86890:WSC", "AL:91475:OWG", "AL:95556:WSC", "AL:104442:WSC", "AL:109199:OWG", "AL:114194:WSC",
    "AL:122891:WSC", "AL:122892:WSC",
]


def redo_races(races, state, extra_names, items):
    """Ponovno prebere navedene tekme (SEC:raceid:KATEGORIJA) in prepise shranjene."""
    n = 0
    for item in items:
        sec, rid, cat = item.split(":")
        sk = next((k for k, c in SPORTS.items() if c["code"] == sec), None)
        if not sk:
            continue
        html = get(f"{BASE}/DB/general/results.html?sectorcode={sec}&raceid={rid}")
        if not html:
            log(f"  NAPAKA: {item} ni dosegljiva")
            continue
        status, race = parse_race(html, sk, rid, extra_names, cat)
        key = f"{sec}:{rid}"
        if status == "ok" and race["res"]:
            races[race["id"]] = race
            state["seen"][key] = "ok"
            n += 1
            log(f"  (ponovno) {race['d']} {race['place']} {race['disc']} {race['g']}: "
                f"{', '.join(str(x['r']) + '. ' + x['n'] for x in race['res'])}")
        else:
            log(f"  OPOZORILO: {item} ni bila dodana (status {status})")
    return n


def add_extra_races(races, state, extra_names):
    """Doda tekme iz EXTRA_RACES neposredno (brez koledarja)."""
    n = 0
    for item in EXTRA_RACES:
        sec, rid = item.split(":")
        sk = next((k for k, c in SPORTS.items() if c["code"] == sec), None)
        if not sk:
            continue  # tekma se vedno znova prebere in prepise (popravek ze shranjenih)
        html = get(f"{BASE}/DB/general/results.html?sectorcode={sec}&raceid={rid}")
        if not html:
            log(f"  NAPAKA: {item} ni dosegljiva")
            continue
        status, race = parse_race(html, sk, rid, extra_names, "WC", trusted=True)
        if status == "ok" and race["res"]:
            races[race["id"]] = race
            state["seen"][item] = "ok"
            n += 1
            log(f"  (dodatna tekma) {race['d']} {race['place']} {race['disc']} {race['g']}: "
                f"{', '.join(str(x['r']) + '. ' + x['n'] for x in race['res'])}")
        else:
            log(f"  OPOZORILO: dodatna tekma {item} ni bila dodana (status {status})")
    return n


_orig_parse_race = parse_race


def parse_race(*a, **k):
    st, race = _orig_parse_race(*a, **k)
    if HIST_MODE:
        HIST_STATS[st] = HIST_STATS.get(st, 0) + 1
    return st, race


def hist_fill_from_athletes(hraces, hist_from, deadline):
    """Preverjanje po straneh sportnikov: za vsakega znanega tekmovalca (competitorid) prebere vse uvrstitve do 10. mesta
    pred 1991/92 (WC, OI, SP) in doda tiste, ki jih zbiranje po tekmah ni ujelo (napacna drzava, stevilka namesto imena ...)."""
    by_label = {cfg["label"]: (k, cfg["code"]) for k, cfg in SPORTS.items()}
    ids = {}
    allowed = set(HIST_NAMES.values())
    for r in hraces.values():
        sk = by_label.get(r["sport"])
        for x in r["res"]:
            if x.get("id") and sk and x["n"] in allowed:
                ids.setdefault(int(x["id"]), [x["n"], set()])[1].add(sk[1])
    for c_, nm_ in HIST_IDS.items():
        if nm_ and c_.isdigit() and nm_ in allowed:
            ids.setdefault(int(c_), [nm_, {"AL"}])
    # tekmovalci s seznama brez znanega competitorid: poskusimo najti po imenu v FIS iskalniku
    known = {hist_key(v[0]) for v in ids.values()}
    SEC_OF = {"alpsko": "AL", "skoki": "JP", "teki": "CC", "nk": "NK", "nord. kombinacija": "NK"}
    for nm, sp_ in sorted(HIST_SPORT.items()):
        if hist_key(nm) in known or time.time() > deadline:
            continue
        secs = [c for w, c in SEC_OF.items() if w in sp_.lower()] or ["AL", "JP"]
        found = None
        parts = re.split(r"[–\-\s]+", nm.strip())
        for sec in secs:
            last = parts[-1]
            first = parts[0]
            html = get(f"{BASE}/DB/general/biographies.html?lastname={quote(last)}&firstname={quote(first)}&sectorcode={sec}"
                       f"&gendercode=&birthyear=&skiclub=&skis=&nationcode=&fiscode=&status=&search=true")
            if not html:
                continue
            soup = BeautifulSoup(html, "lxml") if _has_lxml() else BeautifulSoup(html, "html.parser")
            for a in soup.find_all("a", href=True):
                q = parse_qs(urlparse(a["href"]).query)
                c_ = q.get("competitorid", [None])[0]
                if c_ and hist_key(a.get_text(" ", strip=True).replace("-", " ")) == hist_key(nm.replace("–", " ")):
                    found = (int(c_), sec)
                    break
            if found:
                break
        if found:
            ids.setdefault(found[0], [nm, set()])[1].add(found[1])
            log(f"  [iskanje] {nm}: competitorid {found[0]} ({found[1]})")
        else:
            log(f"  [iskanje] {nm}: ni najdeno v FIS iskalniku (competitorid dodaj rocno v 'idji')")
    log(f"ZGODOVINA preverjanje: tekmovalcev z znanim competitorid: {len(ids)}")
    code2key = {cfg["code"]: k for k, cfg in SPORTS.items()}
    last = FIRST_SEASON - 1
    added = 0
    for cid, (name, secs) in sorted(ids.items()):
        for sec in sorted(secs):
            rows = {}
            for cat in ("WC", "OWG", "WSC"):
                if time.time() > deadline:
                    log("ZGODOVINA preverjanje: casovna omejitev.")
                    return added
                ar = athlete_results(sec, str(cid), "", cat) or {}
                if len(ar) >= 95:  # stran je lahko okrnjena (limit 100): preberemo po sezonah
                    ar = {}
                    for se in range(last, hist_from - 1, -1):
                        ar.update(athlete_results(sec, str(cid), se, cat) or {})
                for rid, v in ar.items():
                    rows[(rid, cat)] = v
            n10 = 0
            gender = "M"
            gh = get(f"{BASE}/DB/general/athlete-biography.html?sectorcode={sec}&competitorid={cid}")
            gm = re.search(r"Gender\s*(Male|Female)", gh or "")
            if gm:
                gender = "M" if gm.group(1) == "Male" else "Ž"
            for (rid, cat), v in rows.items():
                if not v["pos"].isdigit() or int(v["pos"]) > 10:
                    continue
                d, m_, y = v["date"].split("-")
                iso = f"{y}-{m_}-{d}"
                if season_code_of(iso) > last:
                    continue
                n10 += 1
                rid_key = f"{sec.lower()}-{rid}"
                race = hraces.get(rid_key)
                if race and any(x.get("id") == cid for x in race["res"]):
                    continue
                if race is None:
                    # strani stare tekme ni mogoce brati: zapis sestavimo iz vrstice na strani sportnika
                    disc = next((sl for key_, sl in DISC if key_.lower() in v["disc"].lower()), v["disc"])
                    place = v.get("place") or ""
                    race = {"id": rid_key, "fis": int(rid), "d": iso,
                            "place": f"{place} ({v['nat']})" if v.get("nat") else place,
                            "sport": SPORTS[code2key[sec]]["label"], "disc": disc, "g": gender, "t": "posamicno", "res": []}
                    if cat in ("OWG", "WSC"):
                        race["c"] = cat
                    hraces[rid_key] = race
                race["res"].append({"n": name, "r": int(v["pos"]), "id": cid})
                race["res"].sort(key=lambda x: x["r"])
                added += 1
                log(f"  DODANO po strani sportnika: {name} {iso} {race['place']} {race['disc']} {v['pos']}. mesto ({cat})")
            log(f"  [preverjeno] {name} ({sec}, competitorid {cid}): uvrstitev do 10. mesta pred 1991/92 po FIS: {n10}")
    return added


def hist_drop_duplicates(hraces):
    """Olimpijske igre do 1980 so bile hkrati svetovno prvenstvo: FIS ima dve strani; obdrzimo samo OI."""
    key = lambda r: (r["sport"], r["d"], r["g"], r["disc"], r["place"])
    oi = {key(r) for r in hraces.values() if r.get("c") == "OWG"}
    for rid in [i for i, r in hraces.items() if r.get("c") == "WSC" and key(r) in oi]:
        del hraces[rid]


def run_history(args, today, deadline):
    """Zgodovina pred sezono 1991/92: tekmovalci YUG, ki so na seznamu slovenskih (scripts/slo_zgodovina.json), uvrstitve do 10. mesta.
    Ne posega v races.json: shrani data/zgodovina.json (tekme), data/state_zgodovina.json (obdelane tekme), data/zgodovina_neznani.json (YUG v top 10 brez vnosa na seznamu)."""
    global HIST_MODE
    HIST_MODE = True
    here = pathlib.Path(__file__).resolve().parent
    cands = [here / "slo_zgodovina.json", ROOT / "slo_zgodovina.json", DATA / "slo_zgodovina.json", ROOT / "scripts" / "slo_zgodovina.json"]
    lst = {}
    for c in cands:
        if c.exists():
            lst = load_json(c, {})
            log(f"ZGODOVINA: seznam prebran iz {c}")
            if lst.get("imena"):
                break
    else:
        log("ZGODOVINA: datoteke slo_zgodovina.json ni nikjer. Iskano: " + ", ".join(str(c) for c in cands))
    for nm, sp_ in (lst.get("imena") or {}).items():
        HIST_NAMES[hist_key(nm)] = nm
        HIST_SPORT[nm] = str(sp_)
    for al, nm in (lst.get("vzdevki") or {}).items():  # drugacen zapis imena pri FIS/IBU (npr. Matjas namesto Matjaž)
        HIST_NAMES[hist_key(al)] = nm
    for cid_, nm_ in (lst.get("idji") or {}).items():
        HIST_IDS[str(cid_)] = nm_
    log(f"ZGODOVINA: na seznamu {len(HIST_NAMES)} slovenskih tekmovalcev (YUG), sezone od {args.hist_from} do {FIRST_SEASON - 1}")
    if not HIST_NAMES:
        log("Seznam je prazen (scripts/slo_zgodovina.json) - koncujem.")
        return 1
    DATA.mkdir(exist_ok=True)
    hraces = {r["id"]: r for r in load_json(DATA / "zgodovina.json", [])}
    hstate = load_json(DATA / "state_zgodovina.json", {"seen": {}})
    hstate.setdefault("seen", {})
    if args.force:
        hstate["seen"] = {}
        log("ZGODOVINA: --force, vse tekme se preberejo znova (seznam obdelanih pocisceno)")
    extra_names = {}

    def save():
        allowed = set(HIST_NAMES.values())  # v zgodovini so samo tekmovalci z nasega seznama
        for r_ in list(hraces.values()):
            r_["res"] = [x for x in r_["res"] if x["n"] in allowed]
            if not r_["res"]:
                del hraces[r_["id"]]
        hist_drop_duplicates(hraces)
        rs = sorted(hraces.values(), key=lambda r: (r["d"], r["id"]))
        (DATA / "zgodovina.json").write_text("[\n" + ",\n".join(json.dumps(r, ensure_ascii=False) for r in rs) + "\n]\n", encoding="utf-8")
        (DATA / "state_zgodovina.json").write_text(json.dumps(hstate, ensure_ascii=False) + "\n", encoding="utf-8")
        unk = [{"ime": v[0], "competitorid": v[1], "uvrstitev_top10": v[2], "panoge": sorted(v[3])}
               for v in sorted(HIST_UNKNOWN.values(), key=lambda v: -v[2])]
        (DATA / "zgodovina_neznani.json").write_text(json.dumps(unk, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    stopped = False
    for code in ([] if args.hist_check else range(FIRST_SEASON - 1, args.hist_from - 1, -1)):
        for sk in ("alpine", "jumping", "nordic", "xc"):
            HIST_STATS.clear()
            res = process_season(code, sk, hraces, hstate, "WC", f"Zgodovina {season_code_label(code)}", True, extra_names, deadline)
            log(f"  [stanje strani] {season_code_label(code)} {sk}: {dict(HIST_STATS)}")
            if res is None:
                stopped = True
                break
            save()
        if stopped:
            break
        for cat in ("OWG", "WSC"):  # olimpijske igre in svetovna prvenstva (oznaka SP/OI v zgodovini)
            for sk in ("alpine", "jumping", "nordic", "xc"):
                HIST_STATS.clear()
                res = process_season(code, sk, hraces, hstate, cat, f"Zgodovina {cat} {season_code_label(code)}", True, extra_names, deadline)
                log(f"  [stanje strani] {cat} {season_code_label(code)} {sk}: {dict(HIST_STATS)}")
                if res is None:
                    stopped = True
                    break
                save()
            if stopped:
                break
        if stopped:
            break
        if code >= 1978:
            res = process_biathlon(code, hraces, hstate, extra_names, deadline, True, f"Zgodovina {season_code_label(code)}")
            if res is None:
                stopped = True
                break
            save()
    if not stopped:
        try:
            hist_fill_from_athletes(hraces, args.hist_from, deadline)
        except Exception as ex:
            log(f"ZGODOVINA preverjanje: napaka {ex!r}")
    hist_drop_duplicates(hraces)
    save()
    if stopped:
        log("Casovna omejitev dosezena: shranjeno. Ponovni zagon nadaljuje.")
    log(f"ZGODOVINA: tekem s slovenskimi uvrstitvami: {len(hraces)}")
    for v in sorted(HIST_UNKNOWN.values(), key=lambda v: -v[2])[:80]:
        log(f"  YUG/SLO v top 10, ni na seznamu: {v[0]} (competitorid {v[1]}) x{v[2]} {sorted(v[3])}")
    for v in HIST_ODD.values():
        log(f"  ime je na seznamu, a ima pri tekmi drugo drzavo: {v[0]} {sorted(v[1])}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["weekly", "backfill"], default="weekly")
    ap.add_argument("--from-season", type=int, default=1992, help="zimska sezona: koda = koncno leto (1992 = 1991/92)")
    ap.add_argument("--no-summer", action="store_true", help="preskoci poletno sezono (Grand Prix)")
    ap.add_argument("--max-minutes", type=int, default=330)
    ap.add_argument("--reset-sport", help="(alpine, jumping, nordic, xc ali vec z vejicami) zavrze zbrane podatke tega sporta (zimske in poletne) in jih zbere znova")
    ap.add_argument("--refilter", action="store_true", help="ponovno preveri ze shranjene tekme z novim filtrom in odstrani neprave")
    ap.add_argument("--recheck", help="odstrani te tekme iz seznama ze obdelanih (npr. AL:49869,JP:4401), da se obdelajo znova")
    ap.add_argument("--probe", help="samo bere oznake vrst za tekme, npr. JP:6696,JP:7566")
    ap.add_argument("--redo", action="store_true", help="ponovno prebere ekipne tekme OWG/WSC iz REDO_CHAMP_RACES")
    ap.add_argument("--champs", action="store_true", help="zbere samo olimpijske igre (OWG) in svetovna prvenstva (WSC) od sezone --from-season")
    ap.add_argument("--probe-spec", help="PR:CC:4316,AT:CC:64404:2019,PF:CC:33935,PC:CC:2014:OWG (razclenitev tekme, stran sportnika, ekipa, dogodki)")
    ap.add_argument("--probe-find", help="SEKTOR:raceid[:competitorid], npr. AL:109199:146979,NK:2949,AL:131579")
    ap.add_argument("--list-names", action="store_true", help="izpise vsa imena tekmovalcev (za popravke sumnikov)")
    ap.add_argument("--biathlon", action="store_true", help="zbere samo biatlon (IBU) od sezone --from-season")
    ap.add_argument("--probe-ibu", help="IBU API: sezone, npr. 2526,0506,9293")
    ap.add_argument("--probe-cat", help="dogodki in tekme kategorije, npr. JP:2022:OWG,JP:2023:WSC,AL:2022:OWG")
    ap.add_argument("--probe-team2", help="zgradba ekipne tekme: JP:7460,JP:6853 ali alpski naslovi AL:2024")
    ap.add_argument("--probe-team", help="izpise ekipne tekme sezone, npr. JP:2026,AL:2026")
    ap.add_argument("--validate", action="store_true", help="po zbiranju primerja stetje z FIS Podiums")
    ap.add_argument("--check-races", action="store_true", help="vsako uvrstitev primerja s stranjo sportnika na FIS (po raceid)")
    ap.add_argument("--check-ibu", action="store_true", help="vsako biatlonsko uvrstitev primerja z IBU stranjo tekmovalca")
    ap.add_argument("--only-validate", action="store_true", help="samo preveri, brez zbiranja")
    ap.add_argument("--add-extra", action="store_true", help="doda tekme iz EXTRA_RACES (letalnice SFWC+WC), ki jih koledar ne navaja")
    ap.add_argument("--teams", action="store_true", help="ponovno obdela strani, ki so bile prej preskocene (ekipne tekme), brez brisanja posamicnih")
    ap.add_argument("--para", action="store_true", help="samo para tekmovalci (PAL, PCC): uvrstitve s strani sportnikov")
    ap.add_argument("--calendar", action="store_true", help="samo osvezi koledar svetovnega pokala (data/koledar.json)")
    ap.add_argument("--force-current", action="store_true", help="tekoca sezona: znova prebere vse tekme, tudi ze obdelane")
    ap.add_argument("--force", action="store_true", help="ponovno obdela tudi sezone, oznacene kot popolne")
    ap.add_argument("--history", action="store_true", help="zgodovina pred 1991/92 (YUG): slovenski tekmovalci s seznama scripts/slo_zgodovina.json, top 10 -> data/zgodovina.json")
    ap.add_argument("--hist-check", action="store_true", help="zgodovina: samo preveri po straneh sportnikov in doda manjkajoce uvrstitve (brez ponovnega zbiranja)")
    ap.add_argument("--summer-back", action="store_true", help="samo poletna sezona (Grand Prix) od SUMMER_FROM do danes")
    ap.add_argument("--hist-from", type=int, default=1967, help="zgodovina: najstarejsa sezona (koda = koncno leto)")
    args = ap.parse_args()
    if args.calendar:
        build_calendar(current_season_code(datetime.date.today()))
        return 0
    if args.probe_ibu:
        probe_ibu(args.probe_ibu)
        return 0
    if args.probe_spec:
        probe_spec(args.probe_spec)
        return 0

    if args.probe_find:
        probe_find(args.probe_find)
        return 0
    if args.probe_cat:
        probe_cat(args.probe_cat)
        return 0
    if args.probe_team2:
        probe_team2(args.probe_team2)
        return 0
    if args.probe_team:
        probe_team(args.probe_team)
        return 0
    if args.probe:
        probe(args.probe)
        return 0

    today = datetime.date.today()
    cur = current_season_code(today)
    code_of = {cfg["label"]: cfg["code"].lower() for cfg in SPORTS.values()}
    loaded = load_json(DATA / "races.json", [])
    loaded = [r for r in loaded if r["sport"] not in code_of
              or f"{code_of[r['sport']].upper()}:{r['fis']}" not in EXCLUDE_RACES]
    for r in loaded:  # stara oblika id "fis-123" je bila skupna za vse sporte; zdaj "al-123", "jp-123"
        if r["sport"] in code_of:
            r["id"] = f"{code_of[r['sport']]}-{r['fis']}"
    races = {r["id"]: r for r in loaded}
    state = load_json(DATA / "state.json", {"seen": {}})
    state.setdefault("seen", {})
    meta = load_json(DATA / "meta.json", {"coverage": {}})
    meta.setdefault("coverage", {})
    extra_names = load_json(DATA / "names.json", {})
    for r in races.values():  # imena s sumniki po identifikatorju (data/names.json) tudi na ze shranjenih tekmah
        for x in r["res"]:
            if "id" in x:
                x["n"] = fix_name(x["n"], x["id"], extra_names)
    deadline = time.time() + args.max_minutes * 60
    if args.para:
        collect_para(races, extra_names)
        save_all(races, state, meta, today)
        return 0

    if args.force_current:
        global FORCE_SEEN
        FORCE_SEEN = True
        log("--force-current: tekoca sezona se prebere znova (seznam obdelanih se ignorira)")

    if args.recheck:
        n_rc = 0
        for item in args.recheck.split(","):
            item = item.strip()
            if item and state["seen"].pop(item, None) is not None:
                n_rc += 1
            sec_, _, rid_ = item.partition(":")
            races.pop(f"{sec_.lower()}-{rid_}", None)
        log(f"Ponovna obdelava: {n_rc} tekem odstranjenih iz seznama obdelanih")

    if args.reset_sport:
        keys = [k.strip() for k in args.reset_sport.split(",") if k.strip()]
        n0 = len(races)
        for key in keys:
            if key == "biathlon":
                races = {k: r for k, r in races.items() if r["sport"] != BIATHLON}
                state["seen"] = {k: v for k, v in state["seen"].items() if not k.startswith("BT:")}
                for lab in meta["coverage"].values():
                    lab.pop(key, None)
                continue
            cfg = SPORTS[key]
            races = {k: r for k, r in races.items() if r["sport"] != cfg["label"]}
            state["seen"] = {k: v for k, v in state["seen"].items() if not k.startswith(cfg["code"] + ":")}
            for lab in meta["coverage"].values():
                lab.pop(key, None)
        log(f"Ponastavitev {args.reset_sport}: odstranjenih {n0 - len(races)} tekem")

    global TEAMS_DONE
    if args.teams:
        TEAMS_DONE = set(state.get("teams_done", []))
        args.mode, args.force = "backfill", True
        log(f"Ekipne tekme: ze ponovno obdelanih {len(TEAMS_DONE)} prej preskocenih strani")

    if args.refilter:
        finished_all, n = refilter(races, state, extra_names, deadline)
        log(f"Ponovni pregled: odstranjenih {n} tekem; oznake vrst: {CODES_SEEN}")
        if finished_all:
            state.pop("refiltered", None)
        save_all(races, state, meta, today)
        if finished_all and args.validate:
            validate(races, today, deadline)
        return 0

    if args.list_names:
        list_names(races)
        return 0

    if args.redo:
        n = redo_races(races, state, extra_names, REDO_CHAMP_RACES)
        log(f"Ponovno prebranih tekem: {n} od {len(REDO_CHAMP_RACES)}")
        save_all(races, state, meta, today)
        if args.validate:
            validate(races, today, deadline)
        return 0

    if args.add_extra:
        n = add_extra_races(races, state, extra_names)
        log(f"Dodatne tekme: dodanih {n}")
        save_all(races, state, meta, today)
        if args.validate:
            validate(races, today, deadline)
        return 0

    if args.only_validate:
        validate(races, today, deadline)
        return 0

    if args.check_races:
        check_races(races, today, deadline)
        return 0

    if args.check_ibu:
        check_biathlon(races, today, deadline)
        return 0

    if args.history:
        return run_history(args, today, deadline)
    if args.summer_back:
        args.mode, args.no_summer = "backfill", False

    jobs = []  # (code, sport, cat, label, finished)
    winter_codes = [cur] if args.mode == "weekly" else list(range(cur, args.from_season - 1, -1))
    if args.summer_back:
        winter_codes = []
    for code in winter_codes:
        for sk in WINTER_SPORTS:
            jobs.append((code, sk, "WC", season_code_label(code), code < cur))
    if not args.no_summer:
        summer_codes = [cur] if args.mode == "weekly" else list(range(cur, SUMMER_FROM - 1, -1))
        for code in summer_codes:
            if code < SUMMER_FROM:
                continue
            year = code - 1
            finished = today > datetime.date(year, 11, 1)
            for sk in SUMMER_SPORTS:
                jobs.append((code, sk, "GP", f"Poletje {year}", finished))

    CHAMP_NAMES = {"OWG": "Olimpijske igre", "WSC": "Svetovno prvenstvo"}
    champ_jobs = []
    for code in ([cur] if args.mode == "weekly" and not args.champs else list(range(cur, args.from_season - 1, -1))):
        for cat in ("OWG", "WSC"):
            for sk in ("alpine", "jumping", "nordic", "xc", "snowboard", "telemark", "freestyle"):
                champ_jobs.append((code, sk, cat, f"{CHAMP_NAMES[cat]} {code}", code < cur))
    if args.champs:
        jobs = champ_jobs
    elif args.summer_back:
        pass
    else:
        jobs = jobs + champ_jobs
    if args.biathlon:
        jobs = []
    bt_codes = [cur] if args.mode == "weekly" and not args.biathlon else list(range(cur, args.from_season - 1, -1))
    if args.summer_back:
        bt_codes = []
    for code in bt_codes:
        label = f"Biatlon {season_code_label(code)}"
        cov = meta["coverage"].setdefault(label, {})
        if not args.force and code < cur and cov.get("biathlon") == "popolno":
            continue
        result = process_biathlon(code, races, state, extra_names, deadline, code < cur, label)
        if result is None:
            log("Casovna omejitev dosezena: shranjujem in koncam. Ponovni zagon nadaljuje.")
            save_all(races, state, meta, today)
            return 0
        cov["biathlon"] = result
        save_all(races, state, meta, today)
    for code, sk, cat, label, finished in jobs:
        cov = meta["coverage"].setdefault(label, {})
        if not args.force and finished and cov.get(sk) == "popolno":
            continue
        result = process_season(code, sk, races, state, cat, label, finished, extra_names, deadline)
        if result is None:
            log("Casovna omejitev dosezena: shranjujem in koncam. Ponovni zagon nadaljuje.")
            save_all(races, state, meta, today)
            return 0
        cov[sk] = result
        save_all(races, state, meta, today)
    try:
        collect_para(races, extra_names)
    except Exception as ex:  # para ne sme ustaviti zbiranja ostalih panog
        log(f"PARA: napaka {ex!r}")
    add_extra_races(races, state, extra_names)
    if TEAMS_DONE is not None:
        state.pop("teams_done", None)
        log("Ekipne tekme: vse strani ponovno obdelane.")
    save_all(races, state, meta, today)
    if args.validate:
        validate(races, today, deadline)
    log(f"Konec. Tekem s slovenskimi uvrstitvami: {len(races)}; oznake vrst tekem: {CODES_SEEN}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
