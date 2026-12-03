#!/bin/bash
# Exports all Grafana dashboards as JSON files

source /home/<user>/stacks/monitoring/.env

GRAFANA_URL="https://grafana.home"
GRAFANA_USER="admin"
GRAFANA_PASS="${GF_SECURITY_ADMIN_PASSWORD}"
# Outside the repo checkout: the checkout on Mnemosyne is the deploy
# checkout and is never edited. Fetch the files from a workstation with scp
# (RUNBOOK "Export Grafana dashboards").
OUTPUT_DIR="$HOME/grafana-export"

mkdir -p "$OUTPUT_DIR"
# One fresh set per run: a dashboard deleted in Grafana must not linger here.
rm -f "$OUTPUT_DIR"/*.json

# Fetch all dashboard UIDs
DASHBOARDS=$(curl -sk "${GRAFANA_URL}/api/search?type=dash-db" \
  -u "${GRAFANA_USER}:${GRAFANA_PASS}" | \
  python3 -c "import sys,json; [print(d['uid']+'|'+d['title']) for d in json.load(sys.stdin)]")

while IFS='|' read -r uid title; do
  # Sanitize filename
  filename=$(echo "$title" | tr ' /' '_' | tr -d '!:&')
  
  curl -sk "${GRAFANA_URL}/api/dashboards/uid/${uid}" \
    -u "${GRAFANA_USER}:${GRAFANA_PASS}" | \
    python3 -c "import sys,json; d=json.load(sys.stdin); print(json.dumps(d['dashboard'], indent=2))" \
    > "${OUTPUT_DIR}/${filename}.json"
  
  echo "Exported: ${title}"
done <<< "$DASHBOARDS"

echo "Done — $(ls "$OUTPUT_DIR"/*.json | wc -l) dashboards exported to $OUTPUT_DIR"
