![Asteria — homelab-gitops](docs/assets/asteria-banner.svg)

# homelab-gitops

[![Validate configs](https://github.com/Andre-A-Dev/homelab-gitops/actions/workflows/validate.yml/badge.svg)](https://github.com/Andre-A-Dev/homelab-gitops/actions/workflows/validate.yml)

Infrastructure-as-code and GitOps source of truth for a self-hosted, privacy-first homelab: Docker Compose stacks on a Raspberry Pi 5, DNS and monitoring satellites on Pi 3s, and a single-node k3s learning cluster reconciled by Flux. Every push is validated in CI and deployed per changed file. No plaintext secrets in tracked files.

## Highlights

- **CI-gated push-to-deploy.** A push runs validation first; only then a deploy job triggers the host. A per-file plan decides what each changed file needs (`up -d`, `--force-recreate` for changed bind-mounted config, rebuild for changed build contexts), verifies the touched containers and reports anything that needs a human.
- **Policy enforced in CI.** Compose config, alert rules, dashboards, `.env.example` drift, update-class labels, the allowed Compose profiles, shellcheck, executable bits and suppressed error output are all checked before anything deploys.
- **Backups that are checked, not assumed.** Nightly local backup, encrypted and deduplicated restic offsite copy, daily verification, weekly prune and integrity check. Each backup unit reports start and result to Healthchecks.io.
- **Monitoring that watches itself.** Prometheus, Alertmanager, Grafana and Loki, with alerts for stale metrics, missing exporters and a Watchdog that must keep firing.
- **Kubernetes on the side.** A single-node k3s cluster reconciled by Flux, for learning; production stays on Compose.
- **Own code where nothing fit.** Exporters for Shelly plugs, the Prusa printer and the Viessmann heating (read over an optical serial link), a weather console and a touch panel for the rack front. In development: Galatea, a control plane for the 3D printer whose power-off interlock fails closed, and a Discord inactivity bot.
- **Agent-assisted, human-committed.** Changes are drafted with Claude Code under written rules; I review every diff, commit and push myself. Details in [Working with AI agents](#working-with-ai-agents).

## About this repository

The public GitHub repository is a sanitized mirror of a private Gitea repository, which is the actual source of truth and deploy target. Internal IPs, domains and personal data are replaced with placeholders (`192.168.1.x`, `yourdomain.dedyn.io`), a few private files are left out, and the full commit history stays private. The mirror is published as `homelab-gitops`; the private repository is `homelab-infra`, which is why paths in the docs read `~/homelab-infra/…`.

---

## Hosts

| Host | Device | Role | IP | Tailscale IP |
|---|---|---|---|---|
| **Mnemosyne** | Raspberry Pi 5 (8 GB, arm64) | Primary server, almost all stacks | `192.168.1.10` | `100.x.x.x` |
| **Boreas** | Raspberry Pi 3B (armhf) | DNS + ad blocking (home network) | `192.168.1.11` | `100.x.x.x` |
| **Zephyros** | Raspberry Pi 3B+ (arm64) | DNS + ad blocking, reverse proxy (remote network) | `192.168.1.11`* | `100.y.y.y` |
| **Hephaestus** | Raspberry Pi 3B+ (armhf) | Viessmann heating integration | `192.168.1.13` | `100.x.x.x` |
| **Daidalos** | Dell OptiPlex 7070 Micro (i5-9500T, 16 GB, x86_64) | Single-node k3s learning cluster, Flux | `192.168.1.x` | `100.x.x.x` |
| **Eos** | Raspberry Pi 4 (2 GB, arm64), Touch Display 2 (7") | Desk display | `192.168.1.x` | `100.x.x.x` |
| **AstraeusNX** | Desktop PC (Ryzen 9 9950X3D, RTX 5080, 64 GB) | Primary workstation, CachyOS (Windows 11 dual-boot for a few exceptions) | `192.168.1.x` | `100.x.x.x` |
| **Proteus** | Acer Switch Alpha 12 (N16P3) | Secondary workstation, mobile, CachyOS | `192.168.1.x` | `100.x.x.x` |
| **Pandora** | ClockworkPi uConsole (Raspberry Pi CM5, 8 GB, arm64) | Cyberdeck workstation, mobile, Debian 13 | `192.168.1.x` | `100.x.x.x` |

> \* Zephyros is on the remote network, which uses the same `192.168.1.0/24` range as the home network.

Mnemosyne and Daidalos sit in a self-printed 5U rack with its own switch. A 2U touch panel on its front (`rack-display` stack) shows the live state of the homelab and is mirrored at `https://rack.home`.

---

## Workflow

All changes are made on a workstation and pushed to Gitea. Nothing is edited on a server.

- **Mnemosyne:** the Actions job `validate` checks every push (compose config, update-class labels, alert rules, Prometheus/Alertmanager configs, Grafana JSON, `.env.example` drift, shellcheck, executable bits, suppressed error output). Only if it passes, the job `deploy` calls the host webhook. `deploy-handler.sh` fast-forwards to exactly the validated commit and applies a per-file plan from `deploy_plan.py`: `docker compose up -d` for changed compose files, `--force-recreate` for services whose bind-mounted config changed (a config reload for Prometheus), a rebuild for changed build contexts. It then verifies the touched containers. Changes it must not apply itself (Gitea and its runner, systemd units, unmounted files) are reported as manual follow-ups.
- **Boreas, Zephyros, Hephaestus, Daidalos, Eos:** a Gitea webhook plus a 15-minute cron pull (`shared/scripts/gitea-webhook-handler.sh`, `gitea-pull.sh`). Zephyros applies its Caddy and monitoring stacks, Eos restarts its desk client, Hephaestus restarts `vcontrold` when its unit changed; Boreas and Daidalos only pull.
- **Daidalos:** Flux reconciles `clusters/daidalos/`. A push there is a deploy.

```mermaid
flowchart LR
    A["AstraeusNX<br/>commit + push"] --> B["Gitea<br/>git.home"]
    B --> C["Actions job<br/>validate"]
    C -- "fail" --> N1["ntfy: failure"]
    C -- "pass" --> D["Actions job<br/>deploy"]
    D --> E["Webhook on Mnemosyne<br/>deploy-handler.sh"]
    E --> F["deploy_plan.py<br/>per-file plan"]
    F --> G["up -d / force-recreate / reload / build"]
    G --> H["verify containers"]
    H --> N2["ntfy: applied / manual / failed"]
    B --> P["Pi webhooks + cron<br/>git pull"]
    B --> K["Flux on Daidalos"]
```

See `.gitea/workflows/validate.yml`, `mnemosyne/scripts/deploy-handler.sh` and `mnemosyne/scripts/deploy_plan.py`. Manual operations (updates, restores, troubleshooting) are in [`RUNBOOK.md`](RUNBOOK.md); design decisions in [`ARCHITECTURE.md`](ARCHITECTURE.md).

---

## Services

### Mnemosyne

| Service | Access | Stack |
|---|---|---|
| Caddy | `:80`, `:443` | `caddy/` |
| Vaultwarden | `https://vault.home` | `vaultwarden/` |
| Nextcloud | `https://cloud.<domain>` | `nextcloud/` |
| Gitea | `https://git.home` | `gitea/` |
| Ghost (`inactive` profile) | `https://blog.<domain>` | `ghost/` |
| Ghostwrite (`inactive` profile) | `https://ghostwrite.home` | `ghostwrite/` |
| GhostProxy (`inactive` profile) | `https://ghostproxy.home` | `ghostproxy/` |
| Immich | `https://immich.home` | `immich/` |
| Calibre-Web | `https://calibre.home` | `calibre/` |
| KOSync | `https://kosync.home` | `calibre/` |
| Wakapi | `https://wakapi.home` | `wakapi/` |
| Aether | `https://weather.home` | `aether/` |
| JobIris | `https://jobiris.home` | `jobiris/` |
| Carousel | `https://carousel.home` | `carousel/` |
| Rack display mirror | `https://rack.home` | `rack-display/` + systemd |
| Galatea (in development) | `https://galatea.home` | `galatea/` |
| RomM | `https://romm.home` | `romm/` |
| Jellyfin | `https://jellyfin.home` | `jellyfin/` |
| Discord inactivity bot (in development, `inactive` profile) | — (Discord bot) | `discord-inactivity/` |
| Diun | — (image update notifications via ntfy) | `diun/` |
| Gitea Actions runner | — | `gitea-runner/` |
| Grafana | `https://grafana.home` | `monitoring/` |
| Prometheus | `https://prometheus.home` | `monitoring/` |
| Alertmanager | `https://alertmanager.home` | `monitoring/` |
| Alloy | `https://alloy.home` | `monitoring/` |
| Syncthing | `https://syncthing.home` | systemd |

Caddy on Mnemosyne also proxies the Pi-hole admin UIs (`pihole.home`, `pihole-boreas.home`, `pihole-zephyros.home`) and the remote FritzBox (`fritz-zephyros.home`).

### Other hosts

| Host | Runs |
|---|---|
| Boreas | Pi-hole v6 + Unbound (native install), Node and Pi-hole exporters |
| Zephyros | Pi-hole v6 + Unbound, Caddy (reverse proxy → Mnemosyne via Tailscale), Node, Pi-hole and Fritz exporters |
| Hephaestus | vcontrold (Viessmann KW2 over Optolink), status display on the framebuffer, Node Exporter with the Viessmann metrics. The write API is **disabled** after errors when writing values to the boiler |
| Daidalos | k3s (traefik + servicelb disabled) reconciled by Flux, Node and smartctl exporters |
| AstraeusNX | Ollama (`astraeus_nx/stacks/ollama/`), hardware health checks (`shared/workstations/scripts/health_checks/`, the disk check also on Proteus), Node Exporter; on the Windows boot the Windows Exporter (port `9182`) and a diagnostics script (`astraeus_win/scripts/win_diag/`) |
| Proteus | Node Exporter; zswap with a swapfile instead of zram and systemd-oomd (`proteus/`) |
| Pandora | Node Exporter, on its Tailscale IP only (`pandora/`) |

The workstation dotfiles (KDE, OpenRGB, CoolerControl) are version-controlled in this repository as well and symlinked into place by an install script. They are personal and not published to the public mirror; files for all workstations (shell and SSH config, the Room Climate panel widget, a larger journal, a Steam Controller setup for RetroArch) are in `shared/workstations/`.

Ports, DNS records, storage paths and symlinks per host: [`SERVICES.md`](SERVICES.md).

---

## Monitoring

Prometheus on Mnemosyne scrapes all hosts and services, Grafana runs at `https://grafana.home`. Alloy ships container logs and the systemd journal to Loki. Alertmanager notifies via ntfy; its Watchdog alert feeds a dead man's switch on Healthchecks.io, which also tracks the backup and restic units.

| Target | Exporter | Runs on |
|---|---|---|
| Host metrics (all servers + workstations) | Node Exporter | each host |
| Disk health | smartctl Exporter | Mnemosyne, Daidalos |
| Containers | cAdvisor | Mnemosyne |
| Container logs + journal | Alloy → Loki | Mnemosyne |
| Pi-hole v6 | Pi-hole Exporter | Boreas, Zephyros |
| HTTP uptime + TLS | Blackbox Exporter | Mnemosyne |
| FritzBox (home) | Fritz Exporter, Fritz Lua Exporter | Mnemosyne |
| FritzBox (remote) | Fritz Exporter, Fritz Lua Exporter | Zephyros |
| Netatmo weather | Netatmo Exporter | Mnemosyne |
| Tado heating | Tado Exporter | Mnemosyne |
| Shelly plugs | Shelly Exporter | Mnemosyne |
| Nextcloud | Nextcloud Exporter | Mnemosyne |
| Gitea | built-in `/metrics` | Mnemosyne |
| Wakapi coding stats | built-in `/api/metrics` | Mnemosyne |
| Prusa MK4S (Pygmalion) | Prusa Exporter | Mnemosyne |
| Galatea (printer control) | built-in `/metrics` | Mnemosyne |
| Windows PCs (AstraeusNX's Windows boot, a second PC) | Windows Exporter | each PC |
| Viessmann heating | textfile collector | Hephaestus |
| Fan level, Tailscale, image updates, backup runs, deploys, rack display heartbeat | textfile collector | Mnemosyne |
| System update runs | textfile collector | each server |
| Desk display client | textfile collector | Eos |

Grafana dashboard JSON exports are kept under `mnemosyne/stacks/monitoring/grafana/dashboards/` as a backup; the live Grafana instance is authoritative. Scrape jobs, textfile metrics, alert rules and routing: [`wiki/Monitoring.md`](wiki/Monitoring.md).

---

## Backup

`backup-services.sh` runs daily at 02:00 on Mnemosyne (systemd timer) and writes all Docker volumes and host-mounted data paths to a WD Red 4 TB HDD (USB) at `/mnt/backup`. On success it triggers `restic-offsite.service`, which pushes the backup to a Hetzner Storage Box as an encrypted, deduplicated restic repository; a 06:00 timer acts as fallback. `verify-backup` checks the local archives at 04:00, `restic-maintenance` prunes and checks the offsite repository weekly.

Run manually with `sudo /usr/local/bin/backup-services.sh`; `--no-offsite` skips the restic trigger. Restore procedures: [`RUNBOOK.md`](RUNBOOK.md).

---

## DNS & TLS

Internal DNS is handled by Pi-hole v6 + Unbound on Boreas. All `.home` domains resolve to `192.168.1.10`. Zephyros runs its own Pi-hole for the remote network. External access to `cloud.<domain>` and `blog.<domain>` via deSEC dynamic DNS.

All internal services are behind Caddy with its internal CA. Import `caddy-root.crt` on any client that needs to trust `.home` domains over HTTPS.

---

## Secrets

Each stack that requires credentials ships with a `.env.example` file. Copy it to `.env` on the target host and fill in the values before starting the stack. CI fails if a compose file uses a key that is missing from `.env.example`.

```bash
cp .env.example .env
nano .env
```

`.env` files are listed in `.gitignore` and are never committed.

---

## Repository layout

```
homelab-infra/
├── .gitea/workflows/               # CI: validate + deploy, wiki sync (private repo only)
├── .github/workflows/              # CI of the public mirror: validate, wiki sync
├── .claude/                        # Claude Code rules and skills
├── clusters/daidalos/              # Kubernetes manifests, reconciled by Flux
├── shared/
│   ├── scripts/                    # Multi-host scripts — hostname-dispatched, symlinked to /usr/local/bin/
│   ├── workstations/               # Dotfiles, panel widget, scripts and units for every workstation
│   ├── apticron/                   # apticron.conf for all Pis and Daidalos
│   ├── ssh/                        # sshd drop-in (password login off), claude-ro keys
│   ├── webhook/                    # Pull webhook template for the Pis and Daidalos
│   └── compose-profiles.yml        # Allowed Compose profiles per host (CI-enforced)
├── mnemosyne/
│   ├── stacks/                     # One Compose stack per service — index: mnemosyne/stacks/README.md
│   ├── scripts/                    # Deploy handler, backup/restore, restic, drift check, textfile exporters
│   ├── systemd/                    # Units grouped by topic (backup/, restic/), drop-ins next to their unit
│   ├── docker/                     # daemon.json
│   ├── polkit/                     # Rule for the rack panel's restart/shutdown
│   └── webhook/                    # Deploy webhook config template
├── boreas/                         # node-exporter, pihole6-exporter, backup script
├── zephyros/                       # Caddy, monitoring (node + Fritz exporters), Pi-hole config, scripts
├── hephaestus/                     # vcontrold, Viessmann exporter + API, status display, node-exporter
├── daidalos/                       # Host bootstrap (Debian 13 + k3s), node-exporter config
├── eos/                            # Desk display: client, units, boot splash
├── astraeus_nx/                    # CachyOS workstation: Ollama, hardware health checks
├── astraeus_win/                   # Windows: diagnostics script
├── docs/assets/                    # Logo files: banner, mark, ntfy icon, social preview
├── wiki/                           # Wiki pages, synced to the wiki on push
└── scripts/                        # Repo tooling: CI checks, public mirror export, secret audit, update runner
```

Most directories carry their own `README.md` with details.

---

## Working with AI agents

Changes are drafted with Claude Code under the rules in [`CLAUDE.md`](CLAUDE.md) and [`.claude/rules/`](.claude/rules/). The agent proposes and verifies; I decide, review every diff, commit and push. It never commits, deploys or sends commands to devices, and it has to back every result with real command output: no output is not proof of success. Host-specific context (IPs, internal paths) lives in a private `CLAUDE.local.md` that is not part of this mirror.

Skills cover the recurring tasks. None of them commits or pushes. *Started by* `me` means the agent never runs the skill on its own. `scripts/ci/check_configs.py` fails when a skill is missing from this table or a row no longer matches its skill.

| When | Skill | Started by | Result |
|---|---|---|---|
| Before a commit | [`repo-review`](.claude/skills/repo-review/) | me | Findings on the diff against these rules; read-only |
| After a push | [`deploy-check`](.claude/skills/deploy-check/) | me or agent | What the deploy did and which manual steps remain; read-only |
| Monthly update window | [`container-updates`](.claude/skills/container-updates/) | me or agent | Ordered plan for pending image updates, with versions and release notes; read-only |
| Adding, retiring or auditing a host | [`host-lifecycle`](.claude/skills/host-lifecycle/) | me or agent | Every place the host is registered |
| After a sync into this mirror | [`mirror-review`](.claude/skills/mirror-review/) | me | Leaks and sanitizer artefacts, commits that follow the private history; read-only |
| Milestone release | [`release`](.claude/skills/release/) | me or agent | Draft of the `CHANGELOG.md` section; I set the tags |
| Working the backlog | [`issue`](.claude/skills/issue/) | me | The backlog as issues on a project board in my private Gitea: a board review (due dates, drift, next candidates), a walk through the In progress and Next columns to resume or pick one, one issue, by number or found by text, worked with its real state checked first, closed only after a verified deploy, and review findings imported as issues |
| Periodic security review | [`security-review-live`](.claude/skills/security-review-live/) | me | Review of the running system rather than a diff: regression checks from earlier reviews plus what changed since the last one; the check list stays private |

---

## License

Unless listed below, everything in this repository is licensed under the [MIT License](LICENSE). The listed third-party files keep their upstream license:

| Path | Upstream | License |
|---|---|---|
| `hephaestus/vcontrold/vcontrold.xml`, `vito.xml` | Based on the KW samples of [vcontrold](https://github.com/openv/vcontrold) (`xml/kw/`) | GPL-3.0 |
| `mnemosyne/stacks/aether/static/leaflet/`, `mnemosyne/stacks/jobiris/static/leaflet/` | [Leaflet](https://github.com/Leaflet/Leaflet) | BSD-2-Clause |
| `mnemosyne/stacks/jobiris/static/chartjs/` | [Chart.js](https://github.com/chartjs/Chart.js) | MIT |
| `mnemosyne/stacks/ghostwrite/app/static/easymde.min.*` | [EasyMDE](https://github.com/Ionaru/easy-markdown-editor) | MIT |
| `mnemosyne/stacks/ghostwrite/app/static/all.min.css`, `webfonts/` | [Font Awesome Free](https://fontawesome.com/license/free) | CC-BY-4.0 (icons), OFL-1.1 (fonts), MIT (code) |
| `mnemosyne/stacks/carousel/app/static/fonts/Cabin.ttf` | [Cabin](https://github.com/impallari/Cabin) | OFL-1.1 |
| `clusters/daidalos/flux-system/gotk-components.yaml` | Generated by [Flux](https://github.com/fluxcd/flux2) | Apache-2.0 |
| `zephyros/monitoring/fritz-exporter-lua/metrics-lua.json`, `mnemosyne/stacks/monitoring/fritz-exporter-lua/metrics-lua.json` | Based on `metrics-lua.json` of [fritzbox_exporter](https://github.com/sberk42/fritzbox_exporter) | Apache-2.0 |

Five dashboards in `mnemosyne/stacks/monitoring/grafana/dashboards/` are adapted from grafana.com dashboards:

| Dashboard | Upstream | License |
|---|---|---|
| Node Exporter | [Node Exporter Full](https://grafana.com/grafana/dashboards/1860) by rfmoz ([source](https://github.com/rfmoz/grafana-dashboards)) | Apache-2.0 |
| Fritz!Box | [Fritz!Exporter](https://grafana.com/grafana/dashboards/13983) by pdreker, from the [fritz_exporter](https://github.com/pdreker/fritz_exporter) repository | Apache-2.0 |
| Fritz!Box system and DECT | [FRITZ!Box Status](https://grafana.com/grafana/dashboards/12579) by sberk42, from the [fritzbox_exporter](https://github.com/sberk42/fritzbox_exporter) repository | Apache-2.0 |
| Gitea | [Gitea](https://grafana.com/grafana/dashboards/13192) by hatamiarash7 | None stated |
| Pi-hole | [Pi-hole ver6 Stats](https://grafana.com/grafana/dashboards/21043) by bazmonkey | None stated |
