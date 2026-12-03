# Eos

Planned node: desk display in the office, which is also the bedroom. Clock
and room climate at rest, the homelab on touch, dark at night.

Status: **phase 1a** done, hardware ordered. The collector serves
`https://rack.home/desk.json` (LAN only); no calendar yet. Kept out of the
public mirror (`scripts/config/.publicignore`).
All documentation for Eos lives in this directory; repo-wide docs
(`CLAUDE.md`, `SERVICES.md`, ...) are updated once the node exists.

| Part     | Plan                                                     |
|----------|----------------------------------------------------------|
| Computer | Raspberry Pi 4, 2 GB, passively cooled                   |
| Panel    | Raspberry Pi Touch Display 2, 7", landscape 1280x720, DSI |
| Case     | printed on Pygmalion, PETG                               |

## desk-display

`desk-display/desk_client.py` — pygame client, draws everything locally from
one JSON state document. Own client on purpose: the rack-display client
hardcodes its screens and 1280x400. Shared parts move to `shared/` once both
run.

Screens:

| Screen       | When                                | Brightness |
|--------------|-------------------------------------|------------|
| `STANDBY`    | daytime, after `timeouts.active`    | 15 %       |
| `ACTIVE`     | touch; pages `home`, `week`, `homelab` | 100 %   |
| `NIGHT`      | `night.start` to `night.end`        | 0          |
| `NIGHT_PEEK` | touch during `NIGHT`, `timeouts.peek` | 5 %      |

A critical alert shows as a banner on `STANDBY` and `ACTIVE`, never at night.
The clock on `STANDBY`/`ACTIVE` is a split-flap display: a changed digit
flips (`animation.flip`, 0 disables it), the loop runs at 30 fps only while
it does. `NIGHT_PEEK` keeps a plain clock: no lit card surfaces at night.
CO₂ colours: below 1000 ppm ok, below 1400 warning, above critical plus
"ventilate".

### Run on a workstation

The system Python on AstraeusNX has no pygame; use the repo's `.venv`
(gitignored, has `pygame` and `pyyaml`). Run from the repo root: a `../..`
in the interpreter path makes Python 3.14 warn about `sys.prefix`, and
`desk.yml` is found next to the script anyway.

Live data from `https://rack.home/desk.json` (needs Caddy's root CA in the
system trust store; AstraeusNX has it):

```bash
DESK_DISPLAY_BACKEND=window .venv/bin/python3 eos/desk-display/desk_client.py
```

Against the mock:

```bash
DESK_DISPLAY_BACKEND=window \
DESK_DISPLAY_STATE=file://$PWD/eos/desk-display/mock_state.json \
DESK_DISPLAY_NOW=2026-11-16T21:47 \
.venv/bin/python3 eos/desk-display/desk_client.py
```

`DESK_DISPLAY_NOW` starts the clock at the mock's moment so its calendar
dates stay current; the clock keeps ticking. Also handy for night mode
(`2026-11-16T22:59`). Leave it out to run on real time.

Keys: `1` standby, `2` active, `3` night, `4` night peek, `0` automatic,
`q` quit. The mouse stands in for touch; drag sideways to swipe. Brightness
is emulated by shading the frame; a workstation's own backlight is never
touched.

Render every screen to images (PNG, or BMP when pygame lacks SDL_image as on
Arch):

```bash
DESK_DISPLAY_STATE=file://$PWD/eos/desk-display/mock_state.json \
.venv/bin/python3 eos/desk-display/desk_client.py --snapshot /tmp/desk
```

Colours: all in `theme` in `desk.yml` (accent is teal); restart or
re-render snapshots after a change.

Needs `pygame`, `pyyaml`, `fc-match` (fontconfig) and IBM Plex Sans/Mono.

### State document

`mock_state.json` defines the format; the rack-display collector serves it
as `GET /desk.json`, routed by Caddy as `https://rack.home/desk.json` (a path
under the existing name, so no DNS records). `state.json` for the rack panel
is unchanged. `hosts` carries only `name` and `state`; `alerts` and
`overall` are the same as in `state.json`; `climate` is new; `calendar`
follows in phase 1c.

Before the calendar goes in: the route is `lan_only`, so anyone on the LAN
can read the document. Calendar titles are personal; add auth (as for
Galatea) in the same change.

| Field                            | Source (Prometheus, verified 2026-11-16)                   |
|----------------------------------|------------------------------------------------------------|
| `climate.indoor.temperature_c`   | `netatmo_sensor_temperature_celsius{module="Office"}`      |
| `climate.indoor.humidity_pct`    | `netatmo_sensor_humidity_percent{module="Office"}`         |
| `climate.indoor.co2_ppm`         | `netatmo_sensor_co2_ppm{module="Office"}`                  |
| `climate.indoor.updated`         | `netatmo_sensor_updated{module="Office"}` (Unix seconds)   |
| `climate.outdoor.*`              | same metrics, `module="Outdoor"` (no CO₂)                  |

`calendar` (phase 1c delivers it from the two Outlook ICS links; until then
mock entries only): a list of events, recurrences already expanded.

| Field      | Value                                                          |
|------------|----------------------------------------------------------------|
| `start`    | ISO 8601 with offset; date only (`2026-11-18`) for all-day      |
| `end`      | same; exclusive, so an all-day event ends the next day          |
| `title`    | text                                                           |
| `calendar` | `private` or `work`, picks the marker colour                    |
| `all_day`  | `true` / `false`                                               |

No `calendar` key shows "No calendar data"; an empty list "Nothing planned".

The collector has to deliver at least today 00:00 to today + 7 days: the
`week` page shows the next seven days from today (rolling, not Mon–Sun), all-
day events first, today's finished events dimmed, titles wrapped to two
lines, "+N more" when a day overflows. A month view was rejected: on 7" a
day cell leaves room for dots, not titles.

- `co2_ppm` of `0` means missing: the exporter reports 0 when the module has
  no value. The client shows "–".
- `updated` is the age of the Netatmo reading itself. Office, 7 days: p95
  22 min, max 42 min, hence `climate.stale_after: 45m`.

## Open before the device

- Rotation to landscape: the Touch Display 2 is natively portrait,
  720x1280. Check on the device whether a `dtoverlay` rotation turns both
  image and touch under KMSDRM (pygame, no compositor). Fallback, not
  implemented: rotate in the client (`display.rotate: 90`, rotate the
  surface and convert touch coordinates in `_event_pos`).
- Backlight sysfs device name and write permission (udev rule), and whether
  level 0 is truly dark.
- Does one tap arrive twice, as on the rack panel? (`input.debounce`)
- Trust Caddy's internal root CA on Eos, otherwise the client cannot fetch
  `https://rack.home/desk.json`.
- Node setup: `claude-ro`, Node Exporter, scrape target, heartbeat alert,
  pull deploy, systemd unit for the client.

Settled: the panel ships with DSI cables for Pi 1–4 and for Pi 5, a GPIO
power cable and screws (product data; Berrybase lists it as "Portrait", same
panel). Active area 86.94 x 154.56 mm, available until at least January 2030.

### Sensors (phase 3)

| Sensor   | Part                                                    | Wiring                                                    |
|----------|---------------------------------------------------------|-----------------------------------------------------------|
| Light    | Adafruit TSL2591 (I²C, fixed address, STEMMA QT)        | 3.3 V pin 1, GND pin 6, SDA pin 3, SCL pin 5               |
| Presence | DollaTek LD2410C (mmWave, 5 V, 79 mA, 3.3 V TTL; 5-pin 2.54 mm: VCC, GND, TX, RX, OUT) | OUT only, on a GPIO (e.g. GPIO 17 / pin 11); no UART |

- TSL2591 cable: elechawk Qwiic kit if it includes the female-jumper
  variant, otherwise solder on a pin header. Shield it from the backlight
  inside the case, or it measures its own panel (feedback loop).
- LD2410C: limit the detection zones to the desk with the HLKRadarTools
  app, bed excluded. Check on the device whether it detects closer than
  0.75 m.
