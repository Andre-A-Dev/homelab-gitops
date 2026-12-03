#!/usr/bin/env bash
# wlan-watchdog.sh — gets Eos back onto the network when the WLAN stays down.
# Runs as root under eos-wlan-watchdog.service; host-setup.sh copies it to
# /usr/local/sbin/eos-wlan-watchdog (a copy, since root must not run a file
# the login user can change in the checkout).
#
# Every CHECK_INTERVAL seconds it pings the default gateway. Offline for
#   RESTART_AFTER seconds: restart NetworkManager. After a failed 4-way
#     handshake NM takes the stored PSK for wrong, finds no secret agent on
#     the headless Pi and never retries the profile (2026-11-27); that block
#     lives only in NM's memory.
#   REBOOT_AFTER seconds: reboot, for a hung brcmfmac firmware (2026-11-20),
#     which only a reboot clears.
# It reboots only if this boot was online once, so a place without a known
# WLAN does not reboot Eos every REBOOT_AFTER seconds.
#
#   wlan-watchdog.sh             run (as root, from the unit)
#   wlan-watchdog.sh --dry-run   print the actions instead of taking them
#
# CHECK_INTERVAL, RESTART_AFTER and REBOOT_AFTER can be set in the
# environment for a test run.
set -euo pipefail

CHECK_INTERVAL=${CHECK_INTERVAL:-60}
RESTART_AFTER=${RESTART_AFTER:-300}
REBOOT_AFTER=${REBOOT_AFTER:-900}

DRY_RUN=0
case "${1:-}" in
  "") ;;
  --dry-run) DRY_RUN=1 ;;
  -h|--help) sed -n '2,21p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) echo "Usage: $0 [--dry-run]" >&2; exit 1 ;;
esac

# Seconds since boot: Eos has no RTC, so the wall clock jumps at the first
# NTP sync.
uptime_s() {
  local up
  read -r up _ < /proc/uptime
  echo "${up%.*}"
}

# act <message> <command...> — never fatal: an exit here would restart the
# unit and forget that this boot was online.
act() {
  echo "$1"
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "dry run, not running: ${*:2}"
  elif ! "${@:2}"; then
    echo "failed: ${*:2}" >&2
  fi
}

online() {
  local gateway
  gateway=$(ip -4 route show default | awk '{ print $3; exit }')
  [ -n "$gateway" ] || return 1
  # Output dropped: a line per minute says nothing, the main loop logs every
  # change between online and offline.
  ping -c 3 -W 2 -q "$gateway" > /dev/null
}

seen_online=0    # this boot was online at least once
offline_since="" # uptime of the first failed check, empty while online
step=0           # 0 nothing done, 1 NetworkManager restarted, 2 reboot done or skipped

echo "started: check every ${CHECK_INTERVAL} s, restart NetworkManager after ${RESTART_AFTER} s offline, reboot after ${REBOOT_AFTER} s"
while true; do
  now=$(uptime_s)
  if online; then
    if [ -n "$offline_since" ]; then
      echo "online again after $(( now - offline_since )) s offline"
    elif [ "$seen_online" -eq 0 ]; then
      echo "online"
    fi
    seen_online=1
    offline_since=""
    step=0
  else
    if [ -z "$offline_since" ]; then
      offline_since=$now
      echo "offline: no default route or the gateway does not answer"
    fi
    offline=$(( now - offline_since ))
    if [ "$step" -eq 0 ] && [ "$offline" -ge "$RESTART_AFTER" ]; then
      act "offline for ${offline} s, restarting NetworkManager" systemctl restart NetworkManager
      step=1
    elif [ "$step" -eq 1 ] && [ "$offline" -ge "$REBOOT_AFTER" ]; then
      if [ "$seen_online" -eq 1 ]; then
        act "offline for ${offline} s, rebooting" systemctl reboot
      else
        echo "offline for ${offline} s, not online once since boot: no reboot"
      fi
      step=2
    fi
  fi
  sleep "$CHECK_INTERVAL"
done
