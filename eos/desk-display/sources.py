"""desk-display data sources: Prometheus, Alertmanager and calendars.

Eos collects its own data instead of asking a collector on Mnemosyne:
calendar titles never leave the device, and the clock and calendar keep
working when Mnemosyne is down. Runs in a background thread of the client
(Collector), so a slow or dead network never stalls the render loop.

Builds the document mock_state.json shows: overall, hosts, alerts, climate,
calendar. Prometheus and Alertmanager are read through Caddy (LAN only, GET).

Query helpers and the alert filter follow
mnemosyne/stacks/rack-display/collector/app.py. They move to shared/ once
both displays run (phase 4 of the concept).
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from typing import Any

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

# Today plus the seven days of the week page, with one day of margin.
CALENDAR_DAYS = 8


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


def fetch_calendar(url: str, name: str) -> list[dict]:
    """Events from one ICS link, recurrences expanded, for the coming days.

    Raises on network or parse errors: the caller keeps the last good copy.
    The libraries are imported here, so the client runs without them as long
    as no calendar is configured.
    """
    import icalendar
    import recurring_ical_events

    with urllib.request.urlopen(url, timeout=20) as response:
        calendar = icalendar.Calendar.from_ical(response.read())
    today = date.today()
    events = []
    for event in recurring_ical_events.of(calendar).between(
            today, today + timedelta(days=CALENDAR_DAYS)):
        if str(event.get("STATUS", "")).upper() == "CANCELLED":
            continue
        start = event["DTSTART"].dt
        all_day = not isinstance(start, datetime)
        if "DTEND" in event:
            end = event["DTEND"].dt
        elif "DURATION" in event:
            end = start + event["DURATION"].dt
        else:   # RFC 5545: a date lasts one day, a date-time no time at all
            end = start + timedelta(days=1) if all_day else start
        events.append({
            "start": _ical_iso(start),
            "end": _ical_iso(end),
            "title": str(event.get("SUMMARY", "")),
            "calendar": name,
            "all_day": all_day,
        })
    return events


# --------------------------------------------------------------------------
# background collector
# --------------------------------------------------------------------------

class Collector:
    """Refreshes homelab and climate every `refresh`, calendars every
    `calendar_refresh`, each keeping its last good copy on failure."""

    def __init__(self, prometheus: str, alertmanager: str, hosts: list[dict],
                 calendars: dict[str, str], refresh: float,
                 calendar_refresh: float):
        self.prometheus = prometheus.rstrip("/")
        self.alertmanager = alertmanager.rstrip("/")
        self.hosts = hosts
        # name -> ICS link. The links are secrets: never logged.
        self.calendar_urls = calendars
        self.refresh = refresh
        self.calendar_refresh = calendar_refresh
        self.lock = threading.Lock()
        self.homelab: dict = {}
        self.homelab_at = 0.0              # monotonic time of the last success
        self.calendars: dict[str, list[dict]] = {}
        self.calendar: list[dict] | None = None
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
            return document, self.homelab_at

    def _run(self) -> None:
        next_calendar = 0.0
        while not self._stop.is_set():
            # A dead thread would freeze the panel on old data, so nothing
            # may end this loop but stop().
            try:
                if self.calendar_urls and time.monotonic() >= next_calendar:
                    next_calendar = time.monotonic() + self.calendar_refresh
                    self.refresh_calendars()
                self.refresh_homelab()
            except Exception:
                LOG.exception("collector cycle failed")
            self._stop.wait(self.refresh)

    def refresh_homelab(self) -> None:
        try:
            hosts = fetch_hosts(self.prometheus, self.hosts)
            alerts = fetch_alerts(self.alertmanager)
            climate = fetch_climate(self.prometheus)
        except Exception as exc:  # noqa: BLE001 - any failure keeps the last copy
            # All or nothing: a half-updated page would mix two moments.
            # The footer shows how old the last good copy is.
            LOG.warning("homelab fetch failed: %s", exc)
            return
        document = {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "overall": overall(hosts, alerts),
            "hosts": hosts,
            "alerts": alerts,
            "climate": climate,
        }
        with self.lock:
            self.homelab = document
            self.homelab_at = time.monotonic()

    def refresh_calendars(self) -> None:
        for name, url in self.calendar_urls.items():
            try:
                self.calendars[name] = fetch_calendar(url, name)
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
