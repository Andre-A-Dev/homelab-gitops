#!/usr/bin/env python3
"""desk-display client for Eos.

Desk panel in the office, which is also the bedroom: clock and room climate
at rest, the homelab on touch, dark at night. Draws everything locally from
one JSON state document, built on Eos itself by sources.py (or read from
mock_state.json for development).

Screens:
    STANDBY     clock, date, room climate, homelab status line. Dimmed.
    ACTIVE      full brightness, pages switched by horizontal swipe; a tap
                on "Next" opens the week, its close icon closes it; a tap
                on the clock starts or stops a focus timer (day only); a pull
                down from the top (also on STANDBY) or a tap on the pill
                there slides the notification centre in as a shade
    NIGHT       black, backlight 0, no alerts (ntfy covers the night)
    NIGHT_PEEK  touch during NIGHT: amber clock, moon and climate, the
                morning's first event, a print running, then NIGHT; a tap
                sends a ripple over the stars, a swipe opens ACTIVE
    DARK        moon in the ACTIVE footer: black, backlight 0, until the
                next tap, which wakes as from STANDBY or NIGHT
    FOCUS       STANDBY while a focus timer runs: the minutes left, large,
                over the drifting glow, at its own brightness; after the
                end by day, until a tap, the minutes since, without glow

A critical alert shows as a banner on STANDBY, FOCUS and ACTIVE, never at
night.

Dry run on a workstation:
    DESK_DISPLAY_BACKEND=window \\
    DESK_DISPLAY_STATE=file://$PWD/mock_state.json \\
    python3 desk_client.py

Keys in window mode: 1 standby, 2 active, 3 night, 4 night peek,
m a shooting star (in the night peek), 0 back to automatic, q quit.

Render every screen to an image (PNG, or BMP without SDL_image):
    DESK_DISPLAY_STATE=file://$PWD/mock_state.json \\
    python3 desk_client.py --snapshot /tmp/desk
"""

from __future__ import annotations

import argparse
import copy
import gc
import itertools
import json
import logging
import math
import os
import random
import re
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from datetime import time as dtime
from pathlib import Path
from typing import Any, ClassVar

import pygame
import yaml
from sources import Collector, basic_auth, write_atomic

LOG = logging.getLogger("desk-display")

HERE = Path(__file__).resolve().parent
CONFIG_PATH = Path(os.environ.get("DESK_DISPLAY_CONFIG", HERE / "desk.yml"))

STANDBY, ACTIVE, NIGHT, NIGHT_PEEK = "standby", "active", "night", "night_peek"
DARK = "dark"                       # switched dark by hand, until the next tap
BOOT = "boot"                       # boot screen after a system boot
FOCUS = "focus"                     # STANDBY while a focus timer runs
# Parts of the standby layout the boot screen reveals one by one.
BOOT_PARTS = ("clock", "date", "calendar", "climate0", "climate1", "climate2", "footer")
# A small delay per part, so parts that become ready together still arrive
# one after the other.
BOOT_STAGGER = {"date": 0.1, "climate1": 0.12, "climate2": 0.24, "footer": 0.3}
GLOW_FPS = 30                       # the glow drifts slowly; 60 would only cost
TWINKLE_FPS = 10                    # the peek's stars dim over seconds
METEOR_RATE = 0.2                   # shooting stars per night peek, normal nights
METEOR_GAP = 1.2                    # s at least between two starts: up to an
                                    # animation.meteor of 1 s, one flies at a time
METEOR_MAX = 6                      # at most this many per peek_timeout
PAGES = ("home", "homelab")
# Vitotronic operating mode (viessmann_operating_mode_m1). The heating page
# joins PAGES only in the modes that heat: in summer the controller runs on
# hot water only.
HEATING_MODE_NAMES = {0: "Hot water only", 1: "Permanently reduced",
                      2: "Permanently normal", 3: "Heating + hot water", 4: "Off"}
HEATING_MODES = (1, 2, 3)
# Printer states (prusa_printer_state) in which the printer page joins PAGES
# and the print status shows in the footer and the night peek: a job runs or
# has just ended. Not IDLE, READY or BUSY.
PRINT_STATES = {"PRINTING": "Printing", "PAUSED": "Paused", "ATTENTION": "Attention",
                "ERROR": "Error", "FINISHED": "Finished", "STOPPED": "Stopped"}
# Full-page overlays in ACTIVE, opened by a tap (on "Next", on the heating
# page, on a climate card, on the pill or banner, on the options
# page's system figures, on a host row, on a board column or an issue of
# the Gitea page) and closed by the close icon top
# right, as on the options page (Painter.close_icon); the notification
# centre, a shade like on a phone, by any tap or a push up instead (from
# below its list once the list scrolls). "network" and "system_network"
# are the second views of the host and the system trends (VIEWS).
DETAILS = ("week", "rooms", "trends", "notifications", "system", "host",
           "network", "system_network", "column", "issue")
# Overlays with a network view, (system view, network view) in the order of
# their switch: a tap there or a swipe changes between them, with the page
# slide (App.show_view). Only while the history has network-health data.
VIEWS = (("host", "network"), ("system", "system_network"))


def has_network(history: dict) -> bool:
    """Whether a system or host history has network-health data: only then
    does its overlay offer the network view."""
    return any(v is not None for key in ("rtt_ms", "loss_gateway_pct", "loss_internet_pct")
               for v in history.get(key) or ())
# Overlays whose list scrolls under a finger (App.drag_feed).
SCROLLS = ("notifications", "column")
# The week's sync button says "Syncing…" at least this long: a fetch takes
# well under a second, and a flash of text reads as nothing happening.
SYNC_SHOWN_S = 1.0


# --------------------------------------------------------------------------
# configuration
# Config, parse_duration and hex_to_rgb are adapted from
# mnemosyne/stacks/rack-display/display_client.py. They move to shared/ once
# both clients run (phase 4 of the concept).
# --------------------------------------------------------------------------

_DURATION = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h)?\s*$")
_UNITS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}


def parse_duration(value: Any, default: float = 0.0) -> float:
    """Accept 5, "5s", "15m", "10h" and return seconds."""
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    match = _DURATION.match(str(value))
    if not match:
        raise ValueError(f"unparseable duration: {value!r}")
    return float(match.group(1)) * _UNITS.get(match.group(2) or "s", 1.0)


def parse_clock(value: Any) -> dtime:
    """"23:00" -> time(23, 0). Rejects YAML's base-60 integer for 23:00."""
    if not isinstance(value, str):
        raise TypeError(f"time of day must be a quoted string: {value!r}")
    hours, minutes = value.split(":")
    return dtime(int(hours), int(minutes))


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


@dataclass
class Config:
    raw: dict = field(default_factory=dict)

    def get(self, path: str, default: Any = None) -> Any:
        node: Any = self.raw
        for key in path.split("."):
            if not isinstance(node, dict) or key not in node:
                return default
            node = node[key]
        return node

    @classmethod
    def load(cls, path: Path) -> Config:
        if not path.exists():
            LOG.warning("no config at %s, falling back to built-in defaults", path)
            return cls({})
        with path.open(encoding="utf-8") as handle:
            return cls(yaml.safe_load(handle) or {})


# --------------------------------------------------------------------------
# state source
# --------------------------------------------------------------------------

def reading(section: dict | None, key: str) -> float | None:
    value = (section or {}).get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def to_local(value: str) -> datetime:
    """ISO 8601 to naive local time. Date-only values are local midnight."""
    parsed = datetime.fromisoformat(value)
    return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed


@dataclass
class State:
    """The last successfully fetched state document, plus when it arrived."""

    data: dict = field(default_factory=dict)
    fetched_at: float = 0.0
    ever_fetched: bool = False
    _parsed_from: Any = None
    _parsed: list = field(default_factory=list)

    @property
    def hosts(self) -> list[dict]:
        return self.data.get("hosts", [])

    @property
    def alerts(self) -> list[dict]:
        return self.data.get("alerts", [])

    @property
    def overall(self) -> str:
        return self.data.get("overall", "unknown")

    @property
    def watchdog_silent(self) -> bool:
        """Alertmanager answered without the watchdog: "no alerts" is then
        unproven. False without the key (older document, mock)."""
        return self.data.get("watchdog") is False

    def climate(self, module: str) -> dict:
        return (self.data.get("climate") or {}).get(module) or {}

    def co2(self) -> float | None:
        # The Netatmo exporter reports 0 when the module has no value
        # (2026-11-16: four exact zeros in 7 days). 0 is missing, not fresh air.
        value = reading(self.climate("indoor"), "co2_ppm")
        return value if value and value > 0 else None

    @property
    def feed(self) -> list[dict]:
        """Notification feed, newest first (sources.py, "notification feed")."""
        return self.data.get("feed") or []

    @property
    def climate_history(self) -> dict:
        return self.data.get("climate_history") or {}

    @property
    def system_history(self) -> dict:
        return self.data.get("system_history") or {}

    @property
    def host_history(self) -> dict:
        """The host trends overlay's history, {"host": name, ...}."""
        return self.data.get("host_history") or {}

    def views(self, overlay: str | None, host: str | None) -> tuple[str, str] | None:
        """The view pair (VIEWS) of the open overlay while its history has
        network-health data, else None; host: the host overlay's host, whose
        history must be the one in."""
        for pair in VIEWS:
            if overlay in pair:
                if pair[0] == "host":
                    history = self.host_history
                    if history.get("host") != host:
                        return None
                else:
                    history = self.system_history
                return pair if has_network(history) else None
        return None

    @property
    def heating(self) -> dict:
        return self.data.get("heating") or {}

    @property
    def gitea(self) -> dict:
        return self.data.get("gitea") or {}

    def gitea_issue(self, number: int | None) -> tuple[dict, str] | None:
        """An open issue of the board and the title of its column; None
        once it is closed or off the board."""
        for column in self.gitea.get("columns") or []:
            for issue in column.get("issues") or []:
                if issue.get("number") == number:
                    return issue, str(column.get("title", "?"))
        return None

    @property
    def printer(self) -> dict:
        return self.data.get("printer") or {}

    @property
    def printing(self) -> bool:
        """A job runs or has just ended (PRINT_STATES), the printer on."""
        return bool(reading(self.printer, "up")) and self.printer.get("state") in PRINT_STATES

    def pages(self) -> tuple[str, ...]:
        """ACTIVE pages: the alerts page only while an alert fires or the
        watchdog is silent (in the last copy, also when old), next to the
        homelab page; the heating page only while the controller heats,
        the Gitea page only with Gitea data (a token on Eos), the printer
        page only while printing. The printer page comes last: pages wrap,
        so it is one swipe right from home. App.pages keeps the page shown
        when another comes or goes."""
        pages = PAGES
        if self.alerts or self.watchdog_silent:
            pages = (*pages, "alerts")
        if reading(self.heating, "mode") in HEATING_MODES:
            pages = (*pages, "heating")
        if self.gitea:
            pages = (*pages, "gitea")
        if self.printing:
            pages = (*pages, "printer")
        return pages

    @property
    def rooms(self) -> list[dict]:
        return self.data.get("rooms") or []

    def events(self) -> list[tuple[datetime, datetime, dict]] | None:
        """All events, sorted by start. None: no calendar in the document.

        Recurrences arrive expanded; an all-day event's end is exclusive
        (the next day), as in iCalendar.
        """
        raw = self.data.get("calendar")
        if raw is None:
            return None
        # Parsed once per document, not per frame: a broken entry would
        # otherwise log ten warnings a second.
        if raw is not self._parsed_from:
            self._parsed_from, self._parsed = raw, []
            for event in raw:
                try:
                    start = to_local(event["start"])
                    end = to_local(event.get("end") or event["start"])
                except (KeyError, TypeError, ValueError) as exc:
                    LOG.warning("skipping calendar entry %r: %s", event, exc)
                    continue
                self._parsed.append((start, end, event))
            self._parsed.sort(key=lambda item: item[0])
        return self._parsed

    def upcoming(self, wall: datetime,
                 limit: int) -> list[tuple[datetime, datetime, dict]] | None:
        """Next events that have not ended."""
        events = self.events()
        if events is None:
            return None
        return [item for item in events if item[1] > wall][:limit]

    def on_day(self, day: datetime) -> list[tuple[datetime, datetime, dict]] | None:
        """Events overlapping the day starting at local midnight `day`,
        all-day ones first. Multi-day events appear on every day they touch."""
        events = self.events()
        if events is None:
            return None
        end = day + timedelta(days=1)
        hits = [item for item in events if item[0] < end and item[1] > day]
        return sorted(hits, key=lambda item: not item[2].get("all_day"))

    def first_on(self, day: datetime,
                 wall: datetime) -> tuple[datetime, datetime, dict] | None | bool:
        """First event starting on the day at local midnight `day` and not
        yet begun at `wall`, a timed one before an all-day one (that one
        counts even once its day has begun). None: no calendar; False:
        nothing that day."""
        events = self.events()
        if events is None:
            return None
        end = day + timedelta(days=1)
        hits = [item for item in events if day <= item[0] < end
                and (item[0] >= wall or item[2].get("all_day"))]
        if not hits:
            return False
        return min(hits, key=lambda item: (bool(item[2].get("all_day")), item[0]))

    def first_timed(self, after: datetime, before: datetime,
                    calendars: frozenset[str]) -> tuple[datetime, datetime, dict] | None:
        """First timed event of `calendars` starting after `after` and before
        `before` (the focus timer's warnings). All-day events never count."""
        for item in self.events() or ():
            if item[0] >= before:
                break
            if (item[0] > after and not item[2].get("all_day")
                    and item[2].get("calendar") in calendars):
                return item
        return None

    def calendar_ages(self, wall: datetime) -> list[tuple[str, float | None]]:
        """(calendar, seconds since its last successful fetch or None if it
        never loaded) per configured calendar. Empty without the key (mock)."""
        updated = self.data.get("calendar_updated") or {}
        return [(name, None if at is None else wall.timestamp() - at)
                for name, at in updated.items()]

    def calendar_sync(self) -> dict:
        """The calendar fetch (Collector): running, failed. Empty without
        the key (mock)."""
        return self.data.get("calendar_sync") or {}

    def first_critical(self) -> dict | None:
        return next((a for a in self.alerts if a.get("severity") == "critical"),
                    None)


class StateSource:
    """Reads a ready-made state document (the mock). Never raises into the
    render loop."""

    def __init__(self, state_url: str, interval: float):
        self.state_url = state_url
        self.interval = interval
        self.state = State()
        self._next_poll = 0.0

    def _read(self, url: str, timeout: float = 3.0) -> bytes:
        if url.startswith("file://"):
            return Path(url[7:]).read_bytes()
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return response.read()

    def poll(self, now: float) -> None:
        if now < self._next_poll:
            return
        self._next_poll = now + self.interval
        try:
            payload = json.loads(self._read(self.state_url))
        except (OSError, urllib.error.URLError, ValueError) as exc:
            # Staleness is derived from fetched_at, so a failure needs no flag.
            LOG.warning("state fetch failed: %s", exc)
            return
        self.state.data = payload
        self.state.fetched_at = now
        self.state.ever_fetched = True

    def sync_calendars(self) -> None:
        """The week's sync button: the document again on the next poll."""
        self._next_poll = 0.0

    def request_host_history(self, name: str) -> None:
        """Nothing to ask: a mock document carries its host_history."""


class LiveSource:
    """Live data from the background Collector (sources.py). Polling only
    copies its latest document, so the render loop never waits on the net."""

    def __init__(self, collector: Collector):
        self.collector = collector
        self.state = State()
        collector.start()

    def poll(self, now: float) -> None:
        document, homelab_at = self.collector.snapshot()
        # The calendar may arrive before the homelab does; show it anyway.
        # Staleness, and "Waiting for data", follow the homelab part only.
        self.state.data = document
        if homelab_at:
            self.state.fetched_at = homelab_at
            self.state.ever_fetched = True

    def sync_calendars(self) -> None:
        """The week's sync button: the calendars now, not on their refresh."""
        self.collector.request_calendars()

    def request_host_history(self, name: str) -> None:
        """A tap on a host row: its last 24 h now."""
        self.collector.request_host_history(name)


# --------------------------------------------------------------------------
# backlight
# --------------------------------------------------------------------------

class Backlight:
    """Panel brightness from 0.0 to 1.0.

    On Eos this writes sysfs. Without a device (window, headless) it is
    emulated by shading the frame, so a workstation's own backlight is never
    touched.

    Below DIM_BELOW the panel's steps are too coarse (Eos has 31, 5 % is
    level 2): a lit level keeps at least level 1, and the frame is dimmed
    for the rest (frame_share, App.present). The black ground still glows
    at level 1; only what is drawn gets darker.
    """

    DIM_BELOW = 0.05

    def __init__(self, device: Path | None):
        self.device = device
        self.max = 0
        self.level: float | None = None
        if device is not None:
            try:
                self.max = int((device / "max_brightness").read_text())
            except (OSError, ValueError) as exc:
                LOG.warning("backlight %s unusable (%s), emulating", device, exc)
                self.device = None

    @property
    def emulated(self) -> bool:
        return self.device is None

    def current(self) -> float:
        """The level the panel has right now, e.g. lit for Plymouth's splash
        at boot. 0 when emulated or unreadable."""
        if self.device is None or self.max <= 0:
            return 0.0
        try:
            return int((self.device / "brightness").read_text()) / self.max
        except (OSError, ValueError):
            return 0.0

    def raw(self, level: float) -> int:
        """The sysfs value for level: never 0 for a lit level below DIM_BELOW."""
        if 0 < level < self.DIM_BELOW:
            return max(1, round(level * self.max))
        return round(level * self.max)

    def frame_share(self, level: float) -> float:
        """Share of its light the frame keeps so that panel and frame together
        give level: below 1 only where raw had to round up, below DIM_BELOW."""
        if self.device is None or self.max <= 0 or not 0 < level < self.DIM_BELOW:
            return 1.0
        return min(1.0, level * self.max / self.raw(level))

    def set(self, level: float) -> None:
        if level == self.level:
            return
        self.level = level
        if self.device is None:
            return
        try:
            (self.device / "brightness").write_text(str(self.raw(level)))
        except OSError as exc:
            # Most likely permissions: brightness is root-owned by default.
            LOG.warning("cannot set backlight to %.2f: %s", level, exc)


def find_backlight(setting: str | None) -> Path | None:
    if not setting:
        return None
    if setting == "auto":
        devices = sorted(Path("/sys/class/backlight").glob("*"))
        if not devices:
            LOG.warning("no device under /sys/class/backlight, emulating")
            return None
        return devices[0]
    return Path(setting)


# Where the panel overlay's rotation= from config.txt shows at runtime
# (dtoverlay=vc4-kms-dsi-ili9881-7inch,rotation=N; Pi 4, DSI1).
PANEL_ROTATION_GLOB = "soc/dsi@*/dsi_panel@*/rotation"


def panel_rotation(fallback: int) -> int:
    """The client's turn for the panel, derived from the overlay's rotation=
    in config.txt, which console and Plymouth follow too: one value turns
    all of them. The overlay counts the other way round. fallback
    (display.rotate) only when the device tree has no usable value."""
    for path in sorted(Path("/proc/device-tree").glob(PANEL_ROTATION_GLOB)):
        try:
            raw = path.read_bytes()
        except OSError as exc:
            LOG.warning("cannot read %s, using display.rotate %d: %s",
                        path, fallback, exc)
            return fallback
        angle = int.from_bytes(raw, "big") if len(raw) == 4 else None
        # 0 or 180 would leave console and splash portrait: not a setup the
        # client draws for.
        if angle not in (90, 270):
            LOG.warning("%s is %s, not 90 or 270: using display.rotate %d",
                        path, angle, fallback)
            return fallback
        LOG.info("panel rotation=%d in config.txt: turning the frame by %d",
                 angle, 360 - angle)
        return 360 - angle
    LOG.warning("no panel rotation in the device tree, using display.rotate %d",
                fallback)
    return fallback


# --------------------------------------------------------------------------
# drawing
# --------------------------------------------------------------------------

class Theme:
    DEFAULTS: ClassVar[dict[str, str]] = {
        "bg": "#14161A", "surface": "#1C1F24", "hairline": "#2A2E35",
        "text": "#E6E8EA", "muted": "#868D96",
        "accent": "#3FA7A0",
        "touch": "#3FA7A0",                 # touch feedback glow
        "ok": "#4E9A6A", "warning": "#E0A32E", "critical": "#E04F4F",
        "cal_private": "#3FA7A0", "cal_work": "#8C9BD0",
        "heat": "#C8743A",
        # Trend lines, validated as a pair against bg (dataviz palette check).
        "indoor": "#2FA89F", "outdoor": "#8A7DE8",
        "flip_top": "#262A31", "flip_bottom": "#1F2228",
        # Boot screen: three soft glows drifting behind the skeleton layout;
        # dimmed, also behind the ACTIVE pages (display.active_glow).
        "boot_glow_1": "#184648", "boot_glow_2": "#28345C", "boot_glow_3": "#225C58",
    }
    # Light palette for ACTIVE in a sunlit room (options page, "Light").
    # Boot screen and power screen always stay dark; the light boot glows
    # are the ones behind the ACTIVE pages: a dawn in gold, rose and
    # apricot, which shows on a light ground where darker tints did not.
    # Berry accent and a gold touch glow to go with it.
    LIGHT_DEFAULTS: ClassVar[dict[str, str]] = {
        "bg": "#EEF0F3", "surface": "#FFFFFF", "hairline": "#C9CED5",
        "text": "#15181C", "muted": "#59616B",
        "accent": "#993A7B", "touch": "#B77616",
        "ok": "#2F7D4E", "warning": "#925C00", "critical": "#C43A3A",
        "cal_private": "#18736C", "cal_work": "#4E5DA6",
        "heat": "#B35A1F",
        "indoor": "#009083", "outdoor": "#6F5BD8",
        "flip_top": "#E2E5E9", "flip_bottom": "#D6DAE0",
        "boot_glow_1": "#EDB77B", "boot_glow_2": "#FEAAB5", "boot_glow_3": "#FFAD91",
    }
    # Night peek: warm amber on a deep blue sky. hairline is the moon's
    # unlit side. The stars run from star_faint to star (one in six from
    # star_cool_faint to star_cool), between muted and text in luminance.
    # star_line: the constellation's lines, 30 % from bg to star_cool_faint.
    NIGHT_DEFAULTS: ClassVar[dict[str, str]] = {
        "bg": "#0A1030", "text": "#D08A30", "muted": "#8A5A22", "hairline": "#1C2550",
        "star": "#A8987C", "star_faint": "#6E6452",
        "star_cool": "#8A93A6", "star_cool_faint": "#5A6070",
        "star_line": "#222843",
    }
    # STANDBY, FOCUS and the boot screen (it builds STANDBY's) with "Light"
    # chosen: dark, with a berry accent bright enough for the dark ground,
    # the light theme's gold touch glow and its dawn glows, as dark as
    # DEFAULTS' teal ones.
    LIGHT_STANDBY_DEFAULTS: ClassVar[dict[str, str]] = {
        "accent": "#D182B4", "touch": "#B77616",
        "boot_glow_1": "#543B1C", "boot_glow_2": "#57272F", "boot_glow_3": "#744839",
    }
    # Standby contrast "high" (options page), on top of "dark" and
    # "light_standby": every text in the text colour, titles too, on black;
    # the cards keep only their hairline edge. Status and calendar colours
    # stay. Own palettes, as the flip cards and other caches go by name.
    HIGH_CONTRAST: ClassVar[dict[str, str]] = {"bg": "#000000", "surface": "#000000"}

    def __init__(self, config: Config):
        dark = {**self.DEFAULTS, **(config.get("theme") or {})}
        light = {**dark, **self.LIGHT_DEFAULTS, **(config.get("theme_light") or {})}
        night = {**dark, **self.NIGHT_DEFAULTS, **(config.get("theme_night") or {})}
        light_standby = {**dark, **self.LIGHT_STANDBY_DEFAULTS,
                         **(config.get("theme_light_standby") or {})}
        self.palettes = {name: {key: hex_to_rgb(value) for key, value in palette.items()}
                         for name, palette in (("dark", dark), ("light", light),
                                               ("night", night),
                                               ("light_standby", light_standby))}
        for name in ("dark", "light_standby"):
            base = self.palettes[name]
            self.palettes[f"{name}_high"] = {
                **base, "muted": base["text"], "accent": base["text"],
                **{key: hex_to_rgb(value) for key, value in self.HIGH_CONTRAST.items()}}
        self.name = ""
        self.use("dark")
        # One family for all text, numbers included: Plex Sans figures are
        # tabular, so columns of values align without a mono face.
        sans = config.get("typography.sans", "IBM Plex Sans")
        # Sizes for the real panel (8.28 px/mm) read from the desk, ~50 cm:
        # text that carries information is at least 28 px, a cap height of
        # ~2.4 mm or ~16 arcmin, the usual ergonomic minimum for screen text.
        # Exceptions: week titles (26 px, so a column keeps ~14 lines) and
        # the times next to them; the trend axes (22 px), which only
        # orient: the values that matter carry their own 28 px labels.
        self.fonts = {
            "flip": self._font(sans, 180, bold=True),
            # Light: thin strokes light fewer pixels at night. Tabular figures,
            # so the centred clock does not move when a digit changes.
            "clock_peek": self._font(sans, 200, light=True),
            "date": self._font(sans, 36),
            "value": self._font(sans, 56),
            "unit": self._font(sans, 28),
            "label": self._font(sans, 28),
            "card_title": self._font(sans, 28, bold=True),
            "title": self._font(sans, 30, bold=True),
            "host": self._font(sans, 34),
            "event": self._font(sans, 28),
            "agenda": self._font(sans, 26),
            "agenda_day": self._font(sans, 28, bold=True),
            "agenda_time": self._font(sans, 26),
            "room_temp": self._font(sans, 30),
            "tick": self._font(sans, 22),
            "banner": self._font(sans, 32, bold=True),
            "wordmark": self._font(sans, 84),
            # Options page and power dialog.
            "heading": self._font(sans, 36, bold=True),
            "button": self._font(sans, 32, bold=True),
            "stepper": self._font(sans, 44),
        }

    def use(self, name: str) -> None:
        """Switch the colours to palette name ("dark", "light", "night",
        "light_standby", or "dark_high" and "light_standby_high")."""
        if name != self.name:
            for key, value in self.palettes[name].items():
                setattr(self, key, value)
            self.name = name

    def calendar(self, name: str | None) -> tuple[int, int, int]:
        """Marker colour of a calendar: its cal_<name> key, muted without one."""
        return self.palettes[self.name].get(f"cal_{name}", self.muted)

    @staticmethod
    def _font(family: str, size: int, bold: bool = False,
              light: bool = False) -> pygame.font.Font:
        """Resolve family and weight through fontconfig.

        Not pygame.font.match_font: with the full Plex family installed it
        returned ExtraLight for "regular" (AstraeusNX, 2026-11-16), far too
        thin for a dimmed panel.
        """
        style = "Bold" if bold else "Light" if light else "Regular"
        try:
            found = subprocess.run(
                ["fc-match", "--format=%{family[0]}|%{file}",
                 f"{family}:style={style}"],
                capture_output=True, text=True, timeout=5, check=True,
            ).stdout
        except (OSError, subprocess.SubprocessError) as exc:
            LOG.warning("fc-match failed (%s), using default face", exc)
            return pygame.font.Font(None, size)
        matched, _, path = found.partition("|")
        if matched != family:
            # fc-match always answers; a different family means a substitute.
            LOG.warning("font %r not installed, fontconfig substitutes %r",
                        family, matched)
        return pygame.font.Font(path, size)

    def status(self, state: str) -> tuple[int, int, int]:
        return {"up": self.ok, "ok": self.ok, "warning": self.warning,
                "down": self.critical, "critical": self.critical,
                }.get(state, self.muted)


def fmt(value: float | None, digits: int = 1) -> str:
    return "–" if value is None else f"{value:.{digits}f}"


def nice_ticks(lo: float, hi: float, most: int) -> list[float]:
    """Round axis values between lo and hi, at most `most` + 1 of them."""
    step = next((s for s in (1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000)
                 if (hi - lo) / s <= most), 5000)
    first = math.ceil(lo / step) * step
    return [first + i * step for i in range(int((hi - first) // step) + 1)]


# A new moon (2000-01-06 18:14 UTC) and the mean synodic month. Mean, not
# true phase: off by up to ~0.5 day (0.4 checked against 2024-01-11 new,
# 2024-01-25 full, 2025-12-20 new), invisible in a 44 px moon.
NEW_MOON_UNIX = 947182440
SYNODIC_DAYS = 29.530588853


def moon_phase(wall: datetime) -> float:
    """0 new, 0.25 first quarter, 0.5 full, 0.75 last quarter."""
    return (wall.timestamp() - NEW_MOON_UNIX) / 86400 / SYNODIC_DAYS % 1.0


@dataclass(frozen=True)
class Meteor:
    """A shooting star of the night peek: when it starts, the seed of its
    way and look, and the radiant it runs away from on a shower's night
    (panel pixels, off the frame); None: a random direction."""

    start: float
    seed: int
    radiant: tuple[float, float] | None = None


@dataclass(frozen=True)
class Shower:
    """A meteor shower: its nights of activity and the night of its
    maximum as (month, day) of the evening, and where its shooting stars
    come from. The radiant is a design choice, the same every year: a point
    just off the frame (the panel does not face north). sky: the
    constellation of its radiant (a key of CONSTELLATIONS) and the radiant's
    real RA and Dec in degrees; at the maximum ±1 night the constellation
    takes the peek's corner and the shooting stars come out of it."""

    name: str
    first: tuple[int, int]
    last: tuple[int, int]
    peak: tuple[int, int]
    strong: bool
    radiant: tuple[float, float]
    sky: tuple[str, float, float] | None = None


# The major showers, from the IMO Meteor Shower Calendar 2027 (Table 5,
# https://www.imo.net/files/meteor-shower/cal2027.pdf). The maximum moves
# by about a day from year to year, which the peak's ±1 night covers. IMO
# gives the UT date of the maximum; the night here is the one ending that
# morning, by its evening. Strong: ZHR 80 and more; the Ursids (ZHR 10)
# look like any other night and are left out. The radiants' RA and Dec
# (sky) from the same Table 5, at the maximum. Aquarius is too faint to
# read: the Eta Aquariids keep the month's constellation.
SHOWERS = (
    Shower("Quadrantids", (12, 28), (1, 12), (1, 3), True, (1340.0, -60.0),
           ("bootes", 230.0, 49.0)),
    Shower("Lyrids", (4, 14), (4, 30), (4, 22), False, (380.0, -100.0),
           ("lyra", 271.0, 34.0)),
    Shower("Eta Aquariids", (4, 19), (5, 28), (5, 5), False, (-80.0, 240.0)),
    Shower("Perseids", (7, 17), (8, 24), (8, 12), True, (900.0, -100.0),
           ("cassiopeia", 48.0, 58.0)),
    Shower("Orionids", (10, 2), (11, 7), (10, 21), False, (1360.0, 240.0),
           ("orion", 95.0, 16.0)),
    Shower("Leonids", (11, 6), (11, 30), (11, 17), False, (-80.0, 120.0),
           ("leo", 152.0, 22.0)),
    Shower("Geminids", (12, 4), (12, 20), (12, 13), True, (-60.0, -60.0),
           ("gemini", 112.0, 33.0)),
)
# Shooting stars per night peek, strong and medium: at the maximum ±1 night,
# ±2-3 nights, the rest of the activity. Stylized, not real rates: even the
# Geminids bring one or two a minute outdoors, mostly none in 15 s.
SHOWER_RATES = {True: (4.0, 2.0, 0.5), False: (2.0, 1.0, 0.3)}


@dataclass(frozen=True)
class Constellation:
    """A constellation for the night peek's corner: its stars as (name, RA
    and Dec in degrees, ICRS J2000, V magnitude, spectral class), the lines
    between them as pairs of star indexes, and its longest side in px."""

    stars: tuple[tuple[str, float, float, float, str], ...]
    lines: tuple[tuple[int, int], ...]
    size: int = 280


# Positions, V and spectral class from SIMBAD (CDS, queried 2026-12-16 via
# its mirror simbad.harvard.edu): ICRS J2000 coordinates (mostly Hipparcos,
# van Leeuwen 2007), the V flux SIMBAD lists. For the doubles SIMBAD gives
# no V for the pair (gam Leo, zet UMa, gam CrB, eps Lyr): V from the Yale
# Bright Star Catalogue, 5th ed. (VizieR V/50, same day), components
# combined. Rounded to 0.0001°, far below a pixel.
CONSTELLATIONS = {
    "auriga": Constellation(
        (("Capella", 79.1723, 45.9980, 0.08, "G"),
         ("Menkalinan", 89.8822, 44.9474, 1.90, "A"),
         ("Mahasim", 89.9303, 37.2126, 2.62, "A"),
         ("Elnath", 81.5730, 28.6075, 1.65, "B"),
         ("Hassaleh", 74.2484, 33.1661, 2.69, "K"),
         ("Almaaz", 75.4922, 43.8233, 2.99, "A"),
         ("Haedus", 76.6287, 41.2345, 3.18, "B")),           # eta Aur (IAU name)
        ((0, 1), (1, 2), (2, 3), (3, 4), (4, 0), (0, 5), (5, 6))),
    "gemini": Constellation(
        (("Castor", 113.6495, 31.8883, 1.58, "A"),
         ("Pollux", 116.3290, 28.0262, 1.14, "K"),
         ("Alhena", 99.4280, 16.3993, 1.92, "A"),
         ("Mebsuta", 100.9830, 25.1311, 2.98, "G"),
         ("Tejat", 95.7401, 22.5136, 2.87, "M"),
         ("Propus", 93.7194, 22.5068, 3.28, "M"),
         ("Wasat", 110.0307, 21.9823, 3.53, "F"),
         ("Mekbuda", 106.0272, 20.5703, 3.79, "G"),
         ("kap Gem", 116.1118, 24.3980, 3.57, "G"),
         ("tet Gem", 103.1972, 33.9613, 3.60, "A"),
         ("tau Gem", 107.7849, 30.2452, 4.42, "K")),
        ((0, 1), (0, 10), (10, 9), (10, 3), (3, 4), (4, 5), (1, 8), (1, 6),
         (6, 7), (7, 2), (10, 6))),
    "leo": Constellation(
        (("Regulus", 152.0930, 11.9672, 1.40, "B"),
         ("Algieba", 154.9931, 19.8415, 2.30, "K"),         # BSC 2.61 + 3.80
         ("Adhafera", 154.1726, 23.4173, 3.41, "F"),
         ("Rasalas", 148.1909, 26.0070, 3.88, "K"),
         ("eps Leo", 146.4628, 23.7743, 2.98, "G"),
         ("eta Leo", 151.8331, 16.7627, 3.41, "A"),
         ("Denebola", 177.2649, 14.5721, 2.13, "A"),
         ("Zosma", 168.5271, 20.5237, 2.53, "A"),
         ("Chertan", 168.5600, 15.4296, 3.35, "A")),
        ((0, 5), (5, 1), (1, 2), (2, 3), (3, 4), (1, 7), (7, 6), (6, 8),
         (8, 0), (7, 8))),
    "big_dipper": Constellation(
        (("Dubhe", 165.9320, 61.7510, 1.79, "G"),
         ("Merak", 165.4603, 56.3824, 2.37, "A"),
         ("Phecda", 178.4577, 53.6948, 2.44, "A"),
         ("Megrez", 183.8565, 57.0326, 3.32, "A"),
         ("Alioth", 193.5073, 55.9598, 1.77, "A"),
         ("Mizar", 200.9814, 54.9254, 2.06, "A"),           # BSC 2.27 + 3.95
         ("Alkaid", 206.8852, 49.3133, 1.86, "B")),
        ((0, 1), (1, 2), (2, 3), (3, 0), (3, 4), (4, 5), (5, 6))),
    "bootes": Constellation(
        (("Arcturus", 213.9153, 19.1824, -0.05, "K"),
         ("Izar", 221.2467, 27.0742, 2.45, "K"),
         ("Muphrid", 208.6712, 18.3977, 2.68, "G"),
         ("Seginus", 218.0195, 38.3082, 3.02, "A"),
         ("Nekkar", 225.4865, 40.3906, 3.52, "G"),
         ("del Boo", 228.8757, 33.3148, 3.49, "G"),
         ("rho Boo", 217.9575, 30.3714, 3.59, "K")),
        ((0, 6), (6, 3), (3, 4), (4, 5), (5, 1), (1, 0), (0, 2))),
    "corona_borealis": Constellation(
        (("tet CrB", 233.2324, 31.3591, 4.13, "B"),
         ("Nusakan", 231.9573, 29.1057, 3.68, "F"),
         ("Alphecca", 233.6720, 26.7147, 2.24, "A"),
         ("gam CrB", 235.6857, 26.2956, 3.84, "B"),          # BSC
         ("del CrB", 237.3985, 26.0684, 4.63, "G"),
         ("eps CrB", 239.3969, 26.8779, 4.13, "K"),
         ("iot CrB", 240.3607, 29.8511, 4.97, "A")),
        ((0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6))),
    "lyra": Constellation(
        (("Vega", 279.2347, 38.7837, 0.03, "A"),
         ("Sheliak", 282.5200, 33.3627, 3.42, "B"),
         ("Sulafat", 284.7359, 32.6896, 3.25, "B"),
         ("del2 Lyr", 283.6262, 36.8986, 4.30, "M"),
         ("zet1 Lyr", 281.1932, 37.6051, 4.36, "A"),
         # eps1 and eps2, 3.5' apart: one star at their mean, BSC's four
         # components (5.06, 6.02, 5.14, 5.37) combined.
         ("eps Lyr", 281.0898, 39.6414, 3.83, "A")),
        ((0, 5), (0, 4), (4, 1), (1, 2), (2, 3), (3, 4))),
    "cygnus": Constellation(
        (("Deneb", 310.3580, 45.2803, 1.25, "A"),
         ("Sadr", 305.5571, 40.2567, 2.23, "F"),
         ("Aljanah", 311.5528, 33.9703, 2.48, "K"),
         ("Fawaris", 296.2437, 45.1308, 2.87, "B"),
         ("Albireo", 292.6803, 27.9597, 3.08, "K"),
         ("zet Cyg", 318.2341, 30.2269, 3.21, "G"),
         ("eta Cyg", 299.0765, 35.0834, 3.88, "K")),
        ((0, 1), (1, 6), (6, 4), (3, 1), (1, 2), (2, 5))),
    "pegasus_square": Constellation(
        (("Alpheratz", 2.0969, 29.0904, 2.06, "B"),
         ("Scheat", 345.9436, 28.0828, 2.42, "M"),
         ("Markab", 346.1902, 15.2053, 2.48, "A"),
         ("Algenib", 3.3090, 15.1836, 2.84, "B")),
        ((0, 1), (1, 2), (2, 3), (3, 0))),
    "cassiopeia": Constellation(
        (("Caph", 2.2945, 59.1498, 2.27, "F"),
         ("Schedar", 10.1268, 56.5373, 2.23, "K"),
         ("Navi", 14.1772, 60.7167, 2.39, "B"),
         ("Ruchbah", 21.4540, 60.2353, 2.68, "A"),
         ("Segin", 28.5989, 63.6701, 3.37, "B")),
        ((0, 1), (1, 2), (2, 3), (3, 4))),
    # A cluster blown up to 280 px reads as random stars; no lines.
    "pleiades": Constellation(
        (("Alcyone", 56.8712, 24.1051, 2.87, "B"),
         ("Atlas", 57.2906, 24.0534, 3.63, "B"),
         ("Electra", 56.2189, 24.1133, 3.70, "B"),
         ("Maia", 56.4567, 24.3677, 3.87, "B"),
         ("Merope", 56.5816, 23.9484, 4.18, "B"),
         ("Taygeta", 56.3021, 24.4673, 4.30, "B"),
         ("Pleione", 57.2967, 24.1367, 5.09, "B")),
        (), size=110),
    "orion": Constellation(
        (("Betelgeuse", 88.7929, 7.4071, 0.42, "M"),
         ("Rigel", 78.6345, -8.2016, 0.13, "B"),
         ("Bellatrix", 81.2828, 6.3497, 1.64, "B"),
         ("Saiph", 86.9391, -9.6696, 2.06, "B"),
         ("Alnitak", 85.1897, -1.9426, 1.77, "O"),
         ("Alnilam", 84.0534, -1.2019, 1.69, "B"),
         ("Mintaka", 83.0017, -0.2991, 2.41, "O"),
         ("Meissa", 83.7845, 9.9342, 3.66, "O")),
        ((0, 2), (7, 0), (7, 2), (0, 4), (2, 6), (4, 5), (5, 6), (4, 3),
         (6, 1))),
}
# One per month, what stands high around midnight from ~50° N; a night
# counts by its evening, as the sky's seed.
MONTH_FIGURES = ("auriga", "gemini", "leo", "big_dipper", "bootes", "corona_borealis",
                 "lyra", "cygnus", "pegasus_square", "cassiopeia", "pleiades", "orion")


@dataclass(frozen=True)
class SkyFigure:
    """Tonight's constellation in the night peek: its key in
    CONSTELLATIONS, its corner (-1 left, 1 right, 0 the radiant's side)
    and, on a shower's maximum, the radiant's RA and Dec in degrees."""

    name: str
    side: int
    radiant: tuple[float, float] | None = None


def evening_of(wall: datetime, end: dtime) -> date:
    """The date a night began on: the wall clock less the night's end time
    (23:30 and 03:00 give the same evening), as the sky's seed counts."""
    return (wall - timedelta(hours=end.hour, minutes=end.minute)).date()


def days_to_peak(shower: Shower, evening: date) -> int:
    """Nights from evening to the shower's maximum, the nearest one across
    the year's end: negative once past it."""
    return min(((date(year, *shower.peak) - evening).days
                for year in (evening.year - 1, evening.year, evening.year + 1)), key=abs)


def shower_tonight(evening: date) -> tuple[Shower, float, bool] | None:
    """The shower active in the night that began on evening, with its
    shooting stars per peek and whether it is at its maximum (±1 night).
    Of two at once (Lyrids and Eta Aquariids), the one with more."""
    found = None
    for shower in SHOWERS:
        night = (evening.month, evening.day)
        if shower.first <= shower.last:
            active = shower.first <= night <= shower.last
        else:                             # across the year's end
            active = night >= shower.first or night <= shower.last
        if not active:
            continue
        days = abs(days_to_peak(shower, evening))
        peak, near, rest = SHOWER_RATES[shower.strong]
        rate = peak if days <= 1 else near if days <= 3 else rest
        if found is None or rate > found[1]:
            found = (shower, rate, days <= 1)
    return found


def next_shower(evening: date) -> Shower:
    """The shower whose maximum comes next, one going on (±1 night)
    included."""
    def ahead(shower: Shower) -> int:
        days = days_to_peak(shower, evening)
        return days if days >= -1 else days + 365
    return min(SHOWERS, key=ahead)


def night_figure(evening: date, shower: tuple[Shower, float, bool] | None) -> SkyFigure:
    """The constellation of the night that began on evening: at a shower's
    maximum (±1 night, shower as shower_tonight gives it) its radiant's, on
    the radiant's side; else the month's, left or right by the night's own
    seed (a string: an int seed is taken as its absolute value, and the
    stars' seed is the evening's ordinal)."""
    if shower and shower[2] and shower[0].sky:
        name, ra, dec = shower[0].sky
        return SkyFigure(name, 0, (ra, dec))
    side = random.Random(f"figure {evening}").choice((-1, 1))
    return SkyFigure(MONTH_FIGURES[evening.month - 1], side)


# The window's c steps through these: the twelve months, then the shower
# nights that bring their own constellation.
FIGURE_DEMOS: tuple[int | Shower, ...] = (*range(1, 13), *(s for s in SHOWERS if s.sky))


def gnomonic(ra: float, dec: float, ra0: float, dec0: float) -> tuple[float, float]:
    """A star at ra, dec on the plane touching the sky at ra0, dec0 (all in
    degrees), as on a star chart: north up and east left, y down as on the
    panel; in units of the radius."""
    ra, dec, ra0, dec0 = map(math.radians, (ra, dec, ra0, dec0))
    cos_c = (math.sin(dec0) * math.sin(dec)
             + math.cos(dec0) * math.cos(dec) * math.cos(ra - ra0))
    xi = math.cos(dec) * math.sin(ra - ra0) / cos_c
    eta = (math.cos(dec0) * math.sin(dec)
           - math.sin(dec0) * math.cos(dec) * math.cos(ra - ra0)) / cos_c
    return -xi, -eta


def age_text(seconds: float) -> str:
    minutes = int(seconds // 60)
    return f"{minutes} min" if minutes < 120 else f"{minutes // 60} h"


def since_text(seconds: float) -> str:
    """How long an alert fires: age_text, from two days on in days."""
    return age_text(seconds) if seconds < 48 * 3600 else f"{int(seconds // 86400)} d"


def duration_label(seconds: float) -> str:
    """A focus duration: "25 min"; under a minute (a test on the panel) "30 s"."""
    return f"{round(seconds / 60)} min" if seconds >= 60 else f"{round(seconds)} s"


def print_duration(seconds: float | None) -> str:
    """A print's time: "53 min", "10 h 59 min"."""
    if seconds is None:
        return "–"
    hours, minutes = divmod(round(seconds / 60), 60)
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def print_remaining(printer: dict, state_age: float) -> float | None:
    """The printer's own estimate, counted on from when the document was
    fetched while it prints; held while it waits (paused, attention)."""
    remaining = reading(printer, "remaining_s")
    if remaining is None or printer.get("state") != "PRINTING":
        return remaining
    return max(0.0, remaining - state_age)


def print_end(printer: dict, wall: datetime, state_age: float) -> datetime | None:
    """When a running job ends or, once done, when it last printed. None
    while it waits: the end moves until it goes on."""
    job = printer.get("state")
    if job in ("FINISHED", "STOPPED"):
        finished = reading(printer, "finished_at")
        return None if finished is None else datetime.fromtimestamp(finished)
    remaining = print_remaining(printer, state_age)
    if job != "PRINTING" or remaining is None:
        return None
    return wall + timedelta(seconds=remaining)


def clock_text(at: datetime, wall: datetime) -> str:
    """"07:40", with the weekday once it is a day or more away."""
    return f"{at:%a %H:%M}" if abs((at - wall).total_seconds()) >= 20 * 3600 else f"{at:%H:%M}"


def print_status(printer: dict, wall: datetime, state_age: float) -> str:
    """One line for the footer and the night peek:
    "Print 93 % · done 15:42", "Print paused · 93 %", "Print done 15:42"."""
    job = printer.get("state", "")
    progress = reading(printer, "progress_pct")
    share = "" if progress is None else f"{progress:.0f} %"
    end = print_end(printer, wall, state_age)
    if job == "PRINTING":
        text = f"Print {share}".rstrip()
        return f"{text} · done {clock_text(end, wall)}" if end else text
    if job in ("PAUSED", "ATTENTION"):
        return f"Print {PRINT_STATES[job].lower()}" + (f" · {share}" if share else "")
    if job == "ERROR":
        return "Printer error"
    word = "done" if job == "FINISHED" else "stopped"
    return f"Print {word} {clock_text(end, wall)}" if end else f"Print {word}"


def when_text(start: datetime, end: datetime, all_day: bool,
              wall: datetime) -> str:
    if start <= wall < end:
        return "Now" if all_day else f"Now – {end:%H:%M}"
    days = (start.date() - wall.date()).days
    # The weekday alone is unique for six days; from day seven on it repeats
    # today's, so the date is added.
    day = ("Today" if days == 0 else f"{start:%a}" if days < 7
           else f"{start:%a} {start.day}")
    return day if all_day else f"{day} {start:%H:%M}"


@dataclass
class Frame:
    """Everything a screen needs besides the state document."""

    wall: datetime
    now: float                # monotonic, drives animations
    state_age: float          # seconds since the last successful poll
    stale_after: float
    calendar_stale_after: float
    climate_stale_after: float
    heating_stale_after: float
    co2_warning: float
    co2_critical: float
    night: tuple[dtime, dtime]   # start, end: the band on the trends overlays
    feed_read_at: float = 0.0    # Unix time: feed entries after it count as new
    feed_new_after: float = 0.0  # the same before the centre was opened: its dots
    feed_scroll: float = 0.0     # the centre's or a column's list, pixels scrolled down
    feed_days: int = 7           # feed.days: its end says how far it reaches
    focus: tuple[float, float] | None = None   # focus timer: seconds left, of total
    wlan: str | None = None      # "WLAN down", "WLAN -66 dBm", see wlan_status
    wlan_arcs: int | None = None   # lit arcs of the centre's WLAN fan, see wlan_arcs
    clock_tap: bool = False      # a tap on the clock opens the focus dialog
    calendar_sync: str | None = None   # the week's sync button: "syncing", "failed"
    gitea_stale_after: float = 3600.0
    meteors: tuple[Meteor, ...] = ()   # night peek: its shooting stars, see App.update_meteors
    shower_hint: str | None = None     # night peek: "Geminids tonight" at a shower's maximum
    figure: SkyFigure | None = None    # night peek: tonight's constellation, see App.peek_figure
    # Night peek: star ripple from a touch (origin, start, waking), see ripple_at.
    ripple: tuple[tuple[int, int], float, bool] | None = None
    due_days: int = 30           # the Gitea page lists issues due within this
    progress_column: str = "In progress"    # board column whose titles it shows
    done_column: str = "Done"    # board column that counts the closed issues

    @property
    def stale(self) -> bool:
        """No homelab data within stale_after: hosts, alerts and the overall
        status are unknown, not their last value."""
        return self.state_age > self.stale_after


class FlipClock:
    """HH MM as four split-flap cards.

    A changed digit flips like the real mechanism: the old top half folds
    down onto the hinge and uncovers the new top, then the new bottom half
    falls from the hinge over the old bottom. Each card is drawn once per
    digit and only scaled while it moves.
    """

    CARD_W, CARD_H, GAP, PAIR_GAP = 140, 220, 12, 40
    WIDTH = 4 * CARD_W + 2 * GAP + PAIR_GAP

    def __init__(self, theme: Theme, duration: float):
        self.t = theme
        self.duration = duration
        self._cards: dict[str, dict[str, pygame.Surface]] = {}   # per palette
        self.shown: str | None = None   # digits at rest, or flipping towards
        self.prev = ""                   # digits before the running flip
        self.started = 0.0

    @property
    def cards(self) -> dict[str, pygame.Surface]:
        """The ten digit cards in the current palette, drawn on first use."""
        if self.t.name not in self._cards:
            self._cards[self.t.name] = {str(n): self._card(str(n)) for n in range(10)}
        return self._cards[self.t.name]

    def _card(self, digit: str) -> pygame.Surface:
        w, h, half = self.CARD_W, self.CARD_H, self.CARD_H // 2
        card = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(card, self.t.flip_bottom, (0, 0, w, h), border_radius=10)
        pygame.draw.rect(card, self.t.flip_top, (0, 0, w, half),
                         border_top_left_radius=10, border_top_right_radius=10)
        glyph = self.t.fonts["flip"].render(digit, True, self.t.text)
        ink = glyph.get_bounding_rect()     # centre the digit, not its line box
        card.blit(glyph, (w // 2 - ink.centerx, half - ink.centery))
        pygame.draw.line(card, self.t.bg, (0, half), (w, half), 3)
        for x in (0, w):                    # notches where the axle sits
            pygame.draw.circle(card, self.t.bg, (x, half), 5)
        return card

    def animating(self, now: float) -> bool:
        return bool(self.prev) and now - self.started < self.duration

    def draw(self, surface: pygame.Surface, x: int, y: int, digits: str,
             now: float) -> pygame.Rect:
        if self.shown is None:
            self.shown = digits             # first frame: no flip from nothing
        if digits != self.shown:
            self.prev, self.shown, self.started = self.shown, digits, now
        t = (now - self.started) / self.duration if self.duration > 0 else 1.0
        if t >= 1.0:
            self.prev = ""
        for i, digit in enumerate(digits):
            cx = x + i * (self.CARD_W + self.GAP) + (
                self.PAIR_GAP - self.GAP if i >= 2 else 0)
            old = self.prev[i] if self.prev else digit
            if old == digit:
                surface.blit(self.cards[digit], (cx, y))
            else:
                # Ease in: a falling flap accelerates.
                self._flip(surface, cx, y, self.cards[old], self.cards[digit], t * t)
        return pygame.Rect(x, y, self.WIDTH, self.CARD_H)

    def _flip(self, surface: pygame.Surface, x: int, y: int,
              old: pygame.Surface, new: pygame.Surface, e: float) -> None:
        w, half = self.CARD_W, self.CARD_H // 2
        surface.blit(new.subsurface((0, 0, w, half)), (x, y))
        surface.blit(old.subsurface((0, half, w, self.CARD_H - half)), (x, y + half))
        if e < 0.5:
            k = 1.0 - e / 0.5               # old top, folding down to the hinge
            flap = old.subsurface((0, 0, w, half))
            height = max(1, int(half * k))
            image = pygame.transform.smoothscale(flap, (w, height))
            top = y + half - height
        else:
            k = (e - 0.5) / 0.5             # new bottom, falling from the hinge
            flap = new.subsurface((0, half, w, self.CARD_H - half))
            height = max(1, int((self.CARD_H - half) * k))
            image = pygame.transform.smoothscale(flap, (w, height))
            top = y + half
        # Darker while edge-on, as the flap turns away from the light.
        shade = int(255 * (0.55 + 0.45 * k))
        image.fill((shade, shade, shade), special_flags=pygame.BLEND_RGB_MULT)
        surface.blit(image, (x, top))


@dataclass
class TrendChart:
    """One plot of a trends overlay (Painter.trend_axes, trend_lines). rows:
    (points, colour), the colour fixed or a function of the value (CO2 by
    its thresholds)."""

    title: str
    rows: list[tuple[list[tuple[float, float | None]], Any]]
    unit: float                    # the value range is rounded to it
    ticks: int                     # most ticks on the value axis
    tick_fmt: str
    value_fmt: str                 # the current value at the line's end
    share: float = 0.0             # of the plots' height; the last takes the rest
    floor: float | None = None     # fixed bottom of the range, else from the data
    min_top: float | None = None   # the range reaches at least this
    peak: str | None = None        # marks the first row's maximum, "max {:.0f}"


@dataclass
class TrendAxes:
    """Where Painter.trend_axes put the plots, and how time and value map
    to pixels."""

    t0: float
    t1: float
    rects: list[pygame.Rect]
    scales: list[tuple[float, float] | None]

    def x_of(self, at: float) -> float:
        x0, x1 = self.rects[0].left, self.rects[0].right
        return x0 + (at - self.t0) / (self.t1 - self.t0) * (x1 - x0)

    def y_of(self, i: int, v: float) -> float:
        lo, hi = self.scales[i]
        return self.rects[i].bottom - (v - lo) / (hi - lo) * self.rects[i].h


def soft_dot(d: float, colour) -> pygame.Surface:
    """A round dot d px across with a soft edge: drawn at 4x and scaled
    down. The night peek's stars and shooting stars."""
    side = math.ceil(d) + 2
    big = pygame.Surface((4 * side, 4 * side), pygame.SRCALPHA)
    pygame.draw.circle(big, colour, (2 * side, 2 * side), 2 * d)
    return pygame.transform.smoothscale(big, (side, side))


class Painter:
    def __init__(self, surface: pygame.Surface, theme: Theme,
                 flip_duration: float = 0.6):
        self.s = surface
        self.t = theme
        self.flip = FlipClock(theme, flip_duration)
        self._glow: pygame.Surface | None = None
        self._glow_key: tuple | None = None
        self._trail_sprites: dict[tuple, pygame.Surface] = {}
        self._glows: dict[tuple, list[pygame.Surface]] = {}     # per palette
        self._glow_sizes: dict[tuple, pygame.Surface] = {}       # scaled, see glow_field
        self._canvas: pygame.Surface | None = None
        # True while the glow drifts behind the page: cards let it through.
        self.see_through = False
        # True while the glow is its own GPU layer (App.glow_layer): the page
        # goes onto a transparent surface, glow_field only fills _canvas.
        self.layered = False
        self._card_fills: dict[tuple, pygame.Surface] = {}
        self._skeletons: dict[tuple, pygame.Surface] = {}
        # Where home() put each of BOOT_PARTS, for the boot screen.
        self.parts: dict[str, pygame.Rect] = {}
        # Tap targets of the frame just drawn: (rect, action) for App.press.
        self.hits: list[tuple[pygame.Rect, tuple]] = []
        self._icons: dict[tuple, pygame.Surface] = {}
        # The night peek's sky of the current night and palette: (sprite,
        # its brightened sprite, position, twinkle period as a share of
        # twinkle_s or 0, phase), see stars(). twinkle_s: animation.twinkle,
        # 0 a still sky.
        self._stars: dict[tuple, list[tuple[pygame.Surface, pygame.Surface,
                                            pygame.Rect, float, float]]] = {}
        # Tonight's constellation placed on the panel, per SkyFigure (see
        # figure_layout), and its lines drawn once: (stars' key, surface, rect).
        self._figures: dict[tuple, dict] = {}
        self._lines: tuple[tuple, pygame.Surface, pygame.Rect] | None = None
        self.twinkle_s = 0.0
        self.meteor_s = 0.0               # animation.meteor, see meteor()
        self.ripple_s = 0.0               # animation.ripple, see ripple_at()
        self._mids: dict[str, int] = {}
        # Trend lines per overlay: name -> (history, key, layers), see trend_lines().
        self._trends: dict[str, tuple] = {}
        # The host whose trends the host overlay shows (a tap on its row).
        self.detail_host: str | None = None
        # The board column the column overlay lists and the issue the issue
        # overlay shows (a tap on its row).
        self.detail_column: str | None = None
        self.detail_issue: int | None = None
        # (days, palette, surface) of the contribution grid, see contribution_grid().
        self._grid: tuple | None = None
        self.width, self.height = surface.get_size()
        # Cards end here; the footer below starts with a hairline.
        self.content_bottom = self.height - 108
        # The notification shade covers everything above that hairline.
        self.shade_bottom = self.height - 92
        # How far the list scrolls, as last drawn (notifications, column).
        self.feed_max_scroll = 0

    def text(self, font: str, value: str, colour, pos, anchor: str = "topleft",
             max_width: int | None = None) -> pygame.Rect:
        face = self.t.fonts[font]
        if max_width is not None and face.size(value)[0] > max_width:
            while value and face.size(value + "…")[0] > max_width:
                value = value[:-1]
            value += "…"
        image = face.render(value, True, colour)
        rect = image.get_rect(**{anchor: pos})
        self.s.blit(image, rect)
        return rect

    def text_mid(self, font: str) -> int:
        """Optical middle of a line of text below its top, for dots and icons
        beside it: halfway between the middle of a capital and of a lowercase
        letter. The line box's middle sits lower (descender room) and a
        fixed 16 px for the 28 px label sat 3-6 px too high (2026-11-25)."""
        if font not in self._mids:
            face = self.t.fonts[font]
            middles = [face.render(c, True, (255, 255, 255)).get_bounding_rect().centery
                       for c in ("H", "x")]
            self._mids[font] = round(sum(middles) / len(middles))
        return self._mids[font]

    def dot(self, colour, center, radius: int = 9, ring: bool = False) -> None:
        """ring: an unknown state (no data), unlike a grey dot (off)."""
        pygame.draw.circle(self.s, colour, center, radius, width=3 if ring else 0)

    def co2_colour(self, ppm: float | None, f: Frame):
        if ppm is None:
            return self.t.muted
        if ppm >= f.co2_critical:
            return self.t.critical
        if ppm >= f.co2_warning:
            return self.t.warning
        return self.t.ok

    def card(self, rect: pygame.Rect, title: str, title_colour=None,
             beside: bool = False) -> pygame.Rect:
        """Surface with a hairline edge and a title. Returns the content box.
        Over the glow (see_through) the surface is see-through, like the
        boot skeleton's cards. beside: a one-row card, the title at mid
        height on the left, the content box the whole inner width."""
        if self.see_through:
            self.s.blit(self._card_fill(rect.size), rect.topleft)
        else:
            pygame.draw.rect(self.s, self.t.surface, rect, border_radius=12)
        pygame.draw.rect(self.s, self.t.hairline, rect, width=1, border_radius=12)
        if beside:
            self.text("card_title", title, title_colour or self.t.accent,
                      (rect.x + 24, rect.centery), "midleft")
            return pygame.Rect(rect.x + 24, rect.y, rect.w - 48, rect.h)
        self.text("card_title", title, title_colour or self.t.accent,
                  (rect.x + 24, rect.y + 16))
        return pygame.Rect(rect.x + 24, rect.y + 52, rect.w - 48, rect.h - 68)

    CARD_ALPHA = 160             # see-through card fill over the glow

    def _card_fill(self, size: tuple[int, int]) -> pygame.Surface:
        """A see-through card fill, drawn once per size and palette:
        pygame.draw ignores alpha when it draws onto the frame."""
        key = (size, self.t.surface)
        fill = self._card_fills.get(key)
        if fill is None:
            fill = pygame.Surface(size, pygame.SRCALPHA)
            pygame.draw.rect(fill, (*self.t.surface, self.CARD_ALPHA), fill.get_rect(),
                             border_radius=12)
            self._card_fills[key] = fill
        return fill

    # -- pages --------------------------------------------------------------

    def home(self, state: State, f: Frame, top: int) -> None:
        clock = self.flip.draw(self.s, 64, top, f"{f.wall:%H%M}", f.now)
        if f.clock_tap:
            self.hit(clock, ("open", "focus"))
        date = self.text("date", f"{f.wall:%A}, {f.wall.day} {f.wall:%B}",
                         self.t.muted, (66, clock.bottom + 12))
        if f.focus:
            self.focus_progress(clock, date, *f.focus)
        calendar = pygame.Rect(64, date.bottom + 24, 640,
                               self.content_bottom - date.bottom - 24)
        self.calendar(state, f, calendar)
        self.hit(calendar, ("open", "week"))
        self.climate(state, f, pygame.Rect(
            736, top, self.width - 64 - 736, self.content_bottom - top))
        self.parts.update(
            clock=clock, calendar=calendar,
            date=pygame.Rect(date.x - 4, date.y - 4, max(date.w, 320) + 8, date.h + 8),
            footer=pygame.Rect(0, self.content_bottom, self.width,
                               self.height - self.content_bottom))

    def focus_progress(self, clock: pygame.Rect, date: pygame.Rect,
                       left: float, total: float) -> None:
        """A running focus timer: a bar under the clock that shrinks with the
        time left, and the minutes left after the date. Without "Focus": the
        longest date ("Wednesday, 28 September") with it ran into the
        climate column (x 768 of 736)."""
        bar = pygame.Rect(clock.x, clock.bottom + 5, clock.w, 4)
        pygame.draw.rect(self.s, self.t.hairline, bar, border_radius=2)
        share = min(1.0, max(0.0, left / total))
        pygame.draw.rect(self.s, self.t.accent, (bar.x, bar.y, round(bar.w * share), bar.h),
                         border_radius=2)
        self.text("date", f"  ·  {math.ceil(left / 60)} min", self.t.accent, date.topright)

    def calendar(self, state: State, f: Frame, area: pygame.Rect) -> None:
        box = self.card(area, "Next")
        events = state.upcoming(f.wall, max(1, box.h // 52))
        if events is None:
            self.text("event", "No calendar data", self.t.muted, box.topleft)
            return
        if not events:
            self.text("event", "Nothing planned", self.t.muted, box.topleft)
            return
        # Title column from the widest usual "when" text, not a fixed offset:
        # it moves with the font size. Only a dated label (day seven) widens
        # it, so the titles keep their place otherwise.
        label = self.t.fonts["label"]
        whens = [when_text(start, end, bool(event.get("all_day")), f.wall)
                 for start, end, event in events]
        width = max(label.size(text)[0]
                    for text in ("Now – 00:00", "Today 00:00", "Wed 00:00", *whens))
        title_x = box.x + 22 + width + 24
        for i, ((start, end, event), when) in enumerate(zip(events, whens)):
            y = box.y + i * 52
            colour = self.t.calendar(event.get("calendar"))
            pygame.draw.rect(self.s, colour, (box.x, y + 4, 6, 32), border_radius=3)
            self.text("label", when, self.t.muted, (box.x + 22, y + 20), "midleft")
            self.text("event", event.get("title", "?"), self.t.text,
                      (title_x, y + 20), "midleft", max_width=box.right - title_x)

    def climate(self, state: State, f: Frame, area: pygame.Rect) -> None:
        indoor, outdoor = state.climate("indoor"), state.climate("outdoor")
        gap = 16
        height = (area.h - 2 * gap) // 3
        rows = [pygame.Rect(area.x, area.y + i * (height + gap), area.w, height)
                for i in range(3)]
        self.parts.update({f"climate{i}": row for i, row in enumerate(rows)})
        for row in rows:
            self.hit(row, ("open", "trends"))

        box = self.card(rows[0], *self.climate_title("Indoor", indoor, f))
        self.measure(box.x, box.centery - 28, fmt(reading(indoor, "temperature_c")), "°C",
                     f"{fmt(reading(indoor, 'humidity_pct'), 0)} %")

        ppm = state.co2()
        colour = self.co2_colour(ppm, f)
        # CO2 comes from the indoor module, so it is as old as that reading.
        box = self.card(rows[1], *self.climate_title("CO₂", indoor, f))
        hint = "wind" if ppm is not None and ppm >= f.co2_critical else None
        value = self.measure(box.x + 34, box.centery - 28, fmt(ppm, 0), "ppm",
                             hint_icon=hint, hint_colour=colour)
        self.dot(colour, (box.x + 10, value.centery + 4), 10)

        box = self.card(rows[2], *self.climate_title("Outdoor", outdoor, f))
        self.measure(box.x, box.centery - 28, fmt(reading(outdoor, "temperature_c")), "°C",
                     f"{fmt(reading(outdoor, 'humidity_pct'), 0)} %")

    def climate_title(self, name: str, module: dict, f: Frame) -> tuple[str, Any]:
        """Card title and its colour: the age of the module's own reading
        past climate_stale_after, in the warning colour."""
        updated = reading(module, "updated")
        if updated is not None:
            age = f.wall.timestamp() - updated
            if age > f.climate_stale_after:
                return f"{name} · {age_text(age)} old", self.t.warning
        elif module:
            return f"{name} · age unknown", self.t.warning
        return name, None

    def measure(self, x: int, y: int, value: str, unit: str,
                extra: str | None = None, hint_icon: str | None = None,
                hint_colour=None) -> pygame.Rect:
        rect = self.text("value", value, self.t.text, (x, y - 8))
        unit_rect = self.text("unit", unit, self.t.muted,
                              (rect.right + 8, rect.bottom - 10), "bottomleft")
        if extra:
            self.text("unit", extra, self.t.muted,
                      (unit_rect.right + 28, unit_rect.bottom), "bottomleft")
        if hint_icon:
            image = self.icon(hint_icon, 52, hint_colour or self.t.muted)
            # Centred on the unit's x-height line, so it sits with the text.
            mid = unit_rect.top + self.text_mid("unit")
            self.s.blit(image, image.get_rect(midleft=(unit_rect.right + 24, mid)))
        return rect

    AGENDA_DAY_H, AGENDA_EVENT_H = 46, 38

    def week(self, state: State, f: Frame, top: int) -> None:
        """The next seven days from today as an agenda in two columns, one
        line per event; opened by a tap on "Next". A grid of seven 148 px columns left 2.4 mm text on
        the 7" panel, unreadable at arm's length; this keeps 26 px titles."""
        self.calendar_sync(state, f, top)
        if state.events() is None:
            self.text("event", "No calendar data", self.t.muted,
                      (self.width // 2, (top + self.content_bottom) // 2), "center")
            return
        today = datetime.combine(f.wall.date(), dtime())
        days = [(today + timedelta(days=i), i == 0,
                 state.on_day(today + timedelta(days=i)) or []) for i in range(7)]
        gap = 32
        width = (self.width - 128 - gap) // 2
        columns = [pygame.Rect(64 + c * (width + gap), top, width,
                               self.content_bottom - top) for c in (0, 1)]
        bottom = columns[0].bottom
        day_h, event_h = self.AGENDA_DAY_H, self.AGENDA_EVENT_H
        column, y, hidden = 0, top, 0
        free: list[datetime] = []          # trailing free days that did not fit
        for i, (day, is_today, events) in enumerate(days):
            block = day_h + len(events) * event_h
            head = day_h + (event_h if events else 0)    # header plus first event
            # Keep a day together: if it fits a column of its own, start it
            # on the right instead of splitting it across the columns.
            if y + block > bottom and column == 0 and (top + block <= bottom
                                                       or y + head > bottom):
                column, y = 1, top
            elif y + head > bottom:
                hidden = sum(len(d[2]) for d in days[i:])
                # Only free days left: say so, or the week seems to end here.
                free = [] if hidden else [d[0] for d in days[i:]]
                break
            self.agenda_day(columns[column], y, day, is_today, not events)
            y += day_h
            for k, item in enumerate(events):
                if y + event_h > bottom:
                    if column == 1:
                        hidden = len(events) - k + sum(len(d[2]) for d in days[i + 1:])
                        break
                    # A day longer than a column: carry on with its header again.
                    column, y = 1, top
                    self.agenda_day(columns[1], y, day, is_today, False, cont=True)
                    y += day_h
                self.agenda_event(columns[column], y, item, f)
                y += event_h
            if hidden:
                break
        if hidden:
            self.text("label", f"+{hidden} more", self.t.muted,
                      (columns[1].x, min(y, bottom - 28)))
        elif free:
            span = f"{free[0]:%a} {free[0].day}"
            if len(free) > 1:
                span += f" – {free[-1]:%a} {free[-1].day}"
            self.text("label", f"{span} · free", self.t.muted,
                      (columns[1].x, min(y, bottom - 28)))

    def calendar_sync(self, state: State, f: Frame, top: int) -> None:
        """Sync button left of the week's close icon, and beside it when
        every calendar last loaded, or that a fetch runs or failed. Only with
        calendars configured; a tap fetches them at once (App.act)."""
        ages = [age for _, age in state.calendar_ages(f.wall)]
        if not ages:
            return
        t, y = self.t, self.header_y(top)
        syncing = f.calendar_sync == "syncing"
        image = self.icon("sync", 40, t.accent if syncing else t.muted)
        rect = self.s.blit(image, image.get_rect(center=(self.width - 64 - 20 - self.HIT, y)))
        self.hit(rect, ("sync",))
        updated = ""
        if None not in ages:
            at = f.wall - timedelta(seconds=max(ages))     # the oldest calendar
            updated = f"{at:%H:%M}" if at.date() == f.wall.date() else f"{at:%a %H:%M}"
        if syncing:
            text, colour = "Syncing…", t.muted
        elif f.calendar_sync == "failed":
            text = "Sync failed" + (f" · updated {updated}" if updated else "")
            colour = t.warning
        elif updated:
            text, colour = f"Updated {updated}", t.muted
        else:
            return
        self.text("label", text, colour, (rect.centerx - self.HIT // 2 - 8, y), "midright")

    def agenda_day(self, col: pygame.Rect, y: int, day: datetime,
                   is_today: bool, free: bool, cont: bool = False) -> None:
        name = "Today" if is_today else f"{day:%a} {day.day}"
        if cont:
            name += " (cont.)"
        rect = self.text("agenda_day", name, self.t.accent if is_today else self.t.muted,
                         (col.x, y + 8))
        if free:
            rect = self.text("agenda", "·  free", self.t.muted,
                             (rect.right + 14, rect.centery), "midleft")
        pygame.draw.line(self.s, self.t.hairline, (rect.right + 14, rect.centery),
                         (col.right, rect.centery))

    def agenda_event(self, col: pygame.Rect, y: int, item: tuple, f: Frame) -> None:
        start, end, event = item
        colour = self.t.calendar(event.get("calendar"))
        pygame.draw.rect(self.s, colour, (col.x, y + 6, 4, 26), border_radius=2)
        # Today's events that are over stay visible, but step back.
        done = end <= f.wall
        if event.get("all_day"):
            self.text("label", "all day", self.t.muted, (col.x + 16, y + 19), "midleft")
        else:
            self.text("agenda_time", f"{start:%H:%M}", self.t.muted,
                      (col.x + 16, y + 19), "midleft")
        x = col.x + 16 + 18 + max(self.t.fonts["label"].size("all day")[0],
                                  self.t.fonts["agenda_time"].size("00:00")[0])
        self.text("agenda", event.get("title", "?"), self.t.muted if done else self.t.text,
                  (x, y + 19), "midleft", max_width=col.right - x)

    HOST_ROW = 56                # host row pitch, less when they would not fit
    HOST_COLUMN = 120            # figure columns, right edge to right edge
    # Disk column: shown from DISK_SHOWN % of a root filesystem on, so it
    # comes before the alert; coloured as DiskSpaceWarning/Critical (alerts.yml).
    DISK_SHOWN, DISK_WARNING, DISK_CRITICAL = 70, 80, 90
    # Updates column: a host's pending packages, shown once its last
    # system-update is UPDATES_SHOWN days old (the monthly window missed),
    # coloured from SystemUpdateOverdue's threshold on (alerts.yml).
    UPDATES_SHOWN, UPDATES_WARNING = 30, 45

    def updates_due(self, host: dict) -> bool:
        return ((reading(host, "updates") or 0) > 0 and
                (reading(host, "update_days") or 0) >= self.UPDATES_SHOWN)

    def homelab(self, state: State, f: Frame, top: int) -> None:
        """The hosts at full width; alerts have a page of their own
        (State.pages)."""
        # Without fresh data the last states are unknown, not still true:
        # grey rings, and the card titles say how old the last copy is.
        note, title_colour = "", None
        if f.stale:
            note, title_colour = f" · {age_text(f.state_age)} old", self.t.warning
        card = pygame.Rect(64, top, self.width - 128, self.content_bottom - top)
        box = self.card(card, "Hosts" + note, title_colour)
        hosts = state.hosts
        pitch = min(self.HOST_ROW, box.h // max(1, len(hosts)))
        # The figures right-aligned in columns, headed on the title line,
        # all in muted: a spike is no news, alerts carry what lasts. Disk
        # only while a root filesystem is DISK_SHOWN full, coloured from the
        # alert thresholds on; updates the same way, see updates_due. Old
        # data shows none: they would pass as now.
        columns = [("CPU", "cpu"), ("RAM", "mem"), ("°C", "temp")]
        if any((reading(h, "disk") or 0) >= self.DISK_SHOWN for h in hosts):
            columns.append(("Disk", "disk"))
        if any(self.updates_due(h) for h in hosts):
            columns.append(("Upd", "updates"))
        if f.stale:
            columns = []
        label = self.t.fonts["label"]
        rights = [box.right - (len(columns) - 1 - i) * self.HOST_COLUMN
                  for i in range(len(columns))]
        for (head, _), right in zip(columns, rights):
            self.text("label", head, self.t.muted, (right, card.y + 16), "topright")
        names_end = (rights[0] - label.size("100")[0] - 16) if columns else box.right
        # Figures share the name's baseline.
        drop = self.t.fonts["host"].get_ascent() - label.get_ascent()
        for i, host in enumerate(hosts):
            y = box.y + i * pitch
            name = host.get("name", "?")
            colour = self.t.muted if f.stale else self.t.status(host.get("state", ""))
            self.dot(colour, (box.x + 10, y + 20), ring=f.stale)
            self.text("host", name, self.t.text, (box.x + 34, y),
                      max_width=names_end - box.x - 34)
            # The row's strip, centred on its line like the dot.
            self.hit(pygame.Rect(box.x, y + 20 - pitch // 2, box.w, pitch), ("host", name),
                     grow=False)
            if host.get("state") != "up":
                continue
            for (_, key), right in zip(columns, rights):
                value = reading(host, key)
                if key == "disk":
                    if value is None or value < self.DISK_SHOWN:
                        continue
                    tone = (self.t.critical if value >= self.DISK_CRITICAL else
                            self.t.warning if value >= self.DISK_WARNING else self.t.muted)
                elif key == "updates":
                    if not self.updates_due(host):
                        continue
                    tone = (self.t.warning if reading(host, "update_days") >= self.UPDATES_WARNING
                            else self.t.muted)
                else:
                    tone = self.t.muted
                self.text("label", "–" if value is None else f"{value:.0f}", tone,
                          (right, y + drop), "topright")

    def alerts(self, state: State, f: Frame, top: int) -> None:
        """Firing alerts, or the silent watchdog: a page only while there is
        one of them, see State.pages. Old data as on the homelab page."""
        note, title_colour = "", None
        if f.stale:
            note, title_colour = f" · {age_text(f.state_age)} old", self.t.warning
        card = pygame.Rect(64, top, self.width - 128, self.content_bottom - top)
        box = self.card(card, "Alerts" + note, title_colour)
        if not state.alerts and state.watchdog_silent:
            self.text("host", "Watchdog silent",
                      self.t.muted if f.stale else self.t.warning, box.topleft)
            self.text("label", "Alerting may be broken",
                      self.t.muted, (box.x, box.y + 46), max_width=box.w)
        for i, alert in enumerate(state.alerts[:max(1, box.h // 92)]):
            y = box.y + i * 92
            colour = self.t.muted if f.stale else self.t.status(alert.get("severity", ""))
            self.dot(colour, (box.x + 10, y + 22), ring=f.stale)
            # How long it fires, on the name's baseline: new or standing.
            end = box.right
            since = reading(alert, "since")
            if since is not None:
                drop = self.t.fonts["host"].get_ascent() - self.t.fonts["label"].get_ascent()
                age = self.text("label", since_text(max(0.0, f.wall.timestamp() - since)),
                                self.t.muted, (box.right, y + drop), "topright")
                end = age.left - 16
            self.text("host", alert.get("name", "?"), self.t.text, (box.x + 34, y),
                      max_width=end - box.x - 34)
            self.text("label", alert.get("summary") or alert.get("instance", ""),
                      self.t.muted, (box.x + 34, y + 46), max_width=box.w - 34)

    def heating(self, state: State, f: Frame, top: int) -> None:
        """Hot water and heating circuit of the Vitotronic on Hephaestus.
        A page only while it heats, see State.pages."""
        data = state.heating
        note, colour = "", None
        updated = reading(data, "updated")
        if updated is not None and f.wall.timestamp() - updated > f.heating_stale_after:
            note = f" · {age_text(f.wall.timestamp() - updated)} old"
            colour = self.t.warning
        half = (self.width - 128 - 32) // 2
        left = pygame.Rect(64, top, half, self.content_bottom - top)
        right = pygame.Rect(96 + half, top, half, self.content_bottom - top)

        box = self.card(left, "Hot water" + note, colour)
        self.measure(box.x, box.y + 40, fmt(reading(data, "hotwater_c")), "°C",
                     f"target {fmt(reading(data, 'hotwater_target_c'), 0)} °C")
        self.pump(box.x, box.y + 150, "Storage pump", reading(data, "storage_pump"))

        box = self.card(right, "Heating" + note, colour)
        self.measure(box.x, box.y + 40, fmt(reading(data, "flow_target_c")), "°C",
                     "flow target")
        mode = reading(data, "mode")
        self.text("host", "–" if mode is None else
                  HEATING_MODE_NAMES.get(int(mode), "Unknown mode"),
                  self.t.text, (box.x, box.y + 150), max_width=box.w)
        self.pump(box.x, box.y + 206, "Heating pump", reading(data, "heating_pump"))

        # The Tado rooms, as a one-line summary; a tap on the page opens them.
        rooms = state.rooms
        if rooms:
            warm = sum((reading(r, "power_pct") or 0) > 0 for r in rooms)
            hint = self.text("label", f"{len(rooms)} rooms · {warm} heating",
                             self.t.muted, box.bottomleft, "bottomleft")
            windows = sum(bool(reading(r, "window_open")) for r in rooms)
            if windows:
                hint = self.text("label", f"· {windows} window{'s' if windows > 1 else ''} open",
                                 self.t.warning, (hint.right + 10, hint.bottom), "bottomleft")
            self.text("label", "›", self.t.muted, (hint.right + 10, hint.bottom), "bottomleft")
            self.hit(left, ("open", "rooms"))
            self.hit(right, ("open", "rooms"))

    def pump(self, x: int, y: int, name: str, value: float | None) -> None:
        """Dot and state of a pump, green while it runs."""
        on = value is not None and value > 0
        state = "–" if value is None else "on" if on else "off"
        self.dot(self.t.ok if on else self.t.muted, (x + 10, y + self.text_mid("host")))
        self.text("host", f"{name} {state}", self.t.text, (x + 34, y))

    ROOM_H = 64
    DOWNSTAIRS = " (unten)"          # how the Tado zones downstairs are named

    def rooms(self, state: State, f: Frame, top: int) -> None:
        """Every Tado zone in two columns, upstairs and downstairs, one line
        each; opened by a tap on the heating page."""
        rooms = state.rooms
        if not rooms:
            self.text("event", "No room data", self.t.muted,
                      (self.width // 2, (top + self.content_bottom) // 2), "center")
            return
        down = [r for r in rooms if str(r.get("name", "")).endswith(self.DOWNSTAIRS)]
        up = [r for r in rooms if r not in down]
        gap = 32
        width = (self.width - 128 - gap) // 2
        for c, (title, members) in enumerate((("Upstairs", up), ("Downstairs", down))):
            col = pygame.Rect(64 + c * (width + gap), top, width, self.content_bottom - top)
            head = self.text("agenda_day", title, self.t.muted, (col.x, top + 8))
            pygame.draw.line(self.s, self.t.hairline, (head.right + 14, head.centery),
                             (col.right, head.centery))
            fits = (col.h - self.AGENDA_DAY_H) // self.ROOM_H
            shown = members if len(members) <= fits else members[:fits - 1]
            y = top + self.AGENDA_DAY_H
            for room in shown:
                self.room(col, y + self.ROOM_H // 2, room)
                y += self.ROOM_H
            if len(shown) < len(members):
                self.text("label", f"+{len(members) - len(shown)} more", self.t.muted,
                          (col.x, y + 18))

    def room(self, col: pygame.Rect, mid: int, room: dict) -> None:
        """Name, measured / target, the valve as a bar, humidity, and the
        wind icon while Tado sees an open window. A zone without a target or
        not powered is off."""
        target = reading(room, "target_c")
        off = target is None or reading(room, "powered") == 0
        colour = self.t.muted if off else self.t.text
        name = str(room.get("name", "?")).removesuffix(self.DOWNSTAIRS)
        self.text("event", name, colour, (col.x, mid), "midleft", max_width=180)
        self.text("room_temp", f"{fmt(reading(room, 'temperature_c'))}°", colour,
                  (col.x + 285, mid), "midright")
        self.text("label", "/ off" if off else f"/ {target:g}°", self.t.muted,
                  (col.x + 293, mid), "midleft")
        bar = pygame.Rect(col.x + 380, mid - 5, 56, 10)
        pygame.draw.rect(self.s, self.t.hairline, bar, border_radius=5)
        power = min(reading(room, "power_pct") or 0.0, 100.0)
        if power > 0:
            fill = pygame.Rect(bar.x, bar.y, max(bar.h, round(bar.w * power / 100)), bar.h)
            pygame.draw.rect(self.s, self.t.heat, fill, border_radius=5)
        self.text("label", f"{fmt(reading(room, 'humidity_pct'), 0)} %", self.t.muted,
                  (col.x + 516, mid), "midright")
        if reading(room, "window_open"):
            image = self.icon("wind", 30, self.t.warning)
            self.s.blit(image, image.get_rect(center=(col.right - 16, mid)))

    PRINT_RING = 232             # the printer page's progress ring
    PRINT_OFF_TARGET = 5         # °C from the target: amber, as on the rack panel

    def print_colour(self, job: str):
        """Running in the accent, waiting for a hand amber, a fault red, a
        finished print green, a stopped one grey."""
        return {"PRINTING": self.t.accent, "PAUSED": self.t.warning,
                "ATTENTION": self.t.critical, "ERROR": self.t.critical,
                "FINISHED": self.t.ok}.get(job, self.t.muted)

    def printer(self, state: State, f: Frame, top: int) -> None:
        """Pygmalion's job, read-only: progress, times and temperatures. A
        page only while printing, see State.pages; no taps, control stays
        with Galatea."""
        data = state.printer
        job = data.get("state", "")
        note, title_colour = "", None
        if f.stale:
            note, title_colour = f" · {age_text(f.state_age)} old", self.t.warning
        half = (self.width - 128 - 32) // 2
        colour = self.print_colour(job)

        box = self.card(pygame.Rect(64, top, half, self.content_bottom - top),
                        str(data.get("name") or "Printer").title() + note, title_colour)
        progress = reading(data, "progress_pct")
        share = 1.0 if job == "FINISHED" else (progress or 0.0) / 100
        y = box.y + (box.h - self.PRINT_RING - 110) // 2
        ring = self.s.blit(self.ring(self.PRINT_RING, share, colour, 14),
                           (box.centerx - self.PRINT_RING // 2, y))
        if progress is not None:
            self.text("value", f"{progress:.0f} %", self.t.text, ring.center, "center")
        elif job == "FINISHED":
            image = self.icon("check", 88, colour)
            self.s.blit(image, image.get_rect(center=ring.center))
        self.text("host", PRINT_STATES.get(job, job.title()),
                  self.t.text if job == "PRINTING" else colour,
                  (ring.centerx, ring.bottom + 20), "midtop")
        # Height always; speed and flow only when changed on the printer.
        z = reading(data, "z_mm")
        extras = [] if z is None or job in ("FINISHED", "STOPPED") else [f"Z {z:.1f} mm"]
        for name, key in (("Speed", "speed_pct"), ("Flow", "flow_pct")):
            value = reading(data, key)
            if value is not None and round(value) != 100:
                extras.append(f"{name} {value:.0f} %")
        if extras:
            self.text("label", " · ".join(extras), self.t.muted,
                      (ring.centerx, ring.bottom + 72), "midtop", max_width=box.w)

        gap = 16
        height = (self.content_bottom - top - gap) // 2
        end = print_end(data, f.wall, f.state_age)
        when = "–" if end is None else clock_text(end, f.wall)
        if job in ("FINISHED", "STOPPED"):
            rows = [(PRINT_STATES[job], when, self.t.text),
                    ("Print time", print_duration(reading(data, "printing_s")), self.t.text)]
        else:
            remaining = print_remaining(data, f.state_age)
            rows = [("Remaining", print_duration(remaining), self.t.text),
                    ("Done at", when, self.t.text),
                    ("Elapsed", print_duration(reading(data, "printing_s")), self.t.text)]
        self.value_rows(self.card(pygame.Rect(96 + half, top, half, height),
                                  "Time" + note, title_colour), rows)

        rows = [(name, *self.print_temp(reading(data, key), reading(data, f"{key[:-2]}_target_c")))
                for name, key in (("Nozzle", "nozzle_c"), ("Bed", "bed_c"))]
        chamber = reading(data, "chamber_c")
        if chamber is not None:
            humidity = fmt(reading(data, "chamber_humidity_pct"), 0)
            rows.append(("Chamber", f"{chamber:.0f} °C · {humidity} %", self.t.text))
        self.value_rows(self.card(pygame.Rect(96 + half, top + height + gap, half, height),
                                  "Temperatures" + note, title_colour), rows)

    def print_temp(self, actual: float | None, target: float | None) -> tuple[str, Any]:
        """"230 / 230 °C", amber off target; a target of 0 is none (idle or
        cooling), not zero degrees."""
        if actual is None:
            return "–", self.t.muted
        if not target:
            return f"{actual:.0f} °C", self.t.text
        off = abs(actual - target) > self.PRINT_OFF_TARGET
        return f"{actual:.0f} / {target:.0f} °C", self.t.warning if off else self.t.text

    def value_rows(self, box: pygame.Rect, rows: list[tuple[str, str, Any]]) -> None:
        """Label left, value right, one row per third of the box."""
        pitch = box.h // 3
        for i, (label, value, colour) in enumerate(rows[:3]):
            mid = box.y + i * pitch + pitch // 2
            self.text("label", label, self.t.muted, (box.x, mid), "midleft")
            self.text("host", value, colour, (box.right, mid), "midright")

    def print_mark(self, state: State, f: Frame, pos: tuple[int, int],
                   font: str = "label", colour=None, anchor: str = "midleft",
                   ring_colour=None) -> pygame.Rect:
        """The print status as a small ring and one line (print_status), for
        the footer and the night peek. colour: the text's (muted); the ring
        takes the state's unless ring_colour."""
        data = state.printer
        job = data.get("state", "")
        share = 1.0 if job == "FINISHED" else (reading(data, "progress_pct") or 0.0) / 100
        size, gap = 30, 12
        text = print_status(data, f.wall, f.state_age)
        width = size + gap + self.t.fonts[font].size(text)[0]
        x = pos[0] - (width // 2 if anchor == "center" else 0)
        mid = pos[1]
        ring = self.s.blit(self.ring(size, share, ring_colour or self.print_colour(job), 4),
                           (x, mid - size // 2))
        line = self.text(font, text, colour or self.t.muted,
                         (ring.right + gap, mid - self.text_mid(font)))
        return ring.union(line)

    # Contribution grid: 53 columns of 15 px fit beside the figures, seven
    # rows under the month labels in a card of GITEA_GRID_H.
    CELL, CELL_GAP = 12, 3
    GITEA_GRID_H = 204
    GITEA_ROW = 44
    PROGRESS_MAX = 3
    DUE_SOON = 7                 # due within this many days: in amber

    def gitea(self, state: State, f: Frame, top: int) -> None:
        """Contributions, board counters, what is in progress and what is
        due, from Gitea (sources.fetch_gitea). A page only with Gitea data,
        see State.pages. A tap on a board row opens that column's list
        (column), one on an issue the issue (issue)."""
        data = state.gitea
        note, colour = self.gitea_age(data, f)
        grid = pygame.Rect(64, top, self.width - 128, self.GITEA_GRID_H)
        self.contributions(data.get("contributions") or {},
                           self.card(grid, "Contributions" + note, colour))
        y = grid.bottom + 16
        left = pygame.Rect(64, y, 400, self.content_bottom - y)
        right = pygame.Rect(left.right + 32, y, self.width - 64 - left.right - 32, left.h)
        self.board(data, f, self.card(left, "Board" + note, colour))
        self.progress(data, f, self.card(right, f.progress_column + note, colour))

    def gitea_age(self, data: dict, f: Frame) -> tuple[str, tuple | None]:
        """" · 2 h old" and the warning colour past gitea.stale_after, for
        a title; else "" and None."""
        updated = reading(data, "updated")
        if updated is not None and f.wall.timestamp() - updated > f.gitea_stale_after:
            return f" · {age_text(f.wall.timestamp() - updated)} old", self.t.warning
        return "", None

    def contributions(self, data: dict, box: pygame.Rect) -> None:
        """A column per week from Monday, the newest on the right, month
        labels above; beside it the last 7 days and the year as figures."""
        days = data.get("days") or []
        try:
            start = datetime.fromisoformat(data["start"])
        except (KeyError, TypeError, ValueError):
            self.text("event", "No data", self.t.muted, box.topleft)
            return
        step = self.CELL + self.CELL_GAP
        month = start.month
        for week in range(1, math.ceil(len(days) / 7)):
            monday = start + timedelta(days=7 * week)
            if monday.month != month:
                self.tick(f"{monday:%b}", (box.x + week * step, box.y - 4), "topleft")
                month = monday.month
        grid = self.contribution_grid(days)
        self.s.blit(grid, (box.x, box.bottom - grid.get_height()))
        x = box.x + grid.get_width() + 40
        self.measure(x, box.y + 18, str(sum(days[-7:])), "in 7 days")
        self.text("label", f"{sum(days)} in a year", self.t.muted, (x, box.y + 78))

    def contribution_grid(self, days: list) -> pygame.Surface:
        """The cells, drawn once per document and palette. Four shades of
        the accent split the active days into quarters, so one busy day
        does not leave the rest of the year in the faintest shade."""
        cached = self._grid
        if cached and cached[0] is days and cached[1] == self.t.name:
            return cached[2]
        step = self.CELL + self.CELL_GAP
        weeks = max(1, math.ceil(len(days) / 7))
        grid = pygame.Surface((weeks * step - self.CELL_GAP, 7 * step - self.CELL_GAP),
                              pygame.SRCALPHA)
        active = sorted(count for count in days if count > 0)
        cuts = [active[int(len(active) * q)] for q in (0.25, 0.5, 0.75)] if active else []
        shades = [self.t.hairline] + [
            tuple(round(s + (a - s) * k) for s, a in zip(self.t.surface, self.t.accent))
            for k in (0.3, 0.55, 0.8, 1.0)]
        for i, count in enumerate(days):
            level = 0 if count <= 0 else 1 + sum(count > cut for cut in cuts)
            week, weekday = divmod(i, 7)
            pygame.draw.rect(grid, shades[level],
                             (week * step, weekday * step, self.CELL, self.CELL),
                             border_radius=3)
        self._grid = (days, self.t.name, grid)
        return grid

    def board(self, data: dict, f: Frame, box: pygame.Rect) -> None:
        """Open issues per column, in board order; the done column counts
        the board's closed issues instead: a closed issue stays in the
        column it was in until it is moved. A tap on a row lists the
        column's open issues (column); not on the done column, whose count
        is not its list."""
        columns = data.get("columns") or []
        if not columns:
            self.text("event", "No board data", self.t.muted, box.topleft)
            return
        closed = sum(int(column.get("closed") or 0) for column in columns)
        for i, column in enumerate(columns[:max(1, box.h // self.GITEA_ROW)]):
            mid = box.y + i * self.GITEA_ROW + 18
            title = str(column.get("title", "?"))
            done = title == f.done_column
            colour = self.t.muted if done else self.t.text
            self.text("event", title, colour, (box.x, mid), "midleft", max_width=box.w - 90)
            self.text("room_temp", str(closed if done else int(column.get("open") or 0)),
                      colour, (box.right, mid), "midright")
            if not done:
                self.hit(pygame.Rect(box.x, mid - self.GITEA_ROW // 2, box.w, self.GITEA_ROW),
                         ("column", title), grow=False)

    def progress(self, data: dict, f: Frame, box: pygame.Rect) -> None:
        """The first issues of the progress column, then the open issues due
        within due_days or overdue: the one reminder of a due date (no push,
        nothing on STANDBY). Due issues keep at least two lines."""
        column = next((c for c in data.get("columns") or []
                       if c.get("title") == f.progress_column), {})
        issues = column.get("issues") or []
        today = f.wall.date()
        due = []
        for item in data.get("due") or []:
            try:
                day = datetime.fromisoformat(item["due"]).date()
            except (KeyError, TypeError, ValueError):
                continue
            if (day - today).days <= f.due_days:
                due.append((day, item))
        row = self.GITEA_ROW
        # The last line needs its text (36 px), not a whole row; one row
        # goes to the "Due" header.
        rows = (box.h + row - 36) // row - (1 if due else 0)
        shown = max(1, min(len(issues), self.PROGRESS_MAX))
        due_rows = min(len(due), max(2, rows - shown)) if due else 0
        y = box.y
        if not issues:
            self.text("event", "Nothing in progress", self.t.muted, (box.x, y + 18), "midleft")
        for issue in issues[:min(shown, rows - due_rows)]:
            self.issue_line(box, y, issue)
            y += row
        if not issues:
            y += row
        if not due:
            return
        head = self.text("agenda_day", "Due", self.t.muted, (box.x, y + 4))
        pygame.draw.line(self.s, self.t.hairline, (head.right + 14, head.centery),
                         (box.right, head.centery))
        y += row
        more = len(due) - due_rows + 1 if len(due) > due_rows else 0
        when_w = self.t.fonts["label"].size("Wed 30 Sep")[0] + 20
        for day, item in due[:due_rows - (1 if more else 0)]:
            when, colour = self.due_style(day, today)
            self.text("label", when, colour, (box.x, y + 18), "midleft")
            self.issue_line(box, y, item, indent=when_w)
            y += row
        if more:
            self.text("label", f"+{more} more", self.t.muted, (box.x, y + 18), "midleft")

    def due_style(self, day, today) -> tuple[str, tuple]:
        """A due date as "Overdue", "Today" or "Wed 30 Sep", in red when
        overdue, amber within DUE_SOON days, else muted."""
        days = (day - today).days
        colour = (self.t.critical if days < 0 else
                  self.t.warning if days <= self.DUE_SOON else self.t.muted)
        when = ("Overdue" if days < 0 else "Today" if days == 0
                else f"{day:%a} {day.day} {day:%b}")
        return when, colour

    def issue_line(self, box: pygame.Rect, y: int, issue: dict, indent: int = 0) -> None:
        """"#93  Title", the title cut to the card; a tap opens the issue."""
        self.hit(pygame.Rect(box.x, y, box.w, self.GITEA_ROW),
                 ("issue", issue.get("number"), False), grow=False)
        x = box.x + indent
        self.text("label", f"#{issue.get('number', '?')}", self.t.muted, (x, y + 18), "midleft")
        x += self.t.fonts["label"].size("#000")[0] + 16
        self.text("event", str(issue.get("title", "?")), self.t.text, (x, y + 18), "midleft",
                  max_width=box.right - x)

    # The Priority/* labels by rank; an issue without one ranks after Low.
    PRIORITIES = ("Critical", "High", "Medium", "Low")
    # Label scopes that say where an issue applies.
    PLACES = ("Host/", "Workstation/", "Device/")
    COLUMN_ROW = 56              # a column list's row pitch, a tap target with room
    TASKS_W = 520                # the issue overlay's task column

    def priority(self, labels: list) -> tuple[int, str | None]:
        """Rank (0 Critical … 4 none) and name of an issue's Priority/* label."""
        for label in labels:
            name = str(label).removeprefix("Priority/")
            if name != label and name in self.PRIORITIES:
                return self.PRIORITIES.index(name), name
        return len(self.PRIORITIES), None

    def priority_colour(self, rank: int) -> tuple:
        t = self.t
        return (t.critical, t.warning, t.text, t.muted, t.hairline)[rank]

    def places(self, labels: list) -> str:
        """"Mnemosyne · Daidalos" from Host/*, Workstation/* and Device/*."""
        return " · ".join(str(label).split("/", 1)[1] for label in labels
                          if str(label).startswith(self.PLACES))

    def column(self, state: State, f: Frame, top: int) -> None:
        """Every open issue of one board column (detail_column), by priority,
        then in board order: the priority as a dot, the number, the title
        and where it applies; opened by a tap on the column's row in the
        Board card. A list longer than the page scrolls like the
        notification centre's (f.feed_scroll, App.drag_feed); a tap on a row
        opens the issue (issue), whose close icon comes back here."""
        t = self.t
        name = self.detail_column or "?"
        column = next((c for c in state.gitea.get("columns") or []
                       if c.get("title") == name), {})
        issues = sorted(column.get("issues") or [],
                        key=lambda issue: self.priority(issue.get("labels") or [])[0])
        note, colour = self.gitea_age(state.gitea, f)
        left, right = 64, self.width - 64
        head = self.text("agenda_day", f"{name} · {len(issues)} open{note}",
                         colour or t.muted, (left, top + 8))
        pygame.draw.line(self.s, t.hairline, (head.right + 14, head.centery),
                         (right, head.centery))
        view = pygame.Rect(0, top + self.AGENDA_DAY_H, self.width,
                           self.content_bottom - top - self.AGENDA_DAY_H)
        total = len(issues) * self.COLUMN_ROW
        self.feed_max_scroll = max(0, total - view.height)
        if not issues:
            self.text("event", "No open issues", t.muted, view.center, "center")
            return
        offset = round(f.feed_scroll)
        title_x = left + 48 + t.fonts["label"].size("#000")[0] + 16
        clip = self.s.get_clip()
        self.s.set_clip(view)             # rows scroll out under the heading
        for i, issue in enumerate(issues):
            y = view.top + i * self.COLUMN_ROW - offset
            if y >= view.bottom:
                break
            if y + self.COLUMN_ROW <= view.top:
                continue
            mid = y + self.COLUMN_ROW // 2
            labels = issue.get("labels") or []
            self.dot(self.priority_colour(self.priority(labels)[0]), (left + 16, mid))
            self.text("label", f"#{issue.get('number', '?')}", t.muted,
                      (left + 48, mid), "midleft")
            limit = right
            places = self.places(labels)
            if places:
                limit = self.text("label", places, t.muted, (right, mid), "midright",
                                  max_width=280).left - 24
            self.text("event", str(issue.get("title", "?")), t.text, (title_x, mid),
                      "midleft", max_width=limit - title_x)
            row = pygame.Rect(left, y, right - left, self.COLUMN_ROW).clip(view)
            if row.height >= self.COLUMN_ROW // 2:   # not a sliver under the heading
                self.hit(row, ("issue", issue.get("number"), True), grow=False)
        self.s.set_clip(clip)
        self.scroll_bar(view, total, f.feed_scroll)

    def issue(self, state: State, f: Frame, top: int) -> None:
        """One open issue (detail_issue) as the last refresh saw it: title,
        priority, kind, where it applies, milestone and due date, its ages
        and comments, the body's paragraphs as plain text and, with
        checkboxes, the tasks done and the ones still open; opened by a tap
        on it on the Gitea page or in a column list. Read only."""
        t = self.t
        left, right = 64, self.width - 64
        found = state.gitea_issue(self.detail_issue)
        note, colour = self.gitea_age(state.gitea, f)
        if found is None:
            self.text("event", f"#{self.detail_issue} is no longer open on the board",
                      t.muted, (self.width // 2, (top + self.content_bottom) // 2), "center")
            return
        issue, column = found
        self.text("label", f"#{issue.get('number', '?')} · {column}{note}", colour or t.muted,
                  (left, self.header_y(top)), "midleft")
        y = top + 4
        face = t.fonts["heading"]
        lines = self.wrap("heading", str(issue.get("title", "?")), right - left)
        for i, line in enumerate(lines[:2]):
            cut = i == 1 and len(lines) > 2
            self.text("heading", line + ("…" if cut else ""), t.text, (left, y),
                      max_width=right - left)
            y += face.get_linesize()
        y += 10
        # One line of what the labels, milestone and due date say, in that
        # order, the last part cut to the width.
        labels = issue.get("labels") or []
        rank, priority = self.priority(labels)
        parts: list[tuple[str, tuple]] = []
        if priority:
            parts.append((priority, t.text))
        parts += [(str(label).split("/", 1)[1], t.muted) for label in labels
                  if str(label).startswith(("Kind/", "Status/"))]
        if self.places(labels):
            parts.append((self.places(labels), t.muted))
        if issue.get("milestone"):
            parts.append((f"Milestone {issue['milestone']}", t.muted))
        try:
            day = datetime.fromisoformat(issue["due"]).date()
        except (KeyError, TypeError, ValueError):
            day = None
        if day is not None:
            when, due_colour = self.due_style(day, f.wall.date())
            text = (f"Overdue since {day:%a} {day.day} {day:%b}" if when == "Overdue"
                    else "Due today" if when == "Today" else f"Due {when}")
            parts.append((text, due_colour))
        mid = y + self.text_mid("label")
        x = left
        if priority:
            self.dot(self.priority_colour(rank), (x + 9, mid))
            x += 30
        for i, (text, part_colour) in enumerate(parts):
            if i:
                x = self.text("label", "  ·  ", t.muted, (x, y)).right
            if x >= right - 40:
                break
            x = self.text("label", text, part_colour, (x, y), max_width=right - x).right
        y += t.fonts["label"].get_linesize() + 4
        ages = []
        for key, word in (("created_at", "Opened"), ("updated_at", "updated")):
            try:
                at = datetime.fromisoformat(str(issue.get(key))).timestamp()
            except ValueError:
                continue
            ages.append(f"{word} {since_text(max(0.0, f.wall.timestamp() - at))} ago")
        comments = int(issue.get("comments") or 0)
        ages.append("no comments" if not comments else
                    "1 comment" if comments == 1 else f"{comments} comments")
        self.text("label", " · ".join(ages), t.muted, (left, y))
        y += t.fonts["label"].get_linesize() + 16
        pygame.draw.line(self.s, t.hairline, (left, y), (right, y))
        body = pygame.Rect(left, y + 20, right - left, self.content_bottom - y - 20)
        done, total = (list(issue.get("tasks") or []) + [0, 0])[:2]
        if total:
            tasks = pygame.Rect(right - self.TASKS_W, body.y, self.TASKS_W, body.h)
            body.width -= self.TASKS_W + 40
            self.tasks(tasks, done, total, issue.get("open_tasks") or [])
        paragraphs = [str(p) for p in issue.get("text") or [] if p]
        if paragraphs:
            self.paragraphs("event", paragraphs, body)
        else:
            self.text("event", "No description", t.muted, body.topleft)

    def tasks(self, box: pygame.Rect, done: int, total: int, open_tasks: list) -> None:
        """"Tasks · 3/7" over a bar of the share done, then the open ones,
        up to two lines each, the rest as "+N more"."""
        t = self.t
        head = self.text("agenda_day", f"Tasks · {done}/{total}", t.muted, box.topleft)
        bar = pygame.Rect(box.x, head.bottom + 10, box.w, 6)
        pygame.draw.rect(self.s, t.hairline, bar, border_radius=3)
        if done:
            pygame.draw.rect(self.s, t.accent, (bar.x, bar.y, max(bar.h, bar.w * done // total),
                                                bar.h), border_radius=3)
        y, step = bar.bottom + 18, self.AGENDA_EVENT_H
        if not open_tasks:
            self.text("agenda", "All done", t.muted, (box.x, y))
            return
        width = box.w - 28
        for k, task in enumerate(open_tasks):
            lines = self.wrap("agenda", str(task), width)
            # Room for this task, and for "+N more" while more follow.
            more = step if k < len(open_tasks) - 1 else 0
            if y + min(len(lines), 2) * step + more > box.bottom:
                self.text("label", f"+{len(open_tasks) - k} more", t.muted, (box.x, y))
                return
            self.dot(t.muted, (box.x + 8, y + self.text_mid("agenda")), 7, ring=True)
            for i, line in enumerate(lines[:2]):
                cut = i == 1 and len(lines) > 2
                self.text("agenda", line + ("…" if cut else ""), t.text, (box.x + 28, y),
                          max_width=width)
                y += step
            y += 8

    def wrap(self, font: str, text: str, width: int) -> list[str]:
        """The words of text in lines of at most width px; a word longer
        than a line stays whole (text() cuts it)."""
        face = self.t.fonts[font]
        lines, line = [], ""
        for word in text.split():
            trial = f"{line} {word}" if line else word
            if line and face.size(trial)[0] > width:
                lines.append(line)
                line = word
            else:
                line = trial
        if line:
            lines.append(line)
        return lines

    def paragraphs(self, font: str, paragraphs: list[str], box: pygame.Rect) -> None:
        """Paragraphs wrapped to box, half a line apart; where they run out
        of room the last line shown ends in "…"."""
        step = self.t.fonts[font].get_linesize()
        y = box.y
        for k, paragraph in enumerate(paragraphs):
            lines = self.wrap(font, paragraph, box.w)
            for i, line in enumerate(lines):
                last = i == len(lines) - 1
                more = not last or k < len(paragraphs) - 1
                below = y + step + (step // 2 if last else 0)    # where the next line goes
                if more and below + step > box.bottom:
                    self.text(font, line + "…", self.t.text, (box.x, y), max_width=box.w)
                    return
                self.text(font, line, self.t.text, (box.x, y), max_width=box.w)
                y = below

    def scroll_bar(self, view: pygame.Rect, total: int, scroll: float) -> None:
        """Where a scrolled list is (feed_max_scroll, as just drawn): a thin
        bar right of its rows, held at the ends while the list stretches
        past them."""
        if not self.feed_max_scroll:
            return
        track = view.inflate(0, -16)
        length = max(40, track.height * view.height // total)
        share = min(1.0, max(0.0, scroll / self.feed_max_scroll))
        bar = pygame.Rect(self.width - 64 + 24,
                          track.top + round((track.height - length) * share), 4, length)
        pygame.draw.rect(self.s, self.t.hairline, bar, border_radius=2)

    TREND_SPAN = 24 * 3600
    # Line width; the usual 2 px is ~0.24 mm on the panel, too thin from the desk.
    TREND_LINE = 3
    TREND_HEAD = 46              # a plot's header line above it

    def trends(self, state: State, f: Frame, top: int) -> None:
        """The last 24 h of CO2, temperature and humidity on one time axis;
        opened by a tap on a climate card. CO2 is coloured
        by the card's thresholds; indoor and outdoor share one axis per
        measure. The night shows as a band across all three."""
        history = state.climate_history
        t = self.t
        t0, t1 = self.trend_window(f)
        co2 = self.trend_points(history, t0, t1, "indoor", "co2_ppm")
        temps = (self.trend_points(history, t0, t1, "indoor", "temperature_c"),
                 self.trend_points(history, t0, t1, "outdoor", "temperature_c"))
        hums = (self.trend_points(history, t0, t1, "indoor", "humidity_pct"),
                self.trend_points(history, t0, t1, "outdoor", "humidity_pct"))
        if not any(v is not None for _, v in co2 + temps[0] + temps[1]):
            self.text("event", "No climate history", t.muted,
                      (self.width // 2, (top + self.content_bottom) // 2), "center")
            return

        charts = [
            TrendChart("CO₂ · ppm · last 24 h", [(co2, lambda v: self.co2_colour(v, f))],
                       1000, 4, "{:g}", "{:.0f}", share=0.47, floor=0, min_top=2000,
                       peak="max {:.0f}"),
            TrendChart("Temperature", [(temps[1], t.outdoor), (temps[0], t.indoor)], 5, 3,
                       "{:g}°", "{:.1f}°", share=0.31),
            TrendChart("Humidity", [(hums[1], t.outdoor), (hums[0], t.indoor)], 10, 2,
                       "{:g}%", "{:.0f} %"),
        ]
        axes = self.trend_axes(f, top, t0, t1, charts)
        # CO2 thresholds as dashed lines in their status colours, under the line.
        if axes.scales[0]:
            rect = axes.rects[0]
            for limit, colour in ((f.co2_warning, t.warning), (f.co2_critical, t.critical)):
                gy = axes.y_of(0, limit)
                for dx in range(rect.left, rect.right, 14):
                    pygame.draw.line(self.s, colour, (dx, gy), (min(dx + 6, rect.right), gy))
        self.trend_lines(axes, charts, "climate", history, (f.co2_warning, f.co2_critical))
        self.trend_legend(axes.rects[1], (("Outdoor", t.outdoor), ("Indoor", t.indoor)))

    def trend_legend(self, rect: pygame.Rect, items: tuple) -> None:
        """(label, colour) right-aligned in the header of the plot at rect,
        each with a stroke of its line, the first rightmost."""
        x = self.width - 64
        for label, colour in items:
            r = self.text("label", label, self.t.muted, (x, rect.top - self.TREND_HEAD),
                          "topright")
            pygame.draw.line(self.s, colour, (r.left - 34, r.centery + 2),
                             (r.left - 10, r.centery + 2), self.TREND_LINE)
            x = r.left - 56

    def system(self, state: State, f: Frame, top: int) -> None:
        """The last 24 h of this host's CPU, RAM and SoC temperature
        (Prometheus, source.system_host) on one time axis, with the night
        band; opened by a tap on the figures on the options page, its close
        icon goes back there. CPU and RAM start at 0, so a slow climb (a
        leak) is not blown up to the full height."""
        self.system_trends(state.system_history, f, top, "system", "CPU · % · last 24 h",
                         "SoC temperature", "No system history")

    def host(self, state: State, f: Frame, top: int) -> None:
        """The last 24 h of one host's CPU, RAM and hottest temperature
        sensor (sources.HOST_HISTORY_QUERIES), as the system trends; opened
        by a tap on its row on the homelab page, fetched then."""
        name = self.detail_host or "?"
        history = state.host_history
        if history.get("host") != name:
            self.text("event", f"Loading {name} …", self.t.muted,
                      (self.width // 2, (top + self.content_bottom) // 2), "center")
            return
        self.system_trends(history, f, top, "host", f"{name} · CPU · % · last 24 h",
                         "Temperature · hottest sensor", f"No history for {name}")

    def network(self, state: State, f: Frame, top: int) -> None:
        """The host overlay's network view (VIEWS), fetched with its system
        view (sources.HOST_NETWORK_QUERIES)."""
        name = self.detail_host or "?"
        history = state.host_history
        if history.get("host") != name:
            self.text("event", f"Loading {name} …", self.t.muted,
                      (self.width // 2, (top + self.content_bottom) // 2), "center")
            return
        self.network_trends(history, f, top, "network",
                            f"{name} · Gateway RTT · ms · last 24 h",
                            f"No network history for {name}")

    def system_network(self, state: State, f: Frame, top: int) -> None:
        """This host's own network view of the system trends (VIEWS),
        fetched with them (sources.SYSTEM_NETWORK_QUERIES): Eos is no row
        of the homelab page. Its close icon goes back to the options page
        too."""
        self.network_trends(state.system_history, f, top, "system_network",
                            "Gateway RTT · ms · last 24 h", "No network history")

    def network_trends(self, history: dict, f: Frame, top: int, name: str,
                       rtt_title: str, empty: str) -> None:
        """network-health's gateway RTT, loss toward the gateway and the
        internet and, on a WLAN host, the signal of a system or host
        history on one time axis (network, system_network); name keys the
        line cache. RTT and loss start at 0, so a slow link is not blown up
        to the full height. The two loss lines take the validated pair of
        trend line colours."""
        t = self.t
        t0, t1 = self.trend_window(f)
        rtt, gateway, internet, signal = (
            self.trend_points(history, t0, t1, key)
            for key in ("rtt_ms", "loss_gateway_pct", "loss_internet_pct", "signal_dbm"))
        if not any(v is not None for _, v in rtt + gateway + internet):
            self.text("event", empty, t.muted,
                      (self.width // 2, (top + self.content_bottom) // 2), "center")
            return
        wlan = any(v is not None for _, v in signal)
        share = 1 / 3 if wlan else 1 / 2
        charts = [
            TrendChart(rtt_title, [(rtt, t.accent)], 5, 3,
                       "{:g}", "{:.1f} ms", share=share, floor=0, peak="max {:.1f} ms"),
            TrendChart("Packet loss · %", [(gateway, t.indoor), (internet, t.outdoor)],
                       10, 3, "{:g}%", "{:.0f} %", share=share, floor=0),
        ]
        if wlan:
            charts.append(TrendChart("WLAN signal · dBm", [(signal, t.accent)], 5, 3,
                                     "{:g}", "{:.0f} dBm"))
        axes = self.trend_axes(f, top, t0, t1, charts)
        self.trend_lines(axes, charts, name, history)
        self.trend_legend(axes.rects[1], (("Internet", t.outdoor), ("Gateway", t.indoor)))

    def views(self, top: int, pair: tuple[str, str], view: str) -> None:
        """The switch between an overlay's views (VIEWS), left of the close
        icon in the strip above the content; stays put while the views
        slide (App.draw_screen). 48 px high to fit the strip, its tap
        targets grown to HIT."""
        close_x = self.width - 64 - 20
        self.segmented(close_x - self.HIT // 2 - 24, self.header_y(top), pair[0], pair,
                       view, height=48, labels=("System", "Network"), action="view")

    def system_trends(self, history: dict, f: Frame, top: int, name: str,
                    cpu_title: str, temp_title: str, empty: str) -> None:
        """CPU, RAM and temperature of a system history on one time axis
        (system, host); name keys the line cache."""
        t = self.t
        t0, t1 = self.trend_window(f)
        cpu, ram, temp = (self.trend_points(history, t0, t1, key)
                          for key in ("cpu_pct", "ram_pct", "temp_c"))
        if not any(v is not None for _, v in cpu + ram + temp):
            self.text("event", empty, t.muted,
                      (self.width // 2, (top + self.content_bottom) // 2), "center")
            return
        charts = [
            TrendChart(cpu_title, [(cpu, t.accent)], 10, 3, "{:g}%", "{:.0f} %",
                       share=1 / 3, floor=0, peak="max {:.0f} %"),
            TrendChart("RAM · %", [(ram, t.accent)], 10, 3, "{:g}%", "{:.0f} %",
                       share=1 / 3, floor=0),
            TrendChart(temp_title, [(temp, t.accent)], 5, 3, "{:g}°", "{:.0f}°",
                       peak="max {:.0f}°"),
        ]
        axes = self.trend_axes(f, top, t0, t1, charts)
        self.trend_lines(axes, charts, name, history)

    def trend_window(self, f: Frame) -> tuple[float, float]:
        """TREND_SPAN up to now, in whole minutes, so the lines are drawn
        once a minute (trend_lines)."""
        t1 = f.wall.replace(second=0, microsecond=0).timestamp()
        return t1 - self.TREND_SPAN, t1

    @staticmethod
    def trend_points(history: dict, t0: float, t1: float,
                     *path: str) -> list[tuple[float, float | None]]:
        """(time, value) of one line of a history document ({"start",
        "step", ...} with the values at path) between t0 and t1."""
        start, step = history.get("start"), history.get("step")
        if start is None or not step:
            return []
        values: Any = history
        for key in path:
            values = (values or {}).get(key)
        return [(start + i * step, v) for i, v in enumerate(values or [])
                if t0 <= start + i * step <= t1]

    def trend_axes(self, f: Frame, top: int, t0: float, t1: float,
                   charts: list[TrendChart]) -> TrendAxes:
        """The plots of a trends overlay stacked on one time axis: each
        chart's share of the height, the night band across all, an hour grid
        every 3 h labelled under the last plot, and each value axis with its
        grid. The lines follow in trend_lines, so a caller can draw under them."""
        t = self.t
        left, right = 64, self.width - 64
        x0, x1 = left + 70, right - 118      # tick labels left, current values right
        head, axis, gap = self.TREND_HEAD, 30, 8
        plots = (self.content_bottom - top - 8 - len(charts) * head - axis
                 - (len(charts) - 1) * gap)
        heights = [round(plots * chart.share) for chart in charts[:-1]]
        heights.append(plots - sum(heights))
        rects, y = [], top + 4
        for h in heights:
            rects.append(pygame.Rect(x0, y + head, x1 - x0, h))
            y += head + h + gap
        axes = TrendAxes(t0, t1, rects, [])

        # Night band, from the night times of the options page.
        night_start, night_end = f.night
        for d in range(-2, 1):
            day = f.wall.date() + timedelta(days=d)
            begin = datetime.combine(day, night_start)
            end = datetime.combine(day, night_end)
            if end <= begin:
                end += timedelta(days=1)
            a, b = max(begin.timestamp(), t0), min(end.timestamp(), t1)
            if a < b:
                for rect in rects:
                    pygame.draw.rect(self.s, t.surface,
                                     (axes.x_of(a), rect.top, axes.x_of(b) - axes.x_of(a),
                                      rect.h))
                self.tick("night", ((axes.x_of(a) + axes.x_of(b)) / 2, rects[0].top + 4),
                          "midtop")

        # Hour grid every 3 h, labelled under the last plot.
        hour = datetime.fromtimestamp(t0).replace(minute=0, second=0, microsecond=0)
        while hour.timestamp() <= t1:
            if hour.timestamp() >= t0 and hour.hour % 3 == 0:
                gx = axes.x_of(hour.timestamp())
                pygame.draw.line(self.s, t.hairline, (gx, rects[0].top),
                                 (gx, rects[-1].bottom))
                self.tick(f"{hour:%H:%M}", (gx, rects[-1].bottom + 6), "midtop")
            hour += timedelta(hours=1)

        for rect, chart in zip(rects, charts):
            values = [v for row, _ in chart.rows for _, v in row if v is not None]
            if not values:
                axes.scales.append(None)
                continue
            lo = (chart.floor if chart.floor is not None
                  else math.floor(min(values) / chart.unit) * chart.unit)
            hi = max(lo + chart.unit, math.ceil(max(values) / chart.unit) * chart.unit)
            if chart.min_top is not None:
                hi = max(hi, chart.min_top)
            axes.scales.append((lo, hi))
            for v in nice_ticks(lo, hi, chart.ticks):
                gy = rect.bottom - (v - lo) / (hi - lo) * rect.h
                pygame.draw.line(self.s, t.hairline, (rect.left, gy), (rect.right, gy))
                self.tick(chart.tick_fmt.format(v), (rect.left - 10, gy), "midright")
        return axes

    def trend_lines(self, axes: TrendAxes, charts: list[TrendChart], name: str,
                    history: dict, extra: tuple = ()) -> None:
        """The charts' lines, headers, current values at the line ends and
        peaks. The lines change only with the history or the minute: drawn
        at 2x and scaled down (~10x the cost of the rest), so cached per
        overlay (name); extra holds whatever else changes them."""
        t = self.t
        key = (axes.t1, axes.rects[0].top, t.name, *extra)
        cached = self._trends.get(name)
        if not (cached and cached[0] is history and cached[1] == key):
            layers = []
            for i, (rect, chart) in enumerate(zip(axes.rects, charts)):
                lines: list[tuple[list, tuple]] = []
                for row, colour in chart.rows if axes.scales[i] else ():
                    for (ta, va), (tb, vb) in itertools.pairwise(row):
                        if va is None or vb is None:
                            continue          # a gap
                        c = colour(max(va, vb)) if callable(colour) else colour
                        a = (axes.x_of(ta), axes.y_of(i, va))
                        b = (axes.x_of(tb), axes.y_of(i, vb))
                        if lines and lines[-1][1] == c and lines[-1][0][-1] == a:
                            lines[-1][0].append(b)
                        else:
                            lines.append(([a, b], c))
                layers.append(self.plot_lines(rect, lines))
            cached = self._trends[name] = (history, key, layers)
        for rect, layer in zip(axes.rects, cached[2]):
            self.s.blit(layer, rect)

        for i, (rect, chart) in enumerate(zip(axes.rects, charts)):
            self.text("label", chart.title, t.accent, (64, rect.top - self.TREND_HEAD))
            if not axes.scales[i]:
                self.text("label", "No data", t.muted, rect.center, "center")
                continue
            ends = []
            for row, colour in chart.rows:
                last = next(((at, v) for at, v in reversed(row) if v is not None), None)
                if last:
                    ends.append((axes.y_of(i, last[1]), chart.value_fmt.format(last[1]),
                                 colour(last[1]) if callable(colour) else colour))
            self.end_labels(rect.right, ends)
        for i, (rect, chart) in enumerate(zip(axes.rects, charts)):
            readings = [(v, at) for at, v in chart.rows[0][0] if v is not None]
            if chart.peak and readings:
                peak, at = max(readings)
                pygame.draw.circle(self.s, t.text,
                                   (round(axes.x_of(at)), round(axes.y_of(i, peak))), 5)
                self.text("label", f"{chart.peak.format(peak)} at "
                          f"{datetime.fromtimestamp(at):%H:%M}",
                          t.muted, (self.width - 64, rect.top - self.TREND_HEAD), "topright")

    def tick(self, value: str, pos, anchor: str) -> None:
        image = self.t.fonts["tick"].render(value, True, self.t.muted)
        self.s.blit(image, image.get_rect(**{anchor: pos}))

    def plot_lines(self, rect: pygame.Rect, lines: list) -> pygame.Surface:
        """Polylines [(points, colour)] drawn at 2x and scaled down: pygame
        draws thick lines without anti-aliasing. A dot per point rounds the
        joins."""
        layer = pygame.Surface((rect.w * 2, rect.h * 2), pygame.SRCALPHA)
        width = 2 * self.TREND_LINE
        for points, colour in lines:
            scaled = [(2 * (x - rect.x), 2 * (y - rect.y)) for x, y in points]
            pygame.draw.lines(layer, colour, False, scaled, width)
            for point in scaled:
                pygame.draw.circle(layer, colour, point, width / 2)
        return pygame.transform.smoothscale(layer, rect.size)

    def end_labels(self, x: int, items: list) -> None:
        """Current values right of the line ends, (y, text, colour), pushed
        apart to 28 px; the dot carries the line's colour."""
        items = sorted(items)
        for k in range(1, len(items)):
            if items[k][0] - items[k - 1][0] < 28:
                items[k] = (items[k - 1][0] + 28, *items[k][1:])
        for y, text, colour in items:
            pygame.draw.circle(self.s, colour, (x + 14, round(y)), 5)
            self.text("label", text, self.t.text, (x + 26, y), "midleft")

    FEED_ROW_H, FEED_LINE_H = 76, 52     # with a detail line, without
    FEED_ICONS: ClassVar[dict[str, str]] = {
        "alert": "ring", "notice": "ring", "backup": "check",
        "deploy": "deploy", "update": "update", "household": "washer",
        "print": "printer"}

    def notifications(self, state: State, f: Frame, top: int) -> None:
        """Notification centre, opened by the pill (a pull or a tap) or a
        tap on the critical banner: what fires now, critical first, then the
        feed of the last days, newest first, under a header per day. A teal
        dot marks what is new since the centre was last opened. A list
        longer than the page scrolls (f.feed_scroll, App.drag_feed): a bar
        at the right edge shows where, a line at its end how far back it
        reaches. Top left, in the strip above, the time to the second and
        the date: a glance at the seconds without a clock that ticks at
        rest (App.run redraws on each new second); top right Eos' own WLAN
        (wlan_signal)."""
        t = self.t
        clock = self.text("label", f"{f.wall:%H:%M:%S}", t.text,
                          (64, self.header_y(top)), "midleft")
        self.text("label", f"{f.wall:%a} {f.wall.day} {f.wall:%b}", t.muted,
                  (clock.right + 12, clock.centery), "midleft")
        self.wlan_signal(f, self.header_y(top))
        critical = [a for a in state.alerts if a.get("severity") == "critical"]
        active = critical + [a for a in state.alerts if a not in critical]
        firing = f"Active · {len(active)}"
        if f.stale:
            firing += f" · {age_text(f.state_age)} old"
        rows = [(firing, alert, True) for alert in active]
        rows += [(self.feed_day(item["at"], f.wall), item, False) for item in state.feed]
        if not rows:
            self.feed_max_scroll = 0
            self.text("event", "All systems ok · nothing new", t.muted,
                      (self.width // 2, (top + self.content_bottom) // 2), "center")
            return
        left, right = 64, self.width - 64
        view = pygame.Rect(0, top, self.width, self.content_bottom - top)
        # Each day header and row at its place in the whole list, from its
        # top: (y, header title, None) or (y, None, (item, firing)).
        layout, y, section = [], 8, None
        for title, item, firing in rows:
            if title != section:
                y += 8 if section else 0
                layout.append((y, title, None))
                y, section = y + self.AGENDA_DAY_H, title
            layout.append((y, None, (item, firing)))
            y += self.FEED_ROW_H if firing or item.get("detail") else self.FEED_LINE_H
        end, total = None, y
        if total > view.height:
            end, total = total + 16, total + 16 + 48
        self.feed_max_scroll = max(0, total - view.height)
        offset = round(f.feed_scroll)
        clip = self.s.get_clip()
        self.s.set_clip(view)             # rows scroll out under the header strip
        for at, title, row in layout:
            y = top + at - offset
            if y >= view.bottom:
                break
            if y + self.FEED_ROW_H <= view.top:
                continue
            if row is None:
                label = self.text("agenda_day", title, t.muted, (left, y))
                pygame.draw.line(self.s, t.hairline, (label.right + 14, label.centery),
                                 (right, label.centery))
                continue
            item, firing = row
            mid = y + 18
            if firing:
                self.dot(t.status(item.get("severity", "")), (left + 16, mid))
                since = item.get("since")
                when = f"since {age_text(f.wall.timestamp() - since)}" if since else ""
                title_text = item.get("name", "?")
                detail, host = item.get("summary"), item.get("instance", "")
            else:
                self.feed_icon(item, (left + 16, mid))
                start = item.get("start")
                when = f"{datetime.fromtimestamp(item['at']):%H:%M}"
                if start:
                    when = f"{datetime.fromtimestamp(start):%H:%M}–{when}"
                title_text = item.get("title", "?")
                detail, host = item.get("detail"), ""
            when_rect = self.text("label", when, t.muted, (right, mid), "midright")
            if not firing and item["at"] > f.feed_new_after:
                self.dot(t.accent, (when_rect.left - 18, mid), 5)
            limit = when_rect.left - 48
            name = self.text("event", title_text, t.text, (left + 48, mid), "midleft",
                             max_width=limit - left - 48)
            if host and name.right + 16 < limit:
                self.text("label", host, t.muted, (name.right + 16, mid), "midleft",
                          max_width=limit - name.right - 16)
            if detail:
                self.text("agenda", detail, t.muted, (left + 48, mid + 22),
                          max_width=right - left - 48)
        if end is not None:
            self.text("label", f"The feed keeps the last {f.feed_days} days", t.muted,
                      (self.width // 2, top + end - offset), "midtop")
        self.s.set_clip(clip)
        self.scroll_bar(view, total, f.feed_scroll)

    def wlan_signal(self, f: Frame, mid: int) -> None:
        """Eos' own WLAN at the right end of the centre's header strip: the
        fan with its lit arcs (wlan_arcs) and the signal in dBm; struck
        through while the link is down, muted without a reading. Nothing
        without a WLAN interface."""
        t, right = self.t, self.width - 64
        if f.wlan is None:
            return
        if f.wlan == "WLAN down" or f.wlan_arcs is None:
            image = (self.icon("wlan_off", 36, t.warning) if f.wlan == "WLAN down"
                     else self.icon("wlan3", 36, t.muted))
            self.s.blit(image, image.get_rect(midright=(right, mid)))
            return
        image = self.icon("wlan3", 36, t.hairline)
        rect = self.s.blit(image, image.get_rect(midright=(right, mid)))
        self.s.blit(self.icon(f"wlan{f.wlan_arcs}", 36, t.text), rect)
        self.text("label", f.wlan.removeprefix("WLAN "), t.muted,
                  (rect.left - 12, mid), "midright")

    @staticmethod
    def feed_day(at: float, wall: datetime) -> str:
        day = datetime.fromtimestamp(at)
        days = (wall.date() - day.date()).days
        return "Today" if days == 0 else "Yesterday" if days == 1 else f"{day:%A} {day.day}"

    def feed_icon(self, item: dict, center: tuple[int, int]) -> None:
        """The kind's icon; status colour where something went wrong, green
        for a good backup and a finished print, grey otherwise."""
        kind, severity = item.get("kind", ""), item.get("severity", "")
        if kind in ("alert", "notice") or severity in ("warning", "critical"):
            colour = self.t.status(severity)
        elif kind in ("backup", "print") and severity == "ok":
            colour = self.t.ok
        else:
            colour = self.t.muted
        image = self.icon(self.FEED_ICONS.get(kind, "ring"), 32, colour)
        self.s.blit(image, image.get_rect(center=center))

    # -- overlays -----------------------------------------------------------

    def footer(self, state: State, f: Frame, icons: bool = False,
               active: bool = False) -> None:
        """icons: moon, gear and power sit on the right (ACTIVE), notes end
        left of them. active: the hairline stays over an empty footer; on
        STANDBY it goes with the footer's content."""
        y = self.height - 72

        def hairline() -> None:
            pygame.draw.line(self.s, self.t.hairline, (64, y - 20),
                             (self.width - 64, y - 20))

        if not state.ever_fetched:
            hairline()
            self.dot(self.t.muted, (74, y + self.text_mid("label")))
            self.text("label", "Waiting for data", self.t.muted, (96, y))
            return
        alerts = state.alerts
        silent = not f.stale and state.watchdog_silent
        # Without the watchdog "ok" is a claim nobody checked. Checked and
        # nothing firing, the footer stays empty: every other state brings
        # its text, so an empty footer cannot be mistaken for one of them.
        clear = not f.stale and not silent and not alerts and state.overall == "ok"
        if f.stale:
            summary = "Status unknown"
        elif alerts:
            critical = sum(a.get("severity") == "critical" for a in alerts)
            summary = f"{len(alerts)} alert{'s' if len(alerts) > 1 else ''}"
            if critical:
                summary += f" · {critical} critical"
        else:
            summary = "No alerts" if silent else ""
        if f.stale:
            colour = self.t.muted
        elif silent and state.overall == "ok":
            colour = self.t.warning
        else:
            colour = self.t.status(state.overall)
        # Data health on the right: the homelab part, then each calendar
        # that failed for longer than calendar_stale_after or never loaded.
        notes = []
        if silent:
            notes.append("Watchdog silent")
        if f.stale:
            # With the signal: weak, it may be why. Gone, the icon on the
            # left says so, and Prometheus cannot see Eos either.
            notes.append(f"No data for {age_text(f.state_age)}"
                         + (f" · {f.wlan}" if f.wlan and f.wlan != "WLAN down" else ""))
        for name, age in state.calendar_ages(f.wall):
            title = name.replace("_", " ").title()
            if age is None:
                notes.append(f"{title} calendar: no data")
            elif age > f.calendar_stale_after:
                notes.append(f"{title} calendar {age_text(age)} old")
        # A job on the printer, after the status: old data would show old
        # progress as now, so none without fresh data.
        printing = state.printing and not f.stale
        if active or not clear or notes or printing or f.wlan == "WLAN down":
            hairline()
        mid = y + self.text_mid("label")
        if clear:
            left, x = pygame.Rect(64, mid - 9, 0, 18), 64
        else:
            self.dot(colour, (74, mid), ring=f.stale)
            left, x = pygame.Rect(65, mid - 9, 18, 18), 96
        if f.wlan == "WLAN down":
            # Eos' own link, not the homelab, and only while it is gone:
            # with a single link a standing "connected" would say nothing.
            image = self.icon("wlan_off", 36, self.t.warning)
            left = left.union(self.s.blit(image, image.get_rect(midleft=(x, mid))))
            x = left.right + 12
        # Display only: the pill at the top opens the centre and shows what
        # is new (App.draw_pill), one way in instead of two.
        if summary:
            left = left.union(self.text("label", summary, self.t.muted, (x, y)))
        if printing:
            x = left.right + 40 if left.w else 64
            left = left.union(self.print_mark(state, f, (x, mid)))
        if notes:
            right = self.width - 64 - (self.FOOTER_ICONS_W if icons else 0)
            self.text("label", " · ".join(notes), self.t.warning,
                      (right, y), "topright", max_width=right - left.right - 48)

    def banner(self, alert: dict) -> None:
        pygame.draw.rect(self.s, self.t.critical, (0, 0, self.width, 64))
        self.hit(pygame.Rect(0, 0, self.width, 64), ("open", "notifications"))
        line = alert.get("name", "critical alert")
        if alert.get("summary"):
            line += f" — {alert['summary']}"
        self.text("banner", line, self.t.bg, (64, 32), "midleft",
                  max_width=self.width - 128)

    def pager(self, index: int, count: int) -> None:
        y, gap = self.height - 20, 22
        x0 = self.width // 2 - gap * (count - 1) // 2
        for i in range(count):
            colour = self.t.accent if i == index else self.t.hairline
            self.dot(colour, (x0 + i * gap, y), 5)

    PILL_Y = 20                  # the pill's middle when the shade is closed
    PILL_W = 56                  # its width, read
    PILL_W_NEW = 96              # its width while something is unread

    def pill(self, y: int, colour, width: int = PILL_W) -> pygame.Rect:
        """The notification shade's handle, centred at y: at the top while
        the shade is closed, at its lower edge while it moves or is open."""
        rect = pygame.Rect(0, 0, width, 6)
        rect.center = (self.width // 2, y)
        pygame.draw.rect(self.s, colour, rect, border_radius=3)
        return rect

    def peek(self, state: State, f: Frame) -> None:
        """Night peek, centred, in the night palette on a starry sky: clock,
        the moon and the room climate, the first event of the morning and,
        while printing, the print status."""
        t, mid = self.t, self.width // 2
        clock = self.text("clock_peek", f"{f.wall:%H:%M}", t.text,
                          self.peek_clock().center, "center")
        indoor = state.climate("indoor")
        line = (f"{fmt(reading(indoor, 'temperature_c'))} °C"
                f"  ·  CO₂ {fmt(state.co2(), 0)} ppm")
        size, gap = 44, 24
        x = mid - (size + gap + t.fonts["date"].size(line)[0]) // 2
        y = clock.bottom - 8
        moon = self.s.blit(self.moon(moon_phase(f.wall), size),
                           (x, y + self.text_mid("date") - size // 2))
        drawn = [clock, moon, self.text("date", line, t.muted, (x + size + gap, y))]
        # The morning is the day the night ends on: at 23:30 tomorrow, at
        # 03:00 today.
        wake = datetime.combine(f.wall.date(), f.night[1])
        if wake <= f.wall:
            wake += timedelta(days=1)
        day = datetime.combine(wake.date(), dtime())
        first = state.first_on(day, f.wall)
        y += 64
        if first is not None:             # without a calendar the day screens say so
            label = "Today" if day.date() == f.wall.date() else f"{day:%a}"
            if first is False:
                line = f"{label}  ·  nothing planned"
            else:
                start, _end, event = first
                when = label if event.get("all_day") else f"{label} {start:%H:%M}"
                line = f"{when}  ·  {event.get('title', '?')}"
            drawn.append(self.text("date", line, t.muted, (mid, y), "midtop",
                                   max_width=self.width - 256))
            y += 64
        if state.printing and not f.stale:
            # A print through the night: how far, and when it ends. A job
            # that needs a hand in the brighter amber.
            job = state.printer.get("state", "")
            tone = t.text if job in ("ATTENTION", "ERROR") else t.muted
            drawn.append(self.print_mark(state, f, (mid, y + self.text_mid("date")), "date",
                                         tone, "center", ring_colour=tone))
            y += 64
        if f.shower_hint:
            drawn.append(self.text("date", f.shower_hint, t.muted, (mid, y), "midtop"))
        self.peek_fade_in(drawn, f)
        self.sky(drawn, f)

    # The waking tap's star ripple: the front runs this fast from the finger,
    # the whole panel in about 0.9 s from a corner, 0.5 s from the centre.
    # The text fades in meanwhile, easing in and out, so reading never waits
    # for the ripple: short, as one wakes half asleep.
    RIPPLE_SPEED = 1600.0                 # px/s
    PEEK_FADE_S = 0.3

    def peek_fade_in(self, drawn: list[pygame.Rect], f: Frame) -> None:
        """Fade the drawn text and moon in after a waking tap: bg laid over
        each rect, thinning out. The bg is flat there, no star comes within
        STAR_MARGIN, so this is the text's own fade."""
        if not f.ripple or not f.ripple[2] or self.ripple_s <= 0:
            return
        share = (f.now - f.ripple[1]) / self.PEEK_FADE_S
        if share >= 1:
            return
        shown = (1 - math.cos(math.pi * max(0.0, share))) / 2
        for rect in drawn:
            cover = pygame.Surface(rect.size)
            cover.fill(self.t.bg)
            cover.set_alpha(round(255 * (1 - shown)))
            self.s.blit(cover, rect)

    def ripple_at(self, center: tuple[int, int], f: Frame) -> tuple[float, float]:
        """A star at center under the ripple f.ripple: (lit, lift). lit is
        how much of the star shows, lift how much of its brightened sprite
        lies over it. The front reaches the star after its distance at
        RIPPLE_SPEED; then the lift rises and settles over ripple_s, easing
        in and out. Waking, the star is dark until the front comes and
        lights up over the lift's first half."""
        if not f.ripple or self.ripple_s <= 0:
            return 1.0, 0.0
        (x, y), start, waking = f.ripple
        reach = math.hypot(center[0] - x, center[1] - y) / self.RIPPLE_SPEED
        share = (f.now - start - reach) / self.ripple_s
        if share >= 1:
            return 1.0, 0.0
        if share < 0:
            return (0.0 if waking else 1.0), 0.0
        lift = (1 - math.cos(2 * math.pi * share)) / 2
        lit = (1 - math.cos(math.pi * min(1.0, 2 * share))) / 2 if waking else 1.0
        return lit, lift

    def sky(self, keep_out: list[pygame.Rect], f: Frame) -> None:
        """The night peek's sky around the drawn rects keep_out: the stars,
        and the shooting stars that fly."""
        self.stars(keep_out, f)
        for meteor in f.meteors:
            self.meteor(keep_out, f, meteor)

    # The night's constellation (figure_layout) stands in an upper corner
    # beside the clock: from FIGURE_EDGE off the panel's edges to
    # STAR_MARGIN from the clock and from the first line below the climate
    # line (event, print or hint), which may run nearly the panel's width.
    # No random star in that corner: with only 40 px clear around it the
    # shape drowned (mockup). Its stars by V against its brightest one:
    # (at most this many mag fainter, diameter in px as in STAR_SIZES,
    # share of the way from the faint colour to the full one). Hot stars
    # (O, B, A) in the cool colours. Lines stop FIGURE_LINE_GAP px short of
    # a star's edge.
    FIGURE_EDGE = 24
    FIGURE_CLASSES = ((0.5, 8.5, 1.0), (1.5, 5.5, 0.7), (math.inf, 3.5, 0.45))
    FIGURE_LINE_GAP = 5

    def peek_clock(self) -> pygame.Rect:
        """Where the night peek's clock stands: its figures are tabular, so
        every time fills the same rect."""
        rect = pygame.Rect((0, 0), self.t.fonts["clock_peek"].size("00:00"))
        rect.center = (self.width // 2, self.height // 2 - 76)
        return rect

    def figure_layout(self, fig: SkyFigure) -> dict:
        """fig on the panel: its corner ("zone"; "clear" runs on to the
        panel's edges for the random stars), its stars as (x, y,
        diameter, colour share, hot) and the radiant (None without one; it
        may lie off the frame), in panel pixels. Projected around the
        stars' mean direction (gnomonic), scaled to the constellation's
        size, less if the corner is smaller, and centred in the corner. On
        the radiant's side (fig.side 0): the side of the figure's middle the
        radiant lies on, so one outside it points off the frame, not into
        the text. Only the clock decides the corner, so it holds all
        night, whatever lines the peek shows. Cached."""
        key = (fig, self.width, self.height)
        if key in self._figures:
            return self._figures[key]
        sky = CONSTELLATIONS[fig.name]
        rad = [(math.radians(ra), math.radians(dec)) for _, ra, dec, _, _ in sky.stars]
        x = sum(math.cos(dec) * math.cos(ra) for ra, dec in rad)
        y = sum(math.cos(dec) * math.sin(ra) for ra, dec in rad)
        z = sum(math.sin(dec) for _, dec in rad)
        ra0, dec0 = math.degrees(math.atan2(y, x)), math.degrees(math.atan2(z, math.hypot(x, y)))
        points = [gnomonic(ra, dec, ra0, dec0) for _, ra, dec, _, _ in sky.stars]
        radiant = gnomonic(*fig.radiant, ra0, dec0) if fig.radiant else None
        xs, ys = zip(*points)
        left, top, width, height = min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
        side = fig.side or (-1 if radiant and radiant[0] < left + width / 2 else 1)
        clock, edge, margin = self.peek_clock(), self.FIGURE_EDGE, self.STAR_MARGIN
        bottom = clock.bottom - 8 + 64 - margin      # as peek() lays out the lines
        zone = (pygame.Rect(edge, edge, clock.left - margin - edge, bottom - edge) if side < 0
                else pygame.Rect(clock.right + margin, edge,
                                 self.width - edge - clock.right - margin, bottom - edge))
        room = self.FIGURE_CLASSES[0][1]             # the largest star stays inside
        scale = min(sky.size / max(width, height),
                    (zone.width - room) / width, (zone.height - room) / height)
        ox = zone.centerx - (left + width / 2) * scale
        oy = zone.centery - (top + height / 2) * scale
        brightest = min(v for _, _, _, v, _ in sky.stars)
        stars = []
        for (_, _, _, v, kind), (px, py) in zip(sky.stars, points):
            d, share = next((d, share) for fainter, d, share in self.FIGURE_CLASSES
                            if v - brightest <= fainter)
            stars.append((ox + px * scale, oy + py * scale, d, share, kind in "OBA"))
        # Cleared of random stars up to the panel's edges: they come to 16 px.
        clear = (pygame.Rect(0, 0, zone.right, zone.bottom) if side < 0
                 else pygame.Rect(zone.left, 0, self.width - zone.left, zone.bottom))
        layout = {"zone": zone, "clear": clear, "stars": stars,
                  "radiant": (ox + radiant[0] * scale, oy + radiant[1] * scale)
                  if radiant else None}
        self._figures = {key: layout}                # one night at a time
        return layout

    def figure_lines(self, fig: SkyFigure) -> tuple[pygame.Surface, pygame.Rect] | None:
        """fig's lines, 1 px antialiased in star_line, each stopping
        FIGURE_LINE_GAP short of its stars' edges, drawn once onto bg
        around the figure (the corner is flat bg). None without lines."""
        sky = CONSTELLATIONS[fig.name]
        if not sky.lines:
            return None
        stars = self.figure_layout(fig)["stars"]
        xs, ys = [s[0] for s in stars], [s[1] for s in stars]
        rect = pygame.Rect(math.floor(min(xs)), math.floor(min(ys)),
                           math.ceil(max(xs) - min(xs)) + 2, math.ceil(max(ys) - min(ys)) + 2)
        surface = pygame.Surface(rect.size)
        surface.fill(self.t.bg)
        for i, j in sky.lines:
            (x1, y1, d1, *_), (x2, y2, d2, *_) = stars[i], stars[j]
            length = math.hypot(x2 - x1, y2 - y1)
            gap1, gap2 = d1 / 2 + self.FIGURE_LINE_GAP, d2 / 2 + self.FIGURE_LINE_GAP
            if length <= gap1 + gap2:
                continue
            ux, uy = (x2 - x1) / length, (y2 - y1) / length
            pygame.draw.aaline(surface, self.t.star_line,
                               (x1 + ux * gap1 - rect.x, y1 + uy * gap1 - rect.y),
                               (x2 - ux * gap2 - rect.x, y2 - uy * gap2 - rect.y))
        return surface, rect

    # The night peek's sky: a new one each night, the same all night.
    # Diameters in px with their weights: 2/3/5 and 3/4.5/7.5 px read too
    # small on the panel, 4/6/10 made discs of the big ones in a mock, so
    # the small ones grow more than the big. No star within
    # STAR_MARGIN of the text or moon. A twinkling star dims to
    # 1 - STAR_DIP and back: never out, never brighter than when still.
    STAR_COUNT = 70
    STAR_SIZES = ((3.5, 6), (5.5, 3), (8.5, 1))
    STAR_MARGIN = 28
    STAR_DIP = 0.4

    def stars(self, keep_out: list[pygame.Rect], f: Frame) -> None:
        """Stars around the drawn rects keep_out (the frame is already
        filled with bg; none overlaps the text, so drawing them last is
        drawing them behind). Mostly faint warm white, one in six cool.
        About one in four twinkles, the brighter ones more likely: each on
        its own cosine, 2/3 to 4/3 of twinkle_s long, at its own phase, so
        only a few dim at any moment. A touch's ripple (ripple_at) lights
        and lifts them. Each drawn once at 4x and scaled down for a soft
        edge, cached for the night and palette. The night's constellation
        (f.figure) takes its corner: no random star there, its own stars
        join the sky's list, its lines lie beneath them."""
        t = self.t
        # Seeded with the date the night began: the wall clock less the
        # night's end time (23:30 and 03:00 give the same evening).
        end = f.night[1]
        night = (f.wall - timedelta(hours=end.hour, minutes=end.minute)).date()
        fig = f.figure
        key = (night, fig, t.name, tuple(t.star), tuple(t.star_faint),
               tuple(t.star_cool), tuple(t.star_cool_faint), tuple(t.star_line))
        if key not in self._stars:
            layout = self.figure_layout(fig) if fig else None
            rng = random.Random(night.toordinal())
            sizes, weights = zip(*self.STAR_SIZES)
            sky = []
            for _ in range(self.STAR_COUNT):
                x = rng.uniform(16, self.width - 16)
                y = rng.uniform(16, self.height - 16)
                d = rng.choices(sizes, weights)[0]
                # Skewed towards faint: a few bright stars among many dim ones.
                share = rng.random() ** 1.6
                low, high = ((t.star_cool_faint, t.star_cool) if rng.random() < 1 / 6
                             else (t.star_faint, t.star))
                colour = tuple(round(a + (b - a) * share) for a, b in zip(low, high))
                # Drawn whether the star twinkles or not: the sky stays the
                # same with animation.twinkle switched off.
                twinkles = rng.random() < 0.15 + 0.35 * share
                period = rng.uniform(2 / 3, 4 / 3) if twinkles else 0.0
                phase = rng.uniform(0, 2 * math.pi)
                sprite = soft_dot(d, colour)
                # Brightened by a touch's ripple: the brightest of its kind,
                # so never brighter than the clock, a cool star stays cool.
                bright = soft_dot(d, high)
                # Left out after all its draws: the rest of the sky stays the
                # same with a constellation or without.
                if layout and layout["clear"].collidepoint(x, y):
                    continue
                sky.append((sprite, bright, sprite.get_rect(center=(round(x), round(y))),
                            period, phase))
            if layout:
                # Twinkle and ripple as the random stars do, from a seed of
                # their own.
                figure_rng = random.Random(f"figure {night} {fig.name}")
                for x, y, d, share, hot in layout["stars"]:
                    low, high = ((t.star_cool_faint, t.star_cool) if hot
                                 else (t.star_faint, t.star))
                    colour = tuple(round(a + (b - a) * share) for a, b in zip(low, high))
                    twinkles = figure_rng.random() < 0.15 + 0.35 * share
                    period = figure_rng.uniform(2 / 3, 4 / 3) if twinkles else 0.0
                    phase = figure_rng.uniform(0, 2 * math.pi)
                    sprite = soft_dot(d, colour)
                    sky.append((sprite, soft_dot(d, high),
                                sprite.get_rect(center=(round(x), round(y))), period, phase))
            lines = self.figure_lines(fig) if fig else None
            self._lines = (key, *lines) if lines else None
            self._stars = {key: sky}      # last night's sky is not needed again
        blocked = [rect.inflate(2 * self.STAR_MARGIN, 2 * self.STAR_MARGIN)
                   for rect in keep_out]
        if self._lines and self._lines[0] == key:
            # Static, no twinkle; waking, they light up with the front.
            _, surface, rect = self._lines
            lit, _ = self.ripple_at(rect.center, f)
            if lit > 0:
                # No alpha when fully lit: even 255 takes SDL's blending
                # path, far slower than the plain copy.
                surface.set_alpha(round(255 * lit) if lit < 1 else None)
                self.s.blit(surface, rect)
        for sprite, bright, rect, period, phase in self._stars[key]:
            if rect.collidelist(blocked) >= 0:
                continue
            shown = 1.0
            if period and self.twinkle_s:
                # 0 at full brightness, 1 at the deepest dip; the cosine eases
                # in and out by itself.
                dip = (1 - math.cos(2 * math.pi * f.now / (period * self.twinkle_s)
                                    + phase)) / 2
                shown = 1 - self.STAR_DIP * dip
            lit, lift = self.ripple_at(rect.center, f)
            if lit > 0:
                sprite.set_alpha(round(255 * shown * lit))
                self.s.blit(sprite, rect)
            if lift > 0:
                bright.set_alpha(round(255 * shown * lift))
                self.s.blit(bright, rect)

    # A shooting star (App.update_meteors): a head in the stars' colours,
    # never brighter than the clock, and a tail that thins and fades
    # towards its end. It keeps STAR_MARGIN clear of the text like the
    # stars. On a normal night its way runs 20-50° below the horizontal
    # from the upper 40 %, in the stars' brightest colour, meteor_s long.
    METEOR_WAY = (250, 400)               # px
    METEOR_TAIL = (80, 160)               # px
    METEOR_HEAD = 6.0                     # px across; the tail thins from 4.5 to 2
    # On a shower's night it starts anywhere and runs away from the
    # shower's radiant, give or take SHOWER_SPREAD: short near the radiant,
    # long far from it (foreshortening, as outdoors), and over sooner the
    # shorter it is, SHOWER_PACE of meteor_s. Its tail a share of its way;
    # mostly star_faint, rarely star.
    SHOWER_WAY = (100, 420)               # px, from the radiant to the far corner
    SHOWER_SPREAD = 10.0                  # degrees
    SHOWER_PACE = (0.8, 1.2)
    SHOWER_TAIL = (0.3, 0.45)
    # None starts on the radiant, which a constellation can bring into the
    # frame: at least this far from it.
    RADIANT_CLEAR = 60                    # px

    def meteor_span(self, shower: bool) -> float:
        """The longest a shooting star flies: what App schedules with."""
        return self.meteor_s * (self.SHOWER_PACE[1] if shower else 1.0)

    def meteor(self, keep_out: list[pygame.Rect], f: Frame, meteor: Meteor) -> None:
        """The shooting star meteor at f.now, if it flies: the head eases
        out along its way, fades in over the first 10 % of its time and out
        over the last 30 %. Way, look and time come from the seed, so every
        frame of one shooting star draws the same; a way that would cross
        keep_out or leave the frame, or start within RADIANT_CLEAR of the
        radiant, is rolled again, up to 20 times."""
        if not meteor.start <= f.now < meteor.start + self.meteor_span(bool(meteor.radiant)):
            return
        rng = random.Random(meteor.seed)
        blocked = [rect.inflate(2 * self.STAR_MARGIN, 2 * self.STAR_MARGIN)
                   for rect in keep_out]
        for _ in range(20):
            if meteor.radiant:
                x0, y0 = rng.uniform(24, self.width - 24), rng.uniform(24, self.height - 24)
                rx, ry = meteor.radiant
                if math.hypot(x0 - rx, y0 - ry) < self.RADIANT_CLEAR:
                    continue
                angle = math.atan2(y0 - ry, x0 - rx) + math.radians(
                    rng.uniform(-self.SHOWER_SPREAD, self.SHOWER_SPREAD))
                dx, dy = math.cos(angle), math.sin(angle)
                far = min(1.0, math.hypot(x0 - rx, y0 - ry) / math.hypot(self.width, self.height))
                low, high = self.SHOWER_WAY
                way = (low + (high - low) * far) * rng.uniform(0.9, 1.1)
            else:
                way = rng.uniform(*self.METEOR_WAY)
                angle = math.radians(rng.uniform(20, 50))
                dx, dy = math.cos(angle) * rng.choice((-1, 1)), math.sin(angle)
                x0, y0 = rng.uniform(24, self.width - 24), rng.uniform(24, 0.4 * self.height)
            end = (round(x0 + dx * way), round(y0 + dy * way))
            if (24 <= end[0] <= self.width - 24 and 24 <= end[1] <= self.height - 24
                    and not any(rect.clipline((round(x0), round(y0)), end)
                                for rect in blocked)):
                break
        else:
            return                        # no clear way for this one
        if meteor.radiant:
            low, high = self.SHOWER_WAY
            short = min(1.0, max(0.0, (way - low) / (high - low)))
            pace_lo, pace_hi = self.SHOWER_PACE
            duration = self.meteor_s * (pace_lo + (pace_hi - pace_lo) * short)
            tail = way * rng.uniform(*self.SHOWER_TAIL)
            # Mostly faint; in quarters, so blit_dot caches five colours.
            bright = round(4 * rng.random() ** 3) / 4
            colour = tuple(round(a + (b - a) * bright)
                           for a, b in zip(self.t.star_faint, self.t.star))
        else:
            duration = self.meteor_s
            tail = rng.uniform(*self.METEOR_TAIL)
            colour = self.t.star
        share = (f.now - meteor.start) / duration if duration else 1.0
        if not 0 <= share < 1:
            return
        done = way * (1 - (1 - share) ** 2)          # ease-out
        fade = min(1.0, share / 0.1, (1 - share) / 0.3)
        hx, hy = x0 + dx * done, y0 + dy * done
        tail = min(tail, done)
        # Dots 2 px apart from the tail's end up to the head; overlapping
        # alpha never gets brighter than the colour itself.
        steps = int(tail / 2)
        for i in range(steps, 0, -1):
            k = i / steps                 # 1 at the tail's end, towards 0 at the head
            self.blit_dot(hx - dx * tail * k, hy - dy * tail * k, 4.5 - 2.5 * k,
                          colour, 0.8 * fade * (1 - k))
        self.blit_dot(hx, hy, self.METEOR_HEAD, colour, fade)

    def blit_dot(self, x: float, y: float, d: float, colour, alpha: float) -> None:
        """A soft dot d px across (to 0.5 px) centred on x, y, at alpha;
        cached per size and colour."""
        key = ("dot", round(d * 2) / 2, tuple(colour))
        if key not in self._icons:
            self._icons[key] = soft_dot(key[1], colour)
        sprite = self._icons[key]
        sprite.set_alpha(round(255 * alpha))
        self.s.blit(sprite, sprite.get_rect(center=(round(x), round(y))))

    def moon(self, phase: float, size: int) -> pygame.Surface:
        """The moon at phase (moon_phase) as seen from the northern
        hemisphere: lit part in text, the rest in hairline. Filled row by
        row at 4x and scaled down for a smooth edge; cached per percent."""
        step = round(phase * 100) % 100
        key = ("moon_phase", step, size, tuple(self.t.text), tuple(self.t.hairline))
        if key not in self._icons:
            s = 4 * size
            r = s / 2
            big = pygame.Surface((s, s), pygame.SRCALPHA)
            pygame.draw.circle(big, self.t.hairline, (r, r), r)
            # The terminator is a half ellipse, x = w * cos(2 pi phase) on a
            # row of half-width w; waxing lights the right side, waning the left.
            k = math.cos(2 * math.pi * step / 100)
            for row in range(s):
                w = math.sqrt(max(0.0, r * r - (row + 0.5 - r) ** 2))
                left, right = (w * k, w) if step < 50 else (-w, -w * k)
                if right > left:
                    pygame.draw.line(big, self.t.text, (r + left, row), (r + right, row))
            self._icons[key] = pygame.transform.smoothscale(big, (size, size))
        return self._icons[key]

    # -- boot screen ---------------------------------------------------------

    # x, y, radius on a 320x180 canvas; drift periods x, y, size (s); phase.
    # Periods 7.5-13 s that never line up, so the motion does not repeat.
    GLOWS = ((80, 130, 120, 11.0, 13.0, 9.0, 0.0),
             (235, 50, 105, 13.0, 7.5, 11.0, 2.1),
             (165, 150, 90, 8.5, 10.0, 12.5, 4.2))
    GLOW_CANVAS = (320, 180)

    def glow_field(self, now: float, strength: float) -> None:
        """Boot background, dimmed also behind the ACTIVE pages: three soft
        glows (boot_glow_1..3 of the current palette) that drift and
        breathe on their own slow cycles. strength 1 is full, 0 plain
        background. Drawn on a quarter-size canvas and scaled up: soft for
        free. Layered (App.glow_layer) the GPU scales the canvas; else one
        upscale per frame here, 7.5 of 11 ms on Eos (2026-11-25)."""
        colours = (self.t.boot_glow_1, self.t.boot_glow_2, self.t.boot_glow_3)
        sprites = self._glows.get(colours)
        if sprites is None:
            sprites = self._glows[colours] = []
            for (_x, _y, r, *_), colour in zip(self.GLOWS, colours):
                sprite = pygame.Surface((2 * r, 2 * r), pygame.SRCALPHA)
                for i in range(r, 0, -1):
                    # Linear falloff: no core, no edge, just a haze.
                    alpha = round(255 * (1 - i / r))
                    pygame.draw.circle(sprite, (*colour, alpha), (r, r), i)
                sprites.append(sprite)
        if self._canvas is None:
            self._canvas = pygame.Surface(self.GLOW_CANVAS, 0, 32)
        canvas = self._canvas
        canvas.fill(self.t.bg)
        for (x, y, r, px, py, pr, phase), sprite in zip(self.GLOWS, sprites):
            cx = x + 30 * math.sin(2 * math.pi * now / px + phase)
            cy = y + 18 * math.cos(2 * math.pi * now / py + phase)
            size = round(2 * r * (1 + 0.08 * math.sin(2 * math.pi * now / pr + phase)))
            # Each size scaled once: sizes are whole pixels, 103 of them for
            # the three glows, 19 MB per palette. Scaling every frame was
            # most of a glow frame's cost on Eos; the frames are alike.
            key = (colours, r, size)
            image = self._glow_sizes.get(key)
            if image is None:
                image = self._glow_sizes[key] = pygame.transform.smoothscale(
                    sprite, (size, size))
            image.set_alpha(round(255 * strength))
            canvas.blit(image, image.get_rect(center=(round(cx), round(cy))))
        if not self.layered:
            pygame.transform.smoothscale(canvas, (self.width, self.height), self.s)

    def glow_canvas(self) -> pygame.Surface:
        """The canvas glow_field drew last, at GLOW_CANVAS size."""
        return self._canvas

    def skeleton(self, part: str, alpha: int) -> None:
        """Placeholder for one of BOOT_PARTS at its real place (self.parts,
        recorded by the last home()): see-through cards, grey bars. Each is
        drawn once and then only blitted at the given alpha."""
        rect = self.parts[part]
        key = (part, rect.size)
        layer = self._skeletons.get(key)
        if layer is None:
            layer = pygame.Surface(rect.size, pygame.SRCALPHA)
            screen, self.s = self.s, layer
            t, fill = self.t, 150                   # card fill lets the glow through
            if part == "clock":
                flip = self.flip
                for i in range(4):
                    x = i * (flip.CARD_W + flip.GAP) + (flip.PAIR_GAP - flip.GAP if i >= 2 else 0)
                    pygame.draw.rect(layer, (*t.flip_bottom, 190),
                                     (x, 0, flip.CARD_W, flip.CARD_H), border_radius=10)
                    pygame.draw.rect(layer, (*t.flip_top, 190),
                                     (x, 0, flip.CARD_W, flip.CARD_H // 2), border_radius=10)
            elif part == "date":
                self._bar(pygame.Rect(6, 8, 300, rect.h - 16))
            elif part == "footer":
                y = self.height - 72 - rect.y
                pygame.draw.line(layer, t.hairline, (64, y - 20), (self.width - 64, y - 20))
                self.dot(t.muted, (74, y + self.text_mid("label")))
                self.text("label", "Waiting for data", t.muted, (96, y))
            else:
                title = {"calendar": "Next", "climate0": "Indoor", "climate1": "CO₂",
                         "climate2": "Outdoor"}[part]
                box = layer.get_rect()
                pygame.draw.rect(layer, (*t.surface, fill), box, border_radius=12)
                pygame.draw.rect(layer, t.hairline, box, width=1, border_radius=12)
                self.text("card_title", title, t.accent, (24, 16))
                inner = pygame.Rect(24, 52, box.w - 48, box.h - 68)
                if part == "calendar":
                    for i in range(max(1, inner.h // 52)):
                        y = inner.y + i * 52
                        self._bar(pygame.Rect(inner.x, y + 4, 6, 32))
                        self._bar(pygame.Rect(inner.x + 22, y + 10, 150, 20))
                        self._bar(pygame.Rect(inner.x + 200, y + 10, 260 - 30 * (i % 4), 20))
                else:
                    self._bar(pygame.Rect(inner.x, inner.centery - 30, 180, 44))
                    self._bar(pygame.Rect(inner.x + 220, inner.centery - 18, 110, 22))
            self.s = screen
            self._skeletons[key] = layer
        layer.set_alpha(alpha)
        self.s.blit(layer, rect.topleft)

    def _bar(self, rect: pygame.Rect) -> None:
        pygame.draw.rect(self.s, (*self.t.hairline, 170), rect, border_radius=6)

    def wordmark(self, alpha: int) -> None:
        mark = self.t.fonts["wordmark"].render("eos", True, self.t.text)
        mark.set_alpha(alpha)
        self.s.blit(mark, mark.get_rect(center=(self.width // 2, self.height // 2 - 10)))

    # -- options page and power dialog --------------------------------------

    HIT = 96                     # minimum tap target, ~11.6 mm on the panel
    FOOTER_ICONS_W = 316         # moon, gear and power with their tap areas

    def icon(self, kind: str, size: int, colour) -> pygame.Surface:
        """Gear, power, moon, close, wind, the footer's wlan_off, the
        centre's wlan0 to wlan3 and the feed's check, deploy, update,
        washer, printer and ring, the week's sync, drawn at 4x and
        scaled down for smooth curves (pygame draws thick arcs without
        anti-aliasing). Cached."""
        key = (kind, size, tuple(colour))
        if key not in self._icons:
            s = 4 * size
            big = pygame.Surface((s, s), pygame.SRCALPHA)
            c, r, lw = s // 2, int(s * 0.36), max(1, int(s * 0.09))

            def stroke(path: list[tuple[float, float]]) -> None:
                """Stamped as dots along the path: round caps, no gaps in a curve."""
                for (x0, y0), (x1, y1) in itertools.pairwise(path):
                    n = max(1, int(math.hypot(x1 - x0, y1 - y0) * 6 / lw))
                    for i in range(n + 1):
                        pygame.draw.circle(big, colour, (round(x0 + (x1 - x0) * i / n),
                                                         round(y0 + (y1 - y0) * i / n)),
                                           lw // 2)

            def circle(cx: float, cy: float, radius: float, a0: float = 0.0,
                       a1: float = 2 * math.pi) -> list[tuple[float, float]]:
                """Points of an arc, angles counter-clockwise from 3 o'clock."""
                return [(cx + radius * math.cos(a), cy - radius * math.sin(a))
                        for a in (a0 + (a1 - a0) * i / 48 for i in range(49))]

            if kind == "power":
                rect = pygame.Rect(c - r, c - r, 2 * r, 2 * r)
                pygame.draw.arc(big, colour, rect, math.radians(125), math.radians(415), lw)
                pygame.draw.line(big, colour, (c, c - int(r * 1.15)), (c, c - int(r * 0.15)), lw)
            elif kind == "gear":
                for k in range(8):
                    a, half = 2 * math.pi * k / 8, s * 0.075
                    ca, sa = math.cos(a), math.sin(a)
                    tooth = [(c + ca * d - sa * w, c + sa * d + ca * w)
                             for d, w in ((r * 0.75, half), (r * 1.2, half),
                                          (r * 1.2, -half), (r * 0.75, -half))]
                    pygame.draw.polygon(big, colour, tooth)
                pygame.draw.circle(big, colour, (c, c), int(r * 0.88))
                pygame.draw.circle(big, (0, 0, 0, 0), (c, c), int(r * 0.4))
            elif kind == "moon":
                # Crescent: a disc with an offset disc cut out, upper right.
                pygame.draw.circle(big, colour, (c, c), int(r * 1.1))
                pygame.draw.circle(big, (0, 0, 0, 0), (c + int(r * 0.55), c - int(r * 0.4)),
                                   int(r * 0.9))
            elif kind == "wind":
                # Three air streams, the outer ones ending in a curl.
                curl = 0.28 * r
                for y, end, turn in ((c - 0.55 * r, c + 0.35 * r, 1),
                                     (c + 0.02 * r, c + 1.05 * r, 0),
                                     (c + 0.6 * r, c + 0.05 * r, -1)):
                    path = [(c - 1.05 * r, y), (end, y)]
                    if turn:                        # up and over (1) or down and under (-1)
                        path += circle(end, y - turn * curl, curl,
                                       -turn * math.pi / 2, turn * math.pi)
                    stroke(path)
            elif kind == "check":
                stroke([(c - 0.8 * r, c + 0.05 * r), (c - 0.25 * r, c + 0.6 * r),
                        (c + 0.9 * r, c - 0.6 * r)])
            elif kind == "deploy":                  # arrow up out of a tray
                stroke([(c, c + 0.35 * r), (c, c - 0.95 * r)])
                stroke([(c - 0.5 * r, c - 0.45 * r), (c, c - 0.95 * r),
                        (c + 0.5 * r, c - 0.45 * r)])
                stroke([(c - 0.95 * r, c + 0.2 * r), (c - 0.95 * r, c + 0.95 * r),
                        (c + 0.95 * r, c + 0.95 * r), (c + 0.95 * r, c + 0.2 * r)])
            elif kind == "update":                  # circular arrow
                path = circle(c, c, 0.85 * r, math.radians(60), math.radians(340))
                stroke(path)
                tip = path[0]
                stroke([(tip[0] - 0.55 * r, tip[1] - 0.05 * r), tip,
                        (tip[0] - 0.1 * r, tip[1] + 0.5 * r)])
            elif kind == "sync":                    # the week's sync button
                # As update, but a filled head past the arc's end, pointing
                # on clockwise: the stroked one's round caps blunt its point
                # at button size, where it merges with the arc.
                a = math.radians(90)
                path = circle(c, c, 0.85 * r, a, math.radians(340))
                stroke(path)
                (x, y), (dx, dy) = path[0], (math.sin(a), math.cos(a))
                pygame.draw.polygon(big, colour, [
                    (x + dx * 0.75 * r, y + dy * 0.75 * r),
                    (x - dy * 0.4 * r, y + dx * 0.4 * r),
                    (x + dy * 0.4 * r, y - dx * 0.4 * r)])
            elif kind == "washer":
                stroke([(c - 0.85 * r, c - r), (c + 0.85 * r, c - r), (c + 0.85 * r, c + r),
                        (c - 0.85 * r, c + r), (c - 0.85 * r, c - r)])
                stroke([(c - 0.85 * r, c - 0.55 * r), (c + 0.85 * r, c - 0.55 * r)])
                stroke(circle(c, c + 0.22 * r, 0.45 * r))
            elif kind == "printer":                 # nozzle over a part on the bed
                stroke([(c - 0.95 * r, c - 0.95 * r), (c + 0.95 * r, c - 0.95 * r)])
                stroke([(c, c - 0.95 * r), (c, c - 0.6 * r)])
                pygame.draw.polygon(big, colour, [(c - 0.38 * r, c - 0.6 * r),
                                                  (c + 0.38 * r, c - 0.6 * r), (c, c - 0.1 * r)])
                pygame.draw.rect(big, colour, (round(c - 0.5 * r), round(c + 0.15 * r),
                                               r, round(0.75 * r)))
                stroke([(c - 0.95 * r, c + 0.9 * r), (c + 0.95 * r, c + 0.9 * r)])
            elif kind == "ring":                    # a resolved alert, a notice
                stroke(circle(c, c, 0.6 * r))
            elif kind == "wlan_off":                # WLAN fan, struck through
                base = c + 0.75 * r
                for radius in (0.5 * r, 0.98 * r, 1.46 * r):
                    stroke(circle(c, base, radius, math.radians(45), math.radians(135)))
                pygame.draw.circle(big, colour, (c, round(base)), lw)
                stroke([(c - 1.1 * r, c - 0.95 * r), (c + 1.1 * r, c + 1.05 * r)])
            elif kind in ("wlan0", "wlan1", "wlan2", "wlan3"):   # the fan's dot, n arcs
                base = c + 0.75 * r
                for radius in (0.5 * r, 0.98 * r, 1.46 * r)[:int(kind[-1])]:
                    stroke(circle(c, base, radius, math.radians(45), math.radians(135)))
                pygame.draw.circle(big, colour, (c, round(base)), lw)
            else:                                   # close
                d = int(r * 0.8)
                pygame.draw.line(big, colour, (c - d, c - d), (c + d, c + d), lw)
                pygame.draw.line(big, colour, (c - d, c + d), (c + d, c - d), lw)
            self._icons[key] = pygame.transform.smoothscale(big, (size, size))
        return self._icons[key]

    def ring(self, size: int, share: float, colour, width: int) -> pygame.Surface:
        """A progress ring: the track in hairline, share of it clockwise from
        12 o'clock in colour, stamped at 4x and scaled down like the icons.
        Cached per whole percent."""
        percent = round(min(1.0, max(0.0, share)) * 100)
        key = ("ring", size, percent, tuple(colour), tuple(self.t.hairline), width)
        if key not in self._icons:
            s, lw = 4 * size, 4 * width
            big = pygame.Surface((s, s), pygame.SRCALPHA)
            c, r = s / 2, (s - lw) / 2

            def arc(share: float, tone) -> None:
                steps = max(2, int(2 * math.pi * r * share * 3 / lw))
                for i in range(steps + 1):
                    a = math.pi / 2 - 2 * math.pi * share * i / steps
                    pygame.draw.circle(big, tone, (round(c + r * math.cos(a)),
                                                   round(c - r * math.sin(a))), lw // 2)

            arc(1.0, self.t.hairline)
            if percent:
                arc(percent / 100, colour)
            self._icons[key] = pygame.transform.smoothscale(big, (size, size))
        return self._icons[key]

    def hit(self, rect: pygame.Rect, action: tuple, grow: bool = True) -> None:
        """A tap target, grown to at least HIT x HIT around its centre.
        grow False: a row among rows, which keeps its own strip; grown, the
        next row's target would cover this one's middle."""
        grown = (rect.inflate(max(0, self.HIT - rect.w), max(0, self.HIT - rect.h))
                 if grow else rect)
        self.hits.append((grown, action))

    def header_y(self, top: int) -> int:
        """Middle of the strip above content that starts at top (64, or 104
        under the 64 px critical banner)."""
        return (top + (64 if top > 64 else 0)) // 2

    def close_icon(self, top: int, action: tuple = ("close",)) -> None:
        """A detail overlay's close icon, top right like the options page's,
        in the strip above its content."""
        image = self.icon("close", 40, self.t.muted)
        rect = self.s.blit(image, image.get_rect(center=(self.width - 64 - 20,
                                                         self.header_y(top))))
        self.hit(rect, action)

    def footer_icons(self) -> None:
        """Moon (dark until the next tap), gear (options) and power (dialog)
        on the footer's text line."""
        y = self.height - 72 + self.text_mid("label")   # middle of the status line
        for kind, cx, action in (("moon", self.width - 64 - 20 - 192, ("dark",)),
                                 ("gear", self.width - 64 - 20 - 96, ("open", "options")),
                                 ("power", self.width - 64 - 20, ("open", "power"))):
            image = self.icon(kind, 40, self.t.muted)
            rect = self.s.blit(image, image.get_rect(center=(cx, y)))
            self.hit(rect, action)

    def button(self, rect: pygame.Rect, text: str, fill, action: tuple,
               colour=None, border: bool = True) -> None:
        pygame.draw.rect(self.s, fill, rect, border_radius=14)
        if border:
            pygame.draw.rect(self.s, self.t.hairline, rect, width=2, border_radius=14)
        image = self.t.fonts["button"].render(text, True, colour or self.t.text)
        self.s.blit(image, image.get_rect(center=rect.center))
        self.hit(rect, action)

    def stepper(self, right: int, y: int, key: str, value: str,
                action: str = "step", slot: int = 168) -> None:
        """- value + , right-aligned; the buttons show 72 px, tap 96, the
        value gets slot px between them."""
        plus = pygame.Rect(right - 72, y - 36, 72, 72)
        minus = pygame.Rect(plus.x - 72 - slot, y - 36, 72, 72)
        for rect, sign, direction in ((minus, "−", -1), (plus, "+", 1)):
            pygame.draw.rect(self.s, self.t.flip_top, rect, border_radius=12)
            self.text("stepper", sign, self.t.text, rect.center, "center")
            self.hit(rect, (action, key, direction))
        self.text("stepper", value, self.t.text, ((minus.right + plus.x) // 2, y), "center")

    def segmented(self, right: int, y: int, key: str, options: tuple, chosen: str,
                  height: int = 72, labels: tuple | None = None,
                  action: str = "set") -> None:
        """Options side by side, the chosen one filled; a tap gives
        (action, key, option). labels: shown instead of option.title()."""
        width = 150
        x = right - width * len(options)
        pygame.draw.rect(self.s, self.t.flip_top,
                         (x, y - height // 2, width * len(options), height), border_radius=12)
        for i, option in enumerate(options):
            rect = pygame.Rect(x + i * width, y - height // 2, width, height)
            if option == chosen:
                pygame.draw.rect(self.s, self.t.accent, rect.inflate(-8, -8), border_radius=10)
            self.text("label", labels[i] if labels else option.title(),
                      self.t.bg if option == chosen else self.t.text, rect.center, "center")
            self.hit(rect, (action, key, option))

    def options(self, settings: dict, saved: bool, version: str, load: str) -> None:
        """Settings page: theme of ACTIVE, brightness, night times, the
        timeout of ACTIVE, standby contrast. Every change applies and saves at once
        (App.change_settings). Beside the heading the machine's CPU, RAM and
        temperature (SystemLoad), on the heading's baseline; a tap there
        opens their last 24 h (system)."""
        t = self.t
        heading = self.text("heading", "Settings", t.text, (64, 40))
        baseline = heading.y + t.fonts["heading"].get_ascent()
        figures = self.text("label", load, t.muted,
                            (heading.right + 40, baseline - t.fonts["label"].get_ascent()))
        self.hit(figures, ("open", "system"))
        close = self.icon("close", 40, t.muted)
        close_rect = self.s.blit(close, close.get_rect(center=(self.width - 64 - 20, 64)))
        self.hit(close_rect, ("close",))
        # Theme in the header, clear of the close icon's 96 px tap area.
        self.segmented(close_rect.centerx - self.HIT // 2 - 24, 64, "theme", THEMES,
                       settings["theme"])
        box = self.card(pygame.Rect(64, 120, 520, 470), "Brightness")
        # Rows 100 px apart: the steppers' 96 px tap areas do not overlap.
        for i, (key, label) in enumerate((("standby", "Standby"), ("active", "Active"),
                                          ("night_peek", "Night peek"), ("focus", "Focus"))):
            y = box.y + 50 + i * 100
            self.text("event", label, t.text, (box.x, y), "midleft")
            self.stepper(box.right, y, key, f"{round(settings[key] * 100)} %")
        # The first row level with the title's lower half: its stepper sits
        # right, clear of the short title.
        box = self.card(pygame.Rect(616, 120, 600, 238), "Night")
        for i, (key, label) in enumerate((("night_start", "Start"), ("night_end", "End"))):
            y = box.y + 36 + i * 100
            self.text("event", label, t.text, (box.x, y), "midleft")
            self.stepper(box.right, y, key, settings[key])
        box = self.card(pygame.Rect(616, 374, 600, 100), "Standby after", beside=True)
        self.stepper(box.right, box.centery, "active_timeout",
                     timeout_label(settings["active_timeout"]))
        box = self.card(pygame.Rect(616, 490, 600, 100), "Standby contrast", beside=True)
        self.segmented(box.right, box.centery, "contrast", CONTRASTS, settings["contrast"])
        reset = self.text("label", "Reset to defaults", t.muted, (64, self.height - 82))
        self.hit(reset.inflate(32, 0), ("reset",))
        if saved:
            self.text("label", "Saved", t.muted, (self.width - 64, self.height - 82), "topright")
        # The code that runs: after a push, whether the new one is up.
        self.text("label", version, t.muted, (self.width // 2, self.height - 82), "midtop")

    DIALOG_SHADE = 170           # alpha of the black over the page behind the dialog

    def dialog_panel(self) -> pygame.Rect:
        """Where the power dialog's panel sits (also for App.compose_reveal)."""
        return pygame.Rect(self.width // 2 - 340, self.height // 2 - 190, 680, 380)

    def power_dialog(self, stage: str, action: str, error: str) -> None:
        """Two steps: choose, then confirm. The confirm button takes the side
        the choice was not on, and Cancel takes its place: a double tap on
        the choice lands on Cancel. A tap beside the panel cancels too."""
        t = self.t
        panel = self.dialog_shade()
        self.hits.append((panel, ("none",)))        # the panel itself does not cancel
        left = pygame.Rect(panel.x + 40, panel.y + 120, 280, 120)
        right = pygame.Rect(panel.right - 320, panel.y + 120, 280, 120)
        verb = {"restart": "Restart", "shutdown": "Shut down"}.get(action, "Power")
        title_at = (panel.centerx, panel.y + 32)
        if stage == "power":
            self.text("heading", "Eos", t.text, title_at, "midtop")
            self.button(left, "Restart", t.flip_top, ("choose", "restart"))
            self.button(right, "Shut down", t.flip_top, ("choose", "shutdown"))
            self.button(pygame.Rect(panel.centerx - 140, panel.bottom - 100, 280, 72),
                        "Cancel", t.surface, ("close",), colour=t.muted, border=False)
        elif stage == "confirm":
            self.text("heading", f"{verb} Eos now?", t.text, title_at, "midtop")
            note = ("Unplug once the screen is dark." if action == "shutdown"
                    else "Back in about half a minute.")
            self.text("label", note, t.muted, (panel.centerx, panel.y + 86), "midtop")
            chosen, other = (right, left) if action == "shutdown" else (left, right)
            fill, colour = ((t.critical, t.text) if action == "shutdown" else (t.accent, t.bg))
            self.button(other.move(0, 30), verb, fill, ("confirm",), colour=colour, border=False)
            self.button(chosen.move(0, 30), "Cancel", t.flip_top, ("close",))
        else:                                        # failed
            self.text("heading", f"{verb} failed", t.text, title_at, "midtop")
            self.text("label", error, t.muted, (panel.centerx, panel.y + 100), "midtop",
                      max_width=panel.w - 80)
            self.button(pygame.Rect(panel.centerx - 140, panel.bottom - 130, 280, 90),
                        "OK", t.flip_top, ("close",))

    def power_busy(self, now: float, action: str) -> None:
        """While systemd stops everything: the boot glow and a line."""
        self.glow_field(now, 1.0)
        self.wordmark(255)
        text = "Restarting…" if action == "restart" else "Shutting down…"
        self.text("label", text, self.t.muted, (self.width // 2, self.height // 2 + 50), "midtop")

    def dialog_shade(self) -> pygame.Rect:
        """Darken the page and draw the dialog's empty panel."""
        shade = pygame.Surface(self.s.get_size())
        shade.fill((0, 0, 0))
        shade.set_alpha(self.DIALOG_SHADE)
        self.s.blit(shade, (0, 0))
        panel = self.dialog_panel()
        pygame.draw.rect(self.s, self.t.surface, panel, border_radius=18)
        pygame.draw.rect(self.s, self.t.hairline, panel, width=2, border_radius=18)
        return panel

    # Alpha of bg over the glow behind the notification centre: about 40 %
    # of the glow shows through, and the muted feed lines keep 4.5:1 at its
    # brightest (5.4:1 on plain bg).
    SHADE_TINT = 150

    def focus_dialog(self, pick: float, left: float | None, ends: datetime,
                     conflict: str | None) -> None:
        """Tap on the clock: a stepper (5 min steps, starting at the duration
        last started) and Start, or while a timer runs, Stop. A tap beside
        the panel cancels, as in the power dialog. Under the title the end,
        in amber with what it runs into (App.focus_conflict); the time comes
        first, so a long title is what gets cut."""
        t = self.t
        panel = self.dialog_shade()
        self.hits.append((panel, ("none",)))
        title_at = (panel.centerx, panel.y + 32)
        note = f"Ends {ends:%H:%M}" + (f"  ·  {conflict}" if conflict else "")
        self.text("label", note, t.warning if conflict else t.muted,
                  (panel.centerx, panel.y + 86), "midtop", max_width=panel.w - 80)
        if left is None:
            self.text("heading", "Focus", t.text, title_at, "midtop")
            # Centred. A wider value slot: "120 min" is 182 px in the
            # stepper face, the options page's 168 px fit "100 %".
            slot = 232
            self.stepper(panel.centerx + slot // 2 + 72, panel.y + 160, "focus",
                         duration_label(pick), action="focus_step", slot=slot)
            # Start where a second tap on the clock cannot land (the panel's
            # top), Cancel beside it.
            self.button(pygame.Rect(panel.x + 40, panel.y + 250, 280, 90), "Cancel",
                        t.flip_top, ("close",))
            self.button(pygame.Rect(panel.right - 320, panel.y + 250, 280, 90), "Start",
                        t.accent, ("focus_start",), colour=t.bg, border=False)
        else:
            self.text("heading", f"Focus · {math.ceil(left / 60)} min left", t.text,
                      title_at, "midtop")
            # Tapping the clock twice lands on the panel's empty top, not
            # on Stop.
            self.button(pygame.Rect(panel.x + 40, panel.y + 150, 280, 120), "Stop",
                        t.flip_top, ("focus_stop",))
            self.button(pygame.Rect(panel.right - 320, panel.y + 150, 280, 120), "Keep going",
                        t.accent, ("close",), colour=t.bg, border=False)

    def focus_done(self, total: float, finished: datetime, wall: datetime) -> None:
        """A focus timer ended by day in ACTIVE: held until the next tap
        (App.tap); at rest FOCUS shows it (focus_finished).
        From a minute on the title says how long ago: Eos has no speaker,
        an end nobody saw shows how far past it is."""
        t = self.t
        panel = self.dialog_shade()
        check = self.icon("check", 72, t.accent)
        self.s.blit(check, check.get_rect(midtop=(panel.centerx, panel.y + 48)))
        over = (wall - finished).total_seconds()
        title = f"Focus done  ·  {age_text(over)} ago" if over >= 60 else "Focus done"
        self.text("heading", title, t.text, (panel.centerx, panel.y + 150), "midtop")
        self.text("label", f"{duration_label(total)} · finished {finished:%H:%M}", t.muted,
                  (panel.centerx, panel.y + 210), "midtop")
        self.text("label", "Tap to close", t.muted, (panel.centerx, panel.bottom - 72), "midtop")

    def focus_screen(self, f: Frame, glow: float,
                     soon: tuple[datetime, datetime, dict] | None = None) -> None:
        """FOCUS, at rest while a timer runs: the boot glow (focus.glow) and,
        centred, the minutes left in the night clock's light face, the end
        time, a bar that shrinks with the time left; the clock small in the
        corner. No seconds: a ticking number pulls the eye. `soon`: an event
        starting within focus.event_lead, named under the bar in amber."""
        t, mid = self.t, self.width // 2
        if glow > 0:
            self.glow_field(f.now, glow)
        left, total = f.focus or (0.0, 1.0)
        minutes = self.text("clock_peek", f"{math.ceil(left / 60)}", t.text,
                            (mid, self.height // 2 - 70), "center")
        ends = f.wall + timedelta(seconds=left)
        line = self.text("date", f"min left  ·  ends {ends:%H:%M}", t.muted,
                         (mid, minutes.bottom - 4), "midtop")
        bar = pygame.Rect(mid - 240, line.bottom + 28, 480, 4)
        pygame.draw.rect(self.s, t.hairline, bar, border_radius=2)
        share = min(1.0, max(0.0, left / total))
        pygame.draw.rect(self.s, t.accent, (bar.x, bar.y, round(bar.w * share), bar.h),
                         border_radius=2)
        if soon:
            minutes = math.ceil((soon[0] - f.wall).total_seconds() / 60)
            self.text("date", f"In {minutes} min  ·  {soon[2].get('title') or 'Event'}",
                      t.warning, (mid, bar.bottom + 40), "midtop", max_width=self.width - 256)
        self.text("date", f"{f.wall:%H:%M}", t.muted, (64, self.height - 72))

    def focus_finished(self, f: Frame, total: float, finished: datetime) -> None:
        """FOCUS after a timer ended by day, until a tap: the focus screen's
        layout without the glow (a plain ground at one frame a second, as
        it may stand for hours). In the first minute a check, then the
        minutes since the end, "+7": Eos has no speaker, an end nobody saw
        shows from across the room how far past it is. The bar stays full."""
        t, mid = self.t, self.width // 2
        over = max(0, int((f.wall - finished).total_seconds() // 60))
        if over:
            big = self.text("clock_peek", f"+{over}", t.text,
                            (mid, self.height // 2 - 70), "center")
            note = f"min over  ·  ended {finished:%H:%M}  ·  {duration_label(total)}"
        else:
            check = self.icon("check", 160, t.accent)
            big = self.s.blit(check, check.get_rect(center=(mid, self.height // 2 - 70)))
            note = f"Focus done  ·  {duration_label(total)}  ·  ended {finished:%H:%M}"
        line = self.text("date", note, t.muted, (mid, big.bottom - 4), "midtop")
        bar = pygame.Rect(mid - 240, line.bottom + 28, 480, 4)
        pygame.draw.rect(self.s, t.accent, bar, border_radius=2)
        self.text("date", f"{f.wall:%H:%M}", t.muted, (64, self.height - 72))

    GLOW_RADIUS = 72

    def _glow_sprite(self) -> pygame.Surface:
        """A soft accent-coloured spot, brightest in the middle. Drawn once
        per palette."""
        # Quadratic falloff: no visible edge, unlike the rack's ring. Light:
        # linear. A fingertip covers ~13 of the 17 mm; around it the
        # quadratic one left ΔE 1-3, enough as light on a dark panel, lost
        # as a tint on a bright one; linear 6-8 (2026-11-26).
        falloff = 1 if self.t.name == "light" else 2
        if self._glow is None or self._glow_key != (self.t.touch, falloff):
            self._glow_key = (self.t.touch, falloff)
            r = self.GLOW_RADIUS
            sprite = pygame.Surface((2 * r, 2 * r), pygame.SRCALPHA)
            for i in range(r, 0, -2):
                alpha = int(210 * (1 - i / r) ** falloff)
                pygame.draw.circle(sprite, (*self.t.touch, alpha), (r, r), i)
            self._glow = sprite
        return self._glow

    # Touch trail: a point every TRAIL_SPACING px of the finger's way. Many
    # overlap, so each is faint; sizes come in TRAIL_STEP px steps, each
    # scaled once, so a point costs one blit and no smoothscale. 24 px
    # showed as a string of beads, 8 px looked no smoother than 12 at half
    # again the blits (2026-11-25, previews).
    TRAIL_SPACING = 12
    TRAIL_ALPHA = 0.18
    TRAIL_STEP = 8

    def trail(self, points: list[tuple[tuple[int, int], float]], now: float,
              duration: float) -> None:
        """Where the finger moved: each point fades and shrinks over
        duration after the finger passed, so the trail has a comet's tail."""
        for center, at in points:
            t = (now - at) / duration
            if not 0.0 <= t < 1.0:
                continue
            size = self.TRAIL_STEP * max(1, round(
                2 * self.GLOW_RADIUS * (0.75 - 0.4 * t) / self.TRAIL_STEP))
            key = (size, self.t.touch, self.t.name)
            sprite = self._trail_sprites.get(key)
            if sprite is None:
                sprite = pygame.transform.smoothscale(self._glow_sprite(), (size, size))
                self._trail_sprites[key] = sprite
            sprite.set_alpha(int(255 * self.TRAIL_ALPHA * (1 - t) ** 1.5))
            self.s.blit(sprite, sprite.get_rect(center=center))

    def glow(self, center: tuple[int, int], t: float, strength: float = 1.0) -> None:
        """Touch feedback at progress t (0..1): blooms quickly, fades slowly.
        strength below 1 dims it (a finger moving away, see App.glow_strength)."""
        if not 0.0 <= t < 1.0 or strength <= 0.0:
            return
        grow = 1 - (1 - min(1.0, t / 0.35)) ** 3          # ease-out, first 35 %
        size = max(2, int(2 * self.GLOW_RADIUS * (0.35 + 0.65 * grow)))
        sprite = pygame.transform.smoothscale(self._glow_sprite(), (size, size))
        sprite.set_alpha(int(255 * strength * (1 - t) ** 1.1))
        self.s.blit(sprite, sprite.get_rect(center=center))

    def shade(self, level: float) -> None:
        """Emulate a dimmed backlight. A dimmed panel still reads clearly,
        so the shading has a floor instead of fading linearly to black."""
        if level >= 1.0:
            return
        cover = pygame.Surface(self.s.get_size())
        cover.fill((0, 0, 0))
        cover.set_alpha(int(255 * (1 - self.visible(level))))
        self.s.blit(cover, (0, 0))

    @staticmethod
    def visible(level: float) -> float:
        """How much of the frame an emulated backlight at level lets through
        (shade; layered, App.present modulates the textures by it)."""
        if level >= 1.0:
            return 1.0
        return 0.0 if level <= 0 else 0.3 + 0.7 * level


# --------------------------------------------------------------------------
# application
# --------------------------------------------------------------------------

# At rest nothing moves: one frame a second keeps data and "N min" texts
# current, while input is still polled often enough that a touch answers
# within 50 ms. Drawing a frame per poll only to wait for touches would
# cost CPU for nothing.
IDLE_FRAME_S = 1.0
IDLE_POLL_HZ = 20
# A touch is bound to its first finger; other fingers are ignored until it
# lifts. Should its lift ever get lost, a new touch takes over after this
# long instead of the panel ignoring every finger from then on.
TOUCH_LOST_S = 10.0
# The notification shade: a finger landing in the top PULL_ZONE_PX and
# moving down by PULL_SLOP_PX, clearly more down than sideways, pulls it
# (a swipe from the very edge often registers a few pixels in). Let go, it
# follows a flick of FLICK_PX_S either way, else it opens past a third.
PULL_ZONE_PX = 100
PULL_SLOP_PX = 16
FLICK_PX_S = 400.0
# On the open centre a finger moving up or down by PULL_SLOP_PX, clearly
# more than sideways, scrolls its list, unless it landed below the list (on
# the pill and the footer strip): a push up from there closes the centre,
# as a push anywhere does while the whole list fits. Past either end the
# list follows a third of the finger's way, at most SCROLL_STRETCH_PX, and
# springs back over SCROLL_BACK_S. Let go faster than SCROLL_FLICK_PX_S, it
# glides on as far as the speed times SCROLL_GLIDE_S, easing out from that
# speed, and stops at the ends.
SCROLL_FLICK_PX_S = 200.0
SCROLL_GLIDE_S = 0.35
SCROLL_STRETCH_PX = 60
SCROLL_BACK_S = 0.3
# A finger moving sideways by PAGE_SLOP_PX, clearly more than up or down,
# drags the page in ACTIVE; let go, it goes on to the neighbour after a
# flick of FLICK_PX_S that way or past a third of the width, else back.
# Larger than the pull's slop: a tap that drifts a little stays a tap.
PAGE_SLOP_PX = 24
# A focus timer ending by day: the backlight pulses this often (to the
# active level, or in ACTIVE down to the standby level), then the "Focus
# done" panel holds until a tap. Eos has no speaker.
FOCUS_PULSES = 3
FOCUS_PULSE_S = 1.2
# An unread feed entry by day: the pill grows wider once (PILL_GROW_S,
# easing out a little past its width), then fades towards the background
# and back this often and holds its accent colour. The pulse comes back
# every animation.pill_repeat until the centre is opened; between pulses
# the loop rests. A pill pulsing on would draw every frame anew.
PILL_GROW_S = 0.45
PILL_PULSES = 3
PILL_PULSE_S = 1.2
# The focus dialog's stepper: 5 min steps from 5 min to 2 h.
FOCUS_STEP_S = 300.0
FOCUS_MAX_S = 7200.0


# What the options page changed, on Eos only: desk.yml in the checkout holds
# the defaults, a deploy never touches this file, "Reset to defaults" deletes
# it. Only the keys that differ from desk.yml are kept.
SETTINGS_PATH = Path.home() / ".config" / "desk-display" / "settings.yml"
# State, not settings: the alert log of the notification feed (sources.py,
# AlertLog) and when the notification centre was last opened (Unix time).
FEED_PATH = Path.home() / ".local" / "state" / "desk-display" / "feed.json"
FEED_READ_PATH = FEED_PATH.with_name("feed_read")
# The focus duration last started, seconds: the stepper starts there, also
# after a deploy restart.
FOCUS_LAST_PATH = FEED_PATH.with_name("focus_last")
# A running focus timer, "start end" in Unix seconds: a client restart (a
# deploy) picks it up again. Gone once it is stopped or done.
FOCUS_RUNNING_PATH = FEED_PATH.with_name("focus_running")
SETTING_LEVELS = ("standby", "active", "night_peek", "focus")   # brightness, floor..1
# Standby and night peek go below 5 %, in 1 % steps (Backlight.DIM_BELOW);
# every other level stops at 5 %.
LEVEL_FLOORS = {"standby": 0.01, "night_peek": 0.01}
LEVEL_FLOOR = 0.05
SETTING_TIMES = ("night_start", "night_end")                # "HH:MM"
# ACTIVE -> STANDBY (at night NIGHT) after the last touch, seconds; the
# stepper's values. NIGHT_PEEK keeps timeouts.peek, not on the page.
TIMEOUT_STEPS = (30.0, 60.0, 120.0, 300.0)
CONTRASTS = ("normal", "high")
THEMES = ("dark", "light")                    # ACTIVE; light: STANDBY's accent
SETTING_CHOICES = {"contrast": CONTRASTS, "theme": THEMES}


def load_settings(path: Path, defaults: dict) -> dict:
    """defaults with the valid values of path laid over them."""
    settings = dict(defaults)
    try:
        stored = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except FileNotFoundError:
        return settings
    except (OSError, yaml.YAMLError) as exc:
        LOG.warning("ignoring %s: %s", path, exc)
        return settings
    for key, value in (stored.items() if isinstance(stored, dict) else ()):
        try:
            if key in SETTING_LEVELS:
                value = min(1.0, max(LEVEL_FLOORS.get(key, LEVEL_FLOOR), float(value)))
            elif key in SETTING_TIMES:
                parse_clock(value)
            elif key == "active_timeout":
                value = float(value)
                if not 0 < value < math.inf:
                    raise ValueError(value)
            elif key in SETTING_CHOICES and value not in SETTING_CHOICES[key]:
                raise ValueError(value)
            elif key not in defaults:
                raise KeyError(key)
        except (TypeError, ValueError, KeyError) as exc:
            LOG.warning("ignoring setting %s=%r in %s: %s", key, value, path, exc)
            continue
        settings[key] = value
    return settings


def save_settings(path: Path, settings: dict, defaults: dict) -> None:
    """Keep what differs from desk.yml, safe against a power cut: write a
    temporary file, fsync, rename, fsync the directory. A power cut right
    after boot once left NetworkManager's files at 0 bytes (2026-11-22)."""
    changed = {key: value for key, value in settings.items() if value != defaults[key]}
    try:
        if not changed:
            path.unlink(missing_ok=True)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            yaml.safe_dump(changed, handle, default_flow_style=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except OSError as exc:
        LOG.warning("cannot save settings to %s: %s", path, exc)


def step_setting(key: str, value: Any, direction: int) -> Any:
    """One step of a stepper: 5 % brightness (1 % below 5 %), 15 min night
    times, the next of TIMEOUT_STEPS. Coming down, the 1 % steps start at
    5 %, never above it. A timeout from desk.yml between two steps goes to
    the next one; past the last step it stays."""
    if key == "active_timeout":
        steps = TIMEOUT_STEPS if direction > 0 else reversed(TIMEOUT_STEPS)
        return next((step for step in steps if (step - value) * direction > 0), value)
    if key in SETTING_LEVELS:
        value = round(value, 2)
        if direction < 0:
            value = max(0.05, value - 0.05) if value > 0.05 else value - 0.01
        else:
            value = min(0.05, value + 0.01) if value < 0.05 else value + 0.05
        return round(min(1.0, max(LEVEL_FLOORS.get(key, LEVEL_FLOOR), value)), 2)
    clock = parse_clock(value)
    minutes = (clock.hour * 60 + clock.minute + 15 * direction) % (24 * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def timeout_label(seconds: float) -> str:
    """30 s, 1 min, 5 min; off the minute grid in seconds (90 s)."""
    if seconds >= 60 and seconds % 60 == 0:
        return f"{seconds / 60:g} min"
    return f"{seconds:g} s"


def step_focus(seconds: float, direction: int) -> float:
    """One step of the focus stepper, onto the FOCUS_STEP_S grid: a 30 s
    focus.default (a test) steps up to 5 min, not to 5.5."""
    steps = seconds / FOCUS_STEP_S
    steps = math.floor(steps) + 1 if direction > 0 else math.ceil(steps) - 1
    return min(FOCUS_MAX_S, max(FOCUS_STEP_S, steps * FOCUS_STEP_S))


PLYMOUTH_PID = Path("/run/plymouth/pid")
# eos-panel off leaves this; the unit does not start while it exists.
PANEL_OFF = Path.home() / ".config" / "desk-display.off"


def signal_ready() -> None:
    """Leave desk-display.ready in the runtime directory: everything that
    does not need the panel is loaded. plymouth-quit waits for it
    (ExecStartPre in eos/systemd/plymouth-quit.service.d/), so the splash
    keeps moving until the client only has to open the panel."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime:
        return
    try:
        (Path(runtime) / "desk-display.ready").touch()
    except OSError as exc:
        LOG.warning("cannot leave the ready marker for Plymouth: %s", exc)


def wait_for_plymouth(limit: float = 30.0) -> None:
    """At boot Plymouth's splash holds the panel until plymouth-quit runs
    at the end of the boot; opening it before then fails. Waits for
    plymouthd to exit, at most limit seconds."""
    start = time.monotonic()
    while time.monotonic() - start < limit:
        try:
            pid = int(PLYMOUTH_PID.read_text().split()[0])
        except (OSError, ValueError, IndexError):
            break                         # no splash running
        try:
            os.kill(pid, 0)
        except PermissionError:
            pass                          # alive: plymouthd runs as root
        except ProcessLookupError:
            break
        time.sleep(0.1)
    waited = time.monotonic() - start
    if waited >= 0.1:
        LOG.info("waited %.1f s for Plymouth to hand over the panel", waited)


def system_uptime() -> float:
    """Seconds since the system booted; infinite where /proc is missing."""
    try:
        return float(Path("/proc/uptime").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return math.inf


# Seconds since boot at each start-up step, logged once with the first frame:
# what keeps the panel on the still splash frame between Plymouth quitting
# and the first frame.
STARTUP: dict[str, float] = {}


def startup_mark(step: str) -> None:
    STARTUP[step] = system_uptime()


def process_started() -> float:
    """Seconds since boot at which this process started (/proc/self/stat,
    field 22, in clock ticks); infinite where /proc is missing."""
    try:
        fields = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()
        return int(fields[19]) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return math.inf


def shift_offset(minute: int, px: int) -> tuple[int, int]:
    """Pixel shift against LCD image retention: one of eight points on a
    circle of radius px, a different one each minute, jumping across the
    circle (step 3 of 8) rather than creeping round it."""
    if px <= 0:
        return 0, 0
    angle = 2 * math.pi * (minute * 3 % 8) / 8
    return round(px * math.cos(angle)), round(px * math.sin(angle))


# DESK_DISPLAY_LOG=DEBUG: an animation frame later than this after the
# previous one (or 1.5 frame intervals at a lower rate) is logged with what
# may have held it up.
SLOW_GAP_S = 0.030
GC_TIME = [0.0, 0.0]                    # seconds collected since the last frame, start


def gc_timer(phase: str, info: dict) -> None:
    """gc.callbacks hook: sums the time Python's cyclic collector stops the
    world (in any thread) between two frames."""
    if phase == "start":
        GC_TIME[1] = time.perf_counter()
    else:
        GC_TIME[0] += time.perf_counter() - GC_TIME[1]


def frame_stats(stats: list | None, now: float, moving: bool) -> list | None:
    """DESK_DISPLAY_LOG=DEBUG: frames, rate and longest gap of each animation,
    i.e. what the panel really gets."""
    if moving:
        if stats is None:
            return [now, 1, 0.0, now]       # start, frames, longest gap, last
        stats[1] += 1
        stats[2] = max(stats[2], now - stats[3])
        stats[3] = now
        return stats
    if stats is not None and stats[1] > 1:
        start, frames, gap, last = stats
        span = last - start
        LOG.debug("animation: %d frames in %.0f ms, %.1f fps, longest gap %.0f ms",
                  frames, span * 1000, (frames - 1) / span if span > 0 else 0.0,
                  gap * 1000)
    return None


def git_commit(repo: Path) -> str:
    """The commit checked out in repo, short, read from .git without running
    git. Read at start: the deploy handler pulls, then restarts the client,
    so it is the code that runs."""
    git = repo / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref: "):
            return head[:7]                     # detached
        ref = head.removeprefix("ref: ")
        if (git / ref).exists():
            return (git / ref).read_text(encoding="utf-8").strip()[:7]
        for line in (git / "packed-refs").read_text(encoding="utf-8").splitlines():
            if line.endswith(" " + ref):
                return line[:7]
    except OSError:
        pass
    return "unknown"


def wlan_status() -> str | None:
    """The WLAN for the footer: "WLAN down" (an icon, at any time) or the
    signal, "WLAN -66 dBm" (/proc/net/wireless, added when data stops
    coming). None without a WLAN interface, e.g. a workstation on cable.
    A few sysfs reads, cheap enough for every frame."""
    for wireless in sorted(Path("/sys/class/net").glob("*/wireless")):
        name = wireless.parent.name
        try:
            if (wireless.parent / "operstate").read_text(encoding="utf-8").strip() != "up":
                return "WLAN down"
            for line in Path("/proc/net/wireless").read_text(encoding="utf-8").splitlines()[2:]:
                fields = line.split()
                if fields[0].rstrip(":") == name:
                    return f"WLAN {float(fields[3]):.0f} dBm"
        except (OSError, ValueError, IndexError):
            pass
        return "WLAN up"
    return None


# The WLAN signal as 0-3 arcs of the fan in the notification centre: one arc
# more at or above each threshold. Eos sits at -58 to -66 dBm, so its usual
# range stays on three. A step down needs the signal WLAN_HYSTERESIS_DB below
# the threshold, so a signal sitting on one does not make the icon flicker.
WLAN_ARCS_DBM = (-82.0, -75.0, -68.0)
WLAN_HYSTERESIS_DB = 3.0


def wlan_arcs(status: str | None, shown: int | None) -> int | None:
    """Arcs for a wlan_status reading, given the arcs shown so far; None
    without a signal (no WLAN, down, or "WLAN up" without a reading)."""
    match = re.fullmatch(r"WLAN (-?\d+) dBm", status or "")
    if not match:
        return None
    dbm = float(match.group(1))
    arcs = sum(dbm >= threshold for threshold in WLAN_ARCS_DBM)
    if shown is not None and arcs < shown:
        # Down: each threshold counts WLAN_HYSTERESIS_DB lower.
        return min(shown, sum(dbm >= threshold - WLAN_HYSTERESIS_DB
                              for threshold in WLAN_ARCS_DBM))
    return arcs


class SystemLoad:
    """CPU, RAM and temperature of this machine for the options page header,
    "CPU 9 % · RAM 18 % · 50 °C": CPU from two /proc/stat samples at least
    a second apart (a tap redraws at once, a few ms would be noise), RAM as
    the share not available (MemAvailable: page cache counts as free),
    temperature from the first thermal zone (the SoC on a Pi). A baseline
    older than STALE_S is dropped: the page was closed, and an average over
    that time is not now; until the next sample CPU shows "–"."""

    MIN_S = 1.0
    STALE_S = 5.0

    def __init__(self) -> None:
        self._sample: tuple[float, int, int] | None = None   # monotonic, busy, total
        self._cpu: int | None = None

    def __call__(self, now: float) -> str:
        if self._sample is None or now - self._sample[0] > self.STALE_S:
            self._sample, self._cpu = self._read(now), None
        elif now - self._sample[0] >= self.MIN_S:
            sample = self._read(now)
            if sample is not None:
                busy, total = sample[1] - self._sample[1], sample[2] - self._sample[2]
                self._cpu = round(100 * busy / total) if total > 0 else None
            self._sample = sample
        parts = [f"CPU {self._cpu} %" if self._cpu is not None else "CPU –"]
        try:
            with open("/proc/meminfo", encoding="utf-8") as meminfo:
                kb = {k: int(v.split()[0]) for k, v in (line.split(":", 1) for line in meminfo)
                      if k in ("MemTotal", "MemAvailable")}
            parts.append(f"RAM {round(100 * (1 - kb['MemAvailable'] / kb['MemTotal']))} %")
        except (OSError, ValueError, KeyError, ZeroDivisionError):
            pass                                  # no meminfo: leave RAM out
        try:
            millis = int(Path("/sys/class/thermal/thermal_zone0/temp").read_text(encoding="utf-8"))
            parts.append(f"{millis / 1000:.0f} °C")
        except (OSError, ValueError):
            pass                                  # no thermal zone: CPU only
        return " · ".join(parts)

    @staticmethod
    def _read(now: float) -> tuple[float, int, int] | None:
        """Busy and total jiffies of all CPUs; idle and iowait count as idle."""
        try:
            with open("/proc/stat", encoding="utf-8") as stat:
                fields = [int(v) for v in stat.readline().split()[1:]]
        except (OSError, ValueError):
            return None
        total = sum(fields[:8])                   # guest time is already in user
        return now, total - fields[3] - fields[4], total


class Metrics:
    """Counters of the client for Prometheus, written as a node exporter
    textfile (metrics.path, README "Metrics"). Counters, not snapshots:
    rate() gives frame rate, frame time and CPU per mode, and nothing is
    lost between two writes. Written every metrics.interval (the file is on
    the SD card) and once more when the client stops."""

    def __init__(self, path: str, interval: float, commit: str):
        self.path = Path(path) if path else None
        self.interval = interval
        self.commit = commit
        self.started = time.time()
        self.mode_seconds: dict[str, float] = {}
        self.cpu_seconds: dict[str, float] = {}
        self.frames: dict[tuple[str, str], int] = {}
        self.frame_seconds: dict[tuple[str, str, str], float] = {}
        self.late: dict[str, int] = {}
        self._last: tuple[str, float, float] | None = None   # mode, monotonic, cpu
        self.next_write = 0.0
        self.warned = False

    def account(self, mode: str, now: float) -> None:
        """Time and process CPU (all threads) since the last call, to the
        mode the client was in."""
        cpu = time.process_time()
        if self._last:
            last_mode, at, cpu_at = self._last
            self.mode_seconds[last_mode] = self.mode_seconds.get(last_mode, 0.0) + now - at
            self.cpu_seconds[last_mode] = self.cpu_seconds.get(last_mode, 0.0) + cpu - cpu_at
        self._last = (mode, now, cpu)

    def frame(self, mode: str, kind: str, render: float, present: float,
              late: bool = False) -> None:
        """kind: "moving" (an animation), "still" (at rest, new data or a
        new minute) or "glow" (only the glow layer, see App.glow_layer)."""
        self.frames[mode, kind] = self.frames.get((mode, kind), 0) + 1
        for phase, seconds in (("render", render), ("present", present)):
            key = (mode, kind, phase)
            self.frame_seconds[key] = self.frame_seconds.get(key, 0.0) + seconds
        if late:
            self.late[mode] = self.late.get(mode, 0) + 1

    def write(self, now: float, force: bool = False) -> None:
        if self.path is None or (now < self.next_write and not force):
            return
        self.next_write = now + self.interval
        lines = []

        def family(name: str, kind: str, text: str, samples: dict) -> None:
            lines.extend((f"# HELP {name} {text}", f"# TYPE {name} {kind}"))
            for labels, value in sorted(samples.items()):
                inner = ",".join(f'{key}="{val}"' for key, val in labels)
                # repr: full precision (:g cut the start time to 6 digits).
                lines.append(f"{name}{{{inner}}} {value!r}" if inner else f"{name} {value!r}")

        family("desk_display_info", "gauge", "Running client, value 1.",
               {(("commit", self.commit),): 1})
        family("desk_display_start_time_seconds", "gauge", "Client start, Unix time.",
               {(): self.started})
        # eos-panel off leaves the marker before it stops the client, so the
        # last write carries 1 and DeskDisplayClientDown stays quiet.
        family("desk_display_switched_off", "gauge",
               "1 while the panel is switched off on purpose (eos-panel off).",
               {(): int(PANEL_OFF.exists())})
        family("desk_display_mode_seconds_total", "counter", "Time spent per mode.",
               {(("mode", m),): v for m, v in self.mode_seconds.items()})
        family("desk_display_cpu_seconds_total", "counter",
               "Process CPU (all threads) per mode.",
               {(("mode", m),): v for m, v in self.cpu_seconds.items()})
        family("desk_display_frames_total", "counter",
               "Frames per mode and kind (moving, still, glow).",
               {(("kind", k), ("mode", m)): v for (m, k), v in self.frames.items()})
        family("desk_display_frame_seconds_total", "counter",
               "Time spent on frames per mode, kind and phase (render, present).",
               {(("kind", k), ("mode", m), ("phase", p)): v
                for (m, k, p), v in self.frame_seconds.items()})
        family("desk_display_late_frames_total", "counter",
               "Animation frames later than 1.5 frame intervals (or 30 ms).",
               {(("mode", m),): v for m, v in self.late.items()})
        temporary = self.path.with_name(self.path.name + ".tmp")   # not *.prom
        try:
            # No fsync: a power cut may lose a write, the counters start anew
            # anyway, and the SD card is spared.
            temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as exc:
            if not self.warned:
                LOG.warning("metrics not written to %s: %s (README \"Metrics\")",
                            self.path, exc)
                self.warned = True


class App:
    def __init__(self, config: Config, backend: str):
        self.running = True
        if backend == "kmsdrm":
            os.environ.setdefault("SDL_VIDEODRIVER", "kmsdrm")
            # On the Pi 4 (Debian 13, SDL 2.32, Mesa 26) the default renderer
            # left the primary plane black; only the cursor plane showed.
            # The GLES2 renderer presents the frame (tested on Eos 2026-11-20).
            os.environ.setdefault("SDL_RENDER_DRIVER", "opengles2")
        elif backend == "headless":
            os.environ["SDL_VIDEODRIVER"] = "dummy"

        # Only fonts now; the display opens last (open_display), once
        # Plymouth has handed the panel over. pygame.init() also started audio,
        # which delayed the first frame.
        pygame.font.init()
        size = (int(config.get("display.width", 1280)),
                int(config.get("display.height", 720)))
        # Workstation preview. dev: the panel's pixels 1:1. real: the panel's
        # physical size, so text and touch targets can be judged as on the
        # desk. Everything is drawn at panel resolution either way; real only
        # scales the finished frame into a smaller or larger window.
        preview = os.environ.get("DESK_DISPLAY_PREVIEW", "dev")
        window_size = size
        caption = "desk-display"
        if backend == "window" and preview == "real":
            mm = config.get("display.active_area_mm") or [154.56, 86.94]
            # Pixels per mm of this workstation's screen, desktop scaling
            # included: calibrated with a ruler, see README. 3.78 = 96 dpi.
            px_per_mm = float(os.environ.get("DESK_DISPLAY_PX_PER_MM", "3.78"))
            window_size = (round(mm[0] * px_per_mm), round(mm[1] * px_per_mm))
            caption = (f"desk-display, real size {mm[0]:g} x {mm[1]:g} mm "
                       f"at {px_per_mm:g} px/mm")
            if "DESK_DISPLAY_PX_PER_MM" not in os.environ:
                LOG.warning("DESK_DISPLAY_PX_PER_MM unset, assuming 96 dpi: "
                            "calibrate with a ruler (README)")
        elif preview not in ("dev", "real"):
            raise ValueError(f"DESK_DISPLAY_PREVIEW must be dev or real: {preview!r}")
        # The Touch Display 2 is natively portrait (720x1280). Nothing below
        # the client turns it for a KMSDRM app without a compositor (cmdline
        # rotate= only turns the text console), so the client draws landscape
        # and rotates the finished frame; touch is mapped back the same way.
        # On the panel the angle follows config.txt (panel_rotation); a
        # workstation window stays landscape. DESK_DISPLAY_ROTATE overrides
        # both.
        if "DESK_DISPLAY_ROTATE" in os.environ:
            self.rotate = int(os.environ["DESK_DISPLAY_ROTATE"])
        elif backend == "kmsdrm":
            self.rotate = panel_rotation(int(config.get("display.rotate", 0)))
        else:
            self.rotate = 0
        if self.rotate not in (0, 90, 180, 270):
            raise ValueError(f"display.rotate must be 0, 90, 180 or 270: {self.rotate}")
        if self.rotate in (90, 270):
            window_size = (window_size[1], window_size[0])
        # Drawing target, always landscape at panel resolution. 32-bit XRGB:
        # the byte layout of the streaming texture below.
        self.surface = pygame.Surface(size, 0, 32)
        self.window = self.renderer = self.texture = None   # open_display
        # The glow behind the ACTIVE pages and on the focus screen is its own
        # GPU layer (glow_layer): its 320x180 canvas goes up as a small
        # texture the GPU scales, the page onto this transparent surface,
        # uploaded only when it changed. Upscaling the glow on the CPU and
        # uploading the whole frame 30 times a second kept most of a core
        # busy on Eos.
        self.layer = pygame.Surface(size, pygame.SRCALPHA, 32)
        self.layered = False              # the last frame was drawn layered
        self.layer_texture = self.glow_texture = None
        self.layer_visible = 1.0          # emulated backlight, see present
        self.frame_share = 1.0            # Backlight.frame_share, see present
        self.painter = Painter(self.surface, Theme(config),
                               parse_duration(config.get("animation.flip"), 0.6))
        startup_mark("fonts")
        self.clock = pygame.time.Clock()
        self.fps = int(config.get("display.animation_fps", 30))
        # Strength of the boot glow behind the ACTIVE pages; 0 switches it off.
        self.active_glow = float(config.get("display.active_glow", 0.4))
        # Against image retention on the LCD: the frame steps to another
        # offset each minute (shift_offset), drawn by the GPU at no cost.
        self.shift_px = int(config.get("display.shift_px", 3))
        self.shift = (0, 0)

        refresh = parse_duration(config.get("source.refresh"), 15.0)
        mock = os.environ.get("DESK_DISPLAY_STATE")
        if mock:
            self.source: StateSource | LiveSource = StateSource(mock, refresh)
        else:
            # CalDAV calendars on Nextcloud and Eos's app password: environment
            # only (a systemd EnvironmentFile on Eos), never desk.yml. Every
            # DESK_CALENDAR_<NAME>_URL is one calendar named <name>; an empty
            # URL leaves it out.
            calendars = {}
            for key, url in sorted(os.environ.items()):
                match = re.fullmatch(r"DESK_CALENDAR_(\w+)_URL", key)
                if match and url:
                    calendars[match.group(1).lower()] = url
            for name in calendars:
                if f"cal_{name}" not in self.painter.t.palettes["dark"]:
                    LOG.warning("calendar %s: no colour cal_%s in desk.yml, using muted",
                                name, name)
            calendar_auth = basic_auth(os.environ.get("DESK_CALENDAR_USER", ""),
                                       os.environ.get("DESK_CALENDAR_PASSWORD", ""))
            # The Gitea page: Eos's read-only token and the repository
            # (owner/name, the owner is the login name), environment only
            # like the calendars. Without both there is no page.
            gitea_token = os.environ.get("DESK_GITEA_TOKEN", "")
            gitea_repo = os.environ.get("DESK_GITEA_REPO", "")
            gitea = ((str(config.get("source.gitea_url", "https://git.home")).rstrip("/"),
                      gitea_repo, int(config.get("gitea.project", 1)), gitea_token)
                     if gitea_token and gitea_repo else None)
            self.source = LiveSource(Collector(
                prometheus=config.get("source.prometheus_url", "https://prometheus.home"),
                alertmanager=config.get("source.alertmanager_url",
                                        "https://alertmanager.home"),
                hosts=list(config.get("hosts") or []),
                calendars=calendars,
                calendar_auth=calendar_auth,
                refresh=refresh,
                calendar_refresh=parse_duration(config.get("source.calendar_refresh"), 900.0),
                history_refresh=parse_duration(config.get("source.history_refresh"), 300.0),
                feed_path=FEED_PATH,
                feed_span=float(config.get("feed.days", 7)) * 86400,
                feed_refresh=parse_duration(config.get("feed.refresh"), 300.0),
                feed_hide_stacks=frozenset(config.get("feed.hide_stacks") or ()),
                system_host=str(config.get("source.system_host", "") or ""),
                gitea=gitea,
                gitea_refresh=parse_duration(config.get("source.gitea_refresh"), 600.0),
                chamber_device=str(config.get("printer.chamber_device", "") or ""),
            ))
        self.stale_after = parse_duration(config.get("source.stale_after"), 120.0)
        self.calendar_stale_after = parse_duration(
            config.get("source.calendar_stale_after"), 3600.0)
        self.climate_stale_after = parse_duration(config.get("climate.stale_after"), 2700.0)
        self.heating_stale_after = parse_duration(config.get("heating.stale_after"), 300.0)
        self.gitea_stale_after = parse_duration(config.get("gitea.stale_after"), 3600.0)
        self.due_days = int(config.get("gitea.due_days", 30))
        self.progress_column = str(config.get("gitea.progress_column", "In progress"))
        self.done_column = str(config.get("gitea.done_column", "Done"))
        self.co2_warning = float(config.get("climate.co2_warning", 1000))
        self.co2_critical = float(config.get("climate.co2_critical", 1400))
        self.peek_timeout = parse_duration(config.get("timeouts.peek"), 15.0)
        self.levels = {NIGHT: 0.0, DARK: 0.0, BOOT: float(config.get("brightness.boot", 0.4))}
        # What the options page changes: desk.yml gives the defaults,
        # SETTINGS_PATH what was changed on the panel (apply_settings fills
        # levels, night times, the ACTIVE timeout and the standby contrast;
        # render reads the theme).
        self.defaults = {
            "standby": float(config.get("brightness.standby", 0.15)),
            "active": float(config.get("brightness.active", 1.0)),
            "night_peek": float(config.get("brightness.night_peek", 0.05)),
            "focus": float(config.get("brightness.focus", 0.3)),
            "night_start": config.get("night.start", "23:00"),
            "night_end": config.get("night.end", "07:00"),
            "active_timeout": parse_duration(config.get("timeouts.active"), 60.0),
            "contrast": config.get("display.standby_contrast", "normal"),
            "theme": config.get("display.active_theme", "dark"),
        }
        self.settings = load_settings(SETTINGS_PATH, self.defaults)
        self.apply_settings()
        try:
            self.feed_read_at = float(FEED_READ_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.feed_read_at = 0.0               # never opened: all of it is new
        self.feed_new_after = self.feed_read_at
        # The code that runs (options page, metrics) and when it started.
        self.commit = git_commit(HERE.parents[1])
        self.started_wall = datetime.now()
        # Counters for Prometheus, on Eos only: a workstation preview must not
        # write into that workstation's node exporter.
        self.metrics = Metrics(
            config.get("metrics.path", "") if backend == "kmsdrm" else "",
            parse_duration(config.get("metrics.interval"), 60.0), self.commit)
        # The footer's WLAN note when data stops coming; replaced in snapshots.
        self.wlan_probe = wlan_status
        self.wlan_arcs: int | None = None   # as last drawn, for the hysteresis
        # CPU, RAM and temperature on the options page; replaced in snapshots.
        self.load_probe = SystemLoad()
        # Overlays, ACTIVE only: None, "week", "options", "power" (choose),
        # "confirm", "busy" (command sent) or "failed".
        self.backend = backend
        self.overlay: str | None = None
        self.overlay_at = 0.0
        self.power_action: str | None = None        # "restart" or "shutdown"
        self.power_request: str | None = None       # run after the next frame
        self.power_error = ""
        self.preview: tuple[float, float] | None = None   # level shown until
        self.saved_at = -math.inf
        self.sync_at = -math.inf          # last tap on the week's sync button
        # Focus timer, a tap on the clock in ACTIVE by day. A running one is
        # kept in FOCUS_RUNNING_PATH and picked up after a client restart
        # (update_focus). The stepper starts at the duration last started,
        # else at focus.default.
        default = parse_duration(config.get("focus.default"), 1500.0)
        if not 0 < default <= FOCUS_MAX_S:
            raise ValueError(f"focus.default must be above 0 and at most 2h: {default}")
        try:
            self.focus_last = float(FOCUS_LAST_PATH.read_text(encoding="utf-8"))
            if not 0 < self.focus_last <= FOCUS_MAX_S:
                raise ValueError(self.focus_last)
        except (OSError, ValueError):
            self.focus_last = default
        self.focus_pick = self.focus_last  # the stepper's value while the dialog is open
        # The focus screen's glow: strength (0 a plain background) and frames
        # a second (glow_layer), at most display.animation_fps.
        self.focus_glow = float(config.get("focus.glow", 1.0))
        self.focus_fps = float(config.get("focus.glow_fps", 10))
        if not 0 < self.focus_fps <= self.fps:
            raise ValueError(f"focus.glow_fps must be above 0 and at most {self.fps}")
        self.focus: tuple[float, float] | None = None     # monotonic start, end
        # Ended by day: (monotonic end, duration, wall clock at the end) until a tap.
        self.focus_done: tuple[float, float, datetime] | None = None
        # Calendars whose timed events the dialog warns about and the focus
        # screen names within focus.event_lead.
        self.focus_calendars = frozenset(config.get("focus.calendars") or ())
        self.focus_lead = parse_duration(config.get("focus.event_lead"), 600.0)
        if not mock:
            for name in sorted(self.focus_calendars - set(calendars)):
                LOG.warning("focus.calendars: no calendar %s (DESK_CALENDAR_%s_URL)",
                            name, name.upper())
        # A timer that ran when the client last stopped: (start, end) in Unix
        # seconds, resumed once the clock is synced (update_focus).
        self.focus_resume: tuple[float, float] | None = None
        try:
            start_s, end_s = map(float, FOCUS_RUNNING_PATH.read_text(encoding="utf-8").split())
            if not 0 < end_s - start_s <= FOCUS_MAX_S:
                raise ValueError(f"{start_s} {end_s}")
            self.focus_resume = (start_s, end_s)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            LOG.warning("ignoring %s: %s", FOCUS_RUNNING_PATH, exc)
        # Left on the panel when the client stops (unless switched off):
        # systemd-backlight restores it at boot, for Plymouth's splash.
        self.splash_level = float(config.get("brightness.splash", 0.15))
        self.backlight = Backlight(
            find_backlight(config.get("backlight.device", "auto"))
            if backend == "kmsdrm" else None)

        self.touch_debounce = parse_duration(config.get("input.debounce"), 0.35)
        self.swipe_px = int(config.get("input.swipe_px", 80))
        self.touch_start: tuple[tuple[int, int], float] | None = None
        # The finger (or mouse) the current touch belongs to, see _pointer:
        # a second finger neither moves its trail nor ends it.
        self.pointer: tuple | None = None
        self.last_touch = 0.0

        # Animations. 0 switches each off. None of them runs at night, except
        # the brightness ramp, which only softens the step to 5 %.
        self.touch_s = parse_duration(config.get("animation.touch"), 0.4)
        self.slide_s = parse_duration(config.get("animation.slide"), 0.24)
        self.open_s = parse_duration(config.get("animation.open"), 0.35)
        self.close_s = parse_duration(config.get("animation.close"), 0.25)
        self.dialog_s = parse_duration(config.get("animation.dialog"), 0.22)
        # (start, duration, style, frame left behind) while an overlay opens
        # or closes, see open_overlay and compose_reveal.
        self.reveal: tuple[float, float, str, pygame.Surface] | None = None
        self.reveal_buffer = self.surface.copy()
        # A mode change that fades instead of cutting: (start, duration,
        # style, frame left behind, brightness then), see compose_mode_fade.
        self.fade_s = parse_duration(config.get("animation.fade"), 0.5)
        self.mode_fade: tuple[float, float, str, pygame.Surface, float | None] | None = None
        self.fade_cover = pygame.Surface(self.surface.get_size())
        self.wake_s = parse_duration(config.get("animation.wake"), 0.25)
        self.dim_s = parse_duration(config.get("animation.dim"), 1.5)
        # The night peek's stars, at TWINKLE_FPS while the peek shows.
        self.painter.twinkle_s = parse_duration(config.get("animation.twinkle"), 6.0)
        # The night peek's shooting stars (update_meteors), at animation_fps
        # while any flies; rolled up to meteors_until (None: from the
        # start), with tonight's shower or None. shower_demo: the window's
        # M plays a shower's maximum.
        self.painter.meteor_s = parse_duration(config.get("animation.meteor"), 0.8)
        self.meteors: list[Meteor] = []
        self.meteors_until: float | None = None
        self.shower: tuple[Shower, float, bool] | None = None
        self.shower_demo = False
        # The window's c: an index into FIGURE_DEMOS while it steps through
        # the constellations, see peek_figure.
        self.figure_demo: int | None = None
        # The night peek's answer to a tap: a ripple over the stars, (origin,
        # start, waking), see start_ripple; at animation_fps while it runs.
        self.painter.ripple_s = parse_duration(config.get("animation.ripple"), 0.5)
        self.ripple: tuple[tuple[int, int], float, bool] | None = None
        self.glow_at: tuple[tuple[int, int], float] | None = None
        # The touch glow's trail, (position, time) points along the finger's
        # way, and where the next one starts from: only while a finger that
        # got a glow is down.
        self.trail: list[tuple[tuple[int, int], float]] = []
        self.trail_from: tuple[tuple[int, int], float] | None = None
        self.glow_strength = 1.0          # of the landing glow, see FINGERMOTION
        # (start, direction, outgoing page name, share of the way already
        # done by a finger) while a page slides in.
        self.slide: tuple[float, int, str, float] | None = None
        # A finger dragging the page: its x where the drag began, and how
        # far it has moved the page since (see drag_page).
        self.page_drag: int | None = None
        self.page_dx = 0.0
        # (time, x, y) of the dragging finger's last 0.1 s, for a flick.
        self.drag_track: list[tuple[float, int, int]] = []
        self.page_buffer = self.surface.copy()
        self.outgoing_buffer = self.surface.copy()
        self.page_layer = self.layer.copy()        # the same, layered
        self.outgoing_layer = self.layer.copy()
        # The notification centre as a shade over the page: dragged by a
        # finger (edge and finger y where the drag began), then settling
        # open or closed (start, from, to, duration); its lower edge in
        # pixels from the top. Drawn once per gesture into shade_buffer,
        # transparent: it slides over its pane (shade_pane).
        self.shade_s = parse_duration(config.get("animation.shade"), 0.3)
        self.shade_drag: tuple[float, int] | None = None
        self.shade_settle: tuple[float, float, float, float] | None = None
        self.shade_edge = 0.0
        self.shade_new_after = 0.0       # the teal dots on the shade, see start_shade
        self.shade_fresh = False         # shade_buffer must be drawn anew
        self.shade_buffer = self.layer.copy()
        # The centre's list, scrolled this many pixels towards older entries
        # (drag_feed): dragged by a finger (scroll and finger y where the
        # drag began), or gliding on its own (start, from, to, duration).
        # A finger that stops a glide ends no tap (feed_caught).
        self.feed_scroll = 0.0
        self.feed_drag: tuple[float, int] | None = None
        self.feed_glide: tuple[float, float, float, float] | None = None
        self.feed_caught = False
        # The issue overlay was opened from a column list: its close icon
        # goes back there, as the system trends' does to the options page.
        self.issue_from_column = False
        self.feed_days = int(config.get("feed.days", 7))
        # Footer icons and pager fade under the shade (draw_faded).
        self.fade_layer = self.layer.copy()
        # The pill while a feed entry is unread (update_pill): its pulse and
        # its growth (start, None while not running), whether it has grown
        # wide, when the next repeat is due, whether a new entry waits for
        # its pulse, and the newest entry seen so far, None until the first
        # document.
        self.pill_pulse: float | None = None
        self.pill_grow: float | None = None
        self.pill_wide = False
        self.pill_next = 0.0
        self.pill_due = False
        self.pill_repeat_s = parse_duration(config.get("animation.pill_repeat"), 120.0)
        self.feed_seen: float | None = None
        self.level: float | None = None      # current brightness, ramps to target
        self.level_at = 0.0

        now = time.monotonic()
        self.mode = STANDBY
        self.entered_at = now
        self.last_input = now
        self.page = 0
        self.pages_shown: tuple[str, ...] = PAGES   # what self.page counts in
        self.forced: str | None = None
        self.night = False                # night window, as of the last resolve

        # Boot screen, only when the system booted moments ago (a deploy
        # restart skips it) and never at night (resolve): glows and the
        # wordmark come up from dark over animation.boot_intro, the wordmark
        # hands over to a skeleton of the standby layout, and each part turns
        # real once its data is in, the glow fading with them. The clock waits
        # for NTP: the Pi has no RTC, and after a power cut the clock starts
        # at the last sync. boot.timeout ends it with whatever is there.
        self.boot_intro_s = parse_duration(config.get("animation.boot_intro"), 2.0)
        self.boot_reveal_s = parse_duration(config.get("animation.boot_reveal"), 0.6)
        self.boot_timeout = parse_duration(config.get("boot.timeout"), 30.0)
        self.boot_ready_at: dict[str, float] = {}
        self.boot_buffer = self.surface.copy()
        if (os.environ.get("DESK_DISPLAY_BOOT") == "1"
                or system_uptime() < parse_duration(config.get("boot.within"), 120.0)):
            self.mode = BOOT
        # Plymouth's splash already lit the panel and showed glows and the
        # wordmark: the intro carries on from there instead of from dark.
        self.boot_start_level = self.backlight.current() if self.mode == BOOT else 0.0
        self.splash_shown = self.boot_start_level > 0.0

        signal.signal(signal.SIGTERM, lambda *_: self.stop())
        signal.signal(signal.SIGINT, lambda *_: self.stop())
        startup_mark("ready")
        self.open_display(backend, caption, window_size, size)
        startup_mark("display")

    def open_display(self, backend: str, caption: str,
                     window_size: tuple[int, int], size: tuple[int, int]) -> None:
        """Open the panel or window last: on Eos Plymouth's splash holds the
        panel and keeps moving until the client says everything else is
        loaded, so the panel shows a still frame only for this step.

        The GPU turns, scales and shifts the finished frame (SDL renderer,
        GLES2 on Eos). Turning it on the CPU took 12 of 37 ms per frame on
        the Pi 4 (cProfile, 2026-11-20), copying it into the window surface
        a few more. vsync keeps frames evenly spaced on the 60 Hz panel."""
        if backend == "kmsdrm":
            signal_ready()
            wait_for_plymouth()
        pygame.display.init()
        if backend != "headless":
            from pygame._sdl2.video import Renderer, Texture, Window
            # Linear filtering when the real-size preview scales the frame.
            os.environ.setdefault("SDL_RENDER_SCALE_QUALITY", "linear")
            self.window = Window(caption, size=window_size,
                                 fullscreen=backend == "kmsdrm")
            self.renderer = Renderer(self.window, vsync=True)
            # Made from the frame surface, not as a streaming texture by
            # size: on Eos it presents faster.
            self.texture = Texture.from_surface(self.renderer, self.surface)
            # The page layer needs alpha: a Texture made by size has none
            # (XRGB, blend mode none), one made from an alpha surface has
            # ARGB and blends; update() refills it.
            self.layer_texture = Texture.from_surface(self.renderer, self.layer)
            # The glow canvas, scaled up by the GPU (linear, set above).
            self.glow_texture = Texture(self.renderer, Painter.GLOW_CANVAS, streaming=True)
        pygame.mouse.set_visible(backend == "window")

    def stop(self) -> None:
        self.running = False

    # -- state machine ------------------------------------------------------

    def is_night(self, wall: datetime) -> bool:
        t, start, end = wall.time(), self.night_start, self.night_end
        if start <= end:
            return start <= t < end
        return t >= start or t < end      # window across midnight

    def apply_settings(self) -> None:
        s = self.settings
        self.levels.update({STANDBY: s["standby"], ACTIVE: s["active"],
                            NIGHT_PEEK: s["night_peek"], FOCUS: s["focus"]})
        self.night_start = parse_clock(s["night_start"])
        self.night_end = parse_clock(s["night_end"])
        # resolve compares every frame: a change holds the running ACTIVE too.
        self.active_timeout = s["active_timeout"]
        self.high_contrast = s["contrast"] == "high"

    def transition(self, target: str, now: float) -> None:
        if target != self.mode:
            LOG.info("%s -> %s", self.mode, target)
            if target != ACTIVE and self.overlay != "busy":
                self.overlay = None       # back to standby: page and dialog close
            if target != ACTIVE:
                self.shade_drag = self.shade_settle = self.page_drag = None
            # Fade instead of cut where a cut is hard at night: into black on
            # the way to NIGHT or DARK, through the background from the peek
            # to ACTIVE. The surface still holds the last frame.
            dark = target in (NIGHT, DARK) and self.mode not in (NIGHT, DARK)
            through = self.mode == NIGHT_PEEK and target == ACTIVE
            self.mode_fade = ((now, self.fade_s, "dark" if dark else "through",
                               self.frame_copy(), self.level)
                              if self.fade_s > 0 and (dark or through) else None)
            self.mode = target
            self.entered_at = now
            if target == NIGHT_PEEK:
                self.meteors, self.meteors_until = [], None   # rolled anew, see update_meteors
            else:
                self.shower_demo, self.figure_demo = False, None
            # The brightness ramp to the new level starts now. At rest the
            # last frame may be a second old, and ramp_level would cover that
            # second in one step: a jump instead of a dim.
            self.level_at = now

    def update_meteors(self, wall: datetime) -> None:
        """Roll the night peek's shooting stars ahead for as long as it
        shows: on entering it for its length, and on for the time a tap
        adds (entered_at moves). A random schedule at tonight's rate
        (METEOR_RATE, or a shower's per SHOWER_RATES, per peek), starts
        from 2 s in until the last would end 2 s before the peek does; at
        least METEOR_GAP apart and at most METEOR_MAX within any
        peek_timeout. Its own random, not the sky's
        seed: the sky stays all night, shooting stars surprise."""
        if self.mode != NIGHT_PEEK or self.painter.meteor_s <= 0:
            return
        if self.meteors_until is None:
            evening = evening_of(wall, self.night_end)
            if self.shower_demo:
                demo = (FIGURE_DEMOS[self.figure_demo] if self.figure_demo is not None
                        else next_shower(evening))
                self.shower = (demo, SHOWER_RATES[demo.strong][0], True)
            else:
                self.shower = shower_tonight(evening)
            self.meteors_until = self.entered_at + 2.0
        span = self.painter.meteor_span(self.shower is not None)
        window = self.peek_timeout - 4.0 - span     # where a peek's stars may start
        latest = self.entered_at + self.peek_timeout - 2.0 - span
        if window <= 0 or latest <= self.meteors_until:
            return
        # Exponential waits beyond METEOR_GAP after the last start, their
        # mean shortened by it so a peek keeps its count: pushing a short
        # wait to the gap instead ticked like a metronome at a maximum.
        wait = max(window / (self.shower[1] if self.shower else METEOR_RATE) - METEOR_GAP,
                   0.1)
        radiant = self.shower_radiant(wall)
        at = self.meteors_until
        while True:
            if self.meteors:
                at = max(at, max(m.start for m in self.meteors) + METEOR_GAP)
            if (at := at + random.expovariate(1 / wait)) >= latest:
                break
            if sum(m.start > at - self.peek_timeout for m in self.meteors) < METEOR_MAX:
                self.meteors.append(Meteor(at, random.getrandbits(32), radiant))
        self.meteors_until = latest

    def peek_figure(self, wall: datetime) -> SkyFigure:
        """The night peek's constellation (night_figure), with tonight's
        shower as update_meteors rolled it on entering the peek: without
        shooting stars (animation.meteor 0) no shower, so the month's. The
        window's c instead: the months, alternating left and right, then
        the showers' maxima."""
        if self.figure_demo is not None:
            demo = FIGURE_DEMOS[self.figure_demo]
            if isinstance(demo, Shower):
                name, ra, dec = demo.sky
                return SkyFigure(name, 0, (ra, dec))
            return SkyFigure(MONTH_FIGURES[demo - 1], 1 if self.figure_demo % 2 else -1)
        return night_figure(evening_of(wall, self.night_end), self.shower)

    def shower_radiant(self, wall: datetime) -> tuple[float, float] | None:
        """Where tonight's shooting stars come from, in panel pixels: at a
        maximum with its constellation, the radiant projected with it;
        else the shower's fixed point off the frame. None: no shower."""
        if self.shower is None:
            return None
        fig = self.peek_figure(wall)
        if fig.radiant:
            return self.painter.figure_layout(fig)["radiant"]
        return self.shower[0].radiant

    def start_ripple(self, pos: tuple[int, int] | None, now: float, waking: bool) -> None:
        """A tap in the night: a ripple over the stars from where the finger
        landed (the centre for a swipe that woke the peek). Waking, it
        lights the sky; in the peek it says the tap kept it lit. A new one
        replaces a running one."""
        if self.painter.ripple_s > 0:
            p = self.painter
            self.ripple = (pos or (p.width // 2, p.height // 2), now, waking)

    def ripple_running(self, now: float) -> bool:
        """The ripple moves until its front has crossed the farthest corner
        and that corner's stars have settled: animation_fps."""
        if self.mode != NIGHT_PEEK or self.ripple is None or self.painter.ripple_s <= 0:
            return False
        p = self.painter
        (x, y), start, _ = self.ripple
        far = max(math.hypot(cx - x, cy - y) for cx in (0, p.width) for cy in (0, p.height))
        return now < start + max(far / p.RIPPLE_SPEED + p.ripple_s, p.PEEK_FADE_S)

    def meteor_flying(self, now: float) -> bool:
        """A shooting star crosses the night peek: animation_fps."""
        p = self.painter
        return self.mode == NIGHT_PEEK and any(
            m.start <= now < m.start + p.meteor_span(bool(m.radiant)) for m in self.meteors)

    @staticmethod
    def clock_synced() -> bool:
        """NTP sync as systemd-timesyncd marks it: a file test, cheap enough
        for every frame (timedatectl would stall the glow). Without timesyncd,
        e.g. a workstation with another NTP client, there is nothing to wait for."""
        sync = Path("/run/systemd/timesync")
        return (sync / "synchronized").exists() or not sync.exists()

    def boot_progress(self, now: float) -> None:
        """Note when each of BOOT_PARTS first had its data."""
        state = self.source.state
        updated = state.data.get("calendar_updated")
        ready = {
            "clock": self.clock_synced(),
            # Every configured calendar loaded once; none configured: the
            # first document says so.
            "calendar": (all(at is not None for at in updated.values()) if updated
                         else state.ever_fetched),
        }
        ready["date"] = ready["clock"]
        for part in ("climate0", "climate1", "climate2", "footer"):
            ready[part] = state.ever_fetched
        for part, ok in ready.items():
            if ok:
                self.boot_ready_at.setdefault(part, now)

    def boot_gate(self) -> float:
        """Parts turn real only once the skeleton they replace is shown."""
        return self.entered_at + (self.boot_intro_s + self.boot_reveal_s
                                  if self.boot_intro_s > 0 else 0.0)

    def reveal_share(self, part: str, now: float) -> float:
        """How far a part has turned from skeleton into the real thing, 0..1."""
        ready = self.boot_ready_at.get(part)
        if ready is None:
            return 0.0
        start = max(ready, self.boot_gate()) + BOOT_STAGGER.get(part, 0.0)
        if self.boot_reveal_s <= 0:
            return 1.0 if now >= start else 0.0
        return min(1.0, max(0.0, (now - start) / self.boot_reveal_s))

    def resolve(self, now: float, wall: datetime) -> str:
        self.night = self.is_night(wall)
        if self.forced:
            return self.forced
        if self.mode == DARK:
            return DARK                   # only a tap ends it, also past night or morning
        if self.mode == BOOT and not self.is_night(wall):
            self.boot_progress(now)
            held = now - self.entered_at
            if all(self.reveal_share(part, now) >= 1.0 for part in BOOT_PARTS):
                LOG.info("boot screen: all parts in after %.1f s", held)
                return STANDBY
            if held >= self.boot_timeout:
                LOG.warning("boot screen timed out after %.0f s, still waiting for: %s",
                            held, ", ".join(p for p in BOOT_PARTS if p not in self.boot_ready_at))
                return STANDBY
            return BOOT
        if self.is_night(wall):
            if self.mode == NIGHT_PEEK and now - self.entered_at < self.peek_timeout:
                return NIGHT_PEEK
            # Opened by a swipe in the peek (or in use when the night began):
            # held until the ACTIVE timeout after the last touch, then night.
            if self.mode == ACTIVE and now - self.last_input < self.active_timeout:
                return ACTIVE
            return NIGHT
        # At rest by day: STANDBY, or FOCUS while a focus timer runs or its
        # end waits for a tap.
        rest = FOCUS if self.focus or self.focus_done else STANDBY
        if self.mode in (NIGHT, NIGHT_PEEK, STANDBY, FOCUS):
            return rest                   # also the morning
        if self.mode == ACTIVE and now - self.last_input >= self.active_timeout:
            return rest
        return self.mode

    # -- input --------------------------------------------------------------

    def tap(self, now: float, pos: tuple[int, int] | None = None) -> None:
        if self.focus_done:
            # Ends "Focus done": on FOCUS it wakes as well, in ACTIVE (the
            # panel) it does nothing else (no button under the panel).
            self.focus_done = None
            if self.mode == ACTIVE:
                return
        if self.mode == DARK:
            # Back to the automatic mode, then woken by this tap as usual:
            # ACTIVE in the day, NIGHT_PEEK at night.
            self.transition(NIGHT if self.night else STANDBY, now)
        if self.mode == NIGHT:
            self.transition(NIGHT_PEEK, now)
            self.start_ripple(pos, now, waking=True)
        elif self.mode in (STANDBY, FOCUS):
            self.page = 0
            self.transition(ACTIVE, now)
        elif self.mode == NIGHT_PEEK:
            self.entered_at = now         # stays lit while being looked at
            self.start_ripple(pos, now, waking=False)
        elif self.mode == ACTIVE and pos is not None:
            self.press(pos, now)

    def press(self, pos: tuple[int, int], now: float) -> None:
        """A tap in ACTIVE: whatever the last frame drew there (Painter.hits),
        else nothing but the reset timeout. A tap beside the power or focus
        dialog cancels it, any tap slides the notification centre out; the
        other detail overlays close by their close icon only. None while the
        shade slides: it would start a fade on top."""
        if self.shade_settle is not None:
            return
        for rect, action in reversed(self.painter.hits):
            if rect.collidepoint(pos):
                self.act(action, now)
                return
        if self.overlay in ("notifications", "power", "confirm", "failed", "focus"):
            self.open_overlay(None, now)

    def open_overlay(self, overlay: str | None, now: float, fade: bool = True) -> None:
        """fade False: at once, the shade has already slid in."""
        if (fade and self.shade_s > 0 and self.mode == ACTIVE
                and self.shade_drag is None and self.shade_settle is None
                and (self.overlay, overlay) in ((None, "notifications"),
                                                ("notifications", None))):
            # A tap on the pill, the footer or the banner, or beside the
            # open centre: the shade slides as if pulled.
            opening = overlay is not None
            self.start_shade(opening)
            self.settle_shade(self.painter.shade_bottom if opening else 0.0, now)
            return
        if fade and overlay != self.overlay and self.mode == ACTIVE:
            # The dialog fades in over the page and grows a little; anything
            # else fades the old frame out over the new one, over
            # animation.open for a page opening (growing out of the tapped
            # card was too restless, 2026-11-25), animation.close otherwise.
            # The surface still holds the last frame: the one to leave.
            if overlay in ("power", "focus") and self.overlay is None:
                style, span = "dialog", self.dialog_s
            elif overlay in (*DETAILS, "options"):
                style, span = "fade", self.open_s
            else:
                style, span = "fade", self.close_s
            self.reveal = (now, span, style, self.frame_copy()) if span > 0 else None
        self.overlay, self.overlay_at = overlay, now
        if overlay == "focus":
            self.focus_pick = self.focus_last     # a cancelled change is forgotten
        if overlay == "notifications":
            # Opening marks the feed read; the dots keep showing what was new.
            self.feed_new_after, self.feed_read_at = self.feed_read_at, time.time()
            self.feed_scroll, self.feed_glide = 0.0, None      # on the newest entries
            try:
                write_atomic(FEED_READ_PATH, f"{self.feed_read_at:.0f}\n")
            except OSError as exc:
                LOG.warning("feed read marker not saved: %s", exc)

    # -- dragging: notification shade and pages -----------------------------

    def track_drag(self, pos: tuple[int, int], now: float) -> None:
        """Where a dragging finger was over the last 0.1 s, for a flick."""
        self.drag_track = [p for p in self.drag_track if now - p[0] < 0.1]
        self.drag_track.append((now, *pos))
        self.last_input = now             # a slow drag must not time ACTIVE out

    def drag_speed(self, pos: tuple[int, int] | None, now: float) -> tuple[float, float]:
        """The finger's speed (x, y) in px/s as it lifts at pos (None: its
        lift got lost), 0 for a finger that stood still at the end."""
        if pos is not None:
            self.drag_track.append((now, *pos))
        (t0, x0, y0), (t1, x1, y1) = self.drag_track[0], self.drag_track[-1]
        if t1 - t0 <= 0.01:
            return 0.0, 0.0
        return (x1 - x0) / (t1 - t0), (y1 - y0) / (t1 - t0)

    def drag_page(self, pos: tuple[int, int], now: float) -> None:
        """A finger moving sideways in ACTIVE drags the page, the neighbour
        it uncovers coming in beside it (pages wrap around). Not while a
        slide still runs: that swipe ends as before (swipe)."""
        (x0, y0), _ = self.touch_start
        dx, dy = pos[0] - x0, pos[1] - y0
        if self.page_drag is None:
            if (abs(dx) < PAGE_SLOP_PX or abs(dx) < 1.5 * abs(dy)
                    or self.mode != ACTIVE or self.overlay or self.focus_done
                    or self.slide is not None or self.shade_drag is not None
                    or self.shade_settle is not None):
                return
            self.page_drag = x0
            self.drag_track = []
        width = self.painter.width
        self.page_dx = float(max(-width, min(width, pos[0] - self.page_drag)))
        self.track_drag(pos, now)

    def release_page(self, pos: tuple[int, int] | None, now: float) -> None:
        """The finger lifts (pos None: its lift got lost): on to the
        neighbour after a flick that way or past a third of the width,
        else back; the rest of the way slides as a swipe would."""
        self.page_drag = None
        speed, dx = self.drag_speed(pos, now)[0], self.page_dx
        if dx == 0:
            return
        direction = -1 if dx > 0 else 1   # as in swipe: the page from the right is next
        share = abs(dx) / self.painter.width
        if abs(speed) >= FLICK_PX_S:
            onward = (speed > 0) == (dx > 0)
        else:
            onward = share >= 1 / 3
        pages = self.pages()
        neighbour = (self.page + direction) % len(pages)
        if onward:
            outgoing, self.page = pages[self.page], neighbour
            self.slide = (now, direction, outgoing, share) if self.slide_s > 0 else None
        elif self.slide_s > 0:
            # Back: the neighbour leaves the way it came, the page returns.
            self.slide = (now, -direction, pages[neighbour], 1 - share)

    def pages(self) -> tuple[str, ...]:
        """The ACTIVE pages (State.pages). When one comes or goes, self.page
        follows the page shown, so nobody is moved to another page by an
        alert or a print; whoever is on the one that went lands on home."""
        pages = self.source.state.pages()
        if pages != self.pages_shown:
            shown = (self.pages_shown[self.page]
                     if self.page < len(self.pages_shown) else None)
            self.page = pages.index(shown) if shown in pages else 0
            self.pages_shown = pages
        return pages

    def page_motion(self, now: float, pages: tuple[str, ...],
                    page: str) -> tuple[str, str, int, float] | None:
        """(outgoing, incoming, direction, share of the way) while pages
        move, with the finger or on their own; None at rest."""
        if self.page_drag is not None:
            if self.page_dx == 0:
                return None
            direction = -1 if self.page_dx > 0 else 1
            return (page, pages[(self.page + direction) % len(pages)], direction,
                    abs(self.page_dx) / self.painter.width)
        if self.slide is None:
            return None
        start, direction, outgoing, done = self.slide
        span = self.slide_s * (1 - done)
        t = min(1.0, (now - start) / span) if span > 0 else 1.0
        e = 1 - (1 - t) ** 3                    # ease-out: fast start, soft landing
        return outgoing, page, direction, done + (1 - done) * e

    # -- notification shade -------------------------------------------------

    def start_shade(self, opening: bool) -> None:
        """The shade starts to move, from closed or from the open centre,
        which gives way to the page beneath. Its teal dots mark what the
        centre would mark: opening, what came since it was last opened
        (it is marked read only once fully open). It opens on the newest
        entries; closing, it takes the list along as scrolled."""
        self.shade_new_after = self.feed_read_at if opening else self.feed_new_after
        if opening:
            self.feed_scroll = 0.0
        self.shade_fresh = True
        self.shade_edge = 0.0 if opening else float(self.painter.shade_bottom)
        self.drag_track = []
        if not opening:
            self.overlay = None

    def drag_shade(self, pos: tuple[int, int], now: float) -> None:
        """A finger moving: starts a pull down from the top (STANDBY, or
        ACTIVE without an overlay) or up on the open centre (from below its
        list, or anywhere while the list fits: else it scrolls, drag_feed),
        and moves the shade's edge with it from there."""
        (x0, y0), _ = self.touch_start
        dx, dy = pos[0] - x0, pos[1] - y0
        if self.shade_drag is None:
            if (abs(dy) < PULL_SLOP_PX or abs(dy) < 1.5 * abs(dx)
                    or self.shade_settle is not None or self.focus_done
                    or self.page_drag is not None or self.feed_drag is not None):
                return
            opening = (dy > 0 and y0 < PULL_ZONE_PX
                       and (self.mode == STANDBY
                            or (self.mode == ACTIVE and self.overlay is None)))
            closing = (dy < 0 and self.mode == ACTIVE and self.overlay == "notifications"
                       and (y0 >= self.painter.content_bottom
                            or not self.painter.feed_max_scroll))
            if not (opening or closing):
                return
            if self.mode == STANDBY:
                self.page = 0
                self.transition(ACTIVE, now)
            self.start_shade(opening)
            self.shade_drag = (self.shade_edge, y0)
        start, y_start = self.shade_drag
        bottom = self.painter.shade_bottom
        self.shade_edge = float(min(bottom, max(0, start + pos[1] - y_start)))
        self.track_drag(pos, now)

    def release_shade(self, pos: tuple[int, int] | None, now: float) -> None:
        """The finger lifts (pos None: its lift got lost): the shade goes
        on the way a flick sent it, else open once past a third of the way
        (pulled down) or still past two thirds (pushed up)."""
        start, _ = self.shade_drag
        self.shade_drag = None
        speed = self.drag_speed(pos, now)[1]
        bottom = self.painter.shade_bottom
        if abs(speed) >= FLICK_PX_S:
            opening = speed > 0
        else:
            opening = self.shade_edge > bottom * (1 / 3 if start == 0 else 2 / 3)
        self.settle_shade(bottom if opening else 0.0, now)

    def settle_shade(self, target: float, now: float) -> None:
        """The rest of the way on its own, easing out like a page slide; the
        whole way takes animation.shade."""
        bottom = self.painter.shade_bottom
        span = self.shade_s * abs(target - self.shade_edge) / bottom
        self.shade_settle = (now, self.shade_edge, target, span)
        self.update_shade(now)

    def update_shade(self, now: float) -> None:
        """Ends a settle that arrived: open, the centre takes over."""
        if self.shade_settle is None:
            return
        start, _, target, span = self.shade_settle
        if now - start < span:
            return
        self.shade_settle = None
        self.shade_edge = target
        if target > 0:
            self.open_overlay("notifications", now, fade=False)

    def shade_at(self, now: float) -> float | None:
        """The shade's lower edge now, None while it is not moving."""
        if self.shade_drag is not None:
            return self.shade_edge
        if self.shade_settle is None:
            return None
        start, source, target, span = self.shade_settle
        t = min(1.0, (now - start) / span) if span > 0 else 1.0
        e = 1 - (1 - t) ** 3                    # ease-out: fast start, soft landing
        return source + (target - source) * e

    # -- notification list ----------------------------------------------------

    def drag_feed(self, pos: tuple[int, int], now: float) -> None:
        """A finger moving up or down on the open centre or a column list
        scrolls it (not from below it, see drag_shade); past either end the list
        follows a third of the way, at most SCROLL_STRETCH_PX. The drag
        starts where the finger is once it counts as one, so the list does
        not jump by the slop."""
        (x0, y0), _ = self.touch_start
        dx, dy = pos[0] - x0, pos[1] - y0
        bottom = self.painter.feed_max_scroll
        if self.feed_drag is None:
            if (abs(dy) < PULL_SLOP_PX or abs(dy) < 1.5 * abs(dx)
                    or self.mode != ACTIVE or self.overlay not in SCROLLS
                    or y0 >= self.painter.content_bottom or not bottom
                    or self.shade_drag is not None or self.shade_settle is not None):
                return
            # Caught while springing back: the finger's way that stretch
            # stands for, so the list does not jump.
            start = self.feed_scroll
            start += 2 * min(0.0, start) + 2 * max(0.0, start - bottom)
            self.feed_drag = (start, pos[1])
            self.drag_track = []
        start, y_start = self.feed_drag
        raw = start - (pos[1] - y_start)
        past = min(0.0, raw) + max(0.0, raw - bottom)
        stretch = math.copysign(min(SCROLL_STRETCH_PX, abs(past) / 3), past)
        self.feed_scroll = min(float(bottom), max(0.0, raw)) + stretch
        self.track_drag(pos, now)

    def release_feed(self, pos: tuple[int, int] | None, now: float) -> None:
        """The finger lifts (pos None: its lift got lost). Only its last
        0.1 s count: track_drag drops older points on a move only, and a
        finger resting before it lifts must not flick."""
        self.feed_drag = None
        self.drag_track = [p for p in self.drag_track if now - p[0] < 0.1]
        self.settle_feed(self.drag_speed(pos, now)[1] if self.drag_track else 0.0, now)

    def settle_feed(self, speed: float, now: float) -> None:
        """Let go at speed (px/s, up negative): past an end the list springs
        back; a flick glides on as far as speed times SCROLL_GLIDE_S,
        easing out from the finger's speed, and stops at the ends."""
        bottom = float(self.painter.feed_max_scroll)
        here = self.feed_scroll
        if not 0.0 <= here <= bottom:
            self.feed_glide = (now, here, min(bottom, max(0.0, here)), SCROLL_BACK_S)
        elif abs(speed) >= SCROLL_FLICK_PX_S:
            target = min(bottom, max(0.0, here - speed * SCROLL_GLIDE_S))
            if target != here:
                # The ease-out's cubic starts at 3 times the mean speed.
                self.feed_glide = (now, here, target, 3 * abs(target - here) / abs(speed))

    def update_feed(self, now: float) -> None:
        """The list glides on; at rest it stays within its ends, also when
        entries dropped out under it."""
        if self.feed_glide is not None:
            start, source, target, span = self.feed_glide
            t = min(1.0, (now - start) / span)
            self.feed_scroll = source + (target - source) * (1 - (1 - t) ** 3)
            if t >= 1.0:
                self.feed_glide = None
        elif self.feed_drag is None:
            self.feed_scroll = min(float(self.painter.feed_max_scroll),
                                   max(0.0, self.feed_scroll))

    def update_pill(self, now: float) -> None:
        """While a feed entry is unread, by day, on STANDBY and on the plain
        ACTIVE pages: the first one makes the pill grow wide, then pulse;
        a newer one makes it pulse at once, and every animation.pill_repeat
        it pulses again. Elsewhere (night, DARK, FOCUS, a detail page) it
        waits and catches up once the pill shows again. The entries there
        at start-up (a deploy restarts the client) start wide and only
        repeat; opening the centre ends it."""
        state = self.source.state
        if not state.ever_fetched:
            return
        newest = max((item.get("at", 0) for item in state.feed), default=0.0)
        unread = newest > self.feed_read_at
        if self.feed_seen is None:
            self.feed_seen = newest
            self.pill_wide = unread
            self.pill_next = now + self.pill_repeat_s
        elif newest > self.feed_seen:
            self.feed_seen = newest
            # A pulse or growth running now covers it.
            self.pill_due = self.pill_pulse is None and self.pill_grow is None
        if not unread:
            self.pill_pulse = self.pill_grow = None
            self.pill_wide = self.pill_due = False
            return
        if self.pill_grow is not None and now - self.pill_grow >= PILL_GROW_S:
            self.pill_grow, self.pill_wide = None, True
            self.pill_pulse, self.pill_next = now, now + self.pill_repeat_s
        if (self.pill_pulse is not None
                and now - self.pill_pulse >= PILL_PULSES * PILL_PULSE_S):
            self.pill_pulse = None
        shown = (not self.night
                 and (self.mode == STANDBY
                      or (self.mode == ACTIVE and not self.overlay
                          and not self.focus_done)))
        if not shown or self.pill_pulse is not None or self.pill_grow is not None:
            return
        if not self.pill_wide:
            self.pill_grow, self.pill_due = now, False
        elif self.pill_due or (self.pill_repeat_s > 0 and now >= self.pill_next):
            self.pill_pulse, self.pill_due = now, False
            self.pill_next = now + self.pill_repeat_s

    def frame_copy(self) -> pygame.Surface:
        """The frame last shown as one image, for a fade (compose_reveal
        works on whole frames): a layered one gets its glow put in on the
        CPU, once."""
        if not self.layered:
            return self.surface.copy()
        frame = self.surface.copy()
        pygame.transform.smoothscale(self.painter.glow_canvas(), frame.get_size(), frame)
        frame.blit(self.layer, (0, 0))
        return frame

    def shade_pane(self, area: pygame.Rect, strength: float = 1.0) -> None:
        """The notification centre's ground over area: bg at
        Painter.SHADE_TINT (times strength), so the live glow shows through
        faintly and the page beneath not at all; plain bg without a glow
        (night, display.active_glow 0)."""
        p = self.painter
        alpha = round(p.SHADE_TINT * strength)
        if not p.see_through:
            p.s.fill(p.t.bg, area)
        elif p.layered:
            p.s.fill((*p.t.bg, alpha), area)    # the GPU blends it over the glow
        else:
            # The glow is in the frame (no renderer: --snapshot): back over
            # the page beneath, then the tint.
            glow = pygame.transform.smoothscale(p.glow_canvas(), (p.width, p.height))
            p.s.blit(glow, area.topleft, area)
            tint = pygame.Surface(area.size)
            tint.fill(p.t.bg)
            tint.set_alpha(alpha)
            p.s.blit(tint, area.topleft)

    def act(self, action: tuple, now: float) -> None:
        kind = action[0]
        if kind == "open":
            self.open_overlay(action[1], now)
        elif kind == "host":
            self.painter.detail_host = action[1]
            self.source.request_host_history(action[1])
            self.open_overlay("host", now)
        elif kind == "view":
            self.show_view(action[2], now)
        elif kind == "column":
            self.painter.detail_column = action[1]
            self.feed_scroll, self.feed_glide = 0.0, None      # from the top
            self.open_overlay("column", now)
        elif kind == "issue":
            self.painter.detail_issue = action[1]
            self.issue_from_column = action[2]
            self.open_overlay("issue", now)
        elif kind == "close":
            self.open_overlay(None, now)
        elif kind == "sync":
            self.source.sync_calendars()
            self.sync_at = now
        elif kind == "dark":
            self.transition(DARK, now)
        elif kind in ("step", "set"):
            key = action[1]
            value = (step_setting(key, self.settings[key], action[2]) if kind == "step"
                     else action[2])
            self.change_settings({key: value}, now)
            if key in SETTING_LEVELS:
                # Show the level for a moment, even the standby one while active.
                self.preview = (value, now + 2.0)
        elif kind == "reset":
            self.change_settings(dict(self.defaults), now)
        elif kind == "choose":
            self.power_action = action[1]
            self.open_overlay("confirm", now)
        elif kind == "confirm":
            self.open_overlay("busy", now)
            self.power_request = self.power_action
        elif kind == "focus_step":
            self.focus_pick = step_focus(self.focus_pick, action[2])
            self.overlay_at = now         # stepping keeps the dialog open
        elif kind == "focus_start":
            self.focus = (now, now + self.focus_pick)
            self.focus_resume = None      # a new timer replaces one not yet resumed
            LOG.info("focus timer: %s started", duration_label(self.focus_pick))
            started = time.time()
            try:
                write_atomic(FOCUS_RUNNING_PATH,
                             f"{started:.0f} {started + self.focus_pick:.0f}\n")
            except OSError as exc:
                LOG.warning("running focus timer not saved: %s", exc)
            if self.focus_pick != self.focus_last:
                self.focus_last = self.focus_pick
                try:
                    write_atomic(FOCUS_LAST_PATH, f"{self.focus_last:.0f}\n")
                except OSError as exc:
                    LOG.warning("focus duration not saved: %s", exc)
            self.open_overlay(None, now)
        elif kind == "focus_stop":
            LOG.info("focus timer: stopped with %s left",
                     duration_label(self.focus[1] - now) if self.focus else "nothing")
            self.focus = None
            self.forget_focus()
            self.open_overlay(None, now)

    @staticmethod
    def forget_focus() -> None:
        try:
            FOCUS_RUNNING_PATH.unlink(missing_ok=True)
        except OSError as exc:
            LOG.warning("cannot remove %s: %s", FOCUS_RUNNING_PATH, exc)

    def update_focus(self, now: float, wall: datetime) -> None:
        """Resume a timer kept from before a restart; end one that ran out.
        By day the backlight pulses and "Focus done" holds until a tap; at
        night (also an ACTIVE opened from the peek) and while DARK it ends
        without light."""
        # Only on a synced clock: after a boot the Pi starts at the time it
        # last saved, which would stretch the time left.
        if self.focus_resume and self.clock_synced():
            start_s, end_s = self.focus_resume
            self.focus_resume = None
            since = time.time()
            if end_s > since:
                self.focus = (now - (since - start_s), now + (end_s - since))
                LOG.info("focus timer: resumed, %s of %s left", duration_label(end_s - since),
                         duration_label(end_s - start_s))
            else:
                LOG.info("focus timer: %s ran out while the client was down",
                         duration_label(end_s - start_s))
                self.forget_focus()
        quiet = self.night or self.mode in (NIGHT, NIGHT_PEEK, DARK)
        if self.focus and now >= self.focus[1]:
            start, end = self.focus
            self.focus = None
            self.forget_focus()
            LOG.info("focus timer: %s done%s", duration_label(end - start),
                     ", quietly (night or dark)" if quiet else "")
            if not quiet:
                # FOCUS stays and shows the end (Painter.focus_finished); in
                # ACTIVE a panel shows over the page.
                self.focus_done = (now, end - start, wall)
                if self.overlay and self.overlay != "busy":
                    self.open_overlay(None, now)
        if quiet:
            self.focus_done = None        # the night began before anyone tapped

    def focus_conflict(self, state: State, wall: datetime, end: datetime) -> str | None:
        """What a focus timer ending at `end` runs into, as "13:00 Design
        review": the first timed event of focus.calendars starting before
        the end, else the start of the night."""
        night = datetime.combine(wall.date(), self.night_start)
        if night <= wall:
            night += timedelta(days=1)
        event = state.first_timed(wall, min(end, night), self.focus_calendars)
        if event:
            return f"{event[0]:%H:%M} {event[2].get('title') or 'Event'}"
        if end > night:
            return f"{night:%H:%M} Night begins"
        return None

    def focus_pulsing(self, now: float) -> bool:
        return (self.focus_done is not None and self.mode in (FOCUS, ACTIVE)
                and now - self.focus_done[0] < FOCUS_PULSES * FOCUS_PULSE_S)

    def change_settings(self, values: dict, now: float) -> None:
        self.settings.update(values)
        self.apply_settings()
        save_settings(SETTINGS_PATH, self.settings, self.defaults)
        self.saved_at = now

    def expire_overlay(self, now: float) -> None:
        """The power and focus dialogs cancel themselves after 10 s without a tap."""
        if (self.overlay in ("power", "confirm", "failed", "focus")
                and now - self.overlay_at > 10.0):
            self.open_overlay(None, now)

    def run_power(self, action: str) -> None:
        """systemctl reboot/poweroff; polkit lets the group eos-power
        (eos/polkit/). Only on the panel: a workstation preview must never
        shut down the workstation."""
        self.power_request = None
        command = ["systemctl", "reboot" if action == "restart" else "poweroff"]
        if self.backend != "kmsdrm":
            error = f"Only on Eos (would run: {' '.join(command)})"
        else:
            LOG.info("power dialog: %s", " ".join(command))
            try:
                result = subprocess.run(command, capture_output=True, text=True,
                                        timeout=15, check=False)
            except (OSError, subprocess.SubprocessError) as exc:
                error = str(exc)
            else:
                if result.returncode == 0:
                    return                # systemd stops this client shortly
                lines = result.stderr.strip().splitlines()
                error = lines[-1] if lines else f"exit code {result.returncode}"
        LOG.error("power dialog: %s failed: %s", action, error)
        self.power_error = error
        self.open_overlay("failed", time.monotonic())

    def swipe(self, direction: int, now: float) -> None:
        if self.mode == ACTIVE and self.focus_done:
            self.focus_done = None        # closes "Focus done", like a tap
            return
        pair = (self.source.state.views(self.overlay, self.painter.detail_host)
                if self.mode == ACTIVE else None)
        if pair:
            # Two views: either way goes to the other one, as pages wrap.
            # Never to another host.
            self.show_view(pair[1 - pair.index(self.overlay)], now, direction)
            return
        if self.mode == ACTIVE and self.overlay:
            return                        # no paging under the options or a dialog
        if self.mode == NIGHT_PEEK:
            # The way to options and pages at night; a tap only keeps the
            # peek lit, so looking at the clock never opens them.
            self.page = 0
            self.transition(ACTIVE, now)
        elif self.mode == ACTIVE:
            pages = self.pages()
            if self.slide_s > 0:
                # Drawn anew every frame of the slide, over the background
                # as it stands (compose_page).
                self.slide = (now, direction, pages[self.page], 0.0)
            self.page = (self.page + direction) % len(pages)
        else:
            self.tap(now)                 # a swipe wakes like a tap

    def show_view(self, view: str, now: float, direction: int | None = None) -> None:
        """An overlay with a network view changes to its other view (VIEWS)
        with the page slide, from the side the swipe or the switch's order
        gives; switch and close icon stay put (draw_screen)."""
        pair = next((pair for pair in VIEWS if self.overlay in pair), None)
        if view == self.overlay or pair is None or view not in pair:
            return
        if direction is None:
            direction = 1 if pair.index(view) > pair.index(self.overlay) else -1
        if self.slide_s > 0:
            self.slide = (now, direction, self.overlay, 0.0)
        self.overlay = view

    def handle_events(self, now: float) -> bool:
        """Apply pending input; True if there was any, so the frame redraws."""
        events = pygame.event.get()
        for event in events:
            if event.type == pygame.QUIT:
                self.stop()
            elif event.type in (pygame.MOUSEBUTTONDOWN, pygame.FINGERDOWN):
                pointer = self._pointer(event)
                if pointer is None:
                    continue
                if (self.touch_start is not None
                        and now - self.touch_start[1] < TOUCH_LOST_S):
                    continue              # another finger while one is down
                if now - self.last_touch < self.touch_debounce:
                    continue
                self.last_touch = now
                if self.shade_drag is not None:
                    self.release_shade(None, now)   # the last finger's lift got lost
                if self.page_drag is not None:
                    self.release_page(None, now)
                if self.feed_drag is not None:
                    self.release_feed(None, now)
                # A finger landing on the gliding list stops it there, as
                # on a phone; lifted without a drag, it was no tap.
                self.feed_caught = self.feed_glide is not None
                self.feed_glide = None
                self.pointer = pointer
                self.touch_start = (self._event_pos(event), now)
                # Feedback where the finger lands, at once; never at night,
                # where it would be the light the room should not get.
                if (self.touch_s > 0 and self.mode in (STANDBY, ACTIVE, FOCUS)
                        and not self.night):
                    self.glow_at = self.trail_from = self.touch_start
                    self.glow_strength = 1.0
            elif event.type in (pygame.MOUSEMOTION, pygame.FINGERMOTION):
                if self.touch_start is not None and self._pointer(event) == self.pointer:
                    self.drag_shade(self._event_pos(event), now)
                    self.drag_feed(self._event_pos(event), now)
                    self.drag_page(self._event_pos(event), now)
                if self.trail_from is not None and self._pointer(event) == self.pointer:
                    pos = self._event_pos(event)
                    self.extend_trail(pos, now)
                    # The landing glow gives way to the trail as the finger
                    # leaves: gone after swipe_px, so a swipe shows no lit
                    # spot where it began; a tap that drifts a little keeps it.
                    (x, y), _ = self.touch_start
                    away = math.hypot(pos[0] - x, pos[1] - y) / self.swipe_px
                    self.glow_strength = min(self.glow_strength, max(0.0, 1.0 - away))
            elif event.type in (pygame.MOUSEBUTTONUP, pygame.FINGERUP):
                if self.touch_start is None or self._pointer(event) != self.pointer:
                    continue
                start, _ = self.touch_start
                self.touch_start = self.trail_from = self.pointer = None
                self.last_input = now
                self.forced = None
                dx = self._event_pos(event)[0] - start[0]
                if self.shade_drag is not None:
                    # A pull ends with the shade, never as a swipe or tap.
                    self.release_shade(self._event_pos(event), now)
                elif self.page_drag is not None:
                    # A drag ends with the page, never as a tap.
                    self.release_page(self._event_pos(event), now)
                elif self.feed_drag is not None:
                    self.release_feed(self._event_pos(event), now)
                elif self.feed_caught:
                    self.settle_feed(0.0, now)    # back within the ends, if past one
                elif abs(dx) >= self.swipe_px:
                    # Swipe left means "forward": the next page comes in from
                    # the right, following the finger.
                    self.swipe(-1 if dx > 0 else 1, now)
                else:
                    # Where the finger went down: a tap that drifts a little
                    # still hits the button it started on.
                    self.tap(now, start)
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_q:
                    self.stop()
                elif event.key == pygame.K_0:
                    self.forced = None
                elif event.key == pygame.K_m and event.mod & pygame.KMOD_SHIFT:
                    # A shower peek at its maximum: tonight's shower, else
                    # the next one.
                    self.shower_demo, self.figure_demo = True, None
                    self.forced = NIGHT_PEEK
                    if self.mode == NIGHT_PEEK:
                        self.entered_at = now
                        self.meteors, self.meteors_until = [], None
                    else:
                        self.transition(NIGHT_PEEK, now)
                elif event.key == pygame.K_m and self.mode == NIGHT_PEEK:
                    self.meteors.append(Meteor(now, random.getrandbits(32)))
                elif event.key == pygame.K_c:
                    # The next constellation (FIGURE_DEMOS) in a night peek:
                    # a month's, or a shower's maximum with its shooting stars.
                    self.figure_demo = (0 if self.figure_demo is None
                                        else (self.figure_demo + 1) % len(FIGURE_DEMOS))
                    self.shower_demo = isinstance(FIGURE_DEMOS[self.figure_demo], Shower)
                    self.forced = NIGHT_PEEK
                    if self.mode == NIGHT_PEEK:
                        self.entered_at = now
                        self.meteors, self.meteors_until = [], None
                    else:
                        self.transition(NIGHT_PEEK, now)
                mapping = {pygame.K_1: STANDBY, pygame.K_2: ACTIVE,
                           pygame.K_3: NIGHT, pygame.K_4: NIGHT_PEEK}
                if event.key in mapping:
                    self.forced = mapping[event.key]
                    self.transition(self.forced, now)
        return bool(events)

    @staticmethod
    def _pointer(event) -> tuple | None:
        """The finger or mouse an input event belongs to. None for the mouse
        events SDL makes from touch (touch=True): the finger's own events
        come too, and the made-up ones only follow whichever finger SDL
        picked."""
        if event.type in (pygame.FINGERDOWN, pygame.FINGERMOTION, pygame.FINGERUP):
            return ("finger", event.touch_id, event.finger_id)
        if getattr(event, "touch", False):
            return None
        return ("mouse",)

    def extend_trail(self, pos: tuple[int, int], now: float) -> None:
        """Fill the way from the last point (at first where the finger
        landed) to pos with trail points TRAIL_SPACING apart, so a fast
        swipe leaves a line and not a row of dots. Their times spread over
        the last frame at most: a finger resting first adds no age."""
        (x, y), last_at = self.trail_from
        dx, dy = pos[0] - x, pos[1] - y
        distance = math.hypot(dx, dy)
        steps = int(distance // Painter.TRAIL_SPACING)
        if steps == 0:
            return                        # the rest counts towards the next point
        begin = max(last_at, now - 1 / GLOW_FPS)
        for i in range(1, steps + 1):
            share = i * Painter.TRAIL_SPACING / distance
            point = (round(x + dx * share), round(y + dy * share))
            self.trail.append((point, begin + (now - begin) * i / steps))
        self.trail_from = self.trail[-1]

    def _event_pos(self, event) -> tuple[int, int]:
        """Event position in landscape panel pixels. FINGER events carry
        coordinates normalised to the window, mouse events window pixels;
        both are undone for rotation, real-size scaling and the shift."""
        win_w, win_h = self.window.size
        if hasattr(event, "pos"):
            u, v = event.pos[0] / win_w, event.pos[1] / win_h
        else:
            u, v = getattr(event, "x", 0.5), getattr(event, "y", 0.5)
        # Inverse of pygame.transform.rotate (counter-clockwise by `rotate`).
        x, y = {0: (u, v), 90: (1 - v, u), 180: (1 - u, 1 - v),
                270: (v, 1 - u)}[self.rotate]
        width, height = self.surface.get_size()
        ox, oy = self.shift
        return (min(width - 1, max(0, int(x * width) - ox)),
                min(height - 1, max(0, int(y * height) - oy)))

    def present(self, page: bool = True) -> None:
        """Upload the landscape frame; the GPU turns it for the portrait
        panel, scales it for the real-size preview and shifts it. Layered:
        the glow canvas, scaled up, then the page layer over it, uploaded
        only with page (a glow-only frame, see run, reuses the last)."""
        if self.renderer is None:
            return
        # Below the panel's darkest lit level the GPU dims the frame for the
        # rest (Backlight.frame_share). Pixel values are gamma-encoded: a
        # value scaled by k lets through about k ** 2.2 of the light.
        k = self.frame_share ** (1 / 2.2)
        if self.layered:
            self.glow_texture.update(self.painter.glow_canvas())
            if page:
                self.layer_texture.update(self.layer)
            # The window's emulated backlight: shade() would turn the
            # layer's transparent pixels opaque, so both textures are
            # dimmed instead.
            v = round(255 * self.layer_visible * k)
            layers = (self.glow_texture, self.layer_texture)
        else:
            self.texture.update(self.surface)
            v = round(255 * k)
            layers = (self.texture,)
        for texture in layers:
            texture.color = (v, v, v)
        win_w, win_h = self.window.size
        dst_w, dst_h = (win_h, win_w) if self.rotate in (90, 270) else (win_w, win_h)
        scale = dst_w / self.surface.get_width()
        ox, oy = self.shift
        # The landscape offset as it lands in the window after the turn
        # (same mapping as _event_pos, forwards).
        sx, sy = {0: (ox, oy), 90: (oy, -ox), 180: (-ox, -oy),
                  270: (-oy, ox)}[self.rotate]
        dst = pygame.Rect(round((win_w - dst_w) / 2 + sx * scale),
                          round((win_h - dst_h) / 2 + sy * scale), dst_w, dst_h)
        # The strip the shift uncovers takes the frame's background.
        bg = (0, 0, 0) if self.mode in (NIGHT, DARK) else self.painter.t.bg
        self.renderer.draw_color = pygame.Color(*(round(c * k) for c in bg[:3]))
        self.renderer.clear()
        # SDL turns clockwise, pygame.transform.rotate counter-clockwise.
        for texture in layers:
            texture.draw(dstrect=dst, angle=-self.rotate)
        self.renderer.present()

    # -- rendering ----------------------------------------------------------

    def render(self, now: float, wall: datetime) -> None:
        state = self.source.state
        state_age = now - state.fetched_at if state.ever_fetched else 0.0
        sync = state.calendar_sync()
        wlan = self.wlan_probe()
        self.wlan_arcs = wlan_arcs(wlan, self.wlan_arcs)
        frame = Frame(
            wall=wall,
            now=now,
            state_age=state_age,
            stale_after=self.stale_after,
            calendar_stale_after=self.calendar_stale_after,
            climate_stale_after=self.climate_stale_after,
            heating_stale_after=self.heating_stale_after,
            co2_warning=self.co2_warning,
            co2_critical=self.co2_critical,
            night=(self.night_start, self.night_end),
            feed_read_at=self.feed_read_at,
            feed_new_after=self.feed_new_after,
            feed_scroll=self.feed_scroll,
            feed_days=self.feed_days,
            focus=(self.focus[1] - now, self.focus[1] - self.focus[0]) if self.focus else None,
            clock_tap=(self.mode == ACTIVE and not self.overlay and not self.night
                       and not self.focus_done),
            calendar_sync=("syncing" if sync.get("running") or now - self.sync_at < SYNC_SHOWN_S
                           else "failed" if sync.get("failed") else None),
            wlan=wlan,
            wlan_arcs=self.wlan_arcs,
            gitea_stale_after=self.gitea_stale_after,
            meteors=tuple(self.meteors) if self.mode == NIGHT_PEEK else (),
            shower_hint=(f"{self.shower[0].name} tonight"
                         if self.mode == NIGHT_PEEK and self.shower and self.shower[2]
                         else None),
            figure=self.peek_figure(wall) if self.mode == NIGHT_PEEK else None,
            ripple=self.ripple if self.mode == NIGHT_PEEK else None,
            due_days=self.due_days,
            progress_column=self.progress_column,
            done_column=self.done_column,
        )
        p = self.painter
        p.hits.clear()                    # this frame's tap targets, see press()
        self.shift = shift_offset(int(wall.timestamp() // 60), self.shift_px)
        # The light theme is for reading ACTIVE in a bright room; standby,
        # boot, the power screen and ACTIVE at night stay dark, the night
        # peek is amber. Standby and the focus screen take the light
        # theme's accent, touch glow and (darker) dawn glows, and so does
        # the boot screen, which builds the standby screen.
        light = (self.mode == ACTIVE and self.overlay != "busy" and not self.night
                 and self.settings["theme"] == "light")
        berry = (self.mode in (STANDBY, FOCUS, BOOT) and not self.night
                 and self.settings["theme"] == "light")
        palette = ("light" if light else "light_standby" if berry
                   else "night" if self.mode == NIGHT_PEEK else "dark")
        if self.mode == STANDBY and self.high_contrast:
            palette += "_high"            # standby contrast "high", see Theme
        p.t.use(palette)
        # Layered the page goes onto the transparent layer, the glow into
        # its canvas only (present puts them together).
        self.layered = p.layered = self.glow_layer() > 0
        p.s = self.layer if self.layered else self.surface
        if self.layered:
            self.layer.fill((0, 0, 0, 0))
        p.see_through = self.glow_behind()
        if p.see_through:
            p.glow_field(now, self.active_glow)
        elif not self.layered:
            self.surface.fill(p.t.bg if self.mode not in (NIGHT, DARK) else (0, 0, 0))
        if self.slide and (self.mode != ACTIVE
                           or now - self.slide[0] >= self.slide_s * (1 - self.slide[3])):
            self.slide = None
        self.draw_screen(now, state, frame)
        level = self.ramp_level(now)
        self.layer_visible = Painter.visible(level) if self.backlight.emulated else 1.0
        self.frame_share = self.backlight.frame_share(level)
        if self.backlight.emulated and not self.layered:
            p.shade(level)
        self.backlight.set(level)

    def draw_screen(self, now: float, state: State, frame: Frame) -> None:
        p = self.painter
        if self.mode == ACTIVE and self.overlay == "options":
            p.options(self.settings, saved=now - self.saved_at < 2.0,
                      version=f"{self.commit} · started {self.started_wall:%a %H:%M}",
                      load=self.load_probe(now))
        elif self.mode == ACTIVE and self.overlay == "busy":
            p.power_busy(now, self.power_action or "")
        elif self.mode == BOOT:
            self.boot_frame(now, state, frame)
        elif self.mode == NIGHT_PEEK:
            p.peek(state, frame)
        elif self.mode == FOCUS and self.focus_done:
            p.focus_finished(frame, self.focus_done[1], self.focus_done[2])
            critical = None if frame.stale else state.first_critical()
            if critical:
                p.banner(critical)
        elif self.mode == FOCUS:
            soon = state.first_timed(frame.wall, frame.wall + timedelta(seconds=self.focus_lead),
                                     self.focus_calendars)
            p.focus_screen(frame, self.focus_glow, soon)
            critical = None if frame.stale else state.first_critical()
            if critical:
                p.banner(critical)        # as on STANDBY, which FOCUS stands in for
        elif self.mode not in (NIGHT, DARK):
            # A banner from old data would claim an alert still fires; ntfy
            # carries alerts, the footer says that data is missing.
            critical = None if frame.stale else state.first_critical()
            top = 104 if critical else 64
            pages = self.pages()
            page = pages[self.page] if self.mode == ACTIVE else "home"
            if self.mode == ACTIVE and self.overlay in DETAILS:
                page = self.overlay
            motion = self.page_motion(now, pages, page) if self.mode == ACTIVE else None
            if motion:
                # Mid-slide both pages go to their own buffers, so they can
                # move while footer, banner, pager and the background stay
                # put. Otherwise straight onto the frame: the buffers' copies
                # cost a few ms a frame on the Pi 4.
                self.compose_page(state, frame, top, *motion)
            else:
                if page == "notifications":
                    self.shade_pane(pygame.Rect(0, 0, p.width, p.shade_bottom))
                getattr(p, page)(state, frame, top)
            if self.mode == ACTIVE and self.overlay in DETAILS and self.overlay != "notifications":
                # The system trends were opened from the options page, an
                # issue maybe from its column's list: back there.
                p.close_icon(top, ("open", "options")
                             if self.overlay in ("system", "system_network")
                             else ("open", "column")
                             if self.overlay == "issue" and self.issue_from_column
                             else ("close",))
                pair = state.views(self.overlay, self.painter.detail_host)
                if pair:
                    p.views(top, pair, self.overlay)
            edge = self.shade_at(now)
            if edge is not None:
                self.compose_shade(state, frame, top, edge)
            # The footer strip darkens with the centre: the pane fades in
            # there as the shade comes down, so the footer is not the one
            # bright strip under it.
            cover = (1.0 if self.mode == ACTIVE and self.overlay == "notifications"
                     else 0.0 if edge is None else edge / p.shade_bottom)
            if cover > 0:
                self.shade_pane(pygame.Rect(0, p.shade_bottom, p.width,
                                            p.height - p.shade_bottom), cover)
            icons = self.mode == ACTIVE and not self.overlay and not self.focus_done
            p.footer(state, frame, icons=icons, active=self.mode == ACTIVE)
            self.draw_pill(state, frame, edge, critical)
            if critical:
                p.banner(critical)
            # The shade hides pager and footer icons as it covers the page.
            fade = 1.0 if edge is None else 1 - edge / p.shade_bottom
            if self.mode == ACTIVE and self.overlay not in DETAILS:
                self.draw_faded(fade, lambda: p.pager(self.page, len(pages)))
            if icons:
                self.draw_faded(fade, p.footer_icons)
            if self.mode == ACTIVE and self.overlay in ("power", "confirm", "failed"):
                p.power_dialog(self.overlay, self.power_action or "", self.power_error)
            if self.mode == ACTIVE and self.overlay == "focus":
                left = self.focus[1] - now if self.focus else None
                ends = frame.wall + timedelta(seconds=self.focus_pick if left is None else left)
                p.focus_dialog(self.focus_pick, left, ends,
                               self.focus_conflict(state, frame.wall, ends))
            if self.focus_done:
                p.focus_done(self.focus_done[1], self.focus_done[2], frame.wall)
        if self.mode_fade:
            self.compose_mode_fade(now)
        if self.reveal:
            self.compose_reveal(now)      # under the touch glow, which stays put
        if self.touch_s > 0 and self.mode in (STANDBY, ACTIVE, FOCUS):
            self.trail = [point for point in self.trail if now - point[1] < self.touch_s]
            p.trail(self.trail, now, self.touch_s)
            if self.glow_at:
                (x, y), start = self.glow_at
                p.glow((x, y), (now - start) / self.touch_s, self.glow_strength)

    def boot_frame(self, now: float, state: State, frame: Frame) -> None:
        """Glow, skeleton and wordmark, with each part of the real standby
        screen faded in over its skeleton once its data is in."""
        p = self.painter
        # The finished standby screen, drawn as usual but off screen; its
        # parts are cut out as they turn real. Also records p.parts.
        self.boot_buffer.fill(p.t.bg)
        p.s = self.boot_buffer
        p.home(state, frame, 64)
        p.footer(state, frame)
        p.s = self.surface
        shares = {part: self.reveal_share(part, now) for part in BOOT_PARTS}
        p.glow_field(now, 1.0 - sum(shares.values()) / len(shares))
        since = now - self.entered_at
        intro, hand = self.boot_intro_s, self.boot_reveal_s
        if intro > 0:
            skeleton = min(1.0, max(0.0, (since - intro) / hand)) if hand > 0 else float(since >= intro)
            fade_in = 1.0 if self.splash_shown else min(1.0, since / (0.4 * intro))
            mark = min(fade_in, 1.0 - skeleton)
        else:
            skeleton, mark = 1.0, 0.0
        for part in BOOT_PARTS:
            share, rect = shares[part], p.parts[part]
            if share < 1.0 and skeleton > 0.0:
                p.skeleton(part, round(255 * skeleton * (1.0 - share)))
            if share > 0.0:
                # The part's own background is see-through: it lands on the
                # glow like the skeleton, not as a dark box.
                piece = self.boot_buffer.subsurface(rect).copy()
                piece.set_colorkey(p.t.bg)
                piece.set_alpha(round(255 * share))
                self.surface.blit(piece, rect.topleft)
        if mark > 0.0:
            p.wordmark(round(255 * mark))

    def compose_mode_fade(self, now: float) -> None:
        """A mode change fading (transition picked how), easing in and out.
        "dark": the frame left behind fades out into the black of NIGHT or
        DARK. "through": from the peek to ACTIVE the peek fades out into
        ACTIVE's background over the first half, the blue going with it,
        and the new frame fades in from it over the second; a direct fade
        would lay the two clocks over each other."""
        start, span, style, before, _ = self.mode_fade
        t = (now - start) / span
        if t >= 1.0:
            self.mode_fade = None
            return
        if style == "dark":
            s = t * t * (3 - 2 * t)
            before.set_alpha(round(255 * (1 - s)))
            self.surface.blit(before, (0, 0))
            return
        half = 2 * t if t < 0.5 else 2 * t - 1
        s = half * half * (3 - 2 * half)
        if t < 0.5:
            self.surface.fill(self.painter.t.bg)
            before.set_alpha(round(255 * (1 - s)))
            self.surface.blit(before, (0, 0))
        else:
            self.fade_cover.fill(self.painter.t.bg)
            self.fade_cover.set_alpha(round(255 * (1 - s)))
            self.surface.blit(self.fade_cover, (0, 0))

    def compose_reveal(self, now: float) -> None:
        """An overlay opening or closing: the frame just drawn enters over
        the one left behind (open_overlay picked how)."""
        start, span, style, before = self.reveal
        t = (now - start) / span
        if t >= 1.0 or self.mode != ACTIVE:
            self.reveal = None
            return
        e = 1 - (1 - t) ** 3                    # ease-out: fast start, soft landing
        if style == "fade":
            # Ease in and out: with the ease-out above two thirds of the fade
            # were done in the first ~70 ms, 2-4 frames on the Pi, and it
            # looked like a cut (2026-11-25).
            s = t * t * (3 - 2 * t)
            before.set_alpha(round(255 * (1 - s)))
            self.surface.blit(before, (0, 0))
            return
        # The dialog: shade darkens, panel fades in and grows a little.
        after = self.reveal_buffer
        after.blit(self.surface, (0, 0))
        self.surface.blit(before, (0, 0))
        shade = pygame.Surface(self.surface.get_size())
        shade.fill((0, 0, 0))
        shade.set_alpha(round(Painter.DIALOG_SHADE * e))
        self.surface.blit(shade, (0, 0))
        panel = self.painter.dialog_panel()
        k = 0.96 + 0.04 * e
        image = pygame.transform.smoothscale(after.subsurface(panel),
                                             (round(panel.w * k), round(panel.h * k)))
        image.set_alpha(round(255 * e))
        self.surface.blit(image, image.get_rect(center=panel.center))

    def compose_page(self, state: State, frame: Frame, top: int, outgoing: str,
                     page: str, direction: int, e: float) -> None:
        """Mid-slide, e of the way (page_motion): the outgoing page leaves
        as the new one comes in, both
        drawn anew over the background, which stays put. A copy of the
        outgoing frame would carry its glow along: where the two pages
        meet, the glow's two edges showed as a seam (up to 19 RGB steps).
        Layered the glow is not in the frame at all: transparent buffers."""
        p = self.painter
        target = p.s                            # the frame, or the layer
        area = pygame.Rect(0, 0, target.get_width(), p.content_bottom + 8)
        width = area.width
        out_buffer, in_buffer = ((self.outgoing_layer, self.page_layer) if self.layered
                                 else (self.outgoing_buffer, self.page_buffer))
        layers = ((out_buffer, outgoing, int(-direction * width * e)),
                  (in_buffer, page, int(direction * width * (1 - e))))
        # Each buffer takes the background shifted against its own move,
        # before either page lands on the frame.
        for buffer, _, x in layers:
            if self.layered:
                buffer.fill((0, 0, 0, 0))
            else:
                buffer.blit(target, (-x, 0), area)
        hits = len(p.hits)
        for buffer, name, _ in layers:
            p.s = buffer
            getattr(p, name)(state, frame, top)
            if buffer is out_buffer:
                del p.hits[hits:]               # the outgoing page takes no taps
        p.s = target
        for buffer, _, x in layers:
            target.blit(buffer, (x, 0), area)

    def compose_shade(self, state: State, frame: Frame, top: int, edge: float) -> None:
        """The notification centre as a shade over the page, its lower edge
        at edge. Drawn once per gesture (shade_fresh), then only moved: the
        page beneath and the glow are what costs a frame. The tinted pane
        over the glow stays put, the centre's content slides over it."""
        p = self.painter
        if self.shade_fresh:
            self.shade_fresh = False
            target, hits = p.s, len(p.hits)
            p.s = self.shade_buffer
            self.shade_buffer.fill((0, 0, 0, 0))
            p.notifications(state, replace(frame, feed_new_after=self.shade_new_after), top)
            p.s = target
            del p.hits[hits:]
        e = round(edge)
        if e > 0:
            self.shade_pane(pygame.Rect(0, 0, p.width, e))
            p.s.blit(self.shade_buffer, (0, 0),
                     pygame.Rect(0, p.shade_bottom - e, p.width, e))
            pygame.draw.line(p.s, p.t.hairline, (64, e), (p.width - 64, e))

    def draw_pill(self, state: State, frame: Frame, edge: float | None,
                  critical: dict | None) -> None:
        """The shade's handle: in ACTIVE always (a tap on it opens the
        centre), on STANDBY only while something is new, then in the
        accent colour; it rides on the edge of the moving or open shade.
        Not on a critical banner, which opens the centre itself. Wide
        while something is unread (update_pill)."""
        p = self.painter
        new = any(item.get("at", 0) > frame.feed_read_at for item in state.feed)
        colour = p.t.accent if new else p.t.hairline
        width = p.PILL_W
        if new and self.pill_pulse is not None:
            # Fades and comes back, easing at both ends (update_pill).
            k = 0.75 * math.sin(math.pi * (frame.now - self.pill_pulse) / PILL_PULSE_S) ** 2
            colour = tuple(round(a + (b - a) * k) for a, b in zip(p.t.accent, p.t.bg))
        if new and self.pill_grow is not None:
            # Ease-out with a slight overshoot ("back", 10 % past the end).
            u = min(1.0, (frame.now - self.pill_grow) / PILL_GROW_S) - 1
            e = 1 + 2.70158 * u ** 3 + 1.70158 * u ** 2
            width = round(p.PILL_W + (p.PILL_W_NEW - p.PILL_W) * e)
        elif new and self.pill_wide:
            width = p.PILL_W_NEW
        if edge is not None:
            p.pill(max(p.PILL_Y, round(edge) - 10), colour, width)
        elif self.mode == ACTIVE and self.overlay == "notifications":
            p.pill(p.shade_bottom - 10, colour, width)
        elif critical:
            return
        elif self.mode == ACTIVE and not self.overlay and not self.focus_done:
            p.pill(p.PILL_Y, colour, width)
            p.hit(pygame.Rect(p.width // 2 - 120, -32, 240, 96), ("open", "notifications"))
        elif self.mode == STANDBY and new:
            p.pill(p.PILL_Y, colour, width)

    def draw_faded(self, alpha: float, draw) -> None:
        """draw() into the footer strip at alpha (pager, footer icons)."""
        if alpha >= 1.0:
            draw()
            return
        p = self.painter
        strip = pygame.Rect(0, p.shade_bottom, p.width, p.height - p.shade_bottom)
        self.fade_layer.fill((0, 0, 0, 0), strip)
        target, p.s = p.s, self.fade_layer
        draw()
        p.s = target
        self.fade_layer.set_alpha(round(255 * alpha))
        target.blit(self.fade_layer, strip.topleft, strip)

    def level_target(self) -> float:
        """The brightness the ramp heads for, and moving() waits for: the
        mode's level, the standby level for ACTIVE opened at night
        (readable, not glaring), a level just set on the options page."""
        if self.preview:
            return self.preview[0]
        if self.mode == ACTIVE and self.night:
            return self.levels[STANDBY]
        return self.levels[self.mode]

    def ramp_level(self, now: float) -> float:
        """Brightness moves towards the mode's level instead of jumping:
        up over animation.wake, down over animation.dim (full range)."""
        if self.preview and (self.mode != ACTIVE or now >= self.preview[1]):
            self.preview = None
        target = self.level_target()
        if self.focus_pulsing(now):
            # A focus timer just ended: pulses away from the mode's level and
            # back, up to the active level on STANDBY, down to the standby
            # level in ACTIVE (already at full brightness).
            other = (self.levels[ACTIVE] if target < self.levels[ACTIVE] / 2
                     else self.levels[STANDBY])
            phase = (now - self.focus_done[0]) / FOCUS_PULSE_S
            self.level = target + (other - target) * math.sin(math.pi * phase) ** 2
            self.level_at = now
            return self.level
        if self.mode == BOOT:
            # The panel comes up from dark (eos/udev/) with the intro.
            rise_s = self.boot_intro_s or self.boot_reveal_s or 0.5
            rise = min(1.0, (now - self.entered_at) / rise_s)
            start = self.boot_start_level           # 0, or the splash's level
            self.level = start + (target - start) * (1 - (1 - rise) ** 3)
            self.level_at = now
            return self.level
        if self.level is None:
            self.level = target
        else:
            dt = max(0.0, now - self.level_at)
            span = self.wake_s if target > self.level else self.dim_s
            step = dt / span if span > 0 else 1.0
            if self.mode_fade and self.mode_fade[4] is not None:
                # The light follows a fade between modes, never ahead of it:
                # 5 % to 0 would take 75 ms, a cut. Slower ramps stay.
                _, fade_span, _, _, origin = self.mode_fade
                if origin != target:
                    step = min(step, dt * abs(target - origin) / fade_span)
            if target > self.level:
                self.level = min(target, self.level + step)
            else:
                self.level = max(target, self.level - step)
        self.level_at = now
        return self.level

    def glow_behind(self) -> bool:
        """The glow drifts behind the swipe pages (display.active_glow),
        also under the power dialog over them and, faintly, under the
        notification centre (shade_pane); not behind the other details,
        the options page or the boot and power screens (their own glow),
        and never at night, like the touch glow."""
        return (self.active_glow > 0 and self.mode == ACTIVE and not self.night
                and (self.overlay == "notifications"
                     or self.overlay not in (*DETAILS, "options", "busy")))

    def glow_layer(self) -> float:
        """Frames a second of a glow on its own GPU layer, 0 for none: behind
        the ACTIVE pages and on the focus screen. Not while an overlay fades
        (compose_reveal works on whole frames), not under a dialog (pygame
        blends the shade over the layer's half-transparent text edges only
        roughly, up to 34 levels too bright, 2026-11-25; a dialog is short),
        not on the boot and power screens (short, and the boot skeleton is
        cut from whole frames), not without a renderer (headless, snapshots).
        Text edges on the see-through cards come out up to 20 levels off for
        the same reason; at three times the size no difference showed."""
        if (self.renderer is None or self.reveal is not None or self.mode_fade is not None
                or self.focus_done
                or self.overlay in ("power", "confirm", "failed", "focus")):
            return 0.0
        if self.glow_behind():
            return GLOW_FPS
        if self.mode == FOCUS and self.focus_glow > 0:
            return self.focus_fps
        return 0.0

    def twinkling(self) -> bool:
        """The night peek's stars twinkle: its rest frames come at
        TWINKLE_FPS instead of once a second, input still polled at
        IDLE_POLL_HZ."""
        return self.mode == NIGHT_PEEK and self.painter.twinkle_s > 0

    def animating(self, now: float) -> bool:
        """The whole frame must be drawn anew at the loop's rate."""
        return (self.moving(now)
                or self.mode == BOOT          # the glow never stops drifting
                # nor behind the ACTIVE pages; layered it moves on its own
                or (self.glow_behind() and not self.glow_layer()))

    def moving(self, now: float) -> bool:
        """Something besides the drifting glow moves: animation_fps."""
        return (self.painter.flip.animating(now)
                or self.overlay == "busy"     # the glow while Eos shuts down
                or self.focus_pulsing(now)
                or self.slide is not None
                or self.reveal is not None
                or self.mode_fade is not None
                or self.shade_settle is not None
                or self.pill_pulse is not None
                or self.pill_grow is not None
                or self.meteor_flying(now)
                or self.ripple_running(now)
                # Input at the full rate while a finger drags: at the idle
                # poll a drag picking up again would lag up to 50 ms.
                or self.shade_drag is not None
                or self.page_drag is not None
                or self.feed_drag is not None
                or self.feed_glide is not None
                or (self.glow_at is not None and now - self.glow_at[1] < self.touch_s)
                or any(now - at < self.touch_s for _, at in self.trail)
                or self.level != self.level_target())

    def run(self) -> None:
        # Development only: start the wall clock at a fixed moment so the
        # mock's calendar dates stay current. The clock keeps ticking.
        start = os.environ.get("DESK_DISPLAY_NOW")
        offset = datetime.fromisoformat(start) - datetime.now() if start else timedelta(0)
        drawn = None                      # (mode, page, minute) of the last frame
        next_frame = 0.0
        next_glow = 0.0                   # the next glow-only frame, see glow_layer
        last_frame, last_moving = 0.0, False   # for Metrics: late animation frames
        stats = None
        work = (0.0, 0.0)                 # render and present of the last frame
        fps = self.fps                    # the rate the loop last ticked at
        debug = LOG.isEnabledFor(logging.DEBUG)
        if debug:
            gc.callbacks.append(gc_timer)
        try:
            while self.running:
                now = time.monotonic()
                wall = datetime.now() + offset
                touched = self.handle_events(now)
                self.source.poll(now)
                self.transition(self.resolve(now, wall), now)
                self.update_meteors(wall)
                self.update_focus(now, wall)
                self.expire_overlay(now)
                self.update_shade(now)
                self.update_feed(now)
                self.update_pill(now)
                self.metrics.account(self.mode, now)
                moving = self.animating(now)
                glow_fps = self.glow_layer()
                # To the second while the notification centre shows the
                # seconds; the idle frame alone drifts against the wall clock
                # and would skip one now and then.
                shown = wall.replace(microsecond=0)
                if not (self.mode == ACTIVE and self.overlay == "notifications"):
                    shown = shown.replace(second=0)
                key = (self.mode, self.page, self.overlay, shown)
                # At rest one frame a second is enough: new data shows within
                # it. Input, a new minute (the flip starts on time) and a mode
                # change draw at once, and so does a switch to or from the
                # glow layer: a glow-only frame needs a layered one before it.
                if (moving or touched or key != drawn or now >= next_frame
                        or (glow_fps > 0) != self.layered):
                    # Late means past the interval the loop last waited for,
                    # with some slack (the glow runs at GLOW_FPS on purpose).
                    late = max(SLOW_GAP_S, 1.5 / fps)
                    if debug and moving and stats and now - stats[3] > late:
                        LOG.debug("slow frame: %.0f ms after the previous one (its "
                                  "render %.0f ms, present %.0f ms), gc %.0f ms, "
                                  "data fetched %.1f s ago", (now - stats[3]) * 1000,
                                  work[0] * 1000, work[1] * 1000, GC_TIME[0] * 1000,
                                  now - self.source.state.fetched_at)
                    GC_TIME[0] = 0.0
                    started = time.perf_counter()
                    self.render(now, wall)
                    rendered = time.perf_counter()
                    self.present()
                    work = (rendered - started, time.perf_counter() - rendered)
                    # Late as in the debug log, but only between two frames
                    # of one animation: the first after a rest is not late.
                    self.metrics.frame(self.mode, "moving" if moving else "still", *work,
                                       late=(moving and last_moving
                                             and now - last_frame > late))
                    last_frame, last_moving = now, moving
                    if drawn is None:
                        # How long the panel stayed dark after power-on
                        # (firmware time before the kernel not included).
                        startup_mark("first frame")
                        LOG.info("start-up, seconds since boot: %s",
                                 ", ".join(f"{step} {at:.1f}" for step, at in STARTUP.items()))
                    # Twinkling: half a poll early, as for the glow below; an
                    # exact 100 ms would slip to the third 20 Hz poll by jitter.
                    drawn, next_frame = key, now + (
                        1 / TWINKLE_FPS - 0.5 / IDLE_POLL_HZ if self.twinkling()
                        else IDLE_FRAME_S)
                    next_glow = now + (1 / glow_fps if glow_fps else 0.0)
                    if self.power_request:
                        # After "Shutting down…" is on the panel.
                        self.run_power(self.power_request)
                elif glow_fps and now + 0.5 / max(IDLE_POLL_HZ, glow_fps) >= next_glow:
                    # Only the glow moves: its canvas goes up anew, the page
                    # layer stays as last uploaded. Half a tick early counts:
                    # the loop ticks at the glow's own rate, and without the
                    # slack its jitter missed every other frame (16 of 30).
                    started = time.perf_counter()
                    self.painter.glow_field(now, self.active_glow if self.mode == ACTIVE
                                            else self.focus_glow)
                    rendered = time.perf_counter()
                    self.present(page=False)
                    self.metrics.frame(self.mode, "glow", rendered - started,
                                       time.perf_counter() - rendered)
                    last_frame, last_moving = now, False
                    next_glow = now + 1 / glow_fps
                self.metrics.write(now)
                still = self.animating(now)
                if debug:
                    stats = frame_stats(stats, now, moving)
                    if not still:
                        # Nothing moves until the next input: the wait below is
                        # not a late frame, so the next touch starts a new count.
                        stats = frame_stats(stats, now, False)
                # Input is polled at IDLE_POLL_HZ even at rest. The glow alone,
                # and the boot screen as a whole, run at GLOW_FPS; a glow layer
                # at its own rate, polled at least at IDLE_POLL_HZ.
                fps = (self.fps if self.mode != BOOT and self.moving(now)
                       else min(self.fps, GLOW_FPS))
                self.clock.tick(fps if still else max(IDLE_POLL_HZ, self.glow_layer()))
        finally:
            # systemd-backlight saves this level at shutdown and restores it at
            # boot (eos/udev/), also after a power cut: the splash level, so
            # Plymouth's splash shows; dark when the panel is switched off.
            self.backlight.set(0.0 if PANEL_OFF.exists() else self.splash_level)
            self.metrics.account(self.mode, time.monotonic())
            self.metrics.write(time.monotonic(), force=True)
            pygame.quit()


# --------------------------------------------------------------------------
# snapshots
# --------------------------------------------------------------------------

def snapshot(app: App, out_dir: Path) -> int:
    """Render every screen once to an image, for review without a panel."""
    now = time.monotonic()
    app.source.poll(now)
    if not app.source.state.ever_fetched:
        LOG.error("no state document: snapshots need DESK_DISPLAY_STATE "
                  "(file://.../mock_state.json)")
        return 1
    out_dir.mkdir(parents=True, exist_ok=True)
    # pygame without SDL_image (the Arch package on AstraeusNX) writes BMP only.
    suffix = ".png" if pygame.image.get_extended() else ".bmp"
    # The mock's print shows only in the printer snapshots: the others, the
    # README screenshots among them, stay as they were.
    base = dict(app.source.state.data)
    printing = base.pop("printer", None) or {}
    day = datetime(2026, 11, 16, 21, 47)
    night = datetime(2026, 11, 17, 3, 12)
    evening = datetime(2026, 11, 17, 23, 40)     # the morning is tomorrow
    # Feed entries after 07:00 that day count as new, whatever the marker
    # file on this machine says.
    app.feed_read_at = app.feed_new_after = datetime(2026, 11, 16, 7, 0).timestamp()
    app.pill_wide = True                 # grown long ago, not caught mid-growth
    # The footer's WLAN note on "standby-stale", not this machine's network.
    app.wlan_probe = lambda: "WLAN -71 dBm"
    # The options header's load, not this machine's.
    app.load_probe = lambda now: "CPU 9 % · RAM 18 % · 50 °C"

    def fresh(data: dict, wall: datetime) -> dict:
        data = copy.deepcopy(data)
        for module in (data.get("climate") or {}).values():
            module["updated"] = wall.timestamp() - 240
        if data.get("heating"):
            data["heating"]["updated"] = wall.timestamp() - 30
        if data.get("gitea"):
            data["gitea"]["updated"] = wall.timestamp() - 120
        for name in data.get("calendar_updated") or {}:
            data["calendar_updated"][name] = wall.timestamp() - 300
        return data

    def critical(data: dict) -> dict:
        data["overall"] = "critical"
        data["alerts"].insert(0, {
            "name": "BackupStale", "instance": "mnemosyne", "severity": "critical",
            "summary": "Local backup has not succeeded in over 30 hours",
            "since": day.timestamp() - 6 * 3600})
        return data

    def stale(data: dict) -> dict:
        data["climate"]["indoor"]["updated"] = day.timestamp() - 3600
        data["climate"]["indoor"]["co2_ppm"] = 0
        # One calendar failing for hours, the other never loaded.
        data["calendar_updated"] = {"private": day.timestamp() - 3 * 3600,
                                    "work": None}
        return data

    def heating_stale(data: dict) -> dict:
        data["heating"]["updated"] = day.timestamp() - 2 * 3600
        data["heating"].pop("storage_pump", None)
        return data

    def watchdog_silent(data: dict) -> dict:
        """Alertmanager answers, but without the watchdog and any alert."""
        data["watchdog"], data["alerts"], data["overall"] = False, [], "ok"
        return data

    def all_ok(data: dict) -> dict:
        """Watchdog there, nothing firing: an empty footer."""
        data["alerts"], data["overall"] = [], "ok"
        return data

    def disk_full(data: dict) -> dict:
        """Two root filesystems past DISK_SHOWN, one past the warning."""
        hosts = {host["name"]: host for host in data["hosts"]}
        hosts["Mnemosyne"]["disk"], hosts["Zephyros"]["disk"] = 73.4, 84.2
        return data

    def updates_due(data: dict) -> dict:
        """Boreas past UPDATES_SHOWN, Zephyros past the warning, Hephaestus
        as old but with nothing pending (no figure)."""
        hosts = {host["name"]: host for host in data["hosts"]}
        hosts["Boreas"].update(updates=9, update_days=34.2)
        hosts["Zephyros"].update(updates=14, update_days=47.5)
        hosts["Hephaestus"].update(updates=0, update_days=34.2)
        return data

    def printer(data: dict, wall: datetime, state: str = "PRINTING", **fields) -> dict:
        """The mock's print in state; done (FINISHED, STOPPED) without the
        job series, as the exporter has them then, 25 min ago."""
        job = dict(printing, state=state, **fields)
        if state in ("FINISHED", "STOPPED"):
            for key in ("progress_pct", "remaining_s", "z_mm"):
                job.pop(key, None)
            job.update(finished_at=wall.timestamp() - 1500, printing_s=40980,
                       nozzle_target_c=0, bed_target_c=0, nozzle_c=62, bed_c=41)
        data["printer"] = job
        return data

    def gitea_stale(data: dict) -> dict:
        """Gitea unreachable for 2 h; nothing in progress, nothing due."""
        data["gitea"]["updated"] = day.timestamp() - 2 * 3600
        progress = data["gitea"]["columns"][2]
        progress["open"], progress["issues"], data["gitea"]["due"] = 0, [], []
        return data

    flip = app.painter.flip
    # The mock fires an alert and heats: home, homelab, alerts, heating, gitea.
    alerts_page = State(data=base).pages().index("alerts")
    heating_page = State(data=base).pages().index("heating")
    gitea_page = State(data=base).pages().index("gitea")
    # Last, after gitea.
    printer_page = State(data=printer(dict(base), day)).pages().index("printer")
    turn = datetime(2026, 11, 16, 22, 0)

    # name, mode, page, wall clock, state document, seconds since last poll,
    # flip in progress (previous digits, share of the flip duration) or None
    scenarios = [
        ("standby", STANDBY, 0, day, fresh(base, day), 0, None),
        ("standby-ok", STANDBY, 0, day, all_ok(fresh(base, day)), 0, None),
        ("active-home", ACTIVE, 0, day, fresh(base, day), 0, None),
        ("active-homelab", ACTIVE, 1, day, fresh(base, day), 0, None),
        ("active-alerts", ACTIVE, alerts_page, day, fresh(base, day), 0, None),
        ("active-heating", ACTIVE, heating_page, day, fresh(base, day), 0, None),
        ("active-heating-stale", ACTIVE, heating_page, day,
         heating_stale(fresh(base, day)), 0, None),
        ("active-gitea", ACTIVE, gitea_page, day, fresh(base, day), 0, None),
        ("active-gitea-stale", ACTIVE, gitea_page, day, gitea_stale(fresh(base, day)), 0, None),
        ("active-gitea-critical", ACTIVE, gitea_page, day, critical(fresh(base, day)), 0, None),
        ("night-peek", NIGHT_PEEK, 0, night, fresh(base, night), 0, None),
        ("night-peek-evening", NIGHT_PEEK, 0, evening, fresh(base, evening), 0, None),
        ("active-critical", ACTIVE, 0, day, critical(fresh(base, day)), 0, None),
        ("standby-stale", STANDBY, 0, day, stale(fresh(base, day)), 300, None),
        # No homelab data for 7 min while a critical alert was firing: no
        # banner, grey rings, card titles with the age.
        ("active-homelab-stale", ACTIVE, 1, day, critical(fresh(base, day)), 420, None),
        ("active-alerts-stale", ACTIVE, alerts_page, day, critical(fresh(base, day)),
         420, None),
        ("active-homelab-disk", ACTIVE, 1, day, disk_full(fresh(base, day)), 0, None),
        ("active-homelab-updates", ACTIVE, 1, day, updates_due(fresh(base, day)), 0, None),
        ("active-homelab-disk-updates", ACTIVE, 1, day,
         updates_due(disk_full(fresh(base, day))), 0, None),
        ("active-alerts-watchdog-silent", ACTIVE, alerts_page, day,
         watchdog_silent(fresh(base, day)), 0, None),
        ("standby-printing", STANDBY, 0, day, printer(fresh(base, day), day), 0, None),
        ("standby-printing-ok", STANDBY, 0, day, printer(all_ok(fresh(base, day)), day),
         0, None),
        ("active-printer", ACTIVE, printer_page, day, printer(fresh(base, day), day), 0, None),
        ("active-printer-attention", ACTIVE, printer_page, day,
         printer(fresh(base, day), day, "ATTENTION", speed_pct=80, nozzle_c=212), 0, None),
        ("active-printer-finished", ACTIVE, printer_page, day,
         printer(fresh(base, day), day, "FINISHED"), 0, None),
        ("active-printer-stale", ACTIVE, printer_page, day, printer(fresh(base, day), day),
         420, None),
        ("night-peek-printing", NIGHT_PEEK, 0, night, printer(fresh(base, night), night),
         0, None),
        ("night-peek-printing-attention", NIGHT_PEEK, 0, night,
         printer(fresh(base, night), night, "ATTENTION"), 0, None),
        ("flip-early", ACTIVE, 0, turn, fresh(base, turn), 0, ("2159", 0.5)),
        ("flip-late", ACTIVE, 0, turn, fresh(base, turn), 0, ("2159", 0.85)),
    ]
    for name, mode, page, wall, data, age, flipping in scenarios:
        app.mode, app.page = mode, page
        app.source.state.data = data
        app.pages_shown = app.source.state.pages()   # the page, as counted here
        app.source.state.fetched_at = now - age
        flip.shown, flip.prev = None, ""
        app.level, app.slide, app.glow_at, app.trail = None, None, None, []
        if flipping:
            previous, share = flipping
            flip.shown, flip.prev = f"{wall:%H%M}", previous
            flip.started = now - share * flip.duration
        app.render(now, wall)
        path = out_dir / f"{name}{suffix}"
        pygame.image.save(app.surface, str(path))
        print(path)
    # A shooting star in the night peek, 40 % of its way along.
    app.mode, app.page, app.level = NIGHT_PEEK, 0, None
    app.source.state.data = fresh(base, night)
    app.meteors = [Meteor(now - 0.4 * app.painter.meteor_s, 3)]
    app.render(now, night)
    app.meteors = []
    path = out_dir / f"night-peek-meteor{suffix}"
    pygame.image.save(app.surface, str(path))
    print(path)
    # A constellation in each corner, as the window's c shows them: Auriga
    # (January, left), Orion (December, right).
    for name, demo in (("night-peek-figure-left", 0), ("night-peek-figure-right", 11)):
        app.figure_demo, app.level = demo, None
        app.render(now, night)
        path = out_dir / f"{name}{suffix}"
        pygame.image.save(app.surface, str(path))
        print(path)
    app.figure_demo = None
    # The snapshots' night is at the Leonids' maximum: the hint, Leo in the
    # corner, and three of its shooting stars at once, more than fly
    # together at 800 ms, to show the common radiant in the sickle. Then
    # the hint below a print.
    app.shower = shower_tonight(evening_of(night, app.night_end))
    radiant = app.shower_radiant(night)
    for name, data, meteors in (
            ("night-peek-shower", fresh(base, night),
             [Meteor(now - share * app.painter.meteor_s, seed, radiant)
              for share, seed in ((0.3, 5), (0.5, 8), (0.7, 13))]),
            ("night-peek-shower-printing", printer(fresh(base, night), night), [])):
        app.source.state.data, app.meteors, app.level = data, meteors, None
        app.render(now, night)
        path = out_dir / f"{name}{suffix}"
        pygame.image.save(app.surface, str(path))
        print(path)
    app.shower, app.meteors = None, []
    app.source.state.data = fresh(base, night)
    # A tap's star ripple from the lower left, its front a third of the way
    # across: waking (sky lighting up, text fading in) and in the peek.
    for name, waking, since in (("night-peek-ripple-waking", True, 0.2),
                                ("night-peek-ripple", False, 0.45)):
        app.level = None
        app.ripple = ((240, 600), now - since, waking)
        app.render(now, night)
        path = out_dir / f"{name}{suffix}"
        pygame.image.save(app.surface, str(path))
        print(path)
    app.ripple = None
    # Mode fades: the peek on its way to ACTIVE, in each half, and ACTIVE
    # at night half way into NIGHT, each at the brightness its ramp has
    # reached by then (5 % to the standby level, that to 0).
    # The frames left behind unshaded (level 1): the window's emulated
    # backlight shades the fading frame once, at the ramp's level.
    peek_level, active_level = app.levels[NIGHT_PEEK], app.levels[STANDBY]
    app.mode, app.level, app.level_at = NIGHT_PEEK, 1.0, now
    app.render(now, night)
    peek = app.surface.copy()
    app.mode, app.page, app.level, app.overlay = ACTIVE, 0, 1.0, None
    app.render(now, night)
    active = app.surface.copy()
    for name, mode, style, before, share, origin, target in (
            ("night-peek-to-active-out", ACTIVE, "through", peek, 0.3,
             peek_level, active_level),
            ("night-peek-to-active-in", ACTIVE, "through", peek, 0.7,
             peek_level, active_level),
            ("night-fade", NIGHT, "dark", active, 0.5, active_level, 0.0)):
        app.mode = mode
        app.level, app.level_at = origin + (target - origin) * share, now
        app.mode_fade = (now - share * app.fade_s, app.fade_s, style, before, origin)
        app.render(now, night)
        path = out_dir / f"{name}{suffix}"
        pygame.image.save(app.surface, str(path))
        print(path)
    app.mode_fade = None
    # Boot screen: the intro, the skeleton waiting, and filling in with
    # clock, date and the first climate card real.
    intro = app.boot_intro_s
    for name, since, ready in (
            ("boot-intro", 0.6 * intro, ()),
            ("boot-waiting", intro + 3.0, ()),
            ("boot-filling", intro + 3.0, ("clock", "date", "climate0"))):
        app.mode, app.entered_at, app.level = BOOT, now - since, None
        app.boot_ready_at = dict.fromkeys(ready, now - since)
        app.render(now, day)
        path = out_dir / f"{name}{suffix}"
        pygame.image.save(app.surface, str(path))
        print(path)
    # Detail overlays, options page and the two steps of the power dialog.
    # The trends at the end of the mock's climate history (real data of
    # 2026-11-24/25, moved to end at 15:35 that day); the system trends the
    # same (Eos, 2026-11-25/26, its own 15:30), its network view Eos's data
    # of 2026-12-15/16, moved to the same end.
    afternoon = datetime(2026, 11, 16, 15, 37)
    app.painter.detail_host = "Mnemosyne"         # as if its row was tapped
    network_host = {"host": "Mnemosyne", **base["system_history"]}
    plain_host = {k: v for k, v in network_host.items()
                  if k in ("host", "start", "step", "cpu_pct", "ram_pct", "temp_c")}
    for name, overlay, action, wall, data in (
            ("active-week", "week", None, day, fresh(base, day)),
            ("active-week-syncing", "week", None, day,
             dict(fresh(base, day), calendar_sync={"running": True, "failed": False})),
            ("active-week-sync-failed", "week", None, day,
             dict(fresh(base, day), calendar_sync={"running": False, "failed": True})),
            ("active-week-critical", "week", None, day, critical(fresh(base, day))),
            ("active-rooms", "rooms", None, day, fresh(base, day)),
            ("active-trends", "trends", None, afternoon, fresh(base, afternoon)),
            ("active-system", "system", None, afternoon, fresh(base, afternoon)),
            ("active-system-network", "system_network", None, afternoon,
             fresh(base, afternoon)),
            # The mock's Eos history standing in for Mnemosyne's, first
            # without network-health data, as on a workstation: no switch.
            ("active-host", "host", None, afternoon,
             dict(fresh(base, afternoon), host_history=plain_host)),
            ("active-host-loading", "host", None, afternoon, fresh(base, afternoon)),
            # With network-health data the switch appears; then without the
            # signal as on a wired host.
            ("active-host-views", "host", None, afternoon,
             dict(fresh(base, afternoon), host_history=network_host)),
            ("active-host-network", "network", None, afternoon,
             dict(fresh(base, afternoon), host_history=network_host)),
            ("active-host-network-wired", "network", None, afternoon,
             dict(fresh(base, afternoon),
                  host_history={k: v for k, v in network_host.items() if k != "signal_dbm"})),
            ("active-host-network-critical", "network", None, afternoon,
             critical(dict(fresh(base, afternoon), host_history=network_host))),
            ("active-notifications", "notifications", None, day,
             critical(fresh(base, day))),
            ("options", "options", None, day, fresh(base, day)),
            ("power-choose", "power", None, day, fresh(base, day)),
            ("power-confirm", "confirm", "shutdown", day, fresh(base, day))):
        app.mode, app.page, app.level = ACTIVE, 0, None
        app.overlay, app.power_action = overlay, action
        app.source.state.data = data
        app.source.state.fetched_at = now
        app.render(now, wall)
        path = out_dir / f"{name}{suffix}"
        pygame.image.save(app.surface, str(path))
        print(path)
    # From the system to the network view, a third of the slide's time in:
    # both views move, switch and close icon stay put.
    app.mode, app.page, app.level, app.overlay = ACTIVE, 0, None, "network"
    app.source.state.data = dict(fresh(base, afternoon), host_history=network_host)
    app.slide = (now - app.slide_s / 3, 1, "host", 0.0)
    app.render(now, afternoon)
    path = out_dir / f"active-host-slide{suffix}"
    pygame.image.save(app.surface, str(path))
    print(path)
    app.slide = None
    # The Gitea page's details: the Backlog's list, longer than the page, at
    # its top and its end, and two issues, one with tasks, one with text only.
    app.painter.detail_column = "Backlog"         # as if its row was tapped
    app.source.state.data = fresh(base, day)
    for name, overlay, issue, scroll in (
            ("active-gitea-column", "column", None, 0.0),
            ("active-gitea-column-end", "column", None, None),
            ("active-gitea-issue", "issue", 6, 0.0),
            ("active-gitea-issue-text", "issue", 5, 0.0)):
        app.mode, app.page, app.level, app.overlay = ACTIVE, 0, None, overlay
        app.painter.detail_issue = issue
        app.feed_scroll = app.painter.feed_max_scroll if scroll is None else scroll
        app.render(now, day)
        path = out_dir / f"{name}{suffix}"
        pygame.image.save(app.surface, str(path))
        print(path)
    app.feed_scroll, app.overlay = 0.0, None
    # The notification shade pulled halfway down over the home page, then
    # with a critical banner, which stays put on top.
    for name, data in (("active-pull", fresh(base, day)),
                       ("active-pull-critical", critical(fresh(base, day)))):
        app.mode, app.page, app.level, app.overlay = ACTIVE, 0, None, None
        app.source.state.data = data
        app.source.state.fetched_at = now
        app.start_shade(True)
        app.shade_drag, app.shade_edge = (0.0, 40), 0.55 * app.painter.shade_bottom
        app.render(now, day)
        path = out_dir / f"{name}{suffix}"
        pygame.image.save(app.surface, str(path))
        print(path)
    app.shade_drag = None
    # The centre with a week of entries (the mock's, repeated every 4.5 h
    # back from day): opened, scrolled a little, and at the end of the list.
    week = fresh(base, day)
    week["feed"] = [dict(entry, at=day.timestamp() - 1800 - i * 16200,
                         **({"start": day.timestamp() - 2880 - i * 16200}
                            if "start" in entry else {}))
                    for i, entry in zip(range(36), itertools.cycle(base["feed"]))]
    app.mode, app.page, app.level, app.overlay = ACTIVE, 0, None, "notifications"
    app.source.state.data = week
    app.source.state.fetched_at = now
    for name, scroll in (("active-notifications-week", 0.0),
                         ("active-notifications-scrolled", 900.0),
                         ("active-notifications-end", None)):
        app.feed_scroll = (app.painter.feed_max_scroll if scroll is None else scroll)
        app.render(now, day)
        path = out_dir / f"{name}{suffix}"
        pygame.image.save(app.surface, str(path))
        print(path)
    app.feed_scroll, app.overlay = 0.0, None
    # The WLAN gone: on STANDBY with the data 5 min old, in ACTIVE moments
    # after, the data still fresh and nothing firing.
    app.wlan_probe = lambda: "WLAN down"
    for name, mode, data, age in (
            ("standby-wlan-down", STANDBY, fresh(base, day), 300),
            ("active-wlan-down", ACTIVE, all_ok(fresh(base, day)), 0)):
        app.mode, app.page, app.level, app.overlay = mode, 0, None, None
        app.source.state.data = data
        app.source.state.fetched_at = now - age
        flip.shown, flip.prev = None, ""
        app.render(now, day)
        path = out_dir / f"{name}{suffix}"
        pygame.image.save(app.surface, str(path))
        print(path)
    app.wlan_probe = lambda: "WLAN -71 dBm"
    # Focus timer: 25 min with 16.5 left on the focus screen (with and
    # without a critical alert, and with the mock's "Design review" at 13:00
    # coming up) and on the home page, the dialog without and with a running
    # timer, running into that event or into the night, and the end on the
    # focus screen after the pulses and 7 min later (in ACTIVE: the panel).
    # focus.calendars as in desk.yml.
    running = (now - 510.0, now + 990.0)
    noon = datetime(2026, 11, 16, 12, 40)
    for name, mode, overlay, focus, done, wall, pick in (
            ("focus-screen", FOCUS, None, running, None, day, 1500.0),
            ("focus-screen-critical", FOCUS, None, running, None, day, 1500.0),
            ("focus-screen-event", FOCUS, None, running, None,
             noon + timedelta(minutes=12), 1500.0),
            ("active-focus", ACTIVE, None, running, None, day, 1500.0),
            ("focus-choose", ACTIVE, "focus", None, None, day, 1500.0),
            ("focus-choose-event", ACTIVE, "focus", None, None, noon, 1500.0),
            ("focus-choose-night", ACTIVE, "focus", None, None, day, 5400.0),
            ("focus-running", ACTIVE, "focus", running, None, day, 1500.0),
            ("focus-done", FOCUS, None, None, (now - 60.0, 1500.0, day), day, 1500.0),
            ("focus-done-late", FOCUS, None, None,
             (now - 420.0, 1500.0, day - timedelta(minutes=7)), day, 1500.0),
            ("active-focus-done-late", ACTIVE, None, None,
             (now - 420.0, 1500.0, day - timedelta(minutes=7)), day, 1500.0)):
        app.mode, app.page, app.level = mode, 0, None
        app.overlay, app.focus, app.focus_done = overlay, focus, done
        app.focus_pick = pick
        app.source.state.data = fresh(base, wall)
        if name.endswith("critical"):
            app.source.state.data = critical(app.source.state.data)
        app.source.state.fetched_at = now
        flip.shown, flip.prev = None, ""
        app.render(now, wall)
        path = out_dir / f"{name}{suffix}"
        pygame.image.save(app.surface, str(path))
        print(path)
    app.focus = app.focus_done = None
    # The light theme of ACTIVE (options page), not saved: pages, details,
    # options and the critical banner, plus standby: dark, berry accent.
    app.settings["theme"] = "light"
    for name, mode, page, overlay, action, wall, data in (
            ("standby", STANDBY, 0, None, None, day, fresh(base, day)),
            ("active-home", ACTIVE, 0, None, None, day, fresh(base, day)),
            ("active-homelab", ACTIVE, 1, None, None, day, fresh(base, day)),
            ("active-alerts", ACTIVE, alerts_page, None, None, day, fresh(base, day)),
            ("active-heating", ACTIVE, heating_page, None, None, day, fresh(base, day)),
            ("active-gitea", ACTIVE, gitea_page, None, None, day, fresh(base, day)),
            ("active-printer", ACTIVE, printer_page, None, None, day,
             printer(fresh(base, day), day)),
            ("active-critical", ACTIVE, 0, None, None, day, critical(fresh(base, day))),
            ("active-stale", ACTIVE, 0, None, None, day, stale(fresh(base, day))),
            ("active-week", ACTIVE, 0, "week", None, day, fresh(base, day)),
            ("active-rooms", ACTIVE, 0, "rooms", None, day, fresh(base, day)),
            ("active-trends", ACTIVE, 0, "trends", None, afternoon, fresh(base, afternoon)),
            ("active-system", ACTIVE, 0, "system", None, afternoon, fresh(base, afternoon)),
            ("active-system-network", ACTIVE, 0, "system_network", None, afternoon,
             fresh(base, afternoon)),
            ("active-notifications", ACTIVE, 0, "notifications", None, day,
             critical(fresh(base, day))),
            ("options", ACTIVE, 0, "options", None, day, fresh(base, day)),
            ("power-confirm", ACTIVE, 0, "confirm", "shutdown", day, fresh(base, day)),
            ("focus-choose", ACTIVE, 0, "focus", None, day, fresh(base, day))):
        app.mode, app.page, app.level = mode, page, None
        app.overlay, app.power_action = overlay, action
        app.source.state.data = data
        app.pages_shown = app.source.state.pages()
        app.source.state.fetched_at = now
        flip.shown, flip.prev = None, ""
        app.render(now, wall)
        path = out_dir / f"light-{name}{suffix}"
        pygame.image.save(app.surface, str(path))
        print(path)
    pygame.quit()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--snapshot", metavar="DIR", type=Path,
                        help="render every screen to DIR as an image and exit")
    args = parser.parse_args(argv)
    STARTUP["process"] = process_started()
    startup_mark("imports")              # pygame, yaml and sources are loaded by now
    logging.basicConfig(level=os.environ.get("DESK_DISPLAY_LOG", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    config = Config.load(CONFIG_PATH)
    if args.snapshot:
        backend = "headless"
    else:
        backend = os.environ.get("DESK_DISPLAY_BACKEND",
                                 config.get("display.backend", "kmsdrm"))
    app = App(config, backend)
    if args.snapshot:
        return snapshot(app, args.snapshot)
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
