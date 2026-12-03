# Mnemosyne

Raspberry Pi 5 at **192.168.1.10** — the primary homelab server. Runs all
main Docker Compose stacks, receives Gitea webhooks for GitOps deployment, and
is the backup destination for the satellite nodes (Boreas, Zephyros).

## Storage layout

| Mount | Device | Filesystem | Contents |
|---|---|---|---|
| `/` | NVMe SSD (HAT) | ext4 | OS, Docker and containerd data (`/var/lib/docker`, `/var/lib/containerd`) |
| `/mnt/codex` | USB SSD 500 GB ("Game Drive") | ext4 | Gitea, Nextcloud, Calibre, Syncthing, Aegis, KOSync data |
| `/mnt/backup` | WD Red 4 TB HDD (USB) | ext4 | 14-day rolling service backups |
| `/mnt/vault` | Same partition as `/mnt/codex` (second fstab entry, same UUID) | ext4 | Vaultwarden data, Caddy TLS certificates |
| `/mnt/backup-ssd-old` | WD My Passport 1 TB SSD (USB) | exFAT | Former backup target, still mounted (`nofail`); no script in this repo uses it |

Skipped services leave `.SKIPPED` marker files instead of archives (see below).
The markers date from the former exFAT backup SSD, which had no hardlinks or
symlinks.

## Deployment

Stacks are deployed by the CI-gated deploy handler
(`scripts/deploy-handler.sh`): the `deploy` job calls the webhook after
validation, and the handler applies a per-file plan for exactly the validated
commit (`wiki/Workflow.md`). Never manually. The `~/stacks/` directory is a
symlink to `~/homelab-infra/mnemosyne/stacks/` so compose files are always the
checked-out repo working tree.

## `scripts/`

Scripts are symlinked to `/usr/local/bin/` on the host. All write Prometheus
textfile metrics to `/var/lib/node_exporter/textfile_collector/` where
node-exporter picks them up on the next scrape.

### Backup trilogy

These three scripts form a single workflow and share the same flag style.

**`backup-services.sh`** — nightly backup to `/mnt/backup/<YYYY-MM-DD>/`

| Flag | Effect |
|---|---|
| `--force` | Ignore change detection — back up all services unconditionally |
| `--dry-run` | Show what would run, write nothing |
| `--only=<service>` | Back up a single service (vaultwarden, caddy, calibre, calibre-web, kosync, syncthing, aegis, gitea, ghost, nextcloud, immich, grafana, jobiris, gitea-runner, exporters, pi-configs, stacks) |
| `--overwrite` | Replace today's backup if it already exists |
| `--retention=<days>` | Override the default 14-day retention |
| `--no-cleanup` | Skip the retention pruning step |

Change detection uses `find -newer <timestamp>` on the source directory.
Unchanged services write a `.SKIPPED` marker containing the date of the last
real archive. Nextcloud enters maintenance mode for the duration of its backup.
Writes `backup.prom` on every run (including failures), so `BackupStale` fires
if no successful backup is seen within 30 hours.

**`verify-backup.sh`** — verifies the most recent backup (or `--date=YYYY-MM-DD`)

Checks: archive readability (`tar -tzf`), Vaultwarden SQLite `PRAGMA integrity_check`,
Nextcloud MariaDB dump header, disk space on `/mnt/backup` and `/mnt/codex`.
Follows `.SKIPPED` markers to the referenced older archive. `--quick` skips
`tar -tzf` and only checks file existence, for a fast check by hand;
`verify-backup.timer` runs the full check at 04:00. Writes
`backup_verify.prom`.

**`restore-services.sh`** — interactive TUI restore

Presents an interactive snapshot selector and service toggle menu. Stops
containers, restores archives, restarts — no data is touched before explicit
`yes` confirmation. Nextcloud: DB container stays up for the SQL import while
the app container is down. Stack configs archive restores to the `~/stacks/`
symlink target (homelab-infra working tree).

### Monitoring helpers

**`fan-metrics.sh`** — reads Pi 5 fan level (0–4, `pwm-fan` driver — no RPM
tachometer on Pi 5) and CPU temperature from sysfs, writes `fan.prom`. Run by
the `fan-metrics.timer` every 30 s.

**`container-update-metrics.sh`** — iterates all running containers, uses
`skopeo inspect --raw` to fetch the registry manifest digest without downloading
layers, compares against the locally pulled digest. Writes `container_updates.prom`.
Run by the `container-update-metrics.timer` daily (5 min after boot, then 24 h).
Requires `skopeo` (`sudo apt install skopeo`).

**`tailscale-metrics.sh`** — dumps `tailscale debug metrics` atomically to
`tailscale.prom`. Run from cron.

### Operations

**`export-grafana-dashboards.sh`** — exports all Grafana dashboards as JSON to
`stacks/monitoring/grafana/dashboards/`. Reads `GF_SECURITY_ADMIN_PASSWORD`
from `stacks/monitoring/.env`. Run manually before committing dashboard changes.

**`pump-alerts-deploy.sh`** — pulls the `pump_alerts` Gitea repo, validates the
alert rules with `promtool check rules` inside the running Prometheus container,
writes them to `/mnt/codex/prometheus-rules/` and reloads Prometheus only if
validation passes. Triggered by a Gitea webhook.

## `systemd/`

No handler deploys units: copy each changed file to `/etc/systemd/system/`
(drop-in directories included), then `sudo systemctl daemon-reload` and
restart or `enable --now` the unit.

| File | Purpose |
|---|---|
| `backup/backup-services.{service,timer}` | Nightly local backup, 02:00 |
| `backup/verify-backup.{service,timer}` | Full backup verification, 04:00 |
| `restic/restic-offsite.{service,timer}` | Offsite backup; the timer is the 06:00 fallback |
| `restic/restic-maintenance.{service,timer}` | Weekly prune and check, Sundays 05:00 |
| `*.service.d/healthchecks.conf` | Healthchecks.io start and result pings of the four units above |
| `fan-metrics.{service,timer}` | `fan-metrics.sh`, every 30 s |
| `container-update-metrics.{service,timer}` | `container-update-metrics.sh`, 5 min after boot, then every 24 h |
| `drift-check.{service,timer}` | `drift_check.py`, daily 06:30, report only |
| `smartctl-exporter.service` | Native smartctl exporter (disk health) |
| `rack-display-client.service` | Rack panel client, see `stacks/rack-display/` |
| `webhook.service.d/override.conf` | Deploy webhook: hooks template, secrets from a root-only `EnvironmentFile`, bound to `docker0` |
| `50-persistent-storage.conf` | journald drop-in (`/etc/systemd/journald.conf.d/`): persistent journal, max. 2 GB |

Both services are `Type=oneshot` — systemd considers them done when the script exits.

## `docker/`

`daemon.json` → `/etc/docker/daemon.json`. JSON allows no comments, so the
reasoning lives here.

- No `data-root`: images, volumes and container logs stay in the default
  `/var/lib/docker` on the NVMe boot SSD (see `ARCHITECTURE.md`).
- `log-opts` — rotate each container's json log at 10 MB, keep 3 files
  (max. 30 MB per container). Without it the logs grew unbounded. Rotation
  also bounds the damage of a hard power loss: ext4
  can persist a log file's new size before its data, leaving NUL bytes that
  stop `docker logs` and Alloy at that line. Rotated files are still read by
  `docker logs` and by Alloy, which goes through the Docker API.

Deploy with:
```bash
sudo cp mnemosyne/docker/daemon.json /etc/docker/daemon.json
sudo dockerd --validate --config-file /etc/docker/daemon.json
sudo systemctl restart docker
```

Restarting the daemon restarts every container. Log options only apply to
containers created afterwards, so recreate the running ones:
`docker compose up -d --force-recreate` per stack.

## `polkit/`

`50-rack-power.rules` → `/etc/polkit-1/rules.d/`. The rack panel's system
page restarts or shuts down Mnemosyne with `systemctl reboot` / `poweroff`.
The client is a system unit without a login session, so logind asks polkit;
the rule allows exactly those actions for the group `rack-power`. The login
user is already in `sudo` and `docker`, so the group grants nothing new;
`claude-ro` stays out of it. Without the rule the panel shows logind's
"Interactive authentication required" instead of acting.

Deploy with:
```bash
sudo cp mnemosyne/polkit/50-rack-power.rules /etc/polkit-1/rules.d/
sudo groupadd --system rack-power
sudo usermod -aG rack-power "$USER"
```

polkit watches `rules.d` and should apply the rule and the new group without
a restart; if the panel still reports "Interactive authentication required",
`sudo systemctl restart polkit`. A lock held through `systemd-inhibit` still
blocks the reboot: the rule does not grant `*-ignore-inhibit`.
