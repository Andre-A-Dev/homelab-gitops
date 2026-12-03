#!/usr/bin/env python3
"""
Render the Hephaestus OLED pages to a PNG on a workstation.

Imports hephaestus-oled.py unchanged, replaces the I2C display with a stub
and the data sources with fixed sample values, then draws all pages into
one contact sheet. The vclient sample goes through the real parser, so the
heating page shows what the script makes of vclient's output format.

Lit pixels are tinted like the yellow/blue SSD1306 module (rows 0-15 yellow).
Development aid only, not deployed.

Usage: oled-preview.py [--degraded] [--scale N] [--out FILE]
"""

import argparse
import importlib.util
import subprocess
import sys
import types
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OLED_SCRIPT = Path(__file__).with_name("hephaestus-oled.py")
LOCAL_FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",  # Debian (Pi)
    "/usr/share/fonts/TTF/DejaVuSansMono.ttf",              # Arch / CachyOS
]

YELLOW_ROWS = 16
COLOR_YELLOW = (255, 214, 10)
COLOR_BLUE = (80, 190, 255)
COLOR_OFF = (14, 14, 18)
COLOR_BEZEL = (0, 0, 0)
COLOR_SHEET = (40, 40, 46)
COLOR_LABEL = (200, 200, 200)

# vclient prints each command name on its own line, the value on the next
VCLIENT_SAMPLE = (
    "getTempA:\n4.300000 Grad Celsius\n"
    "getTempKist:\n52.700000 Grad Celsius\n"
    "getTempWWist:\n48.100000 Grad Celsius\n"
    "getBrennerStatus:\n1\n"
)


def stub_hardware() -> list:
    """Register fake board/busio/adafruit_ssd1306 modules, return the frame list."""
    frames: list = []

    class FakeSSD1306:
        def __init__(self, *args, **kwargs):
            self._img = None

        def image(self, img):
            self._img = img.copy()

        def show(self):
            frames.append(self._img)

    sys.modules["board"] = types.SimpleNamespace(SCL=None, SDA=None)
    sys.modules["busio"] = types.SimpleNamespace(I2C=lambda *a, **k: None)
    sys.modules["adafruit_ssd1306"] = types.SimpleNamespace(SSD1306_I2C=FakeSSD1306)
    return frames


def load_oled_module():
    spec = importlib.util.spec_from_file_location("hephaestus_oled", OLED_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def patch_data_sources(mod, degraded: bool) -> None:
    """Replace every live data source with fixed sample values."""
    ok = not degraded

    def fake_run(cmd, **kwargs):
        if cmd and cmd[0] == "vclient" and ok:
            return subprocess.CompletedProcess(cmd, 0, stdout=VCLIENT_SAMPLE, stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")

    mod.subprocess = types.SimpleNamespace(
        run=fake_run, TimeoutExpired=subprocess.TimeoutExpired
    )
    mod.socket = types.SimpleNamespace(gethostname=lambda: "hephaestus")
    mod.is_gateway_reachable = lambda: ok
    mod.get_lan_ip = lambda: "192.168.1.x"
    mod.get_tailscale_ip = lambda: "100.x.x.x" if ok else "down"
    mod.get_wlan_signal = lambda: "-58dBm"
    mod.get_systemd_status = lambda unit: ok or unit != "vcontrold"
    mod.get_docker_status = lambda name: ok
    mod.get_cpu_temp = lambda: "47.2°C"
    mod.get_uptime = lambda: "12d 4h 37m"
    mod.get_disk_usage = lambda: "38% /29G"
    mod.get_ram_usage = lambda: "312/906MB"

    # Arch keeps DejaVu elsewhere; without this the script falls back to the
    # bitmap default font and the preview would not match the Pi.
    for path in LOCAL_FONTS:
        if Path(path).exists():
            mod.font = ImageFont.truetype(path, 10)
            return
    print("warning: DejaVuSansMono.ttf not found, using default font", file=sys.stderr)


def to_oled_look(frame: Image.Image, scale: int) -> Image.Image:
    """Upscale a 1-bit frame, one square per pixel with a 1 px gap."""
    w, h = frame.size
    out = Image.new("RGB", (w * scale, h * scale), COLOR_BEZEL)
    draw = ImageDraw.Draw(out)
    px = frame.load()
    dot = max(scale - 1, 1)
    for y in range(h):
        lit = COLOR_YELLOW if y < YELLOW_ROWS else COLOR_BLUE
        for x in range(w):
            color = lit if px[x, y] else COLOR_OFF
            draw.rectangle(
                [x * scale, y * scale, x * scale + dot - 1, y * scale + dot - 1],
                fill=color,
            )
    return out


def build_sheet(frames: list, names: list, scale: int) -> Image.Image:
    pad, label_h = 16, 18
    tiles = [to_oled_look(f, scale) for f in frames]
    tw, th = tiles[0].size
    cols = 2
    rows = (len(tiles) + cols - 1) // cols
    sheet = Image.new(
        "RGB",
        (cols * tw + (cols + 1) * pad, rows * (th + label_h) + (rows + 1) * pad),
        COLOR_SHEET,
    )
    draw = ImageDraw.Draw(sheet)
    for i, (tile, name) in enumerate(zip(tiles, names)):
        x = pad + (i % cols) * (tw + pad)
        y = pad + (i // cols) * (th + label_h + pad)
        draw.text((x, y), f"Page {i}: {name}", fill=COLOR_LABEL)
        sheet.paste(tile, (x, y + label_h))
    return sheet


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--degraded", action="store_true",
                        help="gateway down, vcontrold down, no heating data")
    parser.add_argument("--scale", type=int, default=5, help="pixels per OLED pixel")
    parser.add_argument("--out", default="oled-preview.png", help="output PNG")
    args = parser.parse_args()

    frames = stub_hardware()
    mod = load_oled_module()
    patch_data_sources(mod, args.degraded)

    for idx, page in enumerate(mod.PAGES):
        page(idx)

    names = [p.__name__.removeprefix("page_").upper() for p in mod.PAGES]
    build_sheet(frames, names, args.scale).save(args.out)
    print(f"wrote {args.out} ({len(frames)} pages)")


if __name__ == "__main__":
    main()
