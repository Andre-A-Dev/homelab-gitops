# Monitoring

Prometheus scrapes metrics from all hosts and exporters, Grafana visualizes them, Alloy ships logs to Loki, and Alertmanager routes firing alerts to ntfy and to the dead man's switch on Healthchecks.io. The central components run in the `monitoring` stack on Mnemosyne. This page is the reference for scrape jobs, textfile metrics, alert rules, routing and dashboards; containers, volumes and startup of the stack are in `mnemosyne/stacks/monitoring/README.md`.

---

## Components

| Component | Role | Access |
|---|---|---|
| Prometheus | Metrics storage, rule evaluation | `prometheus.home` (read-only), `127.0.0.1:9090` |
| Alertmanager | Routes alerts to ntfy and Healthchecks.io | `alertmanager.home` (read-only), `127.0.0.1:9093` |
| Grafana | Dashboards | `grafana.home` |
| Loki | Log storage | internal only (`loki:3100`) |
| Alloy | Ships container logs and the systemd journal to Loki | `alloy.home` |

All containers of the stack share the `monitoring` network. Prometheus, Alertmanager, Grafana, Alloy and the Nextcloud Exporter also join `caddy_proxy`.

---

## Scrape jobs

Source: `mnemosyne/stacks/monitoring/prometheus/prometheus.yml`. Default interval 15 s. Host targets carry a `hostname` label that becomes `instance`.

| Job | Targets | Interval | Notes |
|---|---|---|---|
| `prometheus` | `localhost:9090` | 15 s | Self-scrape |
| `alertmanager` | `alertmanager:9093` | 15 s | |
| `node-exporter` | Mnemosyne (container), Boreas, Hephaestus, Daidalos, Eos, AstraeusNX, Proteus (LAN), Zephyros, Pandora (Tailscale) | 15 s | Node Exporter, plus the textfile metrics below |
| `smartctl` | Mnemosyne (native service, via the Docker gateway), Daidalos | 60 s | Disk health |
| `cadvisor` | `cadvisor:8080` | 15 s | Container metrics |
| `nextcloud` | `nextcloud-exporter:9205` | 15 s | |
| `netatmo` | `netatmo-exporter:9210` | 1 min | Netatmo API is rate-limited |
| `tado` | `tado-exporter:9100` | 1 min | |
| `pihole` | Boreas (LAN), Zephyros (Tailscale), port `9666` | 30 s | Pi-hole Exporter, systemd on both hosts |
| `blackbox-external` | `https://cloud.<domain>` | 15 s | TLS via Let's Encrypt |
| `blackbox-internal` | vault, git, grafana, prometheus, calibre, kosync, syncthing, immich, romm, jellyfin `.home` | 15 s | TLS via the Caddy internal CA |
| `windows` | AstraeusNX (Windows boot), a second Windows PC (`DESKTOP-6T07J1G`), port `9182` | 15 s | Windows Exporter |
| `fritzbox` | `fritz-exporter:9787` (home), Zephyros `:9787` (remote) | 60 s | TR-064 |
| `fritzbox-lua` | `fritz-exporter-lua:9042` (home), Zephyros `:9042` (remote) | 60 s | DECT and system metrics via the Lua API |
| `gitea` | `gitea:3000` | 15 s | Built-in `/metrics` |
| `shelly` | `shelly-exporter:9117` | 30 s | Plugs, H&T and BLU sensors |
| `wakapi` | `wakapi:3000`, path `/api/metrics` | 15 s | Bearer auth from a `credentials_file` |
| `prusa` | `prusa-exporter:9118` | 30 s | Pygmalion via PrusaLink |
| `galatea` | `galatea:8000` | 30 s | Galatea's own counters |

Commented out in `prometheus.yml`: `meross` (exporter under the `inactive` profile) and `midea` (exporter under the `seasonal` profile). There is no service discovery; a new target is a new job, see [Adding a new scrape target](#adding-a-new-scrape-target).

---

## Textfile collector pattern

For metrics that cannot be scraped live, shell scripts write `.prom` files to `/var/lib/node_exporter/textfile_collector/`. Node Exporter picks them up on the next scrape without any additional process running.

All scripts write atomically: output goes to a `.tmp` file first, then `mv` replaces the target in one operation so Node Exporter never reads a partially written file.

| File | Host | Writer | Trigger |
|---|---|---|---|
| `backup.prom` | Mnemosyne | `backup-services.sh` | `backup-services.timer`, 02:00 |
| `backup_services_unit.prom` | Mnemosyne | `restic-unit-metrics.sh` (`ExecStopPost=` of `backup-services.service`) | After each run |
| `backup_verify.prom` | Mnemosyne | `verify-backup.sh` | `verify-backup.timer`, 04:00 |
| `restic_offsite.prom` | Mnemosyne | `restic-offsite.sh` | After a clean local backup, fallback timer 06:00 |
| `restic_maintenance.prom` | Mnemosyne | `restic-maintenance.sh` | Sundays 05:00 |
| `restic_offsite_unit.prom`, `restic_maintenance_unit.prom` | Mnemosyne | `restic-unit-metrics.sh` (`ExecStopPost=`) | After each run |
| `container_updates.prom` | Mnemosyne | `container-update-metrics.sh` | systemd timer, every 24 h |
| `deploy.prom` | Mnemosyne | `deploy-handler.sh` | Each deploy (not a noop) |
| `dyndns.prom` | Mnemosyne | `dyndns-metrics.sh` | `dyndns-metrics.timer`, every 5 min |
| `fan.prom` | Mnemosyne | `fan-metrics.sh` | systemd timer, every 30 s |
| `rack_display.prom` | Mnemosyne | Rack display client (`rack-display-client.service`) | While the client runs |
| `tailscale.prom` | Mnemosyne | `tailscale-metrics.sh` | Root cron, every 30 s |
| `system_update.prom` | Every server, Pandora | `system-update` | Each run (monthly window; Pandora on demand) |
| `apt.prom` | Every server | `apt_info.py` from `prometheus-node-exporter-collectors` (`shared/README.md`) | `prometheus-node-exporter-apt.timer`, every 15 min |
| `viessmann.prom` | Hephaestus | `viessmann-exporter.sh` | Root cron, every minute |
| `desk_display.prom` | Eos | Desk client | Every 60 s |
| `network_quality.prom` | The host running the test | `network-quality.sh` | By hand |
| `network_health.prom` | Every server | `network-health` (`shared/README.md`) | `network-health.timer`, every 5 min |
| `gitea_pull.prom` | Boreas, Hephaestus, Zephyros, Daidalos, Eos | `gitea-pull.sh` (`shared/README.md`) | User cron, every 15 min |

Daidalos and Eos run the Debian `prometheus-node-exporter` package, which reads `/var/lib/prometheus/node-exporter` instead.

### Container update metrics

`container-update-metrics.sh` uses `skopeo` to fetch the manifest digest from the registry without downloading layers, then compares it against the locally running image digest. Emits:

```
container_image_update_available{container="...",image="...",compose_path="...",local_digest="sha256:..."} 0|1
container_image_check_status{...}  # 0=up_to_date 1=update_available 2=local_build 3=error
container_update_check_timestamp_seconds
container_update_check_duration_seconds
```

Dependency: `sudo apt install skopeo`

### Fan metrics (Mnemosyne only)

The Pi 5 pwm-fan driver exposes a 0–4 level, not RPM (no tachometer). The script reads from `/sys/class/thermal/` and emits `node_fan_level`, `node_fan_level_ratio`, and `node_cpu_temperature_celsius`.

```bash
# Check current values
cat /var/lib/node_exporter/textfile_collector/fan.prom
```

---

## Adding a new scrape target

1. Add a job to `mnemosyne/stacks/monitoring/prometheus/prometheus.yml`:

```yaml
- job_name: "my-service"
  static_configs:
    - targets: ["container-name:port"]
      labels:
        hostname: "mnemosyne"
  relabel_configs:
    - source_labels: [hostname]
      target_label: instance
```

2. If the exporter runs in a Docker container on Mnemosyne, add it to the `monitoring` network in its `docker-compose.yml`. Prometheus resolves container names via the shared network — no IP address needed.

3. Commit and push. The deploy handler reloads `prometheus` (and runs `up -d` for new exporter containers; a changed `docker-compose.yml` of `monitoring` recreates `prometheus` instead). The `prometheus/` directory with `prometheus.yml` and the alert files is one directory mount, so `/-/reload` sees the new file despite git's inode swap (see [[Caddy]], "Why a recreate"). A rejected config keeps the old one running. By hand:

```bash
curl -sS --fail-with-body -X POST http://127.0.0.1:9090/-/reload
```

4. Verify the target is scraped:

```bash
curl -s http://localhost:9090/api/v1/targets \
  | python3 -c "
import sys, json
data = json.load(sys.stdin)
for t in data['data']['activeTargets']:
    print(t['labels'].get('job'), t['labels'].get('instance'), t['health'])
"
```

---

## Dashboards

Dashboard JSON files are versioned in `mnemosyne/stacks/monitoring/grafana/dashboards/`. The file name is the dashboard title, `NN_NN_Title`: the first number is the Grafana folder (01 Homelab, 02 Smart Home, 03 Collectors, 04 Remote), the second the position in it.

| File | Dashboard |
|---|---|
| `01_01_Homelab_Overview` | Overview of all hosts and services |
| `01_02_Backup_Offsite` | Local backup, verification and restic offsite runs |
| `01_03_Node_Exporter` | Per-host system metrics |
| `01_04_Pi_hole` | Pi-hole DNS stats (Boreas + Zephyros) |
| `01_05_Prometheus` | Prometheus self-monitoring |
| `01_06_Tailscale` | Tailscale connection status |
| `01_07_Prusa_MK4S` | Prusa MK4S: state, temps, job progress |
| `01_08_Gitea` | Gitea repository metrics |
| `02_01_Heizung` | Combined climate + heating overview |
| `02_02_Tado` | Tado heating |
| `02_03_Netatmo` | Netatmo weather station |
| `02_04_Viessmann` | Viessmann boiler; its control panels need the Viessmann API, which is disabled |
| `02_05_Pumpe_Keller` | Cellar drainage pump power + alerts |
| `03_01_Shelly_Devices` | Shelly plugs and sensors |
| `03_02_Windows_PCs` | Windows system metrics (AstraeusNX, second Windows PC) |
| `03_03_FritzExporter_-_Home` | FritzBox network metrics, home network |
| `03_04_Midea_Portasplit` | Midea Portasplit air conditioner (seasonal) |
| `03_XX_Meross` | Meross plugs; the exporter is inactive, so it shows no data |
| `04_01_FritzExporter_-_Remote` | FritzBox network metrics, remote network |
| `04_02_FritzBox_System__DECT_-_Remote` | FritzBox system, WLAN and DECT devices, remote network |
| `04_03_Netatmo_Ext` | Netatmo extended view |

### Exporting dashboards

`export-grafana-dashboards.sh` fetches all dashboards in schema v2 via the `/apis/dashboard.grafana.app/` API (reads `GF_SECURITY_ADMIN_PASSWORD` from the monitoring `.env`) and writes them as JSON to `~/grafana-export/` on Mnemosyne, outside the deploy checkout. They reach the repo through a workstation: [RUNBOOK.md](../RUNBOOK.md#export-grafana-dashboards).

> Dashboards are not provisioned: Grafana provisions only the Loki and Alertmanager datasources (`grafana/provisioning/datasources/`). The live Grafana is authoritative; the JSON files are exports.

---

## Alert rules

82 rules in 17 groups, all evaluated by Prometheus. The rule names, expressions and thresholds live only in the rule files.

| File | Group | Covers | Rules |
|---|---|---|---|
| `alerts.yml` | `meta` | `Watchdog` (dead man's switch), failing Alertmanager notifications | 2 |
| `alerts.yml` | `system` | Disk space (root, `/mnt/codex`, `/mnt/vault`), memory, CPU, `NodeDown`, `ExporterDown`, missing data mounts | 9 |
| `alerts.yml` | `system-update` | Update overdue or failed, failed units, reboot pending, `UpdateWindowToday` reminder | 5 |
| `alerts.yml` | `pull-deploy` | Pull-deploy hosts: no successful `git pull` for an hour, checkout with local commits or edits | 2 |
| `alerts.yml` | `uptime` | Blackbox probes: `ServiceDown`, slow responses | 2 |
| `alerts.yml` | `dyndns` | Public A record at deSEC differs from the FritzBox WAN IPv4, an AAAA record exists, the check itself fails | 3 |
| `alerts.yml` | `containers` | Docker healthcheck failing for 15 minutes (`ContainerUnhealthy`) | 1 |
| `alerts.yml` | `pihole` | Pi-hole Exporter without data, high block rate | 2 |
| `alerts.yml` | `netatmo` | Netatmo Exporter without data | 1 |
| `alerts.yml` | `disk-health` | SMART and NVMe health, disk temperatures, smartctl Exporter and coverage | 18 |
| `alerts.yml` | `rack-display` | Rack display client down or stale | 2 |
| `alerts.yml` | `desk-display` | Eos desk client not writing its metrics, unless the panel is switched off on purpose | 1 |
| `alerts.yml` | `network-health` | Every server: ping loss toward the gateway or the internet, failing DNS lookups (Pi-hole, system resolver), `network-health` not running | 3 |
| `backup-alerts.yml` | `backup` | Local backup, verification, restic offsite and maintenance, their units, backup disk space | 22 |
| `backup-alerts.yml` | `textfile` | Stale `.prom` files, textfile collector errors | 2 |
| `appliance-alerts.yml` | `appliance` | Washing machine or dryer finished (household push) | 2 |
| `external/pump-alerts.yml` | `pump` | Cellar drainage pump on its Shelly plug | 5 |

`NodeDown` covers the `node-exporter` and `windows` jobs, `ExporterDown` every other job except `smartctl`, which has its own `SmartctlExporterDown`. Targets labelled `ephemeral="true"` are excluded from both.

Check that every rule loaded and evaluates:

```bash
curl -s localhost:9090/api/v1/rules | python3 -c "import sys,json; [print(g['name'], r['name'], r['health']) for g in json.load(sys.stdin)['data']['groups'] for r in g['rules']]"
```

### Pump alerts

The pump rules live in the separate `pump_alerts` repo, so the household can change them without touching this one. `pump-alerts-deploy.sh` validates and deploys them to `/mnt/codex/prometheus-rules/`, which Prometheus mounts as a directory and loads as `external/*.yml`. They query the Shelly metrics of the plug `device="Pumpe-Keller"` and carry the label `device="pump"`, which routes them to the pump topics.

---

## Alertmanager

Source: `mnemosyne/stacks/monitoring/alertmanager/alertmanager.yml.tmpl`.

### Routing

The first matching route wins. Default: `mnemosyne-warning`, grouped by `alertname`, repeat 4 h.

```
Alert fires
│
├── alertname="Watchdog"             → deadmans-switch (Healthchecks.io), every minute; must stay the first route
├── NodeDown | ExporterDown          → mnemosyne-warning, repeat 7 d
│   └── severity="critical"          → mnemosyne-critical
├── SystemUpdate.* | RebootPending   → mnemosyne-warning, repeat 24 h
├── ServiceDown for Nextcloud        → mnemosyne-critical, muted in the backup window
├── device="pump"                    → pump-warning, repeat 4 h
│   └── severity="critical"          → pump-critical, repeat 1 h
├── UpdateWindowToday                → mnemosyne-reminder, repeat 24 h, no resolved message
├── notify="appliance"               → appliance, grouped per device
├── severity="critical"              → mnemosyne-critical, repeat 1 h
└── everything else                  → mnemosyne-warning, repeat 4 h
```

### Receivers

| Receiver | Target | Variable in `.env` |
|---|---|---|
| `deadmans-switch` | Healthchecks.io: one check for the homelab, one for the household (notifies the pump topic) | `HC_MNEMOSYNE`, `HC_PUMP` |
| `mnemosyne-critical` | ntfy | `NTFY_MNEMOSYNE_CRITICAL` |
| `mnemosyne-warning` | ntfy | `NTFY_MNEMOSYNE_WARNING` |
| `mnemosyne-reminder` | ntfy, same topic as `mnemosyne-warning`, no resolved message | `NTFY_MNEMOSYNE_WARNING` |
| `pump-critical` | ntfy (household) | `NTFY_PUMP_CRITICAL` |
| `pump-warning` | ntfy (household) | `NTFY_PUMP_WARNING` |
| `appliance` | ntfy (household), summary as title | `NTFY_APPLIANCE` |

Topic names and check UUIDs are injected at container startup: `sed` rewrites the template into `/tmp/alertmanager.yml`. They never appear in the committed file.

### Inhibition rules

- **Critical suppresses warning** for the same `alertname` — avoids double notifications at different severities.
- **`NodeDown` suppresses `ExporterDown` and `SmartctlExporterDown`** for the same `instance` — a dead host is reported once, not once per exporter. `ServiceDown` is not included: its `instance` is a URL.

### Mute windows

| Window | Schedule | Suppresses |
|---|---|---|
| `backup-window` | Daily 02:00–03:30, Europe/Berlin | `ServiceDown` for Nextcloud (maintenance mode during the nightly backup) |

---

## Useful commands

```bash
# Check all scrape target health
curl -s http://localhost:9090/api/v1/targets \
  | python3 -c "
import sys, json
data = json.load(sys.stdin)
for t in data['data']['activeTargets']:
    print(t['labels'].get('job'), t['labels'].get('instance'), t['health'], t.get('lastError',''))
"

# Check firing alerts
curl -s http://localhost:9090/api/v1/alerts | python3 -m json.tool

# Apply a changed prometheus.yml or alert file by hand (directory mount: a reload reads the new file)
curl -sS --fail-with-body -X POST http://127.0.0.1:9090/-/reload

# Check Alertmanager firing alerts
curl -s http://localhost:9093/api/v2/alerts | python3 -m json.tool

# View active silences
curl -s http://localhost:9093/api/v2/silences | python3 -m json.tool

# Silence an alert via CLI
curl -s -X POST http://localhost:9093/api/v2/silences \
  -H "Content-Type: application/json" \
  -d '{
    "matchers": [{"name":"alertname","value":"ServiceDown","isRegex":false}],
    "startsAt": "2026-01-01T00:00:00Z",
    "endsAt": "2026-01-01T04:00:00Z",
    "createdBy": "admin",
    "comment": "planned maintenance"
  }'

# Verify textfile collector output
ls -lh /var/lib/node_exporter/textfile_collector/
cat /var/lib/node_exporter/textfile_collector/fan.prom
cat /var/lib/node_exporter/textfile_collector/backup.prom

# Grafana logs
cd ~/stacks/monitoring && docker compose logs grafana --tail 30

# Prometheus storage usage
curl -s http://localhost:9090/api/v1/status/tsdb | python3 -m json.tool
```

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Target shows `down` in Prometheus | Exporter not running or wrong port | Check container logs; verify port in `prometheus.yml` |
| Target shows `down` for remote host | Network unreachable (Tailscale for Zephyros) | `tailscale ping <ip>` from Mnemosyne |
| `connection refused` for container target | Container not on `monitoring` network | Add `monitoring` network to the exporter's compose file |
| No alert fired despite condition met | `for:` duration not yet elapsed | Check pending alerts at `http://localhost:9090/api/v1/alerts` |
| Alert fires but no ntfy notification | Wrong topic name or Alertmanager misconfigured | `docker logs alertmanager --tail 30`; check template rendering |
| Alertmanager config rejected on start | `sed` template error | `docker logs alertmanager --tail 20` for parse error detail |
| Grafana shows no data after scrape change | Datasource query references old label | Update the panel query in Grafana UI |
| `fan.prom` stale | fan-metrics timer stopped | `systemctl status fan-metrics.timer` |
| `container_updates.prom` missing | `skopeo` not installed | `sudo apt install skopeo` |
