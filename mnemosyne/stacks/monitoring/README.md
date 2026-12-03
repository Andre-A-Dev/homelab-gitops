# monitoring

Central observability stack for the homelab. Runs on Mnemosyne and scrapes
metrics from all nodes and services across the network.

This README covers the stack itself: containers, volumes, config mechanics and
startup. Scrape jobs, textfile metrics, alert rules, Alertmanager routing and
dashboards are documented in
[`wiki/Monitoring.md`](../../../wiki/Monitoring.md).

## Services

| Container | Image | Port | Role |
|---|---|---|---|
| `prometheus` | `prom/prometheus` | 9090 (`127.0.0.1`) | TSDB, rule evaluation |
| `alertmanager` | `prom/alertmanager` | 9093 (`127.0.0.1`) | Alert routing → ntfy.sh, Healthchecks.io |
| `grafana` | `grafana/grafana` | 3000 | Dashboards |
| `loki` | `grafana/loki` | 3100 | Log storage |
| `alloy` | `grafana/alloy` | 12345 | Ships container logs and the journal to Loki |
| `node-exporter` | `prom/node-exporter` | 9100 (`127.0.0.1`) | Mnemosyne host metrics + textfile |
| `cadvisor` | `ghcr.io/google/cadvisor` | 8080 | Docker container metrics |
| `blackbox-exporter` | `prom/blackbox-exporter` | 9115 (`127.0.0.1`) | HTTP uptime probes |
| `nextcloud-exporter` | `xperimental/nextcloud-exporter` | 9205 | Nextcloud metrics |
| `netatmo-exporter` | `ghcr.io/xperimental/netatmo-exporter` | 9210 | Netatmo weather station |
| `tado-exporter` | `adventuresintech/tado-prometheus-exporter` | 9100 | Tado thermostat |
| `fritz-exporter` | `pdreker/fritz_exporter` | 9787 (`127.0.0.1`) | FritzBox TR-064 (home) |
| `fritz-exporter-lua` | `sberk42/fritzbox_exporter` | 9042 (`127.0.0.1`) | FritzBox DECT + CPU/temp via Lua (home) |
| `shelly-exporter` | local build | 9117 (`127.0.0.1`) | Shelly plugs + H&T sensors |
| `prusa-exporter` | local build | 9118 | Prusa MK4S (Pygmalion) via PrusaLink |
| `meross-exporter` | local build | 9114 (all interfaces) | Meross smart plugs; `inactive` profile |
| `midea-exporter` | local build | 9116 (all interfaces) | Midea air conditioner; `seasonal` profile |

Ports marked `127.0.0.1` are published on the host's loopback for `curl`
while debugging; the others are reachable only inside the Docker networks.
Prometheus scrapes every container by name.

`hue-exporter` sits behind the `inactive` profile and has no scrape job.

Prometheus, Alertmanager, Grafana, Alloy and the Nextcloud Exporter are on both
the `monitoring` and `caddy_proxy` networks so Caddy can reverse-proxy them at
`*.home`.

## Alertmanager config

`alertmanager.yml.tmpl` is a template, not valid YAML on its own. The
container entrypoint runs `sed` to substitute five `NTFY_*_TOPIC` placeholders
(ntfy.sh topics) and two `HC_*_UUID` placeholders (Healthchecks.io checks)
with the values from the environment, then writes the result to
`/tmp/alertmanager.yml` before starting the daemon. Topic names and check
UUIDs are secrets — they live in `.env` and are never committed.

## Alert rule files

- `prometheus/alerts.yml`, `prometheus/backup-alerts.yml`,
  `prometheus/appliance-alerts.yml` — committed. The whole `prometheus/`
  directory is mounted read-only as `/etc/prometheus/config/`, so a changed
  file is visible at once and `/-/reload` reads it; the deploy handler
  reloads instead of recreating `prometheus` (`RELOAD` in `deploy_plan.py`).
  A change to `docker-compose.yml` in the same push still recreates it.
- `pump-alerts.yml` — **managed externally, not in this repo**. Deployed by
  `mnemosyne/scripts/pump-alerts-deploy.sh` from a separate private Gitea repo
  (`pump_alerts`) to `/mnt/codex/prometheus-rules/`, mounted as
  `/etc/prometheus/external/` and loaded via
  `rule_files: /etc/prometheus/external/*.yml`.
  Kept outside the checkout so the deploy does not dirty the server's working
  tree. If the directory is empty (fresh host, restore), Prometheus runs
  without pump rules until the next deploy; run `pump-alerts-deploy.sh` once
  by hand.

## Grafana

Grafana depends on Prometheus via `condition: service_healthy` — it will not
start until Prometheus passes its health check.

Only datasources are provisioned (`grafana/provisioning/datasources/`: Loki
and Alertmanager). Dashboards live in Grafana's database;
`grafana/dashboards/*.json` are exports. To export the live dashboards back to
the repo: [RUNBOOK.md](../../../RUNBOOK.md#export-grafana-dashboards).

Data volume: `/mnt/codex/grafana` (persists across container restarts and
recreates).

## Persistent volumes

| Container | Host path | Contents |
|---|---|---|
| `prometheus` | `/mnt/codex/prometheus` | TSDB, 365 days or 100 GB, whichever comes first (`storage.tsdb.retention` in `prometheus.yml`); not backed up |
| `alertmanager` | `/mnt/codex/alertmanager` | Alert state |
| `grafana` | `/mnt/codex/grafana` | Dashboards, users, datasource config |
| `loki` | `/mnt/codex/loki` | Log store |
| `alloy` | `/mnt/codex/alloy` | Alloy data directory |
| `netatmo-exporter` | `/mnt/codex/netatmo-exporter` | OAuth token cache |
| `tado-exporter` | `/mnt/codex/tado-exporter` | Auth token cache |
| `midea-exporter` | `/mnt/codex/midea-exporter` | Device credentials cache |

## Custom exporters

Each has its own subdirectory and README:

-  [`shelly_exporter/`](shelly_exporter/README.md) — Shelly plugs, H&T Gen3,
  BLU H&T
- [`prusa_exporter/`](prusa_exporter/README.md) — Prusa MK4S via PrusaLink
- [`midea_exporter/`](midea_exporter/README.md) — Midea/Comfee air
  conditioner (LAN); `seasonal` profile
- [`meross_exporter/`](meross_exporter/README.md) — Meross smart plugs (cloud
  API); `inactive` profile

## Startup

```bash
cd mnemosyne/stacks/monitoring
docker compose up -d
```

Grafana will not serve until Prometheus is healthy. When its profile is
active, the `meross-exporter` health check has a 60 s start period to allow
device discovery to complete.
