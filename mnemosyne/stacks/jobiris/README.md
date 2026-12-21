# JobIris

Polls the Bundesagentur fuer Arbeit Jobsuche API and, for jobs abroad, the
EURES job search against configured search profiles and sends new matches as
ntfy notifications (per profile, `notify: false` keeps them on the board). Includes a web board
to view, sort and triage all jobs ever found.

Runs as two Docker services from a shared image:

- **jobiris-board**: long-running web UI (`board.py` + `templates/`),
  started via `docker compose up -d`
- **jobiris-monitor**: one-shot `job-monitor.py`, triggered by systemd timers
  via `docker compose run --rm`. The board's "Run" button starts the same
  script as a subprocess inside the board container (same image, `.env` and
  mounts), so the board needs no Docker socket.

---

## Setup on Mnemosyne

```bash
# 1. Stack lives under homelab-infra/mnemosyne/stacks/jobiris/
cd ~/homelab-infra/mnemosyne/stacks/jobiris

# 2. Create .env (never commit)
cp .env.example .env
nano .env

# 3. Build the shared image and start the board
docker compose up -d --build

# 4. First test run (no DB writes / no notification)
docker compose run --rm jobiris-monitor python3 /app/job-monitor.py --schedule daily --dry-run

# 5. Install systemd timers
sudo cp ../../systemd/jobiris/jobiris-monitor-* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now jobiris-monitor-daily.timer
sudo systemctl enable --now jobiris-monitor-weekly.timer
sudo systemctl enable --now jobiris-monitor-abroad.timer
```

The code is mounted as a volume at `/app`; `job-monitor.py` and
`search-profiles.yaml` are read fresh on every monitor run. After a push, the
Mnemosyne deploy handler rebuilds the image and recreates `jobiris-board` for
any changed file in this directory (it is the build context), so `board.py`,
templates and `requirements.txt` changes need no manual step. Check with
`journalctl -u webhook | grep result=` (`applied="jobiris"`).

---

## Manual run / debugging

```bash
# Manual monitor run
docker compose run --rm jobiris-monitor python3 /app/job-monitor.py --schedule daily

# Board logs
docker compose logs -f jobiris-board

# Monitor logs via systemd
journalctl -u jobiris-monitor-daily.service -n 50 --no-pager

# Logfile (shared volume)
tail -f /mnt/vault/jobiris/jobiris.log

# Inspect DB
sqlite3 /mnt/vault/jobiris/seen_jobs.db \
  "SELECT first_seen, titel, arbeitgeber, ort, salary, status FROM seen_jobs ORDER BY first_seen DESC LIMIT 10;"

# Yield per search term (first term that found a job; NULL = before tracking)
sqlite3 /mnt/vault/jobiris/seen_jobs.db \
  "SELECT search_term, status, COUNT(*) FROM seen_jobs GROUP BY search_term, status ORDER BY search_term;"

# Timer status
systemctl list-timers | grep jobiris
```

---

## File structure

```
stacks/jobiris/
├── job-monitor.py               # Monitor: API polling, dedup, ntfy
├── board.py                     # Board: Flask routes, DB queries, run trigger
├── templates/
│   ├── _header.html             # App header of every page: nav, actions, theme
│   ├── board.html               # Jobs page: metrics bar, list or map view
│   ├── _toolbar.html            # Saved views, search, filters, view switch
│   ├── _table.html              # List view: job table, bulk action bar
│   ├── _map.html                # Map view (Leaflet, OSM)
│   ├── _drawer.html             # Detail drawer of one job
│   ├── charts.html              # Charts (Chart.js)
│   └── run.html                 # Live run output page
├── static/jobiris.css           # Shared tokens, base and components
├── static/theme.js              # Colour theme (dark by default)
├── static/view.js               # Jobs view: list or map
├── static/map.js, map.css       # Map view: grouping, popups, styles
├── static/chartjs/              # Vendored Chart.js 4.4.1 (MIT)
├── static/leaflet/              # Vendored Leaflet 1.9.4 (BSD-2-Clause)
├── search-profiles.yaml         # Search profiles (terms, radii, tiers)
├── Dockerfile                   # Shared image for both services
├── docker-compose.yml
├── requirements.txt
├── .env                         # Secrets (gitignored)
└── .env.example
```

---

## Data

- Search profiles: `search-profiles.yaml` (in repo, no secrets)
- Dedup DB / board archive: `/mnt/vault/jobiris/seen_jobs.db` (SQLite)
- Log file: `/mnt/vault/jobiris/jobiris.log` (rotating, 1 MB x 5)
- Archive cap: no time-based expiry - `MAX_ENTRIES` (default 1000) caps the
  untriaged API jobs (`Neu`, `Archiviert`); beyond it the oldest of them are
  pruned. Triaged and manually entered jobs are kept and don't count toward
  the cap, so the table grows by them

---

## Customization

| What | Where | Rebuild? |
|---|---|---|
| Search terms, radii, profiles | `search-profiles.yaml` | No |
| Source per profile (`ba`, `eures`), EURES countries and text filter, ntfy per profile | `search-profiles.yaml` | No |
| Board design / layout | `static/jobiris.css` (shared), `templates/_header.html`, the page templates in `templates/` | No (deploy handler recreates the board) |
| ntfy topic/token | `.env` | No |
| Schedule | `mnemosyne/systemd/jobiris/jobiris-monitor-*.timer` (`OnCalendar`), then copy and `daemon-reload` | No |
| Archive cap | `MAX_ENTRIES` in `job-monitor.py` | No |
| Python dependencies | `requirements.txt` | Yes |

---

## Board

Web UI at `jobiris.home` with:
- **Metrics bar**: Gesamt / Heute / Interessant / Beworben / Mit Gehalt /
  Home-Office — all clickable (filter table or sort by column)
-  **Sortable columns**: date, title, company, location, distance, salary,
  tag, status. Title and company share one column, each with its own sort
  link; the table header sticks below the app header
- **Header**: a sticky bar, the same on every page (`templates/_header.html`):
  Jobs and Charts as one segmented control, the current page highlighted;
  Jobs keeps the current filters. On the jobs page it also holds
  + Stelle eintragen and Suche starten
- **Colour theme**: dark by default; the Hell / Dunkel switch top-right
  stores the choice in `localStorage`
- **Status dropdown**: Neu / Interessant / Beworben / Feedback ausstehend /
  Absage erhalten / Nicht relevant / Archiviert per row ("Archiviert" is set
  by the monitor's auto-archive). Absage erhalten, Nicht relevant and
  Archiviert are hidden by default but kept in the DB, so they won't re-notify.
  A dot shows the status colour, the same as the map markers
  (`MAP_STATUS_COLOURS` in `board.py`); the text stays neutral
- **Run trigger**: Suche starten opens a menu: Täglich / Wöchentlich /
  Ausland + dry-run checkbox, live output via JSON polling (works through
  any proxy). The run is a subprocess of the board: a recreate of
  `jobiris-board` (deploy) ends it, and the page reports the run as lost
- **+ Stelle eintragen**: adds a job found outside the BA search (title
  required; company, location, URL, salary, distance, home office, status,
  notes, description). Stored with `profile = manual` and tag `Manuell`,
  exempt from auto-archive and the archive cap. An `arbeitsagentur.de`
  jobdetail URL reuses its refnr, so the monitor won't report the job again.
  The optional description feeds the AI rating instead of the BA detail call.
  Entries can't be edited or deleted from the board.
- **Liste / Karte**: the switch in the toolbar shows the filtered jobs as
  the table or on an OpenStreetMap map, without a reload; filters, saved
  views and search work the same for both. The browser keeps the last
  choice (`localStorage`); `/?view=map` opens the map, and the old `/map`
  redirects there with its filters. Jobs closer than 40 px on
  screen merge into one circle, regrouped on every zoom: zoomed out a
  circle covers a region, zoomed in a street. The number in the circle
  counts its jobs, the colour is the most advanced status among them, the
  popup lists the jobs by place. Jobs without coordinates (manual entries,
  EURES jobs that could not be geocoded) are listed below the map. In dark
  mode a CSS filter darkens the tiles.
  Leaflet is vendored in `static/leaflet/`; the browser loads the tiles
  from `tile.openstreetmap.org` (attribution on the map, no prefetch, as
  the OSM tile usage policy requires).
- **Detail drawer** (`templates/_drawer.html`): a job title or row in the
  table, a job in a map popup or in the list without coordinates opens a
  panel from the right: status, key facts, AI rating with its reason (rate
  or re-rate there), notes, the job description, "Anzeige öffnen" and "Auf
  Karte zeigen". Notes save with the button, Ctrl+Enter, or when the panel
  closes. A status change reloads the page and reopens the panel
  (`#job=<refnr>` in the URL), unless the new status filters the job out.

Caddy site:

```caddy
jobiris.home {
  tls internal
  import lan_only
  reverse_proxy jobiris-board:8042 {
    flush_interval -1
    transport http {
      versions 1.1
    }
  }
}
```

Pi-hole DNS entry: `jobiris.home` → Mnemosyne's IP.

---

## API notes

Key quirks of the Jobsuche API v6 (reverse-engineered, undocumented):

- **`wo` requires umlauts**: `Koeln` → `UNGUELTIG` → 0 results.
  Use `Köln`, `München` etc., or use `koordinaten` instead.
- **`arbeitszeit=ho` is ineffective for IT roles**: returns 0 results even
  when jobs have `homeofficemoeglich: true`. Omitted from
  `search-profiles.yaml`;
  `home_office` is read from the response field instead.
- **Salary**: `gehaltsspanneVon`/`gehaltsspanneBis` (float, EUR/Jahr) where
  available; `verguetungsangabe` string enum as fallback (`KEINE_ANGABEN` =
  none).
- Results under `ergebnisliste` (not `stellenangebote` as in v4).
- City nested under `stellenlokationen[0].adresse.ort` (region suffix stripped).
- Browser-like `User-Agent` required — default `python-requests` UA triggers
  403 when filter params are present.
- `size` max 250; beyond-last-page returns HTTP 200 with empty list. The
  monitor fetches one page of 250 and logs a warning when `maxErgebnisse`
  exceeds it.
- **Job details** (used by the AI rating): v6 has no detail endpoint
  (`pc/v6/jobs/<refnr>` → 403). `pc/v4/jobdetails/<base64(refnr)>` works and
  returns the full text in `stellenangebotsBeschreibung` (tested 2026-11-24).
- No hard rate limit observed; `X-API-BLOCKED: 0` header present.

Full API reference: `BA_Jobsuche_API_v6.md`

### EURES

Jobs in other countries come from the job search of the EURES portal
(`source: eures` in `search-profiles.yaml`), in their own schedule `abroad`
(timer Mondays 07:30, Suche starten → Ausland), so a manual run doesn't trigger
the BA weekly profiles and their notifications. Its endpoints are the portal's
own: public and without a key, but undocumented and unsupported, so they may
change without notice. Reverse-engineered reference:
[rorar/EURES-API-Documentation](https://github.com/rorar/EURES-API-Documentation).
Tested 2026-12-13:

- Search: `POST europa.eu/eures/api/jv-searchengine/public/jv-search/search`,
  one request per country code (`locationCodes`), at most 50 results per page,
  `publicationPeriod` `LAST_DAY` … `LAST_MONTH`. The response carries the full
  description (HTML, stored as plain text in `description`).
- **Loose matching**: the words of a keyword are ORed, quotes change nothing,
  and single words match unrelated jobs. The monitor therefore keeps only hits
  whose text contains the term itself plus one of the profile's
  `require_any` words.
- Detail (`GET …/jv/id/<id>`), called once per new job: city and structured
  salary (amount, currency, `month` or no interval). Cities sent in capitals
  (NL: `'S-HERTOGENBOSCH`, `HENGELO OV`) are stored in their usual spelling
  (`'s-Hertogenbosch`, `Hengelo OV`). Only EUR amounts without
  a monthly interval go into `salary_from`, so the salary sort stays
  comparable.
- The country goes into the `land` column
  (BA jobs: `adresse.land`); the board shows it outside Germany, the search
  box and the location filter match it ("Österreich, Schweiz",
  "-Deutschland"), and the rating gets it as `Country`. Austrian jobs carry no city, only a NUTS-3
  code such as `AT312`: `ort` stores its region name (`Linz-Wels`), which the
  search box, the location filter, the map and the rating use like a city.
  Jobs stored with the code or a city in capitals: `backfill_eures_places.py`
  (run instructions in its header).
- **Geocoding**: EURES has no coordinates. The detail's first location is
  geocoded once per new job with Nominatim (`nominatim.openstreetmap.org`),
  structured query by postcode and country, then by town; Austrian NUTS-3
  codes map to their region's main town (`AT_NUTS3_REGIONS` in
  `job-monitor.py`). A job from another country without a city gets the
  place of its postcode as `ort` (Nominatim `city`, else `town`, `village`,
  `municipality`); without a postcode its NUTS code stays and the monitor
  logs a warning. An earlier job with the same `land` and `ort` serves as
  the cache, so each place is looked up once. Requests keep 1 s apart and
  send their own User-Agent, as the Nominatim usage policy requires. This
  fills `lat`, `lon` and the home distance, so EURES jobs show on the map
  and in the distance filters. A place Nominatim does not find, or an
  unknown NUTS code, stays without coordinates and logs a warning. The
  results (ODbL) stay in the private database. Jobs stored before
  geocoding: `backfill_coords.py` (run instructions in its header).
- Employer names are often missing or "siehe Beschreibung". For those jobs
  the monitor looks for the `ignore_employers` terms as whole words in the
  description and only flags a hit (`ANÜ? (Beschreibung): …`), because a
  client named in the ad matches too.
- Job links: `europa.eu/eures/portal/jv-se/jv-details/<id>?lang=de`; refnrs
  are stored as `eures-<id>`.

---

## Backup

`backup-services.sh` archives `/mnt/vault/jobiris/` (service `jobiris`), which
keeps job history and status assignments.

---

*Created with Claude · claude.ai*
