#!/bin/bash
# Exports all Grafana dashboards as JSON files, in schema v2.
#
# Uses the dashboard.grafana.app API: the legacy /api/dashboards endpoints
# predate schema v2. Grafana converts a dashboard stored as v1 on read; if
# that conversion fails, the dashboard is written in its stored version and
# the script exits 1, so a file in the old format does not slip in unnoticed.

set -euo pipefail

# Read by Python, not sourced: Compose writes a literal $ as $$ in .env,
# which bash would expand to its PID.
ENV_FILE=/home/<user>/stacks/monitoring/.env

# Outside the repo checkout: the checkout on Mnemosyne is the deploy
# checkout and is never edited. Fetch the files from a workstation with scp
# (RUNBOOK "Export Grafana dashboards").
OUTPUT_DIR="$HOME/grafana-export"

mkdir -p "$OUTPUT_DIR"
# One fresh set per run: a dashboard deleted in Grafana must not linger here.
rm -f "$OUTPUT_DIR"/*.json

GRAFANA_URL="https://grafana.home" \
GRAFANA_USER="admin" \
ENV_FILE="$ENV_FILE" \
OUTPUT_DIR="$OUTPUT_DIR" \
python3 - <<'EOF'
import base64
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request



def env_value(path, key):
    """One value from a Compose .env file: quotes removed, $$ back to $
    (not in single quotes, which Compose takes literally)."""
    with open(path, encoding="utf-8") as f:
        for line in f:
            name, sep, value = line.strip().partition("=")
            if sep and name.strip() == key:
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] == "'":
                    return value[1:-1]  # single quotes: literal
                if len(value) >= 2 and value[0] == value[-1] == '"':
                    value = value[1:-1]
                return value.replace("$$", "$")
    sys.exit(f"export-grafana-dashboards: {key} not found in {path}")


API = os.environ["GRAFANA_URL"] + "/apis/dashboard.grafana.app/{}/namespaces/default/dashboards"
OUTPUT_DIR = os.environ["OUTPUT_DIR"]
PASSWORD = env_value(os.environ["ENV_FILE"], "GF_SECURITY_ADMIN_PASSWORD")
CREDENTIALS = f'{os.environ["GRAFANA_USER"]}:{PASSWORD}'
HEADERS = {
    "Authorization": "Basic " + base64.b64encode(CREDENTIALS.encode()).decode(),
    "Accept": "application/json",
}
# grafana.home has a certificate from Caddy's internal CA; like curl -k.
TLS = ssl.create_default_context()
TLS.check_hostname = False
TLS.verify_mode = ssl.CERT_NONE


def get(url):
    request = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(request, context=TLS, timeout=30) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        body = exc.read(300).decode(errors="replace")
        sys.exit(f"export-grafana-dashboards: HTTP {exc.code} for {url}: {body}")
    except urllib.error.URLError as exc:
        sys.exit(f"export-grafana-dashboards: {url}: {exc.reason}")


# The list returns whole dashboards, converted to v2, in pages.
items, token = [], None
while True:
    query = {"limit": "100"}
    if token:
        query["continue"] = token
    page = get(API.format("v2") + "?" + urllib.parse.urlencode(query))
    items += page.get("items", [])
    token = page.get("metadata", {}).get("continue")
    if not token:
        break

written, unconverted = {}, 0
for item in items:
    name = item["metadata"]["name"]
    conversion = item.get("status", {}).get("conversion", {})
    if conversion.get("failed"):
        stored = conversion.get("storedVersion")
        print(f"WARN {name}: conversion to v2 failed ({conversion.get('error')}), "
              f"writing the stored version {stored}", file=sys.stderr)
        item = get(API.format(stored) + "/" + urllib.parse.quote(name))
        unconverted += 1
    item.pop("status", None)

    title = item["spec"]["title"]
    filename = re.sub(r"[!:&]", "", title.replace(" ", "_").replace("/", "_"))
    if filename in written:
        sys.exit(f"export-grafana-dashboards: '{name}' and '{written[filename]}' "
                 f"both map to {filename}.json; rename one in Grafana")
    written[filename] = name
    with open(os.path.join(OUTPUT_DIR, filename + ".json"), "w", encoding="utf-8") as f:
        f.write(json.dumps(item, indent=2, ensure_ascii=False) + "\n")
    print(f"Exported: {title} ({item['apiVersion']})")

print(f"Done — {len(written)} dashboards exported to {OUTPUT_DIR}")
if unconverted:
    sys.exit(f"export-grafana-dashboards: {unconverted} dashboard(s) not in v2, see WARN above")
EOF
