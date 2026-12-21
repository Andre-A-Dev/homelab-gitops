# Changelog

Milestones of this homelab. Every push to `main` deploys, so a release
marks a finished theme, not a deployable version. Releases before
v1.2.0 predate the public mirror and have no tag there.

## v1.4.0 — Pandora Cyberdeck and Media Services (2026-12-21)

Pandora, a ClockworkPi uConsole with a Raspberry Pi CM5, joins as a mobile
cyberdeck workstation with a keyboard-first Labwc desktop, monitored like the
servers while it is online. Mnemosyne now serves the DVD collection through
Jellyfin and the dumped Game Boy cartridges through RomM, both inside the
nightly backup. Eos follows the 3D printer and got a night sky, every server
reports pending updates, and the workstations share one colour theme across
desktop, terminal, editor and notes.

### Pandora

- Pandora runs Debian 13 on the uConsole and is registered like every workstation: shared dotfiles, a persistent journal, WLAN power save off, image leftovers removed, and `host-setup.sh` checks its settings read-only
- Prometheus scrapes it over Tailscale while it is online, Eos lists it, and its system updates feed the update alerts, which no longer call an on-demand workstation overdue
- A teal-on-graphite Labwc desktop for the small keyboard and trackball: maximized windows without titlebars, a bar with desktop indicator and a full-screen status page, and a sectioned desktop menu with one letter per entry
- fuzzel as fuzzy launcher, clipboard history and picker for the bar's modules, with the window switcher in the same style, so everything on the bar is reachable without the trackball
- A cross-build script backports a newer waybar for arm64 on the x86 workstation, so the bar can show the desktops
- Trackball scrolling with the right button held, copy on select in the terminal, larger fonts and pointer, and time and battery spoken on a keybind
- A boot and shutdown splash in the desktop's look, a fastfetch greeting with the Asteria mark and a night light toggle
- Obsidian, a mail client for reading, desktop notifications, Firefox trusting the internal CA, and Claude Code started from the launcher with prompts written in Neovim; `pandora-clip` moves the clipboard between Pandora and the other workstations over SSH

### Media services

- Jellyfin serves the series and films ripped from the DVD shelf to the TV, the phone and the browser, at home and from the remote network
- RomM holds the dumped Game Boy, Game Boy Color and Game Boy Advance cartridges with metadata, browser play and save sync across devices

### Eos desk display

- Shows Pygmalion's running print: a printer page, a status line in the footer, the night peek and the shade, and a feed entry when a print ends
- The night peek sits on a deep blue sky with twinkling stars, a new one each night, the odd shooting star, meteor showers and the constellation of the month; a tap answers with a star ripple, and mode changes fade through the dark
- The homelab page names servers that missed the monthly update window; alerts get their own page that exists only while something fires
- A network view in the host overlay, and for Eos' own link in its system trends
- The Gitea page lists the issues per board column and opens their details
- The desk client backs off its restarts so a crash loop cannot flood the journal, and an alert fires when it dies
- `eos-mock` runs the desk client against the mock data on a workstation; the README shows rendered screenshots

### Monitoring and network

- Every server reports pending apt updates, shown as a column on the overview dashboard
- Alerts for packet loss, failing DNS lookups and a stalled network check, and a timeline of the WLAN access point and channel per host
- An alert when the public DNS record drifts from the WAN address, checked against the authoritative servers every 5 minutes
- WLAN hosts reactivate their connection when a roam leaves them on a slow link
- The rack panel shows servers only; workstations live on Eos
- Grafana runs 13.4, and the dashboards are exported in schema v2, grouped into numbered folders

### Backups

- Jellyfin's database and RomM's saves and library index are covered by backup, verification and restore
- Every Syncthing folder is archived, so a new folder is covered without a script change
- Workstations keep no unique data instead of running a backup client: what matters lives in the repo or in synced and self-hosted services
- Single-service backup runs no longer write metrics that would hide the state of the nightly run

### Workstations and repository

- An Asteria Neon theme for KDE Plasma, Konsole, Code - OSS and Obsidian
- Shared Neovim, Code - OSS and git settings, with Meld as diff and merge tool
- `syscheck` checks a workstation after an update; `sysup` updates Flatpaks too, and every workstation keeps a larger journal
- The Steam Controller works in RetroArch without Steam, and PrusaSlicer runs from Flathub
- Claude Code can start the release and host lifecycle skills itself, follows Dockerfile rules for local builds and runs the container update check inside its sandbox

## v1.3.0 — Eos Desk Display (2026-12-03)

Eos, a Raspberry Pi 4 with a 7" touch display, joins as a desk display:
calendar, climate, heating, homelab state and the issue board at a glance,
with a pull-down notification centre for alerts. The rack panel gained the
same notification feed and a system page. Deploys now reload Prometheus
instead of recreating it and notice when a pull-deploy host stops following
the repo, and a hardening pass narrowed what the proxy and the CI runner
expose.

### Eos desk display

- Eos runs as a regular node: pull-deployed through the Gitea webhook, scraped by Prometheus, with a WLAN watchdog and a panel that stays dark through deploys when switched off
- The desk client collects its own data from Prometheus, Alertmanager and Nextcloud calendars over CalDAV, so calendar entries never leave the device; stale data, unreadable calendars and a silent alerting watchdog show as such instead of a false all-clear
- Pages for upcoming events and the week agenda, room and outdoor climate with 24 h trends, a seasonal heating page with every Tado room, homelab hosts and alerts, and open Gitea issues with their due dates
- A notification centre pulled down like a shade, with a footer pill that pulses while entries are unread; the shade also shows Eos' own WLAN signal
- A focus timer started from the clock, kept across restarts and warning about the next event
- Dark and light themes, a warm night peek, a moon button and standby brightness down to 1 % with a high-contrast mode
- Touch input with pages that follow the finger and calm fades; the frame is rotated and composited on the GPU at up to 60 fps
- A Plymouth splash in the client's look hands the panel over without a freeze; a settings page sets brightness and night times and shows CPU, RAM and temperature with 24 h trends, and a confirmed power dialog restarts or shuts down Eos from the panel only

### Rack display

- The collector builds a notification feed, shown in a notification centre on the panel
- A system page to keep the dashboard on hold, and to restart or cleanly shut down Mnemosyne from the panel when the network is gone; the browser mirror cannot trigger either
- Pages follow the finger; transitions render at 60 Hz while the dashboard rests at 12 fps without a sound card
- Fewer false alarms: hosts show as unknown when Prometheus does not answer, muted alerts stay hidden, and short alerts still appear in the 24 h timeline

### Deployment and CI

- Prometheus mounts its config as a directory, so a deploy reloads it instead of recreating the container
- The deploy handler refuses a stack whose bind-mount source is missing, and CI fails on sources missing from the checkout
- The handler restarts the rack panel client when its files change
- Every deploy writes its result as a metric; pull-deploy hosts report their last pull, and alerts fire when a host stops pulling or carries local changes
- The cron fallback on the pull-deploy hosts applies changes the same way the webhook does
- Validation checks out exactly the commit that triggered the run; Gitea and GitHub CI share the same check scripts and lint their workflows
- `host-setup.sh` checks and prepares every server: links, root-owned copies, boot settings and the SSH hardening drop-in

### Monitoring

- A per-host network check every 5 minutes: gateway and internet loss, latency and jitter, DNS lookup times per resolver and WLAN radio state, with a network health row on the overview dashboard
- The FritzBox Lua exporter now covers the home network too
- Alerts for unhealthy containers, failed notification delivery and missing Netatmo readings
- A second dead man's switch tells the household directly when heat-pump monitoring goes silent; the heat-pump rules deploy from their own repository and report failures via ntfy
- The SMART coverage alert compares against fixed disk counts and fires on added disks too
- Prometheus keeps one year of data; Grafana runs 13.3

### Backups

- Local backups are kept for 14 days
- Host-local configs on the Pis are backed up too: apticron recipients and the Pi-hole exporter drop-in
- Fewer false alarms from the offsite retention check and the skip-chain warning

### Security

- Caddy publishes its ports on IPv4 only, and CI checks that internal sites keep their LAN-only restriction
- Alertmanager is read-only through the proxy; silences go through an SSH tunnel
- Caddy blocks Gitea's metrics endpoint, and Gitea's update checker is off
- Servers pull the repo with read-only deploy keys; the heat-pump rules are pulled with TLS verification and without a token in the clone
- The Actions runner is registered per repository with a restricted credential
- The public export aborts on unexpected binaries and secrets, and the mirror review checks commit emails
- Claude Code runs its shell in a sandbox and reads only its working directories

### Workstations and repository

- Proteus swaps to an SSD swapfile through zswap, and systemd-oomd steps in before the desktop freezes
- Workstations share the Claude Code config, a pie menu, an Alertmanager tunnel helper and trust the internal CA in Node tools
- Claude Code works the backlog as Gitea issues, with an issue skill and a live security review skill
- The Asteria logo appears as README and wiki banner and as the ntfy notification icon
- A docs pass: one style guide, each procedure in one place, and docs that describe the current state

## v1.2.0 — Validated Deploys and Offsite Backups (2026-11-02)

A push to `main` now passes CI before it deploys, and the deploy applies
exactly the validated commit, recreates only what changed and verifies the
result. Backups leave the house encrypted, are checked by content instead of
exit codes, and report to an external dead man's switch. Around that, the
homelab gained a Kubernetes learning node, disk health monitoring on every
machine and a hardening pass over network exposure and SSH access.

### Deployment and CI

- Every push is validated before deploy: Compose files, Prometheus and Alertmanager config, alert rules, dashboards, shellcheck, executable bits and `.env.example` drift
- Mnemosyne deploys through a synchronous webhook that fast-forwards to the validated commit, applies a per-file plan (up, recreate, rebuild), verifies the touched containers and reports manual follow-ups
- Boreas, Hephaestus, Zephyros and Daidalos share one pull-based webhook handler
- Services are disabled only through a fixed set of Compose profiles, enforced by CI
- Every service carries an update class; images are pinned to major or minor tags, and Diun watches for newer tags of stateful applications
- A nightly drift check compares the repo with the running containers and Tailscale routes and names cause and fix per finding
- Docker log rotation is versioned for all Pis

### Backups

- Offsite backups to a Hetzner Storage Box with restic: client-side encryption, scheduled maintenance and integrity checks
- Nightly backup runs as a systemd timer; every backup job reports to Healthchecks.io
- Verification asserts sources and archive contents, and a service without a check fails the run
- Coverage extended to Immich and to the Pi configs of Boreas and Zephyros
- Database dumps are written every night, independent of the file change detection that skips unchanged services
- Restore works with bind mounts and covers every backed-up service
- Runbook procedures for an emergency SSH key and an offline key stick

### Monitoring

- Loki and Alloy collect logs, provisioned into Grafana
- SMART and NVMe health for every disk on servers and workstations, with alerts keyed by drive serial
- Dead man's switch via Healthchecks.io, plus alerts for down nodes and exporters
- New exporters: Prusa MK4S via PrusaLink, Midea air conditioner (seasonal), Shelly H&T sensors and Gen2+ plugs, FritzBox Lua metrics on Zephyros
- Container update metrics including the running image digest; alerts and a monthly reminder for the manual system update window
- Push notifications when the washing machine or dryer has finished

### Services and displays

- Immich photo library, with VectorChord and Valkey
- Aether: a weather console for Netatmo, Tado and Shelly readings with forecast and rain radar, read live from Prometheus
- Rack display: a touch panel showing alerts, backups, containers, network and printer state, with a browser mirror
- Carousel: an accessible generator that turns a Markdown post into Instagram slides with alt text
- Nextcloud push notifications via notify_push

### Security

- `.home` sites answer only to the LAN and Tailscale
- Prometheus, Alertmanager, the exporters, the deploy webhook and vcontrold listen on local interfaces only; Caddy blocks Prometheus lifecycle writes
- SSH password login disabled; backup upload keys are restricted to rsync
- A read-only user with one key per workstation for automated checks, including read-only access to the cluster
- Backup directories are readable by root only
- Dependency upgrades close open advisories in the self-built services

### Kubernetes

- Daidalos runs single-node k3s, reconciled by Flux from Gitea; a throwaway deployment proved the GitOps loop
- Daidalos is monitored like the other nodes and has its own host folder in the repo

### Hosts and workstations

- Zephyros runs its own monitoring stack and makes all Mnemosyne services reachable from its network
- Mnemosyne keeps the Docker and containerd roots on the NVMe boot SSD
- A host-aware shell prompt with git state on all Pis and Daidalos
- A guided system update runner with a Markdown report and kernel reboot detection; apticron config shared by all Pis
- AstraeusNX and Proteus are monitored, and a hardware health check suite covers CPU cooling, GPU, RAM and disks

### Repository

- Public GitHub mirror, exported through a sanitizer with a path blocklist
- All docs in English, with the wiki synced from the repo
- Claude Code skills for change review, post-deploy checks, container updates, mirror review, host lifecycle and releases

## v1.1.0 — Viessmann Heating Integration (2026-04-26)

Monitoring for the oil boiler through an Optolink adapter on a new dedicated
host. Temperatures, burner and pump state and the heating curve land in
Prometheus, and a Grafana dashboard could adjust the heating curve.

### Hosts

- Hephaestus (Raspberry Pi 3B, Debian Trixie) joins as the heating integration host, with Node Exporter and Tailscale
- vcontrold, built from source, talks to the Vitotronic controller over USB Optolink

### Monitoring

- Textfile exporter with 16 heating metrics: temperatures, burner, pumps, operating mode and heating curve parameters
- Supply temperature setpoint calculated for the current outdoor temperature, plus a lookup table from −20 °C to +20 °C
- Room setpoint read live from the controller instead of a hardcoded value
- 60 s scrape interval to fit the slow controller protocol

### Control

- Flask control API for heating curve, setpoints and operating mode, with serialized writes, retries and a persistent change log; disabled by default
- Grafana panels for heating curve, setpoints and change log, served through Caddy so the API token stays on the server

## v1.0.0 — Core Infrastructure (2026-04-07)

The first milestone: Mnemosyne runs the core services behind Caddy, Boreas
filters DNS for the home network, and every stack deploys from Git.

### Services

- Caddy reverse proxy with an internal CA
- Vaultwarden, Nextcloud with external access via deSEC DynDNS, Gitea, Calibre-Web with KOSync, Syncthing for the notes vault

### Monitoring

- Prometheus and Grafana with 11 dashboards
- Alertmanager with ntfy notifications
- Diun image update notifications
- Solar integration for the Huawei inverter

### DNS

- Pi-hole v6 with Unbound as recursive resolver on Boreas, with a Prometheus exporter

### Operations

- A Gitea webhook pulls and restarts stacks on push
- Daily backups with verification and a Grafana dashboard export script
- Secrets in `.env` files on the hosts, never committed
- README, ARCHITECTURE, SERVICES and RUNBOOK
