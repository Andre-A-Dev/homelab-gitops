#!/usr/bin/env bash
# wlan-relink.sh — gets a WLAN Pi out of the slow state after a roam (#133).
# Runs as root under wlan-relink.service on Eos and Hephaestus; host-setup.sh
# copies it to /usr/local/sbin/wlan-relink (a copy, since root must not run a
# file the login user can change in the checkout).
#
# After a reassociation by wpa_supplicant alone (mesh roaming, FritzBox
# steering) the gateway RTT often stays at 30-40 ms instead of ~5 ms, replies
# held back by multiples of the 100 ms beacon interval. Not power save:
# turning it off at runtime reaches the driver and changes nothing. A
# NetworkManager activation clears it, even to the same BSSID.
#
# Every CHECK_INTERVAL seconds it pings the default gateway PINGS times,
# 0.2 s apart. An average above THRESHOLD_MS in SLOW_CHECKS checks in a row
# reactivates the active WLAN connection (`nmcli connection up`, a few
# seconds without WLAN), at most once per MIN_GAP seconds. No reply at all
# means no average and no action: offline is eos-wlan-watchdog's business.
#
#   wlan-relink.sh             run (as root, from the unit)
#   wlan-relink.sh --dry-run   print the action instead of taking it
#
# CHECK_INTERVAL, PINGS, THRESHOLD_MS, SLOW_CHECKS and MIN_GAP can be set in
# the environment for a test run.
set -euo pipefail

CHECK_INTERVAL=${CHECK_INTERVAL:-60}
PINGS=${PINGS:-20}
THRESHOLD_MS=${THRESHOLD_MS:-20}
SLOW_CHECKS=${SLOW_CHECKS:-3}
MIN_GAP=${MIN_GAP:-1800}

DRY_RUN=0
case "${1:-}" in
  "") ;;
  --dry-run) DRY_RUN=1 ;;
  -h|--help) sed -n '2,23p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) echo "Usage: $0 [--dry-run]" >&2; exit 1 ;;
esac

# Seconds since boot: Eos has no RTC, so the wall clock jumps at the first
# NTP sync.
uptime_s() {
  local up
  read -r up _ < /proc/uptime
  echo "${up%.*}"
}

# Average gateway RTT in whole milliseconds. Fails without a default route
# or when ping gets no reply.
avg_rtt_ms() {
  local gateway out avg
  gateway=$(ip -4 route show default | awk '!found { print $3; found = 1 }')
  [ -n "$gateway" ] || return 1
  out=$(ping -c "$PINGS" -i 0.2 -W 2 -q "$gateway") || return 1
  # rtt min/avg/max/mdev = 2.245/36.184/121.491/46.827 ms
  avg=$(sed -n 's|^rtt [^=]*= [0-9.]*/\([0-9.]*\)/.*|\1|p' <<< "$out")
  [ -n "$avg" ] || return 1
  echo "${avg%.*}"
}

# Name of the active WLAN connection profile, empty if there is none.
wlan_connection() {
  nmcli -t -f NAME,TYPE connection show --active \
    | awk -F: '$2 == "802-11-wireless" && !found { print $1; found = 1 }'
}

slow=0          # checks in a row above the threshold
last_relink=""  # uptime of the last reactivation, empty if none yet
held=0          # 1 once "within MIN_GAP" was logged for this slow phase
verify=0        # 1 after a reactivation: log the next result either way

echo "started: ${PINGS} pings every ${CHECK_INTERVAL} s, reactivate after ${SLOW_CHECKS} checks above ${THRESHOLD_MS} ms, at most once per ${MIN_GAP} s"
while true; do
  if avg=$(avg_rtt_ms); then
    if [ "$verify" -eq 1 ]; then
      echo "after the reactivation: gateway RTT ${avg} ms"
      verify=0
    fi
    if [ "$avg" -gt "$THRESHOLD_MS" ]; then
      slow=$(( slow + 1 ))
      if [ "$slow" -eq 1 ]; then
        echo "slow: gateway RTT ${avg} ms"
      fi
    else
      if [ "$slow" -gt 0 ]; then
        echo "fast again on its own: gateway RTT ${avg} ms"
      fi
      slow=0
      held=0
    fi
  else
    # No reply: the state is unknown, so the count starts again and a
    # reactivation never lands in an outage.
    slow=0
    held=0
  fi

  if [ "$slow" -ge "$SLOW_CHECKS" ]; then
    now=$(uptime_s)
    if [ -n "$last_relink" ] && [ $(( now - last_relink )) -lt "$MIN_GAP" ]; then
      if [ "$held" -eq 0 ]; then
        echo "still slow (${avg} ms), last reactivation $(( now - last_relink )) s ago: waiting for ${MIN_GAP} s"
        held=1
      fi
    elif ! conn=$(wlan_connection) || [ -z "$conn" ]; then
      echo "still slow (${avg} ms), but no active WLAN connection to reactivate"
      slow=0
    else
      echo "gateway RTT above ${THRESHOLD_MS} ms in ${slow} checks in a row (last ${avg} ms), reactivating '${conn}'"
      if [ "$DRY_RUN" -eq 1 ]; then
        echo "dry run, not running: nmcli connection up ${conn}"
      elif ! nmcli connection up "$conn"; then
        # Never fatal: an exit would restart the unit and forget MIN_GAP.
        echo "failed: nmcli connection up ${conn}" >&2
      fi
      last_relink=$now
      slow=0
      held=0
      verify=1
    fi
  fi
  sleep "$CHECK_INTERVAL"
done
