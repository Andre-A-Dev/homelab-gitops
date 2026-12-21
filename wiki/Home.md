![Asteria — homelab-gitops](docs/assets/asteria-banner.svg)

# homelab-infra wiki

Infrastructure-as-code for a privacy-first Raspberry Pi homelab. Self-hosted alternatives to cloud services across multiple hosts, managed via Docker Compose and automated with a Git-based deploy pipeline.

---

## Hosts

| Host | Device | Role |
|---|---|---|
| **Mnemosyne** | Raspberry Pi 5 (8 GB, arm64) | Primary server — almost all Docker stacks |
| **Boreas** | Raspberry Pi 3B | DNS + ad blocking (home network) |
| **Zephyros** | Raspberry Pi 3B+ | DNS + reverse proxy (remote network) |
| **Hephaestus** | Raspberry Pi 3B+ | Viessmann heating integration |
| **Daidalos** | Dell OptiPlex 7070 Micro | Single-node k3s learning cluster |
| **Eos** | Raspberry Pi 4 (2 GB), Touch Display 2 | Desk display |
| **AstraeusNX** | Desktop PC (Ryzen 9 9950X3D, RTX 5080) | Primary workstation, CachyOS (Windows 11 dual-boot for a few exceptions) |
| **Proteus** | Acer Switch Alpha 12 (N16P3) | Secondary workstation, mobile, CachyOS |
| **Pandora** | ClockworkPi uConsole (Raspberry Pi CM5, 8 GB) | Cyberdeck workstation, mobile, Debian 13 |

---

## Services at a glance

**Externally accessible**
- Nextcloud (`cloud.<domain>`) — file sync and sharing
- Ghost (`blog.<domain>`) — public blog (inactive)

**Internal (LAN + Tailscale)**
- Vaultwarden — password manager
- Immich — photo management
- Grafana / Prometheus / Alertmanager — monitoring
- Calibre-Web + KOSync — ebook library
- Gitea — self-hosted Git
- Ghostwrite / GhostProxy — writing tools (inactive)
- Wakapi — coding time tracker
- Aether — weather console (Netatmo/Tado/Shelly + forecast)
- JobIris — job board monitor
- Carousel — Markdown -> Instagram carousel slides
- Homepage — homelab dashboard
- Syncthing — Obsidian vault sync
- Viessmann Control API — heating integration (Hephaestus)

All internal services run behind Caddy with an internal CA. No plaintext secrets in tracked files.

---

## Wiki pages

| Page | Contents |
|---|---|
| [[Architecture]] | Design decisions and guiding principles |
| [[Services]] | Full service and port reference for all hosts |
| [[Runbook]] | Operational procedures and common commands |

---

## Repository layout

```
homelab-infra/
├── shared/             # Multi-host scripts (hostname-dispatched), workstation files, shared configs
├── scripts/            # Repo tooling: CI checks, public mirror export, secret audit, update runner
├── mnemosyne/          # Docker stacks, scripts, systemd units
├── boreas/             # Pi-hole exporter drop-in, backup script
├── zephyros/           # Caddy reverse proxy, monitoring stack, Pi-hole config, backup script
├── hephaestus/         # vcontrold, Viessmann exporter and API, status displays
├── daidalos/           # k3s node: bootstrap, node-exporter flags (manifests: clusters/)
├── eos/                # Desk display: client, units, boot splash
├── astraeus_nx/        # CachyOS workstation: host dotfiles, Ollama, scripts
├── astraeus_win/       # Windows diagnostics scripts
├── clusters/           # k3s/Flux GitOps learning environment (daidalos) — separate from the Compose stacks above
└── wiki/               # Documentation
```

---

## Key principles

**No complexity without concrete benefit.** Every added service or tool must justify its maintenance cost.

**Data sovereignty first.** Vaultwarden, Nextcloud, Gitea, and Immich exist specifically to eliminate cloud dependencies.

**No auto-updates.** Diun sends notifications; updates happen deliberately after changelog review. See [[Update-Strategy]].

**ARM on the Pis.** Images and dependencies for the Pis must run on Raspberry Pi hardware (arm64, and 32-bit armhf on Boreas and Hephaestus); x86-only tooling belongs on AstraeusNX.

---

## Deploy pipeline

Changes are committed on a workstation and pushed to Gitea. The Actions job `validate` checks every push; only then the job `deploy` calls the webhook on Mnemosyne, which fast-forwards to exactly the validated commit and applies a per-file plan (`up -d`, `--force-recreate`, rebuild). The other servers pull through their own webhook and a 15-minute cron, and Flux reconciles Daidalos. GitHub Actions runs the same validation checks on the public mirror.

```
commit → Gitea → validate → deploy → Mnemosyne webhook → per-file plan → verify
              ↘ Pi webhooks + cron (git pull)
              ↘ Flux on Daidalos
```

Details: [[Workflow]].

See [[Runbook]] for operational procedures and [[Architecture]] for design rationale.
