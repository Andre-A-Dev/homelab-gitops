# mnemosyne/scripts

Host scripts for Mnemosyne (Raspberry Pi 5). All are symlinked to
`/usr/local/bin/` and run as root unless noted; `dyndns-metrics.sh` is a
copy (see there).

Textfile-collector scripts write to
`/var/lib/node_exporter/textfile_collector/` where Node Exporter picks them up
on the next scrape.

## Installation

```bash
sudo ln -sf ~/homelab-infra/mnemosyne/scripts/backup-services.sh          /usr/local/bin/
sudo ln -sf ~/homelab-infra/mnemosyne/scripts/restore-services.sh         /usr/local/bin/
sudo ln -sf ~/homelab-infra/mnemosyne/scripts/verify-backup.sh            /usr/local/bin/
sudo ln -sf ~/homelab-infra/mnemosyne/scripts/restic-offsite.sh           /usr/local/bin/
sudo ln -sf ~/homelab-infra/mnemosyne/scripts/restic-maintenance.sh       /usr/local/bin/
sudo ln -sf ~/homelab-infra/mnemosyne/scripts/restic-unit-metrics.sh      /usr/local/bin/
sudo ln -sf ~/homelab-infra/mnemosyne/scripts/restart-stacks.sh           /usr/local/bin/
sudo ln -sf ~/homelab-infra/mnemosyne/scripts/fan-metrics.sh              /usr/local/bin/
sudo ln -sf ~/homelab-infra/mnemosyne/scripts/container-update-metrics.sh /usr/local/bin/
sudo ln -sf ~/homelab-infra/mnemosyne/scripts/tailscale-metrics.sh        /usr/local/bin/
sudo ln -sf ~/homelab-infra/mnemosyne/scripts/export-grafana-dashboards.sh /usr/local/bin/
sudo ln -sf ~/homelab-infra/mnemosyne/scripts/pump-alerts-deploy.sh       /usr/local/bin/
```

---

## Backup trio

These three scripts share the same flag conventions and form a single workflow.

### `backup-services.sh`

Nightly backup of all services to `/mnt/backup/<YYYY-MM-DD>/` (WD Red 4 TB
HDD via USB, ext4). Run by `backup-services.timer` at 02:00.

```
--force              Ignore change detection — back up all services
--dry-run            Show what would run without writing anything
--only=<service>     Back up a single service; writes no metrics, backup.prom
                     keeps describing the last full run
--overwrite          Write into today's backup if it already exists; with
                     --only, only that service's archives are replaced
--no-cleanup         Skip retention pruning
--no-offsite         Skip triggering the restic offsite service after backup
--retention=<days>   Override default 14-day retention
```

Services (`VALID_SERVICES` in the script): `vaultwarden`, `caddy`, `calibre`,
`calibre-web`, `kosync`, `syncthing`, `aegis`, `gitea`, `ghost`, `romm`,
`jellyfin`, `nextcloud`, `immich`, `grafana`, `jobiris`, `gitea-runner`,
`exporters`, `pi-configs`, `stacks`

Change detection uses `find -newer <timestamp>`. Unchanged services are skipped
and leave a `.SKIPPED` marker pointing to the last real archive — introduced
on the former exFAT backup SSD, which had no hardlinks or symlinks. Nextcloud
enters
maintenance mode for the duration of its backup and is archived with
`tar --sort=name` so the resulting tarball deduplicates cleanly across restic
snapshots. Writes `backup.prom` on every run (including failures), so
`BackupStale` fires if no successful backup is seen in 30 hours.

On a clean run (no errors), the script triggers `restic-offsite.service` via
`systemctl start --no-block` to ship the fresh tarballs offsite. Offsite is a
**separate, decoupled service** — it is not an inline step, has its own lock and
metrics (`restic_offsite.prom`), and its success or failure never affects this
script's exit code. `--no-offsite` skips the trigger; a broken local backup is
never shipped offsite.

### `verify-backup.sh`

Verifies the most recent backup (or `--date=YYYY-MM-DD` for a specific one).

```
--date=<YYYY-MM-DD>  Verify a specific snapshot instead of the latest
--only=<service>     Verify a single service; writes no metrics,
                     backup_verify.prom keeps describing the last full run
--quick              File existence + size only — skip tar -tzf integrity check
--quiet              Print failures and warnings only
```

Checks: archive readability, Vaultwarden SQLite `PRAGMA integrity_check`,
Nextcloud MariaDB dump header, disk usage on `/mnt/backup` and `/mnt/codex`.
Follows `.SKIPPED` markers to older snapshots. `verify-backup.timer` runs the
full check at 04:00; `--quick` is for a fast check by hand. Writes
`backup_verify.prom`.

### `restore-services.sh`

Interactive TUI restore. Presents a snapshot selector and per-service toggle
menu. No data is modified until the user types `yes` at the confirmation prompt.

Notable behaviour:
-  Nextcloud: DB container stays up for the SQL import; only the app container
  is stopped
-  Calibre: `calibre-web` is stopped during library restore to avoid
  read/write conflicts
-  Stack configs: archive restores via the `~/stacks/` symlink, which
  overwrites the homelab-infra working tree

---

## Offsite backup (restic)

Offsite is handled by restic against a Hetzner Storage Box (SFTP), fully
decoupled from `backup-services.sh`. restic backs up the local tarball tree in
`/mnt/backup` — the tarballs are already application-consistent, and restic's
deduplication collapses the near-identical `nextcloud-data.tar` across days to
near-zero upload. Configuration lives in `/etc/restic/restic-offsite.env`
(mode 600); the repository password is in `/root/.config/restic/password` and
must exist as a backed-up copy in Vaultwarden **and** offline before first use —
lose it and the offsite repo is unrecoverable.

Both scripts read the shared env file and use an explicit `sftp.command` with a
spelled-out key path and host, because root, as the systemd units run them,
does not read the user's `~/.ssh/config` (the same trap that once broke the
rclone offsite step).

### `restic-offsite.sh`

Daily offsite backup: `restic backup` + `restic forget` (retention, no prune).
Runs as the `restic-offsite.service` oneshot, triggered by `backup-services.sh`
on success, with `restic-offsite.timer` as a 06:00 fallback. Writes
`restic_offsite.prom` (last-success timestamp, exit code, duration, bytes
actually uploaded post-dedup, snapshot count). Prune is deliberately excluded —
it is heavy on the Pi and belongs in the weekly maintenance run, not the nightly
path.

### `restic-maintenance.sh`

Weekly heavy maintenance: `restic prune` (reclaim space) + `restic check
--read-data-subset=2%` (structure plus a rotating fiftieth of the pack files
pulled back from the Storage Box to catch silent bitrot; a larger share is
too much for the uplink). Runs as `restic-maintenance.service`, driven by
`restic-maintenance.timer` on Sundays at 05:00. Both restic scripts flock
`/var/run/restic-repo.lock`: the offsite run skips (exit 75) when the lock is
held, maintenance waits up to 2 h for it. Writes `restic_maintenance.prom`.

### Restore

restic makes restore-testing non-destructive: `restic mount` exposes the repo
read-only as a filesystem, so archive integrity can be verified
(`tar -tf .../nextcloud-data.tar`) without writing to any production path.
`restic dump <snapshot> <file>` streams a single file straight out of the repo —
e.g. piping a DB dump directly into `mariadb` with no local staging. Operating
and restore commands are in `RUNBOOK.md`, the design in
`wiki/Backup-Strategy.md`.

---

## Textfile-collector metrics

### `fan-metrics.sh`

Reads Pi 5 fan level (0–4, `pwm-fan` driver — no RPM tachometer) and CPU
temperature from sysfs. Writes `fan.prom`. Run by `../systemd/fan-metrics.timer`
every 30 s.

### `container-update-metrics.sh`

Uses `skopeo inspect --raw` to fetch the registry manifest digest for each
running container without downloading image layers, and compares it against the
locally pulled digest. Writes `container_updates.prom`. Run by
`../systemd/container-update-metrics.timer` daily.

Requires `skopeo`:
```bash
sudo apt install skopeo
```

Status codes in metrics: `0` = up to date, `1` = update available,
`2` = local build (no registry), `3` = error.

### `tailscale-metrics.sh`

One-liner: dumps `tailscale debug metrics` atomically to `tailscale.prom`. Run
from cron.

### `dyndns-metrics.sh`

Asks deSEC's authoritative servers (`ns1.desec.io`, fallback
`ns2.desec.org`) for the A and AAAA records of the DynDNS name and writes
`dyndns.prom`. Not via Pi-hole, which answers with the LAN address. The
alert group `dyndns` compares the A record with the FritzBox WAN address
from fritz-exporter: a failing FritzBox update only matters at the next IP
change and otherwise shows only in the FritzBox's event log. On failure
the script keeps the previous file and exits 1. Needs `dig`.

```bash
dyndns-metrics.sh --print    # print the metrics, write nothing
```

```
dyndns_record_info{name,type="A|AAAA",ip_address}   1 per record
dyndns_records{name,type="A|AAAA"}                  number of records
dyndns_last_success_timestamp_seconds{name}
```

Run by `../systemd/dyndns-metrics.timer` every 5 minutes, as root, so the
script is a **copy** in `/usr/local/bin/`, not a link: root must not run a
file the login user can change. A changed script needs the copy again:

```bash
cd ~/homelab-infra
sudo install -m 755 mnemosyne/scripts/dyndns-metrics.sh /usr/local/bin/
sudo install -m 644 mnemosyne/systemd/dyndns-metrics.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now dyndns-metrics.timer
```

### `deploy-handler.sh` (`deploy.prom`)

Besides its job (see `wiki/Workflow.md`), the deploy handler writes the last
deploy to `deploy.prom` for the desk display's notification feed:
`deploy_last_info{sha,result,applied,manual,failed}`, value the finish time
in Unix seconds, stacks comma-separated as in its `result=` log line. One
series per deploy; a noop writes nothing. A failed write logs
`event=metric_write_failed` and never fails the deploy.

---

## Operations

### `export-grafana-dashboards.sh`

Exports all Grafana dashboards as JSON in dashboard schema v2 to
`~/grafana-export/`, outside the deploy checkout. Reads
`GF_SECURITY_ADMIN_PASSWORD` from the monitoring stack's `.env` (parsed, not
sourced, so a `$$` stays a `$`). Exits 1 on an HTTP error or a dashboard
Grafana cannot convert to v2. Run manually before committing dashboard
changes; the files reach the repo through a workstation (RUNBOOK "Export
Grafana dashboards").

### `pump-alerts-deploy.sh`

Clones the `pump_alerts` Gitea repo (fresh shallow clone into a temp dir per
run), validates the alert rules with `promtool check rules` inside the
running Prometheus container, then deploys and hot-reloads Prometheus only if
validation passes. Triggered by a Gitea webhook — not run manually. Output
goes to `journalctl -u webhook`. The webhook answers Gitea before the script
runs, so a failed step (clone, copy, validation, reload) also posts to the
pump warning ntfy topic (`NTFY_PUMP_WARNING`): it is the household's only
sign that a push to `pump_alerts` did not take effect.

Reads `PUMP_GITEA_TOKEN` (Gitea access token, scope `read:repository`) from
`~/stacks/monitoring/.env`. The key is not in that stack's `.env.example`:
Compose does not use it, and the drift check rejects unused keys. The token
is sent as an HTTP header through the environment, never in the clone URL.

---

## Schedules

systemd timers in `../systemd/` run the scheduled jobs; check them with
`systemctl list-timers`.

| Timer | When | Runs |
|---|---|---|
| `backup/backup-services.timer` | daily 02:00 | `backup-services.sh`; a clean run starts `restic-offsite.service` |
| `backup/verify-backup.timer` | daily 04:00 | `verify-backup.sh`, full check (no `--quick`) |
| `restic/restic-maintenance.timer` | Sundays 05:00 | `restic-maintenance.sh` |
| `restic/restic-offsite.timer` | daily 06:00 | `restic-offsite.sh`, fallback for a missed trigger |
| `drift-check.timer` | daily 06:30 | `drift_check.py` |
| `fan-metrics.timer` | every 30 s | `fan-metrics.sh` |
| `container-update-metrics.timer` | 5 min after boot, then every 24 h | `container-update-metrics.sh` |
| `dyndns-metrics.timer` | 2 min after boot, then every 5 min | `dyndns-metrics.sh` |

Only `tailscale-metrics.sh` still runs from root's cron, twice a minute: one
entry as is, one behind `sleep 30 &&` (`journalctl -t CRON` shows both).
