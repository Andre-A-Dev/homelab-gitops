#!/bin/bash
# dyndns-metrics.sh — public DNS records of the DynDNS name → Prometheus
# textfile collector.
#
# Asks deSEC's authoritative servers directly for the A and AAAA records
# that the FritzBox DynDNS update maintains. Prometheus compares the A record
# with the FritzBox WAN address (group `dyndns` in prometheus/alerts.yml).
# Not via Pi-hole: it answers with the LAN address, and Unbound on Boreas
# keeps deSEC's answers for up to an hour.
#
# On failure the previous file stays as it is and the script exits 1;
# DynDnsCheckFailing fires on the age of dyndns_last_success_timestamp_seconds.
#
#   dyndns-metrics.sh            write dyndns.prom (root, run by the timer)
#   dyndns-metrics.sh --print    print the metrics instead, write nothing

set -uo pipefail

NAME="yourdomain.dedyn.io"
SERVERS=(ns1.desec.io ns2.desec.org)   # the zone's NS records at deSEC
TEXTFILE_DIR="/var/lib/node_exporter/textfile_collector"
OUT="${TEXTFILE_DIR}/dyndns.prom"

usage() {
  echo "usage: dyndns-metrics.sh [--print]"
  echo "  (none)    write ${OUT} (root, run by dyndns-metrics.timer)"
  echo "  --print   print the metrics instead, write nothing"
}

PRINT=0
case "${1:-}" in
  "") ;;
  --print) PRINT=1 ;;
  -h|--help) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac

# query TYPE SERVER — print the record values, one per line. Fails when the
# server does not answer or answers with anything but NOERROR; NOERROR
# without records is a valid, empty answer (no AAAA).
query() {
  local type=$1 server=$2 out
  out=$(dig +norecurse +time=3 +tries=2 +noall +comments +answer \
        "$type" "$NAME" "@${server}") || return 1
  grep -q 'status: NOERROR' <<<"$out" || return 1
  awk -v t="$type" '!/^;/ && $4 == t { print $5 }' <<<"$out"
}

answered=""
for server in "${SERVERS[@]}"; do
  if a=$(query A "$server") && aaaa=$(query AAAA "$server"); then
    answered=$server
    break
  fi
  echo "dyndns-metrics: no valid answer from ${server}" >&2
done

if [[ -z "$answered" ]]; then
  echo "dyndns-metrics: no server answered — leaving ${OUT} as it is" >&2
  exit 1
fi

# Families without samples are left out: HELP/TYPE alone add nothing.
render() {
  local ip
  if [[ -n "$a$aaaa" ]]; then
    echo "# HELP dyndns_record_info Record of the DynDNS name at its authoritative server (always 1)"
    echo "# TYPE dyndns_record_info gauge"
    for ip in $a; do
      echo "dyndns_record_info{name=\"${NAME}\",type=\"A\",ip_address=\"${ip}\"} 1"
    done
    for ip in $aaaa; do
      echo "dyndns_record_info{name=\"${NAME}\",type=\"AAAA\",ip_address=\"${ip}\"} 1"
    done
  fi
  echo "# HELP dyndns_records Number of records of the type for the DynDNS name"
  echo "# TYPE dyndns_records gauge"
  echo "dyndns_records{name=\"${NAME}\",type=\"A\"} $(wc -w <<<"$a")"
  echo "dyndns_records{name=\"${NAME}\",type=\"AAAA\"} $(wc -w <<<"$aaaa")"
  echo "# HELP dyndns_last_success_timestamp_seconds Unix time of the last run with a valid answer"
  echo "# TYPE dyndns_last_success_timestamp_seconds gauge"
  echo "dyndns_last_success_timestamp_seconds{name=\"${NAME}\"} $(date +%s)"
}

if (( PRINT )); then
  echo "# answered by ${answered}"
  render
  exit 0
fi

# Atomic: a temp file in the same directory, then rename — Node Exporter
# never reads a half-written file.
tmp=$(mktemp "${TEXTFILE_DIR}/.dyndns.prom.XXXXXX") || exit 1
if ! render > "$tmp"; then
  rm -f "$tmp"
  echo "dyndns-metrics: writing ${tmp} failed" >&2
  exit 1
fi
chmod 644 "$tmp"
mv "$tmp" "$OUT"
