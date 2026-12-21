# Hephaestus

Raspberry Pi 3B+ attached to the **Viessmann Vitotronic 200 KW2** controller of
the oil boiler (VITOLA 200) via a USB Optolink adapter. Its sole purpose is
heating monitoring; remote control through the API is disabled. It is not a
general-purpose Docker host.

## Architecture

```
Vitotronic 200 KW2
      │  KW2 serial
  /dev/ttyUSB0
      │
  vcontrold  ────────────────────────────────────────────────────────────────
  127.0.0.1:3002   (one connection at a time — serial protocol limitation)
      │
      ├── vclient (CLI)
      │       │
      │       ├── viessmann-exporter.sh  (cron, every minute; a run takes ~30 s)
      │       │       └── writes /var/lib/node_exporter/textfile_collector/viessmann.prom
      │       │
      │       ├── viessmann-api.py  (systemd, port 8081 — DISABLED)
      │       │       └── HTTP API called by Grafana panels to SET parameters
      │       │
      │       ├── hephaestus-display.sh  (systemd, /dev/tty1 → fb1)
      │       │       └── 3-page ANSI dashboard on the 3.5" TFT
      │       │
      │       └── hephaestus-oled.py  (systemd, I²C)
      │               └── 4 rotating pages on a 128x64 SSD1306 OLED
      │
  node-exporter  (Docker, port 9100)
          └── scrapes textfile_collector/ for Prometheus
```

## Components

| File | Role |
|---|---|
| `systemd/vcontrold.service` | Starts vcontrold, bound to `/dev/ttyUSB0` via `Requires=` |
| `vcontrold/vcontrold.xml` | Device ID `2098` (Vitotronic 200 KW2), port 3002, serial config |
| `vcontrold/vito.xml` | Command definitions for the KW2 protocol |
| `scripts/viessmann-exporter.sh` | Reads all metrics in one vclient call, emits Prometheus textfile |
| `scripts/viessmann-api.py` | Flask API with bearer-token auth for write operations from Grafana |
| `tft/hephaestus-display.sh` | Framebuffer dashboard: Heating → Network → Services, 10 s/page |
| `oled/hephaestus-oled.py` | OLED status display: network, services, system, heating, one page at a time |
| `oled/oled-preview.py` | Workstation preview: renders the `hephaestus-oled.py` pages with sample data to a PNG (not deployed) |
| `systemd/viessmann-api.service` | Runs the Flask API as `<user>`, `Requires=vcontrold.service` |
| `systemd/hephaestus-display.service` | Runs the display loop as root (needs fb/tty access) |
| `systemd/hephaestus-oled.service` | Runs the OLED display as root |
| `monitoring/docker-compose.yml` | `node-exporter` with `textfile_collector` volume |

## Setup

`shared/scripts/host-setup.sh` checks everything below (and installs the apt
packages and links with `--apply`), see `shared/README.md`.

### vcontrold

Install from source or package, then deploy config:

```bash
sudo cp vcontrold/vcontrold.xml /etc/vcontrold/vcontrold.xml
sudo cp vcontrold/vito.xml      /etc/vcontrold/vito.xml
sudo cp systemd/vcontrold.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now vcontrold
```

Verify: `vclient -h 127.0.0.1:3002 -c getTempA` should return the outdoor
temperature.

### Prometheus exporter (cron)

```bash
sudo ln -s ~/homelab-infra/hephaestus/scripts/viessmann-exporter.sh /usr/local/bin/viessmann-exporter.sh
sudo mkdir -p /var/lib/node_exporter/textfile_collector
# Add to root crontab:
# * * * * * /usr/local/bin/viessmann-exporter.sh
```

### Control API

>  **Disabled.** Writing values to the boiler produced errors, so
> `viessmann-api.service`
>  is stopped and disabled and the `viessmann.home` Caddy sites are commented
> out.
>  Reading (vcontrold, exporter, display) is unaffected. Don't enable it again
> before
>  the write errors are understood — see RUNBOOK "Enable / disable Viessmann
> Control API".

Create `scripts/.env`:

```
VIESSMANN_API_TOKEN=<secret>
```

Install the unit without enabling it:

```bash
sudo cp systemd/viessmann-api.service /etc/systemd/system/
sudo systemctl daemon-reload
```

API on port `8081`, bearer token required. Endpoints and request bodies:
`wiki/Viessmann-Optolink.md`, "Control API".

### TFT display

```bash
sudo cp tft/hephaestus-display.sh /usr/local/bin/
sudo cp systemd/hephaestus-display.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now hephaestus-display
```

Requires `con2fbmap` (part of `fbset`) to map tty1 to fb1.

### OLED display

```bash
sudo cp oled/hephaestus-oled.py /usr/local/bin/
sudo cp systemd/hephaestus-oled.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now hephaestus-oled
```

Requires `python3-pil` and I²C (`dtparam=i2c_arm=on` in `config.txt`).

### Node Exporter

```bash
cd monitoring
docker compose up -d
```

### Docker log rotation

`docker/daemon.json` → `/etc/docker/daemon.json`. Rotates each container's
json log at 10 MB and keeps 3 files, so a chatty container cannot fill the
SD card. Same reasoning as `mnemosyne/docker/` — see `mnemosyne/README.md`.

```bash
# Deploy (restarts every container on this host):
sudo cp docker/daemon.json /etc/docker/daemon.json
sudo dockerd --validate --config-file /etc/docker/daemon.json
sudo systemctl restart docker
# Log options only apply to new containers:
cd monitoring && docker compose up -d --force-recreate
```

### WLAN power save

Off, as on Eos: brcmfmac turns it on, and the sleeping radio made every
sparse packet (scrapes, SSH, pings) wait for it to wake up.
`shared/networkmanager/50-wifi-powersave-off.conf` goes to
`/etc/NetworkManager/conf.d/` (`host-setup.sh --apply`) and takes effect with
the next NetworkManager activation of the connection (reboot or
`sudo nmcli connection up <profile>`). A runtime
`iw dev wlan0 set power_save off` reaches the driver but leaves the latency
high, and `iw dev wlan0 get power_save` says off either way: the gateway RTT
from `network-health` is the check (more in `eos/README.md`).

After a roam by wpa_supplicant alone the gateway RTT is often slow again
for another reason than power save (#133). `wlan-relink.service`
reactivates the connection when that lasts (`shared/README.md`,
"wlan-relink.sh").

The WLAN profile is pinned to the lower 5 GHz radio of the repeater the
rack also hangs on (BSSID in the vault note `_Hephaestus_Übersicht.md`: a
BSSID can be looked up to a location, and the export does not replace it).
At −65 to −69 dBm wpa_supplicant scanned every 30 seconds (bgscan) and
bounced between that repeater's two 5 GHz radios, so each relink was undone
within a minute. With a BSSID set, NetworkManager passes no bgscan at all. Falling back to another AP gains
little here: without that repeater Mnemosyne is unreachable anyway, and
reading the heating needs no network. If the repeater is replaced, the pin
keeps Hephaestus offline until it is changed. The profile holds the PSK and
lives only on the host:

```bash
sudo nmcli connection modify <profile> 802-11-wireless.bssid <bssid>
sudo nmcli connection up <profile>
# undo: ... 802-11-wireless.bssid ""
```

## Key constraints

- **vcontrold is single-connection.** The KW2 serial protocol cannot multiplex.
  The API uses a threading lock and retries with 12 s backoff to avoid
  collisions
  with the exporter cron. Do not add additional vclient callers without
  coordinating with this lock.
- **`-j` flag converts enums to raw bytes.** `getBetriebArtM1` and
  `getBetriebArtM2` must be fetched without `-j` to get the human-readable
  string (`H+WW`, `NORM`, etc.). The API handles this automatically.
- **KW2 only accepts 0.1-step values.** Neigung and Niveau are rounded to one
  decimal before being sent.
- **vcontrold must be running for the API to start.** The systemd unit uses
  `Requires=vcontrold.service`.
