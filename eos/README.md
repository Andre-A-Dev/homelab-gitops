# Eos

Desk display in the office, which is also the bedroom. Clock and room
climate at rest, the homelab on touch, dark at night.

Eos collects its own data; nothing on Mnemosyne serves it. It is a regular
node in the repo (`CLAUDE.md` node table, update order, server prompt), and
this directory is part of the public mirror. Concept, phases and ideas:
vault note `Desk_Display.md`.

| Part     | Hardware                                                 |
|----------|----------------------------------------------------------|
| Computer | Raspberry Pi 4, 2 GB, passively cooled                   |
| Panel    | Raspberry Pi Touch Display 2, 7", landscape 1280x720, DSI |
| Case     | printed on Pygmalion, PETG, Pi on the panel's back       |

![Eos, home page: clock, next appointments and room climate](../docs/screenshots/eos-active-home.png)

![Eos, homelab page: hosts with CPU, RAM and temperature](../docs/screenshots/eos-active-homelab.png)

Rendered from the mock state, not photographed (see "Run on a
workstation").

## desk-display

`desk-display/desk_client.py` — pygame client, draws everything locally from
one JSON state document. Own client on purpose: the rack-display client
hardcodes its screens and 1280x400. Shared parts move to `shared/` once both
run.

`desk-display/sources.py` — builds that document on Eos itself, in a
background thread of the client, so a slow network never stalls the clock:

| Data             | Source                                                  | Every |
|------------------|---------------------------------------------------------|-------|
| hosts, `overall` | Prometheus `up`, CPU, RAM, temperature, root disk, pending updates; host list in `desk.yml` | 15 s  |
| alerts, `watchdog` | Alertmanager API (silences and mute intervals respected; no info; the watchdog only as present or not) | 15 s  |
| feed             | alerts as above (info included) plus Prometheus: backups, system updates, deploys | 15 s / 5 min |
| climate          | Prometheus, Netatmo Exporter                            | 15 s  |
| climate_history  | Prometheus range query, Netatmo Exporter, last 24 h     | 5 min |
| system_history   | Prometheus range queries, Eos's Node Exporter and network-health, last 24 h | 5 min |
| host_history     | Prometheus range queries, one host's Node Exporter and network-health, last 24 h | on a tap, kept 5 min |
| heating          | Prometheus, Viessmann exporter on Hephaestus            | 15 s  |
| rooms            | Prometheus, Tado Exporter (scraped every minute)        | 15 s  |
| printer          | Prometheus, Prusa Exporter and the chamber's Shelly H&T | 15 s  |
| calendar         | Nextcloud, CalDAV `REPORT`, two calendars               | 15 min |
| gitea            | Gitea API, read-only token: one project board, contributions | 10 min |

Prometheus and Alertmanager are read through Caddy (`prometheus.home`,
`alertmanager.home`; LAN only, GET only). Why on Eos and not a collector on
Mnemosyne: no service there has to hold or relay calendar data or
credentials (no auth, secrets or Caddy route of its own), and the
rack-display collector stays the rack panel's alone.

A failed refresh keeps the last good copy: homelab and climate as one block
(the footer then says "No data for N min · WLAN -66 dBm"). With the WLAN
gone Prometheus cannot see Eos either, so the panel says why: a struck-out
WLAN icon in amber beside the status dot, from the moment the interface is
down, not only once the data is old. Only then: Eos has one link, a
standing "connected" icon would say nothing. Past `source.stale_after` hosts and alerts count as unknown, not as
their last state: grey rings instead of status dots, no host figures, "Hosts · 7 min old" and
"Alerts · 7 min old" as card titles, "Status unknown" in the footer, and no
critical banner (ntfy carries alerts). Climate and heating keep their last
values and judge the age of their own readings. Each calendar keeps its
copy on its own (the
footer says "Work calendar 2 h old" past `source.calendar_stale_after`, or
"Work calendar: no data" if it never loaded).

Alertmanager answering without the `Watchdog` alert means alerting itself
may be broken, so "no alerts" proves nothing: the footer then says "No
alerts" with an amber dot and "Watchdog silent" on the right, and the
alerts page says "Watchdog silent · Alerting may be broken". Same signal as
the rack panel's watchdog row.

With the watchdog there and nothing firing, the footer stays empty: on a
panel that sits on the desk all day a standing "All systems ok", or a dot
that is always green, is noise. Every other state brings its text (alerts,
"No alerts" without the watchdog, "Status unknown"), so an empty footer
cannot be mistaken for one of them. ACTIVE keeps the footer's hairline
above its icons; STANDBY draws it only while the footer has content.
While printing, the print status follows the alert text (see `printer`
below).

Screens:

| Screen       | When                                | Brightness |
|--------------|-------------------------------------|------------|
| `STANDBY`    | daytime, after `timeouts.active`    | 15 %       |
| `ACTIVE`     | touch; pages `home`, `homelab`, `alerts` (while an alert fires or the watchdog is silent), `heating` (heating season), `gitea` (with a Gitea token), `printer` (while printing); at night a swipe in the peek, until `timeouts.active`, then `NIGHT` | 100 %, at night the standby level |
| `NIGHT`      | `night.start` to `night.end`        | 0          |
| `NIGHT_PEEK` | touch during `NIGHT`, `timeouts.peek` | 5 %      |
| `DARK`       | moon in the `ACTIVE` footer, until the next tap | 0 |
| `FOCUS`      | instead of `STANDBY` while a focus timer runs, and after its end by day until a tap | 30 %   |
| `BOOT`       | client start within `boot.within` of a system boot, not at night | 0 → 40 % |

`BOOT` in four steps: three soft glows (`theme.boot_glow_1..3`, deep teal
and indigo) drift and breathe on their own 7.5–13 s cycles while the
wordmark "eos" and the backlight come up from dark (`animation.boot_intro`);
the wordmark hands over to a skeleton of the standby layout, see-through
cards over the glow (`animation.boot_reveal`); each part then turns real
once its data is in (clock and date: NTP sync; Indoor, CO₂, Outdoor and the
footer: the first Prometheus document; Next: every configured calendar
loaded once), a little staggered, and the glow fades with every part; with
the last one it is the standby screen. The clock waits for
`/run/systemd/timesync/synchronized` (a file test per frame; without
timesyncd there is nothing to wait for). `boot.timeout` ends it with
whatever is there and logs what was missing. A deploy restart skips it; on
a workstation `DESK_DISPLAY_BOOT=1` forces it. Runs at 30 fps.
`boot_intro: 0` starts straight with the skeleton.

A critical alert shows as a banner on `STANDBY` and `ACTIVE`, never at night
unless `ACTIVE` was opened from the peek on purpose.
The clock on `STANDBY`/`ACTIVE` is a split-flap display: a changed digit
flips. `NIGHT_PEEK` keeps a plain clock: no lit card surfaces at night.

`NIGHT_PEEK`, centred in warm amber on a deep blue (`theme_night`, the
amber dimmer than the old grey; the LCD shows black as a glowing grey at
this level anyway): the clock in
IBM Plex Sans Light, 200 px (thin strokes, tabular figures, so it does not
move), below it the moon's phase drawn as seen from the northern
hemisphere (mean synodic month, off by up to half a day) beside room
temperature and CO₂, then the morning's first event: the first event on
the day the night ends on (at 23:30 tomorrow, at 03:00 today), a timed
one before an all-day one ("Wed 09:30 · Team stand-up"), "Wed · nothing
planned" if there is none, no line without calendar data. While
printing, a last line with the print status (see `printer` below), ring
and text in the peek's amber, brighter while the printer needs a hand.

Around it a sky of 70 stars, a new one each night and the same all night
(seeded with the date the night began), 3.5–8.5 px across (2–5 and 3–7.5 px
read too small on the panel), mostly faint warm white between `muted` and the
clock in luminance, one in six cool white, none within 28 px of the text
or the moon. Drawn once per night and palette and cached. About one in
four twinkles (`twinkle` below). About one peek in five gets a shooting
star (`meteor` below), rolled with its own random, not the sky's seed. A
tap answers with a ripple over the stars from where the finger landed
(`ripple` below): the touch glow stays off at night, and a finger hides
what lights up under it.

In the nights of a meteor shower the peek shows a shower instead:
stylized, a real rate brings mostly none in 15 s. All its shooting stars
run away from the shower's radiant, a point just off the frame, the same
every year (a design choice: the panel does not face north); at the
maximum the constellation's real one (below). Shooting
stars per 15 s peek, from 2 s in until the last ends 2 s before the peek
does, rolled on for the time a tap adds:

| Nights                       | Strong (Quadrantids, Perseids, Geminids) | Medium (Lyrids, Eta Aquariids, Orionids, Leonids) |
|------------------------------|------------------------------------------|---------------------------------------------------|
| maximum ±1                   | 4 (at most 6)                            | 2                                                 |
| ±2–3                         | 2                                        | 1                                                 |
| rest of the activity period  | 0.5                                      | 0.3                                               |
| no shower                    | 0.2, random direction                    |                                                   |

Random waits: 1.2 s at least between two starts, the rest exponential
with its mean shortened by those 1.2 s, so a peek keeps its count (a
plain Poisson schedule pushed to the gap ticked like a metronome); at
most six per peek. The gap is longer than a flight (0.96 s at most), so
one flies at a time; overlaps would need a shorter gap.
The table of showers (`SHOWERS`, from the IMO Meteor Shower Calendar, ±1
night for the maximum's drift from year to year) and the rates are
constants in the code; a night counts by its evening, as the sky's seed.
At the maximum ±1 night a line in `muted` below the others names it
("Geminids tonight"), part of the text's keep-out like the lines above.
The Ursids (ZHR 10) look like any other night and are left out.

In an upper corner beside the clock stands one real constellation a
night, drawn with faint lines so it reads without knowing the sky: per
month what stands high around midnight from ~50° N (January Auriga,
Gemini, Leo, the Big Dipper, Boötes, Corona Borealis, Lyra, Cygnus, the
Square of Pegasus, Cassiopeia, the Pleiades, December Orion), the night
counted by its evening; left or right by the night's own seed. No name on
the panel. The corner runs from 24 px off the panel's edges to 28 px from
the clock and from the first line below the climate line (event, print
or hint), derived from the clock's rect, so it holds all night; no random
star stands in it (with only 40 px clear the shape drowned in a mockup).
Gnomonic projection around the stars' mean direction, north up and east
left as on a star chart, fixed upright; longest side 280 px, the
Pleiades 110 px and without lines (a cluster blown up reads as random
stars). Sizes by V against the constellation's brightest star: within
0.5 mag 8.5 px in the full colour, within 1.5 mag 5.5 px, fainter 3.5 px;
O, B and A stars in the cool colours, the others warm. Lines 1 px
antialiased in `theme_night.star_line`, stopping 5 px short of a star,
still; the stars twinkle and answer the ripple like the others. Stars and
lines are computed and drawn once a night (`Painter.FIGURE_*`); a frame
costs one more blit. At a shower's maximum ±1 night the radiant's
constellation takes the corner instead (Quadrantids Boötes, Lyrids Lyra,
Perseids Cassiopeia, Orionids Orion, Leonids Leo, Geminids Gemini; the
Eta Aquariids keep the month's: Aquarius is too faint), on the side of
the figure's middle where the radiant lies, so a radiant outside it
points off the frame, not into the text. The radiant then sits at its
real position projected with it, and the shooting stars come out of
their constellation; none starts within 60 px of it. Star data
(`CONSTELLATIONS`): ICRS J2000 positions, V and spectral class from
SIMBAD, V of four doubles from the Yale Bright Star Catalogue; radiants
from the IMO calendar's Table 5.

Animations (`animation.*` in `desk.yml`, 0 disables each;
`display.animation_fps`
while one moves, at rest one frame a second plus one at once on touch, a new
minute (a new second while the notification centre is open) or a mode
change, input polled at 20 Hz):

| What   | Look                                                              | Night |
|--------|-------------------------------------------------------------------|-------|
| `flip` | changed clock digit flips, 600 ms                                 | –     |
| `touch`| soft teal glow blooms where the finger lands and fades, 400 ms (the rack panel uses a crisp ring); a moving finger leaves a comet trail that fades and thins over the same 400 ms, and the landing glow gives way to it over `input.swipe_px`, so a swipe leaves no lit spot where it began | no |
| `slide`| swipe: the page follows the finger from 24 px sideways, the neighbour coming in beside it; let go, it slides on by itself, easing out, to the neighbour (flicked that way or past a third of the width) or back, 240 ms for the whole width; footer, pager and background stay put | –     |
| `shade`| notification centre: follows the finger down from the top or up, then slides on by itself, easing out, 300 ms for the whole way, its tinted pane over the glow staying put; pager and footer icons fade and the pane darkens the footer strip as it covers the page | –     |
| `open` | a detail page or the options fade in over the old page, easing in and out, 350 ms (growing out of the tapped card was too restless; 220 ms easing out looked like a cut on the Pi) | — |
| `close`| closing any of them and the power dialog's next step: the old frame fades out over the new one, the same way, 250 ms | — |
| `dialog`| the power and focus dialogs: shade darkens, panel fades in and grows from 96 %, 220 ms | — |
| `wake` / `dim` | backlight ramps instead of jumping: up in 250 ms, down in 1.5 s (full range) | yes, softens the step to 5 % |
| `fade` | mode changes that would cut fade instead, easing in and out, 500 ms: into black on the way to `NIGHT` or `DARK` (the peek's and `ACTIVE`'s timeouts, `STANDBY` at `night.start`, the moon), and from the peek to `ACTIVE` through the background, the peek out into `ACTIVE`'s ground (the blue going with it), then the page in, half each (a direct fade laid the two clocks over each other). The backlight follows, never faster than the fade (5 % to 0 would take 75 ms); a slower ramp such as the moon's from full brightness keeps its pace | yes |
| `twinkle` | night peek: a twinkling star dims to 60 % and back on a cosine, each on its own cycle of 4–8 s (2/3 to 4/3 of 6 s) and phase, so only a few dim at a time; the peek's rest frames come at 10 fps instead of 1, input still at 20 Hz | peek only |
| `meteor` | night peek, about one peek in five: a shooting star 250–400 px long, 20–50° below the horizontal from the upper 40 %, clear of the text; head 6 px in the stars' brightest colour, a tail of 80–160 px that thins and fades; eases out, fades in over 10 % and out over the last 30 % of 800 ms, at a random moment from 2 s in to 2 s before the peek ends; 60 fps while one flies (deliberately fast: a slow one does not read as a shooting star). In a shower's nights more (see above), each from a random point away from the radiant, ±10°: 100–420 px by its distance from it (short near it, as outdoors), over in 0.8–1.2× this (the shorter the sooner), a tail of 30–45 % of its way, mostly in `star_faint`, rarely `star` | peek only |
| `ripple` | night peek, on a tap: a front runs from where the finger landed at 1600 px/s (the panel in 0.5–0.9 s); each star it reaches lifts to the brightest colour of its kind (`star` or `star_cool`, never above the clock) and settles back, easing in and out over 500 ms. The waking tap lights the sky that way, each star dark until the front comes, while the text and moon fade in over 300 ms; a tap in the peek lifts the stars it keeps lit. A new tap replaces a running ripple; 60 fps while it runs | peek only |

Behind the `ACTIVE` swipe pages (also under the power and focus dialogs and,
faintly, the notification centre, not behind
the other details or the options page, never at night) the boot glow drifts on, dimmed
(`display.active_glow`, 0.4; 0 switches it off), in the light theme as a
dawn in gold, rose and apricot (`theme_light.boot_glow_1..3`). Cards are
see-through over it, as the boot skeleton's. It never stops: it drifts at
30 fps until `ACTIVE` times out, the page itself is drawn once a second
and at `animation_fps` while anything on it moves. Mid-slide both pages
are drawn anew over the standing glow: a copy of the outgoing frame
carried its glow along, and the glow's left and right edges met as a
visible seam. The glow lowers the contrast of text over it, see
the comment at `display.active_glow`.

The glow is its own GPU layer (`App.glow_layer`), here and on the focus
screen: its 320×180 canvas goes up as a small texture the GPU scales to
the panel, the page is drawn onto a transparent surface and uploaded only
when it changed, and between page frames the loop only redraws and
uploads the canvas: scaling the canvas up on the CPU (pygame's
`smoothscale` has no SIMD on ARM) kept most of a core busy. The GPU's
linear filter also makes the glow look a little softer. Not layered:
while an overlay fades (`compose_reveal` blends whole frames; the first
one is put together on the CPU once, `frame_copy`), under the power and
focus dialogs and "Focus done" (pygame blends the dialog's shade over the
layer's half-transparent text edges only roughly), on the boot and power
screens, and without a renderer (headless, `--snapshot`): there the glow
is in the frame as before. A `Texture` made by size has no alpha in
pygame (XRGB, blend mode none): the page layer's is made from an alpha
surface.

Each glow is scaled to every whole pixel size of its breathing once and
kept (103 sizes, ~19 MB per palette), not every frame. The frame texture
of the CPU path is made from the frame surface, not as a streaming
texture by size: it presents faster. Measurements behind these choices:
vault note `Eos_Performance.md`.

CO₂ colours: below 1000 ppm ok, below 1400 warning, above critical plus
a wind icon (ventilate).

The client draws into a surface that the GPU turns, scales and shifts
(`pygame._sdl2.video` renderer, vsync): turned on the CPU, the Pi 4
stayed below 30 fps with uneven swipes. The page buffer is used only
mid-slide. `animation_fps` is 60: Eos holds it with the odd late frame.
`DESK_DISPLAY_LOG=DEBUG` logs frames, rate and longest gap of every
animation, and every animation frame more than 30 ms late with the
previous frame's render and present time, the garbage collector's time in
between and the age of the data (a fresh fetch points at the collector
thread holding the GIL). An animation's stats end with it: the wait at
the 20 Hz idle poll after it is no stall.

Image retention: the panel is an LCD (it has a backlight), so no OLED
burn-in, but a static high-contrast layout ~16 h a day can leave a faint
ghost. The frame steps to another of eight offsets within `display.shift_px`
(3 px) each minute, together with the clock's redraw; night is plain black.

Text size rule, for reading from the desk (~50 cm) on the real panel
(8.28 px/mm): anything that carries information is at least 28 px, a cap
height of ~2.4 mm or ~16 arcmin, the usual ergonomic minimum for screen
text. Only the week's titles and times stay at 26 px, so a column
keeps ~14 lines, and the trend axes at 22 px: they only orient, the values
that matter carry their own 28 px labels. Sizes live in `Theme`; check new
screens with
`DESK_DISPLAY_PREVIEW=real`.

### Run on a workstation

The system Python on AstraeusNX has no pygame; use the repo's `.venv`
(gitignored, has `pygame` and `pyyaml`). Run from the repo root: a `../..`
in the interpreter path makes Python 3.14 warn about `sys.prefix`, and
`desk.yml` is found next to the script anyway.

Live data (needs Caddy's root CA in the system trust store; AstraeusNX has
it). Calendars are optional; in fish, `read -sx` keeps URLs and the app
password out of the history:

```fish
read -sx DESK_CALENDAR_PRIVATE_URL     # Nextcloud: calendar ⋯ → "Copy private link"
read -sx DESK_CALENDAR_WORK_URL
read -x  DESK_CALENDAR_USER
read -sx DESK_CALENDAR_PASSWORD        # app password "eos-desk-display"
read -sx DESK_GITEA_TOKEN              # Gitea page: read-only token
read -x  DESK_GITEA_REPO               # owner/name
DESK_DISPLAY_BACKEND=window .venv/bin/python3 eos/desk-display/desk_client.py
```

Calendars need `icalendar` in the `.venv` (`.venv/bin/python3 -m pip install
icalendar==7.3.0`); it is imported only when a calendar URL is set.

Against the mock:

```bash
DESK_DISPLAY_BACKEND=window \
DESK_DISPLAY_STATE=file://$PWD/eos/desk-display/mock_state.json \
DESK_DISPLAY_NOW=2026-11-16T21:47 \
.venv/bin/python3 eos/desk-display/desk_client.py
```

The fish function `eos-mock` (shared workstation dotfiles) runs this from
anywhere: `eos-mock` at the mock's moment, `eos-mock night` on a night with
no meteor shower, `eos-mock shower` at the Quadrantids' maximum, `--real`
for the window size below, `eos-mock snapshot [dir]` for the images.

Window size (`DESK_DISPLAY_PREVIEW`, independent of mock or live data):

| Mode  | Window                                                        |
|-------|---------------------------------------------------------------|
| `dev` | default: the panel's 1280x720 pixels 1:1                       |
| `real`| the panel's physical size (154.56 x 86.94 mm), to judge text and touch targets as on the desk |

`real` draws at 1280x720 as always and scales the finished frame; clicks are
mapped back to panel pixels. It needs this workstation's pixels per mm,
desktop scaling included, which only a ruler gets right. Calibrate once:

1.  `DESK_DISPLAY_PREVIEW=real DESK_DISPLAY_BACKEND=window .venv/bin/python3
   eos/desk-display/desk_client.py`
   (without a value it assumes 96 dpi, 3.78 px/mm, and says so in the log).
2. Measure the window's content width with a ruler (inside the frame), in mm.
3. `set -Ux DESK_DISPLAY_PX_PER_MM (math "3.78 * 154.56 / <measured mm>")`.
   A fish universal variable lives in this host's `fish_variables`, not in
   the repo, so each workstation keeps its own value.
4. Start again and check: the content is now 154.56 mm wide.

`DESK_DISPLAY_NOW` starts the clock at the mock's moment so its calendar
dates stay current; the clock keeps ticking. Also handy for night mode
(`2026-11-16T22:59`, also the Leonids' maximum: the peek shows a shower,
its hint and Leo). Leave it out to run on real time.

Keys: `1` standby, `2` active, `3` night, `4` night peek, `m` a shooting
star (in the night peek), `M` (Shift+m) a night peek at the maximum of
tonight's or the next meteor shower, `c` a night peek with the next
constellation (the twelve months, alternating left and right, then the
six shower maxima with their shooting stars), `0` automatic, `q` quit.
`DESK_DISPLAY_NOW` on a night of another month shows that month's. The mouse stands in
for touch; drag sideways to swipe; at night (`DESK_DISPLAY_NOW`) a click
wakes the peek with its star ripple, another one sends a ripple through
it. Brightness
is emulated by shading the frame; a workstation's own backlight is never
touched.

Render every screen to images (PNG, or BMP when pygame lacks SDL_image as on
Arch):

```bash
DESK_DISPLAY_STATE=file://$PWD/eos/desk-display/mock_state.json \
.venv/bin/python3 eos/desk-display/desk_client.py --snapshot /tmp/desk
```

The two images at the top of this README are `active-home` and
`active-homelab` from these snapshots, as PNG without metadata
(ImageMagick; where pygame writes PNG, the source ends in `.png`):

```bash
for name in active-home active-homelab; do
  magick /tmp/desk/$name.bmp -strip docs/screenshots/eos-$name.png
done
```

Only from `mock_state.json`, never from live data: the public export
sanitizes text, not pixels. Replace them only when a screen changes
visibly; the background glow differs a little on every render, so a new
render is always a new binary in the history.

Colours: all in `theme` in `desk.yml` (accent is teal), the light
palette of `ACTIVE` in `theme_light` (accent berry, touch glow gold),
the berry accent and gold touch glow it gives standby, the focus screen
and boot in `theme_light_standby`, the night
peek's in `theme_night`;
restart or re-render snapshots after a change. The snapshots render
`ACTIVE` light too (`light-*`).

Needs `pygame`, `pyyaml`, `fc-match` (fontconfig) and IBM Plex Sans (also
in Light, for the night clock).

### State document

`mock_state.json` shows the format `sources.py` builds. `hosts` carries
`name` and `state` (`up`, `off` for a missing host with `ephemeral="true"`,
`down` otherwise; same rule as the rack panel), an `up` host also `cpu`,
`mem`, `temp`, `disk`, `updates` and `update_days` (see the homelab page
below). `alerts` and `overall` follow
the rack panel's `state.json`; each alert also carries `since` (see the
notification centre below). `watchdog` is `true` while Alertmanager lists
the `Watchdog` alert, `false` when it answers without it; a document
without the key shows no watchdog note.

| Field                            | Source (Prometheus, verified 2026-11-16)                   |
|----------------------------------|------------------------------------------------------------|
| `climate.indoor.temperature_c`   | `netatmo_sensor_temperature_celsius{module="Office"}`      |
| `climate.indoor.humidity_pct`    | `netatmo_sensor_humidity_percent{module="Office"}`         |
| `climate.indoor.co2_ppm`         | `netatmo_sensor_co2_ppm{module="Office"}`                  |
| `climate.indoor.updated`         | `netatmo_sensor_updated{module="Office"}` (Unix seconds)   |
| `climate.outdoor.*`              | same metrics, `module="Outdoor"` (no CO₂)                  |

| Field                       | Source (Prometheus, verified 2026-11-25)              |
|-----------------------------|-------------------------------------------------------|
| `heating.mode`              | `viessmann_operating_mode_m1` (0 hot water only, 1 reduced, 2 normal, 3 heating + hot water, 4 off) |
| `heating.hotwater_c`        | `viessmann_temperature_hotwater_actual_celsius`       |
| `heating.hotwater_target_c` | `viessmann_temperature_hotwater_target_celsius`       |
| `heating.storage_pump`      | `viessmann_pump_storage_active`                       |
| `heating.heating_pump`      | `viessmann_pump_heating_active`                       |
| `heating.flow_target_c`     | `viessmann_vt_soll_current_celsius{band="min"}` (the heating curve at the current outdoor temperature) |
| `heating.updated`           | `viessmann_last_update_timestamp` (Unix seconds)      |

The `heating` page (hot water, heating circuit) exists only while
`heating.mode` is 1, 2 or 3: in summer the controller runs on hot water
only and the page, with its pager dot, is gone; whoever is on it lands on
`home`. The exporter misses about 1 % of its runs and then writes no values
at all, so the collector keeps the last copy that had a mode; past
`heating.stale_after` both card titles say how old it is. On a client start
without heating data there is no page until the first reading.

`rooms`: one entry per Tado heating zone (`zone_type="HEATING"`), in Tado's
order (`zone_id`), with `name` from `zone_name` (verified 2026-11-25):

| Field          | Source                                |
|----------------|---------------------------------------|
| `temperature_c`| `tado_temperature_measured_celsius`   |
| `target_c`     | `tado_temperature_set_celsius` (missing: zone off) |
| `power_pct`    | `tado_heating_power_percentage`       |
| `humidity_pct` | `tado_humidity_measured_percentage`   |
| `window_open`  | `tado_is_window_open`                 |
| `powered`      | `tado_is_zone_powered`                |

The heating page sums them up at the bottom of the "Heating" card ("11
rooms · 7 heating", open windows in amber); a tap anywhere on the page opens
the room list as a full-page overlay like the week, its close icon closes
it. Two columns: zones whose name ends in " (unten)" go to "Downstairs"
(suffix dropped), all others to "Upstairs", so a zone renamed in Tado can
change column. Per line: measured / target, the valve as a bar
(`theme.heat`), humidity, and the wind icon while Tado sees an open window;
a zone without a target or not powered is drawn grey with "off".

`printer`: Pygmalion, read-only; Eos never controls it (a stray tap would
ruin a print, control stays with Galatea). One instant query over the
metrics below with `job="prusa"` and one for the chamber, in the homelab
cycle (all or nothing with it); the metrics of the rack
collector's `fetch_prusa()`, read by Eos itself. Verified 2026-12-08:

| Field | Source |
|-------|--------|
| `name` | label `printer` (`pygmalion`) |
| `up` | `prusa_up`; the only series while the printer is off |
| `state` | the `state` label of `prusa_printer_state == 1` |
| `progress_pct`, `remaining_s`, `printing_s` | `prusa_job_progress_percent`, `prusa_job_time_remaining_seconds`, `prusa_job_time_printing_seconds`; only while a job runs, gone once it is `FINISHED` |
| `nozzle_c`, `nozzle_target_c`, `bed_c`, `bed_target_c` | `prusa_temp_nozzle_celsius`, `prusa_target_nozzle_celsius`, `prusa_temp_bed_celsius`, `prusa_target_bed_celsius` (a target of 0: none) |
| `z_mm`, `speed_pct`, `flow_pct` | `prusa_axis_z_mm`, `prusa_speed_percent`, `prusa_flow_percent` |
| `finished_at`, `printing_s` | `FINISHED` or `STOPPED` only: `max_over_time(timestamp(prusa_printer_state{job="prusa",state="PRINTING"} == 1)[12h:1m])` and `last_over_time(prusa_job_time_printing_seconds{job="prusa"}[12h])` |
| `chamber_c`, `chamber_humidity_pct` | `shelly_temperature_celsius`, `shelly_humidity_percent`, `{device="Maker-Chamber"}` (`printer.chamber_device`) |

Everything below shows only while the printer is up and in `PRINTING`,
`PAUSED`, `ATTENTION`, `ERROR`, `FINISHED` or `STOPPED`: not when idle,
`READY` or `BUSY`. `FINISHED` ends on its own once the print is taken
off, so no timer of Eos's own.

The `printer` page, the last in `ACTIVE`: pages wrap, so it is one swipe
right from `home`; whoever is on it when it goes lands on `home`.
On the left a ring
with the progress in the state's colour (printing in the accent, paused
amber, attention and error red, finished green with a check, stopped
grey), the state and the Z height, speed and flow only when changed on
the printer. On the right "Time" (remaining, done at, elapsed; once done,
when it ended and the print time) and "Temperatures" (nozzle and bed
against their targets, amber more than 5 °C off as on the rack panel,
the chamber's temperature and humidity). The end is the printer's
estimate counted on from the fetch; while paused or waiting for a hand
"Done at" is "–", the end moves until it goes on. Past
`source.stale_after` the card titles say how old it is. No taps.

The print status, a small ring and one line, in the footer after the
alert text (also under the open centre, which only darkens the footer)
and in the night peek's last line:
"Print 63 % · done 00:24", "Print paused · 63 %", "Print attention ·
63 %", "Printer error", "Print done 21:22", "Print stopped 21:22"; a
time a day or more away with its weekday. None without fresh data: old
progress would pass as now. Snapshots `standby-printing`,
`standby-printing-ok`, `active-printer`, `active-printer-attention`,
`active-printer-finished`, `active-printer-stale`, `night-peek-printing`,
`night-peek-printing-attention`, `light-active-printer`; the mock's
print shows only in these.

`calendar`: a list of events from the two Nextcloud calendars (Private,
Work). Every 15 minutes
`sources.py` sends one CalDAV `calendar-query` `REPORT` per calendar
(RFC 4791) with a time range of today to today + 8 days and `<C:expand>`:
Nextcloud returns only that window, recurrences already resolved into single
instances (date-times in UTC). `icalendar` parses each instance; cancelled
events are dropped, an unreadable one is skipped and counted in the log, so
it cannot pin its calendar to the last copy. Credentials: `DESK_CALENDAR_USER`
plus an app password
of its own (`DESK_CALENDAR_PASSWORD`, revocable for Eos alone), one URL per
calendar as `DESK_CALENDAR_<NAME>_URL` (today `PRIVATE` and `WORK`). None of
it is logged, only the calendar name and HTTP status. An unset or empty URL
leaves that calendar out.

Adding or removing a calendar needs no code change: add or delete its
`DESK_CALENDAR_<NAME>_URL` line in `~/.config/desk-display.env`, then
`systemctl --user restart desk-display`. `<name>` in lower case names the
calendar in the footer (`_` becomes a space) and picks its marker colour,
`cal_<name>` in `theme` and `theme_light` of `desk.yml`. Without that key
the marker is drawn in `muted` and the client logs a warning; a colour is a
repo change, the calendar itself is not.

| Field      | Value                                                          |
|------------|----------------------------------------------------------------|
| `start`    | ISO 8601 with offset; date only (`2026-11-18`) for all-day      |
| `end`      | same; exclusive, so an all-day event ends the next day          |
| `title`    | text                                                           |
| `calendar` | calendar name (`private`, `work`, ...), picks the marker colour |
| `all_day`  | `true` / `false`                                               |

No `calendar` key shows "No calendar data"; an empty list "Nothing planned".

`calendar_updated`: per configured calendar, the Unix time of its last
successful fetch, `null` until the first one. The footer warns from it (see
above); without the key there is no calendar warning.

`calendar_sync`: the calendar fetch, `running` (asked for or under way)
and `failed` (the last one failed for any calendar). Only from the
collector; the mock has none.

A tap on the "Next" card in `ACTIVE` opens the week; the close icon top
right closes it, as on the options page and the other detail overlays
(not the notification centre, a shade that any tap slides out), where a
tap elsewhere does nothing. Swiping is off while it is open, and
`STANDBY` closes it too. It shows the
next seven days from today (rolling, not Mon–Sun) as an agenda in two
columns: a header per day, one line per event (marker, time or "all day",
title in 26 px), all-day events first, today's finished
events dimmed, a free day in one line ("Sat 21 · free"). A day stays in one
column if it fits; a longer one continues on the right under "(cont.)";
what does not fit at all shows as "+N more", or, when only free days are
left, as "Sat 21 – Sun 22 · free". A grid of seven columns was
tried first: at the real 7" size its 148 px columns left 2.4 mm text,
unreadable at arm's length. A month view was rejected for the same reason.

Left of the week's close icon a sync button fetches the calendars at once
instead of on `calendar_refresh`: the collector wakes from its wait, a
second tap while one is pending adds nothing, one while a fetch runs gets
one more after it. Beside the button "Updated 14:05" (when the oldest
calendar last loaded), "Syncing…" (at least 1 s, so the tap shows) or, in
amber, "Sync failed · updated 14:05", which also follows a failed
automatic fetch. Eos only pulls from Nextcloud: an event entered on the
phone shows once DAVx⁵ has pushed it there. With the mock the button
re-reads the state document. Snapshots `active-week-syncing`,
`active-week-sync-failed`, `active-week-critical` (under the banner).

- `co2_ppm` of `0` means missing: the exporter reports 0 when the module has
  no value. The client shows "–".
- `updated` is the age of the Netatmo reading itself. Office, 7 days: p95
  22 min, max 42 min, hence `climate.stale_after: 45m`.

`climate_history`: the last 24 h of the same metrics (without `updated`)
from one Prometheus range query every `source.history_refresh` (5 min), on
a 5 min grid: `start` (Unix seconds), `step` (300), then
`indoor.temperature_c` / `humidity_pct` / `co2_ppm` and
`outdoor.temperature_c` / `humidity_pct` as lists of 289 values. A missing
step is `null`, and so is a CO₂ reading of `0`. A failed fetch is retried
with the next 15 s cycle; the last copy stays meanwhile. The mock holds the
real data of 2026-11-24/25 in 10 min steps, moved to end on 2026-11-16 at
15:35 (snapshot `active-trends`).

A tap on any of the three climate cards in `ACTIVE` opens the trends
overlay, its close icon closes it: CO₂, temperature and humidity of the
last 24 h stacked on one time axis (labels every 3 h), the night from the
options page as a band across all three. CO₂ is coloured by the card's
thresholds, which show as dashed lines; the header names the peak ("max
3811 at 09:15"). Temperature and humidity draw indoor (`theme.indoor`) and
outdoor (`theme.outdoor`) on one axis each, legend in the temperature header.
Each line ends in its current value. The pair of line colours passed the
dataviz palette check against `bg` (lightness, chroma, colour-blind and
normal-vision separation, contrast); `accent` with `cal_work` failed it.
The light pair (`theme_light`) passed the same check against its `bg`.
Lines are 3 px, drawn at 2x and scaled down, cached per minute.

`system_history`: Eos's own CPU, RAM and SoC temperature of the last 24 h
on the same grid and with the same refresh and retry, fetched together
with `climate_history` (one fails, both keep their last copy): `start`,
`step`, then `cpu_pct`, `ram_pct`, `temp_c`, 289 values each. Three range
queries against the Node Exporter, its `hostname` label from
`source.system_host` (`eos`; empty: no system history), verified
2026-11-26:

| Field     | PromQL                                                              |
|-----------|---------------------------------------------------------------------|
| `cpu_pct` | `100 * (1 - sum(rate(node_cpu_seconds_total{hostname="eos",mode=~"idle\|iowait"}[5m])) / sum(rate(node_cpu_seconds_total{hostname="eos"}[5m])))` |
| `ram_pct` | `100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)`, both `{hostname="eos"}` |
| `temp_c`  | `node_thermal_zone_temp{hostname="eos",zone="0"}` (`cpu-thermal`)  |

CPU is the share of all modes, as on the options page; an `avg` over the
idle and iowait series would halve the idle share. With them come Eos's
own network-health series for the network view, the host overlay's four
fields (below) by `hostname="eos"` instead of the instance, verified
2026-12-16. The mock holds Eos's real data of 2026-11-25/26 up to 15:30,
moved like the climate history, its network fields Eos's of 2026-12-15/16
moved to the same end (snapshots `active-system`, `active-system-network`).

A tap on the figures on the options page opens the system trends: CPU,
RAM and temperature stacked on the trends overlay's time axis with the
night band, its close icon goes back to the options page. CPU and RAM
start at 0 %, so a slow climb (a leak) is not blown up to the full
height; CPU and temperature name their peak. One line per plot, in
`accent`. Both overlays share the drawing (`Painter.trend_axes`,
`trend_lines`). Eos is no row of the homelab page, so its own network
view lives here: the same switch and swipe as on the host overlay below,
and from either view the close icon goes back to the options page.

The homelab page lists each host with its CPU, RAM and temperature in
columns headed on the card's title line, from the source that answers
(AstraeusNX in Windows: CPU only). The rack panel's queries, so both panels
show the same numbers, plus the root filesystem as in `DiskSpaceWarning`;
verified 2026-12-01, the updates 2026-12-17 (all six servers):

| Field  | PromQL (by `instance`)                                                          |
|--------|---------------------------------------------------------------------------------|
| `cpu`  | `100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)`, `or` the same over `windows_cpu_time_total` |
| `mem`  | `100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)`       |
| `temp` | `max by (instance) (node_hwmon_temp_celsius)`: the hottest sensor; thermal zone 0 is `acpitz` on Daidalos and missing on AstraeusNX |
| `disk` | `100 * (1 - node_filesystem_avail_bytes / node_filesystem_size_bytes)`, `{fstype!="tmpfs",mountpoint="/"}` |
| `updates` | `sum by (instance) (apt_upgrades_pending) or max by (instance) (apt_package_cache_timestamp_seconds) * 0`: all origins; a host with nothing pending has no `apt_upgrades_pending` series |
| `update_days` | `(time() - max by (instance) (system_update_last_run_timestamp_seconds)) / 86400`, as in `SystemUpdateOverdue` |

The figures stay in `muted`: a spike is no news, the alerts carry load that
lasts. A disk column appears only while a root filesystem is 70 % full,
before `DiskSpaceWarning`, and colours from its thresholds on (80 %
warning, 90 % critical); a data drive (AstraeusNX's NTFS games disk) does
not count. An updates column (`Upd`) shows a host's pending packages
once its last system-update is 30 days old and packages are pending: the
monthly window missed. It colours from `SystemUpdateOverdue`'s 45 days
on (warning). Pending packages alone are no news, they are the normal
state for most of the month; Debian's security origin is not singled out,
since Boreas and Hephaestus (Raspbian) get their fixes in the main suite.
Eos has no row here; its own overdue update reaches the alerts page.
Without fresh data there are no figures. The hosts take the full width
of the page, so the names stay whole with all five columns.

The `alerts` page, right after `homelab`, exists only while an alert
fires or the watchdog is silent, judged on the last copy also when it is
old: grey rings and "Alerts · 7 min old" then, and no page that comes and
goes with each WLAN gap. The homelab page says nothing about alerts: the
footer has the count, the notification centre the list.
Any page that comes or goes leaves the others where they are: whoever is
on `gitea` stays there when an alert starts (`App.pages` follows the page
shown, not its position); whoever is on the page that goes lands on
`home`. Each alert names how long it has fired ("40 min", "6 h", "3 d")
on its name's line. Snapshots `active-alerts`, `active-alerts-stale`,
`active-alerts-watchdog-silent`.

A tap on a host row opens its last 24 h (`host` overlay): CPU, RAM and the
hottest sensor drawn like the system trends. Each row's tap target is its
own strip, centred on its line, not the usual 96 px: grown, the lower part
of a row opened the next host. The collector fetches the history at
once (`Collector.request_host_history`), the panel says "Loading …" until
then, and keeps the copy for `source.history_refresh`; a failed fetch shows
"No history" and is asked again on the next tap. `host_history` is
`{"host": name}` plus `start`, `step`, `cpu_pct`, `ram_pct`, `temp_c`, from
the instance of the host's `node-exporter` source in `desk.yml`:

| Field     | PromQL, all with `{job="node-exporter",instance="<host>"}`        |
|-----------|-------------------------------------------------------------------|
| `cpu_pct` | `100 - (avg(rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)` |
| `ram_pct` | `100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)` |
| `temp_c`  | `max(node_hwmon_temp_celsius)`                                    |

Unlike the system trends, iowait counts as busy here, as on the rack panel,
so the line ends where the row's figure stands. A workstation's plot has
gaps where it was off or in Windows.

A host with `network-health` data (the servers) also has a network view:
gateway RTT, packet loss toward the gateway and the internet (legend in
the loss header, the validated `indoor`/`outdoor` pair) and, on a WLAN
host, the signal, on the same time axis. RTT and loss start at 0. A
segmented switch "System | Network" left of the close icon changes the
view; a swipe either way does too, as a shortcut, with the page slide.
Switch and close icon stay put while the views slide; a swipe never
changes the host. Without `network-health` data (the workstations) there
is no switch and a swipe does nothing. The same tap fetches both views
(seven range queries instead of three), so switching never shows
"Loading …". `host_history` then also carries:

| Field               | PromQL, all with `{job="node-exporter",instance="<host>"}` |
|---------------------|------------------------------------------------------------|
| `rtt_ms`            | `1000 * max(network_health_ping_rtt_avg_seconds{target="gateway"})` |
| `loss_gateway_pct`  | `100 * max(network_health_ping_loss_ratio{target="gateway"})` |
| `loss_internet_pct` | `100 * max(network_health_ping_loss_ratio{target="internet"})` |
| `signal_dbm`        | `max(network_health_wlan_signal_dbm)`, WLAN hosts only     |

One series per host each, verified 2026-12-16; `max()` keeps it one line.
The view has no thresholds, and the homelab page shows no network state
per host on purpose: lasting loss reaches the alerts page as
`NetworkPacketLoss`, and lasting WLAN latency will with the alert from
#133.

Snapshots `active-homelab-disk`, `active-homelab-updates`,
`active-homelab-disk-updates`, `active-host`
(the mock's Eos history standing in for Mnemosyne's, without network
data: no switch),
`active-host-loading`, `active-host-views` (with the switch),
`active-host-network`, `active-host-network-wired` (without the signal),
`active-host-network-critical` and `active-host-slide` (a third of the
way from the system to the network view).

The notification centre is a shade over the page, like on a phone: a
finger landing in the top 100 px and moving down pulls it, on `STANDBY`
too (which wakes into `ACTIVE`); let go, it follows a flick, else it opens
once past a third of the way. On the open centre a push up closes it the
same way: from anywhere while its list fits, from below the list (the pill
and the footer strip) once the list scrolls. A tap on the pill at the top
or on the critical banner, which covers it, slides it in, any tap slides
it out, except one that stops the gliding list. The footer only shows
the status, it opens nothing. The pill is the shade's handle: grey in
`ACTIVE`, on `STANDBY` only while something is new (then in the accent
colour, as in `ACTIVE`), at the shade's lower edge while it moves or is
open, never over a critical banner. Taps while it slides are ignored. While
something is unread the pill is wider: the first unread entry makes it grow
once (0.45 s, easing out a little past its width), then fade and come back
three times (1.2 s each) and hold the accent colour. A newer entry only
pulses, and the pulse comes back every `animation.pill_repeat` (120 s) until
the centre is opened, which turns the pill narrow and grey again: a single
pulse was easy to miss, a pill pulsing on would draw every frame anew.
Never at night, in `DARK` or `FOCUS`, nor on a detail page; a pulse missed
there comes once the pill shows again, so the morning starts with one. The
entries already there when the client starts (a deploy restarts it) show
the wide pill at once and only repeat.
On top "Active · N": what fires now, critical first, with host, "since 6 h"
from Alertmanager's `startsAt` (`since` in the state document, Unix seconds)
and the summary. Below, the feed of the last `feed.days` (7), newest first,
under a header per day ("Today", "Yesterday", "Monday 23"): an icon per
kind, title, detail line and time. A list longer than the page scrolls
with the finger, the rows passing under the strip with the time: past
either end it follows a third of the way (at most 60 px) and springs back
in 0.3 s; a flick glides on as far as its speed times 0.35 s, easing out
from that speed, and a finger on the gliding list stops it. A thin bar at
the right edge shows where the page is in the list, which ends with "The
feed keeps the last 7 days" (`feed.days`). The centre always opens on the
newest entries. Snapshots `active-notifications-week`,
`active-notifications-scrolled` and `active-notifications-end`.
Top left, in the strip above, the time to the second and the date
("16:47:55 Mon 30 Nov"): no screen shows seconds at rest, the centre is
where to glance at them. Top right Eos' own WLAN: the signal in dBm and a
fan with one to three lit arcs (at or above −82, −75, −68 dBm); a step down
only 3 dB below its threshold, so a signal sitting on one does not make the
fan flicker. Struck through in `warning` while the link is down.
A teal dot marks what is new since the centre was last opened; the pill
shows that there is some (in the accent colour, also on `STANDBY`, so the
morning shows what happened at night), and opening the centre marks it
read. That time lives on Eos in
`~/.local/state/desk-display/feed_read`.
The shade is a tinted pane over the glow: `bg` at alpha 150
(`Painter.SHADE_TINT`) hides the page beneath and lets the drifting glow
show through faintly; the muted feed lines keep 4.5:1 at its brightest.
The pane stays put while the shade's content slides over it, and fades
in over the footer strip as the shade comes down, so the footer is not
left as the one bright strip under the open centre; plain `bg`
where there is no glow (night, `display.active_glow` 0). A blurred
page behind it (one blur per gesture) was tried and dropped: it did not
look right on the panel.

`feed`: entries `{"at", "kind", "title", "detail", "severity"}`, `at` in
Unix seconds, plus `start` for a resolved alert:

| Kind        | Source | Entry |
|-------------|--------|-------|
| `alert`     | Alertmanager, recorded by the client | once resolved: "ExporterDown resolved", host and summary, "14:02–14:20"; while it fires it is under "Active" |
| `household`, `notice` | info alerts (`notify="appliance"`: washer, dryer; else the update window) | when it starts: its summary |
| `backup`    | `backup_last_success_timestamp`, `restic_offsite_last_success_timestamp`, `backup_verify_last_run_timestamp` (+ `_exit_code`, `_fail_count`), `restic_maintenance_last_run_timestamp` (+ `_exit_code`) | one per night: "local 02:15 · offsite 02:15, 06:03 · verified 04:02" |
| `update`    | `system_update_last_run_timestamp_seconds`, `_packages_upgraded_total`, `_exit_code`, `_reboot_required` per host | one per update window (runs within an hour): hosts, packages, failures, "reboot: Daidalos" |
| `deploy`    | `deploy_last_info` from `mnemosyne/scripts/deploy-handler.sh` | only deploys that applied a stack, need a manual step or failed |
| `print`     | `max_over_time(prusa_printer_state{job="prusa",state=~"FINISHED\|STOPPED"}[1m]) == 1` and `prusa_job_time_printing_seconds{job="prusa"}`, 60 s step | one per print that ended: "Print finished" (green) or "Print stopped", "printed 6 h 28 min", at the job's last minute |

The feed holds what the phone gets from ntfy, without ntfy: no topic names
(write access to the phone) on Eos, no internet. Alerts come from
Alertmanager, not Prometheus' `ALERTS`, which knows neither silences nor
mute intervals (Nextcloud's `ServiceDown` fires every night in the
`backup-window`; the query of the alert groups with `muted=false` drops it,
`/alerts` cannot: its `status.mutedBy` is always empty) and carries no
summary.
Alertmanager keeps no history, so the client records firings in
`~/.local/state/desk-display/feed.json` (written safe against a power cut,
kept `feed.days`). Gap: a firing that starts and ends while Eos is off is
missing, Eos's own `NodeDown` first of all; one still firing at the start
is picked up with its real start. Backups, updates, prints and deploys
come from Prometheus (hourly samples of the timestamp gauges, one
`max_over_time` for the deploys) and are complete however long Eos was
off. A print's end counts however briefly the printer showed it: each
minute that saw FINISHED or STOPPED at all, so one 30 s scrape before
the plug goes off is enough (2026-11-18); a plug switched off before the
printer reported the end at all leaves no entry. Like every new entry it
pulses the pill, by day at once, after a night in the morning. Stacks in
`feed.hide_stacks` (`jobiris`) appear only as a count ("1 stack"). Not in
the feed: Diun image updates and CI results (no metric).

`gitea`: board and contributions for the Gitea page, the last page in
`ACTIVE`, there only with `DESK_GITEA_TOKEN` and `DESK_GITEA_REPO`. Every
`source.gitea_refresh` (10 min) `sources.py` reads through Caddy
(`git.home`):

- `user`: the token's login, for the heatmap
- the columns of the project `gitea.project`, per column every issue page
  by page (50 a page), counted open or closed by each issue's own `state`:
  the column endpoint ignores a `state` filter both ways, and a closed
  issue stays in its column until it is moved. The open ones also give
  their due dates
- `users/<login>/heatmap`: contributions in 15 min buckets, summed per
  local day

About eight GETs a refresh, a page more for every 50 issues in a column.
A failure keeps the last copy and waits for the next refresh, as the
calendars do: a hanging Gitea would hold up the homelab cycle. Past
`gitea.stale_after` the card titles say how old it is. The log names only
the exception type and HTTP status, never the token.

Token: a Gitea access token of its own for Eos (user settings →
Applications, name `eos-desk-display`, revocable for Eos alone), scopes
`read:issue` and `read:user`. A missing scope shows as
`gitea: fetch failed (HTTPError 403)` in the journal.

| Field           | Value                                                          |
|-----------------|----------------------------------------------------------------|
| `columns`       | per board column, in board order: `title`, `open`, `closed`, `issues` (every open one, see below) |
| `due`           | every open issue with a due date: `number`, `title`, `due` (ISO date; Gitea keeps the end of that day in UTC, so the date part counts as it is) |
| `contributions` | `start` (the Monday 52 weeks before this week's) and `days`, one count per day up to today |
| `updated`       | Unix time of the fetch                                         |

An issue in `columns`, everything taken from the column endpoint, which
returns whole issues (no request of its own):

| Field                       | Value                                                    |
|-----------------------------|----------------------------------------------------------|
| `number`, `title`           | as in Gitea                                              |
| `labels`                    | the label names (`Priority/High`, `Host/Eos`, ...)       |
| `milestone`, `due`          | the milestone's title and the due date, or `null`        |
| `comments`                  | count                                                    |
| `created_at`, `updated_at`  | ISO times as Gitea gives them                            |
| `text`                      | the body's paragraphs as plain text, up to 900 characters: no headings, lists, quotes, tables or code, nor a paragraph ending in a colon (it leads into a list); links keep their text, bold and code marks go |
| `tasks`, `open_tasks`       | `[done, total]` over the body's checkboxes, and the open ones' texts |

The page: the contributions as a grid, a column per week with Monday on
top, the newest on the right, in four shades of the accent that split the
active days into quarters (one busy day does not flatten the year), beside
it the last 7 days and the year. "Board": open issues per column;
`gitea.done_column` (Done) counts the board's closed issues instead. The
`gitea.progress_column` (In progress) card: its first three titles, then
"Due": open issues due within `gitea.due_days` (30) or overdue, overdue in
red and within 7 days in amber, at least two lines, the rest as "+N more".
That list is the one reminder of a due date: no push, nothing on
`STANDBY`. Snapshots: `active-gitea`, `active-gitea-stale`,
`active-gitea-critical`, `light-active-gitea`.

A tap on a board row (not the done column: its count is not its list)
opens the `column` overlay: every open issue of that column, by priority
(`Priority/*`: Critical red, High amber, Medium white, Low grey, none a
hairline), then in board order, with number, title and where it applies
(`Host/*`, `Workstation/*`, `Device/*`). A list longer than the page
scrolls like the notification centre's. A tap on an issue there, or on
one in the progress card, opens the `issue` overlay: title, priority,
kind, status, places, milestone and due date, its ages and comments, the
`text` paragraphs and, with checkboxes, "Tasks · done/total" with the open
ones, two lines each. Its close icon goes back to the list it was opened
from. Both are as old as the last refresh (10 min at most); the header
says how old past `gitea.stale_after`. The rows keep their own 44 px
(card) or 56 px (list) strip as tap target instead of the usual 96 px:
grown, a row's target would cover its neighbour's middle. Snapshots:
`active-gitea-column`, `active-gitea-column-end`, `active-gitea-issue`
(with tasks), `active-gitea-issue-text`.

## On the device

Settled on Eos (Raspberry Pi OS 64-bit, Debian 13, kernel 6.18, Pi 4 Rev 1.5):

- Rotation: one value, the overlay's `rotation=` in `config.txt` (see
  "Panel orientation"); touch lands under the finger.
- Display: `card1-DSI-1` (vc4), 720x1280. SDL's KMSDRM needs Mesa's EGL/GLES
  (`libegl1 libegl-mesa0 libgles2 libgl1-mesa-dri`; pygame does not pull
  them in) and `SDL_RENDER_DRIVER=opengles2`: with the default renderer only
  the cursor plane showed, the frame stayed black. The client sets it.
- Backlight: `/sys/class/backlight/panel_backlight@1`, levels 0–31, group
  `video` may write it, no udev rule needed. Level 0 is dark. 5 % is level
  2; below 5 % a lit level stays at level 1 and the GPU dims the frame for
  the rest (colour modulation, gamma 2.2). The black ground still glows at
  level 1, only what is drawn gets darker.
- Touch: Goodix capacitive on I²C (`event0`); taps arrive once.
- Fonts: `fc-match` comes with `fontconfig`, not with `fonts-ibm-plex`.
- WLAN: the Pi's brcmfmac firmware hung after a WPA3 (SAE) external-auth
  failure while roaming between FritzBox and repeater ("Ext Auth request to
  supplicant failed (-22)", then every scan failing with -52). Raspberry Pi's
  own `rpi-brcmfmac.conf` misses the SAE_EXT bit (raspberrypi/linux #7634,
  #7730); `/etc/modprobe.d/rpi-brcmfmac.conf` with
  `options brcmfmac roamoff=1 feature_disable=0x2282000` (same name, so it
  replaces the shipped file) keeps the Pi on WPA2. In the repo:
  `eos/modprobe/rpi-brcmfmac.conf`.
- WLAN power save is off: brcmfmac turns it on, and the sleeping radio made
  every sparse packet wait for it to wake up.
  `/etc/NetworkManager/conf.d/50-wifi-powersave-off.conf`, shared with
  Hephaestus: `shared/networkmanager/`. It takes effect only with a
  NetworkManager activation (boot, `nmcli connection up`). After some boots
  Eos joins the FritzBox first and wpa_supplicant then roams to the repeater
  on its own; from that roam on the latency is back, although
  `iw dev wlan0 get power_save` still says off. The gateway RTT from
  `network-health` shows it; `sudo nmcli connection up <profile>` clears it.
  That slow state is not power save, and any roam can cause it, not only
  the one after boot (#133); `wlan-relink.service` reactivates the
  connection when it lasts (`shared/README.md`, "wlan-relink.sh").
-  Journal: Pi OS ships `Storage=volatile`;
  `/etc/systemd/journald.conf.d/50-persistent.conf`
  (`Storage=persistent`, `SystemMaxUse=100M`) keeps the previous boot. In the
  repo: `eos/journald/50-persistent.conf`.
- Host setup: `shared/scripts/host-setup.sh` has an `eos` branch (packages,
  links, both copies above, units, cron); run it on Eos as the login user.
- Panel orientation: `dtoverlay=vc4-kms-dsi-ili9881-7inch,rotation=90` in
  `config.txt` (with `display_auto_detect=0`) loads the Touch Display 2
  explicitly and marks the panel as turned. The console and Plymouth honour
  that and come out landscape; scanout stays portrait, since vc4 turns by
  0 or 180 only, so the desk client keeps turning its frame on the GPU.
  It reads the angle at start from
  `/proc/device-tree/soc/dsi@7e700000/dsi_panel@0/rotation` and turns the
  other way round (`rotation=90` → 270, `rotation=270` → 90), so turning the
  panel in the case means changing that one line and rebooting.
  `display.rotate` in `desk.yml` is only the fallback without that entry;
  the journal says which one applied. Quiet
  console: `quiet loglevel=3 logo.nologo
  vt.global_cursor_default=0` on the kernel command line and
  `getty@tty1` masked, so no text shows on the panel; Ctrl+Alt+F2 with a
  keyboard still opens a login. `host-setup.sh` checks all of it.
-  WLAN profile: read-only in
  `/usr/lib/NetworkManager/system-connections/eos-wlan.nmconnection`
  (root, mode 600). NetworkManager only reads that directory, so nothing
  rewrites the file at boot, unlike the Imager's netplan profile that a
  power cut left empty (see "Power cut" below). A change with `nmcli` lands
  as a copy in `/etc/NetworkManager/system-connections/`, which then wins;
  copy it back to keep it safe:

  ```bash
  sudo install -m 600 /etc/NetworkManager/system-connections/<SSID>.nmconnection /usr/lib/NetworkManager/system-connections/eos-wlan.nmconnection
  sudo rm /etc/NetworkManager/system-connections/<SSID>.nmconnection && sync
  sudo nmcli connection reload
  ```

  Second profile for another location, the same way, in
  `eos-wlan-away.nmconnection` next to it. Priority -10, so the home WLAN
  (priority 0) wins wherever both are in range. Created anywhere, the network
  needs no range for `add`. It must offer WPA2 (WPA2/WPA3 mixed is fine):
  the modprobe option above keeps SAE off, so a WPA3-only network fails.

  ```bash
  read -rsp 'PSK: ' PSK; echo
  sudo nmcli connection add type wifi con-name '<SSID>' ssid '<SSID>' \
    wifi-sec.key-mgmt wpa-psk wifi-sec.psk "$PSK" connection.autoconnect-priority -10
  unset PSK
  sudo install -m 600 '/etc/NetworkManager/system-connections/<SSID>.nmconnection' /usr/lib/NetworkManager/system-connections/eos-wlan-away.nmconnection
  sudo rm '/etc/NetworkManager/system-connections/<SSID>.nmconnection' && sync
  sudo nmcli connection reload
  ```
- Calendars: Debian's `python3-icalendar` 6.0.1 is enough (developed
  against 7.3.0). First runs as a service: Nextcloud answered every CalDAV
  `REPORT` from Eos with 207, no fetch or parse warnings in the journal.
- One spontaneous reset during the first test: PM_RSTS `0x1000`, a real
  power-on reset (supply gone), `get_throttled` `0x0` afterwards. Not seen
  again; if it recurs, check the display's GPIO power lead (pins 2/6).

### WLAN watchdog

`eos/scripts/wlan-watchdog.sh` under the system unit
`eos/systemd/eos-wlan-watchdog.service` pings the default gateway every
minute. Offline for 5 minutes, it restarts NetworkManager; offline for 15, it
reboots Eos. The two outages it covers:

- The brcmfmac firmware hangs (see the WLAN bullet above); only a reboot
  clears it.
- The FritzBox steers Eos from 5 to 2.4 GHz (BSS transition request); the
  2.4 GHz AP's RSN IE in the 4-way handshake does not match its beacon, so
  wpa_supplicant drops the link (reason 17). NetworkManager takes that for a
  wrong PSK, finds no secret agent and blocks the profile until restarted
  (`no-secrets`). A NetworkManager restart clears that block.

The reboot needs this boot to have been online once: where no known WLAN is
in range, Eos would otherwise reboot every 15 minutes. A watchdog reboot at
night lights the panel for the boot splash, as a power cut does.

Both actions need root, hence a system unit and copies instead of links
(`host-setup.sh`): root must not run a file the login user can change. A
change to either file is a manual step on Eos:

```bash
cd ~/homelab-infra
sudo install -m 755 eos/scripts/wlan-watchdog.sh /usr/local/sbin/eos-wlan-watchdog
sudo install -m 644 eos/systemd/eos-wlan-watchdog.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable eos-wlan-watchdog
sudo systemctl restart eos-wlan-watchdog
```

Logs: `journalctl -u eos-wlan-watchdog` (only changes between online and
offline, and the actions). Test without acting:
`sudo CHECK_INTERVAL=5 RESTART_AFTER=10 REBOOT_AFTER=20
/usr/local/sbin/eos-wlan-watchdog --dry-run`.

### Service

The client runs from the checkout as the systemd **user** unit
`eos/systemd/desk-display.service`. The webhook handler runs as the login
user and restarts it with `systemctl --user` after a pull that touches
`eos/desk-display/` or `eos/systemd/` (`daemon-reload` first for the
latter), then checks after 5 s that it still runs. A system unit would need
a sudoers rule for that restart, with the user name in it. Logs:
`journalctl --user -u desk-display`. A crashing client restarts with
exponential backoff, 5 s up to 5 min (`RestartSteps=`), so a crash loop
cannot flush the capped journal; a manual start, a deploy restart or a
reboot resets the delay.

Setup, once, on Eos as the login user (`host-setup.sh` checks every step):

1. Caddy's root CA, so the client can read `prometheus.home`,
   `alertmanager.home` and `git.home` (Nextcloud has a public
   certificate). On Mnemosyne:
   `docker cp caddy:/data/caddy/pki/authorities/local/root.crt
   ~/caddy-root.crt`,
   copy it to Eos, then
   `sudo install -m 644 caddy-root.crt
   /usr/local/share/ca-certificates/caddy-mnemosyne.crt && sudo
   update-ca-certificates`.
   Only the Mnemosyne root: Eos stays in the home LAN.
2. Calendars: `install -D -m 600 /dev/null ~/.config/desk-display.env`, then
   one `KEY=value` line each for `DESK_CALENDAR_USER`,
   `DESK_CALENDAR_PASSWORD` and one `DESK_CALENDAR_<NAME>_URL` per calendar
   (`DESK_CALENDAR_PRIVATE_URL`, `DESK_CALENDAR_WORK_URL`; no `export`, no
   quotes needed). The unit refuses to start without the
   file; an empty file runs without calendars. The Gitea page: a line each
   for `DESK_GITEA_TOKEN` (see `gitea` above) and `DESK_GITEA_REPO`
   (`owner/name`).
3. `shared/scripts/host-setup.sh --apply` links the unit to
   `~/.config/systemd/user/`.
4. `sudo loginctl enable-linger $USER`: without lingering the user manager
   and the client only start with a login.
5.  `systemctl --user daemon-reload && systemctl --user enable --now
   desk-display`.

A manual run (`python3 desk_client.py` over SSH) needs
`systemctl --user stop desk-display` first: only one process can drive the
panel.

Panel off, e.g. while Eos is being built: `eos-panel off` from a
workstation (fish function in the shared dotfiles), which touches
`~/.config/desk-display.off` and stops the client. The client leaves the
backlight at 0 when it stops and nothing else lights it; with the marker
the unit does not start (`ConditionPathExists`, also at boot) and the
handler leaves it off. On again: `eos-panel on` (removes the marker,
starts the client); `eos-panel status` shows both. Not `systemctl --user
disable`: the unit is a link into the checkout, and disabling a linked
unit removes the link; restore it with
`ln -s ~/homelab-infra/eos/systemd/desk-display.service ~/.config/systemd/user/`
or `host-setup.sh --apply`, then `systemctl --user daemon-reload`.
Just darker for a moment, client running: `echo 0 >
/sys/class/backlight/panel_backlight@1/brightness` (group `video`, no sudo);
the client sets its own level again at the next change (touch, standby,
night).

Backlight during boot: `systemd-backlight` restores the level saved at the
last clean shutdown (clamped to at least 1 of 31 by default). The client
leaves `brightness.splash` (15 %) when it stops, or 0 when the panel is
switched off (`eos-panel off`), and `eos/udev/90-desk-backlight.rules`
turns the clamp off (`ID_BACKLIGHT_CLAMP=0`): Eos boots at 15 % for the
splash, or dark when switched off, also after a power cut (then also at
night, for the ~12 s until the client goes to night mode; accepted). If the
client does not start, the panel shows the retained splash or the empty
console: `eos-panel off` over SSH darkens it.

Still open:

- Night peek: check on the device at night which level below 5 % (level 1
  plus the frame dimmed) is dark enough and still reads, then set it as the
  default in `desk.yml`, and whether
  `fc-match 'IBM Plex Sans:style=Light'` resolves to the Light file.
- Night peek stars: from the bed, whether the faint 3.5 px ones still show
  and none outshines the clock (`Painter.STAR_SIZES`, `theme_night.star*`);
  whether the twinkle runs smooth below 5 %, where the GPU-dimmed frame
  has fewer levels left (`Painter.STAR_DIP`, `animation.twinkle`); and
  the peek's CPU from the client metrics (its twinkle frames count as
  `still`).
- Shooting star: whether it reads as one on the panel at the peek's level
  and is not too bright or too fast (`animation.meteor`,
  `Painter.METEOR_*`). On the panel it comes only by chance, one peek in
  five; the window's `m` shows one at once.
- Meteor showers: whether a shower peek reads as one (common radiant) and
  does not turn into fireworks, first in the window (`M`), then on the
  panel at night, the first real one the Quadrantids (night of 3 January);
  tune `SHOWER_RATES`, `Painter.SHOWER_*` and the radiants in `SHOWERS`.
  The peek's CPU from the client metrics during a shower peek.
- Constellation of the night: the peek's CPU at rest from the client
  metrics over a real night, unchanged against before.
- Mode fades: at night, whether 500 ms into black and from the peek to
  `ACTIVE` read as calm rather than slow (`animation.fade`), and whether
  the last step of the ramp, from level 1 to off, still shows as one.
- Idle input poll (`IDLE_POLL_HZ`, 20): a touch at rest waits up to 50 ms
  before glow or slide start. 60 Hz would cut that to ~17 ms for some idle
  CPU; nothing feels sluggish so far, check again if it does.

### Options and power

In `ACTIVE` the footer carries a moon (`DARK`), a gear (options page) and
a power symbol (power dialog) on its right, never on `STANDBY` or in the
night peek. At night a swipe in the peek opens `ACTIVE` (a tap only keeps
the peek lit), so night times set by mistake can be undone on the panel:
dark theme, standby brightness, no touch or page glow, back to `NIGHT`
`timeouts.active` after the last touch. Swipe and its
timeout also hold an `ACTIVE` that was in use when the night began.
Tap targets are at least 96 px (~11.6 mm) wherever the drawn control is
smaller.

`DARK`: the frame fades to black (`animation.fade`) as the backlight dims
to 0 over `animation.dim`, no banner. It holds through the night window and the morning until the next
tap or swipe, which wakes as from `STANDBY` (day: `ACTIVE`) or `NIGHT`
(night: `NIGHT_PEEK`). Not persisted: a client restart starts as usual.

Options page: the theme of `ACTIVE` (Dark / Light in the header; light is
for a sunlit room where the dark one no longer reads, `STANDBY`, night,
boot and the power screen stay dark, standby, the focus screen and boot
then with a berry accent), brightness of standby, active,
night peek and the focus screen (5 % steps, the panel shows a new level
for 2 s; standby and night peek go on in 1 % steps from 5 % down to 1 %,
the others stop at 5 %), night start
and end (15 min steps), "Standby after", the timeout of `ACTIVE`
(`timeouts.active`, 30 s / 1 / 2 / 5 min; a running `ACTIVE` takes a change
at once, the night peek keeps `timeouts.peek`) and the standby contrast
(`high`: on `STANDBY`
every text, titles included, in the text colour on black, the cards only
outlined; the focus screen stays as it is). Every change
applies and saves at once to `~/.config/desk-display/settings.yml`, only
the keys that differ from `desk.yml`, written safe against a power cut
(temporary file, fsync, rename). A deploy never touches it; "Reset to
defaults" deletes it; a broken or hand-edited file falls back to
`desk.yml` per key, with a warning in the journal. No orientation switch:
the splash and console follow `config.txt`, which the client cannot change.
At the bottom the commit the client runs and when it started ("4cb215c ·
started Wed 20:28", read from `.git` at start, no `git` call): after a
push it shows whether the new code is up. Beside the heading Eos's CPU,
RAM and SoC temperature ("CPU 9 % · RAM 18 % · 50 °C"), read locally from
`/proc/stat`, `/proc/meminfo` (used = not `MemAvailable`) and the first
thermal zone, so they show without network too. CPU is the use over the
last second; the page itself redraws once a second, so it shows the idle
load, not that of an animation. For the first second after opening it
says "CPU –". A tap on them opens their last 24 h (system trends, below
`system_history`).

Power dialog, two steps: Restart / Shut down / Cancel, then "… Eos now?"
with the confirm button on the side the choice was not on and Cancel in
its place, so a double tap cancels. A tap beside the dialog or 10 s
without one cancels too. On confirm the panel shows "Restarting…" or
"Shutting down…" over the boot glow, then the client runs `systemctl
reboot` / `poweroff`. Only with the `kmsdrm` backend: in a workstation
window the dialog answers "Only on Eos" instead. The client has no login
session, so logind asks polkit: `eos/polkit/50-eos-power.rules` allows
exactly these actions for the group `eos-power` (no user name in the repo;
`claude-ro` is not a member). Setup, once:

```bash
shared/scripts/host-setup.sh --apply        # copies the polkit rule
sudo groupadd --system eos-power && sudo usermod -aG eos-power "$USER"
sudo reboot                                 # the lingering user manager picks up the group
```

### Focus timer

A tap on the clock (`home` in `ACTIVE`, by day only) opens a dialog with a
stepper (5 min steps, 5 min to 2 h) and Cancel / Start. The stepper starts
at the duration last started, kept in
`~/.local/state/desk-display/focus_last` (so a deploy restart keeps it;
the first time `focus.default`, 25 min); Cancel forgets a change. While a
timer runs, another tap on the clock shows the minutes left, the end time,
Stop and Keep going. A tap beside the dialog or 10 s without one cancels,
as in the power dialog; each step restarts the 10 s. No Pomodoro cycles,
no break timer.

Under the dialog's title the end time ("Ends 14:35"), in amber with what
the timer would run into: the first timed event of `focus.calendars`
(`[work]`; names as in `DESK_CALENDAR_<NAME>_URL`, a name without a
calendar is logged at start) that starts before the end, "Ends 14:35 ·
14:00 Design review", else the start of the night, "Ends 23:17 · 23:00
Night begins". Only a warning: Start still starts. The time comes before
the title, so a long title is what gets cut. All-day events never count;
an event starting exactly at the end does not either.

While a timer runs, `FOCUS` stands in for `STANDBY`: after
`timeouts.active` the panel goes there instead, a tap opens `ACTIVE` as
usual. It shows the boot glow over the whole panel (`focus.glow`, 1.0; 0
a plain background), centred the minutes left in the night clock's light
face (no seconds: a ticking number pulls the eye), "min left · ends
22:03", a bar shrinking with the time left, and the clock small in the
corner; a critical alert shows as a banner, as on `STANDBY`. A timed
event of `focus.calendars` starting within `focus.event_lead` (10 min)
shows under the bar in amber, "In 8 min · Design review", whether or not
the timer ends before it. Its own
brightness (`brightness.focus`, 30 %, on the options page): at the standby
level the glow all but vanishes. The glow is a GPU layer as behind the
`ACTIVE` pages and drifts at `focus.glow_fps` (10), the page beneath the
minutes is drawn once a second; input is polled at 20 Hz. On the `home`
page of `ACTIVE` a teal bar under the clock shrinks with the time left
and the date line ends in "· 17 min" (without "Focus": the longest date
ran into the climate column with it).

The end, by day: the backlight pulses three times (1.2 s each; on `FOCUS`
up to the active level, in `ACTIVE` down to the standby level), then the
end holds until the next tap. On `FOCUS` the focus screen stays and shows
it in its own layout, without the glow (a plain ground at one frame a
second: it may stand for hours, and the glow is most of the focus
screen's CPU): in the first minute a check and "Focus done · 25 min · ended
14:10", then the minutes since the end in the light face, "+7", with
"min over · ended 14:10 · 25 min", and the bar full. Without a speaker an
end nobody saw at least shows from across the room how far past it is.
The tap opens `ACTIVE` as usual, and `ACTIVE` timing out returns to
`STANDBY`. In `ACTIVE` (in use when the timer ends) "Focus done" shows as
a panel over the page instead, from one minute on with how long ago
("Focus done · 7 min ago"), until the next tap or swipe, which does
nothing else; `ACTIVE` timing out first leads to the focus screen's end.
Eos has no speaker, so a timer nobody looks at goes unnoticed: meant for
focus at the desk, not as a kitchen timer. At night (also in an `ACTIVE`
opened from the peek, which offers no timer) and in `DARK` it ends
without light; at night start `FOCUS` gives way to `NIGHT` like `STANDBY`
(the timer counts on), and the night also clears an end left standing.

The timer counts on the monotonic clock. A running one is kept as start
and end in Unix seconds in `~/.local/state/desk-display/focus_running`
(written at start, removed at stop and end), so a client restart (a
deploy) picks it up again. Only once the clock is synced
(`/run/systemd/timesync/synchronized`): after a boot the Pi starts at the
time it last saved, which would stretch the time left. One that ran out
while the client was down is dropped without "Focus done" (journal:
`ran out while the client was down`). The journal logs start, stop and
end (`focus timer: ...`).

### Metrics

What only the client knows goes to Prometheus as a Node Exporter textfile,
`metrics.path` (`/var/lib/prometheus/node-exporter/desk_display.prom`,
Debian's default directory; the exporter runs without arguments). Not a
page on the panel: Prometheus and Grafana keep the history, and a page
would measure itself. CPU, temperature, frequency and undervoltage of the
SoC are Node Exporter metrics already. Counters, so `rate()` gives frame
rate, frame time and CPU per mode and nothing is lost between two writes:

| Metric | Labels |
|--------|--------|
| `desk_display_mode_seconds_total` | `mode` |
| `desk_display_cpu_seconds_total` (process, all threads) | `mode` |
| `desk_display_frames_total` | `mode`, `kind`: `moving` (animation), `still` (at rest), `glow` (glow layer only) |
| `desk_display_frame_seconds_total` | `mode`, `kind`, `phase`: `render`, `present` |
| `desk_display_late_frames_total` (an animation frame more than 1.5 intervals or 30 ms after the previous one) | `mode` |
| `desk_display_info` (value 1), `desk_display_start_time_seconds` | `commit` |
| `desk_display_switched_off` (1 while the marker of `eos-panel off` exists) | — |

Written every `metrics.interval` (60 s: the directory is on the SD card,
and counters lose nothing; scrape interval 15 s) and when the client
stops, without fsync; on Eos only (`kmsdrm`), a workstation preview
writes nothing. If the file cannot be written the journal says so once
and the client runs on. Queries, `[5m]` or longer:

```promql
# share of a core while in each mode
rate(desk_display_cpu_seconds_total[5m]) / rate(desk_display_mode_seconds_total[5m])
# frames a second per mode
sum by (mode) (rate(desk_display_frames_total[5m])) / sum by (mode) (rate(desk_display_mode_seconds_total[5m]))
# mean frame time per mode and kind
sum by (mode, kind) (rate(desk_display_frame_seconds_total[5m])) / sum by (mode, kind) (rate(desk_display_frames_total[5m]))
```

Setup, once (the directory is `root:root 755`, the client runs as the
login user; the collector reads no subdirectories):

```bash
sudo chgrp "$USER" /var/lib/prometheus/node-exporter
sudo chmod g+w /var/lib/prometheus/node-exporter
```

Check after a `prometheus-node-exporter` upgrade that the directory kept
the group (`ls -ld`): the file's age shows as
`node_textfile_mtime_seconds{file=".../desk_display.prom"}`.

That age is the client's heartbeat: `DeskDisplayClientDown`
(`mnemosyne/stacks/monitoring/prometheus/alerts.yml`) fires when the file
is older than 180 s for 5 minutes: the client is not running, hangs, or
cannot write the file. `eos-panel off` leaves the marker before it stops
the client, so the client's last write carries
`desk_display_switched_off 1` and the panel off on purpose stays quiet;
`TextfileMetricsStale` leaves the file out for the same reason. Not
covered: switching off a client that is already dead writes nothing, so
the alert stays until the client runs again (`eos-panel on`) or is
silenced; a client restarting in a loop writes on every start and stop
and may not reach the 180 s.

### Boot splash

Plymouth (`eos/plymouth/`, a script theme) shows the start of the desk
client's boot screen from early boot on: the same three glows, drifting on
the cycles of `Painter.GLOWS`, and "eos" where the client draws it, plus a
hairline progress line (Plymouth's estimate from the last boot) and one
status line. systemd reports every unit it starts to Plymouth;
`eos.script` maps a few to steps ("Checking storage", "Starting network",
"Connecting to WLAN", "Starting Tailscale", "Starting display"), so a hang
shows where it hangs. Going down (`Plymouth.GetMode()` is `shutdown` or
`reboot`) the splash shows a fixed "Shutting down…" or "Restarting…"
instead, without the progress line. Esc with a keyboard switches to the full
boot log.

Hand-over (drop-in in `eos/systemd/plymouth-quit.service.d/`): the client
loads everything that does not need the panel first (imports, fonts, data
fetch), leaves `desk-display.ready` in its runtime directory
(`signal_ready`) and waits for plymouthd to exit (`wait_for_plymouth`).
`plymouth-quit` waits for that marker, at most 15 s, then quits with
`--retain-splash`: the last frame, without progress and status, stays until
the client draws. The client finds the backlight already lit and carries on
with glows and wordmark instead of rising from dark. Without the
hand-over the splash stood still for seconds between Plymouth quitting
and the client's first frame. The glows jump a little at the hand-over:
Plymouth counts its own time. The log line `start-up, seconds since boot`
gives each step.

Images: `render_assets.py` renders them from the client's theme and fonts
(`.venv/bin/python3 eos/plymouth/render_assets.py`, then commit). The
initramfs holds a copy of the theme, so after changing anything under
`eos/plymouth/`: copy the files (`host-setup.sh --apply` adds new ones; a
changed one it reports with its `diff`, copy that with `sudo cp`), then
`sudo update-initramfs -u`. Kernel command line: `splash
plymouth.ignore-serial-consoles` (with `console=serial0` on the line,
Plymouth would fall back to text otherwise).

Test without a reboot, client stopped (`eos-panel off`), as root:

```bash
echo 5 > /sys/class/backlight/panel_backlight@1/brightness
plymouthd --debug --debug-file=/tmp/plymouth.log && plymouth show-splash
plymouth update --status=NetworkManager-wait-online.service   # status line
plymouth quit --retain-splash
grep -iE "script|error" /tmp/plymouth.log | tail
```
- Time zone: `timedatectl` must say `Europe/Berlin`; Raspberry Pi OS does
  not set it on its own (on Eos it is set, in the Imager). Night
  mode and every calendar time (`to_local`)
  follow the system zone.
- Clock before NTP: the Pi 4 has no RTC and Raspberry Pi OS 13 has no
  `fake-hwclock`; at boot systemd sets the clock to the mtime of
  `/var/lib/systemd/timesync/clock`. A clean shutdown writes it, so after a
  reboot the clock is seconds behind; after a power cut it is the last
  sync, behind by the downtime plus up to ~34 min (the longest poll
  interval). The first sync came 27 s
  after WLAN: timesyncd tried before WLAN was up and waited out
  `ConnectionRetrySec` (default 30 s); `eos/timesyncd/50-eos-retry.conf`
  sets 5 s. The boot screen keeps the clock blank until the sync. Left:
  night mode decides on the unsynced clock, so a boot in the morning after a
  power cut can start dark and only light up once the clock jumps.
- Power cut or unplugging: root is ext4 on the SD card (`noatime`,
  `fsck.repair=yes` on the cmdline, so the boot repairs it unasked). The
  client keeps no state; the backlight stays dark through it (see above).
  Writes are few (journal, git pulls, logs), but an SD card cut mid-write
  can still lose or corrupt a file, worst during `system-update` (kernel and
  firmware on the FAT boot partition). Prefer Shut down in the power
  dialog (or `sudo poweroff`) and unplug once the green LED stays off. A
  power cut shortly after boot can leave the Imager's NetworkManager
  profiles (`/etc/netplan/90-NM-*.yaml`, rewritten 9 s after boot) at
  0 bytes, the WLAN one included: Eos then comes back without WLAN and
  needs a cable and a new profile. Hence the read-only WLAN profile above.

Settled: the panel ships with DSI cables for Pi 1–4 and for Pi 5, a GPIO
power cable and screws (product data; Berrybase lists it as "Portrait", same
panel). Active area 86.94 x 154.56 mm, available until at least January 2030.

### Sensors (phase 3)

| Sensor   | Part                                                    | Wiring                                                    |
|----------|---------------------------------------------------------|-----------------------------------------------------------|
| Light    | Adafruit TSL2591 (I²C, fixed address, STEMMA QT)        | 3.3 V pin 1, GND pin 9, SDA pin 3, SCL pin 5               |
| Presence | DollaTek LD2410C (mmWave, 5 V, 79 mA, 3.3 V TTL; 5-pin 2.54 mm: VCC, GND, TX, RX, OUT) | OUT only, on a GPIO (e.g. GPIO 17 / pin 11); no UART |

- TSL2591 cable: elechawk Qwiic kit if it includes the female-jumper
  variant, otherwise solder on a pin header. Shield it from the backlight
  inside the case, or it measures its own panel (feedback loop).
- TSL2591 ground on pin 9: pins 2 and 6 carry the panel's power lead.
- LD2410C: limit the detection zones to the desk with the HLKRadarTools
  app, bed excluded. Check on the device whether it detects closer than
  0.75 m.
