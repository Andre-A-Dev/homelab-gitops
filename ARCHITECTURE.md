# Architecture & design decisions

This document explains the reasoning behind the key infrastructure choices in this homelab. Most decisions follow a consistent principle: **start lean, add complexity only when the need is proven.**

---

## Guiding principles

- **Data sovereignty first.** No cloud dependency for anything that can reasonably run locally. Vaultwarden, Nextcloud, and Gitea exist specifically to replace cloud services with self-controlled alternatives.
- **Low maintenance overhead.** Auto-updates are disabled across the board. Updates happen deliberately, after a Diun notification, not silently in the background. A broken update at 2 AM is not acceptable.
- **No single points of failure in tooling.** Tools are chosen for longevity and simplicity. If a tool disappears tomorrow, the underlying data (files, SQLite DBs, plain configs) remains accessible.
- **ARM compatibility is a hard constraint.** Every image and dependency for the Pis must run on Raspberry Pi hardware: arm64 on Mnemosyne, Zephyros and Eos, 32-bit armhf on Boreas and Hephaestus. This eliminates a significant number of otherwise attractive options. x86-only tooling belongs on AstraeusNX; Daidalos is x86_64 as well.

---

## Host split: Mnemosyne + Boreas + Zephyros

Network services (DNS, DHCP) run on dedicated hosts separate from application services on Mnemosyne (Pi 5). Boreas (Pi 3B) serves the home network; Zephyros (Pi 3B+) serves the remote network.

If Mnemosyne goes down for maintenance or a failed update, DNS continues working on both networks. The reverse is also true: rebooting Boreas or Zephyros for a Pi-hole update does not affect any running applications.

Both networks use the `192.168.1.0/24` address range — a deliberate non-issue. Zephyros does not advertise a subnet route via Tailscale, so there is no routing conflict. From the home network it is reached only by its Tailscale address `100.y.y.y`, never by its LAN address.

```mermaid
graph TD
    subgraph home["Home network — 192.168.1.0/24"]
        Mnemosyne["Mnemosyne<br/>Pi 5<br/>192.168.1.10<br/>Primary server, Gitea"]
        Boreas["Boreas<br/>Pi 3B<br/>192.168.1.11<br/>DNS"]
        Hephaestus["Hephaestus<br/>Pi 3B+<br/>192.168.1.13<br/>Heating"]
        Daidalos["Daidalos<br/>OptiPlex<br/>k3s learning cluster"]
        AstraeusNX["AstraeusNX<br/>Primary workstation"]
        FritzHome["FritzBox<br/>192.168.1.x"]
    end

    subgraph remote["Remote network — 192.168.1.0/24"]
        Zephyros["Zephyros<br/>Pi 3B+<br/>192.168.1.11<br/>DNS + Caddy"]
        FritzRemote["FritzBox<br/>192.168.1.x"]
    end

    subgraph tailscale["Tailscale mesh (WireGuard)"]
        TS["100.64.0.0/10"]
    end

    Proteus["Proteus<br/>Mobile workstation"]
    Internet["Internet / deSEC DynDNS"]

    Mnemosyne -- "subnet router\n.87/32 + .78/32" --> TS
    Zephyros -- "100.y.y.y\ntagged, restricted" --> TS
    Proteus -- "away from home" --> TS
    FritzHome --> Mnemosyne
    FritzRemote --> Zephyros
    Zephyros -- "reverse proxy\nvia Tailscale" --> Mnemosyne
    Internet -- "public subdomains\n(cloud, blog)" --> Mnemosyne
    AstraeusNX -- "git push" --> Mnemosyne
    Proteus -- "git push" --> Mnemosyne
    Boreas -- "git pull, backup" --> Mnemosyne
    Zephyros -- "git pull, backup" --> Mnemosyne
    Hephaestus -- "git pull" --> Mnemosyne
    Daidalos -- "Flux pulls Git" --> Mnemosyne
```

Every host and workstation is a Tailnet member, but only Mnemosyne advertises routes and only Zephyros is restricted by tag ([Tailscale](wiki/Tailscale.md)). Prometheus on Mnemosyne scrapes all of them ([Monitoring](wiki/Monitoring.md)).

---

## Reverse proxy: Caddy

**Why not nginx or Traefik?**

Nginx requires manual TLS certificate management or a separate Certbot integration. Traefik's dynamic configuration via Docker labels is powerful but adds cognitive overhead and makes configs harder to read at a glance.

Caddy handles TLS automatically — both Let's Encrypt for public domains (`cloud.<domain>`, `blog.<domain>`) and an internal CA for `.home` domains. The Caddyfile syntax is minimal and readable. Adding a new service is a three-line block. A config change needs a container recreate, not `caddy reload`: git replaces the bind-mounted Caddyfile with a new inode, which the running container does not see. The Mnemosyne deploy handler recreates Caddy on every Caddyfile change.

The internal CA means all local services run on HTTPS without self-signed certificate warnings, after a one-time import of the Caddy root certificate on each client.

**Internal names are not access control.** Port 443 is forwarded to Caddy for the two public domains, and one Caddy serves both public and `.home` sites. A site is selected by SNI/Host, so until 2026-10 every `.home` service answered from the internet to anyone who sent its name to the public IP. Every `.home` site now imports the `lan_only` snippet, which aborts connections from outside the private ranges and Tailscale; CI fails on a `.home` site without it. Caddy listens on IPv4 only, because docker-proxy would present IPv6 clients with a private Docker address that passes the snippet. Separating the public sites into their own Caddy would need a second address or port forward; the snippet is the smaller change.

**Caddy on Zephyros**

A second Caddy instance runs on Zephyros as a lightweight reverse proxy. It forwards `.home` requests from the remote network to Mnemosyne via Tailscale. Devices there reach every Mnemosyne `.home` service without Tailscale installed — only the Zephyros CA certificate needs to be imported once.

---

## DNS: Pi-hole + Unbound

**Why not Pi-hole alone?**

Pi-hole alone forwards DNS queries to an upstream resolver (Cloudflare, Google, etc.). That upstream provider sees every query from the network. Unbound eliminates this by resolving DNS recursively — it queries the authoritative nameservers directly, without a third-party intermediary.

The combination gives both ad-blocking (Pi-hole) and full DNS privacy (Unbound). The performance overhead of recursive resolution is negligible on a local network.

**Why not a single combined tool?**

Pi-hole and Unbound are purpose-fit and well-maintained independently. Combining them into a single container would mean taking on someone else's integration layer. The two-service setup is more transparent and easier to debug.

---

## Stack layout: one directory per service

All services live under `~/stacks/<service>/` with their own `docker-compose.yml`. There is no single monolithic Compose file.

This means each service can be started, stopped, updated, and debugged independently. `docker compose down` in `~/stacks/nextcloud/` does not affect Vaultwarden. This also maps cleanly to how teams manage services in production — isolated, with clear ownership boundaries.

The trade-off is slightly more directory navigation. It is worth it.

---

## Docker and containerd storage on the boot SSD

Docker writes volumes, container state and logs to `/var/lib/docker`. containerd independently writes its content store and snapshots to `/var/lib/containerd`. Docker runs with the containerd image store (`containerd-snapshotter=true`), so the image layers live in the containerd root, not in the Docker root.

Mnemosyne boots from an NVMe SSD on the HAT, so both roots stay at their defaults on the boot device: no `data-root` in `/etc/docker/daemon.json`, no `root` in `/etc/containerd/config.toml`. Service data stays on the USB SSD (`/mnt/codex`, `/mnt/vault`) as bind mounts; `docker.service` keeps `RequiresMountsFor=/mnt/codex` so no container starts before those mounts exist.

History: while Mnemosyne booted from the SD card, both roots were redirected to `/mnt/codex` to stop them from filling the card. They moved back once the NVMe boot SSD was in place.

**Critical:** Docker's `data-root` setting does not affect containerd, and with the containerd image store the containerd root is not a cache: deleting it deletes every image. Move both roots together, with both daemons stopped.

---

## Gitea over GitHub/GitLab

Infrastructure configs contain internal IP addresses, domain names, usernames and private files. The private Gitea repository keeps all of them and is the only source of truth and deploy target. The public GitHub repository is a sanitized export: real IPs and domains are replaced with placeholders and private files are left out. The host layout it still shows is published on purpose: it gives an outside attacker no way in, and it keeps the setup reviewable.

Gitea runs on Mnemosyne. It is not port-forwarded. It is not reachable from the internet. Remote access, when needed, goes through Tailscale. GitLab would provide more features but requires significantly more RAM and maintenance. For a solo operator, Gitea with SQLite is the right tool.

**Why SQLite for Gitea?**

A separate MariaDB or PostgreSQL instance for Gitea adds another service to maintain, another backup target, and another failure point. SQLite is sufficient for a single-user instance and is backed up with a single `tar` command alongside the repository data.

**CI/CD: Gitea Actions**

A Gitea Act Runner validates every push. The runner runs on Mnemosyne in a Docker container with the Caddy root CA mounted so it can clone from `git.home`. Tokens and topics live in Actions secrets (`CLONE_TOKEN`, `DEPLOY_HOOK_SECRET`, the ntfy topics); Gitea reserves the `GITEA_` prefix, hence the names. Only after validation passes does the `deploy` job call the webhook on Mnemosyne, which applies exactly the validated commit. Details: [Workflow](wiki/Workflow.md).

**Servers pull with read-only deploy keys**

Every server pulls `homelab-infra` over SSH with a deploy key without write access, never with a key on the user account. An account key can push to every repository of the account, and on the Pis a push is a deploy that no CI gates. A compromised server can read the repo, but cannot change what the other hosts run. Only the workstations, where changes are made, carry account keys.

---

## Secrets management

Credentials are stored in `.env` files, one per stack. These files are listed in `.gitignore` and are never committed. Each stack ships with a `.env.example` containing variable names and placeholder values.

For systemd services (Pi-hole Exporter on Boreas and Zephyros), the equivalent is an `EnvironmentFile` with `chmod 600`. The service unit itself — which is committed — contains no credentials.

This pattern mirrors the approach used in professional environments: committed code describes structure, runtime secrets are kept outside version control.

---

## Claude Code access: read-only users on hosts, sandbox on workstations

Claude Code works on this repo from the workstations. On the servers it only needs to read, so it gets its own user `claude-ro` (SSH) and ServiceAccount (Daidalos) that the host itself limits. Admin keys carry a passphrase and an agent confirm prompt, so pushes (= deploys) and admin SSH need a human click.

On the workstations Claude has to write the repo, and the editor extension starts it as the login user. A second local user would mean shared repo permissions, broken dotfile symlinks and the editor running as another user, for a boundary that the login user's root-equivalent groups (`docker`, `disk`) undid anyway. Instead the login user has no passwordless root path, and Claude's Bash runs in the Claude Code sandbox (bubblewrap): home directory hidden, no network, no session D-Bus. The few commands that must leave it (`ssh <host>-ro`, read-only `kubectl`/`flux`) are exactly the ones the servers limit. Claude's own file tools sit outside the sandbox; they get the same allowlist idea through `blockReadsOutsideWorkingDirectories` (repo and vault subtree only), edits through deny rules. Trade-off: Docker on a workstation needs `sudo`, and reading any other file takes an explicit `/add-dir`. Setup: RUNBOOK "Harden a workstation for Claude Code".

---

## Monitoring: Prometheus + Grafana over Netdata

Netdata was the initial monitoring solution. It was replaced for two reasons.

First, Prometheus + Grafana is the industry standard stack for infrastructure monitoring. Familiarity with it has direct professional value in a way that Netdata does not.

Second, the pull-based model of Prometheus scales naturally. Adding a new scrape target (a new host, a custom exporter) requires one config block in `prometheus.yml`. The custom exporters in this setup — for Shelly devices, the Prusa printer and the Midea air conditioner — were built specifically because the pull model makes it straightforward to expose any metric from any source; Pi-hole v6 and Netatmo use third-party exporters.

**Textfile collector pattern**

For metrics that cannot be scraped live (Pi 5 fan level, Tailscale status, backup results, Viessmann heating data), Node Exporter's textfile collector is used. A shell script or cron job writes a `.prom` file to `/var/lib/node_exporter/textfile_collector/`, and Node Exporter picks it up on the next scrape. This avoids running an additional long-lived process for each metric source.

**Shelly Exporter**

A custom Python exporter (`shelly-exporter`) polls Shelly smart plugs via their local REST API — Gen1 devices via `/status`, Gen2/3 via `/rpc/Switch.GetStatus`. No cloud, no MQTT. Devices are configured via the `SHELLY_DEVICES` environment variable in the format `name:host:gen`. The exporter runs on Mnemosyne on port `9117`.

**Midea Exporter**

A custom Python exporter (`midea-exporter`) polls a Midea air conditioner over WLAN over the local LAN protocol via `msmart-ng`. Midea's local protocol needs a `token`/`key` pair that only the cloud API hands out, which would normally mean a permanent cloud dependency for a device on the local network. The exporter instead runs cloud discovery exactly once, caches the resulting credentials to disk, and authenticates locally on every run after — the device can be firewalled off the internet once the cache exists. The exporter runs on Mnemosyne on port `9116`. See `mnemosyne/stacks/monitoring/midea_exporter/README.md` for the credential quirks that make this necessary.

**Prusa Exporter**

A custom Python exporter (`prusa-exporter`) polls the Prusa MK4S (Pygmalion) via PrusaLink's local `/api/v1/status` endpoint — the exporter needs neither Prusa Connect nor any cloud, even though the printer itself also uses Prusa Connect and the app. The firmware only accepts HTTP Digest auth (`maker` + password) on this endpoint; the API-key header returns 401, verified empirically, so the exporter is configured with `PRUSA_PASSWORD` rather than `PRUSA_API_KEY`. On an unreachable printer it emits only `prusa_up 0` and nothing else, so a dead scrape shows as a gap in Grafana rather than stale-but-green data. Print done/fail notifications are deliberately left to the Prusa mobile app rather than routed through Alertmanager/ntfy — that would just be a duplicate notification for the same event. The exporter runs on Mnemosyne on port `9118`.

**Alertmanager**

Prometheus routes firing alerts to Alertmanager (`alertmanager.home`, port `9093`), which forwards them to ntfy topics. Separate topics are configured per severity (critical / warning) and per alert group (Mnemosyne infrastructure, cellar drainage pump, household appliances). Alertmanager runs in the same `monitoring` stack as Prometheus; its configuration is templated at startup so ntfy topic names stay out of the committed file.

**Scrape topology**

Scrape jobs, textfile metrics, alert rules and Alertmanager routing are listed in [Monitoring](wiki/Monitoring.md); this document keeps only the reasoning behind them.

---

## Aether: a weather frontend, not a new integration

Aether (`weather.home`) is a Flask console showing Netatmo, Tado, and Shelly readings plus an Open-Meteo forecast — a calmer, glanceable alternative to a Grafana dashboard for a specific everyday question ("do I need a jacket").

**Why not Home Assistant?**

The obvious way to get a nice weather UI is Home Assistant. It was rejected because Netatmo, Tado, and Shelly are already integrated once each, via their Prometheus exporters. Adding Home Assistant would mean re-integrating all three devices a second time — a second OAuth flow, a second polling schedule, a second place credentials can go stale. That is integration work with no new capability behind it. Aether queries the Prometheus HTTP API directly and stores nothing itself; it is a display, not a second source of truth.

**Sensors are config, not code**

Every tile in `sensors.yaml` is a PromQL expression plus a label. Adding a sensor or a room is a YAML block, not a Python change or a rebuild — the same "boring, auditable" bias as everywhere else in this repo. See `mnemosyne/stacks/aether/README.md` for the full catalogue format.

**Scope: Home only.** Sensors on the remote network are deliberately excluded from `sensors.yaml` — Aether may be shared or shown to others, and that data stays private.

**Local-first, with one deliberate exception**

The Netatmo/Tado tiles depend on those vendors' cloud APIs (via their existing exporters) — an existing tether, not a new one. The optional radar map is the only genuinely new external dependency: it is lazy-loaded (nothing fetched until a user clicks "Show radar"), but while open it streams tiles from OpenStreetMap and either DWD or RainViewer, which — like any web map — can leak the client's IP. This is accepted as a scoped, opt-in trade-off rather than built as a blocking requirement; a fully local path (self-hosted map tiles + local RADOLAN processing) remains possible later if the trade-off stops being acceptable.

**Forecast coordinates are a privacy boundary, not a config detail**

The Open-Meteo forecast needs a latitude/longitude, set in `sensors.yaml` under `settings.location`. Town-centre coordinates are used deliberately, not the exact address, since a forecast is identical across a town. That precision is also why `export_public.py` publishes `sensors.yaml` unredacted: town-centre coordinates are accepted in the public mirror, a real address is not.

---

## Carousel: a deterministic PDF pipeline, not a browser renderer

Carousel (`carousel.home`) turns a Markdown post into ready-to-upload Instagram carousel slides (1080x1440 PNGs) plus matching alt text. It was built for independent use by a blind author with VoiceOver on iOS.

**Why WeasyPrint instead of a headless browser?**

The obvious way to turn styled text into an image is a browser engine — Playwright or Puppeteer rendering HTML to a screenshot. That was rejected for two reasons. First, text overflow: a browser viewport has to be measured and iterated against to guarantee text fits a fixed-size frame, which is exactly the kind of fragile, stateful process this repo's guiding principle warns against. WeasyPrint instead paginates Markdown-derived HTML/CSS into a PDF against a fixed page size — text overflow is impossible by construction, not guarded against. Second, weight: a headless browser is a heavy dependency to run on a Raspberry Pi for a single-user tool; WeasyPrint plus `pdftoppm` is not.

**Accessibility as a design constraint, not an add-on**

The frontend is semantic HTML with native form elements and no JavaScript, so VoiceOver can drive the whole workflow without workarounds. This ruled out any approach that would have depended on canvas/JS rendering (client-side preview, drag-and-drop template editing) for the main tool — the offline `tools/template-editor.html` design tool is deliberately kept separate from the authoring flow for this reason.

**Templates are config, not code**

Each visual design lives in `templates_ig/<id>/` as a `template.json` plus source artwork — the same "config, not code" pattern used for Aether's `sensors.yaml`. Adding a template is dropping in a folder, not touching `app/renderer.py`.

---

## Jellyfin: direct play on the Pi, no transcoding

Jellyfin (`jellyfin.home`) serves the series and films ripped from my own DVDs to the TVs in the home and the remote network, the phone and an Apple TV.

**Why Jellyfin?**

Plex has the more polished clients, but every login goes through a plex.tv account, and since 2025 streaming outside the home network needs a paid pass — the remote network and the phone are exactly that. Emby is closed source with no advantage over Jellyfin. Kodi on a file share needs no server at all, but has no watch state shared across devices and no usable Apple TV client.

**Why on Mnemosyne, and why without transcoding?**

The Pi 5 has no hardware video encoder, and Jellyfin has deprecated hardware acceleration on the Raspberry Pi; a software transcode saturates all four cores. So the files are made direct-playable when they are ripped (H.264 or HEVC 8-bit, text subtitles or none), transcoding is switched off, and a CPU limit on the container caps the damage if one happens anyway. A second Pi next to the TV was rejected: same SoC, plus one more server to run. Daidalos (Intel Quick Sync) is where the server moves once transcoding becomes necessary; not before, because that would put a service in daily use on the learning cluster.

**The library is not backed up**

The media disk holds nothing that cannot be ripped again from the discs, so it is neither archived nor SMART-polled: losing it costs time, not data. Jellyfin's config (users, watch state, metadata) is backed up every night.

---

## Backup philosophy

The backup strategy follows the 3-2-1 rule: three copies, two media types, one offsite. The local layer is a shell script (`backup-services.sh`) with explicit steps, colored output, and a step counter — not a black box. The offsite layer is restic, run as its own systemd unit.

Databases are dumped (`mariadb-dump`, `pg_dumpall`, `sqlite3 .backup`), never tarred live. Unchanged services are skipped and leave a `.SKIPPED` marker that points at the last real archive; a skip chain is capped below the retention window so a marker can never point at an archive that has already been deleted. An archive that is empty counts as a failure, not as a success.

The workstations are not backed up; they are kept free of unique data instead. Their home directories are mostly caches and app data, and what matters already lives on a server (Nextcloud, Syncthing, Gitea; the slicer presets as linked dotfiles in this repo). A backup client on each workstation would add credentials, a timer and monitoring on machines that are often switched off, to protect a few small files that are copied by hand instead ([Backup strategy](wiki/Backup-Strategy.md)).

Restore procedures are documented in the Runbook. A backup that has never been restored is not a backup.

**Offsite: Hetzner Storage Box, not a general-purpose cloud**

The offsite copy exists to survive a scenario the local backup disk cannot: theft, fire, or any event that takes Mnemosyne and the backup HDD out simultaneously, since both live in the same room. A Storage Box was chosen over Backblaze B2 or a consumer cloud drive for three reasons: it is billed flat per TB rather than per API call or egress; it speaks plain SFTP, so the backup tool needs no vendor SDK or OAuth flow, only an SSH key; and it is hosted in Germany/Finland, which matters for the same data-sovereignty reasoning that rules out cloud dependency elsewhere in this document.

**Why restic, not `rclone sync`**

The first offsite design (until July 2026) ran `rclone sync` through an `rclone crypt` remote. It was replaced for three reasons:

- *Deduplication.* Every night's archives land in a new dated directory, so to rclone each re-archived service is a new file and is uploaded in full. restic deduplicates at chunk level: consecutive nights of a near-identical `nextcloud-data.tar` cost a few hundred megabytes, not the whole archive.
- *History independent of local retention.* `rclone sync` mirrored the local retention window, so offsite never held more history than the backup drive itself. restic keeps 7 daily, 4 weekly and 6 monthly snapshots; shared blocks make the older ones cheap.
- *Visibility.* The rclone step depended on an SSH config alias that root's context never reads, and failed for three nights without anyone noticing inside the local backup's output.

restic encrypts client-side, so a compromised Hetzner account (or a subpoena, or a misconfigured access grant) exposes only ciphertext. The trade-off is that the repository password becomes a second single point of failure alongside the backup itself: lose it, and the offsite copy is unrecoverable even with full SSH access to the Storage Box. It must therefore exist outside Mnemosyne — in Vaultwarden and as an offline copy.

**Why offsite is a separate unit, not a step inside `backup-services.sh`**

An offsite upload is slow, network-bound and fails for reasons that have nothing to do with the local backup. As an inline step it blocked the local run and its failures disappeared in the same log. Now `backup-services.sh` only triggers `restic-offsite.service` (`systemctl start --no-block`) after a clean run and never ships a run that had errors. The unit has its own exit codes, its own metrics, its own Healthchecks.io check, and a 06:00 fallback timer for nights when the trigger is missed. Heavy work — `prune` and a `check` that re-reads 2 % of the data from the Storage Box — runs weekly in `restic-maintenance.service`. Backup and maintenance share one lock file, so they wait for or skip each other instead of systemd killing one of them.

**Why systemd records the outcome, not only the script**

A script that reports its own health can only report failures it survives long enough to see. A missing executable bit (`203/EXEC`), a timeout or an OOM kill leave the script's metrics frozen at the last success. Each restic unit therefore runs `restic-unit-metrics.sh` from `ExecStopPost=`, which writes what systemd saw into a separate `.prom` file — the one vantage point the failure cannot blind.

---

## Viessmann heating integration: Optolink over Vitoconnect

The VITOLA 200 oil boiler (2003, Vitotronic 200 KW2) is integrated via a USB Optolink adapter on a dedicated third Pi — Hephaestus (Pi 3B+).

**Why not Vitoconnect OPTO2?**

Vitoconnect is Viessmann's official cloud gateway. It was rejected on three grounds: it requires a mandatory cloud dependency (all data routes through Viessmann servers), it costs ~200 € for hardware that is older than this boiler, and it is not guaranteed to support the KW2 protocol at all.

The Optolink approach is fully local. No cloud, no subscription, no external dependency. All data stays on the local network.

**Why a dedicated host?**

The USB Optolink adapter must be physically plugged into the boiler's infrared port in the basement. Running a cable to Mnemosyne upstairs was not feasible. A Pi 3B+ is sufficient for the workload: vcontrold daemon, a Prometheus textfile exporter cron job, and a Flask control API. Hephaestus is deliberately minimal — no Docker stack complexity beyond Node Exporter.

**Read-only by default**

The control API (`viessmann-api.service`) is designed to be disabled when not actively needed. Monitoring via the Prometheus textfile collector runs independently of the API and is always active. The separation is intentional: observability should never depend on write-access infrastructure.

The API, which backed a Grafana panel for setting heating values, is currently disabled because writing values to the boiler produced errors. Its `viessmann.home` Caddy sites are commented out. Monitoring kept running unchanged.

**KW protocol constraints**

The Vitotronic 200 KW2 uses the older KW serial protocol — not the bidirectional P protocol of newer Viessmann controllers. Each data point is queried sequentially. A full exporter run takes ~30 seconds. The scrape interval in Prometheus is set to 60s accordingly. Write commands use a threading lock and retry logic to prevent conflicts with the exporter cron.

**Heating curve adjustment over direct control**

The integration deliberately avoids direct mode switching (Betriebsart) in normal operation. The KW2 state machine does not always respond predictably to remote mode changes — the heating circuit pump may not start without a reset cycle. Neigung and Niveau adjustments are safe to make remotely because they are passive register values that the KW2 reads on its next cycle, with no state transition required.
