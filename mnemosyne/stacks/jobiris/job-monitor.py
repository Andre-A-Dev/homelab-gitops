#!/usr/bin/env python3
"""
job-monitor.py (JobIris)

Polls the Bundesagentur fuer Arbeit "Jobsuche" API and the EURES job search
for configured search profiles, deduplicates results against a local SQLite
database, and sends a digest notification via ntfy for any newly discovered
postings (per profile, see "notify" in search-profiles.yaml).

Usage:
    job-monitor.py --schedule daily
    job-monitor.py --schedule weekly
    job-monitor.py --schedule abroad
    job-monitor.py --schedule daily --dry-run
"""

import argparse
import html
import logging
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from logging.handlers import RotatingFileHandler
from pathlib import Path

import requests
import yaml

API_BASE = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service/pc/v6/jobs"
API_KEY = "jobboerse-jobsuche"  # public client id shared by all official frontends

# The API's WAF blocks the default "python-requests/x.x" User-Agent when
# additional filter params (arbeitszeit, angebotsart, veroeffentlichtseit)
# are present, returning 403. A browser-like User-Agent avoids this.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# EURES (EU job mobility portal): the portal's own search endpoints. Public,
# no key, but undocumented and unsupported - they may change without notice.
# Reverse-engineered: https://github.com/rorar/EURES-API-Documentation
EURES_SEARCH_URL = "https://europa.eu/eures/api/jv-searchengine/public/jv-search/search"
EURES_DETAIL_URL = "https://europa.eu/eures/api/jv-searchengine/public/jv/id/{id}"
EURES_PORTAL_URL = "https://europa.eu/eures/portal/jv-se/jv-details/{id}?lang=de"
EURES_PAGE_SIZE = 50  # API maximum
EURES_MAX_PAGES = 10  # per term and country; search_eures warns on truncation
EURES_REFNR_PREFIX = "eures-"  # keeps EURES ids apart from BA refnrs
# Country names stored in the land column; other codes are stored upper-case
COUNTRY_NAMES = {
    "de": "Deutschland",
    "at": "Österreich",
    "ch": "Schweiz",
    "nl": "Niederlande",
    "dk": "Dänemark",
}

# Geocoding of EURES jobs, which carry no coordinates. Nominatim usage policy:
# at most 1 request/s, an own User-Agent, results cached (the cache is
# seen_jobs itself, see geocode_eures_location). Results are ODbL.
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_USER_AGENT = "JobIris/1.0 (private homelab job board)"
NOMINATIM_DELAY = 1.0
# Austrian EURES jobs carry only a NUTS-3 region: code -> (region name, main
# town). The board shows the region name as ort, geocoding uses the main town.
# Codes and names from the Eurostat NUTS classification.
AT_NUTS3_REGIONS = {
    "AT111": ("Mittelburgenland", "Oberpullendorf"),
    "AT112": ("Nordburgenland", "Eisenstadt"),
    "AT113": ("Südburgenland", "Oberwart"),
    "AT121": ("Mostviertel-Eisenwurzen", "Amstetten"),
    "AT122": ("Niederösterreich-Süd", "Wiener Neustadt"),
    "AT123": ("Sankt Pölten", "St. Pölten"),
    "AT124": ("Waldviertel", "Krems an der Donau"),
    "AT125": ("Weinviertel", "Mistelbach"),
    "AT126": ("Wiener Umland/Nordteil", "Korneuburg"),
    "AT127": ("Wiener Umland/Südteil", "Mödling"),
    "AT130": ("Wien", "Wien"),
    "AT211": ("Klagenfurt-Villach", "Klagenfurt am Wörthersee"),
    "AT212": ("Oberkärnten", "Spittal an der Drau"),
    "AT213": ("Unterkärnten", "Wolfsberg"),
    "AT221": ("Graz", "Graz"),
    "AT222": ("Liezen", "Liezen"),
    "AT223": ("Östliche Obersteiermark", "Leoben"),
    "AT224": ("Oststeiermark", "Weiz"),
    "AT225": ("West- und Südsteiermark", "Leibnitz"),
    "AT226": ("Westliche Obersteiermark", "Judenburg"),
    "AT311": ("Innviertel", "Ried im Innkreis"),
    "AT312": ("Linz-Wels", "Linz"),
    "AT313": ("Mühlviertel", "Freistadt"),
    "AT314": ("Steyr-Kirchdorf", "Steyr"),
    "AT315": ("Traunviertel", "Vöcklabruck"),
    "AT321": ("Lungau", "Tamsweg"),
    "AT322": ("Pinzgau-Pongau", "Sankt Johann im Pongau"),
    "AT323": ("Salzburg und Umgebung", "Salzburg"),
    "AT331": ("Außerfern", "Reutte"),
    "AT332": ("Innsbruck", "Innsbruck"),
    "AT333": ("Osttirol", "Lienz"),
    "AT334": ("Tiroler Oberland", "Imst"),
    "AT335": ("Tiroler Unterland", "Kufstein"),
    "AT341": ("Bludenz-Bregenzer Wald", "Bludenz"),
    "AT342": ("Rheintal-Bodenseegebiet", "Dornbirn"),
}
# Place names EURES sends in capitals (NL): words kept lower case after the
# first one (Koog aan de Zaan, Frankfurt am Main), and the Dutch province
# suffixes that tell towns of the same name apart (Hengelo OV)
PLACE_PARTICLES = {"aan", "am", "an", "bij", "de", "den", "der", "het", "im", "in",
                   "op", "ten", "ter", "van"}
PLACE_PROVINCES = {"DR", "FL", "FR", "GLD", "GR", "LB", "NB", "NH", "OV", "UT", "ZH", "ZL"}
# Nominatim address fields that name the place of a postcode, most specific
# first; Danish postcodes carry only the municipality (Aarhus Kommune)
NOMINATIM_PLACE_FIELDS = ("city", "town", "village", "municipality")

DEFAULT_CONFIG = Path(__file__).resolve().parent / "search-profiles.yaml"
DEFAULT_DB = Path("/mnt/vault/jobiris/seen_jobs.db")
DEFAULT_LOG_FILE = Path("/mnt/vault/jobiris/jobiris.log")

MAX_ENTRIES = 1000  # cap on untriaged API jobs; the oldest are pruned beyond this
# Statuses the cap may delete; triaged jobs (Interessant, Beworben, ...) are kept
PRUNABLE_STATUSES = ("Neu", "Archiviert")
# profile value of jobs entered by hand on the board (board.py); exempt from
# auto_archive and prune_excess_entries
MANUAL_PROFILE = "manual"
REQUEST_TIMEOUT = 30
REQUEST_DELAY = 1.0  # seconds between API calls, be polite to a public service
PAGE_SIZE = 250  # API maximum; only page 1 is fetched, search_jobs warns on truncation
LOG_MAX_BYTES = 1_000_000  # 1 MB
LOG_BACKUP_COUNT = 5

log = logging.getLogger("jobiris")


def setup_logging(log_file: Path, tz_name: str = "UTC") -> None:
    """Log to stdout (picked up by journalctl) and, if writable, to a
    rotating logfile next to the dedup database.
    tz_name: IANA timezone name (e.g. 'Europe/Berlin'). Defaults to UTC."""
    import zoneinfo

    try:
        tz = zoneinfo.ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc
        print(f"Unknown timezone {tz_name!r}, falling back to UTC", file=sys.stderr)

    class _LocalFormatter(logging.Formatter):
        def formatTime(self, record, datefmt=None):
            dt = datetime.fromtimestamp(record.created, tz=tz)
            return dt.strftime(datefmt or "%Y-%m-%d %H:%M:%S,%f")[:-3]

    fmt = _LocalFormatter("%(asctime)s %(levelname)s %(message)s")
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    handlers[0].setFormatter(fmt)

    try:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(
            log_file, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUP_COUNT, encoding="utf-8"
        )
        fh.setFormatter(fmt)
        handlers.append(fh)
    except OSError as exc:
        print(f"Could not set up log file {log_file}: {exc}", file=sys.stderr)

    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True)


# --------------------------------------------------------------------------- #
# Config loading
# --------------------------------------------------------------------------- #

def load_config(path: Path) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def resolve_terms(config: dict, term_groups: list) -> list:
    """Flatten a list of term-group names (e.g. ['tier1', 'tier2']) into a
    single list of search strings."""
    terms = []
    for group in term_groups:
        terms.extend(config["search_terms"][group])
    return terms


def resolve_locations(config: dict, location_ref: str) -> list:
    """A location reference points to either a single location dict or a
    list of location dicts (e.g. relocation_clusters). Always return a list."""
    locations = config["locations"][location_ref]
    if isinstance(locations, dict):
        return [locations]
    return locations


# --------------------------------------------------------------------------- #
# SQLite dedup store
# --------------------------------------------------------------------------- #

def _ensure_columns(conn: sqlite3.Connection, table: str, columns: dict) -> None:
    """Add missing columns to an existing table. SQLite has no
    'ADD COLUMN IF NOT EXISTS', so check PRAGMA table_info first - this lets
    older databases (created before the board feature) pick up new columns
    without a manual migration step."""
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    for name, definition in columns.items():
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
    conn.commit()


def init_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS seen_jobs (
            refnr             TEXT PRIMARY KEY,
            titel             TEXT,
            arbeitgeber       TEXT,
            ort               TEXT,
            url               TEXT,
            lat               REAL,
            lon               REAL,
            distance_home_km  INTEGER,
            distance_home     TEXT,
            published_at      TEXT,
            salary            TEXT,
            salary_from       INTEGER,
            home_office       TEXT,
            ignore_match      TEXT,
            notes             TEXT,
            profile           TEXT,
            tag               TEXT,
            search_term       TEXT,
            status            TEXT DEFAULT 'Neu',
            status_changed_at TEXT,
            applied_at        TEXT,
            first_seen        TEXT
        )
        """
    )
    conn.commit()

    # Migration for databases created before the board feature
    _ensure_columns(conn, "seen_jobs", {
        "distance_home_km":  "INTEGER",
        "distance_home":     "TEXT",
        "published_at":      "TEXT",
        "salary":            "TEXT",
        "salary_from":       "INTEGER",
        "home_office":       "TEXT",
        "ignore_match":      "TEXT",
        "notes":             "TEXT",
        "tag":               "TEXT",
        "status":            "TEXT DEFAULT 'Neu'",
        "status_changed_at": "TEXT",
        "applied_at":        "TEXT",
        "lat":               "REAL",
        "lon":               "REAL",
        "search_term":       "TEXT",
        "land":              "TEXT",
        "description":       "TEXT",
    })
    return conn


def is_known(conn: sqlite3.Connection, refnr: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM seen_jobs WHERE refnr = ?", (refnr,)
    ).fetchone() is not None


def mark_seen(conn: sqlite3.Connection, job: dict, profile_name: str) -> None:
    status = job.get("_status", "Neu")
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """
        INSERT OR IGNORE INTO seen_jobs
            (refnr, titel, arbeitgeber, ort, land, url, lat, lon,
             distance_home_km, distance_home, published_at,
             salary, salary_from, home_office, description,
             ignore_match, notes, profile, tag, search_term,
             status, status_changed_at, applied_at, first_seen)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, NULL, ?)
        """,
        (
            job["refnr"],
            job["titel"],
            job["arbeitgeber"],
            job["ort"],
            job.get("land"),
            job["url"],
            job.get("lat"),
            job.get("lon"),
            job.get("distance_home_km"),
            job.get("distance_home"),
            job.get("published_at"),
            job.get("salary"),
            job.get("salary_from"),
            job.get("home_office"),
            job.get("description"),
            job.get("_ignore_match"),
            profile_name,
            job.get("_tag", profile_name),
            job.get("_search_term"),
            status,
            now,
            now,
        ),
    )
    conn.commit()


def prune_excess_entries(conn: sqlite3.Connection, max_entries: int = MAX_ENTRIES) -> int:
    """Keeps the board archive bounded: once there are more than max_entries
    untriaged API jobs (PRUNABLE_STATUSES, not manual), deletes the oldest of
    them (by first_seen). No time-based cutoff. Triaged and manual jobs are
    kept and not counted: counting them would shrink the room for untriaged
    jobs until a run deletes the jobs it just notified about, and the next
    run would report them again."""
    prunable = (
        f"status IN ({', '.join('?' * len(PRUNABLE_STATUSES))}) "
        "AND COALESCE(profile, '') != ?"
    )
    params = (*PRUNABLE_STATUSES, MANUAL_PROFILE)
    count = conn.execute(f"SELECT COUNT(*) FROM seen_jobs WHERE {prunable}", params).fetchone()[0]
    if count <= max_entries:
        return 0

    excess = count - max_entries
    cur = conn.execute(
        f"""
        DELETE FROM seen_jobs WHERE refnr IN (
            SELECT refnr FROM seen_jobs WHERE {prunable}
            ORDER BY first_seen ASC LIMIT ?
        )
        """,
        (*params, excess),
    )
    conn.commit()
    return cur.rowcount


ARCHIVE_STATUS = "Archiviert"


def auto_archive(conn: sqlite3.Connection, config: dict, dry_run: bool) -> int:
    """Move untouched jobs (status 'Neu') older than auto_archive.after_days
    (by first_seen) to 'Archiviert'. Jobs the user already triaged and jobs
    entered by hand (MANUAL_PROFILE) are never touched. Returns the number of affected rows (would-be count on dry runs)."""
    days = (config.get("auto_archive") or {}).get("after_days")
    if not days:
        return 0
    cutoff = (datetime.now(timezone.utc) - timedelta(days=int(days))).isoformat()
    if dry_run:
        return conn.execute(
            "SELECT COUNT(*) FROM seen_jobs WHERE status = 'Neu' AND first_seen < ? "
            "AND COALESCE(profile, '') != ?", (cutoff, MANUAL_PROFILE)
        ).fetchone()[0]
    cur = conn.execute(
        "UPDATE seen_jobs SET status = ?, status_changed_at = ? WHERE status = 'Neu' AND first_seen < ? "
        "AND COALESCE(profile, '') != ?",
        (ARCHIVE_STATUS, datetime.now(timezone.utc).isoformat(), cutoff, MANUAL_PROFILE),
    )
    conn.commit()
    return cur.rowcount


# --------------------------------------------------------------------------- #
# Bundesagentur Jobsuche API
# --------------------------------------------------------------------------- #

def search_jobs(term: str, location: dict, defaults: dict, veroeffentlichtseit):
    """Returns a list of raw job dicts, or None if the request failed."""
    params = {
        "was": term,
        "wo": location["wo"],
        "umkreis": location["umkreis"],
        "page": 1,
        "size": PAGE_SIZE,
        "pav": "false",
    }
    params.update(defaults)
    if veroeffentlichtseit is not None:
        params["veroeffentlichtseit"] = veroeffentlichtseit

    headers = {"X-API-Key": API_KEY, "User-Agent": USER_AGENT}

    try:
        resp = requests.get(API_BASE, headers=headers, params=params, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
    except requests.RequestException as exc:
        log.warning("API request failed (term=%r, wo=%r): %s", term, location["wo"], exc)
        return None

    data = resp.json()
    jobs = data.get("ergebnisliste", [])
    total = data.get("maxErgebnisse")
    if total is not None and total > len(jobs):
        log.warning(
            "Results truncated (term=%r, wo=%r): %d of %d fetched",
            term, location["wo"], len(jobs), total,
        )
    return jobs


def _location_name(location: dict) -> str:
    """v6 'stellenlokationen' entries nest the city under 'adresse'."""
    adresse = location.get("adresse", {})
    for source in (adresse, location):
        for key in ("ort", "ortsname", "region"):
            value = source.get(key)
            if value:
                return value
    return "(unknown)"


def _format_salary(raw: dict) -> str | None:
    """Extract salary from the v6 item. Prefer the structured
    gehaltsspanneVon/gehaltsspanneBis fields over the string enum
    verguetungsangabe, which is usually 'KEINE_ANGABEN'."""
    von = raw.get("gehaltsspanneVon")
    bis = raw.get("gehaltsspanneBis")
    if von is not None or bis is not None:
        if von and bis:
            return f"{int(von):,}–{int(bis):,} EUR/Jahr".replace(",", ".")
        if von:
            return f"ab {int(von):,} EUR/Jahr".replace(",", ".")
        if bis:
            return f"bis {int(bis):,} EUR/Jahr".replace(",", ".")

    # Fall back to the string enum
    verguetung = raw.get("verguetungsangabe")
    if not verguetung:
        return None
    if isinstance(verguetung, str):
        text = verguetung.strip()
        if not text or text.upper() in ("KEINE_ANGABEN", "KEINE_ANGABE"):
            return None
        return text.replace("_", " ").capitalize()
    return None


def _format_home_office(raw: dict) -> str | None:
    if not raw.get("homeofficemoeglich"):
        return None
    typ = raw.get("homeofficetyp")
    pct = raw.get("homeofficeprozent")
    if typ == "ANGABE_IN_PROZENT" and pct is not None:
        return f"Home office: {pct}%"
    if typ == "NACH_VEREINBARUNG":
        return "Home office: nach Vereinbarung"
    return "Home office möglich"


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    """Great-circle distance between two points in km, rounded to nearest km."""
    import math
    R = 6371
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    a = (math.sin(d_lat / 2) ** 2
         + math.cos(math.radians(lat1))
         * math.cos(math.radians(lat2))
         * math.sin(d_lon / 2) ** 2)
    return round(R * 2 * math.asin(math.sqrt(a)))


def normalize_job(
    raw: dict,
    search_wo: str | None = None,
    home_lat: float | None = None,
    home_lon: float | None = None,
) -> dict:
    refnr = raw["referenznummer"]

    locations = raw.get("stellenlokationen") or []
    lat = lon = None
    land = None
    if locations:
        ort_full = _location_name(locations[0])
        ort = ort_full.split(",")[0].strip()
        if len(locations) > 1:
            ort = f"{ort} (+{len(locations) - 1} more)"
        lat = locations[0].get("breite")
        lon = locations[0].get("laenge")
        # Upper-case enum such as "DEUTSCHLAND"
        land_raw = (locations[0].get("adresse") or {}).get("land")
        if land_raw:
            land = land_raw.replace("_", " ").title()
    else:
        ort = "(unknown)"

    url = raw.get("externeURL") or f"https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"

    # Real distance from home via Haversine (preferred, always comparable)
    distance_home_km = None
    if lat and lon and home_lat and home_lon:
        distance_home_km = _haversine_km(home_lat, home_lon, lat, lon)

    salary = _format_salary(raw)
    salary_from = raw.get("gehaltsspanneVon")
    if salary_from is not None:
        salary_from = int(salary_from)

    return {
        "refnr": refnr,
        "titel": raw.get("stellenangebotsTitel", "(no title)"),
        "arbeitgeber": raw.get("firma", "(unknown)"),
        "ort": ort,
        "land": land,
        "url": url,
        "lat": lat,
        "lon": lon,
        "distance_home_km": distance_home_km,
        "distance_home": f"{distance_home_km} km" if distance_home_km is not None else None,
        "published_at": raw.get("datumErsteVeroeffentlichung"),  # YYYY-MM-DD string
        "salary": salary,
        "salary_from": salary_from,
        "home_office": _format_home_office(raw),
    }


# --------------------------------------------------------------------------- #
# EURES job search
# --------------------------------------------------------------------------- #

def search_eures(term: str, country: str, publication_period: str | None):
    """Returns a list of EURES vacancy dicts for one keyword and country,
    or None if a request failed. The search ORs the words of a term and
    matches loosely, so callers filter the text themselves (eures_matches)."""
    jobs = []
    for page in range(1, EURES_MAX_PAGES + 1):
        # The portal sends every filter list, empty or not; sent the same way
        body = {
            "resultsPerPage": EURES_PAGE_SIZE,
            "page": page,
            "sortSearch": "MOST_RECENT",
            "keywords": [{"keyword": term, "specificSearchCode": "EVERYWHERE"}],
            "publicationPeriod": publication_period,  # LAST_DAY ... LAST_MONTH, None = all
            "locationCodes": [country],
            "occupationUris": [],
            "skillUris": [],
            "requiredExperienceCodes": [],
            "positionScheduleCodes": [],
            "sectorCodes": [],
            "educationAndQualificationLevelCodes": [],
            "positionOfferingCodes": [],
            "euresFlagCodes": [],
            "otherBenefitsCodes": [],
            "requiredLanguages": [],
            "minNumberPost": None,
            "sessionId": "jobiris",
            "requestLanguage": "de",
        }
        try:
            resp = requests.post(EURES_SEARCH_URL, json=body, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            log.warning("EURES request failed (term=%r, country=%r): %s", term, country, exc)
            return None

        batch = data.get("jvs") or []
        jobs.extend(batch)
        total = data.get("numberRecords") or 0
        if not batch or len(jobs) >= total:
            return jobs
        time.sleep(REQUEST_DELAY)

    log.warning(
        "EURES results truncated (term=%r, country=%r): %d of %d fetched",
        term, country, len(jobs), total,
    )
    return jobs


def fetch_eures_detail(eures_id: str) -> dict | None:
    """Full vacancy from the EURES detail endpoint (salary, city), or None."""
    try:
        resp = requests.get(EURES_DETAIL_URL.format(id=eures_id), timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        return resp.json()
    except (requests.RequestException, ValueError) as exc:
        log.warning("EURES detail fetch failed for %s: %s", eures_id, exc)
        return None


class _TextExtractor(HTMLParser):
    """Collects the text of an HTML fragment, one line per block element."""

    BLOCK_TAGS = {"p", "br", "li", "div", "tr", "h1", "h2", "h3", "h4", "ul", "ol"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def html_to_text(fragment: str) -> str:
    """EURES descriptions are HTML; the board shows and the rating reads plain text."""
    parser = _TextExtractor()
    parser.feed(fragment)
    parser.close()
    lines = (line.strip() for line in html.unescape("".join(parser.parts)).splitlines())
    return "\n".join(line for line in lines if line)


def _eures_title_and_text(jv: dict) -> tuple[str, str]:
    """Title and description of a search hit; translations as fallback."""
    title = jv.get("title") or ""
    description = jv.get("description") or ""
    for translation in (jv.get("translations") or {}).values():
        title = title or translation.get("title") or ""
        description = description or translation.get("description") or ""
    return title, description


def eures_matches(jv: dict, term: str, require_any: list) -> bool:
    """Local filter for the loose EURES search: the term itself must occur in
    title or description, plus one of require_any if that list is set."""
    title, description = _eures_title_and_text(jv)
    text = f"{title}\n{description}".lower()
    if term.lower() not in text:
        return False
    return not require_any or any(word.lower() in text for word in require_any)


def _country_name(code: str | None) -> str | None:
    if not code:
        return None
    return COUNTRY_NAMES.get(code.lower(), code.upper())


def place_case(name: str) -> str:
    """A place name sent in capitals ('S-HERTOGENBOSCH, HENGELO OV) in its
    usual spelling ('s-Hertogenbosch, Hengelo OV). Names with lower-case
    letters stay as sent."""
    if not name.isupper():
        return name

    def part(text: str) -> str:
        lower = text.lower()
        if lower in ("'s", "'t"):
            return lower
        if lower.startswith("ij"):  # Dutch digraph: IJmuiden, IJssel
            return "IJ" + lower[2:]
        return lower.capitalize()

    words = []
    for i, word in enumerate(name.split(" ")):
        if i and word in PLACE_PROVINCES:
            words.append(word)
        elif i and word.lower() in PLACE_PARTICLES:
            words.append(word.lower())
        else:
            words.append("-".join(part(p) for p in word.split("-")))
    return " ".join(words)


def normalize_eures_job(jv: dict, country: str) -> dict:
    """Board fields from a search hit. Salary and city need the detail
    endpoint: add_eures_detail fills them in for new jobs only."""
    title, description = _eures_title_and_text(jv)
    location_map = jv.get("locationMap") or {}
    land_code = next(iter(location_map), None) or country
    regions = [r for codes in location_map.values() for r in (codes or []) if r]
    region = regions[0].upper() if regions else None
    # NUTS code until the detail call sets the city; Austria has none, so its
    # jobs keep the region name
    ort = AT_NUTS3_REGIONS[region][0] if region in AT_NUTS3_REGIONS else region or "(unknown)"

    created = jv.get("creationDate")
    published_at = (
        datetime.fromtimestamp(created / 1000, tz=timezone.utc).date().isoformat()
        if created else None
    )

    return {
        "refnr": f"{EURES_REFNR_PREFIX}{jv['id']}",
        "titel": title or "(no title)",
        "arbeitgeber": (jv.get("employer") or {}).get("name") or "(unknown)",
        "ort": ort,
        "land": _country_name(land_code),
        "url": EURES_PORTAL_URL.format(id=jv["id"]),
        "lat": None,  # EURES has no coordinates: add_eures_detail geocodes
        "lon": None,
        "distance_home_km": None,
        "distance_home": None,
        "published_at": published_at,
        "salary": None,
        "salary_from": None,
        "home_office": None,
        "description": html_to_text(description) or None,
        "_eures_id": jv["id"],
    }


def _format_eures_salary(salaries: list) -> tuple[str | None, int | None]:
    """Display string and sortable EUR amount from EURES salary entries.
    The amount is only set for EUR without a monthly interval, so the salary
    sort stays comparable with the BA's EUR/Jahr values."""
    for entry in salaries:
        low, high = entry.get("minimumSalary"), entry.get("maximumSalary")
        if low is None and high is None:
            continue
        currency = (entry.get("currencyCode") or "").upper()
        interval = entry.get("payingIntervalCode")  # "month", "year" or None
        # "EUR/Monat", "CHF/Jahr", "EUR" (no interval given), "/Monat" (no currency)
        unit = currency + {"year": "/Jahr", "month": "/Monat"}.get(interval, "")

        def fmt(value: float) -> str:
            return f"{int(value):,}".replace(",", ".")

        if low and high:
            text = f"{fmt(low)}–{fmt(high)}"
        elif low:
            text = f"ab {fmt(low)}"
        else:
            text = f"bis {fmt(high)}"
        amount = int(low) if low and currency == "EUR" and interval in (None, "year") else None
        return f"{text} {unit}".strip().replace(" /", "/"), amount
    return None, None


def eures_profile(detail: dict) -> dict:
    """The vacancy profile of a detail response in its preferred language."""
    profiles = detail.get("jvProfiles") or {}
    return profiles.get(detail.get("preferredLanguage")) or next(iter(profiles.values()), {})


_last_nominatim_call = 0.0


def _nominatim(params: dict) -> tuple[float, float, str | None] | None:
    """(lat, lon, place name) of the first hit of a structured Nominatim
    query, or None. Keeps NOMINATIM_DELAY between requests, whichever caller
    sends them."""
    global _last_nominatim_call
    wait = _last_nominatim_call + NOMINATIM_DELAY - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    _last_nominatim_call = time.monotonic()
    try:
        resp = requests.get(
            NOMINATIM_URL,
            params={**params, "format": "jsonv2", "limit": 1, "addressdetails": 1},
            headers={"User-Agent": NOMINATIM_USER_AGENT},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        hits = resp.json()
        if not hits:
            return None
        address = hits[0].get("address") or {}
        name = next((address[f] for f in NOMINATIM_PLACE_FIELDS if address.get(f)), None)
        return float(hits[0]["lat"]), float(hits[0]["lon"]), name
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
        log.warning("Nominatim request failed (%s): %s", params, exc)
        return None


def locate_eures_job(conn: sqlite3.Connection, job: dict, locations: list,
                     home_lat, home_lon) -> bool:
    """Set lat, lon and the home distance of an EURES job from the location
    its ort names. Coordinates come from an earlier job with the same land and
    place, else from Nominatim: postcode first, then town. Austrian jobs have
    only a NUTS-3 region, geocoded as its main town. A job with neither city
    nor Austrian region gets the place of its postcode as ort. Returns True
    if placed."""
    if not locations:
        return False
    location = next((loc for loc in locations if loc.get("cityName")), locations[0])
    country = (location.get("countryCode") or "").lower()
    region = (location.get("region") or "").upper()
    postcode = location.get("postalCode")
    city = place_case(location.get("cityName") or "")
    region_name, region_town = AT_NUTS3_REGIONS.get(region, (region, None))
    town = city or region_town
    place = city or region_name  # the ort of the job, without "(+N more)"
    if not country or not (town or postcode):
        log.warning("EURES location without town or postcode (country=%r, region=%r), "
                    "left without coordinates: %s", country, region, job.get("titel"))
        return False

    row = conn.execute(
        "SELECT lat, lon FROM seen_jobs WHERE land IS ? AND (ort = ? OR ort LIKE ? || ' (+%') "
        "AND lat IS NOT NULL AND lon IS NOT NULL LIMIT 1",
        (job.get("land"), place, place),
    ).fetchone()
    hit = (row[0], row[1], None) if row else None
    if hit is None and postcode:
        hit = _nominatim({"postalcode": postcode, "country": country})
    if hit is None and town:
        hit = _nominatim({"city": town, "country": country})
    if hit is None:
        log.warning("No coordinates for %s/%s/%s: %s", country, postcode, town, job.get("titel"))
        return False

    job["lat"], job["lon"], postcode_place = hit
    if not town:  # ort is still the NUTS code of the search hit
        if postcode_place:
            more = f" (+{len(locations) - 1} more)" if len(locations) > 1 else ""
            job["ort"] = f"{postcode_place}{more}"
        else:
            log.warning("No place name for %s/%s, ort stays %s: %s",
                        country, postcode, job.get("ort"), job.get("titel"))
    if home_lat and home_lon:
        job["distance_home_km"] = _haversine_km(home_lat, home_lon, *coords)
        job["distance_home"] = f"{job['distance_home_km']} km"
    return True


def add_eures_detail(job: dict, conn: sqlite3.Connection, home_lat, home_lon) -> None:
    """Fill city, coordinates and salary of a new EURES job from the detail
    endpoint. A failed call keeps the search fields; the rating then reads
    the text."""
    detail = fetch_eures_detail(job["_eures_id"])
    if not detail:
        return
    profile = eures_profile(detail)

    locations = profile.get("locations") or []
    cities = [place_case(loc["cityName"]) for loc in locations if loc.get("cityName")]
    if cities:
        job["ort"] = cities[0]
        if len(locations) > 1:
            job["ort"] = f"{cities[0]} (+{len(locations) - 1} more)"
    locate_eures_job(conn, job, locations, home_lat, home_lon)

    salaries = (profile.get("offeredRemunerationPackage") or {}).get("salaries") or []
    job["salary"], job["salary_from"] = _format_eures_salary(salaries)


# Employer values that name no employer: EURES leaves the field empty, the
# Austrian PES fills in "siehe Beschreibung" (see description)
PLACEHOLDER_EMPLOYERS = ("(unknown)", "siehe beschreibung")


def description_employer_matches(job: dict, ignore_emp_terms: list) -> list:
    """ignore_employers terms found as whole words in the description of a
    job without a usable employer name. Word boundaries keep e.g. 'cgi' out
    of longer words; a client named in the ad can still match, so callers
    only flag."""
    if job["arbeitgeber"].strip().lower() not in PLACEHOLDER_EMPLOYERS:
        return []
    text = (job.get("description") or "").lower()
    return [t for t in ignore_emp_terms if re.search(rf"\b{re.escape(t)}\b", text)]


def collect_jobs(profile: dict, term: str, location: dict, defaults: dict,
                 home_lat, home_lon) -> tuple[int, list] | None:
    """One search of a profile's source. Returns (postings checked, normalized
    jobs), or None if the request failed."""
    if profile.get("source", "ba") == "eures":
        raw_jobs = search_eures(term, location["country"], profile.get("publication_period"))
        if raw_jobs is None:
            return None
        require_any = profile.get("require_any") or []
        return len(raw_jobs), [
            normalize_eures_job(jv, location["country"])
            for jv in raw_jobs if eures_matches(jv, term, require_any)
        ]

    raw_jobs = search_jobs(term, location, defaults, profile.get("veroeffentlichtseit"))
    if raw_jobs is None:
        return None
    return len(raw_jobs), [
        normalize_job(raw, search_wo=location.get("wo"), home_lat=home_lat, home_lon=home_lon)
        for raw in raw_jobs
    ]


# --------------------------------------------------------------------------- #
# Notification
# --------------------------------------------------------------------------- #

def send_ntfy_notifications(new_jobs_by_profile: dict) -> int:
    """Sends one ntfy notification per new job, with a Click header so
    tapping the notification opens the job posting directly. Returns the
    number of successfully sent notifications."""
    total = sum(len(jobs) for jobs in new_jobs_by_profile.values())
    if total == 0:
        log.info("No new jobs to notify, skipping notification.")
        return 0

    ntfy_url = os.environ.get("NTFY_URL", "https://ntfy.sh")
    ntfy_topic = os.environ.get("NTFY_TOPIC", "mnemosyne-jobiris")
    ntfy_token = os.environ.get("NTFY_TOKEN")

    base_headers = {}
    if ntfy_token:
        base_headers["Authorization"] = f"Bearer {ntfy_token}"

    sent = 0
    for jobs in new_jobs_by_profile.values():
        for job in jobs:
            # Don't notify for pre-rejected jobs
            if job.get("_status") == "Nicht relevant":
                continue
            extras = [
                e for e in (job.get("distance_home"), job.get("home_office"), job.get("salary"))
                if e
            ]
            body_lines = [job["arbeitgeber"], job["ort"]]
            if extras:
                body_lines.append(" | ".join(extras))
            body = "\n".join(body_lines)

            headers = {
                **base_headers,
                # ntfy expects header values as Latin-1/UTF-8 bytes; passing
                # raw str can raise on umlauts depending on the requests
                # version, so encode explicitly.
                "Title": f"[{job['_tag']}] {job['titel']}".encode("utf-8"),
                "Click": job["url"].encode("utf-8"),
                "Tags": "briefcase",
            }

            try:
                resp = requests.post(
                    f"{ntfy_url}/{ntfy_topic}",
                    data=body.encode("utf-8"),
                    headers=headers,
                    timeout=REQUEST_TIMEOUT,
                )
                resp.raise_for_status()
                sent += 1
            except requests.RequestException as exc:
                log.error("Failed to send ntfy notification for %s: %s", job["refnr"], exc)

            time.sleep(0.5)  # avoid bursting the ntfy server

    log.info("Sent %d/%d ntfy notification(s).", sent, total)
    return sent


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #

import json as _json  # avoid shadowing at module level; aliased for clarity


def write_last_run_status(
    schedule: str,
    total_checked: int,
    total_new: int,
    total_errors: int,
    dry_run: bool,
    total_archived: int = 0,
) -> None:
    """Write a small JSON status file read by the board to display last-run info."""
    status_path = DEFAULT_DB.parent / "last_run.json"
    payload = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "schedule": schedule,
        "total_checked": total_checked,
        "total_new": total_new,
        "total_errors": total_errors,
        "dry_run": dry_run,
        "total_archived": total_archived,
    }
    try:
        status_path.write_text(_json.dumps(payload, indent=2), encoding="utf-8")
    except OSError as exc:
        log.warning("Could not write last_run.json: %s", exc)


def run(config: dict, conn: sqlite3.Connection, schedule: str, dry_run: bool) -> None:
    defaults = config.get("defaults", {})
    profiles_to_run = [p for p in config["profiles"] if p["schedule"] == schedule]
    home = config.get("home", {})
    home_lat = home.get("lat")
    home_lon = home.get("lon")

    soft_ignore = config.get("soft_ignore", {})
    ignore_terms = [t.lower() for t in soft_ignore.get("terms", [])]
    ignore_action = soft_ignore.get("action", "flag")

    ignore_emp = config.get("ignore_employers", {})
    ignore_emp_terms = [t.lower() for t in ignore_emp.get("terms", [])]
    ignore_emp_action = ignore_emp.get("action", "pre-reject")  # "flag" or "pre-reject"

    if not profiles_to_run:
        log.warning("No profiles configured for schedule=%s - nothing to do.", schedule)
        return

    log.info("Starting JobIris run (schedule=%s, %d profile(s))", schedule, len(profiles_to_run))

    new_jobs_by_profile = {}
    silent_profiles: set[str] = set()  # profiles with notify: false
    seen_this_run: set[str] = set()   # dedup within one run (needed for dry runs, no DB writes)
    total_checked = 0
    total_errors = 0

    for profile in profiles_to_run:
        terms = resolve_terms(config, profile["terms"])
        locations = resolve_locations(config, profile["location"])
        tag = profile.get("tag", profile["name"])
        if not profile.get("notify", True):
            silent_profiles.add(profile["name"])

        profile_checked = 0
        profile_new = 0
        profile_errors = 0

        for term in terms:
            for location in locations:
                result = collect_jobs(profile, term, location, defaults, home_lat, home_lon)
                if result is None:
                    profile_errors += 1
                else:
                    checked, jobs = result
                    profile_checked += checked
                    for job in jobs:
                        if job["refnr"] in seen_this_run or is_known(conn, job["refnr"]):
                            continue
                        seen_this_run.add(job["refnr"])
                        if job.get("_eures_id"):
                            add_eures_detail(job, conn, home_lat, home_lon)
                            time.sleep(REQUEST_DELAY)
                        job["_tag"] = tag
                        # First term that found the job; later matches are deduped
                        job["_search_term"] = term

                        # Employer ignore: check arbeitgeber against ignore_emp_terms
                        arbeitgeber_lower = job["arbeitgeber"].lower()
                        emp_matches = [t for t in ignore_emp_terms if t in arbeitgeber_lower]
                        if emp_matches:
                            job["_ignore_match"] = f"ANÜ: {', '.join(emp_matches)}"
                            job["_status"] = "Nicht relevant" if ignore_emp_action == "pre-reject" else "Neu"
                            log.info(
                                "  %s employer: %s | matched: %s",
                                ignore_emp_action, job["arbeitgeber"], ", ".join(emp_matches),
                            )
                        else:
                            # Soft ignore: check title against ignore_terms
                            titel_lower = job["titel"].lower()
                            matched_terms = [t for t in ignore_terms if t in titel_lower]
                            if matched_terms:
                                job["_ignore_match"] = ", ".join(matched_terms)
                                if ignore_action == "pre-reject":
                                    job["_status"] = "Nicht relevant"
                                    log.info(
                                        "  pre-reject: %s | matched: %s",
                                        job["titel"], job["_ignore_match"],
                                    )
                                else:
                                    job["_status"] = "Neu"
                                    log.info(
                                        "  flagged: %s | matched: %s",
                                        job["titel"], job["_ignore_match"],
                                    )
                            else:
                                job["_ignore_match"] = None
                                job["_status"] = "Neu"

                            # No usable employer name (EURES): look for the
                            # ignore list in the description, flag only
                            desc_matches = description_employer_matches(job, ignore_emp_terms)
                            if desc_matches:
                                note = f"ANÜ? (Beschreibung): {', '.join(desc_matches)}"
                                job["_ignore_match"] = ", ".join(filter(None, (job["_ignore_match"], note)))
                                log.info(
                                    "  flagged employer in description: %s | matched: %s",
                                    job["titel"], ", ".join(desc_matches),
                                )

                        new_jobs_by_profile.setdefault(profile["name"], []).append(job)
                        if not dry_run:
                            mark_seen(conn, job, profile["name"])
                        else:
                            extras = [
                                e for e in (job.get("distance_home"), job.get("home_office"), job.get("salary"))
                                if e
                            ]
                            extra_str = f" | {' | '.join(extras)}" if extras else ""
                            log.info(
                                "  new: %s | %s | %s%s",
                                job["titel"], job["arbeitgeber"], job["ort"], extra_str,
                            )
                        profile_new += 1
                time.sleep(REQUEST_DELAY)

        total_checked += profile_checked
        total_errors += profile_errors

        log.info(
            "Profile '%s' [%s]: %d posting(s) checked across %d search(es), %d new, %d failed request(s)",
            profile["name"], tag, profile_checked, len(terms) * len(locations), profile_new, profile_errors,
        )

    total_new = sum(len(jobs) for jobs in new_jobs_by_profile.values())
    log.info(
        "Run summary: %d profile(s), %d posting(s) checked, %d new match(es), %d failed request(s)",
        len(profiles_to_run), total_checked, total_new, total_errors,
    )

    archived = auto_archive(conn, config, dry_run)
    if archived:
        days = config["auto_archive"]["after_days"]
        log.info("%s %d untouched job(s) older than %d days.",
                 "Would archive" if dry_run else "Archived", archived, days)

    if dry_run:
        log.info("Dry run - skipping notification and database writes.")
        return

    for name in silent_profiles & new_jobs_by_profile.keys():
        log.info("Profile '%s': notify is off, %d new job(s) only on the board.",
                 name, len(new_jobs_by_profile[name]))
    send_ntfy_notifications({
        name: jobs for name, jobs in new_jobs_by_profile.items() if name not in silent_profiles
    })

    pruned = prune_excess_entries(conn)
    if pruned:
        log.info("Pruned %d oldest untriaged entr%s (cap %d).", pruned, "y" if pruned == 1 else "ies", MAX_ENTRIES)

    write_last_run_status(schedule, total_checked, total_new, total_errors, dry_run, archived)
    log.info("JobIris run finished.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Bundesagentur Jobsuche monitor")
    parser.add_argument(
        "--schedule", choices=["daily", "weekly", "abroad"], required=True,
        help="Which profile group to run",
    )
    parser.add_argument(
        "--config", type=Path,
        default=Path(os.environ.get("JOBIRIS_CONFIG", str(DEFAULT_CONFIG))),
        help="Path to search-profiles.yaml",
    )
    parser.add_argument(
        "--db", type=Path,
        default=Path(os.environ.get("JOBIRIS_DB", str(DEFAULT_DB))),
        help="Path to SQLite dedup database",
    )
    parser.add_argument(
        "--log-file", type=Path,
        default=Path(os.environ.get("JOBIRIS_LOG_FILE", str(DEFAULT_LOG_FILE))),
        help="Path to rotating log file (in addition to stdout)",
    )
    parser.add_argument(
        "--timezone",
        default=os.environ.get("JOBIRIS_TIMEZONE", "Europe/Berlin"),
        help="IANA timezone for log timestamps (default: Europe/Berlin)",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Run without writing to the database or sending notifications",
    )
    args = parser.parse_args()

    setup_logging(args.log_file, tz_name=args.timezone)

    config = load_config(args.config)
    conn = init_db(args.db)

    try:
        run(config, conn, args.schedule, args.dry_run)
    finally:
        conn.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
