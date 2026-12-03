#!/usr/bin/env python3
"""Render the images of the Eos Plymouth theme (eos/plymouth/eos/).

The splash has to look like the start of the desk client's boot screen, so
the images come from the client's own Theme: colours from desk.yml, fonts
through fontconfig (IBM Plex). Plymouth's script plugin only loads PNGs, and
pygame here may lack SDL_image, so the PNGs are written with the standard
library. Run from the repo root after changing theme colours or the glow
sizes in desk_client.py (Painter.GLOWS), then commit the images:

    .venv/bin/python3 eos/plymouth/render_assets.py
"""

import os
import struct
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "desk-display"))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import desk_client as dc
import pygame

OUT = HERE / "eos"

# Status lines for the units systemd reports to Plymouth (eos.script maps
# unit names to these files). Short, so a hang names the step it hangs in.
STATUS = {
    "starting": "Starting",
    "storage": "Checking storage",
    "devices": "Finding devices",
    "network": "Starting network",
    "wlan": "Connecting to WLAN",
    "tailscale": "Starting Tailscale",
    "display": "Starting display",
    # Fixed lines when Plymouth shows the splash while going down, as the
    # client's own power dialog says them.
    "shutdown": "Shutting down…",
    "restart": "Restarting…",
}


def write_png(surface: pygame.Surface, path: Path) -> None:
    """RGBA PNG (colour type 6), standard library only."""
    width, height = surface.get_size()
    raw = pygame.image.tobytes(surface, "RGBA")
    rows = b"".join(b"\x00" + raw[y * width * 4:(y + 1) * width * 4] for y in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows, 9))
                     + chunk(b"IEND", b""))
    print(path.relative_to(HERE.parent.parent))


def glow(radius: int, colour: tuple[int, int, int]) -> pygame.Surface:
    """Same falloff as Painter.glow_field, at canvas size (320x180); the
    script scales it up to the screen like the client does."""
    sprite = pygame.Surface((2 * radius, 2 * radius), pygame.SRCALPHA)
    for i in range(radius, 0, -1):
        pygame.draw.circle(sprite, (*colour, round(255 * (1 - i / radius))),
                           (radius, radius), i)
    return sprite


def main() -> int:
    pygame.init()
    theme = dc.Theme(dc.Config.load(dc.CONFIG_PATH))
    OUT.mkdir(exist_ok=True)

    colours = (theme.boot_glow_1, theme.boot_glow_2, theme.boot_glow_3)
    for n, ((_x, _y, radius, *_), colour) in enumerate(zip(dc.Painter.GLOWS, colours), 1):
        write_png(glow(radius, colour), OUT / f"glow{n}.png")

    write_png(theme.fonts["wordmark"].render("eos", True, theme.text), OUT / "wordmark.png")
    for name, text in STATUS.items():
        write_png(theme.fonts["label"].render(text, True, theme.muted), OUT / f"status-{name}.png")

    # Hairline progress line: track and fill, scaled to width by the script.
    for name, colour in (("track", theme.hairline), ("fill", theme.accent)):
        line = pygame.Surface((4, 3), pygame.SRCALPHA)
        line.fill((*colour, 255))
        write_png(line, OUT / f"line-{name}.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
