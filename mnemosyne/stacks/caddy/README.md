# caddy

Reverse proxy and TLS termination for all Mnemosyne services. Uses Caddy's
built-in ACME client for Let's Encrypt (public domains) and an internal CA
(`tls internal`) for `.home` LAN-only domains.

Joins the external `caddy_proxy` network like every proxied stack; it does
not create it. Create the network once before the first start
(`docker network create caddy_proxy`, see `../README.md`).

## TLS

| Domain pattern | Certificate source | Who needs to trust it |
|---|---|---|
| `*.<domain>` | Let's Encrypt (auto-renewed) | Everyone, already trusted |
| `*.home` | Caddy internal CA | LAN clients — import the CA cert manually |

The internal CA root certificate lives in
`/mnt/vault/caddy/data/caddy/pki/authorities/local/`. Import it on every
client that should trust `.home` domains: RUNBOOK "Import Caddy root
certificate on a new device".

## Reloading the Caddyfile

Caddy runs without `--watch`: it reads the Caddyfile on start and on
`caddy reload` only. **Git and editors that do atomic saves (VS Code, vim
with `backupcopy=no`) swap the inode on write**, and the running container
keeps seeing the old one, so `docker exec caddy caddy reload` reloads the old
config. The deploy handler recreates Caddy on every Caddyfile change; by
hand, use:

```bash
docker compose up -d --force-recreate caddy
```

`docker compose restart` would pick up the Caddyfile, but not changes to
`.env` or `docker-compose.yml`. Test and details: `wiki/Caddy.md`, "Why a
recreate".

## Route reference

Every `.home` site imports the `lan_only` snippet, which aborts connections
from outside the private ranges and Tailscale; CI fails on a site without it.

| Hostname | Upstream | Notes |
|---|---|---|
| `vault.home` | `vaultwarden:80` | Forwards `X-Real-IP` |
| `cloud.<domain>` | `nextcloud:80` | HSTS; CalDAV/CardDAV redirects at `/.well-known`; `/push/*` → `notify_push:7867` |
| `git.home` | `gitea:3000` | `/metrics` gets `403` (no token; Prometheus scrapes `gitea:3000` directly) |
| `syncthing.home` | `https://192.168.1.10:8384` | Proxied to host IP (Syncthing runs natively, not in Docker) |
| `calibre.home` | `calibre-web:8083` | |
| `kosync.home` | `kosync:3000` | |
| `grafana.home` | `grafana:3000` | |
| `prometheus.home` | `prometheus:9090` | Write requests to `/-/*` (lifecycle API: `/-/quit`, `/-/reload`) get `403` |
| `alertmanager.home` | `alertmanager:9093` | Read-only: anything but `GET`/`HEAD` gets `403` (no login of its own; blocks silences). Silence via SSH tunnel or `amtool` (RUNBOOK) |
| `viessmann.home` | `http://192.168.1.13:8081` | **Disabled** (commented out). Bearer token injected via `{env.VIESSMANN_API_TOKEN}` (from `.env`) |
| `blog.<domain>` | `ghost:2368` | **Disabled** (commented out) — service under the `inactive` profile. Public; Let's Encrypt |
| `ghostproxy.home` | `ghostproxy:5000` | **Disabled** (commented out) — stack under the `inactive` profile |
| `ghostwrite.home` | `ghostwrite:5000` | **Disabled** (commented out) — stack under the `inactive` profile |
| `homepage.home` | `homepage:3000` | **Disabled** (commented out) — stack under the `inactive` profile |
| `immich.home` | `immich-server:2283` | |
| `jobiris.home` | `jobiris-board:8042` | `flush_interval -1` for SSE streaming; `versions 1.1` |
| `wakapi.home` | `wakapi:3000` | |
| `weather.home` | `aether:8050` | |
| `alloy.home` | `alloy:12345` | |
| `carousel.home` | `carousel:5000` | |
| `rack.home` | `172.24.0.1:9120` | Rack display mirror, runs on the host under systemd |
| `galatea.home` | `galatea:8000` | Basic auth; Caddy injects `X-Galatea-Token` from `.env` |
| `romm.home` | `romm:8080` | RomM has its own login |
| `jellyfin.home` | `jellyfin:8096` | Jellyfin has its own login |
| `pihole.home`, `pihole-boreas.home` | `http://192.168.1.11:80` | Boreas Pi-hole; `pihole.home` is site-local (each network's DNS points it at its own Pi-hole) |
| `pihole-zephyros.home` | `http://100.y.y.y:8081` | Zephyros Pi-hole over Tailscale |
| `fritz-zephyros.home` | `https://100.y.y.y` | Remote FritzBox, handed to Zephyros' Caddy: both LANs use the same subnet, so the box is not routable from here |

## Non-obvious entries

**`viessmann.home`** — Caddy injects the Hephaestus API bearer token from
`{env.VIESSMANN_API_TOKEN}` so the token never appears in browser requests.
The env var is set in `.env` (see `.env.example`). The site is commented out
while the API is disabled (errors when writing values to the boiler); keeping
it closed means an accidental `systemctl start` on Hephaestus does not reopen
write access.

**`syncthing.home`** — proxied to the host IP (`192.168.1.10`) rather than a
container name because Syncthing runs natively on the host. The TLS cert on
Syncthing's side is self-signed, so `tls_insecure_skip_verify` is set.

**`jobiris.home`** — `flush_interval -1` disables Caddy's response buffering,
required for the server-sent events (SSE) stream the board UI uses. Without it
the browser never receives updates.

## Data

TLS certificates and ACME state are persisted at
`/mnt/vault/caddy/{data,config}`
so they survive container recreates. Losing this volume means re-issuing all
certificates — Let's Encrypt rate limits apply.
