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
| `/mnt/media` | WD My Passport 1 TB (USB, NVMe inside) | ext4 | Jellyfin library; not backed up, not SMART-polled (see `systemd/smartctl-exporter.service`) |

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

Backup, restore and restic scripts, the deploy handler, the drift check and
the textfile exporters, each symlinked to `/usr/local/bin/`. Flags, behaviour
and schedules: [`scripts/README.md`](scripts/README.md).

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
| `jobiris/jobiris-monitor-{daily,weekly,abroad}.{service,timer}` | JobIris search runs: daily profiles 07:00, 11:00, 15:00, 19:00; weekly profiles Mondays 07:00; abroad (EURES) profiles Mondays 07:30 |
| `*.service.d/healthchecks.conf` | Healthchecks.io start and result pings of the four units above |
| `fan-metrics.{service,timer}` | `fan-metrics.sh`, every 30 s |
| `container-update-metrics.{service,timer}` | `container-update-metrics.sh`, 5 min after boot, then every 24 h |
| `dyndns-metrics.{service,timer}` | `dyndns-metrics.sh`, every 5 min; the script is a copy, see `scripts/README.md` |
| `drift-check.{service,timer}` | `drift_check.py`, daily 06:30, report only |
| `smartctl-exporter.service` | Native smartctl Exporter (disk health) |
| `rack-display-client.service` | Rack panel client, see `stacks/rack-display/` |
| `webhook.service.d/override.conf` | Deploy webhook: hooks template, secrets from a root-only `EnvironmentFile`, bound to `docker0` |
| `docker.service.d/override.conf` | Docker waits for `/mnt/codex` and settled USB devices; 180 s stop timeout for the database shutdowns |
| `50-persistent-storage.conf` | journald drop-in (`/etc/systemd/journald.conf.d/`): persistent journal, max. 2 GB |

Both services are `Type=oneshot` — systemd considers them done when the script
exits.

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

A second rule lets the same group restart `rack-display-client.service`,
and nothing else: the deploy handler (webhook, as the login user) restarts
the client after a deploy that changed its files. Not `daemon-reload`: the
unit is a symlink into the checkout, which the login user can write. Without
the rule the deploy fails with `event=restart_failed`.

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
