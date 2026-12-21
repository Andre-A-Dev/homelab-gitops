#!/usr/bin/env python3
"""Render the images of the Pandora Plymouth theme (pandora/plymouth/pandora/).

The splash matches the desktop (#161): graphite with a 50 px grid, the four
corner brackets and the rule above the bottom row, as in the approved mock.
Plymouth's script plugin has no drawing primitives and loads only PNGs, so
the static frame is one background image, and the progress line is scaled
from two tiny PNGs. All text is drawn by the script (Image.Text). Standard
library only; run from the repo root after changing a colour or the layout,
then commit the images:

    pandora/plymouth/render_background.py
"""

import struct
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "pandora"

WIDTH, HEIGHT = 1280, 720
BG = "#0B1011"
GRID = "#0D1919"
BRACKET = "#134E4A"
LINE = "#23302F"
TEAL = "#2DD4BF"

GRID_STEP = 50
# The mock's brackets: 28 px boxes with a 2 px border, 40 px from the edges,
# so each arm is 30 px long.
BRACKET_INSET, BRACKET_ARM, BRACKET_WIDTH = 40, 30, 2
# Rule above the bottom row: 96 px from the sides, 1 px, at the top of the
# row's 18 px padding (row text 24 px, 64 px from the bottom).
RULE_X, RULE_Y = 96, 605


def rgb(hex_colour: str) -> bytes:
    return bytes.fromhex(hex_colour.lstrip("#"))


def write_png(pixels: list[bytearray], width: int, path: Path) -> None:
    """RGB PNG (colour type 2) from rows of packed RGB bytes, as
    eos/plymouth/render_assets.py writes its RGBA ones."""
    rows = b"".join(b"\x00" + bytes(row) for row in pixels)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))

    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", width, len(pixels), 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows, 9))
                     + chunk(b"IEND", b""))
    print(path.relative_to(HERE.parent.parent))


def background() -> list[bytearray]:
    bg, grid = rgb(BG), rgb(GRID)
    grid_row = bytearray(grid * WIDTH)
    cell_row = bytearray(b"".join(grid if x % GRID_STEP == 0 else bg for x in range(WIDTH)))
    pixels = [bytearray(grid_row if y % GRID_STEP == 0 else cell_row) for y in range(HEIGHT)]

    def fill(x0: int, y0: int, x1: int, y1: int, colour: str) -> None:
        """Paint the rectangle x0 <= x < x1, y0 <= y < y1."""
        value = rgb(colour)
        for y in range(y0, y1):
            pixels[y][x0 * 3:x1 * 3] = value * (x1 - x0)

    i, a, w = BRACKET_INSET, BRACKET_ARM, BRACKET_WIDTH
    for left in (True, False):
        for top in (True, False):
            x0 = i if left else WIDTH - i - a
            y0 = i if top else HEIGHT - i - a
            fill(x0, y0 if top else y0 + a - w, x0 + a, (y0 + w) if top else y0 + a, BRACKET)
            vx = x0 if left else x0 + a - w
            fill(vx, y0, vx + w, y0 + a, BRACKET)

    fill(RULE_X, RULE_Y, WIDTH - RULE_X, RULE_Y + 1, LINE)
    return pixels


def solid(colour: str, width: int = 4, height: int = 3) -> list[bytearray]:
    return [bytearray(rgb(colour) * width) for _ in range(height)]


def main() -> None:
    OUT.mkdir(exist_ok=True)
    write_png(background(), WIDTH, OUT / "background.png")
    write_png(solid(LINE), 4, OUT / "line-track.png")
    write_png(solid(TEAL), 4, OUT / "line-fill.png")


if __name__ == "__main__":
    main()
