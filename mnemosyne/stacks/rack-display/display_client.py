#!/usr/bin/env python3
"""rack-display client.

Drives the 1280x400 rack panel from a state document produced by the
renderer. Everything except the DASHBOARD screen is drawn locally, so the
panel keeps telling the truth when the renderer is unreachable.

Screens:
    IDLE       wordmark plus one status dot per host, breathing, drifting
    DIM        a single low dot. Proves the host is alive without the backlight
    DASHBOARD  the rendered panel, or a local fallback if it cannot be fetched
    ALERT      full-bleed critical or stale takeover, drawn locally, ignores touch

The page "system" is drawn here too, not in panels/: host facts, stay awake,
restarting this client and restarting or shutting down Mnemosyne. Its buttons
answer the panel only; mirror clicks carry no position and never reach them.

The notification centre (#95) is a shade over DASHBOARD, pulled down from the
top or opened by a tap on its pill: what fires now, then the collector's feed
of the last days on sheets of two columns. Opening it marks the feed read.

Dry run on a desktop:
    RACK_DISPLAY_BACKEND=window \\
    RACK_DISPLAY_STATE=file://$PWD/mock_state.json \\
    python3 display_client.py

Keys in window mode: 1 idle, 2 dashboard, 3 alert, 4 dim, q quit.
"""

from __future__ import annotations

import io
import json
import logging
import math
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pygame
import yaml

import panels
import panels.base
from mirror import Mirror
from panels.base import Canvas, font_file, load_fonts

LOG = logging.getLogger("rack-display")

CONFIG_PATH = Path(os.environ.get("RACK_DISPLAY_CONFIG", "display.yml"))

# Screen identifiers. Kept as plain strings so they can appear in the
# heartbeat metric without a translation table.
IDLE, DIM, DASHBOARD, ALERT = "idle", "dim", "dashboard", "alert"
BOOT = "boot"

# The page the client draws itself (see the module docstring).
SYSTEM_PAGE = "system"
# Fixed choices, not config: the point is one quick tap while working at the rack.
AWAKE_CHOICES = ((1800.0, "30 min"), (3600.0, "60 min"))
# A dialog nobody answers cancels itself.
DIALOG_TIMEOUT = 10.0
# A finger moving sideways by PAGE_SLOP_PX, clearly more than up or down,
# drags the page in DASHBOARD; let go, it goes on to the neighbour after a
# flick of FLICK_PX_S that way or past a third of the width, else back.
# Smaller than input.swipe_px: the page follows before a swipe would count.
PAGE_SLOP_PX = 24
FLICK_PX_S = 400.0
# A finger still down keeps input polled at display.fps; should its lift
# get lost, the panel drops back to its rest rate after this long.
TOUCH_LOST_S = 10.0
# The notification centre (#95) is a shade over the dashboard: a finger
# moving down by PULL_SLOP_PX, clearly more than sideways, from the top
# PULL_ZONE_PX (~12 mm) pulls it, on DASHBOARD or IDLE; on the open centre
# moving up pushes it back, from anywhere. Let go, it goes the way a flick
# sent it, else open past a third (pulled) or two thirds (pushed).
PULL_ZONE_PX = 80
PULL_SLOP_PX = 16
# The pill is its handle, at the top centre while it is closed; a tap
# within PILL_TAP of it opens the centre. Below 56 px: the system page's
# buttons start at 70.
PILL_Y = 12
PILL_W, PILL_W_NEW, PILL_H = 96, 160, 6
PILL_TAP = (320, 56)
# An unread feed entry makes the pill grow wide once (PILL_GROW_S), then
# fade towards the background and back PILL_PULSES times, again every
# animation.pill_repeat until the centre is opened. Between pulses it is
# still: a pill pulsing on would keep the panel at display.fps.
PILL_GROW_S = 0.45
PILL_PULSES = 3
PILL_PULSE_S = 1.2
# When the centre was last opened (Unix time); newer entries are new. In
# the unit's StateDirectory; a dry run without one keeps it in memory.
FEED_READ_PATH = (Path(os.environ["STATE_DIRECTORY"].split(":")[0]) / "feed_read"
                  if os.environ.get("STATE_DIRECTORY") else None)
# Allowed for the group rack-power by mnemosyne/polkit/50-rack-power.rules.
# "client" has no command: the process ends and Restart=always starts it again.
POWER_COMMANDS = {"restart": ["systemctl", "reboot"],
                  "shutdown": ["systemctl", "poweroff"]}
POWER_TEXT = {
    "restart": {
        "verb": "Restart",
        "question": "Restart Mnemosyne now?",
        "note": ["Every service and the monitoring are gone",
                 "until it is back up."],
        "busy": "Restarting Mnemosyne…",
    },
    "shutdown": {
        "verb": "Shut down",
        "question": "Shut down Mnemosyne now?",
        "note": ["Every service and the monitoring stop; Daidalos stays on.",
                 "Cut power once the picture is gone."],
        "busy": "Shutting down Mnemosyne…",
    },
    "client": {
        "verb": "Restart",
        "question": "Restart the display client?",
        "note": ["The panel is gone for about five seconds."],
        "busy": "Restarting the display…",
    },
}


# --------------------------------------------------------------------------
# configuration
# --------------------------------------------------------------------------

_DURATION = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h)?\s*$")
_UNITS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}


def parse_duration(value: Any, default: float = 0.0) -> float:
    """Accept 5, "5s", "15m", "10h" and return seconds. 0 means "never"."""
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return float(value)
    match = _DURATION.match(str(value))
    if not match:
        raise ValueError(f"unparseable duration: {value!r}")
    return float(match.group(1)) * _UNITS.get(match.group(2) or "s", 1.0)


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def scale(colour: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    return tuple(max(0, min(255, int(c * factor))) for c in colour)  # type: ignore[return-value]


def lerp(a: tuple[int, int, int], b: tuple[int, int, int],
         t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


def age_text(seconds: float) -> str:
    """12 min, 5 h, 3 d."""
    if seconds < 3600:
        return f"{max(1, round(seconds / 60))} min"
    if seconds < 172800:
        return f"{round(seconds / 3600)} h"
    return f"{round(seconds / 86400)} d"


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
    def load(cls, path: Path) -> "Config":
        if not path.exists():
            LOG.warning("no config at %s, falling back to built-in defaults", path)
            return cls({})
        with path.open(encoding="utf-8") as handle:
            return cls(yaml.safe_load(handle) or {})


# --------------------------------------------------------------------------
# state source
# --------------------------------------------------------------------------

@dataclass
class State:
    """The last successfully fetched state document, plus its age."""

    data: dict = field(default_factory=dict)
    fetched_at: float = 0.0
    ever_fetched: bool = False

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
    def feed(self) -> list[dict]:
        """The collector's feed entries, newest first."""
        return (self.data.get("feed") or {}).get("items", [])

    @property
    def feed_days(self) -> int:
        return int((self.data.get("feed") or {}).get("days", 7))

    def age(self, now: float) -> float:
        return now - self.fetched_at if self.ever_fetched else float("inf")

    def is_stale(self, now: float, threshold: float) -> bool:
        return self.age(now) > threshold

    def worst_alert(self) -> dict | None:
        """Highest-severity firing alert, critical before warning."""
        ranked = sorted(
            self.alerts,
            key=lambda a: 0 if a.get("severity") == "critical" else 1,
        )
        return ranked[0] if ranked else None

    def has_critical(self) -> bool:
        return any(a.get("severity") == "critical" for a in self.alerts)


class StateSource:
    """Polls the renderer. Never raises into the render loop."""

    def __init__(self, state_url: str, interval: float):
        self.state_url = state_url
        self.interval = interval
        self.state = State()
        self.last_error: str | None = None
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
            # The text is kept only for the boot diagnostics.
            LOG.warning("state fetch failed: %s", exc)
            reason = getattr(exc, "reason", exc)
            self.last_error = str(getattr(reason, "strerror", None) or reason)
            return
        self.state.data = payload
        self.state.fetched_at = now
        self.state.ever_fetched = True
        self.last_error = None


# --------------------------------------------------------------------------
# theme
# --------------------------------------------------------------------------

class Theme:
    DEFAULTS = {
        "bg": "#14161A", "surface": "#1C1F24", "hairline": "#2A2E35",
        "text": "#E6E8EA", "muted": "#868D96", "faint": "#4A5058",
        "bronze": "#C08A3E",
        # Desaturated on purpose: the signature must never be mistaken for a
        # status colour sitting next to the host dots.
        "teal": "#3FA7A0",
        "ok": "#4E9A6A", "warning": "#E0A32E", "critical": "#E04F4F",
    }
    SIZES = {
        "wordmark": 96, "host": 24, "metric": 22,
        "alert_title": 30, "alert_body": 20, "small": 18, "tiny": 15,
    }

    def __init__(self, config: Config):
        palette = {**self.DEFAULTS, **(config.get("theme") or {})}
        for name, value in palette.items():
            setattr(self, name, hex_to_rgb(value))
        sizes = {**self.SIZES, **(config.get("typography.sizes") or {})}
        sans = config.get("typography.sans", "IBM Plex Sans")
        mono = config.get("typography.mono", "IBM Plex Mono")
        self.fonts = {
            "wordmark": self._font(sans, sizes["wordmark"], bold=True),
            "host": self._font(sans, sizes["host"]),
            "metric": self._font(mono, sizes["metric"]),
            "alert_title": self._font(sans, sizes["alert_title"], bold=True),
            "alert_body": self._font(sans, sizes["alert_body"]),
            "small": self._font(sans, sizes["small"]),
            "small_mono": self._font(mono, sizes["small"]),
            "tiny": self._font(sans, sizes["tiny"]),
        }

    @staticmethod
    def _font(family: str, size: int, bold: bool = False) -> pygame.font.Font:
        """Resolve a family, falling back to whatever the host actually has.
        Through fontconfig, see panels.base.font_file."""
        path = font_file(family, bold)
        if path:
            return pygame.font.Font(path, size)
        LOG.warning("font %r not installed, using default face", family)
        return pygame.font.Font(None, size)

    def status_colour(self, state: str) -> tuple[int, int, int]:
        return {
            "up": self.ok,
            "ok": self.ok,
            "warning": self.warning,
            "down": self.critical,
            "critical": self.critical,
        }.get(state, self.muted)


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------

class Renderer:
    def __init__(self, surface: pygame.Surface, theme: Theme, config: Config):
        self.surface = surface
        self.theme = theme
        self.width, self.height = surface.get_size()
        self.drift_px = float(config.get("burn_in.drift_px", 20))
        self.drift_cycle = parse_duration(config.get("burn_in.cycle"), 600.0)
        self._boot_note = ""
        self.dim_brightness = float(config.get("blank.brightness", 0.06))
        self.dim_drifts = bool(config.get("blank.drift", True))

    def retarget(self, surface: pygame.Surface) -> None:
        """Point drawing at another surface — used to render the incoming page
        off-screen while the outgoing one is still visible."""
        self.surface = surface
        self.canvas.s = surface

    def touch_ring(self, pos, age: float, duration: float) -> None:
        """Immediate acknowledgement. The panel has no haptics and taps inside
        the debounce window are dropped, so without this you tap, see nothing,
        tap again, and the second one is swallowed too."""
        progress = min(age / duration, 1.0)
        radius = int(10 + 50 * (1 - (1 - progress) ** 3))
        alpha = int(150 * (1 - progress))
        if alpha <= 0:
            return
        size = radius * 2 + 6
        layer = pygame.Surface((size, size), pygame.SRCALPHA)
        pygame.draw.circle(layer, (*self.theme.bronze, alpha),
                           (size // 2, size // 2), radius, 3)
        self.surface.blit(layer, (pos[0] - size // 2, pos[1] - size // 2))

    def pager(self, index: int, count: int, age: float, duration: float) -> None:
        """Position feedback, deliberately transient.

        The seven dots on IDLE already mean host status and on BOOT mean a
        chase light. A third permanent meaning here would be one too many —
        showing these only right after a page change keeps them unambiguous,
        and avoids fighting the container grid for the bottom rows.
        """
        if count < 2:
            return
        fade = 1.0 if age < duration - 0.4 else max(0.0, (duration - age) / 0.4)
        spacing, radius = 20, 4
        width = count * spacing + 24
        y = self.height - 23
        scrim = pygame.Surface((width, 22), pygame.SRCALPHA)
        pygame.draw.rect(scrim, (*self.theme.bg, int(210 * fade)),
                         (0, 0, width, 22), border_radius=11)
        self.surface.blit(scrim, (self.width / 2 - width / 2, y - 11))
        start = self.width / 2 - (count - 1) * spacing / 2
        for i in range(count):
            colour = self.theme.bronze if i == index else self.theme.faint
            self._dot((start + i * spacing, y), scale(colour, fade), radius=radius)

    def drift(self, now: float) -> tuple[float, float]:
        """Slow Lissajous offset. Vertical travel is smaller — only 400px tall."""
        if self.drift_cycle <= 0:
            return 0.0, 0.0
        phase = 2 * math.pi * (now % self.drift_cycle) / self.drift_cycle
        return (
            math.sin(phase) * self.drift_px,
            math.cos(phase * 1.7) * self.drift_px * 0.4,
        )

    @staticmethod
    def breath(now: float, period: float = 4.0, low: float = 0.55) -> float:
        """low..1.0, eased. Slow enough to read as breathing, not blinking."""
        return low + (1 - low) * (0.5 + 0.5 * math.sin(2 * math.pi * now / period))

    def _text(self, text: str, font: str, colour, pos, align: str = "left"):
        surf = self.theme.fonts[font].render(text, True, colour)
        rect = surf.get_rect()
        setattr(rect, {"left": "topleft", "right": "topright",
                       "center": "midtop"}[align], pos)
        self.surface.blit(surf, rect)
        return rect

    def _dot(self, centre, colour, radius: int = 6, halo: bool = False,
             pulse: float | None = None):
        """pulse is a 0..1 brightness factor; only non-ok dots ever get one, so
        a calm panel stays completely still."""
        x, y = int(centre[0]), int(centre[1])
        if pulse is not None:
            colour = scale(colour, pulse)
        if halo:
            glow = pygame.Surface((radius * 6, radius * 6), pygame.SRCALPHA)
            pygame.draw.circle(glow, (*colour, 60), (radius * 3, radius * 3), radius * 3)
            self.surface.blit(glow, (x - radius * 3, y - radius * 3))
        pygame.draw.circle(self.surface, colour, (x, y), radius)

    # -- screens ----------------------------------------------------------

    def idle(self, state: State, now: float) -> None:
        t = self.theme
        self.surface.fill(t.bg)
        dx, dy = self.drift(now)
        cx, cy = self.width / 2 + dx, self.height / 2 + dy

        # The wordmark is the only loud element; it never encodes status.
        mark = t.fonts["wordmark"].render("TALOS", True, scale(t.bronze, self.breath(now)))
        mark_rect = mark.get_rect(center=(cx, cy - 26))
        self.surface.blit(mark, mark_rect)
        self._shimmer(mark, mark_rect, now)

        hosts = state.hosts
        if hosts:
            spacing = 34
            start = cx - (len(hosts) - 1) * spacing / 2
            for index, host in enumerate(hosts):
                host_state = host.get("state", "unknown")
                colour = t.status_colour(host_state)
                attention = host_state in ("down", "critical", "warning")
                self._dot(
                    (start + index * spacing, cy + 62),
                    colour,
                    radius=6,
                    halo=attention,
                    # Slow enough to read as breathing rather than flashing.
                    pulse=self.breath(now, period=2.2) if attention else None,
                )

        # Signature, small and quiet, below the dots and well away from them.
        # Its own slow rhythm rather than the wordmark's, so the two drift in
        # and out of phase instead of pulsing in lockstep.
        self._text("<user>", "small",
                   scale(t.teal, self.breath(now, period=5.5, low=0.38)),
                   (cx, cy + 92), "center")

    # A sweep of light across bronze, every SHIMMER_PERIOD seconds. Talos was
    # a bronze automaton, so this is the one ornament with a reason to exist.
    # Outside the window it costs nothing at all.
    SHIMMER_PERIOD = 26.0
    SHIMMER_DURATION = 1.4

    def _shimmer(self, mark: pygame.Surface, rect: pygame.Rect,
                 now: float) -> None:
        phase = now % self.SHIMMER_PERIOD
        if phase >= self.SHIMMER_DURATION:
            return
        progress = phase / self.SHIMMER_DURATION
        width, height = mark.get_size()
        half = max(10.0, width * 0.22)
        centre = -half + (width + 2 * half) * progress

        # Straight vertical columns, one per x. Slanted lines overlapped each
        # other on the alpha surface and the later line simply overwrote the
        # earlier one's alpha, which turned the gradient into a flat block.
        band = pygame.Surface((width, height), pygame.SRCALPHA)
        for x in range(max(0, int(centre - half)),
                       min(width, int(centre + half) + 1)):
            falloff = 1.0 - abs(x - centre) / half
            alpha = int(150 * falloff * falloff)
            if alpha > 0:
                pygame.draw.line(band, (255, 255, 255, alpha),
                                 (x, 0), (x, height))

        # font.render carries the glyph shape in the alpha channel only — the
        # RGB plane is the text colour everywhere, including between letters.
        # BLEND_RGBA_ADD ignores alpha, so adding this surface painted a solid
        # rectangle. Build a lit copy and let normal alpha blending mask it.
        highlight = mark.copy()
        highlight.fill((255, 228, 176), special_flags=pygame.BLEND_RGB_MAX)
        highlight.blit(band, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        self.surface.blit(highlight, rect)

    def dim(self, now: float) -> None:
        """Practically dark, but a dead host still looks different from a quiet one."""
        t = self.theme
        self.surface.fill(scale(t.bg, 0.4))
        dx, dy = self.drift(now) if self.dim_drifts else (0.0, 0.0)
        colour = scale(t.bronze, self.dim_brightness * self.breath(now, period=6.0))
        self._dot((self.width / 2 + dx, self.height / 2 + dy), colour, radius=5)

    def boot(self, now: float, elapsed: float, grace: float,
             checks: list[tuple[str, str, bool]]) -> None:
        """Shown until the first state document arrives.

        A cold boot starts this client before the collector, and treating that
        as a data outage produced a red wall on every reboot. This is a grace
        period, not a suppression: once `grace` runs out the normal stale
        handling takes over, and after the first successful poll this screen
        never returns.

        The accent walks from bronze toward amber as the grace expires, so a
        boot that is stuck looks wrong before it turns red — rather than
        staying friendly for ninety seconds and then alarming without warning.
        """
        t = self.theme
        self.surface.fill(t.bg)
        progress = min(elapsed / grace, 1.0) if grace > 0 else 0.0
        accent = lerp(t.bronze, t.warning, progress)
        dx, dy = self.drift(now)
        cx = self.width / 2 + dx * 0.3

        mark = t.fonts["wordmark"].render("TALOS", True, accent)
        self.surface.blit(mark, mark.get_rect(center=(cx, 168 + dy * 0.3)))

        # Same seven dots as IDLE, but chasing instead of reporting — the
        # transition into service is then just the light stopping.
        spacing, count = 34, 7
        lead = int(now * 4) % count
        start = cx - (count - 1) * spacing / 2
        for index in range(count):
            distance = (index - lead) % count
            self._dot((start + index * spacing, 236 + dy * 0.3),
                      scale(accent, max(0.18, 1.0 - distance * 0.22)), radius=6)

        reason = f"  \u00b7  {self._boot_note}" if self._boot_note else ""
        self._text(f"waiting for collector  \u00b7  {elapsed:.0f}s{reason}",
                   "small", t.muted, (cx, 274 + dy * 0.3), "center")

        # Diagnostics only once waiting stops being normal. Useful exactly
        # when something is wrong, invisible the rest of the time.
        if progress < 0.5:
            return
        fade = min((progress - 0.5) / 0.15, 1.0)
        y = 300
        for label, value, ok in checks:
            colour = t.ok if ok else accent
            self._dot((470, y + 8), scale(colour, fade), radius=4)
            self._text(label, "tiny", scale(t.muted, fade), (490, y))
            self._text(value, "small_mono", scale(colour, fade), (810, y - 2),
                       "right")
            y += 24

    def alert_band(self, state: State, now: float, stale: bool) -> None:
        """Red band drawn over whatever screen is showing.

        Once acknowledged the takeover steps aside, but the alert must stay
        visible on every screen — so this is an overlay rather than a mode.
        With several alerts firing it rotates, because a band that only ever
        names the first one hides the rest.
        """
        t = self.theme
        dx, dy = self.drift(now)
        band_h = 46
        top = self.height - band_h + dy * 0.3

        if stale:
            headline, detail = "NO DATA", f"last update {int(state.age(now))}s ago"
            colour = scale(t.critical, 0.6)
        else:
            alerts = state.alerts or [{}]
            index = int(now / 4.0) % len(alerts)   # rotate, ~4s per alert
            alert = alerts[index]
            headline = alert.get("name", "Critical")
            detail = alert.get("instance", "")
            if len(alerts) > 1:
                detail = f"{detail}   {index + 1}/{len(alerts)}"
            colour = t.critical if alert.get("severity") == "critical" else t.warning

        band = pygame.Surface((self.width, band_h))
        band.fill(colour)
        self.surface.blit(band, (0, top))

        white = (255, 255, 255)
        self._text(headline, "alert_body", white, (28 + dx, top + 12))
        if detail:
            self._text(detail, "small", scale(white, 0.85),
                       (self.width - 28 + dx, top + 14), "right")

    def alert(self, state: State, now: float, stale: bool) -> None:
        """Full bleed. Readable from the cellar door, and touch cannot dismiss it."""
        t = self.theme
        self.surface.fill(t.critical if not stale else scale(t.critical, 0.55))
        dx, dy = self.drift(now)

        if stale:
            headline = "No data"
            detail = "Renderer unreachable"
            age = state.age(now)
            meta = "never fetched" if age == float("inf") else f"last update {int(age)}s ago"
        else:
            alert = state.worst_alert() or {}
            headline = alert.get("name", "Critical")
            detail = alert.get("instance", "")
            meta = alert.get("summary", "")

        white = (255, 255, 255)
        self._text(headline, "wordmark", white, (self.width / 2 + dx, 108 + dy), "center")
        if detail:
            self._text(detail, "alert_title", scale(white, 0.92),
                       (self.width / 2 + dx, 226 + dy), "center")
        if meta:
            # Never below 0.85 here: light-on-red loses contrast fast and this
            # line has to stay legible from across the cellar.
            self._text(meta, "alert_body", scale(white, 0.85),
                       (self.width / 2 + dx, 274 + dy), "center")

    def dashboard(self, state: State, now: float, page: str) -> None:
        """Delegates to panels/. There is no fallback path any more: the client
        draws, so "renderer unreachable" cannot happen — only "no data", which
        the stale handling already covers."""
        self.surface.fill(self.theme.bg)
        draw = panels.get(page)
        if draw is None:
            self._text(f"unknown panel: {page}", "host", self.theme.critical,
                       (self.width / 2, 180), "center")
            return
        draw(self.canvas, state.data, now)

    # -- notification centre ----------------------------------------------
    # Two columns of 576 px: three did not fit title and time (~460 px).
    # An entry with a detail line takes 60 px, without 40; a day header 30.
    # Sheets instead of scrolling: the list flows down the left column, then
    # the right one, then onto the next sheet, newest first.

    CENTRE_LEFT, CENTRE_COL_W, CENTRE_GAP = 40, 576, 48
    CENTRE_TOP, CENTRE_BOTTOM = 56, 372
    DAY_H, ROW_H, LINE_H = 30, 60, 40

    def _fit(self, text: str, font: str, width: int) -> str:
        """text, cut to width with an ellipsis."""
        face = self.theme.fonts[font]
        if face.size(text)[0] <= width:
            return text
        while text and face.size(text + "…")[0] > width:
            text = text[:-1]
        return text.rstrip() + "…"

    @staticmethod
    def feed_day(at: float, wall: datetime) -> str:
        day = datetime.fromtimestamp(at)
        days = (wall.date() - day.date()).days
        return "Today" if days == 0 else "Yesterday" if days == 1 else f"{day:%A} {day.day}"

    def centre_sheets(self, state: State, wall: datetime) -> list[list[list[tuple]]]:
        """The centre's sheets, each a list of up to two columns, each a list
        of (y, day header, firing, item): what fires now first, critical
        first, then the feed. A day that runs on into the next column
        repeats its header there."""
        active = sorted(state.alerts,
                        key=lambda a: 0 if a.get("severity") == "critical" else 1)
        rows = [(f"Active · {len(active)}", True, alert) for alert in active]
        rows += [(self.feed_day(item.get("at", 0), wall), False, item)
                 for item in state.feed]
        columns: list[list[tuple]] = []
        column: list[tuple] = []
        y, section = self.CENTRE_TOP, None
        for title, firing, item in rows:
            height = self.ROW_H if firing or item.get("detail") else self.LINE_H
            gap = 6 if section is not None and title != section else 0
            need = height + (self.DAY_H + gap if title != section else 0)
            if column and y + need > self.CENTRE_BOTTOM:
                columns.append(column)
                column, y, section, gap = [], self.CENTRE_TOP, None, 0
            if title != section:
                y += gap
                column.append((y, title, False, None))
                y, section = y + self.DAY_H, title
            column.append((y, None, firing, item))
            y += height
        if column:
            columns.append(column)
        return [columns[i:i + 2] for i in range(0, len(columns), 2)] or [[]]

    def centre(self, sheets: list, index: int, days: int, wall: datetime,
               new_after: float) -> None:
        """One sheet of the notification centre. Top left the time and date,
        top right how far the feed reaches and which sheet this is. A
        bronze dot marks an entry newer than new_after, a filled dot what
        fires now, a ring what is over."""
        t = self.theme
        index = min(index, len(sheets) - 1)   # the feed shrank under an open sheet
        self.surface.fill(t.surface)
        clock = self._text(f"{wall:%H:%M}", "small", t.text, (self.CENTRE_LEFT, 16))
        self._text(f"{wall:%a} {wall.day} {wall:%b}", "small", t.muted,
                   (clock.right + 12, 16))
        reach = f"last {days} days"
        if len(sheets) > 1:
            reach += f"  ·  {index + 1}/{len(sheets)}"
        self._text(reach, "small", t.muted, (self.width - self.CENTRE_LEFT, 16), "right")
        sheet = sheets[index]
        if not sheet:
            self._text(f"All systems ok  ·  nothing new in {days} days", "host",
                       t.muted, (self.width / 2, 180), "center")
            return
        middle = self.width // 2
        if len(sheet) > 1:
            pygame.draw.line(self.surface, t.hairline,
                             (middle, self.CENTRE_TOP), (middle, self.CENTRE_BOTTOM))
        for number, column in enumerate(sheet):
            left = self.CENTRE_LEFT + number * (self.CENTRE_COL_W + self.CENTRE_GAP)
            right = left + self.CENTRE_COL_W
            for y, title, firing, item in column:
                if item is None:
                    label = self._text(title, "small", t.muted, (left, y))
                    pygame.draw.line(self.surface, t.hairline,
                                     (label.right + 12, label.centery),
                                     (right, label.centery))
                else:
                    self.centre_entry(left, right, y, firing, item, wall, new_after)

    def centre_entry(self, left: int, right: int, y: int, firing: bool,
                     item: dict, wall: datetime, new_after: float) -> None:
        t = self.theme
        mid = y + 16
        if firing:
            colour = t.status_colour(item.get("severity", ""))
            self._dot((left + 10, mid), colour, radius=6)
            since = item.get("since")
            when = f"since {age_text(wall.timestamp() - since)}" if since else ""
            title = item.get("name", "?")
            detail = " · ".join(part for part in (item.get("instance"), item.get("summary"))
                                if part)
        else:
            colour = (t.ok if item.get("kind") == "backup"
                      and item.get("severity") == "ok"
                      else t.status_colour(item.get("severity", "")))
            pygame.draw.circle(self.surface, colour, (left + 10, mid), 6, 2)
            when = f"{datetime.fromtimestamp(item.get('at', 0)):%H:%M}"
            if item.get("start"):
                when = f"{datetime.fromtimestamp(item['start']):%H:%M}–{when}"
            title, detail = item.get("title", "?"), item.get("detail", "")
        stamp = self._text(when, "small", t.muted, (right, y + 5), "right")
        if not firing and item.get("at", 0) > new_after:
            self._dot((stamp.left - 14, mid), t.bronze, radius=4)
        self._text(self._fit(title, "host", stamp.left - 28 - (left + 32)), "host",
                   t.text, (left + 32, y))
        if detail:
            self._text(self._fit(detail, "small", right - left - 32), "small", t.muted,
                       (left + 32, y + 31))

    def pill(self, centre: tuple[float, float], width: int, colour) -> None:
        """The notification centre's handle."""
        rect = pygame.Rect(0, 0, width, PILL_H)
        rect.center = (int(centre[0]), int(centre[1]))
        pygame.draw.rect(self.surface, colour, rect, border_radius=PILL_H // 2)

    # -- system page ------------------------------------------------------
    # Buttons are at least 80 px tall, ~12 mm on this panel. Every drawing
    # method returns its tap areas as (rect, action), first match wins.

    def button(self, rect: pygame.Rect, label: str, action: tuple, hits: list,
               active: bool = False, fill=None, colour=None,
               border: bool = True) -> None:
        t = self.theme
        pygame.draw.rect(self.surface, fill or t.surface, rect, border_radius=10)
        if border:
            pygame.draw.rect(self.surface, t.bronze if active else t.hairline,
                             rect, width=2, border_radius=10)
        surf = t.fonts["host"].render(
            label, True, colour or (t.bronze if active else t.text))
        self.surface.blit(surf, surf.get_rect(center=rect.center))
        hits.append((rect, action))

    def system_page(self, rows: list[tuple[str, str, bool]],
                    awake_choice: float, awake_note: str) -> list:
        """Facts on the left, stay awake and the power actions on the right."""
        t = self.theme
        hits: list = []
        self.surface.fill(t.bg)
        self._text("Mnemosyne", "alert_title", t.text, (40, 36))
        y = 104
        for label, value, ok in rows:
            self._dot((48, y + 12), t.ok if ok else t.warning, radius=5)
            self._text(label, "tiny", t.muted, (66, y + 3))
            self._text(value, "small_mono", t.text if ok else t.warning,
                       (170, y))
            y += 50
        pygame.draw.line(self.surface, t.hairline, (620, 32), (620, 368))

        self._text("Stay awake", "small", t.muted, (660, 36))
        choices = [*AWAKE_CHOICES, (0.0, "Off")]
        for index, (seconds, label) in enumerate(choices):
            self.button(pygame.Rect(660 + index * 200, 70, 180, 80), label,
                        ("awake", seconds), hits,
                        active=seconds == awake_choice)
        self._text(awake_note, "small", t.text if awake_choice else t.muted,
                   (660, 164))
        pygame.draw.line(self.surface, t.hairline, (660, 214), (1240, 214))
        self.button(pygame.Rect(660, 244, 280, 90), "Restart display",
                    ("client",), hits)
        self.button(pygame.Rect(960, 244, 280, 90), "Restart or shut down",
                    ("power",), hits)
        return hits

    def power_dialog(self, stage: str, action: str, error: str) -> list:
        """Two steps: choose, then confirm. The confirm button takes the side
        the choice was not on and Cancel takes its place, so a double tap on
        the choice lands on Cancel. A tap beside the panel cancels too.
        Same layout as the power dialog on Eos."""
        t = self.theme
        hits: list = []
        shade = pygame.Surface((self.width, self.height))
        shade.fill((0, 0, 0))
        shade.set_alpha(170)
        self.surface.blit(shade, (0, 0))
        panel = pygame.Rect(self.width // 2 - 360, 30, 720, 340)
        pygame.draw.rect(self.surface, t.surface, panel, border_radius=16)
        pygame.draw.rect(self.surface, t.hairline, panel, width=2, border_radius=16)
        left = pygame.Rect(panel.x + 40, panel.y + 110, 300, 96)
        right = pygame.Rect(panel.right - 340, panel.y + 110, 300, 96)
        bottom = pygame.Rect(panel.centerx - 130, panel.bottom - 96, 260, 72)
        title_at = (panel.centerx, panel.y + 26)
        text = POWER_TEXT.get(action, POWER_TEXT["restart"])
        if stage == "choose":
            self._text("Mnemosyne", "alert_title", t.text, title_at, "center")
            self.button(left, "Restart", ("choose", "restart"), hits)
            self.button(right, "Shut down", ("choose", "shutdown"), hits)
            self.button(bottom, "Cancel", ("close",), hits, colour=t.muted,
                        border=False)
        elif stage == "confirm":
            self._text(text["question"], "alert_title", t.text, title_at, "center")
            for index, line in enumerate(text["note"]):
                self._text(line, "small", t.muted,
                           (panel.centerx, panel.y + 76 + index * 24), "center")
            chosen, other = (right, left) if action == "shutdown" else (left, right)
            fill, colour = {"restart": (t.warning, t.bg),
                            "shutdown": (t.critical, t.text)}.get(
                                action, (t.text, t.bg))
            self.button(other.move(0, 40), text["verb"], ("confirm",), hits,
                        fill=fill, colour=colour, border=False)
            self.button(chosen.move(0, 40), "Cancel", ("close",), hits)
        else:                                        # failed
            self._text(f"{text['verb']} failed", "alert_title", t.text,
                       title_at, "center")
            message = error if len(error) <= 64 else error[:63] + "…"
            self._text(message, "small", t.muted,
                       (panel.centerx, panel.y + 100), "center")
            self.button(bottom, "OK", ("close",), hits)
        hits.append((panel, ("none",)))              # the panel itself does not cancel
        return hits

    def power_busy(self, line: str) -> None:
        """While systemd stops everything."""
        t = self.theme
        self.surface.fill(t.bg)
        mark = t.fonts["wordmark"].render("TALOS", True, t.bronze)
        self.surface.blit(mark, mark.get_rect(center=(self.width / 2, 168)))
        self._text(line, "small", t.muted, (self.width / 2, 236), "center")


# --------------------------------------------------------------------------
# heartbeat
# --------------------------------------------------------------------------

class Heartbeat:
    """A crashed client looks exactly like a switched-off display. This is
    what makes the difference visible to Prometheus."""

    def __init__(self, path: str | None, interval: float):
        self.path = Path(path) if path else None
        self.interval = interval
        self._next = 0.0

    def tick(self, now: float, screen: str, stale: bool) -> None:
        """`now` is the monotonic clock the render loop runs on — right for
        scheduling, wrong for the metric. A name ending in _timestamp_seconds
        has to carry wall clock time, or `time() - heartbeat` compares an
        epoch against seconds-since-boot and the alert fires permanently."""
        if self.path is None or now < self._next:
            return
        self._next = now + self.interval
        stamp = time.time()
        body = (
            "# HELP rack_display_up Display client liveness.\n"
            "# TYPE rack_display_up gauge\n"
            "rack_display_up 1\n"
            "# HELP rack_display_state_stale Renderer data considered stale.\n"
            "# TYPE rack_display_state_stale gauge\n"
            f"rack_display_state_stale {int(stale)}\n"
            "# HELP rack_display_heartbeat_timestamp_seconds Last client tick.\n"
            "# TYPE rack_display_heartbeat_timestamp_seconds gauge\n"
            f"rack_display_heartbeat_timestamp_seconds {stamp:.0f}\n"
            f'rack_display_screen{{screen="{screen}"}} 1\n'
        )
        try:
            tmp = self.path.with_suffix(".prom.tmp")
            tmp.write_text(body, encoding="utf-8")
            tmp.replace(self.path)  # atomic; the collector never sees a partial file
        except OSError as exc:
            LOG.warning("heartbeat write failed: %s", exc)


# --------------------------------------------------------------------------
# system page facts — local only, so they still answer when the network or
# the collector does not
# --------------------------------------------------------------------------

def git_commit(repo: Path) -> str:
    """The commit checked out in repo, short, read from .git without running
    git. Read at start, so it is the code that runs: the deploy handler pulls
    but does not restart this client. Same as git_commit() in
    eos/desk-display/desk_client.py."""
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


def uptime_text() -> str:
    try:
        seconds = float(Path("/proc/uptime").read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return "unknown"
    days, rest = divmod(int(seconds), 86400)
    hours, rest = divmod(rest, 3600)
    return f"{days} d {hours} h" if days else f"{hours} h {rest // 60} min"


def network_summary() -> tuple[str, bool]:
    """Interface of the default route, its address and link state. Sends
    nothing: connecting a UDP socket only picks the source address."""
    try:
        lines = Path("/proc/net/route").read_text(encoding="utf-8").splitlines()[1:]
    except OSError:
        return "no routing table", False
    for line in lines:
        fields = line.split()
        if len(fields) > 2 and fields[1] == "00000000":
            iface = fields[0]
            gateway = socket.inet_ntoa(bytes.fromhex(fields[2])[::-1])
            break
    else:
        return "no default route", False
    try:
        link = (Path("/sys/class/net") / iface / "operstate").read_text(
            encoding="utf-8").strip()
    except OSError:
        link = "unknown"
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect((gateway, 9))
            address = probe.getsockname()[0]
    except OSError:
        address = "no address"
    return f"{iface} · {address} · link {link}", link == "up"


# --------------------------------------------------------------------------
# application
# --------------------------------------------------------------------------

class App:
    def __init__(self, config: Config):
        self.config = config
        self.running = True

        backend = os.environ.get("RACK_DISPLAY_BACKEND",
                                 config.get("display.backend", "kmsdrm"))
        self.backend = backend
        if backend == "kmsdrm":
            os.environ.setdefault("SDL_VIDEODRIVER", "kmsdrm")

        # Display and fonts only: pygame.init() also opened the sound card,
        # and its playback thread took a third of the client's CPU on
        # Mnemosyne (2026-11-26) for a panel without a speaker, plus ALSA
        # "underrun occurred" lines in the journal.
        pygame.display.init()
        pygame.font.init()
        size = (int(config.get("display.width", 1280)),
                int(config.get("display.height", 400)))
        flags = pygame.FULLSCREEN if backend == "kmsdrm" else 0
        self.screen = pygame.display.set_mode(size, flags)
        pygame.display.set_caption("rack-display")
        pygame.mouse.set_visible(backend != "kmsdrm")

        self.theme = Theme(config)
        self.renderer = Renderer(self.screen, self.theme, config)
        self.renderer.canvas = Canvas(self.screen, load_fonts())
        self.clock = pygame.time.Clock()
        self.fps = int(config.get("display.fps", 20))

        self.source = StateSource(
            os.environ.get("RACK_DISPLAY_STATE",
                           config.get("source.state_url", "")),
            parse_duration(config.get("source.poll_interval"), 5.0),
        )
        self.stale_after = parse_duration(config.get("source.stale_after"), 60.0)
        # "Never had data" is not the same failure as "lost data". Only the
        # former gets a grace period, and only before the first poll succeeds.
        self.boot_grace = parse_duration(config.get("boot.grace"), 90.0)
        self.started_at = time.monotonic()
        # Design preview of BOOT, driven from the mirror. Never claims to be
        # the real thing: it is time-boxed, reported separately in X-Screen,
        # and any genuine alert or stale condition ends it immediately.
        self.preview_seconds = parse_duration(config.get("boot.preview"), 30.0)
        self.preview_started: float | None = None
        self.dashboard_timeout = parse_duration(config.get("timeouts.dashboard"), 60.0)
        self.idle_timeout = parse_duration(config.get("timeouts.idle"), 900.0)
        self.blank_mode = config.get("blank.mode", "dim")
        self.never_blank_when = set(config.get("blank.never_when") or [])

        self.mirror: Mirror | None = None
        if config.get("mirror.enabled", False):
            self.mirror = Mirror(
                port=int(config.get("mirror.port", 9120)),
                bind=config.get("mirror.bind", "0.0.0.0"),
                min_interval=parse_duration(config.get("mirror.min_interval"), 1.0),
                pages=list(config.get("pages") or ["overview"]),
            )
            self.mirror.start()

        self.heartbeat = Heartbeat(
            config.get("heartbeat.path"),
            parse_duration(config.get("heartbeat.interval"), 30.0),
        )

        now = time.monotonic()
        self.screen_state = IDLE
        self.entered_at = now
        self.forced: str | None = None
        self.pages: list[str] = list(config.get("pages") or ["overview"])
        self.page_index = 0
        # A full-bleed takeover is an event, not a permanent state: it grabs
        # attention once, then collapses to a band so the panel stays usable
        # and the static text stops sitting in one place.
        self.alert_takeover = parse_duration(config.get("alert.takeover"), 600.0)
        self.alert_acked = False
        # Acknowledging stores the names that were seen, not just the first
        # one. The collector sorts only by severity, so with two equally
        # critical alerts the leading entry can swap between polls — which
        # looked like a brand new alert and re-raised an acknowledged
        # takeover several times a second.
        self.alert_acked_names: set[str] = set()
        self.alert_firing_last: frozenset[str] = frozenset()
        # The digitizer exposes an event device AND a mouse emulation, so a
        # single tap produces two events. Without this, one tap skips a page.
        self.touch_debounce = parse_duration(config.get("input.debounce"), 0.35)
        self.last_touch = 0.0
        self.touch_start: tuple[tuple[int, int], float] | None = None
        self.swipe_px = int(config.get("input.swipe_px", 80))
        # The finger (or mouse) the current touch belongs to, see _pointer:
        # only its motion drags the page.
        self.pointer: tuple | None = None
        # A finger dragging the page (see drag_page): its x where the drag
        # began, how far it has moved the page, and its x over the last
        # 0.1 s for a flick. Both pages are drawn once into their buffers
        # and then only moved: drawing them anew every frame would cost the
        # panel code twice per frame for as long as the finger is down.
        self.drag_from: int | None = None
        self.drag_dx = 0
        self.drag_track: list[tuple[float, int]] = []
        self.drag_out = self.screen.copy()
        self.drag_in = self.screen.copy()
        self.drag_in_index: int | None = None

        # Notification centre (#95). The shade's lower edge in pixels from
        # the top; while it moves, the page beneath (shade_under) and the
        # centre (shade_over) are drawn once and only moved, as when
        # dragging pages. shade_drag: (edge, finger y) where the pull began;
        # shade_settle: (start, from, to, duration) of the rest of the way.
        # Open, a sideways drag pages its sheets with the page mechanics.
        self.centre_open = False
        self.sheet_index = 0
        self.shade_edge = 0.0
        self.shade_drag: tuple[float, int] | None = None
        self.shade_settle: tuple[float, float, float, float] | None = None
        self.shade_under = self.screen.copy()
        self.shade_over = self.screen.copy()
        try:
            self.feed_read_at = (float(FEED_READ_PATH.read_text(encoding="utf-8"))
                                 if FEED_READ_PATH else 0.0)
        except (OSError, ValueError):
            self.feed_read_at = 0.0              # never opened: all of it is new
        # The marker as it was when the centre opened: its bronze dots.
        self.centre_new_after = self.feed_read_at
        self.feed_seen: float | None = None      # newest entry the pill knows of
        self.pill_grow: float | None = None
        self.pill_pulse: float | None = None
        self.pill_wide = False
        self.pill_due = False
        self.pill_next = 0.0

        self.anim = bool(config.get("animation.enabled", True))
        self.slide_ms = parse_duration(config.get("animation.slide"), 0.22)
        self.fade_ms = parse_duration(config.get("animation.fade"), 0.18)
        self.ring_ms = parse_duration(config.get("animation.ring"), 0.25)
        self.pager_ms = parse_duration(config.get("animation.pager"), 1.5)
        self.shade_s = parse_duration(config.get("animation.shade"), 0.3)
        self.pill_repeat_s = parse_duration(config.get("animation.pill_repeat"), 120.0)
        self.scratch = self.screen.copy()
        self.prev_frame: pygame.Surface | None = None
        self.trans_kind: str | None = None
        self.trans_start = 0.0
        self.trans_dir = 1
        # Share of the way a slide starts at: above 0 when it finishes a drag.
        self.trans_from = 0.0
        self.ring: tuple[tuple[int, int], float] | None = None
        self.pager_until = 0.0

        # System page. Tap areas of the last frame drawn: a tap hits what
        # the panel showed.
        self.hits: list[tuple[pygame.Rect, tuple]] = []
        self.dialog: str | None = None      # "choose", "confirm", "failed", "busy"
        self.dialog_at = 0.0
        self.power_action = ""              # "restart", "shutdown", "client"
        self.power_error = ""
        self.power_request: str | None = None   # run once the busy frame is up
        # Holds DASHBOARD and keeps IDLE from DIM; the timeouts start at its end.
        self.awake_until = 0.0
        self.awake_choice = 0.0
        self.commit = git_commit(Path(__file__).resolve().parents[3])
        self.started_wall = datetime.now()
        self.info: list[tuple[str, str, bool]] = []
        self.info_at = -math.inf

        signal.signal(signal.SIGTERM, lambda *_: self.stop())
        signal.signal(signal.SIGINT, lambda *_: self.stop())

    def stop(self) -> None:
        self.running = False

    # -- state machine ----------------------------------------------------

    def transition(self, target: str, now: float) -> None:
        if target != self.screen_state:
            LOG.info("%s -> %s", self.screen_state, target)
            self.screen_state = target
            self.entered_at = now

    def blank_permitted(self, state: State, stale: bool) -> bool:
        """The idle timeout must never hide a condition that needs attention."""
        if self.idle_timeout <= 0:
            return False
        if stale and "stale" in self.never_blank_when:
            return False
        if state.overall in self.never_blank_when:
            return False
        return True

    def resolve(self, now: float) -> str:
        state = self.source.state
        stale = state.is_stale(now, self.stale_after)

        # Cold boot: this client starts before the collector container is up.
        if (not state.ever_fetched
                and now - self.started_at < self.boot_grace):
            self.preview_started = None
            return BOOT

        if self.preview_started is not None:
            if (stale or state.has_critical()
                    or now - self.preview_started >= self.preview_seconds):
                self.preview_started = None   # reality wins, always
            else:
                return BOOT

        # ALERT outranks everything and cannot be dismissed by touch.
        if stale or state.has_critical():
            firing = frozenset({"stale"} if stale else {
                a.get("name") for a in state.alerts
                if a.get("severity") == "critical"})

            # Only a CHANGE in the set can start a takeover. Testing "is any
            # name still unacknowledged" instead deadlocked: the flag was
            # cleared on every frame, entered_at never aged, the timeout never
            # fired, and a touch was undone a frame later — the takeover could
            # not be dismissed at all.
            if firing != self.alert_firing_last:
                if firing - self.alert_acked_names:
                    self.alert_acked = False
                    self.entered_at = now
                self.alert_firing_last = firing

            if (not self.alert_acked and self.alert_takeover > 0
                    and now - self.entered_at >= self.alert_takeover):
                self.alert_acked = True
            if self.alert_acked:
                self.alert_acked_names |= firing
            else:
                return ALERT
            # Acknowledged: hand control back to the normal screens. IDLE is
            # the resting state, and alert_band rides on top of whatever shows.
            if self.screen_state == ALERT:
                return IDLE
        else:
            self.alert_acked = False
            self.alert_acked_names.clear()
            self.alert_firing_last = frozenset()

        if self.forced:
            return self.forced

        if self.screen_state in (ALERT, BOOT):
            return IDLE  # the condition cleared, or the boot window closed

        if self.screen_state == DASHBOARD:
            if now - max(self.entered_at, self.awake_until) >= self.dashboard_timeout:
                return IDLE
            return DASHBOARD

        if self.screen_state == IDLE:
            if (now - max(self.entered_at, self.awake_until) >= self.idle_timeout
                    and self.blank_permitted(state, stale)):
                return DIM
            return IDLE

        return self.screen_state  # DIM persists until touched

    def handle_events(self, now: float) -> None:
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                self.stop()
            elif event.type in (pygame.MOUSEBUTTONDOWN, pygame.FINGERDOWN):
                # The digitizer reports as both an event device and a mouse,
                # so one press arrives twice.
                if now - self.last_touch < self.touch_debounce:
                    continue
                self.last_touch = now
                if self.drag_from is not None:
                    self.release_drag(None, now)   # the last finger's lift got lost
                if self.shade_drag is not None:
                    self.release_shade(None, now)
                self.pointer = self._pointer(event)
                self.touch_start = (self._event_pos(event), now)
                if self.anim:
                    self.ring = (self.touch_start[0], now)
            elif event.type in (pygame.MOUSEMOTION, pygame.FINGERMOTION):
                if self.touch_start is not None and self._pointer(event) == self.pointer:
                    self.drag(self._event_pos(event), now)
            elif event.type in (pygame.MOUSEBUTTONUP, pygame.FINGERUP):
                if self.touch_start is None:
                    continue
                start, _ = self.touch_start
                self.touch_start = None
                if self.shade_drag is not None:
                    self.release_shade(self._event_pos(event), now)
                    continue
                if self.drag_from is not None:
                    # A drag ends with the page, never as a swipe or tap.
                    self.release_drag(self._event_pos(event), now)
                    continue
                dx = self._event_pos(event)[0] - start[0]
                if abs(dx) >= self.swipe_px:
                    # Swipe left means "forward", so the incoming page follows
                    # the finger in from the right.
                    self.swipe(-1 if dx > 0 else 1, now)
                else:
                    self.tap(now, start)
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_q:
                    self.stop()
                mapping = {pygame.K_1: IDLE, pygame.K_2: DASHBOARD,
                           pygame.K_3: ALERT, pygame.K_4: DIM}
                if event.key in mapping:
                    self.forced = mapping[event.key]
                    self.transition(self.forced, now)

    def _event_pos(self, event) -> tuple[int, int]:
        """FINGER events carry normalised coordinates, mouse events pixels."""
        if hasattr(event, "pos"):
            return event.pos
        return (int(getattr(event, "x", 0.5) * self.screen.get_width()),
                int(getattr(event, "y", 0.5) * self.screen.get_height()))

    @staticmethod
    def _pointer(event) -> tuple:
        """The finger or mouse an input event belongs to. The debounce keeps
        whichever of the digitizer's two streams pressed first; the other
        one's motion is not followed on top."""
        if event.type in (pygame.FINGERDOWN, pygame.FINGERMOTION, pygame.FINGERUP):
            return ("finger", event.touch_id, event.finger_id)
        return ("mouse",)

    # -- dragging pages -----------------------------------------------------

    def drag(self, pos: tuple[int, int], now: float) -> None:
        """A finger moving. The axis it first moves along decides, until it
        lifts: down from the top or up on the open centre moves the shade,
        sideways drags the page or the centre's sheet."""
        if self.shade_drag is not None:
            self.move_shade(pos, now)
        elif self.drag_from is not None or not self.start_shade_drag(pos, now):
            self.drag_page(pos, now)

    @property
    def view(self) -> tuple[int, int]:
        """(index, count) of what a sideways drag pages: the open centre's
        sheets or the dashboard's pages."""
        if self.centre_open:
            return self.sheet_index, len(self.sheets())
        return self.page_index, len(self.pages)

    def drag_page(self, pos: tuple[int, int], now: float) -> None:
        """A finger moving sideways on the dashboard drags the page, the
        neighbour it uncovers coming in beside it (pages wrap around). Not
        under a dialog and not while a slide still runs: that swipe ends as
        before (swipe). On the open centre the same pages its sheets."""
        (x0, y0), _ = self.touch_start
        dx, dy = pos[0] - x0, pos[1] - y0
        if self.drag_from is None:
            if (abs(dx) < PAGE_SLOP_PX or abs(dx) < 1.5 * abs(dy)
                    or self.screen_state != DASHBOARD or self.dialog is not None
                    or self.trans_kind is not None or self.shade_moving
                    or self.view[1] < 2):
                return
            self.drag_from = x0
            self.drag_track = []
            self.drag_in_index = None
            self.ring = None              # the page moves, the finger shows where
            self.render_view(self.drag_out, self.view[0], now)
        width = self.screen.get_width()
        self.drag_dx = max(-width, min(width, pos[0] - self.drag_from))
        self.drag_track = [p for p in self.drag_track if now - p[0] < 0.1]
        self.drag_track.append((now, pos[0]))

    def render_page(self, surface: pygame.Surface, index: int, now: float) -> None:
        """Draw page index onto surface, off the panel."""
        self.renderer.retarget(surface)
        state = self.source.state
        if self.pages[index] == SYSTEM_PAGE:
            self.draw_system(state, now)  # its tap areas: none during a drag
        else:
            self.renderer.dashboard(state, now, self.pages[index])
        self.renderer.retarget(self.screen)

    def render_view(self, surface: pygame.Surface, index: int, now: float) -> None:
        """Page index, or sheet index while the centre is open."""
        if self.centre_open:
            self.renderer.retarget(surface)
            self.draw_centre(index)
            self.renderer.retarget(self.screen)
        else:
            self.render_page(surface, index, now)

    def drag_neighbour(self, dx: int, now: float) -> tuple[int, int]:
        """(direction, index) of the page a drag by dx uncovers, drawn into
        drag_in once per side. Swipe left means "forward", as in swipe."""
        current, count = self.view
        direction = -1 if dx > 0 else 1
        index = (current + direction) % count
        if index != self.drag_in_index:
            self.render_view(self.drag_in, index, now)
            self.drag_in_index = index
        return direction, index

    def compose_drag(self, now: float) -> None:
        self.screen.blit(self.drag_out, (self.drag_dx, 0))
        if self.drag_dx != 0:
            direction, _ = self.drag_neighbour(self.drag_dx, now)
            self.screen.blit(self.drag_in,
                             (self.drag_dx + direction * self.screen.get_width(), 0))

    def release_drag(self, pos: tuple[int, int] | None, now: float) -> None:
        """The finger lifts (pos None: its lift got lost): on to the
        neighbour after a flick that way or past a third of the width,
        else back; the rest of the way slides as a swipe would."""
        if pos is not None:
            self.drag_track.append((now, pos[0]))
        (t0, x0), (t1, x1) = self.drag_track[0], self.drag_track[-1]
        speed = (x1 - x0) / (t1 - t0) if t1 - t0 > 0.01 else 0.0
        dx = self.drag_dx
        self.drag_from, self.drag_dx = None, 0
        self.entered_at = now             # using the page restarts its timeout
        if dx == 0:
            return
        share = abs(dx) / self.screen.get_width()
        if abs(speed) >= FLICK_PX_S:
            onward = (speed > 0) == (dx > 0)
        else:
            onward = share >= 1 / 3
        direction, index = self.drag_neighbour(dx, now)
        if onward:
            if self.centre_open:
                self.sheet_index = index
            else:
                self.page_index = index
                self.pager_until = now + self.pager_ms
                LOG.info("page -> %s", self.pages[index])
            self.slide_from(self.drag_out, direction, share, now)
        else:
            # Back: the neighbour leaves the way it came, the page returns.
            self.slide_from(self.drag_in, -direction, 1 - share, now)

    def slide_from(self, outgoing: pygame.Surface, direction: int, done: float,
                   now: float) -> None:
        """The rest of the way as a slide: outgoing leaves, the current page
        comes in, from done of the way on. The buffer is not copied: no new
        drag starts while the slide runs (drag_page)."""
        if not self.anim:
            return
        self.prev_frame = outgoing
        self.trans_kind = "slide"
        self.trans_start = now
        self.trans_dir = direction
        self.trans_from = done

    # -- notification centre ------------------------------------------------

    def sheets(self) -> list:
        return self.renderer.centre_sheets(self.source.state, datetime.now())

    def draw_centre(self, index: int | None = None) -> None:
        """The centre's sheet index (default: the current one) on the
        renderer's surface."""
        self.renderer.centre(self.sheets(), self.sheet_index if index is None else index,
                             self.source.state.feed_days, datetime.now(),
                             self.centre_new_after)

    @property
    def shade_moving(self) -> bool:
        return self.shade_drag is not None or self.shade_settle is not None

    @property
    def feed_unread(self) -> bool:
        return any(item.get("at", 0) > self.feed_read_at
                   for item in self.source.state.feed)

    @property
    def pill_shown(self) -> bool:
        """The pill at its place on top: always on the dashboard, on IDLE
        only while something is unread. Not under a dialog."""
        if self.dialog is not None or self.centre_open or self.shade_moving:
            return False
        return (self.screen_state == DASHBOARD
                or (self.screen_state == IDLE and self.feed_unread))

    def opens_centre(self, pos: tuple[int, int]) -> bool:
        """A tap on the pill, or on IDLE's alert band."""
        x, y = pos
        if (self.pill_shown and y < PILL_TAP[1]
                and abs(x - self.screen.get_width() / 2) <= PILL_TAP[0] / 2):
            return True
        return (self.screen_state == IDLE and bool(self.source.state.alerts)
                and y >= self.screen.get_height() - 52)

    def start_shade_drag(self, pos: tuple[int, int], now: float) -> bool:
        """Starts moving the shade if the finger moved down from the top
        (DASHBOARD or IDLE) or up on the open centre; True if it did."""
        (x0, y0), _ = self.touch_start
        dx, dy = pos[0] - x0, pos[1] - y0
        if (abs(dy) < PULL_SLOP_PX or abs(dy) < 1.5 * abs(dx)
                or self.dialog is not None or self.shade_settle is not None):
            return False
        opening = (dy > 0 and y0 < PULL_ZONE_PX and not self.centre_open
                   and self.screen_state in (DASHBOARD, IDLE))
        closing = dy < 0 and self.centre_open and self.screen_state == DASHBOARD
        if not (opening or closing):
            return False
        self.begin_shade(opening, now)
        self.shade_drag = (self.shade_edge, y0)
        self.move_shade(pos, now)
        return True

    def begin_shade(self, opening: bool, now: float) -> None:
        """The shade starts to move, from closed or from the open centre:
        the page beneath and the centre are drawn once into their buffers.
        Opening from IDLE wakes onto the first page beneath it; the centre
        opens on its first sheet, the newest entries."""
        if self.screen_state != DASHBOARD:
            self.forced = None
            self.page_index = 0
            self.transition(DASHBOARD, now)
        self.entered_at = now
        self.trans_kind, self.prev_frame = None, None
        self.ring = None
        self.drag_track = []
        if opening:
            self.centre_new_after = self.feed_read_at
            self.sheet_index = 0
        self.renderer.retarget(self.shade_over)
        self.draw_centre()
        self.renderer.retarget(self.screen)
        self.centre_open = False
        self.render_page(self.shade_under, self.page_index, now)
        self.shade_edge = 0.0 if opening else float(self.screen.get_height())

    def move_shade(self, pos: tuple[int, int], now: float) -> None:
        start, y_start = self.shade_drag
        height = self.screen.get_height()
        self.shade_edge = float(min(height, max(0, start + pos[1] - y_start)))
        self.drag_track = [p for p in self.drag_track if now - p[0] < 0.1]
        self.drag_track.append((now, pos[1]))

    def release_shade(self, pos: tuple[int, int] | None, now: float) -> None:
        """The finger lifts (pos None: its lift got lost): the shade goes
        the way a flick sent it, else open past a third of the way (pulled
        down) or still past two thirds (pushed up)."""
        start, _ = self.shade_drag
        self.shade_drag = None
        if pos is not None:
            self.drag_track.append((now, pos[1]))
        (t0, y0), (t1, y1) = self.drag_track[0], self.drag_track[-1]
        speed = (y1 - y0) / (t1 - t0) if t1 - t0 > 0.01 else 0.0
        height = self.screen.get_height()
        if abs(speed) >= FLICK_PX_S:
            opening = speed > 0
        else:
            opening = self.shade_edge > height * (1 / 3 if start == 0 else 2 / 3)
        self.settle_shade(height if opening else 0.0, now)

    def settle_shade(self, target: float, now: float) -> None:
        """The rest of the way on its own, easing out like a page slide;
        the whole way takes animation.shade."""
        span = (self.shade_s * abs(target - self.shade_edge) / self.screen.get_height()
                if self.anim else 0.0)
        self.shade_settle = (now, self.shade_edge, target, span)
        self.update_shade(now)

    def update_shade(self, now: float) -> None:
        """Ends a settle that arrived. Fully open marks the feed read; the
        bronze dots keep showing what was new (centre_new_after)."""
        if self.shade_settle is None:
            return
        start, _, target, span = self.shade_settle
        if now - start < span:
            return
        self.shade_settle = None
        self.shade_edge = target
        self.entered_at = now             # using the centre restarts the timeout
        if target <= 0:
            return
        self.centre_open = True
        self.feed_read_at = time.time()
        LOG.info("notification centre opened")
        if FEED_READ_PATH is None:
            return
        try:
            tmp = FEED_READ_PATH.with_suffix(".tmp")
            tmp.write_text(f"{self.feed_read_at:.0f}\n", encoding="utf-8")
            tmp.replace(FEED_READ_PATH)
        except OSError as exc:
            LOG.warning("feed read marker not saved: %s", exc)

    def shade_at(self, now: float) -> float | None:
        """The shade's lower edge now, None while it is not moving."""
        if self.shade_drag is not None:
            return self.shade_edge
        if self.shade_settle is None:
            return None
        start, source, target, span = self.shade_settle
        progress = min(1.0, (now - start) / span) if span > 0 else 1.0
        return source + (target - source) * (1 - (1 - progress) ** 3)

    def open_centre(self, now: float) -> None:
        """A tap on the pill or the band: the shade slides down as if pulled."""
        self.begin_shade(True, now)
        self.settle_shade(float(self.screen.get_height()), now)

    def close_centre(self, now: float) -> None:
        self.begin_shade(False, now)
        self.settle_shade(0.0, now)

    def end_centre(self) -> None:
        """Gone at once: the panel leaves the dashboard, or the mirror
        picks a page."""
        self.centre_open = False
        self.shade_drag = self.shade_settle = None
        self.shade_edge = 0.0

    def compose_shade(self, now: float) -> None:
        """The centre over the page beneath, its lower edge where the shade
        is; a hairline marks the edge."""
        edge = round(self.shade_at(now))
        self.screen.blit(self.shade_under, (0, 0))
        if edge > 0:
            self.screen.blit(self.shade_over, (0, edge - self.screen.get_height()))
            pygame.draw.line(self.screen, self.theme.hairline,
                             (0, edge - 1), (self.screen.get_width(), edge - 1))

    def go_to_sheet(self, index: int, now: float, direction: int) -> None:
        self.sheet_index = index
        self.entered_at = now
        self.begin_transition("slide", now, direction)

    def update_pill(self, now: float) -> None:
        """While a feed entry is unread: the first one makes the pill grow
        wide, then pulse; a newer one makes it pulse at once, and every
        animation.pill_repeat it pulses again. Where the pill does not show
        it waits and catches up once it does. Entries already there at
        start-up (a restart) start wide and only repeat; opening the
        centre ends it. Same as update_pill on Eos."""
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
        if not self.anim:
            # Without animation: wide and bronze at once, no growth, no pulse.
            self.pill_wide, self.pill_due = True, False
            return
        if self.pill_grow is not None and now - self.pill_grow >= PILL_GROW_S:
            self.pill_grow, self.pill_wide = None, True
            self.pill_pulse, self.pill_next = now, now + self.pill_repeat_s
        if (self.pill_pulse is not None
                and now - self.pill_pulse >= PILL_PULSES * PILL_PULSE_S):
            self.pill_pulse = None
        if not self.pill_shown or self.pill_pulse is not None or self.pill_grow is not None:
            return
        if not self.pill_wide:
            self.pill_grow, self.pill_due = now, False
        elif self.pill_due or (self.pill_repeat_s > 0 and now >= self.pill_next):
            self.pill_pulse, self.pill_due = now, False
            self.pill_next = now + self.pill_repeat_s

    @property
    def pill_animating(self) -> bool:
        return self.pill_shown and (self.pill_grow is not None
                                    or self.pill_pulse is not None)

    def draw_pill(self, now: float) -> None:
        """At the top while the centre is closed (drifting with IDLE), on
        the shade's edge while it moves or is open. Bronze while something
        is unread, wide and pulsing as update_pill says."""
        t = self.theme
        width, height = self.screen.get_size()
        edge = self.shade_at(now)
        if edge is not None:
            centre = (width / 2, max(PILL_Y, edge - PILL_Y))
        elif self.centre_open:
            centre = (width / 2, height - PILL_Y)
        elif self.pill_shown:
            dx, dy = self.renderer.drift(now) if self.screen_state == IDLE else (0.0, 0.0)
            centre = (width / 2 + dx, PILL_Y + dy * 0.5)
        else:
            return
        colour, size = t.faint, PILL_W
        if self.feed_unread:
            colour = t.bronze
            if self.pill_pulse is not None:
                # Fades and comes back, easing at both ends.
                k = 0.75 * math.sin(math.pi * (now - self.pill_pulse) / PILL_PULSE_S) ** 2
                colour = lerp(t.bronze, t.bg, k)
            if self.pill_grow is not None:
                # Ease-out with a slight overshoot ("back", 10 % past the end).
                u = min(1.0, (now - self.pill_grow) / PILL_GROW_S) - 1
                e = 1 + 2.70158 * u ** 3 + 1.70158 * u ** 2
                size = round(PILL_W + (PILL_W_NEW - PILL_W) * e)
            elif self.pill_wide:
                size = PILL_W_NEW
        self.renderer.pill(centre, size, colour)

    def boot_checks(self) -> list[tuple[str, str, bool]]:
        """Only things the client can actually verify. No invented steps."""
        source = self.source
        connected = source.last_error is None
        return [
            (source.state_url.replace("http://", ""),
             "connected" if connected else "unreachable", connected),
            ("first state document",
             "received" if source.state.ever_fetched else "waiting",
             source.state.ever_fetched),
            (f"panel {self.screen.get_width()}x{self.screen.get_height()}",
             "ready", True),
            ("IBM Plex",
             "fallback face" if panels.base.FONT_FALLBACK else "loaded",
             not panels.base.FONT_FALLBACK),
        ]

    def begin_transition(self, kind: str, now: float, direction: int = 1) -> None:
        """Capture the outgoing frame. Alerts are never animated: a takeover
        that glides in arrives late and reads as decoration."""
        if not self.anim or self.screen_state == ALERT:
            return
        self.prev_frame = self.screen.copy()
        self.trans_kind = kind
        self.trans_start = now
        self.trans_dir = direction
        self.trans_from = 0.0

    def trans_progress(self, now: float) -> float | None:
        if self.trans_kind is None:
            return None
        duration = self.slide_ms if self.trans_kind == "slide" else self.fade_ms
        duration *= 1 - self.trans_from   # after a drag only the rest of the way
        elapsed = now - self.trans_start
        if elapsed >= duration:
            self.trans_kind = None
            self.prev_frame = None
            return None
        return elapsed / duration

    def compose_transition(self, progress: float) -> None:
        eased = self.trans_from + (1 - self.trans_from) * (1 - (1 - progress) ** 3)
        if self.trans_kind == "slide":
            offset = int(self.screen.get_width() * (1 - eased)) * self.trans_dir
            if self.prev_frame is not None:
                self.screen.blit(self.prev_frame,
                                 (offset - self.screen.get_width() * self.trans_dir, 0))
            self.screen.blit(self.scratch, (offset, 0))
        else:
            if self.prev_frame is not None:
                self.screen.blit(self.prev_frame, (0, 0))
            self.scratch.set_alpha(int(255 * eased))
            self.screen.blit(self.scratch, (0, 0))
            self.scratch.set_alpha(255)

    def go_to_page(self, index: int, now: float, direction: int | None = None) -> None:
        """direction: 1 forward, -1 back. Paging by one step passes it, as
        it wraps around: from the last page forward is the first one, which
        comparing the indices would slide in backwards. A jump (mirror)
        leaves it to the comparison."""
        if direction is None:
            direction = 1 if index > self.page_index else -1
        if self.centre_open or self.shade_moving:
            self.end_centre()
            self.entered_at = now
        if index == self.page_index and self.screen_state == DASHBOARD:
            return
        was_dashboard = self.screen_state == DASHBOARD
        self.page_index = index
        self.entered_at = now          # every page gets a full timeout
        self.pager_until = now + self.pager_ms
        if was_dashboard:
            self.begin_transition("slide", now, direction)
        else:
            self.begin_transition("fade", now)
        self.transition(DASHBOARD, now)
        LOG.info("page -> %s", self.pages[index])

    def tap(self, now: float, pos: tuple[int, int] | None = None) -> None:
        """One tap, wherever it came from — panel or browser. Only the panel
        passes a position, so only the panel reaches the system page's
        buttons; a mirror click under a dialog cancels it."""
        if self.dialog == "busy":
            return
        if self.dialog is not None:
            self.press(self.hit(pos) or ("close",), now)
            return
        if self.screen_state == BOOT:
            # A preview is dismissable; a real boot has nothing to page to.
            if self.preview_started is not None:
                self.preview_started = None
                self.transition(IDLE, now)
            return
        if self.screen_state == ALERT:
            # Acknowledge, never dismiss: the band stays until it clears.
            if not self.alert_acked:
                self.alert_acked = True
                LOG.info("alert acknowledged, collapsing to band")
                # resolve() folds the current names in on the next pass
            return
        self.forced = None
        if self.shade_moving:
            return                        # it is on its way already
        if self.centre_open:
            self.close_centre(now)        # anywhere: nothing on it takes a tap
            return
        if pos is not None and self.opens_centre(pos):
            self.open_centre(now)
            return
        if self.screen_state == DASHBOARD and self.current_page == SYSTEM_PAGE:
            action = self.hit(pos)
            if action is not None:
                self.press(action, now)
                return
        if self.screen_state != DASHBOARD:
            self.go_to_page(0, now)
        else:
            # Wraps to the first page rather than dropping to IDLE; the
            # dashboard timeout is what returns the panel to rest.
            self.go_to_page((self.page_index + 1) % len(self.pages), now, 1)

    @property
    def current_page(self) -> str:
        return self.pages[min(self.page_index, len(self.pages) - 1)]

    def hit(self, pos: tuple[int, int] | None) -> tuple | None:
        if pos is None:
            return None
        for rect, action in self.hits:
            if rect.collidepoint(pos):
                return action
        return None

    def open_dialog(self, stage: str | None, now: float) -> None:
        self.dialog = stage
        self.dialog_at = now

    def press(self, action: tuple, now: float) -> None:
        """A button on the system page or in its dialog."""
        kind = action[0]
        self.entered_at = now           # using the page restarts its timeout
        if kind == "awake":
            self.awake_choice = action[1]
            self.awake_until = now + action[1] if action[1] else 0.0
            LOG.info("stay awake: %s", f"{action[1] / 60:.0f} min" if action[1] else "off")
        elif kind == "power":
            self.open_dialog("choose", now)
        elif kind == "client":
            self.power_action = "client"
            self.open_dialog("confirm", now)
        elif kind == "choose":
            self.power_action = action[1]
            self.open_dialog("confirm", now)
        elif kind == "confirm":
            self.open_dialog("busy", now)
            self.power_request = self.power_action
        elif kind == "close":
            self.open_dialog(None, now)

    def run_power(self, action: str) -> None:
        """Runs after the busy frame is on the panel. Only with kmsdrm: a dry
        run on a workstation must never restart or stop the workstation."""
        self.power_request = None
        command = POWER_COMMANDS.get(action)
        if self.backend != "kmsdrm":
            error = (f"Only on Mnemosyne (would run: {' '.join(command)})" if command
                     else "Only on Mnemosyne (would exit for systemd to restart it)")
        elif command is None:
            LOG.info("system page: restarting the client")
            self.running = False          # Restart=always starts it again
            return
        else:
            LOG.info("system page: %s", " ".join(command))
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
        LOG.error("system page: %s failed: %s", action, error)
        self.power_error = error
        self.open_dialog("failed", time.monotonic())

    def system_rows(self, state: State, now: float) -> list[tuple[str, str, bool]]:
        if now - self.info_at >= 15.0:
            self.info_at = now
            network, linked = network_summary()
            self.info = [("uptime", uptime_text(), True),
                         ("network", network, linked)]
        if self.source.last_error:
            error = self.source.last_error
            collector = (f"unreachable: {error[:36]}", False)
        elif not state.ever_fetched:
            collector = ("waiting", False)
        else:
            age = state.age(now)
            collector = (f"updated {age:.0f} s ago", age <= self.stale_after)
        return [*self.info, ("collector", *collector),
                ("client", f"{self.commit} · started {self.started_wall:%a %H:%M}", True)]

    def draw_system(self, state: State, now: float) -> list:
        if now < self.awake_until:
            until = datetime.now() + timedelta(seconds=self.awake_until - now)
            choice, note = self.awake_choice, f"on until {until:%H:%M}"
        else:
            choice = 0.0
            note = f"off · rest {self.dashboard_timeout:.0f} s after the last touch"
        hits = self.renderer.system_page(self.system_rows(state, now), choice, note)
        if self.dialog is not None:
            hits = self.renderer.power_dialog(self.dialog, self.power_action,
                                              self.power_error)
        return hits

    def swipe(self, direction: int, now: float) -> None:
        if self.dialog is not None or self.shade_moving:
            return                        # no paging under a dialog
        if self.screen_state != DASHBOARD:
            self.tap(now)
            return
        if self.centre_open:
            index, count = self.view
            if count > 1:
                self.go_to_sheet((index + direction) % count, now, direction)
            return
        self.go_to_page((self.page_index + direction) % len(self.pages), now, direction)

    def drain_mirror(self, now: float) -> None:
        """Browser commands. Applied here, in the render loop, because the
        HTTP thread must not touch the state machine."""
        if self.mirror is None:
            return
        while (command := self.mirror.pop()) is not None:
            action = command.get("action")
            if action == "tap":
                self.tap(now)          # no debounce: a click arrives once
            elif action == "home":
                self.forced = None
                self.transition(IDLE, now)
            elif action == "preview":
                if command.get("screen") == "boot":
                    self.preview_started = now
                    self.transition(BOOT, now)
                    LOG.info("boot preview started (browser)")
            elif action == "page":
                page = command.get("page")
                if page in self.pages:
                    self.forced = None
                    if self.screen_state == ALERT and not self.alert_acked:
                        self.alert_acked = True
                    self.go_to_page(self.pages.index(page), now)

    def run(self) -> int:
        while self.running:
            now = time.monotonic()
            self.handle_events(now)
            self.drain_mirror(now)
            self.source.poll(now)
            self.update_shade(now)

            state = self.source.state
            stale = state.is_stale(now, self.stale_after)
            self.transition(self.resolve(now), now)
            # A dialog lives on the system page only: an alert takeover, the
            # timeout or the mirror moving the page closes it, as does 10 s
            # without an answer. "busy" stays until systemd stops the client.
            if self.dialog not in (None, "busy") and (
                    self.screen_state != DASHBOARD
                    or self.current_page != SYSTEM_PAGE
                    or now - self.dialog_at >= DIALOG_TIMEOUT):
                self.open_dialog(None, now)
            # An alert takeover or the timeout takes the page from under the
            # finger: the drag is over, its lift no longer pages.
            if self.drag_from is not None and self.screen_state != DASHBOARD:
                self.drag_from, self.drag_dx = None, 0
                self.touch_start = None
            # The same for the notification centre, which closes at once.
            if self.screen_state != DASHBOARD and (self.centre_open or self.shade_moving):
                if self.shade_drag is not None:
                    self.touch_start = None
                self.end_centre()
            self.update_pill(now)
            self.hits = []

            progress = self.trans_progress(now)
            # The incoming frame is rendered off-screen while the outgoing one
            # is still on the panel.
            self.renderer.retarget(self.scratch if progress is not None
                                   else self.screen)

            if self.dialog == "busy":
                self.renderer.power_busy(POWER_TEXT[self.power_action]["busy"])
            elif self.screen_state == BOOT:
                preview = self.preview_started is not None
                if preview:
                    # Walk the whole grace window inside the preview so the
                    # bronze-to-amber shift is actually visible.
                    fraction = (now - self.preview_started) / self.preview_seconds
                    elapsed = fraction * self.boot_grace
                    self.renderer._boot_note = "preview"
                else:
                    elapsed = now - self.started_at
                    self.renderer._boot_note = self.source.last_error or ""
                self.renderer.boot(now, elapsed, self.boot_grace,
                                   self.boot_checks())
            elif self.screen_state == IDLE:
                self.renderer.idle(state, now)
            elif self.screen_state == DIM:
                self.renderer.dim(now)
            elif self.screen_state == ALERT:
                self.renderer.alert(state, now, stale)
            elif self.shade_moving:
                self.compose_shade(now)
            elif self.drag_from is not None:
                self.compose_drag(now)
            elif self.centre_open:
                self.draw_centre()
            elif self.current_page == SYSTEM_PAGE:
                self.hits = self.draw_system(state, now)
            else:
                self.renderer.dashboard(state, now, self.current_page)

            if progress is not None:
                self.compose_transition(progress)
            self.renderer.retarget(self.screen)

            # IDLE only. On a data panel the band cost too much room and
            # overlapped the content; the takeover already made sure the alert
            # was seen, and IDLE is where the panel rests.
            if (self.screen_state == IDLE and self.dialog != "busy"
                    and (stale or state.alerts)):
                self.renderer.alert_band(state, now, stale)

            # Overlays sit on top of the composition so they never slide.
            self.draw_pill(now)
            if (now < self.pager_until and self.screen_state == DASHBOARD
                    and self.dialog is None and not self.centre_open
                    and not self.shade_moving):
                self.renderer.pager(self.page_index, len(self.pages),
                                    now - (self.pager_until - self.pager_ms),
                                    self.pager_ms)
            if self.ring is not None:
                pos, started = self.ring
                if now - started >= self.ring_ms:
                    self.ring = None
                else:
                    self.renderer.touch_ring(pos, now - started, self.ring_ms)

            # Snapshot before the flip, and only when a browser is waiting.
            if (self.mirror is not None and self.trans_kind is None
                    and self.drag_from is None and not self.shade_moving
                    and self.mirror.wants_frame(now)):
                label = self.screen_state
                if self.screen_state == BOOT and self.preview_started is not None:
                    label = "boot (preview)"   # the header must not lie
                self.mirror.capture(
                    self.screen, now, label,
                    self.pages[min(self.page_index, len(self.pages) - 1)])

            self.heartbeat.tick(now, self.screen_state, stale)
            pygame.display.flip()
            if self.power_request:
                self.run_power(self.power_request)
            # Transitions, the touch ring and the pager run at display.fps.
            # At rest every screen drops to a few frames a second, which cut
            # the standing CPU cost to roughly a third without anything
            # looking different. DASHBOARD at rest moves only its breathing
            # dots (2.2-2.6 s periods, alerts and failures only), so 12 fps
            # as on ALERT; not lower, input is polled at the same rate.
            # A finger down on the dashboard may start a drag, which has to
            # follow it at display.fps from its first pixel on; on IDLE it
            # may pull the shade. The pill pulses at display.fps too, and
            # rests in between.
            busy = (self.trans_kind is not None or self.ring is not None
                    or now < self.pager_until or self.shade_moving
                    or self.pill_animating
                    or (self.touch_start is not None
                        and self.screen_state in (DASHBOARD, IDLE)
                        and now - self.touch_start[1] < TOUCH_LOST_S))
            self.clock.tick(self.fps if busy else
                            {DIM: 4, IDLE: 8, ALERT: 12, BOOT: 20, DASHBOARD: 12}.get(
                                self.screen_state, self.fps))

        if self.mirror is not None:
            self.mirror.stop()
        pygame.quit()
        return 0


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("RACK_DISPLAY_LOG", "INFO"),
        format="%(asctime)s %(levelname)s %(message)s",
    )
    return App(Config.load(CONFIG_PATH)).run()


if __name__ == "__main__":
    sys.exit(main())
