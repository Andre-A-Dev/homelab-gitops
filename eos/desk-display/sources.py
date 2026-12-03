"""desk-display data sources: Prometheus, Alertmanager and calendars.

Eos collects its own data instead of asking a collector on Mnemosyne, so no
service there has to hold or relay calendar data or credentials. Runs in a
background thread of the client (Collector), so a slow or dead network never
stalls the render loop.

Builds the document mock_state.json shows: overall, hosts, alerts, climate,
climate_history, heating, rooms, calendar. Prometheus and Alertmanager are read through Caddy (LAN only, GET);
calendars from Nextcloud over CalDAV with Eos's own app password.

Query helpers and the alert filter follow
mnemosyne/stacks/rack-display/collector/app.py. They move to shared/ once
both displays run (phase 4 of the concept).
"""

from __future__ import annotations

import base64
import json
import logging
import threading
import time
import urllib.parse
import urllib.request
from datetime import UTC, date, datetime, timedelta
from typing import Any
from xml.etree import ElementTree

LOG = logging.getLogger("desk-display.sources")

# Same filter as the rack panel: the watchdog proves the pipeline, info
# alerts have their own ntfy route and would only add noise here.
WATCHDOG_ALERT = "Watchdog"
INFO_SEVERITY = "info"

# Netatmo exporter, verified against Prometheus 2026-11-16. "updated" is the
# Unix time of the reading itself; the client judges its age.
CLIMATE_MODULES = {"Office": "indoor", "Outdoor": "outdoor"}
CLIMATE_METRICS = {
    "netatmo_sensor_temperature_celsius": "temperature_c",
    "netatmo_sensor_humidity_percent": "humidity_pct",
    "netatmo_sensor_co2_ppm": "co2_ppm",
    "netatmo_sensor_updated": "updated",
}

# Viessmann exporter on Hephaestus (textfile collector), verified against
# Prometheus 2026-11-25. "updated" is the exporter's own Unix time, written
# every minute; the client judges its age. The mode is a number (0 hot water
# only, 1 reduced, 2 normal, 3 heating + hot water, 4 off).
HEATING_METRICS = {
    "viessmann_operating_mode_m1": "mode",
    "viessmann_temperature_hotwater_actual_celsius": "hotwater_c",
    "viessmann_temperature_hotwater_target_celsius": "hotwater_target_c",
    "viessmann_pump_storage_active": "storage_pump",
    "viessmann_pump_heating_active": "heating_pump",
    "viessmann_vt_soll_current_celsius": "flow_target_c",
    "viessmann_last_update_timestamp": "updated",
}

# Tado exporter, one series per zone (labels zone_id, zone_name), verified
# against Prometheus 2026-11-25. A zone without a target is switched off.
ROOM_METRICS = {
    "tado_temperature_measured_celsius": "temperature_c",
    "tado_temperature_set_celsius": "target_c",
    "tado_heating_power_percentage": "power_pct",
    "tado_humidity_measured_percentage": "humidity_pct",
    "tado_is_window_open": "window_open",
    "tado_is_zone_powered": "powered",
}

# Today plus the seven days of the week page, with one day of margin.
CALENDAR_DAYS = 8

# Climate history for the trends overlay: the last 24 h on a 5 min grid,
# 289 points per line for a plot ~970 px wide.
HISTORY_SPAN = 24 * 3600
HISTORY_STEP = 300


def _get(url: str, timeout: float = 5.0) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read())


# --------------------------------------------------------------------------
# homelab and climate
# --------------------------------------------------------------------------

def query(base: str, promql: str) -> list[dict]:
    """Instant query. Raises on failure: the caller keeps the last good copy."""
    payload = _get(f"{base}/api/v1/query?query=" + urllib.parse.quote(promql))
    if payload.get("status") != "success":
        raise RuntimeError(f"query rejected: {payload.get('error')}")
    return payload["data"]["result"]


def query_range(base: str, promql: str, start: float, end: float,
                step: int) -> list[dict]:
    """Range query. Raises on failure: the caller keeps the last good copy."""
    params = urllib.parse.urlencode(
        {"query": promql, "start": start, "end": end, "step": step})
    payload = _get(f"{base}/api/v1/query_range?{params}", timeout=10.0)
    if payload.get("status") != "success":
        raise RuntimeError(f"query rejected: {payload.get('error')}")
    return payload["data"]["result"]


def fetch_hosts(prometheus: str, hosts: list[dict]) -> list[dict]:
    """Up if any source has up == 1. Otherwise off (grey) when a source is
    marked ephemeral="true" in Prometheus, down (red) when not, so the
    expectation cannot disagree with prometheus.yml."""
    up, ephemeral = {}, set()
    for series in query(prometheus, "up"):
        metric = series["metric"]
        instance, job = metric.get("instance"), metric.get("job")
        if instance is None:
            continue
        up[(job, instance)] = float(series["value"][1]) > 0
        if metric.get("ephemeral") == "true":
            ephemeral.add(instance)
    result = []
    for entry in hosts:
        sources = entry.get("sources", [])
        if any(up.get((s.get("job"), s.get("instance"))) for s in sources):
            state = "up"
        elif any(s.get("instance") in ephemeral for s in sources):
            state = "off"
        else:
            state = "down"
        result.append({"name": entry["name"], "state": state})
    return result


def _unix_time(value: str | None) -> float | None:
    """Alertmanager's RFC 3339 time ("2026-11-19T09:46:23.085Z") or None."""
    try:
        return datetime.fromisoformat(value).timestamp() if value else None
    except ValueError:
        return None


def fetch_alerts(alertmanager: str) -> list[dict]:
    """Alertmanager rather than Prometheus ALERTS, so silences are respected."""
    raw = _get(f"{alertmanager}/api/v2/alerts"
               "?active=true&silenced=false&inhibited=false")
    alerts = []
    for item in raw:
        labels = item.get("labels", {})
        name = labels.get("alertname", "unknown")
        if name == WATCHDOG_ALERT or labels.get("severity") == INFO_SEVERITY:
            continue
        alerts.append({
            "name": name,
            "instance": labels.get("instance", ""),
            "severity": labels.get("severity", "warning"),
            "summary": item.get("annotations", {}).get("summary", ""),
            "since": _unix_time(item.get("startsAt")),
        })
    # Deterministic, so the banner does not swap between equal alerts.
    alerts.sort(key=lambda a: (0 if a["severity"] == "critical" else 1,
                               a["name"], a["instance"]))
    return alerts


def fetch_climate(prometheus: str) -> dict:
    """Room and outdoor climate in one query. A CO2 reading of 0 means "no
    value" from the exporter; it is passed on and the client treats it so."""
    climate: dict[str, dict] = {key: {} for key in CLIMATE_MODULES.values()}
    names = "|".join(CLIMATE_METRICS)
    modules = "|".join(CLIMATE_MODULES)
    for series in query(prometheus, f'{{__name__=~"{names}",module=~"{modules}"}}'):
        labels = series["metric"]
        target = climate.get(CLIMATE_MODULES.get(labels.get("module"), ""))
        field = CLIMATE_METRICS.get(labels.get("__name__"))
        if target is None or field is None:
            continue
        try:
            target[field] = float(series["value"][1])
        except (TypeError, ValueError, KeyError):
            continue
    return climate


def fetch_climate_history(prometheus: str, now: float) -> dict:
    """The last HISTORY_SPAN of temperature, humidity and CO2 in one range
    query, on a fixed grid: {"start", "step", "indoor": {field: [...]},
    "outdoor": {...}}. A missing step is None, and so is a CO2 reading of 0
    (the exporter's "no value"), so the plot shows a gap instead of a dive."""
    end = now - now % HISTORY_STEP
    start = end - HISTORY_SPAN
    count = HISTORY_SPAN // HISTORY_STEP + 1
    history: dict[str, Any] = {"start": start, "step": HISTORY_STEP}
    names = "|".join(name for name, field in CLIMATE_METRICS.items()
                     if field != "updated")
    modules = "|".join(CLIMATE_MODULES)
    for series in query_range(prometheus, f'{{__name__=~"{names}",module=~"{modules}"}}',
                              start, end, HISTORY_STEP):
        labels = series["metric"]
        module = CLIMATE_MODULES.get(labels.get("module", ""))
        field = CLIMATE_METRICS.get(labels.get("__name__", ""))
        if module is None or field is None:
            continue
        values: list[float | None] = [None] * count
        for at, value in series.get("values", []):
            index = round((float(at) - start) / HISTORY_STEP)
            if 0 <= index < count:
                values[index] = float(value)
        if field == "co2_ppm":
            values = [value or None for value in values]
        history.setdefault(module, {})[field] = values
    return history


def fetch_heating(prometheus: str) -> dict:
    """Hot water and heating circuit in one query. Empty when the exporter
    wrote no values (vclient got no answer): the collector keeps its last
    copy then."""
    heating: dict[str, float] = {}
    names = "|".join(HEATING_METRICS)
    for series in query(prometheus, f'{{__name__=~"{names}"}}'):
        labels = series["metric"]
        # The flow target comes in three bands; "min" is the heating curve
        # itself, the others add 10 and 20 K.
        if labels.get("band", "min") != "min":
            continue
        field = HEATING_METRICS.get(labels.get("__name__"))
        if field is None:
            continue
        try:
            heating[field] = float(series["value"][1])
        except (TypeError, ValueError, KeyError):
            continue
    return heating


def fetch_rooms(prometheus: str) -> list[dict]:
    """Every Tado heating zone in one query, in Tado's order (zone id)."""
    zones: dict[int, dict] = {}
    names = "|".join(ROOM_METRICS)
    for series in query(prometheus, f'{{__name__=~"{names}",zone_type="HEATING"}}'):
        labels = series["metric"]
        field = ROOM_METRICS.get(labels.get("__name__"))
        try:
            zone_id = int(labels["zone_id"])
            value = float(series["value"][1])
        except (TypeError, ValueError, KeyError):
            continue
        if field is None:
            continue
        zone = zones.setdefault(zone_id, {"name": labels.get("zone_name", "?")})
        zone[field] = value
    return [zones[key] for key in sorted(zones)]


def overall(hosts: list[dict], alerts: list[dict]) -> str:
    if any(a["severity"] == "critical" for a in alerts) or \
       any(h["state"] == "down" for h in hosts):
        return "critical"
    return "warning" if alerts else "ok"


# --------------------------------------------------------------------------
# calendars
# --------------------------------------------------------------------------

def _ical_iso(value: date | datetime) -> str:
    """All-day dates stay dates; floating times are read as local time."""
    if not isinstance(value, datetime):
        return value.isoformat()
    if value.tzinfo is None:
        value = value.astimezone()
    return value.isoformat()


DAV = "{DAV:}"
CALDAV = "{urn:ietf:params:xml:ns:caldav}"

# RFC 4791 calendar-query: only events in the window, and <expand> makes the
# server resolve recurrences into single instances (date-times in UTC), so
# Eos never downloads or expands the calendar's whole history.
CALENDAR_QUERY = """<?xml version="1.0" encoding="utf-8"?>
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <D:prop>
    <C:calendar-data>
      <C:expand start="{start}" end="{end}"/>
    </C:calendar-data>
  </D:prop>
  <C:filter>
    <C:comp-filter name="VCALENDAR">
      <C:comp-filter name="VEVENT">
        <C:time-range start="{start}" end="{end}"/>
      </C:comp-filter>
    </C:comp-filter>
  </C:filter>
</C:calendar-query>
"""


def calendar_window(today: date) -> tuple[str, str]:
    """Local midnight today to local midnight CALENDAR_DAYS later, in UTC."""
    start = datetime.combine(today, datetime.min.time()).astimezone()
    end = start + timedelta(days=CALENDAR_DAYS)
    fmt = "%Y%m%dT%H%M%SZ"
    return (start.astimezone(UTC).strftime(fmt), end.astimezone(UTC).strftime(fmt))


def fetch_calendar(url: str, name: str, auth: str | None) -> list[dict]:
    """Events of one CalDAV calendar for the coming days, recurrences expanded
    by the server.

    `url` is the calendar collection (Nextcloud: "Copy private link"), `auth`
    a ready "Basic ..." header. Raises on network, HTTP or parse errors: the
    caller keeps the last good copy. icalendar is imported here, so the
    client runs without it as long as no calendar is configured.
    """
    import icalendar

    start, end = calendar_window(date.today())
    request = urllib.request.Request(
        url, method="REPORT",
        data=CALENDAR_QUERY.format(start=start, end=end).encode(),
        headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"})
    if auth:
        request.add_header("Authorization", auth)
    with urllib.request.urlopen(request, timeout=20) as response:
        tree = ElementTree.fromstring(response.read())

    events, skipped = [], 0
    for data in tree.iter(f"{CALDAV}calendar-data"):
        if not (data.text or "").strip():
            continue
        for event in icalendar.Calendar.from_ical(data.text).walk("VEVENT"):
            if str(event.get("STATUS", "")).upper() == "CANCELLED":
                continue
            # One unreadable event (no DTSTART, say) is skipped, not allowed
            # to fail the calendar: that would pin the whole calendar to its
            # last copy for as long as the event stays in the window.
            try:
                events.append(_event(event, name))
            except (KeyError, TypeError, ValueError, AttributeError):
                skipped += 1
    if skipped:
        # A count only: the event itself would put its title in the log.
        LOG.warning("calendar %s: skipped %d unreadable events", name, skipped)
    return events


def _event(event: Any, name: str) -> dict:
    start_value = event["DTSTART"].dt
    all_day = not isinstance(start_value, datetime)
    if "DTEND" in event:
        end_value = event["DTEND"].dt
    elif "DURATION" in event:
        end_value = start_value + event["DURATION"].dt
    else:   # RFC 5545: a date lasts one day, a date-time no time at all
        end_value = start_value + timedelta(days=1) if all_day else start_value
    return {
        "start": _ical_iso(start_value),
        "end": _ical_iso(end_value),
        "title": str(event.get("SUMMARY", "")),
        "calendar": name,
        "all_day": all_day,
    }


def basic_auth(user: str, password: str) -> str | None:
    if not (user and password):
        return None
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


# --------------------------------------------------------------------------
# background collector
# --------------------------------------------------------------------------

class Collector:
    """Refreshes homelab, climate and heating every `refresh`, calendars
    every `calendar_refresh`, the climate history every `history_refresh`,
    each keeping its last good copy on failure."""

    def __init__(self, prometheus: str, alertmanager: str, hosts: list[dict],
                 calendars: dict[str, str], refresh: float,
                 calendar_refresh: float, calendar_auth: str | None = None,
                 history_refresh: float = 300.0):
        self.prometheus = prometheus.rstrip("/")
        self.alertmanager = alertmanager.rstrip("/")
        self.hosts = hosts
        # name -> CalDAV collection URL, plus one "Basic ..." header for all.
        # Neither is logged: the URL names the account, the header is the
        # app password.
        self.calendar_urls = calendars
        self.calendar_auth = calendar_auth
        self.refresh = refresh
        self.calendar_refresh = calendar_refresh
        self.history_refresh = history_refresh
        self.lock = threading.Lock()
        self.history: dict | None = None
        self.homelab: dict = {}
        self.homelab_at = 0.0              # monotonic time of the last success
        self.heating: dict = {}
        self.calendars: dict[str, list[dict]] = {}
        self.calendar: list[dict] | None = None
        # name -> Unix time of the last successful fetch, None until then.
        # A failed fetch keeps the last copy; this lets the client say how old
        # it is instead of showing old data as current.
        self.calendar_updated: dict[str, float | None] = dict.fromkeys(calendars)
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._run, name="desk-sources", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def snapshot(self) -> tuple[dict, float]:
        """The current document and when homelab data last arrived (0: never).

        The calendar list object only changes on a refresh, so the client's
        per-document parse cache stays valid between polls.
        """
        with self.lock:
            document = dict(self.homelab)
            if self.calendar is not None:
                document["calendar"] = self.calendar
            if self.calendar_updated:
                document["calendar_updated"] = dict(self.calendar_updated)
            if self.history is not None:
                document["climate_history"] = self.history
            return document, self.homelab_at

    def _run(self) -> None:
        next_calendar = next_history = 0.0
        while not self._stop.is_set():
            # A dead thread would freeze the panel on old data, so nothing
            # may end this loop but stop().
            try:
                if self.calendar_urls and time.monotonic() >= next_calendar:
                    next_calendar = time.monotonic() + self.calendar_refresh
                    self.refresh_calendars()
                self.refresh_homelab()
                # A failed fetch is retried on the next cycle, not after
                # history_refresh: at boot the network may not be up yet.
                if time.monotonic() >= next_history and self.refresh_history():
                    next_history = time.monotonic() + self.history_refresh
            except Exception:
                LOG.exception("collector cycle failed")
            self._stop.wait(self.refresh)

    def refresh_homelab(self) -> None:
        try:
            hosts = fetch_hosts(self.prometheus, self.hosts)
            alerts = fetch_alerts(self.alertmanager)
            climate = fetch_climate(self.prometheus)
            heating = fetch_heating(self.prometheus)
            rooms = fetch_rooms(self.prometheus)
        except Exception as exc:  # noqa: BLE001 - any failure keeps the last copy
            # All or nothing: a half-updated page would mix two moments.
            # The footer shows how old the last good copy is.
            LOG.warning("homelab fetch failed: %s", exc)
            return
        # The exporter misses about 1 % of its runs (2026-11-25) and then
        # writes no values at all. Without the last copy the heating page
        # would vanish for a poll; with it, its "updated" tells the age.
        if "mode" in heating:
            self.heating = heating
        document = {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "overall": overall(hosts, alerts),
            "hosts": hosts,
            "alerts": alerts,
            "climate": climate,
            "heating": self.heating,
            "rooms": rooms,
        }
        with self.lock:
            self.homelab = document
            self.homelab_at = time.monotonic()

    def refresh_history(self) -> bool:
        try:
            history = fetch_climate_history(self.prometheus, time.time())
        except Exception as exc:  # noqa: BLE001 - any failure keeps the last copy
            LOG.warning("climate history fetch failed: %s", exc)
            return False
        with self.lock:
            self.history = history
        return True

    def refresh_calendars(self) -> None:
        for name, url in self.calendar_urls.items():
            try:
                self.calendars[name] = fetch_calendar(url, name, self.calendar_auth)
                with self.lock:
                    self.calendar_updated[name] = time.time()
            except Exception as exc:  # noqa: BLE001 - parse errors too
                # Name the calendar, never the link. Only the type and an
                # HTTP status: some exception texts (InvalidURL, for one)
                # quote the URL.
                detail = type(exc).__name__
                if getattr(exc, "code", None):
                    detail += f" {exc.code}"
                LOG.warning("calendar %s: fetch failed (%s), keeping last copy",
                            name, detail)
        if self.calendars:
            merged = sorted((e for events in self.calendars.values() for e in events),
                            key=lambda e: e["start"])
            with self.lock:
                self.calendar = merged
