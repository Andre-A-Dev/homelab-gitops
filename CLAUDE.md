# CLAUDE.md — homelab-infra

GitOps source of truth for a self-hosted homelab. This repo deploys to live
systems. When unsure whether something is safe to touch, stop and ask.

Internal context (IPs, hostnames, paths, knowledge base) lives in
`CLAUDE.local.md` next to this file: versioned in the private repo, excluded
from the public mirror. This file is public: keep it free of IPs, internal
domains, usernames and secrets. `CLAUDE.local.md`, `.gitea/` and the mirror
tooling in `scripts/` exist only in the private repo.

## Nodes

| Node                         | Hardware                                                   | Role                                     |
|------------------------------|------------------------------------------------------------|------------------------------------------|
| Mnemosyne                    | Raspberry Pi 5                                             | Primary server, almost all stacks        |
| Boreas                       | Pi 3                                                       | Local DNS server & Ad Blocker            |
| Zephyros                     | Pi 3                                                       | Remote DNS server & Ad Blocker           |
| Hephaestus                   | Pi 3                                                       | Viessmann heating integration            |
| AstraeusNX                   | x86_64 workstation                                         | Development machine, x86-only tooling    |
| Daidalos                     | Dell OptiPlex 7070 Micro, i5-9500T (6C), 16 GB, 256 GB SSD | First Kubernetes node (learning cluster) |
| Eos                          | Raspberry Pi 4 (2 GB), Touch Display 2 (7")                | Desk display (office/bedroom)            |
| Proteus                      | Acer Switch Alpha 12 (N16P3)                               | Secondary workstation, mobile, CachyOS   |
| Theseus                      | Framework 13 pro                                           | Planned replacement for Proteus; Ordered |
| Pandora                      | ClockworkPi uConsole, Raspberry Pi CM5 (8 GB)              | Cyberdeck workstation, Debian 13, Labwc  |

Edits happen on the workstations: AstraeusNX (primary), Proteus, Pandora and
the planned Framework 13. Never edit versioned files directly on a server.

Devices (not deploy targets, but monitored and controlled from the stacks):

| Device    | Hardware                        | Integration                                                                       |
|-----------|---------------------------------|-----------------------------------------------------------------------------------|
| Pygmalion | Prusa MK4S + Buddy3D camera     | Galatea (control platform on Mnemosyne), PrusaLink, Shelly plug + climate sensors |

**Physical devices are off-limits for write actions.** Never send commands to
PrusaLink, Shelly plugs or any other device API (start/stop/pause, power
on/off, settings) — not even for testing. Cutting power mid-print ruins the
print. Read-only `GET`s for verification are fine.

## Guiding principles

- **No complexity without concrete benefit.** No new abstractions, dependencies
  or tooling without a named reason. Prefer the boring, auditable, CLI-first
  solution. If a simpler approach exists, propose it instead.
- **Silence is not success.** No error output proves nothing. Verify with real
  output. Never hide failures (`2>/dev/null`, `|| true`) without a stated
  reason.
- **Empirical identifiers.** Never assume container names, metric names, PromQL
  labels, file paths or device IDs. Look them up first (`docker ps`,
  `curl <exporter>/metrics`, `ls`), then write them into code or dashboards.
- **Surgical changes.** Every changed line must trace back to the request.
  Don't reformat, reorder or "improve" adjacent code, comments or config.
  Mention unrelated dead code or issues, don't fix them unasked. Remove only
  what your own change made unused. Reason: the deploy plan is file-based
  (`git diff --name-only`), so a whitespace-only edit to a mounted config
  recreates its container, and a drive-by fix in another stack turns the
  change into a multi-stack one.
- **Python: standard library first.** Beyond it, use the established
  dependencies: Flask, `prometheus_client`, `requests`.

## Repository layout

- `mnemosyne/stacks/<stack>/` — one Compose stack per service
  (`docker-compose.yml`, `.env.example`)
- `mnemosyne/scripts/` — Mnemosyne scripts (backup, verification, exporters)
- `mnemosyne/systemd/` — all Mnemosyne systemd units, grouped by topic
  (`backup/`, `restic/`); drop-ins in `<unit>.service.d/` next to their unit.
  Never put units inside stack folders.
- `mnemosyne/docker/` — Docker daemon config (`daemon.json`), deployed by hand
  to `/etc/docker/` (see `mnemosyne/README.md`)
- `mnemosyne/polkit/` — polkit rule for the rack panel's restart/shutdown,
  deployed by hand to `/etc/polkit-1/rules.d/` (see `mnemosyne/README.md`)
- `mnemosyne/webhook/` — deploy webhook configuration
- `<node>/` — per-node config and scripts (e.g. `hephaestus/`)
- `astraeus_nx/` — AstraeusNX on CachyOS, the primary OS of the workstation;
  `astraeus_win/` — the Windows boot of the same machine (separate SSD)
- `clusters/daidalos/` — Kubernetes manifests, reconciled by Flux
- `shared/scripts/` — multi-host scripts, symlinked to `/usr/local/bin/`,
  hostname-based dispatch
- `shared/systemd/` — units used on more than one server, copied to
  `/etc/systemd/system/`
- `shared/workstations/` — files for every workstation (dotfiles, plasmoids,
  scripts, systemd units); `shared/workstations/install.sh` links them plus
  the host-specific `<host>/dotfiles/` (hostname `case`). Hardware-bound
  files stay in the node folder.
- `shared/compose-profiles.yml` — profile vocabulary and per-host activation
- `shared/apticron/apticron.conf` — symlinked to `/etc/apticron/apticron.conf`
  on all Pis; recipients stay host-local in `/etc/apticron/apticron.local.conf`
- `.gitea/workflows/` — CI (validation, env drift, linting, deploy)
- `.github/workflows/` — CI of the public mirror, same check scripts
- `scripts/ci/` — the CI check scripts (`check_configs.py`,
  `check_env_drift.py`, `notify.sh`), shared by both CIs, runnable locally
- `scripts/` — repo tooling, including the public-mirror tooling; paths kept
  out of the mirror are listed in `scripts/config/.publicignore`
- `wiki/` (synced to the Gitea wiki on push), `RUNBOOK.md`, `SERVICES.md`,
  `ARCHITECTURE.md` — English repo docs, see "Documentation"
- `CHANGELOG.md` — release notes, one section per milestone tag; drafted by
  the `release` skill
- `docs/assets/` — Asteria logo files: README/wiki banner, mark (SVG source
  plus the PNG used as ntfy icon), social preview source. Synced to the wiki;
  the ntfy icon URL points at the public mirror, so keep the PNG path stable

## Language

- Code, comments, dashboards, metric and log names, this file: **English**.
- Commit messages (proposals only, see "Git"): Conventional Commits. Subject in
  **English imperative**, body in **English** explaining *why*:

      feat(caddy): Add a health check route

      Blackbox Exporter needs an unauthenticated endpoint to probe.

- No Co-Authored-By

## Documentation

- Repo docs: a new service, URL or port → `SERVICES.md`; a new operational
  procedure → `RUNBOOK.md`; a design decision → `ARCHITECTURE.md`; topic
  details → `wiki/`. Update the affected file in the same change set.
- German docs live in the Obsidian vault (path and folder map in
  `CLAUDE.local.md`). New notes go into the folder of the host and topic they
  describe. Edit the vault only when I ask; otherwise name the notes a change
  makes stale.
- Measurements (CPU share, frame times, timings, before/after numbers)
  are history, not state: they go into the commit message and the host's
  vault note, never into READMEs or other repo docs, which describe the
  current state. Docs keep the decision with a one-line reason. A code
  comment keeps a number only where it justifies the value beside it (a
  threshold, a colour's contrast), not as a dated before/after story.
- No real usernames in tracked files: write `<user>` for the login user and
  `/home/<user>` for its home. Code still has hardcoded ones (open point);
  don't add new ones.
- Addresses in repo docs: the real LAN and Tailscale IPs and host names; the
  public export replaces them. No pre-sanitized placeholders (`192.168.1.10`,
  `youruser`, `<host-ip>`): they are wrong in this repo. The dedyn domain
  contains the login name, so docs write `<domain>` (`cloud.<domain>`). This
  file stays free of all of them (see the top).
- Style of all repo Markdown:
  - Dashes: ` — ` (em dash with spaces), never `--` or ` - `. Ranges keep
    the en dash: `02:00–03:30`.
  - Headings in sentence case (`## Restore from offsite`); names and
    identifiers keep their spelling. Exception: the release titles in
    `CHANGELOG.md`, which match the tag messages.
  - Line breaks: the docs synced to the wiki (`wiki/`, `README.md`,
    `ARCHITECTURE.md`, `RUNBOOK.md`, `SERVICES.md`) keep one paragraph per
    line; every other Markdown file is wrapped at about 78 columns
    (`CHANGELOG.md` bullets stay on one line, see the `release` skill).
  - Zephyros' site is the *remote network*, its counterpart the *home
    network*. No other names or nicknames for either.
  - Spelling: British English with Oxford `-ize` (colour, behaviour,
    centre, trade-off; organize, sanitizer). Identifiers and fixed terms
    keep theirs (CSS `color`, CI artifacts).
  - Terms: WLAN, not WiFi or Wi-Fi. Products by their name in prose (Node
    Exporter, Blackbox Exporter, JobIris); containers, services and jobs
    as identifiers in backticks (`node-exporter`, `jobiris`).
  - Repo name: `homelab-infra` is this repo, also in the vault.
    `homelab-gitops` only where the public mirror itself is meant: the
    README title, banner and badge, "About this repository", the mirror
    skills and tooling. The export does not rename it, on purpose: a rule
    would rewrite the paths `mirror-review` and the mirror checkout's
    settings rely on.

## Secrets

- `.env` — plaintext, gitignored, lives only on the target host. Never read,
  print, edit or commit.
- Encrypted secrets in the repo (SOPS + age) are planned, **not implemented**.
  Don't create `.env.sops` files, don't assume they exist, don't introduce SOPS
  as a side effect of another change.
- New secret needed: add the key with an empty value to `.env.example` and tell
  me the key and why.
- Values containing `$` (bcrypt hashes etc.) must be written as `$$`: Compose
  interpolates `env_file` values too. Check with
  `docker exec <container> printenv VAR | wc -c` (bcrypt = 61).

## Third-party files and licenses

Own work is MIT (`LICENSE`). Files from other projects keep their upstream
license and are listed in the README section "License". Leave `LICENSE` itself
unchanged: extra text there breaks GitHub's license detection.

- Adding a file from another project (vendored JS/CSS, fonts, a grafana.com
  dashboard, an upstream sample config, generated manifests): look up its
  license at the source, then add a row to the README "License" section in the
  same change set (path, upstream link, SPDX ID). Dashboards are listed by
  subject, not by file name; the file names change.
- Keep upstream copyright and license headers in vendored files.
- Code adapted from another project: a comment naming the source at the
  adapted part; a whole file or a substantial part also gets a README row.
- Copyleft (GPL, AGPL) or no stated license: tell me before adding it. Whether
  it reaches the public mirror is my call (`scripts/config/.publicignore`).
- Only files in the repo count. Dependencies installed at build time (`pip`,
  `npm` in a Dockerfile) need no entry.
- Removing or replacing such a file: update its row in the same change set.

## Git — you never commit

I commit and push myself, after reviewing the code and the diff.

- Never run `git commit`, `git push`, `git add`, `git stash`, `git reset` or
  anything else that changes the index or history. Leave all changes unstaged
  in the working tree so `git diff` shows the complete change.
- Read-only git is fine: `git status`, `git diff`, `git log`, `git show`.
- At the end of each change set, propose the commit(s):
  - the commit message in a code block (format: see "Language"); when the
    change belongs to a Gitea issue, the body ends with `Closes #N` (the push
    to `main` closes it) or `Refs #N` for a partial step
  - the files belonging to each commit, if the change should be split
  - the manual step needed after push, if any (see "Deployment")
  - what you verified and what is still unverified (see "Verification")

## Deployment — not your job

Current flow:

-  **Mnemosyne:** push → Actions job `validate` → job `deploy` (`needs:
  validate`)
  calls the host webhook synchronously → `mnemosyne/scripts/deploy-handler.sh`
  fast-forwards to exactly the validated SHA and applies a per-file plan
  (`deploy_plan.py`):
  - `docker-compose.yml` changed → `docker compose up -d` for that stack
  - bind-mounted config changed (Caddyfile, Alertmanager template, ...) →
    `--force-recreate` of exactly the services mounting it; Prometheus
    (config directory mount) gets a `/-/reload` instead
  - build context changed → `docker compose build` + recreate
  - rack panel client files changed (`HOST_UNITS`) → `systemctl restart
    rack-display-client` (polkit rule), unless its unit file changed too
  - then verifies the touched containers and units; a failure turns the job
    red (ntfy).
- **Never applied, reported as `manual=`:** `gitea`, `gitea-runner` (recreating
  them kills the running job), changed systemd units, and changed files that no
  running service mounts (`<stack>:unmapped`). Ignored: `*.md`, `.env.example`,
  Grafana dashboards, the rack panel's dry-run files.
- **Boreas, Hephaestus, Zephyros, Daidalos, Eos:** Gitea repo webhook plus a
  15-minute cron `git pull`. Zephyros applies its `caddy/` (validated first)
  and `monitoring/` stacks, Eos restarts its desk client on changes under
  `eos/desk-display/` or `eos/systemd/`. Hephaestus restarts `vcontrold` when
  its unit changed; Boreas and Daidalos only pull. Any other change there
  needs a manual step.
-  **Workstations (AstraeusNX, Proteus, Pandora):** no handler.
  `shared/workstations/install.sh`
  symlinks the dotfiles into the repo checkout, so on the workstation you run
  on, saving a linked file is the deploy. The other workstations get it with
  their next `git pull`; a link that was added or moved needs `install.sh` on
  every workstation. Compose stacks in `<node>/stacks/` are started by hand.
- **Not deployed by anything:** `/etc/docker/daemon.json`, systemd unit files,
  `.env`.

Consequences:

- Check what the handler did instead of assuming: the `deploy` job log or
  `journalctl -u webhook | grep result=` on Mnemosyne (`applied=`, `manual=`,
  `failed=`). State the manual step for every `manual=` entry and every host
  the handlers do not cover; don't ask for a recreate the handler already did.
- Your job ends at a verified, uncommitted change plus a commit proposal. Never
  run `docker compose up/down/restart` against production unless I ask in this
  session.
- The workstation you run on is a live system without the `claude-ro`
  boundary. After editing a linked dotfile, check it at once (`ssh -F
  shared/workstations/dotfiles/ssh_config -G <alias>` for `ssh_config`,
  `fish -n` for fish files): a broken `ssh_config` drops the `-ro` aliases
  mid-session. Never run `install.sh` (except `--dry-run`),
  `systemctl`, `sudo` or anything else that changes local state unless I ask
  in this session.
- Bash runs in the Claude Code sandbox (RUNBOOK "Harden a workstation for
  Claude Code"): no network, home directory hidden except the repo and the
  vault subtree, writes to
  `~` land in a throwaway tmpfs. Only `ssh <host>-ro`, the read-only
  `kubectl`/`flux` verbs and the Gitea CLI `gt` (issues) run outside, and
  only as a single command: a pipe or
  `&&` puts the whole line back in the sandbox, where they fail. Plain
  `ssh -G` silently prints defaults there (`~/.ssh/config` is hidden), hence
  `-F`. `git status` inside the sandbox lists empty placeholders (`.bashrc`,
  `.gitconfig`, `.mcp.json`, ...) as untracked; they don't exist on disk.
  The file tools read only the repo and the vault subtree
  (`blockReadsOutsideWorkingDirectories`); for any other path ask me for
  `/add-dir`.
- Changes touching more than one stack: show me the diff first.
- Never modify the public-mirror tooling (`export_public.py`, `sync_public.py`,
  `audit_repo.py`) without flagging it — it gates what becomes public.

## Kubernetes (Daidalos)

Rules for `clusters/daidalos/` live in `.claude/rules/kubernetes.md`.
Short version: Flux reconciles that directory, so a push there is a deploy.
The rules load only once a file under that path is read; for cluster work
without one (`kubectl`/`flux` checks), read them first.

## Compose profiles

Containers are deactivated **only** via profiles. The vocabulary is fixed in
`shared/compose-profiles.yml` (`inactive`, `seasonal`, `cli`, `debug`) and
enforced by CI. Don't comment out services, don't invent new profiles.

## Update classes

Every service carries `labels: homelab.update-class: "A" | "B" | "C"`, enforced
by CI (`check_configs.py`). A = stateful with schema migrations (major/minor
pin, backup before upgrading), B = stateless infra and exporters (major tag),
C = exactly the services with `build:`. A new service needs its label in the
same commit. Details: `wiki/Update-Strategy.md`.

Diun labels, also CI-enforced: class C carries `diun.enable: "false"`. Class A
applications on Mnemosyne (not databases) carry `diun.watch_mode: "all"` and
`diun.include_tags` matching the pinned tag and newer only (`$$` for `$`).
When bumping such a tag, move the regex lower bound in the same commit.

## Verification — do it yourself, before you report

Verify on your own initiative. Don't ask whether you should, don't hand me
checks you can run yourself. "Done" means verified, not written.

**Before proposing a commit (static, local):**

- CI checks, always: `python3 scripts/ci/check_configs.py` (compose,
  alert rules, dashboards) and `python3 scripts/ci/check_env_drift.py`
- Compose: `docker compose -f <file> config --quiet`
- Shell: `shellcheck <script>`; run it with `--help` or a dry-run flag if it
  has one
- Workflows: `SHELLCHECK_OPTS=--severity=warning actionlint
  .gitea/workflows/*.yml .github/workflows/*.yml` (reads
  `.github/actionlint.yaml`; the GitHub CI lints only `.github/`)
- Python: run the module or its tests
- JSON/YAML (dashboards, Prometheus config): parse it, e.g.
  `python3 -m json.tool <file>`

**Against the live system (read-only, details in `CLAUDE.local.md`):**

- Every metric name, label and container name you write must exist. Look it up
  first.
- Every PromQL expression for a dashboard or alert: run it against the
  Prometheus HTTP API first. Check that it returns data, the expected labels
  and plausible values. An empty result is a finding, not a success.
- Exporter changes: `curl` the current `/metrics` output to see what exists
  today.

**After I deployed:** when I say a change is live, check the effect
read-only (container state, logs since restart, target `up`, the new metric or
query returning data) and report the actual output. The `deploy-check` skill
walks through it.

**Reporting:** for every check, state the command and the relevant output.
List explicitly what could not be verified and why.

## Known gotchas

- **Recreate after config changes:** git and editors replace files atomically
  (new inode); a running container with a single-file bind mount (Caddy,
  Alertmanager) keeps the old one, so `caddy reload` reloads the old
  file. Use `up -d --force-recreate`: `restart` picks up the file but not env
  or compose changes (test: wiki `Caddy.md`, "Why a recreate"). Env/config
  changes need `docker compose up -d`, plus `--build` when
  `Dockerfile` or `app.py` changed. The Mnemosyne deploy handler does all of
  this per changed file; it matters for manual changes and for
  Boreas/Hephaestus. Prometheus mounts its config as a directory, so
  `/-/reload` is enough there.
- **Decommissioning a probed service:** remove the blackbox target and deploy
  first, then disable the Caddy site and the container. In one commit, a probe
  that fails before Prometheus picks up the change leaves a `0`. The deploy
  handler reloads Prometheus, which writes stale markers for removed targets,
  so one commit is fine as long as `docker-compose.yml` of `monitoring` is
  unchanged: that turns the reload into a recreate, which writes no stale
  markers, so the `0` stays visible for the 5-minute lookback and
  `ServiceDown` fires once.
- **Networks:** `caddy_proxy` is external and pre-created manually. Stack-owned
  networks must never be pre-created. Start order matters.
- **arm64 gaps:** check image architecture support before proposing an image for
  a Pi node. x86-only tools belong on AstraeusNX.
- **`.env.example` drift:** every key used in a compose file must exist in
  `.env.example`. CI enforces this.
- **Executable bit:** new scripts need `chmod +x`. Mention it in the commit
  proposal so I can confirm the mode in the diff.
- **GUI writes through links:** KDE and EasyEffects save their settings
  through the symlinks into `<host>/dotfiles/`. Diffs there that you didn't
  make are mine: leave them alone and keep them out of your commit proposal
  unless I say otherwise.
- **Auto-memory is shared:** Syncthing syncs it between the workstations
  (`shared/workstations/dotfiles/README.md`). A memory that holds for one
  workstation only names that host. `*.sync-conflict-*` files in the memory
  folder: merge them into the original and tell me.
- **Static IPs** are assigned centrally in the router, never on the device.
  Storage mounts use UUID-based fstab entries.
-  **System updates** are rolled out manually
  (`shared/scripts/system-update.sh`),
  never on a timer. Don't propose unattended upgrades.

## Working with me

- Be direct. If my request is over-engineered or there's a simpler path, say so
  with the trade-off.
- If my request is ambiguous, name the ambiguity and ask. Don't silently pick an
  interpretation.
- Verify each step with real output before moving on.
