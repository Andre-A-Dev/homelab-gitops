# shared

Files used by more than one host. This README covers `scripts/`: generic
maintenance scripts, each symlinked to `/usr/local/bin/` on every host that
uses it (or run from the checkout where noted).

| Folder | Contents |
|---|---|
| [`workstations/`](workstations/README.md) | Files for the workstations only |
| `apticron/` | `apticron.conf`, linked on all Pis and Daidalos (`wiki/Update-Notifications.md`) |
| `ssh/` | sshd drop-in that turns off password login, `claude-ro` keys (RUNBOOK) |
| `webhook/` | `hooks.json` template for the pull webhook on the Pis and Daidalos |
| `systemd/` | Units used on more than one server (`network-health.{service,timer}`, `wlan-relink.service`) and the `prometheus-node-exporter-apt` drop-in ([pending apt updates](#pending-apt-updates-aptprom)), copied to `/etc/systemd/system/` |
| `networkmanager/` | `50-wifi-powersave-off.conf`: WLAN power save off on the WLAN Pis (Eos, Hephaestus, Pandora), copied to `/etc/NetworkManager/conf.d/` |
| `compose-profiles.yml` | Allowed Compose profiles per host, enforced by CI |

---

## Overview

| Script | Purpose | Hosts |
|---|---|---|
| `system-update.sh` | Manual system update & cleanup | all |
| `check-container-updates.sh` | Check running containers for image updates | Mnemosyne |
| `gitea-webhook-handler.sh` | Pull repo changes and run host-specific actions | Boreas, Hephaestus, Zephyros, Daidalos, Eos |
| `gitea-pull.sh` | Pull latest repo changes unattended (cron) | Boreas, Hephaestus, Zephyros, Daidalos, Eos |
| `host-setup.sh` | Check what a host needs from the repo; `--apply` installs packages and links; run from the checkout | Hephaestus, Boreas, Zephyros, Daidalos, Eos, Pandora |
| `setup-claude-ro.sh` | Provision the read-only user `claude-ro` from `ssh/claude-ro.keys`; run from the checkout with `sudo` | every server and Pandora (RUNBOOK "Set up Claude Code read-only SSH") |
| `network-quality.sh` | Measure a link's throughput, latency and stability toward the iperf3 server on Mnemosyne (`network-quality.conf`) | by hand, on the host under test |
| `network-health.py` | This host's own network without a peer: gateway and internet latency/loss/jitter, DNS, WLAN radio, optional throughput | every server (timer, copied) |
| `wlan-relink.sh` | Reactivate the WLAN connection when the gateway RTT stays slow after a roam | Eos, Hephaestus (service, copied) |

---

## system-update.sh

Manual update cycle for the host system. Detects the package manager
automatically (`apt` or `pacman`/`paru`).

**apt:** `update` → `dist-upgrade` → `autoremove` → `autoclean`  
**pacman/paru:** `paru -Syu` → orphan removal → `paccache -rk2`

After the package cycle: checks for failed systemd units, detects reboot
requirement, writes Prometheus textfile metrics, sends an ntfy notification.

```bash
system-update              # full run
system-update --dry-run    # show what would happen, no changes
```

**Config:** `/etc/system-update.conf` (not in Git, create on each host)

```bash
sudo install -m 644 -o "$(id -un)" /dev/null /etc/system-update.conf
nano /etc/system-update.conf
```

```bash
NTFY_TOPIC=your-topic-name
# NTFY_SERVER=https://ntfy.sh
# TEXTFILE_DIR=/var/lib/prometheus/node-exporter   # Debian prometheus-node-exporter package (Daidalos)
```

**Outputs:**
- Log: `/var/log/system-update.log`
- Metrics: `$TEXTFILE_DIR/system_update.prom`, default
  `/var/lib/node_exporter/textfile_collector/` (the `node-exporter` containers
  mount it). The script warns and skips the metrics if the directory is missing.

---

## check-container-updates.sh

Checks all running Docker containers for available image updates without
downloading image layers. Uses `skopeo` to fetch the remote manifest digest
and compares it against the locally stored digest.

**Dependency:** `skopeo` — `sudo apt install skopeo`

```bash
check-container-updates            # check all running containers
check-container-updates --quiet    # show only containers with updates
```

---

## gitea-webhook-handler.sh

Triggered by a Gitea webhook after every push. Pulls the latest changes and
executes host-specific actions based on which files changed.

Dispatches by hostname:

| Host | Action |
|---|---|
| Boreas | Pull only; every change under `boreas/` is manual |
| Hephaestus | Restarts `vcontrold` if its service file changed |
| Zephyros | `caddy/` changed: validates the Caddyfile, then recreates Caddy; `monitoring/` changed: `docker compose up -d` |
| Daidalos | Pull only (symlinked shared files); Kubernetes manifests go through Flux |
| Eos | `eos/desk-display/` or `eos/systemd/` changed: restarts the desk client (`systemctl --user`, no sudo) and checks it still runs |

Called by `adnanh/webhook` on port 9000, and by `gitea-pull.sh` (argument
`cron`) when cron finds commits the webhook missed. Logs to
`/var/log/webhook-handler.log`.

> Mnemosyne uses its own, CI-gated handler:
> `mnemosyne/scripts/deploy-handler.sh`.

---

## gitea-pull.sh

Cron fallback for the webhook (every 15 minutes) on Boreas, Hephaestus,
Zephyros, Daidalos and Eos, for pushes whose webhook did not arrive (host
offline, Tailscale down). Runs `git fetch`; when upstream has new commits it
runs `gitea-webhook-handler.sh cron`, so a change pulled by cron is applied
like one pulled by the webhook. A `flock` in the handler keeps a webhook and
a cron run from applying the same change twice.

Logs to syslog (`logger`, tag `gitea-pull`) — only on error or when it ran the
handler, silent when up to date. The handler's own lines go to
`/var/log/webhook-handler.log` as a `Cron fallback` block.

Every run writes `gitea_pull.prom` to the Node Exporter textfile directory
(`/var/lib/node_exporter/textfile_collector`, on Daidalos and Eos
`/var/lib/prometheus/node-exporter`):

| Metric | Meaning |
|--------|---------|
| `gitea_pull_last_success_timestamp_seconds` | Last run whose fetch and pull succeeded and left `HEAD` containing upstream |
| `gitea_pull_commits_ahead` | Local commits that are not upstream (rebased under every pull) |
| `gitea_pull_local_changes` | Tracked files with uncommitted changes |

`GitPullFailing` fires after an hour without a success, `RepoCheckoutDrift`
after an hour with local commits or changes (`alerts.yml`, group
`pull-deploy`). The script runs as the login user, so the directory must be
writable for its group; once per host:

```bash
sudo chgrp "$USER" <textfile directory>
sudo chmod 2775 <textfile directory>
```

On Daidalos and Eos check after a `prometheus-node-exporter` upgrade that
the directory kept the group (`ls -ld`); otherwise `GitPullFailing` fires and
the journal shows `cannot write`.

---

## host-setup.sh

Lists per host what a server (or the workstation Pandora) needs from this
repo and checks it: apt packages, links into the checkout, configs copied
out of the repo, binaries built from source, pip modules, systemd units
(enabled or deliberately disabled or masked), host-local files that never
enter the repo (existence only, never read), group membership, boot config
lines, kernel command line words and cron jobs. `CHECKS` adds read-only
commands for single settings in system files (OK on exit 0, the first output
line shown on failure); `--apply` never runs them. Use it on an empty
host after `git clone`, and as a drift check on a running one.

Not linked into `PATH`: run it from the checkout, as the login user.

```bash
cd ~/homelab-infra
./shared/scripts/host-setup.sh            # check only, no root; exit 1 on any MISSING/WRONG
./shared/scripts/host-setup.sh --apply    # add what is missing, then check
```

`--apply` only adds what is missing: apt packages, links, copies (with the
repo file's mode), `config.txt` lines (under `[all]`) and kernel command line
words, with a `.host-setup.bak` of each boot file it changes. A second run
changes nothing, so a paste that runs twice or on the wrong host does no
harm: the hostname picks the branch, an unknown host stops. It never replaces
a file, link or line that exists but differs (it may be a local change worth
keeping; for a `config.txt` setting with another value it names the line),
never enables units and never edits cron. Those come with the command to fix
them. Not covered at all: installing Docker itself, Pi-hole/Unbound,
`tailscale up`, starting stacks.

Runs as the login user from the checkout, not linked to `/usr/local/bin`.
The root crontab needs `sudo`; without a cached `sudo -v` it shows as `SKIP`.
Exit codes: `0` clean, `1` problems found or bad argument, `2` host not
configured yet.

A new host gets its own branch in the `case` with the lists filled from what
the live host really has (read-only `-ro` checks), not from memory.

---

## network-health.py

Checks the network of the host it runs on, with no peer: the default route,
the WLAN radio (signal, band, bitrate, BSSID, power save; WLAN hosts only),
loss, latency and jitter toward the gateway and `1.1.1.1`, and the lookup
time of each resolver (the ones in `/etc/resolv.conf`, the local Pi-hole at
`192.168.1.11` and `1.1.1.1`). `network-quality.sh` answers a different
question: how good is the path toward Mnemosyne.

```bash
network-health                    # report, ~10 s
network-health --count 300        # longer ping run, 1 min
network-health --throughput       # add 25 MB down / 10 MB up, speed.cloudflare.com
sudo network-health --write-metrics   # also write network_health.prom
```

The gateway ping covers the hop that matters most: on Mnemosyne the rack's
WLAN uplink, on Eos and Hephaestus their own radio. With WLAN power save on,
pings 0.2 s apart wait for the radio to wake up; the report says so, and the
latency is real for any sparse traffic.

`network-health.timer` runs it every 5 minutes with `--write-metrics`, as
root, so the script is a **copy** in `/usr/local/bin/network-health`, not a
link: root must not run a file the login user can change. A changed script
needs the copy again on every host. Throughput is never part of the timer
run: it loads the link it measures and depends on Cloudflare. Standard
library only; needs `ping`, `iw` is optional.

Metrics (`network_health.prom`, in whichever textfile directory exists):

```
network_health_route_info{interface,gateway,wireless}
network_health_ping_loss_ratio{target="gateway|internet",address}
network_health_ping_rtt_{avg,max,mdev}_seconds{target,address}
network_health_dns_success_ratio{server,role="system|pihole|external"}
network_health_dns_lookup_seconds{server,role}
network_health_wlan_signal_dbm{interface}
network_health_wlan_bitrate_bits_per_second{interface,direction="rx|tx"}
network_health_wlan_info{interface,bssid,frequency_mhz}
network_health_wlan_power_save{interface}
network_health_throughput_bits_per_second{direction}   # manual runs only
network_health_last_run_timestamp_seconds, network_health_run_duration_seconds
```

Alerts (`alerts.yml`, group `network-health`): ping loss, failing DNS
lookups and a timer that stopped running. There is no latency alert: the
WLAN Pis spend most of their time in a slow state (#133).

**Install** (every server in `host-setup.sh` lists it, `--apply` copies the
files; Mnemosyne has no branch there and installs by hand):

```bash
cd ~/homelab-infra
sudo install -m 755 shared/scripts/network-health.py /usr/local/bin/network-health
sudo install -m 644 shared/systemd/network-health.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now network-health.timer
```

---

## wlan-relink.sh

Keeps the WLAN Pis (Eos, Hephaestus) out of the slow state they fall into
after a roam (#133). When wpa_supplicant reassociates on its own (mesh
roaming, FritzBox steering), the gateway RTT often stays at 30–40 ms instead
of ~5 ms, also in a burst of pings: replies wait for the next beacon. Power
save is not the cause; turning it off at runtime reaches the driver and
changes nothing. A NetworkManager activation clears it, even to the same
BSSID.

`wlan-relink.service` runs it as root and keeps it running. Every minute it
pings the gateway 20 times, 0.2 s apart. An average above 20 ms in three
checks in a row reactivates the active WLAN connection
(`nmcli connection up`, a few seconds without WLAN), at most once per 30
minutes. A check without any reply resets the count: offline is
`eos-wlan-watchdog`'s job on Eos (`eos/README.md`). It watches the effect,
the gateway RTT, not roam events, so it does not depend on what triggered
the slow state.

Logs: `journalctl -u wlan-relink` (slow, fast again, every reactivation and
the RTT right after it). Test without acting:
`sudo CHECK_INTERVAL=5 /usr/local/sbin/wlan-relink --dry-run`.

**Install** (both hosts list it in `host-setup.sh`, `--apply` copies the
files); a changed file needs the copy and a restart on both:

```bash
cd ~/homelab-infra
sudo install -m 755 shared/scripts/wlan-relink.sh /usr/local/sbin/wlan-relink
sudo install -m 644 shared/systemd/wlan-relink.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now wlan-relink
sudo systemctl restart wlan-relink   # after a change
```

---

## Pending apt updates (`apt.prom`)

Every server reports how many apt packages wait for the next update window:
`apt_upgrades_pending` per origin and architecture, plus
`apt_package_cache_timestamp_seconds` and `apt_autoremove_pending`. The
writer is `apt_info.py` from the Debian package
`prometheus-node-exporter-collectors`, run by its own
`prometheus-node-exporter-apt.timer` every 15 minutes. It reads the apt cache
and does not refresh it; apticron's daily `apt-get update` keeps the lists
current. With nothing pending the file has no `apt_upgrades_pending` series
at all, so queries fall back to `apt_package_cache_timestamp_seconds * 0`
(Homelab Overview, table "Updates", column "Pending").

Daidalos and Eos run the native `prometheus-node-exporter` package, which
reads the package's directory: nothing to add there. On Mnemosyne, Boreas,
Hephaestus and Zephyros Node Exporter runs as a container, so the drop-in
`systemd/prometheus-node-exporter-apt.service.d/textfile-collector.conf`
writes `apt.prom` into `/var/lib/node_exporter/textfile_collector/` instead.

The package enables more timers. All but `smartmon` stay idle: they need
tools only its recommends bring (`ipmitool`, `nvme-cli`, ...). `smartmon`
would start wherever `smartctl` and a `/dev/sd*` disk exist (Mnemosyne,
Boreas, Zephyros) and poll SMART, which Mnemosyne avoids on purpose
(`mnemosyne/README.md`). Mask it **before** installing, so the package
never starts it.

**Install** (Boreas, Hephaestus and Zephyros list it in `host-setup.sh`;
Mnemosyne has no branch there and takes the same commands by hand):

```bash
cd ~/homelab-infra
sudo systemctl mask prometheus-node-exporter-smartmon.timer
sudo apt-get install --no-install-recommends prometheus-node-exporter-collectors
sudo install -D -m 644 shared/systemd/prometheus-node-exporter-apt.service.d/textfile-collector.conf \
  /etc/systemd/system/prometheus-node-exporter-apt.service.d/textfile-collector.conf
sudo systemctl daemon-reload
sudo systemctl start prometheus-node-exporter-apt.service   # first run with the drop-in
ls -l /var/lib/node_exporter/textfile_collector/apt.prom
```

The package starts the timer right away, before the drop-in exists. That
first run fails because the package's directory is missing; the `start`
above replaces the failed state with a clean run.

---

## Installation

```bash
# Symlink to /usr/local/bin (run on each host) - never copy, a copy drifts
# (exception: scripts that systemd runs as root, see network-health.py)
sudo ln -sf ~/homelab-infra/shared/scripts/system-update.sh /usr/local/bin/system-update
# Docker hosts only
sudo ln -sf ~/homelab-infra/shared/scripts/check-container-updates.sh /usr/local/bin/check-container-updates

# system-update: create log file with correct ownership (once per host)
sudo install -m 644 -o "$(id -un)" /dev/null /var/log/system-update.log
```
