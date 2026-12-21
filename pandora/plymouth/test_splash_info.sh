#!/bin/sh
# Stub test of splash-info: fake battery sysfs, uptime and stub plymouth,
# nmcli, ip and sleep in front of PATH. Runs anywhere, needs no Plymouth.
#   sh pandora/plymouth/test_splash_info.sh
set -u

here=$(cd "$(dirname "$0")" && pwd)
helper="$here/splash-info"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
failed=0

mkdir -p "$work/bin"
# plymouth: --ping succeeds while the counter is below PING_OK; every other
# call is logged.
cat > "$work/bin/plymouth" <<'EOF'
#!/bin/sh
if [ "$1" = "--ping" ]; then
  n=$(cat "$WORK/pings" 2>/dev/null || echo 0)
  echo $((n + 1)) > "$WORK/pings"
  [ "$n" -lt "${PING_OK:-0}" ]
  exit
fi
echo "$*" >> "$WORK/log"
EOF
# nmcli: fails like NetworkManager not running unless NM_UP is set.
cat > "$work/bin/nmcli" <<'EOF'
#!/bin/sh
[ -n "${NM_UP:-}" ] || { echo "Error: NetworkManager is not running." >&2; exit 8; }
case "$*" in
  *"device wifi list"*) printf 'no:other\nyes:%s\n' "$SSID" ;;
  *DEVICE,TYPE*) printf 'eth0:ethernet\nwlan0:wifi\n' ;;
  *) exit 2 ;;
esac
EOF
cat > "$work/bin/ip" <<'EOF'
#!/bin/sh
case "$*" in
  *"dev wlan0"*) echo "3: wlan0    inet 192.168.0.2/24 brd 192.168.0.255 scope global dynamic noprefixroute wlan0\       valid_lft 863999sec preferred_lft 863999sec" ;;
esac
EOF
# sleep: instant; runs SLEEP_HOOK so a test can change values between rounds.
cat > "$work/bin/sleep" <<'EOF'
#!/bin/sh
[ -z "${SLEEP_HOOK:-}" ] || sh -c "$SLEEP_HOOK"
EOF
chmod +x "$work/bin/"*

# run <name> <expected exit> <expected log> <helper args...>
run() {
  name=$1 want_rc=$2 want_log=$3
  shift 3
  rm -f "$work/log" "$work/pings"
  touch "$work/log"
  WORK=$work PATH="$work/bin:$PATH" "$helper" "$@"
  rc=$?
  log=$(cat "$work/log")
  if [ "$rc" = "$want_rc" ] && [ "$log" = "$want_log" ]; then
    echo "ok   $name"
  else
    echo "FAIL $name: exit $rc (want $want_rc)"
    echo "  got:  $(echo "$log" | tr '\n' '|')"
    echo "  want: $(echo "$want_log" | tr '\n' '|')"
    failed=1
  fi
}

bat="$work/bat"
# Every case starts from 82 % charging and a clean environment; the case
# exports what it needs (assignments in front of a function call are not
# portable between dash and bash).
reset() {
  unset PING_OK NM_UP SSID SLEEP_HOOK SPLASH_MAX
  mkdir -p "$bat"
  echo 82 > "$bat/capacity"
  echo Charging > "$bat/status"
}
export SPLASH_BAT_DIR="$bat" SPLASH_UPTIME="$work/uptime" WORK="$work"
echo "11520.30 40000.00" > "$work/uptime"

reset
export PING_OK=3
run "battery sent once while unchanged, no network yet" 0 \
  "update --status=pandora:bat:82:charging" boot

reset
export PING_OK=3 SLEEP_HOOK="echo 81 > $bat/capacity"
run "changed battery sent again" 0 \
  "update --status=pandora:bat:82:charging
update --status=pandora:bat:81:charging" boot

reset
echo "Not charging" > "$bat/status"
export PING_OK=1
run "status with a space" 0 \
  "update --status=pandora:bat:82:not charging" boot

reset
export PING_OK=2 NM_UP=1 SSID="my net:5G"
run "SSID with space and colon stays last" 0 \
  "update --status=pandora:bat:82:charging
update --status=pandora:net:192.168.0.2:my net:5G" boot

reset
rm -rf "$bat"
export PING_OK=2
run "no battery: no bat message" 0 "" boot

reset
echo "" > "$bat/capacity"
export PING_OK=1
run "empty capacity: no bat message" 0 "" boot

reset
export PING_OK=0
run "plymouth not up at boot: exit at once" 0 "" boot

reset
export PING_OK=1000 SPLASH_MAX=3 SLEEP_HOOK="echo \$((\$(cat $bat/capacity) - 1)) > $bat/capacity"
run "gives up after SPLASH_MAX rounds" 0 \
  "update --status=pandora:bat:82:charging
update --status=pandora:bat:81:charging
update --status=pandora:bat:80:charging" boot

reset
export PING_OK=1
run "shutdown: battery and uptime once" 0 \
  "update --status=pandora:bat:82:charging
update --status=pandora:up:3 h 12 min" shutdown

reset
echo "300.99 1.00" > "$work/uptime"
export PING_OK=1
run "shutdown: uptime below an hour" 0 \
  "update --status=pandora:bat:82:charging
update --status=pandora:up:5 min" shutdown
echo "11520.30 40000.00" > "$work/uptime"

reset
export PING_OK=0
run "shutdown without plymouth: silent exit 0" 0 "" shutdown

# The usage text on stderr is the expected output here.
run "unknown mode: usage error" 2 "" bogus 2>/dev/null

[ "$failed" = 0 ] && echo "all passed"
exit "$failed"
