# Services reference

All internal `.home` domains require the Caddy root certificate to be imported on the client. External access from outside the home network requires Tailscale, or — for services proxied via Zephyros — only the Zephyros CA certificate on the accessing device.

---

## Mnemosyne — `192.168.1.10` · Tailscale `100.x.x.x`

Every site below is served by Caddy on port `443` with the internal CA and is reachable over Tailscale. Exception: Nextcloud uses Let's Encrypt and is also public.

| Service | URL |
|---|---|
| Vaultwarden | `https://vault.home` |
| Nextcloud | `https://cloud.<domain>` |
| Gitea | `https://git.home` |
| Immich | `https://immich.home` |
| Grafana | `https://grafana.home` |
| Prometheus | `https://prometheus.home` |
| Calibre-Web | `https://calibre.home` |
| KOSync | `https://kosync.home` |
| Wakapi | `https://wakapi.home` |
| Aether (Weather) | `https://weather.home` |
| JobIris | `https://jobiris.home` |
| Carousel | `https://carousel.home` |
| Syncthing | `https://syncthing.home` |
| Alertmanager | `https://alertmanager.home` |
| Alloy | `https://alloy.home` |
| Rack display mirror | `https://rack.home` |
| Galatea (in development) | `https://galatea.home` |
| RomM | `https://romm.home` |
| Jellyfin | `https://jellyfin.home` |
| Pi-hole admin (Boreas / Zephyros) | `https://pihole-boreas.home`, `https://pihole-zephyros.home`; `pihole.home` is site-local and points at the Pi-hole of the network you are in |
| FritzBox (remote) | `https://fritz-zephyros.home` |

Other ports:

| Service | Port | Notes |
|---|---|---|
| Gitea (SSH) | `2222` | `ssh://git@192.168.1.10`, also over Tailscale |
| Caddy (HTTP) | `80` | |
| Webhook listener | `9000` | docker0 `172.17.0.1` only |
| iperf3 server | `5201` | Target of `network-quality.sh` |

> Disabled Caddy sites: `homepage.home` (stack under the `inactive` profile), `blog.<domain>`, `ghostwrite.home` and `ghostproxy.home` (Ghost, Ghostwrite and GhostProxy under the `inactive` profile; `ghost-db` keeps running for the nightly backup dump) and `viessmann.home` (see Hephaestus). Their Pi-hole records on Boreas still exist.

> Services without a URL: `diun` (image update notifications via ntfy), `gitea-runner` (Gitea Actions) and `discord-inactivity` (Discord bot, in development, under the `inactive` profile).

### Monitoring exporters (internal only)

| Exporter | Port | Notes |
|---|---|---|
| Node Exporter | `9100` | System metrics |
| Blackbox Exporter | `9115` | HTTP uptime checks |
| Alertmanager | `9093` | Alert routing → ntfy |
| Netatmo Exporter | `9210` | Weather station |
| Fritz Exporter (home) | `9787` | FritzBox home network |
| Fritz Exporter Lua (home) | `9042` | FritzBox DECT + system metrics via Lua API |
| Tado Exporter | `9100` | Heating metrics |
| Nextcloud Exporter | `9205` | Nextcloud metrics |
| cAdvisor | `8080` | Container metrics |
| Shelly Exporter | `9117` | Shelly smart plugs (Gen1 + Gen2/3) |
| Midea Exporter | `9116` | Midea AC (LAN, cloud only on first run) — scrape job disabled |
| smartctl Exporter | `9633` | Disk health, native systemd service on the host |
| Prusa Exporter | `9118` | PrusaLink: temps, state, job progress (Pygmalion MK4S) |

> Prometheus (`9090`) and all exporters are internal only. Never expose these ports externally. Prometheus, Alertmanager and the Node, Blackbox, Fritz, Fritz Lua and Shelly exporters publish their ports on `127.0.0.1` only (host-side `curl` for debugging); Prometheus scrapes them by container name. The Midea and Meross exporters still publish on all interfaces when their profile is active. `prometheus.home` answers write requests to the lifecycle API (`/-/*`) with `403` for every client. `alertmanager.home` is read-only for every client: anything but `GET`/`HEAD` gets `403`, so silences need an SSH tunnel or `amtool` (RUNBOOK "Silence an alert").

---

## Boreas — `192.168.1.11` (home network) · Tailscale `100.x.x.x`

| Service | Port | Notes |
|---|---|---|
| Pi-hole | `80` | DNS filtering, v6; admin at `http://192.168.1.11/admin` |
| Unbound | `5335` | Upstream for Pi-hole only |
| Node Exporter | `9100` | Docker, scraped by Prometheus on Mnemosyne |
| Pi-hole Exporter | `9666` | systemd service, scraped by Prometheus |

---

## Zephyros — `192.168.1.11`* (remote network) · Tailscale `100.y.y.y`

> \* Zephyros shares the `192.168.1.0/24` range with the home network, but is on a physically separate network at the remote site. No routing conflict — Tailscale addresses it exclusively via `100.y.y.y` from the home network.

| Service | Port | Notes |
|---|---|---|
| Pi-hole | `53`, `8081` | DNS filtering, v6; web UI on `8081`, reached as `https://pihole-zephyros.home` |
| Unbound | `5335` | Upstream for Pi-hole only |
| Caddy | `80`, `443` | Reverse proxy → Mnemosyne via Tailscale; `80` redirects to HTTPS |
| Node Exporter | `9100` | Scraped by Prometheus on Mnemosyne via Tailscale |
| Pi-hole Exporter | `9666` | systemd service, scraped via Tailscale |
| Fritz Exporter | `9787` | FritzBox of the remote network |
| Fritz Exporter Lua | `9042` | FritzBox DECT + system metrics via Lua API |

### Proxied domains (via Zephyros Caddy → Mnemosyne)

Devices on the remote network without Tailscale can access all `.home` services of Mnemosyne after importing the Zephyros CA certificate. Pi-hole on Zephyros resolves them to Zephyros (`192.168.1.11`); Caddy proxies them to Mnemosyne via Tailscale.

| Domain | Notes |
|---|---|
| `pihole.home`, `pihole-zephyros.home` | Local Pi-hole admin, not proxied |
| `fritz-zephyros.home` | Local FritzBox UI, not proxied |
| `prometheus.home`, `alertmanager.home`, `alloy.home` | Read-only: only `GET`/`HEAD` pass, anything else gets `403` (no login of their own; blocks `/-/quit` and new silences) |
| all other Mnemosyne `.home` sites | Proxied to Mnemosyne's Tailscale IP, with the site's name as `Host` and SNI |

Details: `zephyros/README.md`.

---

## Hephaestus — `192.168.1.13` · Tailscale `100.x.x.x`

| Service | Port | Notes |
|---|---|---|
| vcontrold | `3002` | Viessmann KW2 daemon, bound to `127.0.0.1` only |
| Viessmann Control API | `8081` | **Disabled** — see below |
| Node Exporter | `9100` | Scraped by Prometheus on Mnemosyne (60s interval) |

> The Flask control API backed a Grafana panel for setting heating values (slope, level, setpoints). It is disabled (`viessmann-api.service` stopped and disabled) because writing values to the boiler produced errors. The `viessmann.home` Caddy sites on Mnemosyne and Zephyros are commented out so that an accidental `systemctl start` does not reopen the route. Reading is unaffected: vcontrold and the exporter keep running.

---

## Daidalos — `192.168.1.x` · Tailscale `100.x.x.x`

| Service | Port | Notes |
|---|---|---|
| k3s API | `6443` | Single node, traefik + servicelb disabled |
| Flux | — | Reconciles `clusters/daidalos/` from Gitea |
| Node Exporter | `9100` | Debian package, scraped by Prometheus on Mnemosyne |
| smartctl Exporter | `9633` | Debian package |
| Webhook listener | `9000` | Gitea webhook → `gitea-webhook-handler.sh` |

---

## Eos — `192.168.1.x` · Tailscale `100.x.x.x`

| Service | Port | Notes |
|---|---|---|
| Node Exporter | `9100` | Debian package, scraped by Prometheus on Mnemosyne; textfile `desk_display.prom` |
| Webhook listener | `9000` | Gitea webhook → `gitea-webhook-handler.sh` (restarts the desk client) |

The desk client itself serves no port: it reads Prometheus, Alertmanager and the calendars and draws on the panel (`eos/README.md`).

---

## Workstations

| Host | Service | Port | Notes |
|---|---|---|---|
| AstraeusNX (`192.168.1.x`) | Node Exporter | `9100` | Scraped by Prometheus on Mnemosyne |
| AstraeusNX | Ollama | `11434` | Native, `127.0.0.1` only |
| AstraeusNX | Open WebUI | `8080` | `astraeus_nx/stacks/ollama/`, host network |
| AstraeusNX, Windows boot | Windows Exporter | `9182` | Scraped as job `windows` |
| Proteus (`192.168.1.x`) | Node Exporter | `9100` | Scraped by Prometheus on Mnemosyne |
| Pandora (`100.x.x.x`, Tailscale) | Node Exporter | `9100` | Tailscale IP only (`pandora/README.md`), scraped by Prometheus on Mnemosyne |

---

## DNS records (Pi-hole, Boreas)

Every Mnemosyne site listed above, `<domain>`, `cloud.<domain>` and `blog.<domain>` resolve to Mnemosyne (`192.168.1.10`). The two subdomains are also public via deSEC DynDNS. Other records:

| Domain | Resolves to | Notes |
|---|---|---|
| `mnemosyne.local` | `192.168.1.10` | |
| `boreas.local` | `192.168.1.11` | |
| `hephaestus.local` | `192.168.1.13` | |
| `homepage.home`, `ghostwrite.home`, `ghostproxy.home`, `blog.<domain>` | `192.168.1.10` | Stale: Caddy site disabled |
| `viessmann.home` | `192.168.1.10` | Stale: Caddy site disabled, API off |

## DNS records (Pi-hole, Zephyros — remote network)

Every proxied `.home` site resolves to Zephyros (`192.168.1.11`) → Zephyros Caddy → Mnemosyne via Tailscale. Source: `zephyros/pihole/pihole.toml`.

---

## Storage paths

| Data | Path | Host |
|---|---|---|
| Vaultwarden | `/mnt/vault/vaultwarden/data/` | Mnemosyne |
| Caddy TLS | `/mnt/vault/caddy/` | Mnemosyne |
| Nextcloud files | `/mnt/codex/nextcloud/data/` | Mnemosyne |
| Nextcloud DB | `/mnt/codex/nextcloud/db/` | Mnemosyne |
| Gitea | `/mnt/codex/gitea/data/` | Mnemosyne |
| Immich uploads | `/mnt/codex/immich/upload/` | Mnemosyne |
| Immich DB | `/mnt/codex/immich/db/` | Mnemosyne |
| Ghost content | `/mnt/codex/ghost/content/` | Mnemosyne |
| RomM library, saves, config | `/mnt/codex/romm/data/{library,assets,config}/` | Mnemosyne |
| RomM DB | `/mnt/codex/romm/db/` | Mnemosyne |
| Jellyfin config, cache | `/mnt/codex/jellyfin/{config,cache}/` | Mnemosyne |
| Jellyfin library | `/mnt/media/library/` (WD My Passport) | Mnemosyne |
| Calibre library | `/mnt/codex/calibre-library/Library/` | Mnemosyne |
| Syncthing vault | `/mnt/codex/syncthing/obsidian/` | Mnemosyne |
| Claude Code auto-memory | `/mnt/codex/syncthing/claude/memory/<name>/` | Mnemosyne |
| Wakapi data | `/mnt/codex/wakapi/` | Mnemosyne |
| Alertmanager data | `/mnt/codex/alertmanager/` | Mnemosyne |
| Netatmo token | `/mnt/codex/netatmo-exporter/` | Mnemosyne |
| Tado token | `/mnt/codex/tado-exporter/` | Mnemosyne |
| Midea device credentials | `/mnt/codex/midea-exporter/` | Mnemosyne |
| Carousel job output | `/mnt/codex/carousel/jobs/` (last 30 renders, older pruned automatically) | Mnemosyne |
| Docker data root | `/var/lib/docker/` (NVMe boot SSD) | Mnemosyne |
| containerd root | `/var/lib/containerd/` (NVMe boot SSD) | Mnemosyne |
| Backup target (local) | `/mnt/backup/` | Mnemosyne (UUID `XXXX-XXXX`) |
| Backup target (offsite) | Hetzner Storage Box, restic repository over SFTP (client-side encryption) | External — Germany/Finland |
| restic config | `/etc/restic/restic-offsite.env` (template: `mnemosyne/scripts/restic-offsite.env.example`) | Mnemosyne |
| restic password | `/root/.config/restic/password` — must also exist in Vaultwarden and offline; without it the repository is unrecoverable | Mnemosyne |
| restic cache | `/var/cache/restic/` | Mnemosyne |
| Offsite SSH key | `~/.ssh/hetzner_storagebox` (no passphrase — used by the unattended restic units) | Mnemosyne |
| Fan metrics | `/var/lib/node_exporter/textfile_collector/fan.prom` | Mnemosyne |
| vcontrold config | `/etc/vcontrold/` | Hephaestus |
| Viessmann metrics | `/var/lib/node_exporter/textfile_collector/viessmann.prom` | Hephaestus |
| Viessmann change log | `/var/log/viessmann-control.log.json` | Hephaestus |

---

## Symlinks

| Symlink | Target |
|---|---|
| `~/stacks/` | `~/homelab-infra/mnemosyne/stacks/` |
| `/usr/local/bin/backup-services.sh` | `~/homelab-infra/mnemosyne/scripts/backup-services.sh` |
| `/usr/local/bin/verify-backup.sh` | `~/homelab-infra/mnemosyne/scripts/verify-backup.sh` |
| `/usr/local/bin/restore-services.sh` | `~/homelab-infra/mnemosyne/scripts/restore-services.sh` |
| `/usr/local/bin/restic-offsite.sh` | `~/homelab-infra/mnemosyne/scripts/restic-offsite.sh` |
| `/usr/local/bin/restic-maintenance.sh` | `~/homelab-infra/mnemosyne/scripts/restic-maintenance.sh` |
| `/usr/local/bin/restic-unit-metrics.sh` | `~/homelab-infra/mnemosyne/scripts/restic-unit-metrics.sh` |
| `/usr/local/bin/restart-stacks.sh` | `~/homelab-infra/mnemosyne/scripts/restart-stacks.sh` |
| `/usr/local/bin/tailscale-metrics.sh` | `~/homelab-infra/mnemosyne/scripts/tailscale-metrics.sh` |
| `/usr/local/bin/fan-metrics.sh` | `~/homelab-infra/mnemosyne/scripts/fan-metrics.sh` |
| `/usr/local/bin/container-update-metrics.sh` | `~/homelab-infra/mnemosyne/scripts/container-update-metrics.sh` |
| `/usr/local/bin/export-grafana-dashboards.sh` | `~/homelab-infra/mnemosyne/scripts/export-grafana-dashboards.sh` |
| `/usr/local/bin/pump-alerts-deploy.sh` | `~/homelab-infra/mnemosyne/scripts/pump-alerts-deploy.sh` |
| `/usr/local/bin/system-update` | `~/homelab-infra/shared/scripts/system-update.sh` |
| `/usr/local/bin/check-container-updates`, `check-container-updates.sh` | `~/homelab-infra/shared/scripts/check-container-updates.sh` |
