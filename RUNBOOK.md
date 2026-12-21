# Runbook

Common operational procedures: the commands first, with the context needed to run them safely.

---

## Update containers

Monthly window, order, tag classes and verification: [wiki/Update-Strategy.md](wiki/Update-Strategy.md#update-window-monthly-manual).

```bash
sudo verify-backup.sh
check-container-updates                                     # pull/up commands per container
docker ps --format '{{.Names}}\t{{.Image}}\t{{.Status}}'    # a bare image ID instead of the tag = old image still running
docker image prune                                          # only after verification
```

Nextcloud: update the whole stack at once (`docker compose pull && docker compose up -d`), not per service.

---

## Reload Caddy config

Use after editing the Caddyfile. Editors, `git` and `sed -i` all replace the file (new file + rename), so the running container keeps pointing at the old inode — `caddy reload` silently reads the stale config. A `restart` would see the new file but not `.env` or compose changes. Recreate the container instead (`up -d --force-recreate`), as the deploy handler does. Test: wiki Caddy, "Why a recreate".

```bash
cd ~/stacks/caddy && docker compose up -d --force-recreate caddy
docker logs caddy --tail 20
```

---

## Add a new internal service to Caddy

1. Add a block to `~/stacks/caddy/Caddyfile`:

```
service.home {
  tls internal
  import lan_only
  reverse_proxy <container-name>:<internal-port>
}
```

2. Add the service to the `caddy_proxy` network in its `docker-compose.yml`:

```yaml
networks:
  caddy_proxy:
    external: true
```

3. Add a DNS record in Pi-hole: **Settings → Local DNS Records** → `service.home` → `192.168.1.10`

4. Recreate Caddy:

```bash
cd ~/stacks/caddy && docker compose up -d --force-recreate caddy
```

---

## Run backup manually

```bash
sudo /usr/local/bin/backup-services.sh
tail -50 /var/log/backup-services.log
```

Back up a single service (e.g. after a config change mid-week). After 02:00 today's backup directory exists, so the run needs `--overwrite`; with `--only` it replaces only that service's archives. A `--only` run writes no metrics: `backup.prom` keeps describing the last full run. Between 00:00 and 02:00 it is the other way round: a `--only` run creates today's directory, and the nightly run aborts on it (`already exists`, alert `BackupUnitFailed`). Then run the full backup by hand with `--overwrite`. The alert stays until the next nightly run succeeds: only the systemd unit writes `backup_services_unit_success`, a manual run does not.

```bash
sudo /usr/local/bin/backup-services.sh --only=vaultwarden --overwrite --no-offsite
```

Force all services regardless of change detection:

```bash
sudo /usr/local/bin/backup-services.sh --force --overwrite
```

Skip the restic offsite trigger for this run only (e.g. bandwidth needed elsewhere):

```bash
sudo /usr/local/bin/backup-services.sh --no-offsite
```

---

## Check offsite backup (restic, Hetzner Storage Box)

Last runs and their result (backup trigger around 02:20, fallback timer 06:00):

```bash
systemctl list-timers restic-offsite.timer restic-maintenance.timer --no-pager
journalctl -u restic-offsite --since -2d --no-pager | grep -E "backup OK|ERROR|SKIP|finished"
journalctl -u restic-maintenance --since -8d --no-pager | grep -E "OK|ERROR|finished"
```

Metrics (script view and systemd view; `exit_code` 0 and a fresh timestamp = fine):

```bash
grep -v "^#" /var/lib/node_exporter/textfile_collector/restic_offsite.prom
grep -v "^#" /var/lib/node_exporter/textfile_collector/restic_offsite_unit.prom
grep -v "^#" /var/lib/node_exporter/textfile_collector/restic_maintenance.prom
```

Exit codes of `restic-offsite.sh`: 0 ok · 1 config/preflight error · 2 backup failed · 3 backup ok, `forget` failed (retention stalled) · 75 skipped, repo lock held by another restic run (counts as success).

Run the offsite backup now, through the same unit as the nightly trigger:

```bash
sudo systemctl start --no-block restic-offsite.service
journalctl -u restic-offsite -f
```

Run restic commands by hand — always as root with the same environment the units use. `R` is a shell function for this session:

```bash
sudo -i
R() { ( set -a; . /etc/restic/restic-offsite.env; set +a
        restic -o "sftp.command=$RESTIC_SFTP_COMMAND" "$@" ); }

R snapshots                  # list snapshots
R ls latest /mnt/backup      # top level of the newest snapshot
R stats latest               # size of the newest snapshot
```

Maintenance commands (`forget`, `prune`, `unlock`, `check`) must hold the shared lock, or they can collide with a running backup:

```bash
flock -n /var/run/restic-repo.lock bash -c 'set -a; . /etc/restic/restic-offsite.env; set +a
  restic -o "sftp.command=$RESTIC_SFTP_COMMAND" check' || echo "lock held or check failed"
```

Repository locked (`repository is already locked by PID …`): the next `restic-offsite.sh` run clears stale locks itself (`restic unlock`, not `--remove-all`). Only intervene if a lock is still reported after that run.

---

## Verify backup

Full integrity check (opens every archive, runs SQLite and MariaDB checks):

```bash
sudo /usr/local/bin/verify-backup.sh
```

Quick check — existence and size only, skips `tar -tzf` (faster; the nightly `verify-backup.timer` runs the full check):

```bash
sudo /usr/local/bin/verify-backup.sh --quick
```

Verify a specific date instead of the latest:

```bash
sudo /usr/local/bin/verify-backup.sh --date=2026-06-01
```

Check backup health via Prometheus metrics (non-zero = problem):

```bash
cat /var/lib/node_exporter/textfile_collector/backup.prom | grep -v "^#"
cat /var/lib/node_exporter/textfile_collector/backup_verify.prom | grep -v "^#"
```

---

## Restore from backup

> Requires the backup HDD (WD Red 4 TB) to be mounted at `/mnt/backup`. Check with `mountpoint -q /mnt/backup && echo mounted || echo NOT MOUNTED`. Backup HDD lost as well? Pull the data from offsite first: [Restore from offsite (restic)](#restore-from-offsite-restic).

Interactive restore — presents a snapshot selector and per-service toggle menu. No data is touched until you type `yes`:

```bash
sudo /usr/local/bin/restore-services.sh
```

Every archive stores the absolute source path without the leading `/`; the script extracts with `-C /` straight into the live bind mounts. A different source directory (e.g. data restored from restic into a scratch path) works via `sudo BACKUP_DIR=/path /usr/local/bin/restore-services.sh` — only the default `/mnt/backup` has to be a mountpoint.

Notable per-service behaviour:

- **Vaultwarden** — the consistent `sqlite3 .backup` copy replaces the database; live `-wal`/`-shm` files are removed first.
- **Nextcloud** — DB container stays up for the SQL import; only the app container is stopped. Maintenance mode is toggled around the restore.
- **Ghost** — app stopped, `ghost-db.sql` imported into the running `ghost-db`.
- **Immich** — **uploads only.** The database needs the manual procedure below.
- **Syncthing** — stops and starts the host service `syncthing@<user>`. Other devices may still hold newer files and sync them back afterwards.
- **Exporter tokens** — restarts only the exporters that were running (Midea is seasonal).
- **Calibre** — `calibre-web` is stopped during library restore to avoid read/write conflicts.
- **Stack configs** — extracted via the `~/stacks/` symlink, which overwrites the homelab-infra working tree.
- **Skipped snapshots** — if a service has no archive on the selected date, the script follows the `.SKIPPED` marker to the last real archive automatically.
- **Pump alert rules** — not in any archive: they live in the `pump_alerts` repo and are deployed to `/mnt/codex/prometheus-rules/`. On a fresh or restored host Prometheus starts without them (no pump alerts, not even `PumpMonitoringDown`). Deploy them once by hand: `sudo install -d -o <user> -g <user> -m 755 /mnt/codex/prometheus-rules && /usr/local/bin/pump-alerts-deploy.sh`

### Restore a single service

At the service selection menu, toggle only the service you need — press its number, then Enter to confirm.

### After a Nextcloud restore

Run a file scan to sync the DB with the restored data:

```bash
docker exec -u www-data nextcloud php occ files:scan --all
docker exec -u www-data nextcloud php occ maintenance:mode --off  # if still on
```

### After restoring stack configs

The homelab-infra working tree has been overwritten. Restart affected stacks:

```bash
cd ~/stacks/<affected-stack> && docker compose up -d
```

### Pi configs (Boreas, Zephyros)

Not in the restore menu — the target is another host. `pi-configs.tar.gz` holds the newest backup each Pi pushed to `/mnt/codex/backups/<host>/<date>/` (Pi-hole config incl. `gravity.db`, Unbound, msmtp, apticron, `pihole6-exporter` unit, drop-in and env; Zephyros also its Caddy CA). Without the query log `pihole-FTL.db`.

```bash
mkdir -p /tmp/pi && tar -xzf /mnt/backup/<YYYY-MM-DD>/pi-configs.tar.gz -C /tmp/pi
ls /tmp/pi/mnt/codex/backups/          # boreas/<date>/, zephyros/<date>/
# copy the needed files to the Pi (scp), put them in place with sudo, then:
#   sudo systemctl daemon-reload    # picks up a restored unit and drop-in
#   sudo systemctl restart pihole-FTL unbound pihole6-exporter
```

### Immich database (manual)

`immich-db.sql` comes from `pg_dumpall` without `--clean`: it creates the role and the database itself. Imported into the running, populated database every statement fails with "already exists" — and `psql` still exits 0. Immich only supports restoring into an **empty** database. Untested end to end; adapted from the Immich docs to this dump.

```bash
cd ~/stacks/immich
set -a; . ./.env; set +a                     # DB_USERNAME, DB_DATABASE_NAME
docker compose down

# Keep the current database aside instead of deleting it
sudo mv /mnt/codex/immich/db /mnt/codex/immich/db.before-restore
sudo mkdir /mnt/codex/immich/db

# Fresh database container only; wait until it accepts connections
docker compose create && docker start immich-db
until docker exec immich-db pg_isready -U "$DB_USERNAME" >/dev/null 2>&1; do sleep 2; done

# The fresh init created the database already - drop it, the dump recreates it
docker exec immich-db psql -U "$DB_USERNAME" -d postgres -c "DROP DATABASE \"$DB_DATABASE_NAME\";"

# Import. The search_path rewrite is from the Immich restore docs.
sed "s/SELECT pg_catalog.set_config('search_path', '', false);/SELECT pg_catalog.set_config('search_path', 'public, pg_catalog', true);/g" \
  /mnt/backup/<YYYY-MM-DD>/immich-db.sql \
  | docker exec -i immich-db psql -U "$DB_USERNAME" -d postgres 2>&1 | tee /tmp/immich-restore.log | grep ERROR
# Expected: only 'role "<DB_USERNAME>" already exists'. Anything else: stop and check.

docker compose up -d
```

If it fails: `docker compose down`, put `db.before-restore` back, `docker compose up -d`.

---

## Restore from offsite (restic)

For the case where the Pi and/or the backup HDD are gone. Repository access with the offline key stick alone was tested on 2026-10-30; the restore itself is untested — the steps follow restic's documented behaviour and the scripts.

Needed from outside Mnemosyne: repository address (`RESTIC_REPOSITORY`), the restic password, and an SSH key accepted by the Storage Box. All three are on the [Offline key stick](#offline-key-stick).

1. Prepare a drive and mount it at `/mnt/backup` (ext4, UUID in `/etc/fstab`, `nofail`).
2. Install restic, then restore the newest day as root. The snapshot stores absolute paths, so `--target /` writes straight back to `/mnt/backup/<YYYY-MM-DD>/`:

```bash
export RESTIC_REPOSITORY='sftp:<user>@<user>.your-storagebox.de:restic-repo'
export RESTIC_PASSWORD_FILE=/path/to/password
SFTP='sftp.command=ssh -i /path/to/key -p 23 <user>@<user>.your-storagebox.de -s sftp'

restic -o "$SFTP" snapshots
restic -o "$SFTP" ls latest /mnt/backup                     # pick the newest date
restic -o "$SFTP" restore latest --target / --include /mnt/backup/<YYYY-MM-DD>
```

3. Check for `.SKIPPED` markers in that directory. Each one names the date of the last real archive of that service — restore those dates too (same command, other `--include`).
4. Continue with [Restore from backup](#restore-from-backup).

Single file without a full restore, e.g. a database dump:

```bash
restic -o "$SFTP" dump latest /mnt/backup/<YYYY-MM-DD>/vaultwarden-db.sqlite3 > /tmp/vaultwarden-db.sqlite3
```

---

## Export Grafana dashboards

Run after making changes to dashboards in the Grafana UI. On Mnemosyne:

```bash
~/homelab-infra/mnemosyne/scripts/export-grafana-dashboards.sh
```

The script writes the JSON files to `~/grafana-export/` (emptied on every run), not into the checkout: the checkout on Mnemosyne is the deploy checkout. Every file is in dashboard schema v2 (`apiVersion: dashboard.grafana.app/v2`, read through the `/apis/dashboard.grafana.app/` API); Grafana converts dashboards it stores as v1 on the way out. A dashboard whose conversion fails is written in its stored version with a `WARN` line, and the script exits 1. Any HTTP error stops the script before it writes the rest. Fetch the files on the workstation, from the repo root (fish):

```fish
scp 'mnemosyne:grafana-export/*.json' mnemosyne/stacks/monitoring/grafana/dashboards/
git status mnemosyne/stacks/monitoring/grafana/dashboards/
```

File names come from the dashboard titles. A dashboard whose title differs from its file name in the repo arrives as a new file next to the old one: match them by uid (`metadata.name` in v2, `uid` in an older v1 file) before deleting anything.

---

## Import Caddy root certificate on a new device

Every client needs the Mnemosyne root. Clients that also connect from the remote network need the Zephyros root as well: there `.home` resolves to Zephyros, whose certificates chain to its own CA. Why one file per root and what reads the system store: [wiki/Caddy.md](wiki/Caddy.md#internal-ca).

Fetch the roots from a workstation:

```bash
ssh mnemosyne "docker exec caddy cat /data/caddy/pki/authorities/local/root.crt" > ~/caddy-root.crt
ssh zephyros "docker exec caddy cat /data/caddy/pki/authorities/local/root.crt" > ~/caddy-zephyros.crt
```

**Windows:** Double-click `caddy-root.crt` → Install → Local Machine → Trusted Root Certification Authorities.

**Android:** Copy via Syncthing or ADB → Settings → Security → Install certificate → CA certificate. Use Brave or Chrome for `.home` access — Firefox on Android uses its own certificate store and ignores the system CA.

**CachyOS:**

```bash
sudo install -m 644 ~/caddy-root.crt /etc/ca-certificates/trust-source/anchors/caddy-mnemosyne.crt
sudo install -m 644 ~/caddy-zephyros.crt /etc/ca-certificates/trust-source/anchors/caddy-zephyros.crt   # mobile workstations
sudo update-ca-trust
trust list --filter=ca-anchors | grep -A2 Caddy   # one entry per imported root
```

**Debian (Pandora):** the file needs the `.crt` suffix, `update-ca-certificates` skips anything else. Firefox and Chromium don't read this store here (`libnssckbi.so` is Mozilla's own root list); Pandora's Firefox gets the roots from a policy file, see [pandora/README.md](pandora/README.md#caddy-root-ca).

```bash
sudo install -m 644 ~/caddy-root.crt /usr/local/share/ca-certificates/caddy-mnemosyne.crt
sudo install -m 644 ~/caddy-zephyros.crt /usr/local/share/ca-certificates/caddy-zephyros.crt
sudo update-ca-certificates   # 2 added; the rehash warning about ca-certificates.crt is harmless
curl -sI https://grafana.home | head -1   # HTTP/2, no certificate error
```

**Electron apps** (VSCodium, Bitwarden desktop) ignore the system CA. Add the root to the NSS database, per user profile:

```bash
certutil -d sql:$HOME/.pki/nssdb -A -t "CT,," -n "Caddy Local CA" -i ~/caddy-root.crt
```

**Node processes** (VS Code and VSCodium extensions) need `NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt`. `shared/workstations/install.sh` links `environment.d/node-ca.conf`, which sets it for the session; it takes effect after a reboot (a logout keeps the Plasma user manager running).

---

## Set up or check a server (host-setup.sh)

Configured hosts: Hephaestus, Boreas, Zephyros, Daidalos, Eos, and the workstation Pandora (checkout under `~/Projects/Gitea/homelab-infra`, cloned with its own Gitea key, not a deploy key; restore order in [pandora/README.md](pandora/README.md#restore-a-fresh-card)). Other hosts exit with code 2 until they get a host branch in the script.

```bash
# Empty host: its SSH public key added in Gitea as a deploy key on
# homelab-infra, write access off (never on the user account), then
sudo apt install git
git clone <gitea-url> ~/homelab-infra

~/homelab-infra/shared/scripts/host-setup.sh           # check only, exit 1 on any MISSING/WRONG
~/homelab-infra/shared/scripts/host-setup.sh --apply   # add missing packages, links, copies, boot lines, then check
```

Everything else (copied configs, units, cron, boot config, host-local secrets) is reported with the command to fix it. Run `sudo -v` first to include the root crontab. Details: [shared/README.md](shared/README.md#host-setupsh).

---

## Set up Claude Code read-only SSH

Claude Code runs as the workstation user and could use its admin SSH keys. Instead it gets the user `claude-ro` on every host: own key per workstation, accepted only from that workstation's Tailscale IP, journal/log read access, `sudo` only for `docker ps` and `docker logs`. Admin keys get a passphrase and an agent confirm prompt.

### On each workstation (once)

Commands in fish. `<repo>` is the local checkout of this repo.

```fish
# 1. Askpass for passphrase and confirm dialogs (not installed by default on CachyOS)
sudo pacman -S ksshaskpass

# 2. Passphrase on every admin key (Claude can't use them without the agent prompt)
ssh-keygen -p -f ~/.ssh/id_ed25519_homelab   # repeat for every other private key
ssh-keygen -y -P '' -f ~/.ssh/id_ed25519_homelab   # must fail: a missing askpass silently saves an empty passphrase

# 3. Session-wide ssh-agent with ksshaskpass confirm, then log out and in.
#    install.sh links ssh-agent.conf and the SSH config of step 4 (a new
#    workstation first needs its hostname branch, see shared/workstations/README.md)
<repo>/shared/workstations/install.sh
systemctl --user enable --now ssh-agent.socket

# 4. SSH config with the *-ro aliases: linked in step 3, see shared/workstations/dotfiles/README.md

# 5. Read-only key, no passphrase on purpose: Claude uses it unattended, the host limits it
ssh-keygen -t ed25519 -N '' -C claude-ro@(hostnamectl hostname | string lower) -f ~/.ssh/id_ed25519_claude_ro

# 6. Register it with this workstation's Tailscale IP, then commit and push
printf 'from="%s/32" %s\n' (tailscale ip -4) (cut -d' ' -f1-3 ~/.ssh/id_ed25519_claude_ro.pub) >> <repo>/shared/ssh/claude-ro.keys
```

After the next login: `echo $SSH_AUTH_SOCK` shows `/run/user/<uid>/ssh-agent.socket`. Then restart the agent once with `systemctl --user restart ssh-agent.service`: an agent started before step 3 lacks `SSH_ASKPASS` and refuses every confirm, and keys it already holds stay usable without confirm. Afterwards the first `ssh <host>` per key asks for the passphrase, every further one opens a Yes/No confirm dialog. A second passphrase prompt with `agent refused operation` instead means the agent still runs with the old environment.

The `-ro` aliases verify host keys against the LAN entry in `known_hosts` (`HostKeyAlias`), so connect once to every LAN host via its admin alias (`ssh <host> true`) before the first `-ro` login. Zephyros and Pandora are reached via Tailscale only and need their admin alias once as well (`zephyros`, `pandora-ts`). In VS Code the passphrase prompt appears as an input box at the top of the window, not as a KDE dialog.

### On every host (after each change to `claude-ro.keys`)

Mnemosyne, Boreas, Hephaestus, Zephyros, Daidalos, Eos, and the workstation Pandora with its checkout under `~/Projects/Gitea/homelab-infra`, once the push has been pulled:

```bash
sudo ~/homelab-infra/shared/scripts/setup-claude-ro.sh --dry-run
sudo ~/homelab-infra/shared/scripts/setup-claude-ro.sh
```

The script rewrites `authorized_keys` from the file, so revoking a workstation = delete its line, push, re-run on every host. Remove the user entirely with `--remove`.

### Verify (from the workstation)

```bash
ssh mnemosyne-ro 'id; sudo -n docker ps --format "{{.Names}}" | head -3'   # works
ssh mnemosyne-ro 'sudo -n docker inspect caddy'                            # must be refused
ssh mnemosyne true; ssh mnemosyne true                                      # 2nd must open a Yes/No confirm dialog
```

### Kubernetes (Daidalos)

Same idea for the cluster: the ServiceAccount `claude-ro` (`clusters/daidalos/claude-ro/`, ClusterRoles `view` + `claude-ro-cluster-read`) can read everything except Secrets and write nothing. Its kubeconfig is the workstation default; the admin kubeconfig stays only on Daidalos (`/etc/rancher/k3s/k3s.yaml`).

On each workstation, in fish, while the admin kubeconfig is still in `~/.kube/config`:

```fish
set -l kc ~/.kube/claude-ro.yaml
set -l ca (mktemp)
kubectl -n kube-system get secret claude-ro-token -o jsonpath='{.data.ca\.crt}' | base64 -d > $ca
kubectl --kubeconfig $kc config set-cluster daidalos --server=https://192.168.1.x:6443 --certificate-authority=$ca --embed-certs
kubectl --kubeconfig $kc config set-credentials claude-ro --token=(kubectl -n kube-system get secret claude-ro-token -o jsonpath='{.data.token}' | base64 -d)
kubectl --kubeconfig $kc config set-context claude-ro@daidalos --cluster=daidalos --user=claude-ro
kubectl --kubeconfig $kc config use-context claude-ro@daidalos
chmod 600 $kc
rm $ca

kubectl --kubeconfig $kc auth can-i delete pods -A   # must be "no"
ssh -t daidalos sudo k3s kubectl get nodes           # admin path works, before deleting the local admin config
rm ~/.kube/config
mv $kc ~/.kube/config
```

Workstation without a local admin kubeconfig (fresh install): fetch CA and token through the admin SSH path instead. The token sits in a 600 file on Daidalos only until the `rm`.

```fish
mkdir -p ~/.kube
set -l kc ~/.kube/claude-ro.yaml
set -l tmp (mktemp -d)
ssh -t daidalos 'umask 077; sudo k3s kubectl -n kube-system get secret claude-ro-token -o jsonpath="{.data.ca\.crt} {.data.token}" > ~/claude-ro-token.txt'
scp daidalos:claude-ro-token.txt $tmp/
ssh daidalos rm claude-ro-token.txt
set -l parts (string split ' ' < $tmp/claude-ro-token.txt)
echo $parts[1] | base64 -d > $tmp/ca.crt
kubectl --kubeconfig $kc config set-cluster daidalos --server=https://192.168.1.x:6443 --certificate-authority=$tmp/ca.crt --embed-certs
kubectl --kubeconfig $kc config set-credentials claude-ro --token=(echo $parts[2] | base64 -d)
kubectl --kubeconfig $kc config set-context claude-ro@daidalos --cluster=daidalos --user=claude-ro
kubectl --kubeconfig $kc config use-context claude-ro@daidalos
chmod 600 $kc
rm -r $tmp

kubectl --kubeconfig $kc auth can-i delete pods -A   # must be "no"
kubectl --kubeconfig $kc get ns                      # must list namespaces
mv $kc ~/.kube/config
```

`192.168.1.x` is Daidalos' LAN address: the node IP is in the k3s serving certificate, the Tailscale IP only with a matching `--tls-san`.

Check inside Claude Code: `kubectl get ns` lists namespaces (excluded from the sandbox), while `kubectl auth can-i ...` falls back to `localhost:8080` (sandboxed, `~/.kube` hidden).

Admin work afterwards: `ssh -t daidalos sudo k3s kubectl ...`, Flux via `ssh -t daidalos sudo flux --kubeconfig /etc/rancher/k3s/k3s.yaml ...`. Rotate the token: `ssh -t daidalos sudo k3s kubectl -n kube-system delete secret claude-ro-token`, Flux recreates it with a new token on its next reconcile, then rebuild the kubeconfig on every workstation. Revoke entirely: remove `clusters/daidalos/claude-ro/` and push.

---

## Harden a workstation for Claude Code

On the workstations Claude Code runs as the login user and has to write the repo, so a second read-only user does not fit. Instead: no passwordless root path for the login user, and Bash inside the Claude Code sandbox (bubblewrap). Prerequisite: the read-only SSH setup above (passphrase plus agent confirm on every admin key).

### No root-equivalent groups

`docker` (any `docker run -v /:/host`) and `disk` (raw block devices) are root without a password. The login user is in neither; Docker on a workstation runs via `sudo docker ...`. The repo checks need no daemon: `docker compose config` is client-only, `promtool`/`amtool` are native (`install.sh` reports them).

```fish
sudo pacman -S --needed bubblewrap socat prometheus alertmanager   # installs no enabled services
sudo gpasswd -d (id -un) docker
sudo gpasswd -d (id -un) disk
```

Then **reboot**. Logging out is not enough: Plasma starts apps as systemd user units, and a user manager that survives the logout hands the old groups to every new window. Verify:

```fish
id -nG                                 # neither docker nor disk
docker ps; and echo "PROBLEM"          # must fail (permission denied or no daemon)
head -c1 /dev/nvme0n1 >/dev/null; and echo "PROBLEM"   # must fail: Permission denied
```

### Sandbox

Shared part: `shared/workstations/dotfiles/claude/settings.json`, linked to `~/.claude/settings.json` on every workstation, so an edit is live at once.

- `sandbox.filesystem.denyRead` hides `~` and `/run/user` (session D-Bus, ssh-agent socket). The working directory stays readable and writable; writes elsewhere in `~` go to a throwaway tmpfs. Never add an `allowRead` for a parent of the repo (such as `~/Projects`): bubblewrap then mounts the working directory read-only and every command fails with `Read-only file system`.
- No network; `allowUnsandboxedCommands: false` removes the unsandboxed retry.
- `excludedCommands`: `ssh <host>-ro` and the read-only `kubectl`/`flux` verbs, which the hosts and the `claude-ro` RBAC limit, plus `gt` (see "Gitea CLI for issues" below). Matching is on the whole line, so a pipe after them runs sandboxed and fails.
- `permissions.blockReadsOutsideWorkingDirectories`: the sandbox covers Bash only, so Claude's file tools (Read, Grep, Glob) get their own allowlist: the repo and the `additionalDirectories`, plus Claude Code's own files (memory, skills, tool output). Anything else needs `/add-dir` in the session. Removing the key takes a session restart.
- `permissions.deny`: Edit rules for `~/.config`, `~/.local` and `~/.ssh`, plus Read rules for keys and credentials as a second layer.

Per workstation (not versioned): the vault folder Claude may read goes into the repo's `.claude/settings.local.json` as `additionalDirectories` (file tools) and `sandbox.filesystem.allowRead` (Bash), path in `CLAUDE.local.md`. The file must stay untracked (it is gitignored): a tracked one counts as repository settings, whose `additionalDirectories` the read block ignores.

The sandbox applies to every project. A checkout that reads this repo (the public mirror: `sync_public.py`, `/mirror-review`) needs it in its own gitignored `.claude/settings.local.json`, read-only:

```json
{
  "permissions": {
    "additionalDirectories": ["/home/<user>/Projects/Gitea/homelab-infra"],
    "deny": ["Edit(//home/<user>/Projects/Gitea/homelab-infra/**)"]
  },
  "sandbox": { "filesystem": { "denyWrite": ["~/Projects/Gitea/homelab-infra"] } }
}
```

`additionalDirectories` makes it readable for Bash and the file tools, but also writable, so the `Edit` rule blocks the file tools and `denyWrite` blocks every Bash process (`Read-only file system`), including interpreters whose write target the `Edit` rule can't see.

Project and local settings only count in a trusted workspace. After cloning or moving the repo, run `claude` once in it and accept the trust dialog.

Verify in a new session: `/sandbox` shows the sandbox enabled, then let Claude run `test -r ~/.ssh/id_ed25519` (must fail), `curl -sI https://example.com` (must fail), `ssh mnemosyne-ro hostname` and `kubectl get ns` (must work), and a `test -d` on the vault folder (must work).

### Gitea CLI for issues

Claude reads and, after asking, writes the issues and the project board of this repo through the Gitea CLI `gt` (Arch package `gitea-cli`). It is in `excludedCommands`, so it runs outside the sandbox and the token scope is the hard limit.

1. In Gitea (`https://git.home` → Profile and Settings → Settings → Applications) create one token per workstation, named `claude-<host>-issues`: repository access *All*, permissions `issue` Read and Write, `repository` Read, `user` Read (needed for the login), `organization` Read (`--project` also searches the owner's projects), everything else No access. A Gitea token covers every repository of its user; none of these scopes can push.
2. Store it in the keyring (KWallet via Secret Service) and map the SSH remote to the instance, so `gt` finds the repo from the checkout:

```fish
gt auth login --host https://git.home --with-token --credential-store keyring
gt config set ssh_host git.home:2222 --host https://git.home
gt auth status --verify
```

Pandora uses `--credential-store file` instead: without a KDE login nothing unlocks a wallet, so the first `gt` call of a session, often Claude's, would wait for its password. The token lands in `~/.config/gitea-cli/credentials/` (mode 600, `hosts.yml` holds no secret). The file is shielded from Claude like the keyring (sandbox hides `~`, the file tools stay in the repo, `gt auth *` is denied), but lies unencrypted on the SD card: on losing Pandora, delete the token in Gitea.

Don't make `gt` the git credential helper: git uses SSH.

The permission rules in the shared settings: the read verbs (`list`, `view`, `timeline`, `search issue`) in `allow`; every write verb and `gt api` in `ask`, so Claude asks even in auto mode; `gt auth *` and the delete verbs in `deny`, because `gt auth token` prints the token into the session. The rules match the command line as written (a global flag before the subcommand slips past them), so they are a second layer behind the scope.

Verify in a new session: Claude runs `gt label list` (no prompt), `gt auth status` (denied) and `gt issue create --dry-run ...` (asks, sends nothing).

---

## Phone SSH key (Termius)

The phone logs in with a Termius biometric key: ECDSA P-256, generated in the Android Keystore, not exportable, not synced to the Termius cloud, every use confirmed by fingerprint. Termius' `Export to…` appends the public key over an existing SSH login of the phone. With password login off (see [Disable SSH password login](#disable-ssh-password-login)), a host the phone can't reach yet gets the key from a workstation instead.

### Add the key to a new host

The public key is already in `authorized_keys` on every existing host. Copy the line from there, on a workstation with admin access to both hosts (fish):

```fish
set k (ssh mnemosyne 'grep "ecdsa-sha2-nistp256 " ~/.ssh/authorized_keys')
count $k                                   # 1; more means a second ECDSA key, pick the line by fingerprint
printf '%s\n' $k | ssh-keygen -lf -        # one line per key: 256 SHA256:<phone fingerprint> ... (ECDSA)
ssh <new-host> 'grep -c "ecdsa-sha2-nistp256 " ~/.ssh/authorized_keys'   # 0 (exit code 1 is expected)
printf '%s\n' $k[1] | ssh <new-host> 'cat >> ~/.ssh/authorized_keys'   # $k[N]: the line with the phone fingerprint
```

`printf`, not `echo`: fish's `echo $k` joins a list of two keys into one line, and sshd then reads the second key as the first one's comment.

In Termius, add the host (LAN address, plus a second entry with the Tailscale address if needed), link the biometric key to every entry and store no password. Connect once and confirm with the fingerprint, then check on the host:

```bash
journalctl --since -1h -t sshd-session | grep "Accepted publickey"   # ECDSA SHA256:<phone fingerprint>
```

### New phone or new key

1. Termius: `Keychain` → `+` → `New biometric key` → name → `Generate`.
2. Get its public key to a workstation and append it on every host as above (`printf '%s\n' $k | ssh $h 'cat >> ~/.ssh/authorized_keys'` per host). `Export to…` only works where the phone can already log in.
3. Link the key in every Termius host entry, then log in once per host.
4. Remove the old phone's line on every host. Both keys are ECDSA, so match on the old key's base64 part, not on the key type.

Android 17 blocks LAN connections per app: without the permission "Nearby devices", Termius fails with "No address" or a timeout, even by IP, and sshd sees nothing. Settings → Apps → Termius → Permissions → Nearby devices → Allow.

---

## Disable SSH password login

Every client needs a working key first (workstations, phone). Check that no password logins remain:

```bash
journalctl --since -30d -q -t sshd-session | grep "Accepted password"
```

Per host (Mnemosyne, Boreas, Hephaestus, Zephyros, Daidalos, Eos, and the workstation Pandora with its checkout under `~/Projects/Gitea/homelab-infra`), with a second SSH session open as fallback:

```bash
sudo install -m 644 -o root -g root ~/homelab-infra/shared/ssh/10-no-password.conf /etc/ssh/sshd_config.d/
sudo sshd -t && sudo systemctl reload ssh
sudo sshd -T | grep -i '^passwordauthentication'   # passwordauthentication no
```

Verify from a workstation (fish):

```fish
ssh -o PubkeyAuthentication=no -o PreferredAuthentications=password <host> true   # Permission denied (publickey)
ssh <host> true                                                                    # still works
```

The file is copied, not symlinked: a git pull must never change sshd config. After a change to it, re-run `install` and `reload` on every host.

---

## Emergency SSH key

For the case that every client (workstations, phone) is lost at once. Passphrase-protected ed25519 key, private part only on the LUKS-encrypted USB sticks `homelab-keys-main` and `homelab-keys-backup` (off-site; LUKS passphrase and key passphrase on paper, stored separately), public part in `authorized_keys` of `<user>` on every host. Never loaded into an agent, never kept on a workstation or in the password manager (its SSH key item type strips the passphrase on import).

Open and lock the stick (fish, function from the workstation dotfiles; asks for the LUKS passphrase):

```fish
homelab-keys open       # the stick plugged in; with both: homelab-keys open main|backup
homelab-keys close
```

Each stick has its own LUKS label, `homelab-keys-main` or `homelab-keys-backup`; both open as `homelab-keys` at `/mnt/keys`, so every command below works with either. Without the function: `sudo cryptsetup open /dev/disk/by-label/homelab-keys-main homelab-keys; and sudo mount /dev/mapper/homelab-keys /mnt/keys`, lock with `sudo umount /mnt/keys; and sudo cryptsetup close homelab-keys`.

Use it (from any machine with OpenSSH; no repo config, no agent needed):

```fish
env SSH_ASKPASS_REQUIRE=never ssh -F /dev/null -o IdentitiesOnly=yes -o IdentityAgent=none -i /mnt/keys/homelab/id_ed25519_emergency <user>@<host-ip>
```

Create or rotate, with the stick open. Generate the key directly on the stick: a key kept in tmpfs "until copied" is gone after the next reboot.

```fish
env SSH_ASKPASS_REQUIRE=never ssh-keygen -t ed25519 -a 100 -C emergency@homelab-<yyyy-mm-dd> -f /mnt/keys/homelab/id_ed25519_emergency
# replace the previous key's line (old comment) and append the new one, on every host
for h in mnemosyne boreas hephaestus zephyros daidalos eos
    ssh $h 'echo "$(hostname): removing $(grep -c " emergency@homelab-<old-date>$" ~/.ssh/authorized_keys) old line(s)"; sed -i "/ emergency@homelab-<old-date>\$/d" ~/.ssh/authorized_keys && cat >> ~/.ssh/authorized_keys' < /mnt/keys/homelab/id_ed25519_emergency.pub
end
for ip in <host-ips>
    env SSH_ASKPASS_REQUIRE=never ssh -F /dev/null -o IdentitiesOnly=yes -o IdentityAgent=none -i /mnt/keys/homelab/id_ed25519_emergency <user>@$ip true; and echo "$ip ok"
end
```

`env SSH_ASKPASS_REQUIRE=never ssh-keygen -y -f <key>` proves the file and its passphrase (`-lf` does not ask, it only reads the public part). On the workstations `SSH_ASKPASS_REQUIRE=prefer` (ksshaskpass) is set session-wide: without `never`, every command here asks through ksshaskpass, which can keep the passphrase in KWallet. Test once a year: one login per host, then check the fingerprint in `journalctl -t sshd-session | grep "Accepted publickey"`.

---

## Offline key stick

Everything needed when Mnemosyne, the backup HDD and every client are gone, on both key sticks (GPT, LUKS2, ext4 inside). Gitea and this runbook live on Mnemosyne, so `README.txt` on the stick repeats the restore commands. Open and lock it as in [Emergency SSH key](#emergency-ssh-key).

| File in `/mnt/keys/homelab/` | Source |
|---|---|
| `password` | Mnemosyne `/root/.config/restic/password` |
| `restic-offsite.env` | Mnemosyne `/etc/restic/` — repository address; its paths are Mnemosyne's |
| `hetzner_storagebox`, `.pub` | Mnemosyne `~/.ssh/` |
| `id_ed25519_emergency`, `.pub` | [Emergency SSH key](#emergency-ssh-key) |
| `aegis-backup-<date>.json` | Aegis export, encrypted |
| `recovery-codes.txt` | one-time codes of the external accounts, one value per line |
| `README.txt` | copy of `shared/key-stick/README.txt` (private repo only): file list and the way back to this repo, no secrets |

Before writing anything: `findmnt /mnt/keys` must show `/dev/mapper/homelab-keys`. Without the stick mounted, `/mnt/keys` is a plain directory on the workstation's unencrypted root, and btrfs snapshots keep whatever lands there.

Prove the restore set with the stick alone (fish, any Linux with restic). Read-only; `--no-cache` because the env file points `RESTIC_CACHE_DIR` at Mnemosyne's path:

```fish
bash -euo pipefail -c '
set -a; . /mnt/keys/homelab/restic-offsite.env; set +a
h=${RESTIC_REPOSITORY#sftp:}; h=${h%%:*}
restic -r "$RESTIC_REPOSITORY" --password-file /mnt/keys/homelab/password --no-lock --no-cache \
  -o "sftp.command=ssh -F /dev/null -o IdentitiesOnly=yes -o IdentityAgent=none -i /mnt/keys/homelab/hetzner_storagebox -p 23 $h -s sftp" \
  snapshots --latest 1
'
```

Expected: the snapshot of this morning, host `Mnemosyne`, path `/mnt/backup`. The first connection asks to accept the Storage Box host key.

Refresh the restic files after a password or key rotation (fish, stick open):

```fish
ssh -t mnemosyne 'install -d -m 700 ~/keys-export && sudo install -m 600 -o <user> -g <user> /root/.config/restic/password /etc/restic/restic-offsite.env ~/keys-export/ && install -m 600 ~/.ssh/hetzner_storagebox ~/.ssh/hetzner_storagebox.pub ~/keys-export/'
scp 'mnemosyne:keys-export/*' /mnt/keys/homelab/
ssh mnemosyne 'rm -r ~/keys-export'
```

Refresh the Aegis export (after adding 2FA accounts; delete the older file on the stick):

```fish
set f (ssh mnemosyne 'ls -t /mnt/codex/syncthing/aegis/aegis-*.json | head -1')
scp "mnemosyne:$f" /mnt/keys/homelab/; and chmod 600 /mnt/keys/homelab/(basename $f)
grep -q '"slots": *null' /mnt/keys/homelab/(basename $f); and echo UNENCRYPTED; or echo encrypted
```

Refresh `README.txt` after changing the template (fish, from the repo root): `cp shared/key-stick/README.txt /mnt/keys/homelab/`

LUKS passphrase: 7 words from `xkcdpass -n 7 -d ' ' -v '[a-x]'` (`extra/xkcdpass`, about 87 bits). Lowercase `a`-`x` and spaces sit on the same keys in the German and US layouts (no `y`/`z`, no hyphen), so the stick opens on any console; words also survive copying from paper. Generate it locally, write it on paper, then `clear` the terminal. Never paste it into a chat or a file.

Set up an additional or replacement stick, with the current stick open at `/mnt/keys` (fish). `L` is the label of the role the new stick takes. Type `YES` in capitals at the prompt, and type the passphrase from the paper at the test right after:

```fish
bash -euo pipefail -c '
D=/dev/sdX    # the NEW stick: lsblk -o NAME,SIZE,MODEL,TRAN
L=homelab-keys-backup    # or homelab-keys-main
[ "$(lsblk -dno TRAN $D)" = usb ] || { echo "$D is not a USB device - stop"; exit 1; }
findmnt -S ${D}1 >/dev/null && udisksctl unmount -b ${D}1
sudo wipefs -a $D
sudo parted -s $D mklabel gpt mkpart keys 1MiB 100%
sudo udevadm settle
sudo cryptsetup luksFormat --type luks2 --pbkdf argon2id --pbkdf-memory 262144 --label $L ${D}1
sudo cryptsetup open --test-passphrase -v ${D}1    # from the paper, not from memory
sudo cryptsetup open ${D}1 homelab-keys-new
sudo mkfs.ext4 -q -L keys /dev/mapper/homelab-keys-new
sudo mkdir -p /mnt/keys-new
sudo mount /dev/mapper/homelab-keys-new /mnt/keys-new
sudo install -d -m 700 -o "$(id -u)" -g "$(id -g)" /mnt/keys-new/homelab
rsync -a /mnt/keys/homelab/ /mnt/keys-new/homelab/
sync
ls -l /mnt/keys-new/homelab
'
```

`--pbkdf-memory 262144` (256 MiB) keeps the stick unlockable on a Pi 3 or the uConsole; the default is sized for the machine that formats it. Then test the new stick on its own: lock the old one, `sudo umount /mnt/keys-new; and sudo mount /dev/mapper/homelab-keys-new /mnt/keys`, run the snapshot test, lock with `sudo umount /mnt/keys; and sudo cryptsetup close homelab-keys-new`.

Swap the roles of the sticks (only the LUKS label changes): `sudo cryptsetup config --label homelab-keys-main /dev/sdX1`, then replug the stick so udev renews `/dev/disk/by-label/`.

No readable stick left (passphrase lost, stick dead): run the script without the `rsync` line, mount the new stick at `/mnt/keys` as above and fill it with `shared/key-stick/fill-key-stick.sh --new-key` (private repo only; `--help` lists the steps). Without `--new-key` it refuses a stick without a key: a new key locks out every other stick. It runs the blocks of this section and [Emergency SSH key](#emergency-ssh-key): restic files, Aegis export, `README.txt`, a new emergency key that replaces the unreachable old key's line on every host, then the snapshot test. Recovery codes without a copy elsewhere have to be regenerated at each account.

Once a year, for every stick: open it with the passphrase read from the paper, snapshot test, `env SSH_ASKPASS_REQUIRE=never ssh-keygen -y -f /mnt/keys/homelab/id_ed25519_emergency`, Aegis export not older than the last vault change, `diff shared/key-stick/README.txt /mnt/keys/homelab/README.txt`. Reading the stick also refreshes its flash cells.

---

## Enable Shelly authentication

All Shellys share one password (Gen2+: digest auth, fixed user `admin`). Readers: `shelly-exporter` (monitoring stack) and Galatea. Both accept the password before the devices require it, so the order below never cuts them off. Order matters: clients first, devices second, the printer plug last and only while the printer is idle.

1. Generate a password without `$` (Compose would interpolate it): `openssl rand -hex 16`. Store it in Vaultwarden.
2. On Mnemosyne, set `SHELLY_PASSWORD=<value>` in `~/stacks/monitoring/.env` and `~/stacks/galatea/.env`, then apply both (if the change is not part of a deploy that recreates them anyway):

```bash
cd ~/stacks/monitoring && docker compose up -d shelly-exporter
cd ~/stacks/galatea && docker compose up -d
docker exec shelly-exporter printenv SHELLY_PASSWORD | wc -c   # 33 = 32 hex + newline
docker exec galatea printenv SHELLY_PASSWORD | wc -c
```

3. Per device, in its web UI (`http://<ip>` → Settings → Authentication): enable, same password. Battery H&T sensors only answer while awake (press the button). Then check that it requires auth and the exporter still reads it:

```bash
curl -s http://<ip>/rpc/Shelly.GetDeviceInfo | jq .auth_en            # true (this call stays open by design)
curl -s -o /dev/null -w '%{http_code}\n' "http://<ip>/rpc/Shelly.GetStatus"   # 401 without password
curl -s "http://localhost:9090/api/v1/query" --data-urlencode 'query=shelly_device_online{host="<ip>"}' | jq '.data.result[].value[1]'   # "1"
```

4. Galatea: after the plug and the BLU gateway, open the UI and check that plug and climate show values. A wrong password shows as "Plug does not answer".

Roll back a device: Settings → Authentication → disable. Lost password: factory reset of that device.

---

## Change Pi-hole password

```bash
# On Boreas
ssh boreas
sudo pihole setpassword

# On Zephyros (via Tailscale)
ssh zephyros
sudo pihole setpassword
```

Update the exporter and restart:

```bash
sudo nano /etc/pihole6-exporter.env
sudo systemctl restart pihole6-exporter
sudo systemctl status pihole6-exporter
```

---

## Check webhook status

```bash
# Handler log
tail -30 /var/log/webhook-handler.log

# Webhook service
journalctl -u webhook -f
sudo systemctl status webhook
```

---

## Restart a stuck container

```bash
docker ps -a                          # find the container
docker restart <container-name>
docker logs <container-name> --tail 50
```

---

## Recover from Docker layer cache corruption

Symptom: containers exit with code 255, `RWLayer ... is unexpectedly nil` in logs after an unclean reboot.

```bash
cd ~/stacks/<stack>
docker compose down && docker compose up -d
```

If that fails (corruption extends into the content store):

```bash
docker system prune -af
docker compose pull
docker compose up -d
```

---

## Check all Prometheus targets

```bash
curl -s http://localhost:9090/api/v1/targets \
  | python3 -c "
import sys, json
data = json.load(sys.stdin)
for t in data['data']['activeTargets']:
    print(t['labels'].get('job'), t['labels'].get('instance'), t['health'], t.get('lastError',''))
"
```

---

## Fix a stale DynDNS record

`DynDnsRecordStale`: the public A record of `<domain>` at deSEC differs from the FritzBox WAN IPv4, so the public sites are unreachable from outside. `DynDnsAaaaRecord`: the name has an AAAA record, which must not exist. The FritzBox updates deSEC itself (Internet → Freigaben → DynDNS) and reports failures only in its event log (System → Ereignisse), e.g. hourly `DynDNS-Fehler: Der DynDNS-Anbieter meldet Fehler 0`.

Compare record and WAN address on Mnemosyne. Ask deSEC directly: Pi-hole answers with the LAN address by design.

```bash
dig +short A <domain> @ns1.desec.io
dyndns-metrics.sh --print
curl -s localhost:9090/api/v1/query --data-urlencode 'query=fritz_wan_connection_info{instance="fritzbox-home",connection_name="internet",stack="ipv4"}' | grep -o '"ip_address":"[^"]*"'
```

In the deSEC web interface, the token list shows when the FritzBox token was last used. Long ago means the FritzBox's updates do not reach deSEC authenticated. Test the token from a workstation (fish; the token stays out of the history; the request writes the current address and deletes any AAAA, nothing else):

```fish
read -s -P 'deSEC token: ' tok; curl -sS -u "<domain>:$tok" -w '\nHTTP %{http_code}\n' 'https://update.dedyn.io/?hostname=<domain>&myip=<WAN IPv4>&myipv6='; set -e tok
```

- `good` and HTTP 200: token and deSEC work, the problem is on the FritzBox side. Enter the token again as the FritzBox DynDNS password.
- HTTP 401: the token is invalid.

deSEC shows a token's secret only once. If it is not in the password manager, create a new token (advanced settings empty), store it, test it as above, enter it in the FritzBox and delete the old token. Never delete the domain itself: deSEC has suspended new `.dedyn.io` registrations (December 2026), a deleted name cannot be registered again.

The FritzBox update URL must be `https://update.dedyn.io/?hostname=<domain>&myip=<ipaddr>&myipv6=`. The empty `myipv6=` deletes the AAAA; `<ip6addr>` would publish the FritzBox's own IPv6 address, and leaving the parameter out publishes the address of the connection. Caddy listens on IPv4 only (wiki `Caddy.md`).

---

## Mnemosyne full reboot

```bash
sudo reboot
```

Without SSH (network down, at the rack): the rack panel's `system` page, "Restart or shut down", two steps. Shut down the same way before cutting power at the rack plug; Daidalos and the switch on that plug are not shut down. Setup: `mnemosyne/README.md`, `polkit/`.

Services with `restart: unless-stopped` come back automatically. Check afterwards:

```bash
docker ps --format "table {{.Names}}\t{{.Status}}"
systemctl status syncthing@<user>
systemctl status tailscaled
systemctl status webhook
systemctl status fan-metrics.timer
```

---

## Check the `/mnt/codex` filesystem

`/mnt/codex` and `/mnt/vault` are the same partition on the Game Drive and carry the live data of most services. The boot-time `fsck` only replays the journal; a full check needs the partition unmounted, so every service on it is down for a few minutes. Not between 02:00 and 04:30 (backup window).

When: after the drive lost power or its USB link while mounted (kernel log `EXT4-fs … Journal has aborted`, `Remounting filesystem read-only`, `DiskUnexpectedPowerCycles`), or after `EXT4-fs error` lines. `dumpe2fs -h` shows the last full check (`Last checked`); periodic checks are off (`Maximum mount count: -1`).

```bash
dev=$(findmnt -no SOURCE /mnt/codex)
sudo systemctl stop docker.socket docker.service     # up to 180 s for the database shutdowns
sudo systemctl stop syncthing@<user>                 # its data is on /mnt/codex
sudo fuser -vm /mnt/codex                            # only "kernel mount /mnt/vault" may remain
sudo umount /mnt/vault /mnt/codex
sudo e2fsck -fn "$dev"                               # read-only pass, changes nothing
```

No errors in passes 1–5 ("extent tree could be shorter" is an optimization hint, not an error): mount and start again. Errors: keep the partition unmounted, read them, then repair with `sudo e2fsck -fy "$dev"` and run the read-only pass once more.

```bash
sudo mount /mnt/codex && sudo mount /mnt/vault
sudo systemctl start docker.service syncthing@<user>
```

Afterwards: the container count matches the one before, no container stays in `health: starting` (kosync takes up to 11 minutes), and `probe_success == 0` returns nothing.

`debugfs` on the mounted partition can report `Block bitmap checksum does not match bitmap`: the kernel keeps changed bitmaps in memory, the copy on disk lags behind. Not a finding by itself; `debugfs -c` (read-only, skips the bitmaps) still works.

### Before cabling work on the drive

Unplugging the Game Drive while mounted aborts the ext4 journal and loses writes in flight; the databases then run crash recovery at the next start. Stop Docker and Syncthing and unmount both paths first (the first block above, without `e2fsck`), or shut Mnemosyne down. That includes rewiring the hub the drive hangs on.

---

## Immich

### Check ML job queue

```bash
docker logs immich-machine-learning --tail 50
```

### Restart ML worker (if stuck)

```bash
cd ~/stacks/immich
docker compose restart immich-machine-learning
```

### Re-run Smart Search / Face Detection

Use the Immich web UI: **Administration → Jobs → Smart Search / Face Detection → Run All**.

> ML jobs run at concurrency 1. Let them complete overnight on the Pi 5 — do not raise concurrency.

### Check Immich database

```bash
cd ~/stacks/immich
set -a; . ./.env; set +a                     # DB_USERNAME, DB_DATABASE_NAME
docker exec -it immich-db psql -U "$DB_USERNAME" -d "$DB_DATABASE_NAME" -c "\dt"
```

---

## Fan monitoring (Mnemosyne)

### Check current fan level

```bash
cat /sys/class/thermal/cooling_device0/cur_state   # 0–4
cat /sys/class/thermal/thermal_zone0/temp           # millidegrees Celsius
```

### Check textfile collector output

```bash
cat /var/lib/node_exporter/textfile_collector/fan.prom
```

### Check systemd timer

```bash
systemctl status fan-metrics.timer
systemctl status fan-metrics.service
journalctl -u fan-metrics.service --since "1 hour ago"
```

### Run manually

```bash
sudo /usr/local/bin/fan-metrics.sh
```

---

## Shelly Exporter

### Check exporter health

```bash
curl -s http://localhost:9117/health
curl -s http://localhost:9117/metrics | grep shelly_device_online
```

### Restart

```bash
cd ~/stacks/monitoring
docker compose restart shelly-exporter
docker compose logs shelly-exporter -f --tail 30
```

### Add a new device

Edit `~/stacks/monitoring/.env` and append to `SHELLY_DEVICES`:

```
SHELLY_DEVICES=existing-device:192.168.x.x:2,new-device:192.168.x.x:3
```

Format: `name:host:gen` — gen `1` for Gen1, `2` or `3` for Gen2/3.

```bash
docker compose up -d
curl -s http://localhost:9117/metrics | grep shelly_device_online
```

---

## Midea Exporter

### Check exporter health

```bash
curl -s http://localhost:9116/metrics | grep midea_device_online
docker logs midea-exporter --tail 30
```

### Restart

```bash
cd ~/stacks/monitoring
docker compose restart midea-exporter
docker compose logs midea-exporter -f --tail 30
```

### Reset cached credentials (force re-discovery)

Needed if the device was re-paired in the MSmartHome app or the cache is corrupt. Requires the device to have internet access again for this one run.

```bash
cd ~/stacks/monitoring
rm /mnt/codex/midea-exporter/device_creds.json
docker compose restart midea-exporter
docker logs midea-exporter --tail 20
# Expect: "no cached creds -- running one-time cloud discovery (needs internet)"
```

---

## Prusa Exporter

### Check exporter health

Port `9118` is not published to the host (Prometheus scrapes it over the internal Docker network only), so check from inside the container:

```bash
docker exec prusa-exporter python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:9118/metrics').read().decode())" | grep -E '^prusa_'
docker logs prusa-exporter --tail 30
```

Expect `prusa_up 1` and one `prusa_printer_state{...state="..."} 1`. Scrape status: [Check all Prometheus targets](#check-all-prometheus-targets), job `prusa`.

### Restart

```bash
cd ~/stacks/monitoring
docker compose restart prusa-exporter
docker compose logs prusa-exporter -f --tail 30
```

### Rotate PrusaLink password

The password is printer-generated (`Settings → Network → PrusaLink` on the touchscreen) and can only be regenerated, not freely chosen.

```bash
# 1. Printer: Settings → Network → PrusaLink → regenerate password
# 2. Update PRUSA_PASSWORD in the monitoring stack .env
cd ~/stacks/monitoring
docker compose up -d prusa-exporter
docker compose logs prusa-exporter --tail 20
```

Symptom of a stale password: `prusa_up 0` while the printer is reachable on the network.

---

## Alertmanager

### Check firing alerts

```bash
curl -s http://localhost:9093/api/v2/alerts | python3 -m json.tool
```

### Check Alertmanager status

```bash
cd ~/stacks/monitoring
docker compose logs alertmanager --tail 30
```

### Silence an alert (via UI)

`https://alertmanager.home` is read-only (writes get `403`): Alertmanager has no login, and anyone in the LAN/Tailnet could otherwise silence alerts. For the UI with write access, tunnel to the loopback port from a workstation. The fish function does it and opens the browser once the tunnel is up:

```fish
alertmanager-tunnel                # at home
alertmanager-tunnel mnemosyne-ts   # away, via Tailscale
# http://localhost:19093 → Silences → New Silence; Ctrl+C closes the tunnel
```

By hand: `ssh -N -L 19093:127.0.0.1:9093 mnemosyne`, then open `http://localhost:19093`.

Never silence `Watchdog`: Healthchecks.io raises the external alarm 5–15 min later.

### Silence an alert (via CLI)

```bash
# Create a silence (on Mnemosyne)
docker exec alertmanager amtool silence add alertname=<name> \
  --duration=2h --comment="<why>" --alertmanager.url=http://localhost:9093

# List active silences
curl -s http://localhost:9093/api/v2/silences | python3 -m json.tool

# Delete a silence by ID
curl -X DELETE http://localhost:9093/api/v2/silences/<silence-id>
```

### Restart Alertmanager

```bash
cd ~/stacks/monitoring
docker compose restart alertmanager
docker compose logs alertmanager --tail 20
```

---

## Gitea Actions CI

### Check runner status

```bash
cd ~/stacks/gitea-runner
docker compose logs -f --tail 30
```

### Re-register runner (after token rotation)

```bash
cd ~/stacks/gitea-runner
docker compose down
# Without this the runner keeps its old registration and ignores the token
sudo rm -f /mnt/codex/gitea/runner/.runner
# Update GITEA_RUNNER_REGISTRATION_TOKEN in .env with a token from
# Homelab_Infra → Settings → Actions → Runners → Create Runner, never from Site Administration
# (repository scope, see wiki/Workflow.md "Re-register the runner")
docker compose up -d
docker compose logs -f --tail 20
# Watch for: "runner registered successfully"
# Registration writes .runner (the runner's credential) as 644
sudo chmod 600 /mnt/codex/gitea/runner/.runner
```

### Re-run a failed workflow

Gitea web UI → Repository → Actions → select failed run → **Re-run jobs**.

---

## Viessmann heating

### Check vcontrold status

```bash
ssh hephaestus
sudo systemctl status vcontrold
sudo tail -30 /var/log/vcontrold.log
```

### Read current heating values

```bash
vclient -h 127.0.0.1:3002 -c "getTempA,getTempKist,getBetriebArtM1,getNeigungM1,getNiveauM1,getPumpeStatusM1,getBrennerStatus"
```

### Read all status values via API

Only while the control API is enabled (see below). With the API off, use `vclient` or the exporter output.

```bash
# On Hephaestus; viessmann.home is disabled in Caddy
curl -s http://127.0.0.1:8081/status | python3 -m json.tool
```

### Check Viessmann exporter output

```bash
cat /var/lib/node_exporter/textfile_collector/viessmann.prom | grep -v "^#"
```

### Restart vcontrold after USB adapter reconnect

```bash
sudo systemctl restart vcontrold
sudo systemctl status vcontrold
vclient -h 127.0.0.1:3002 -c getDevType
# Expected: V200KW2 ID=2098
```

### Enable / disable Viessmann Control API

> **Currently disabled on purpose:** writing values to the boiler produced errors. Find the cause before enabling it again. Enabling also needs the `viessmann.home` blocks uncommented in `mnemosyne/stacks/caddy/Caddyfile` and `zephyros/caddy/Caddyfile`.

```bash
# Enable
sudo systemctl enable viessmann-api
sudo systemctl start viessmann-api

# Disable (removes write access to heating)
sudo systemctl stop viessmann-api
sudo systemctl disable viessmann-api
```

> The API controls Neigung, Niveau and temperature setpoints. vcontrold and the Prometheus exporter continue running regardless — monitoring is unaffected.

### KW2 pump not starting after mode change

The KW2 state machine occasionally does not activate the heating circuit pump after a remote mode change. Workaround:

```bash
# Reset cycle via vclient
vclient -h 127.0.0.1:3002 -c "setBetriebArtM1 ABSCHALT"
sleep 10
vclient -h 127.0.0.1:3002 -c "setBetriebArtM1 H+WW"
```

---

## Cut a release

Milestone releases, `v1.MINOR.0`, same number in Gitea and the GitHub mirror. Notes live in `CHANGELOG.md`; the `release` skill drafts the section.

```bash
# Private repo, after "docs(changelog): Add vX.Y.0" is pushed
git tag -a vX.Y.0 -m 'vX.Y.0 — <Title>' <changelog-commit>
git push origin vX.Y.0
# Gitea: Releases → New Release → existing tag, body = CHANGELOG section

# Mirror, after the sync containing the changelog commit is pushed
git log --format='%h %s' --grep='Add vX.Y.0' github/main
git tag -a vX.Y.0 -m 'vX.Y.0 — <Title>' <mirror-commit>
git push github vX.Y.0
# GitHub: Releases → Draft a new release → existing tag,
# body = section from the mirror's CHANGELOG.md
```
