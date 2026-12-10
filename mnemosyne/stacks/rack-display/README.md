# Rack display — Talos front panel

A 2U touch panel in the front of the rack (Talos) that shows the state of the
homelab in passing: hosts, alerts, backups, containers, network, DNS and the
printer, one page each. The same picture, including the idle and alert
screens, is mirrored at `https://rack.home`.

The panel answers "is anything wrong *now*". History, capacity questions and
anything worth sitting down for stay in Grafana; a page that never says
anything new does not belong on the panel. Design history, measurements and
open points: vault note `Rack_Display.md`.

| Part       | Hardware                                                          |
|------------|-------------------------------------------------------------------|
| Panel      | GeeekPi/DeskPi DP-0059, 7.84", 1280x400, capacitive touch, 2U     |
| Connection | micro-HDMI and USB (touch) to Mnemosyne, 5 V DC                    |
| Host       | Mnemosyne (Pi 5), no extra computer                               |

## Architecture

```
Prometheus + Alertmanager            (monitoring stack)
        │  PromQL, Alertmanager API v2
        ▼
rack-display-collector               container, 127.0.0.1:9119
        │  GET /state.json           rebuilt every REFRESH_SECONDS
        ▼
display_client.py                    systemd on the host, pygame on KMSDRM
        ├── panels/                  one draw() per data page
        ├── system page              drawn by the client itself
        └── mirror.py                :9120 → Caddy → https://rack.home
```

The collector holds all PromQL and draws nothing. The client owns every pixel
and draws everything locally from the state document: one layout per page in
`panels/`, everything can animate, and the panel keeps telling the truth when
the collector is gone (the stale takeover is drawn without it).

## Screens

| Screen      | When                                                      | Shows                                              |
|-------------|-----------------------------------------------------------|----------------------------------------------------|
| `BOOT`      | before the first successful poll, within `boot.grace`     | wordmark, progress, a diagnosis list late in the grace |
| `IDLE`      | at rest                                                   | wordmark and one breathing dot per host, drifting   |
| `DIM`       | `timeouts.idle` after `IDLE`                              | a single low dot: the host is alive, the backlight is not needed |
| `DASHBOARD` | on touch, back to `IDLE` after `timeouts.dashboard`       | the current page                                    |
| `ALERT`     | a critical alert fires, or no data for `source.stale_after` | full-bleed takeover, drawn locally               |

- `ALERT` cannot be swiped away, only acknowledged: a touch or
  `alert.takeover` collapses it to a band over `IDLE`. A different alert
  takes over again; acknowledged is always the one alert.
- `blank.never_when` keeps the panel out of `DIM` while something is
  warning, critical or stale.
- `DIM`, not black: a black panel cannot be told apart from a dead host.
- `BOOT` is a grace period, not a suppression: when it runs out, the normal
  stale handling applies. After the first poll it never comes back.

## Pages

In the order of `pages` in `display.yml`. Static on purpose: swiping works in
both directions and wraps, and an order that never changes can be learned.

| Page         | Content                                                          |
|--------------|------------------------------------------------------------------|
| `overview`   | hosts, firing alerts, backup summary, watchdog line              |
| `alerts`     | what fired in the last 24 hours, one row per alert name          |
| `backup`     | local, offsite, verify and maintenance stages; archives per service |
| `containers` | every container as a dot in a stable grid, verdict on top        |
| `network`    | DSL sync against its maximum, service probes, certificate expiry |
| `pihole`     | latency, errors and block rate per Pi-hole instance              |
| `prusa`      | printer state, progress, nozzle and bed against their targets    |
| `system`     | host facts and the power buttons, see below                      |

Adding a page: a module in `panels/` with `draw(canvas, state, now)`,
registered in `panels/__init__.py`, listed under `pages`. The module
docstrings explain what each page leaves out and why.

## Touch

| Gesture                                  | Effect                                              |
|------------------------------------------|-----------------------------------------------------|
| Tap                                      | next page, wrapping to the first; on `IDLE` or `DIM` the first page |
| Drag sideways on `DASHBOARD`             | the page follows the finger; a flick or a third of the width turns it |
| Tap during `ALERT`                       | acknowledges, the takeover collapses to the band     |
| Drag down from the top, or tap the pill  | opens the notification centre                        |

The notification centre is a shade over the page: what fires now, then the
collector's feed of the last `FEED_DAYS` days (backup nights, resolved
alerts) on sheets of two columns, turned sideways like the pages. Opening it
marks the feed read.

The `system` page acts at the rack when SSH does not: uptime, default route,
age of the collector data, commit and start time of the client (all local,
they answer without network or collector), stay awake for 30 or 60 minutes,
restart the client, restart or shut down Mnemosyne. Power actions take two
steps and run `systemctl reboot`/`poweroff`, allowed for the group
`rack-power` by `mnemosyne/polkit/50-rack-power.rules`. Shutting down stops
Mnemosyne only: Daidalos and the rack switch on the same plug stay on, and
the dead man's switch reports the missing Watchdog, as expected.

## Mirror

`https://rack.home` (Caddy, `lan_only`) shows the live panel. A click on the
picture is a tap, the buttons jump to a page or back to `IDLE`, and `boot`
plays a marked preview of the splash. The mirror is a remote control: a
click at the desk changes what the panel in the rack shows. Its clicks carry
no position, so they never reach the buttons of the `system` page.

| Endpoint          | Purpose                                                 |
|-------------------|---------------------------------------------------------|
| `GET /`           | the page                                                |
| `GET /panel.png`  | the current frame, captured only while a page asks for it |
| `GET /pages`      | the page list                                           |
| `GET /healthz`    | liveness                                                |
| `POST /input`     | `{"action": "tap" \| "page" \| "home" \| "preview"}`    |

The mirror lives in the client, which runs on the host: it binds
`0.0.0.0:9120` and Caddy reaches it through the `caddy_proxy` gateway
`172.24.0.1`. Do not forward the port. During a client restart Caddy holds
requests for up to 8 s (`lb_try_duration`).

## Configuration

`display.yml` (client, on the host) — the comments in the file are the
reference. The keys that change behaviour:

| Key                                  | Meaning                                           |
|--------------------------------------|---------------------------------------------------|
| `pages`                              | page list and order                               |
| `timeouts.dashboard`, `timeouts.idle` | back to `IDLE`, then to `DIM`                    |
| `blank.mode`, `blank.never_when`     | how to blank, and when never to                    |
| `alert.takeover`                     | full-bleed time before the band                   |
| `source.stale_after`                 | no data for this long → stale takeover             |
| `boot.grace`                         | cold start counts as starting up, not as a fault   |
| `animation.*`                        | transitions, touch ring, shade, pill              |
| `burn_in.*`                          | positional drift of everything drawn locally       |
| `mirror.*`                           | browser mirror                                    |

`hosts.yml` (collector) — display order and names only, servers only: the
workstations are mostly off and show on the Eos desk display instead.
Whether a host is expected to be up comes from Prometheus: `ephemeral="true"`
on the target shows it grey when absent, otherwise red. A host with several
sources is up when any of them answers.

Collector environment: `PROMETHEUS_URL`, `ALERTMANAGER_URL`, `HOSTS_FILE`,
`REFRESH_SECONDS`, `SMART_EXPECTED_DEVICES`; `NETWORK_LOCATION` (default
`home`); for the feed `FEED_DAYS` (7), `FEED_REFRESH_SECONDS` (300) and
`FEED_LOG` (`/data/feed.json`).

## Files

```
mnemosyne/stacks/rack-display/
├── docker-compose.yml     collector container
├── collector/             Dockerfile, app.py (PromQL → state.json)
├── hosts.yml              host order, names, sources (collector)
├── display_client.py      screens, system page, notification centre
├── mirror.py              browser mirror and remote control
├── panels/                one module per data page, base.py: Canvas, theme
├── display.yml            client configuration on Mnemosyne
├── display.dev.yml        dry-run configuration, generated from display.yml
└── mock_state.json        state document for a dry run
mnemosyne/systemd/rack-display-client.service
mnemosyne/polkit/50-rack-power.rules
```

State outside the repo, neither backed up (a loss only empties or re-marks
the feed):

| Path                             | Content                                         |
|----------------------------------|-------------------------------------------------|
| `/mnt/codex/rack-display/feed.json` | the collector's alert log for the feed         |
| `/var/lib/rack-display/feed_read`   | when the notification centre was last opened   |

## Deployment

| Changed                                                     | What happens                                                      |
|-------------------------------------------------------------|-------------------------------------------------------------------|
| `display_client.py`, `mirror.py`, `display.yml`, `panels/` | the deploy handler restarts `rack-display-client.service` after the checkout (`applied=`) |
| `collector/`                                                | build and recreate of the collector                               |
| `hosts.yml`                                                 | recreate of the collector (single-file mount)                     |
| `docker-compose.yml`                                        | `docker compose up -d`                                            |
| `display.dev.yml`, `mock_state.json`, `*.md`                | ignored                                                           |
| `rack-display-client.service`                               | manual, see below; the handler skips the client restart in that push (`manual=`) |
| `50-rack-power.rules`                                       | manual copy, see `mnemosyne/README.md`                            |

The unit is a symlink from `/etc/systemd/system/` into the checkout, so the
pull brings the new file; systemd needs `sudo systemctl daemon-reload` and
`sudo systemctl restart rack-display-client`. The handler never reloads:
the checkout is writable by the login user, and a reload from there would be
a way to root. Whether the new code runs shows on the `system` page (commit
and start time).

## Setup on Mnemosyne

Once, in this order:

1. Packages: `python3-pygame`, `python3-yaml` and `fonts-ibm-plex` (in
   Debian's `contrib`).
2. The feed directory on the data disk, before the first start of the
   collector: `mkdir -p /mnt/codex/rack-display` (the deploy handler refuses
   missing bind sources).
3. polkit rule and group `rack-power`: `mnemosyne/README.md`, section
   `polkit/`.
4. Unit, linked into the checkout (it adds the groups `video`, `render` and
   `input` itself):

   ```bash
   sudo ln -s ~/homelab-infra/mnemosyne/systemd/rack-display-client.service \
       /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now rack-display-client
   ```

5. The Caddy site `rack.home` is in the Caddyfile.

The panel reports 1280x400 over EDID; no `video=` line is needed in
`cmdline.txt`.

## Run on a workstation

```bash
RACK_DISPLAY_CONFIG=display.dev.yml \
RACK_DISPLAY_STATE=file://$PWD/mock_state.json \
python3 display_client.py
```

In this directory, with `pygame`, `pyyaml` and IBM Plex. A window instead of
KMSDRM, the heartbeat in `/tmp`, the mirror on `127.0.0.1:9120`. Keys: `1`
idle, `2` dashboard, `3` alert, `4` dim, `q` quit; the mouse stands in for
touch. The power buttons only answer "Only on Mnemosyne".

`display.dev.yml` differs from `display.yml` in four lines; after a change
to `display.yml`, regenerate it with the command in its header.

A pygame without SDL_image, as on AstraeusNX, cannot encode the mirror's
PNG: `/panel.png` then answers `503` and the log says `snapshot failed`.
The window is unaffected.

## Monitoring

The client writes a heartbeat for the Node Exporter textfile collector
(`heartbeat.path`, every `heartbeat.interval`), so a crashed client can be
told apart from a dark room:

| Metric                                      | Meaning                                    |
|---------------------------------------------|--------------------------------------------|
| `rack_display_up`                           | the client runs                            |
| `rack_display_heartbeat_timestamp_seconds`  | wall clock of the last tick                |
| `rack_display_state_stale`                  | 1 while the client has no fresh data       |
| `rack_display_screen{screen=...}`           | the current screen                         |

Alerts in `monitoring/prometheus/alerts.yml`: `RackDisplayClientDown` (no
heartbeat for 3 minutes; the panel is dark or frozen) and `RackDisplayStale`
(the client runs, the collector has not answered for 15 minutes).
