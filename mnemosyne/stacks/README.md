# mnemosyne/stacks

All Docker Compose stacks running on Mnemosyne. This directory is the target of
the `~/stacks/` symlink on the host, so compose files are always the live
checked-out working tree.

Stacks are deployed by the CI-gated deploy handler, which applies a per-file
plan for exactly the validated commit (`wiki/Workflow.md`). Never run
`docker compose up/down/restart` manually unless explicitly needed for a
one-off operation.

---

## Stack index

| Stack | Purpose | Caddy hostname | Data path |
|---|---|---|---|
| [caddy](caddy/) | Reverse proxy, internal CA, TLS termination | — (is the proxy) | `/mnt/vault/caddy` |
| [vaultwarden](vaultwarden/) | Bitwarden-compatible password manager | `vault.home` | `/mnt/vault/vaultwarden` |
| [nextcloud](nextcloud/) | File sync + CalDAV/CardDAV | `cloud.<domain>` (public) | `/mnt/codex/nextcloud/{data,db}` |
| [gitea](gitea/) | Self-hosted Git | `git.home` | `/mnt/codex/gitea/data` |
| [gitea-runner](gitea-runner/) | Gitea Actions CI runner | — | — |
| [immich](immich/) | Photo library | `immich.home` | `/mnt/codex/immich/{upload,db}` (`UPLOAD_LOCATION`, `DB_DATA_LOCATION`) |
| [monitoring](monitoring/) | Prometheus + Grafana + Alertmanager + Loki + Alloy + exporters | `grafana.home` `prometheus.home` `alertmanager.home` `alloy.home` | `/mnt/codex/{prometheus,grafana,alertmanager}` |
| [calibre](calibre/) | Calibre-Web ebook library + KOSync read-progress sync | `calibre.home` `kosync.home` | `/mnt/codex/calibre-library` |
| [homepage](homepage/) | Homelab dashboard (inactive profile) | `homepage.home` (disabled) | — |
| [ghost](ghost/) | Blog (inactive profile; `ghost-db` keeps running for the backup dump) | `blog.<domain>` (public, disabled) | — |
| [ghostproxy](ghostproxy/) | Ghost API proxy (inactive profile) | `ghostproxy.home` (disabled) | — |
| [ghostwrite](ghostwrite/) | Ghost writing interface (inactive profile) | `ghostwrite.home` (disabled) | — |
| [wakapi](wakapi/) | Coding time tracker | `wakapi.home` | `/mnt/codex/wakapi` |
| [aether](aether/) | Weather console | `weather.home` | — |
| [jobiris](jobiris/) | Job board monitor | `jobiris.home` | `/mnt/vault/jobiris` |
| [carousel](carousel/) | Instagram carousel generator (Markdown → PNG slides) | `carousel.home` | `/mnt/codex/carousel/jobs` |
| [rack-display](rack-display/) | Rack front panel: collector container; client and mirror run under systemd | `rack.home` | `/mnt/codex/rack-display` (alert log of the feed) |
| [diun](diun/) | Container image update notifier | — | — |
| [solar](solar/) | FusionSolar exporter (inactive profile) | — | — |
| [galatea](galatea/) | Control platform for Pygmalion (Prusa MK4S) — in development | `galatea.home` | `./data` |
| [romm](romm/) | ROM library with save sync (Game Boy dumps from the GB Operator) | `romm.home` | `/mnt/codex/romm/{data,db}` |
| [jellyfin](jellyfin/) | Media server for the ripped DVDs, direct play only | `jellyfin.home` | `/mnt/codex/jellyfin/{config,cache}`, `/mnt/media/library` |
| [discord-inactivity](discord-inactivity/) | Discord inactivity notifier — in development | — | `/mnt/codex/discord-inactivity` (inactive) |

---

## Non-obvious stack notes

**caddy** — joins the external `caddy_proxy` network like every other proxied
stack; it does not create it. The network must exist before any of these
stacks starts (see [`caddy_proxy` network](#caddy_proxy-network)). See
[caddy/README.md](caddy/README.md).

**nextcloud** — four containers: `nextcloud` (Apache), `nextcloud-db`
(MariaDB), `redis`, and `notify_push` (high-performance file change push).
`notify_push` requires the `notify_push` app to be installed inside Nextcloud.
Startup order is enforced via `condition: service_healthy` — do not remove the
healthchecks. Background jobs run from `<user>`'s crontab on the host every
5 minutes: `docker exec -u www-data nextcloud php /var/www/html/cron.php`.

**gitea** — uses SQLite (not a separate DB container). SSH git is exposed on
port `2222` (not 22). HTTP port `3000` is bound to `127.0.0.1` only — the
webhook handler on the host reaches it via localhost, external access goes
through Caddy. Webhook allowed hosts: Boreas, Hephaestus, Zephyros, Daidalos
and Eos by IP, plus the Docker host for the deploy webhook.

**immich** — requires Immich's own Postgres image `ghcr.io/immich-app/postgres`
(VectorChord extension, not plain Postgres) for vector
similarity search used by face recognition and CLIP. The DB service name must
be `database` — Immich constructs `DATABASE_URL` expecting that hostname.
ML model cache is a named volume (`immich-model-cache`, ~1 GB) so models
survive container recreates. Version is pinned in `docker-compose.yml`
— Immich breaks on minor version mismatches between server and ML containers,
so both image tags must always match.

**solar** — currently inactive (FusionSolar integration not in use).

**diun** — keeps only its image database in the named volume `diun-data`;
polls the Docker socket and sends
notifications when image digests change. Complements
`mnemosyne/scripts/container-update-metrics.sh` (which writes Prometheus
metrics) by sending push notifications.

---

## `caddy_proxy` network

The shared external network that connects Caddy to all proxied services.
Create it once before first startup:

```bash
docker network create caddy_proxy
```

Caddy must be running for any `.home` service to be reachable.
