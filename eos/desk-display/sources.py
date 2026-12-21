"""desk-display data sources: Prometheus, Alertmanager, calendars and Gitea.

Eos collects its own data instead of asking a collector on Mnemosyne, so no
service there has to hold or relay calendar data or credentials. Runs in a
background thread of the client (Collector), so a slow or dead network never
stalls the render loop.

Builds the document mock_state.json shows: overall, hosts, alerts, climate,
climate_history, system_history, host_history, heating, rooms, printer, calendar, gitea. Prometheus and Alertmanager are read through Caddy (LAN only, GET);
calendars from Nextcloud over CalDAV with Eos's own app password; board and
contributions from the Gitea API with Eos's own read-only token.

Query helpers and the alert filter follow
mnemosyne/stacks/rack-display/collector/app.py. They move to shared/ once
both displays run (phase 4 of the concept).
"""

from __future__ import annotations

import base64
import bisect
import json
import logging
import os
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

LOG = logging.getLogger("desk-display.sources")

# Same filter as the rack panel: the watchdog proves the pipeline, so it is
# no alert but reported by its presence ("watchdog" in the document); info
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

# Prusa exporter (job prusa, label printer), the metrics of the rack
# collector's fetch_prusa(), verified against Prometheus 2026-12-08 while
# printing. Only prusa_up exists while the printer is off; the job series
# only while a job runs, not once it is FINISHED.
PRINTER_METRICS = {
    "prusa_up": "up",
    "prusa_job_progress_percent": "progress_pct",
    "prusa_job_time_remaining_seconds": "remaining_s",
    "prusa_job_time_printing_seconds": "printing_s",
    "prusa_temp_nozzle_celsius": "nozzle_c",
    "prusa_target_nozzle_celsius": "nozzle_target_c",
    "prusa_temp_bed_celsius": "bed_c",
    "prusa_target_bed_celsius": "bed_target_c",
    "prusa_axis_z_mm": "z_mm",
    "prusa_speed_percent": "speed_pct",
    "prusa_flow_percent": "flow_pct",
}
# One 0/1 series per state; the one at 1 is the printer's state.
PRINTER_STATE_METRIC = "prusa_printer_state"
# After a job: when it last printed and for how long, from the history (the
# job series are gone by then). 12 h back covers a FINISHED left overnight.
PRINTER_DONE_STATES = ("FINISHED", "STOPPED")
PRINTER_DONE_QUERIES = {
    "finished_at": ('max_over_time(timestamp(prusa_printer_state{job="prusa",'
                    'state="PRINTING"} == 1)[12h:1m])'),
    "printing_s": 'last_over_time(prusa_job_time_printing_seconds{job="prusa"}[12h])',
}
# The chamber's Shelly H&T (shelly-exporter, label device), verified
# 2026-12-08; the device name comes from desk.yml (printer.chamber_device).
CHAMBER_METRICS = {
    "shelly_temperature_celsius": "chamber_c",
    "shelly_humidity_percent": "chamber_humidity_pct",
}

# Today plus the seven days of the week page, with one day of margin.
CALENDAR_DAYS = 8

# Climate history for the trends overlay: the last 24 h on a 5 min grid,
# 289 points per line for a plot ~970 px wide.
HISTORY_SPAN = 24 * 3600
HISTORY_STEP = 300

# Eos's own CPU, RAM and SoC temperature for the system trends overlay, same
# grid; {host} is the node exporter's hostname label (source.system_host).
# CPU as the share of all modes, so idle and iowait count as idle like the
# options page's /proc/stat figure. Verified against Prometheus 2026-11-26.
SYSTEM_QUERIES = {
    "cpu_pct": '100 * (1 - sum(rate(node_cpu_seconds_total{{hostname="{host}",'
               'mode=~"idle|iowait"}}[5m])) / sum(rate(node_cpu_seconds_total'
               '{{hostname="{host}"}}[5m])))',
    "ram_pct": '100 * (1 - node_memory_MemAvailable_bytes{{hostname="{host}"}}'
               ' / node_memory_MemTotal_bytes{{hostname="{host}"}})',
    "temp_c": 'node_thermal_zone_temp{{hostname="{host}",zone="0"}}',
}

# The homelab page's figures per host, by instance: the rack panel's queries
# (collector/app.py), so both panels show the same numbers; CPU also from
# the Windows exporter (AstraeusNX booted into Windows). Temperature is the
# hottest hwmon sensor: thermal zone 0 is no CPU sensor everywhere (acpitz
# on Daidalos) and missing on AstraeusNX. Disk is the root filesystem, as in
# DiskSpaceWarning/Critical: a data drive (AstraeusNX's NTFS games disk,
# 87 %) is nobody's problem here. Verified against Prometheus 2026-12-01.
# Updates: pending apt packages (all origins; a host with none has no
# apt_upgrades_pending series, the cache timestamp times 0 stands in) and
# days since the last system-update run, as in SystemUpdateOverdue. All six
# servers, verified 2026-12-17.
HOST_FIGURES = {
    "cpu": ('100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)'
            ' or 100 - (avg by (instance) (rate(windows_cpu_time_total{mode="idle"}[5m]))'
            ' * 100)'),
    "mem": '100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)',
    "temp": "max by (instance) (node_hwmon_temp_celsius)",
    "disk": ('100 * (1 - node_filesystem_avail_bytes{fstype!="tmpfs",mountpoint="/"}'
             ' / node_filesystem_size_bytes{fstype!="tmpfs",mountpoint="/"})'),
    "updates": ('sum by (instance) (apt_upgrades_pending)'
                ' or max by (instance) (apt_package_cache_timestamp_seconds) * 0'),
    "update_days": '(time() - max by (instance) (system_update_last_run_timestamp_seconds)) / 86400',
}

# The same three for the host trends overlay (a tap on a host row), on the
# system history's grid; {host} is the instance of the host's node-exporter
# source in desk.yml. Unlike SYSTEM_QUERIES the rack panel's CPU (iowait
# counts as busy), so the plot ends where the row's figure stands.
# Verified against Prometheus 2026-12-01.
HOST_HISTORY_QUERIES = {
    "cpu_pct": ('100 - (avg(rate(node_cpu_seconds_total{{job="node-exporter",'
                'instance="{host}",mode="idle"}}[5m])) * 100)'),
    "ram_pct": ('100 * (1 - node_memory_MemAvailable_bytes{{job="node-exporter",'
                'instance="{host}"}} / node_memory_MemTotal_bytes{{job="node-exporter",'
                'instance="{host}"}})'),
    "temp_c": 'max(node_hwmon_temp_celsius{{job="node-exporter",instance="{host}"}})',
}

# The host overlay's network view, fetched with HOST_HISTORY_QUERIES on the
# same grid: network-health's gateway RTT (ms), loss toward the gateway and
# the internet (%) and the WLAN signal (dBm, WLAN hosts only). One series
# per host each; max() keeps it one line should a second appear. A host
# without network-health (the workstations) gets all None: no network view.
# Verified against Prometheus 2026-12-16: all six servers, 288 of 288 points
# in 24 h; signal on Eos and Hephaestus.
HOST_NETWORK_QUERIES = {
    "rtt_ms": ('1000 * max(network_health_ping_rtt_avg_seconds{{job="node-exporter",'
               'instance="{host}",target="gateway"}})'),
    "loss_gateway_pct": ('100 * max(network_health_ping_loss_ratio{{job="node-exporter",'
                         'instance="{host}",target="gateway"}})'),
    "loss_internet_pct": ('100 * max(network_health_ping_loss_ratio{{job="node-exporter",'
                          'instance="{host}",target="internet"}})'),
    "signal_dbm": 'max(network_health_wlan_signal_dbm{{job="node-exporter",instance="{host}"}})',
}

# The same for the system trends' network view, fetched with SYSTEM_QUERIES:
# {host} is the hostname label (source.system_host), as there. Verified
# against Prometheus 2026-12-16: eos, 288 of 288 points each in 24 h.
SYSTEM_NETWORK_QUERIES = {
    "rtt_ms": ('1000 * max(network_health_ping_rtt_avg_seconds{{hostname="{host}",'
               'target="gateway"}})'),
    "loss_gateway_pct": ('100 * max(network_health_ping_loss_ratio{{hostname="{host}",'
                         'target="gateway"}})'),
    "loss_internet_pct": ('100 * max(network_health_ping_loss_ratio{{hostname="{host}",'
                          'target="internet"}})'),
    "signal_dbm": 'max(network_health_wlan_signal_dbm{{hostname="{host}"}})',
}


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
    expectation cannot disagree with prometheus.yml. An up host also
    carries its HOST_FIGURES (cpu, mem, temp, disk in % and °C, updates
    and update_days) from the source that answers; a figure without a
    series is left out."""
    up, ephemeral = {}, set()
    for series in query(prometheus, "up"):
        metric = series["metric"]
        instance, job = metric.get("instance"), metric.get("job")
        if instance is None:
            continue
        up[(job, instance)] = float(series["value"][1]) > 0
        if metric.get("ephemeral") == "true":
            ephemeral.add(instance)
    figures = {key: {series["metric"].get("instance"): float(series["value"][1])
                     for series in query(prometheus, promql)}
               for key, promql in HOST_FIGURES.items()}
    result = []
    for entry in hosts:
        sources = entry.get("sources", [])
        live = next((s for s in sources if up.get((s.get("job"), s.get("instance")))), None)
        if live is not None:
            row = {"name": entry["name"], "state": "up"}
            row.update({key: values[live["instance"]] for key, values in figures.items()
                        if live.get("instance") in values})
            result.append(row)
            continue
        if any(s.get("instance") in ephemeral for s in sources):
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


def fetch_alerts(alertmanager: str) -> tuple[list[dict], bool]:
    """Alertmanager rather than Prometheus ALERTS, so silences are respected,
    and so are mute time intervals (Nextcloud's ServiceDown in the backup
    window). Those are per route, so only the alert groups know them: /alerts
    always reports an empty status.mutedBy (its handler passes none).
    /alerts/groups computes the mute at query time and drops muted groups
    with muted=false. Same query as the rack panel's collector.
    Info alerts are included; the caller keeps them out of the alert list.

    Also whether the watchdog fires: without it Alertmanager answers, but
    nothing proves Prometheus still evaluates rules, and "no alerts" would
    claim more than is known."""
    groups = _get(f"{alertmanager}/api/v2/alerts/groups"
                  "?active=true&silenced=false&inhibited=false&muted=false")
    # A route with continue: true puts one alert into several groups.
    raw = {item["fingerprint"]: item
           for group in groups for item in group.get("alerts", [])}
    alerts, watchdog = [], False
    for item in raw.values():
        labels = item.get("labels", {})
        name = labels.get("alertname", "unknown")
        if name == WATCHDOG_ALERT:
            watchdog = True
            continue
        alerts.append({
            "name": name,
            "instance": labels.get("instance", ""),
            "severity": labels.get("severity", "warning"),
            "summary": item.get("annotations", {}).get("summary", ""),
            "since": _unix_time(item.get("startsAt")),
            "fingerprint": item.get("fingerprint", ""),
            "household": labels.get("notify") == "appliance",
        })
    # Deterministic, so the banner does not swap between equal alerts.
    alerts.sort(key=lambda a: (0 if a["severity"] == "critical" else 1,
                               a["name"], a["instance"]))
    return alerts, watchdog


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
        values = on_grid(series, start, count)
        if field == "co2_ppm":
            values = [value or None for value in values]
        history.setdefault(module, {})[field] = values
    return history


def fetch_system_history(prometheus: str, host: str, now: float,
                         queries: dict[str, str] = SYSTEM_QUERIES) -> dict:
    """The last HISTORY_SPAN of one host's CPU, RAM and temperature
    (SYSTEM_QUERIES or HOST_HISTORY_QUERIES, each with its network queries),
    one range query each, on the climate history's grid:
    {"start", "step", "cpu_pct": [...], "ram_pct": [...], "temp_c": [...]},
    one list per query. A query without a series (host off the whole time)
    gives all None."""
    end = now - now % HISTORY_STEP
    start = end - HISTORY_SPAN
    count = HISTORY_SPAN // HISTORY_STEP + 1
    history: dict[str, Any] = {"start": start, "step": HISTORY_STEP}
    for field, promql in queries.items():
        result = query_range(prometheus, promql.format(host=host), start, end, HISTORY_STEP)
        history[field] = on_grid(result[0], start, count) if result else [None] * count
    return history


def on_grid(series: dict, start: float, count: int) -> list[float | None]:
    """A range query series as count values from start, one per
    HISTORY_STEP; a step without a sample is None (a gap in the plot)."""
    values: list[float | None] = [None] * count
    for at, value in series.get("values", []):
        index = round((float(at) - start) / HISTORY_STEP)
        if 0 <= index < count:
            values[index] = float(value)
    return values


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


def fetch_printer(prometheus: str, chamber_device: str = "") -> dict:
    """The printer in one query, plus the chamber climate and, after a job,
    when it ended and how long it printed: {"name", "up", "state", ...}
    with PRINTER_METRICS' fields where a series exists. Empty without the
    exporter's series; the client decides from "state" what to show."""
    printer: dict[str, Any] = {}
    names = "|".join([*PRINTER_METRICS, PRINTER_STATE_METRIC])
    for series in query(prometheus, f'{{__name__=~"{names}",job="prusa"}}'):
        labels = series["metric"]
        try:
            value = float(series["value"][1])
        except (TypeError, ValueError, KeyError):
            continue
        printer.setdefault("name", labels.get("printer", ""))
        if labels.get("__name__") == PRINTER_STATE_METRIC:
            if value == 1:
                printer["state"] = labels.get("state", "UNKNOWN")
            continue
        field = PRINTER_METRICS.get(labels.get("__name__"))
        if field is not None:
            printer[field] = value
    if printer.get("state") in PRINTER_DONE_STATES:
        for field, promql in PRINTER_DONE_QUERIES.items():
            result = query(prometheus, promql)
            if result:
                printer[field] = float(result[0]["value"][1])
    if chamber_device and printer.get("up"):
        names = "|".join(CHAMBER_METRICS)
        for series in query(prometheus,
                            f'{{__name__=~"{names}",device="{chamber_device}"}}'):
            field = CHAMBER_METRICS.get(series["metric"].get("__name__"))
            if field is not None:
                printer[field] = float(series["value"][1])
    return printer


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
# Gitea
# --------------------------------------------------------------------------
# Board and contributions of the Gitea page, with a read-only token of Eos's
# own (revocable for Eos alone, never logged).

GITEA_PAGE = 50            # Gitea's largest page (MAX_RESPONSE_ITEMS default)
GITEA_TEXT = 900           # characters of an issue's paragraphs kept for its overlay
CONTRIBUTION_WEEKS = 53    # the grid: this week and the 52 before it

_TASK = re.compile(r"^\s*[-*+]\s+\[([ xX])\]\s+(.*)$")
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
_MARKS = re.compile(r"\*\*|__|`")


def _plain(text: str) -> str:
    """Markdown inline markup reduced to its words: a link keeps its text,
    bold and code marks go."""
    return _MARKS.sub("", _LINK.sub(r"\1", text)).strip()


def issue_text(body: str | None) -> dict:
    """An issue body as plain text for the issue overlay: "text", its
    paragraphs (no headings, lists, quotes, tables or code, nor the
    paragraph leading into a list) up to GITEA_TEXT
    characters; "tasks", [done, total] over its checkboxes; "open_tasks",
    the open ones' texts, continuation lines included."""
    paragraphs: list[str] = []
    open_tasks: list[str] = []
    done = total = 0
    block: list[str] = []
    fence = in_list = False
    current: int | None = None         # the open task a continuation line extends

    def flush() -> None:
        # A paragraph ending in a colon leads into a list, which is not shown.
        if block and not block[-1].endswith(":"):
            paragraphs.append(_plain(" ".join(block)))
        block.clear()

    for line in (body or "").splitlines():
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            fence = not fence
            flush()
            in_list, current = False, None
            continue
        if fence:
            continue
        if not stripped:
            flush()
            in_list, current = False, None
            continue
        task = _TASK.match(line)
        if task:
            flush()
            in_list, total = True, total + 1
            if task.group(1) == " ":
                open_tasks.append(task.group(2).strip())
                current = len(open_tasks) - 1
            else:
                done, current = done + 1, None
            continue
        if _ITEM.match(line):
            flush()
            in_list, current = True, None
            continue
        if in_list and line[:1].isspace():
            if current is not None:
                open_tasks[current] += " " + stripped
            continue
        if stripped.startswith(("#", ">", "|")):
            flush()
            continue
        in_list, current = False, None
        block.append(stripped)
    flush()
    kept, length = [], 0
    for paragraph in paragraphs:
        if length >= GITEA_TEXT:
            break
        kept.append(paragraph[:GITEA_TEXT - length])
        length += len(paragraph)
    return {"text": kept, "tasks": [done, total],
            "open_tasks": [_plain(task) for task in open_tasks]}


def issue_entry(issue: dict) -> dict:
    """What the Gitea page, a column list and the issue overlay show of one
    open issue."""
    due = issue.get("due_date")
    return {
        "number": issue["number"], "title": issue.get("title", ""),
        "labels": [label.get("name", "") for label in issue.get("labels") or []],
        "milestone": (issue.get("milestone") or {}).get("title"),
        "due": due[:10] if due else None,
        "comments": int(issue.get("comments") or 0),
        "created_at": issue.get("created_at"), "updated_at": issue.get("updated_at"),
        **issue_text(issue.get("body")),
    }


def _gitea(base: str, path: str, token: str) -> tuple[Any, int | None]:
    """One GET under /api/v1: the JSON body and X-Total-Count (None without).
    Raises on failure: the caller keeps the last good copy."""
    request = urllib.request.Request(f"{base}/api/v1/{path}",
                                     headers={"Authorization": f"token {token}"})
    with urllib.request.urlopen(request, timeout=5.0) as response:
        total = response.headers.get("X-Total-Count")
        return json.loads(response.read()), int(total) if total else None


def _column_issues(base: str, path: str, token: str) -> list[dict]:
    """Every issue of one board column, open and closed, page by page."""
    issues, page = [], 1
    while True:
        items, total = _gitea(base, f"{path}?limit={GITEA_PAGE}&page={page}", token)
        issues += items
        if len(items) < GITEA_PAGE or len(issues) >= (total or 0):
            return issues
        page += 1


def contribution_days(heatmap: list[dict], today: date) -> dict:
    """Gitea's heatmap (15 min buckets, Unix seconds) as contributions per
    local day: {"start": ISO date of a Monday, "days": [count, ...]} up to
    today, CONTRIBUTION_WEEKS weeks."""
    start = today - timedelta(days=today.weekday() + 7 * (CONTRIBUTION_WEEKS - 1))
    days = [0] * ((today - start).days + 1)
    for bucket in heatmap:
        try:
            index = (datetime.fromtimestamp(float(bucket["timestamp"])).date() - start).days
            count = int(bucket["contributions"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= index < len(days):
            days[index] += count
    return {"start": start.isoformat(), "days": days}


def fetch_gitea(base: str, repo: str, project: int, token: str) -> dict:
    """The board of one repository project and the token owner's
    contributions: {"columns": [{"title", "open", "closed", "issues"}],
    "due": [{"number", "title", "due"}], "contributions": {...}}.

    Per column every issue, counted by its own state: the open ones (all
    of them into "issues", in board order, as issue_entry gives them; the
    column endpoint returns whole issues, labels and body included, so the
    column list and the issue overlay need no request of their own) and
    the closed ones, which stay in their column until
    moved. The column endpoint ignores a state filter both ways (Gitea
    28.4.0, verified 2026-11-27), hence no filter. "due" is every open issue with a
    due date, as Gitea gives it: a date, stored as the end of that day in
    UTC, so only its date part counts. The client picks what is due soon."""
    login = _gitea(base, "user", token)[0]["login"]
    columns, due = [], []
    listed, _ = _gitea(base, f"repos/{repo}/projects/{project}/columns", token)
    for column in sorted(listed, key=lambda c: c.get("sorting", 0)):
        path = f"repos/{repo}/projects/{project}/columns/{column['id']}/issues"
        listed = [issue for issue in _column_issues(base, path, token)
                  if not issue.get("pull_request")]
        issues = [issue for issue in listed if issue.get("state") == "open"]
        columns.append({
            "title": column.get("title", "?"), "open": len(issues),
            "closed": sum(issue.get("state") == "closed" for issue in listed),
            "issues": [issue_entry(issue) for issue in issues],
        })
        due += [{"number": issue["number"], "title": issue.get("title", ""),
                 "due": issue["due_date"][:10]}
                for issue in issues if issue.get("due_date")]
    heatmap, _ = _gitea(base, f"users/{urllib.parse.quote(login)}/heatmap", token)
    return {"columns": columns, "due": sorted(due, key=lambda item: item["due"]),
            "contributions": contribution_days(heatmap, date.today())}


# --------------------------------------------------------------------------
# notification feed
# --------------------------------------------------------------------------
# Entries: {"at": Unix time, "kind", "title", "detail", "severity"}, plus
# "start" for a resolved alert. Newest first in the state document.

def write_atomic(path: Path, text: str) -> None:
    """Temporary file, fsync, rename, fsync the directory: a power cut leaves
    the old or the new file, never half of one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    directory = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


class AlertLog:
    """Alert firings for the feed, recorded from Alertmanager while the
    client runs and kept in a file across restarts.

    Alertmanager keeps no history. Prometheus' ALERTS does, but knows neither
    silences nor mute intervals (Nextcloud's ServiceDown fires every night in
    the backup window) and carries no summary. The price: a firing that starts
    and ends while Eos is off is missing, Eos's own NodeDown first of all.
    """

    # While an alert fires, its "seen" is saved this often: after a restart
    # it closes at the time it was last seen, not at the restart.
    SAVE_FIRING = 300.0

    def __init__(self, path: Path, span: float):
        self.path, self.span = path, span
        self.events: dict[str, dict] = {}
        self.saved_at = 0.0
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.events = {event["key"]: event for event in stored["alerts"]}
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as exc:
            LOG.warning("feed log %s unreadable, starting empty: %s", path, exc)

    def track(self, alerts: list[dict], now: float) -> None:
        """One Alertmanager poll: a new firing opens an event, one gone since
        the last poll closes at the time it was last seen."""
        current, changed = set(), False
        for alert in alerts:
            # The fingerprint is the label set; a later firing of the same
            # alert is a new event, told apart by its start.
            key = f"{alert['fingerprint']}@{alert['since']}"
            current.add(key)
            event = self.events.get(key)
            if event is None:
                event = self.events[key] = {
                    "key": key, "start": alert["since"] or now, "end": None,
                    **{field: alert[field] for field in
                       ("name", "instance", "severity", "summary", "household")}}
                changed = True
            event["seen"] = now
        for key, event in self.events.items():
            if event["end"] is None and key not in current:
                event["end"] = event.get("seen", now)
                changed = True
        for key in [key for key, event in self.events.items()
                    if (event["end"] or now) < now - self.span]:
            del self.events[key]
            changed = True
        firing = any(event["end"] is None for event in self.events.values())
        if changed or (firing and now - self.saved_at > self.SAVE_FIRING):
            self.saved_at = now
            try:
                write_atomic(self.path, json.dumps({"alerts": list(self.events.values())}))
            except OSError as exc:
                LOG.warning("feed log %s not saved: %s", self.path, exc)

    def items(self) -> list[dict]:
        """An info alert (a finished washer) is an entry when it starts; any
        other alert once it is resolved: while it fires, it is in the alert
        list above the feed."""
        items = []
        for event in self.events.values():
            if event["severity"] == INFO_SEVERITY:
                items.append({"at": event["start"],
                              "kind": "household" if event["household"] else "notice",
                              "title": event["summary"] or event["name"], "detail": "",
                              "severity": INFO_SEVERITY})
            elif event["end"] is not None:
                items.append({"at": event["end"], "start": event["start"], "kind": "alert",
                              "title": f"{event['name']} resolved",
                              "detail": " · ".join(part for part in
                                                   (event["instance"], event["summary"]) if part),
                              "severity": event["severity"]})
        return items


# Backups, updates, prints and deploys come from Prometheus, so they are
# complete however long Eos was off. Hourly samples: a run's timestamp gauge
# holds its value until the next run, hours later (prints: see PRINT_STEP).
FEED_STEP = 3600

# Backup runs of a night, in the order the entry lists them.
BACKUP_RUNS = (
    ("backup_last_success_timestamp", "local"),
    ("restic_offsite_last_success_timestamp", "offsite"),
    ("backup_verify_last_run_timestamp", "verified"),
    ("restic_maintenance_last_run_timestamp", "maintenance"),
)
# A run is fine when these read 0 at its first sample; otherwise its label.
BACKUP_CHECKS = {
    "backup_verify_last_run_timestamp":
        (("backup_verify_exit_code", "backup_verify_fail_count"), "verify failed"),
    "restic_maintenance_last_run_timestamp":
        (("restic_maintenance_exit_code",), "maintenance failed"),
}
UPDATE_METRICS = ("system_update_last_run_timestamp_seconds",
                  "system_update_packages_upgraded_total",
                  "system_update_exit_code", "system_update_reboot_required")


def _hourly(prometheus: str, names: list[str], start: float,
            end: float) -> list[tuple[dict, dict[float, float]]]:
    """(labels, {sample time: value}) per series of the named metrics."""
    result = query_range(prometheus, f'{{__name__=~"{"|".join(names)}"}}',
                         start, end, FEED_STEP)
    return [(series["metric"], {float(at): float(value) for at, value in series["values"]})
            for series in result]


def _runs(samples: dict[float, float], start: float,
          end: float) -> list[tuple[float, float]]:
    """Each distinct value of a timestamp gauge inside [start, end] with the
    first sample that showed it: [(run time, sample time)]."""
    runs: dict[float, float] = {}
    for at in sorted(samples):
        if start <= samples[at] <= end:
            runs.setdefault(samples[at], at)
    return sorted(runs.items())


def backup_events(prometheus: str, start: float, end: float) -> list[dict]:
    """One entry per night: every backup run of that date."""
    names = [metric for metric, _ in BACKUP_RUNS]
    names += [check for checks, _ in BACKUP_CHECKS.values() for check in checks]
    series = {labels["__name__"]: samples
              for labels, samples in _hourly(prometheus, names, start, end)}
    nights: dict[date, list[tuple[str, float, bool]]] = {}
    for metric, label in BACKUP_RUNS:
        checks, failed_label = BACKUP_CHECKS.get(metric, ((), label))
        for run, sampled in _runs(series.get(metric, {}), start, end):
            ok = all(series.get(check, {}).get(sampled, 0) == 0 for check in checks)
            nights.setdefault(datetime.fromtimestamp(run).date(), []).append(
                (label if ok else failed_label, run, ok))
    # "local", "offsite", "verified", "verify failed", "maintenance", ...
    order = dict.fromkeys(name for metric, label in BACKUP_RUNS
                          for name in (label, BACKUP_CHECKS.get(metric, ((), label))[1]))
    events = []
    for runs in nights.values():
        parts = []
        for label in order:
            times = [f"{datetime.fromtimestamp(run):%H:%M}"
                     for name, run, _ in sorted(runs, key=lambda r: r[1]) if name == label]
            if times:
                parts.append(f"{label} {', '.join(times)}")
        ok = all(good for _, _, good in runs)
        events.append({"at": max(run for _, run, _ in runs), "kind": "backup",
                       "title": "Backups ok" if ok else "Backup check failed",
                       "detail": " · ".join(parts), "severity": "ok" if ok else "warning"})
    return events


def update_events(prometheus: str, start: float, end: float) -> list[dict]:
    """One entry per update window: system-update runs on all hosts that
    started within an hour of each other."""
    hosts: dict[str, dict[str, dict[float, float]]] = {}
    for labels, samples in _hourly(prometheus, list(UPDATE_METRICS), start, end):
        host = labels.get("host") or labels.get("instance", "?")
        hosts.setdefault(host, {})[labels["__name__"]] = samples
    runs = []
    for host, series in hosts.items():
        packages, exit_code, reboot = (series.get(name, {}) for name in UPDATE_METRICS[1:])
        for run, sampled in _runs(series.get(UPDATE_METRICS[0], {}), start, end):
            runs.append((run, host, int(packages.get(sampled, 0)),
                         exit_code.get(sampled, 0) != 0, reboot.get(sampled, 0) == 1))
    groups: list[list[tuple]] = []
    for run in sorted(runs):
        if groups and run[0] - groups[-1][-1][0] <= 3600:
            groups[-1].append(run)
        else:
            groups.append([run])
    events = []
    for group in groups:
        failed = [host for _, host, _, bad, _ in group if bad]
        reboot = [host for _, host, _, _, needs in group if needs]
        parts = [f"{sum(packages for _, _, packages, _, _ in group)} packages"]
        if failed:
            parts.append("failed: " + ", ".join(failed))
        if reboot:
            parts.append("reboot: " + ", ".join(reboot))
        count = len(group)
        events.append({"at": group[-1][0], "kind": "update",
                       "title": f"System update · {count} host{'s' if count > 1 else ''}",
                       "detail": " · ".join(parts),
                       "severity": "warning" if failed else "ok"})
    return events


# A print that ended: the printer reached FINISHED or STOPPED. Read from
# the history, not watched live, so an end counts however briefly the
# printer showed it (one 30 s scrape before the plug went off, 2026-11-18)
# and while Eos was off. Every 1 min window that saw the state; a run of
# them is one end. 7 days on a 60 s step stay below Prometheus' limit of
# 11000 points a series. Verified 2026-12-08.
PRINT_STEP = 60
PRINT_END_QUERY = ('max_over_time(prusa_printer_state{job="prusa",'
                   'state=~"FINISHED|STOPPED"}[1m]) == 1')
PRINT_TIME_QUERY = 'prusa_job_time_printing_seconds{job="prusa"}'
# The job's last sample may lie this far before the end and still be its.
PRINT_TIME_GAP = 900


def print_events(prometheus: str, start: float, end: float) -> list[dict]:
    """One entry per print that ended, "Print finished" or "Print stopped",
    at the last minute the job printed, with how long it printed."""
    printed: dict[float, float] = {}
    for series in query_range(prometheus, PRINT_TIME_QUERY, start, end, PRINT_STEP):
        printed.update({float(at): float(value) for at, value in series["values"]})
    times = sorted(printed)
    events = []
    for series in query_range(prometheus, PRINT_END_QUERY, start, end, PRINT_STEP):
        state = series["metric"].get("state", "")
        previous = None
        for at, _ in series["values"]:
            at = float(at)
            first = previous is None or at - previous > PRINT_STEP
            previous = at
            # A run already there at the window's start ended before it.
            if not first or at - start < PRINT_STEP:
                continue
            index = bisect.bisect_left(times, at) - 1
            last = times[index] if index >= 0 and at - times[index] <= PRINT_TIME_GAP else None
            detail = ""
            if last is not None:
                hours, minutes = divmod(round(printed[last] / 60), 60)
                detail = f"printed {hours} h {minutes} min" if hours else f"printed {minutes} min"
            finished = state == "FINISHED"
            events.append({"at": last or at, "kind": "print",
                           "title": "Print finished" if finished else "Print stopped",
                           "detail": detail, "severity": "ok" if finished else "info"})
    return events


def deploy_events(prometheus: str, start: float, end: float,
                  hide_stacks: frozenset[str]) -> list[dict]:
    """Mnemosyne deploys that reached a container, need a hand or failed,
    from deploy_last_info (mnemosyne/scripts/deploy-handler.sh): one series
    per deploy, its value the finish time. Most pushes apply nothing (docs,
    other nodes; 29 of 31 on 2026-11-24/25) and are left out. A stack in
    hide_stacks is only counted, never named."""
    events = []
    for series in query(prometheus, f"max_over_time(deploy_last_info[{int(end - start)}s])"):
        labels, at = series["metric"], float(series["value"][1])
        lists = {key: [stack for stack in labels.get(key, "").split(",") if stack]
                 for key in ("applied", "manual", "failed")}
        result = labels.get("result", "")
        if not start <= at <= end or (not any(lists.values()) and result != "failed"):
            continue
        parts = []
        for key, prefix in (("applied", ""), ("manual", "manual: "), ("failed", "failed: ")):
            names = [stack for stack in lists[key] if stack.split(":")[0] not in hide_stacks]
            hidden = len(lists[key]) - len(names)
            if hidden:
                names.append(f"+{hidden}" if names
                             else f"{hidden} stack{'s' if hidden > 1 else ''}")
            if names:
                parts.append(prefix + ", ".join(names))
        if labels.get("sha"):
            parts.append(labels["sha"])
        title, severity = (("Deploy failed", "critical") if result == "failed"
                           else ("Deploy · manual step", "warning") if lists["manual"]
                           else ("Deploy ok", "ok"))
        events.append({"at": at, "kind": "deploy", "title": title,
                       "detail": " · ".join(parts), "severity": severity})
    return events


# --------------------------------------------------------------------------
# background collector
# --------------------------------------------------------------------------

class Collector:
    """Refreshes homelab, climate, heating and the printer every
    `refresh`, calendars every `calendar_refresh`, the climate history
    and, with `system_host`, that host's system history every
    `history_refresh`, the feed's backups, updates, prints and deploys
    every `feed_refresh`, and with `gitea` (url, repo, project, token) the
    Gitea page every `gitea_refresh`, each keeping its last good copy on
    failure. Alerts
    enter the feed log (`feed_path`) with every homelab refresh. One
    host's history only when asked for (request_host_history)."""

    def __init__(self, prometheus: str, alertmanager: str, hosts: list[dict],
                 calendars: dict[str, str], refresh: float,
                 calendar_refresh: float, calendar_auth: str | None = None,
                 history_refresh: float = 300.0, feed_path: Path | None = None,
                 feed_span: float = 7 * 86400, feed_refresh: float = 300.0,
                 feed_hide_stacks: frozenset[str] = frozenset(),
                 system_host: str = "", gitea: tuple[str, str, int, str] | None = None,
                 gitea_refresh: float = 600.0, chamber_device: str = ""):
        self.prometheus = prometheus.rstrip("/")
        self.alertmanager = alertmanager.rstrip("/")
        self.hosts = hosts
        # The printer chamber's Shelly H&T (device label); "" leaves it out.
        self.chamber_device = chamber_device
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
        self.system_host = system_host
        self.system_history: dict | None = None
        # The host trends overlay: the host asked for by a tap and not yet
        # fetched, the last history fetched ({"host": name, ...}) and when.
        self.host_wanted: str | None = None
        self.host_history: dict | None = None
        self.host_history_at: float | None = None
        self.feed_span, self.feed_refresh = feed_span, feed_refresh
        self.feed_hide_stacks = feed_hide_stacks
        self.alert_log = AlertLog(feed_path, feed_span) if feed_path else None
        self.feed_events: list[dict] = []       # backups, updates, deploys
        self.feed: list[dict] | None = None     # both, newest first
        self.homelab: dict = {}
        self.homelab_at = 0.0              # monotonic time of the last success
        self.heating: dict = {}
        self.calendars: dict[str, list[dict]] = {}
        self.calendar: list[dict] | None = None
        # name -> Unix time of the last successful fetch, None until then.
        # A failed fetch keeps the last copy; this lets the client say how old
        # it is instead of showing old data as current.
        self.calendar_updated: dict[str, float | None] = dict.fromkeys(calendars)
        # The week's sync button: a fetch asked for and not yet begun, one
        # under way, and whether the last one failed for any calendar.
        self.calendar_requested = self.calendar_running = False
        self.calendar_failed = False
        # (url, repo, project, token); the token is never logged.
        self.gitea_source = gitea
        self.gitea_refresh = gitea_refresh
        self.gitea: dict | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()     # ends the wait between cycles early

    def start(self) -> None:
        threading.Thread(target=self._run, name="desk-sources", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def request_calendars(self) -> None:
        """Fetch the calendars at once instead of on calendar_refresh (the
        week's sync button). A second request while one is pending adds
        nothing; one while a fetch runs waits for its end."""
        if not self.calendar_urls:
            return
        with self.lock:
            if self.calendar_requested:
                return
            self.calendar_requested = True
        self._wake.set()

    def request_host_history(self, name: str) -> None:
        """The last 24 h of the host `name` (desk.yml) for its trends overlay,
        fetched at once. A copy of the same host younger than
        history_refresh is kept: tapping back and forth asks nothing new."""
        with self.lock:
            if (self.host_history and self.host_history.get("host") == name
                    and self.host_history_at is not None
                    and time.monotonic() - self.host_history_at < self.history_refresh):
                return
            self.host_wanted = name
        self._wake.set()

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
                document["calendar_sync"] = {
                    "running": self.calendar_requested or self.calendar_running,
                    "failed": self.calendar_failed}
            if self.history is not None:
                document["climate_history"] = self.history
            if self.system_history is not None:
                document["system_history"] = self.system_history
            if self.host_history is not None:
                document["host_history"] = self.host_history
            if self.feed is not None:
                document["feed"] = self.feed
            if self.gitea is not None:
                document["gitea"] = self.gitea
            return document, self.homelab_at

    def _run(self) -> None:
        next_calendar = next_history = next_feed = next_gitea = 0.0
        while not self._stop.is_set():
            # A dead thread would freeze the panel on old data, so nothing
            # may end this loop but stop().
            try:
                # First: someone is looking at the overlay, waiting for it.
                if self.host_wanted:
                    self.refresh_host_history()
                if self.calendar_urls and (self.calendar_requested
                                           or time.monotonic() >= next_calendar):
                    next_calendar = time.monotonic() + self.calendar_refresh
                    # A tap during this fetch stays pending for one more: the
                    # event it is about may reach Nextcloud after this read.
                    with self.lock:
                        self.calendar_requested, self.calendar_running = False, True
                    try:
                        self.refresh_calendars()
                    finally:
                        with self.lock:
                            self.calendar_running = False
                # Like the calendars, a failure waits for the next refresh:
                # a hanging Gitea would hold up every homelab cycle.
                if self.gitea_source and time.monotonic() >= next_gitea:
                    next_gitea = time.monotonic() + self.gitea_refresh
                    self.refresh_gitea()
                self.refresh_homelab()
                # A failed fetch is retried on the next cycle, not after
                # history_refresh: at boot the network may not be up yet.
                if time.monotonic() >= next_history and self.refresh_history():
                    next_history = time.monotonic() + self.history_refresh
                if time.monotonic() >= next_feed and self.refresh_feed():
                    next_feed = time.monotonic() + self.feed_refresh
            except Exception:
                LOG.exception("collector cycle failed")
            # A request sets its flag before the wake, so clearing here
            # loses none: the next cycle sees the flag.
            self._wake.wait(self.refresh)
            self._wake.clear()

    def refresh_homelab(self) -> None:
        try:
            hosts = fetch_hosts(self.prometheus, self.hosts)
            alerts, watchdog = fetch_alerts(self.alertmanager)
            climate = fetch_climate(self.prometheus)
            heating = fetch_heating(self.prometheus)
            rooms = fetch_rooms(self.prometheus)
            printer = fetch_printer(self.prometheus, self.chamber_device)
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
        if self.alert_log:
            self.alert_log.track(alerts, time.time())
        # Info alerts (a finished washer, the update window) are feed entries
        # with their own ntfy route; in the alert list they would only add noise.
        alerts = [alert for alert in alerts if alert["severity"] != INFO_SEVERITY]
        document = {
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "overall": overall(hosts, alerts),
            "hosts": hosts,
            "alerts": alerts,
            "watchdog": watchdog,
            "climate": climate,
            "heating": self.heating,
            "rooms": rooms,
            "printer": printer,
        }
        with self.lock:
            self.homelab = document
            self.homelab_at = time.monotonic()
            self.merge_feed()

    def refresh_feed(self) -> bool:
        now = time.time()
        try:
            events = [*backup_events(self.prometheus, now - self.feed_span, now),
                      *update_events(self.prometheus, now - self.feed_span, now),
                      *print_events(self.prometheus, now - self.feed_span, now),
                      *deploy_events(self.prometheus, now - self.feed_span, now,
                                     self.feed_hide_stacks)]
        except Exception as exc:  # noqa: BLE001 - any failure keeps the last copy
            LOG.warning("feed fetch failed: %s", exc)
            return False
        with self.lock:
            self.feed_events = events
            self.merge_feed()
        return True

    def merge_feed(self) -> None:
        """Alert log and Prometheus events, newest first, as one new list only
        when either changes (called under the lock)."""
        if self.alert_log is None:
            return
        feed = sorted([*self.alert_log.items(), *self.feed_events],
                      key=lambda item: item["at"], reverse=True)
        if feed != self.feed:
            self.feed = feed

    def refresh_history(self) -> bool:
        now = time.time()
        try:
            history = fetch_climate_history(self.prometheus, now)
            system = (fetch_system_history(self.prometheus, self.system_host, now,
                                           SYSTEM_QUERIES | SYSTEM_NETWORK_QUERIES)
                      if self.system_host else None)
        except Exception as exc:  # noqa: BLE001 - any failure keeps the last copy
            LOG.warning("history fetch failed: %s", exc)
            return False
        with self.lock:
            self.history, self.system_history = history, system
        return True

    def refresh_host_history(self) -> None:
        """HOST_HISTORY_QUERIES and HOST_NETWORK_QUERIES for the host asked
        for, from the instance of its node-exporter source: both views of
        the overlay in one fetch, so switching never waits. A host without
        one, or a failed fetch, gives {"host": name} alone ("No history");
        a failure is not kept, the next tap asks again."""
        with self.lock:
            name, self.host_wanted = self.host_wanted, None
        entry = next((e for e in self.hosts if e.get("name") == name), {})
        instance = next((s.get("instance") for s in entry.get("sources", [])
                         if s.get("job") == "node-exporter"), None)
        history: dict[str, Any] = {"host": name}
        fetched = False
        if instance:
            try:
                history.update(fetch_system_history(
                    self.prometheus, instance, time.time(),
                    HOST_HISTORY_QUERIES | HOST_NETWORK_QUERIES))
                fetched = True
            except Exception as exc:  # noqa: BLE001 - shown as no history
                LOG.warning("host history %s failed: %s", name, exc)
        with self.lock:
            self.host_history = history
            self.host_history_at = time.monotonic() if fetched else None

    def refresh_gitea(self) -> None:
        url, repo, project, token = self.gitea_source
        try:
            gitea = fetch_gitea(url, repo, project, token)
        except Exception as exc:  # noqa: BLE001 - any failure keeps the last copy
            # The type and an HTTP status only, as for the calendars.
            detail = type(exc).__name__
            if getattr(exc, "code", None):
                detail += f" {exc.code}"
            LOG.warning("gitea: fetch failed (%s), keeping last copy", detail)
            return
        gitea["updated"] = time.time()
        with self.lock:
            self.gitea = gitea

    def refresh_calendars(self) -> None:
        failed = False
        for name, url in self.calendar_urls.items():
            try:
                self.calendars[name] = fetch_calendar(url, name, self.calendar_auth)
                with self.lock:
                    self.calendar_updated[name] = time.time()
            except Exception as exc:  # noqa: BLE001 - parse errors too
                # Name the calendar, never the link. Only the type and an
                # HTTP status: some exception texts (InvalidURL, for one)
                # quote the URL.
                failed = True
                detail = type(exc).__name__
                if getattr(exc, "code", None):
                    detail += f" {exc.code}"
                LOG.warning("calendar %s: fetch failed (%s), keeping last copy",
                            name, detail)
        with self.lock:
            self.calendar_failed = failed
        if self.calendars:
            merged = sorted((e for events in self.calendars.values() for e in events),
                            key=lambda e: e["start"])
            with self.lock:
                self.calendar = merged
