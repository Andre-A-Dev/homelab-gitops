#!/usr/bin/env python3
"""Checks pandora/background.png against the mock: size, background, grid
line, corner brackets. Run render_background.py first."""

import struct
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read_png(path):
    """Decode an 8-bit RGB or RGBA PNG (filters 0–4) into rows of tuples."""
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    pos, idat = 8, b""
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if kind == b"IHDR":
            width, height, depth, colour = struct.unpack(">IIBB", body[:10])
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    assert depth == 8 and colour in (2, 6), (depth, colour)
    bpp = 3 if colour == 2 else 4
    raw = zlib.decompress(idat)
    stride = width * bpp
    rows, prev = [], bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        filt, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if filt == 1:
                line[i] = (line[i] + a) & 255
            elif filt == 2:
                line[i] = (line[i] + b) & 255
            elif filt == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif filt == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else b if pb <= pc else c
                line[i] = (line[i] + pred) & 255
        rows.append([tuple(line[x * bpp:x * bpp + 3]) for x in range(width)])
        prev = line
    return width, height, rows


def rgb(hex_colour):
    return tuple(bytes.fromhex(hex_colour.lstrip("#")))


def main():
    width, height, rows = read_png(HERE / "pandora" / "background.png")
    assert (width, height) == (1280, 720), (width, height)
    checks = {
        (25, 25): "#0B1011",      # inside a grid cell
        (50, 25): "#0D1919",      # vertical grid line
        (25, 50): "#0D1919",      # horizontal grid line
        (41, 41): "#134E4A",      # top-left bracket corner
        (69, 40): "#134E4A",      # top-left bracket, end of the 30 px arm
        (70, 40): "#0B1011",      # just past it
        (40, 69): "#134E4A",
        (40, 70): "#0B1011",
        (1238, 678): "#134E4A",   # bottom-right bracket corner
        (1239, 679): "#134E4A",
        (1240, 680): "#0B1011",   # outside the bracket
        (96, 605): "#23302F",     # bottom rule, left end
        (1183, 605): "#23302F",   # bottom rule, right end
        (95, 605): "#0B1011",
        (1184, 605): "#0B1011",
        (640, 604): "#0B1011",
    }
    for (x, y), want in checks.items():
        got = rows[y][x]
        assert got == rgb(want), f"pixel {x},{y}: {got} != {want}"
    for name, want in (("line-track.png", "#23302F"), ("line-fill.png", "#2DD4BF")):
        w, h, line = read_png(HERE / "pandora" / name)
        assert (w, h) == (4, 3), (name, w, h)
        assert {px for row in line for px in row} == {rgb(want)}, name
    print(f"ok: {len(checks)} pixels, {width}x{height}, line PNGs")


if __name__ == "__main__":
    main()
