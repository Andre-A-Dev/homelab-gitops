#!/usr/bin/env bash
# host-setup.sh — checks that a host (a server, or the workstation Pandora)
# has what this repo expects of it: apt packages, links into the checkout,
# configs copied out of the repo, systemd units, cron jobs, boot config,
# host-local files that never enter the repo and read-only checks of single
# settings. Meant for an empty host after `git clone`, and as a drift check
# on a running one.
#
#   host-setup.sh            check only, no root needed; exit 1 if anything
#                            is missing or differs
#   host-setup.sh --apply    first add what is missing (sudo): apt packages,
#                            links, copies, config.txt lines and kernel
#                            command line words; then check
#
# --apply only adds, so a second run changes nothing. It never replaces a
# file, link or line that exists but differs (it may be a local change worth
# keeping), never enables units and never touches cron: those are reported
# with the command to fix them. Boot files get a .host-setup.bak first.
# Run as the login user from the checkout. Hostname dispatch: a host without
# a branch below is not configured yet, and the script stops there.
set -euo pipefail

if [ "$EUID" -eq 0 ]; then
  echo "Run as your user, not root (HOME and the crontab would be root's)." >&2
  exit 1
fi

APPLY=0
case "${1:-}" in
  "") ;;
  --apply) APPLY=1 ;;
  -h|--help) sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) echo "Usage: $0 [--apply]" >&2; exit 1 ;;
esac

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# Every list uses "|" as separator, since hints contain ":".
APT_PACKAGES=()     # package
LINKS=()            # repo path|target            (--apply creates missing ones)
COPIES=()           # repo path|target            (compared byte for byte)
EXECUTABLES=()      # path|how to install         (not from the default apt repos)
PY_MODULES=()       # module|pip package
UNITS=()            # unit|enabled, disabled or masked
USER_UNITS=()       # unit|enabled or disabled   (systemctl --user)
FILES=()            # path|hint                   (existence only, never read)
GROUPS_NEEDED=()    # group of the login user
BOOT_CONFIG=""
BOOT_LINES=()       # exact line in $BOOT_CONFIG
CMDLINE_FILE=""
CMDLINE_TOKENS=()   # word on the kernel command line in $CMDLINE_FILE
USER_CRON=()        # fixed string|crontab line to add
ROOT_CRON=()        # fixed string|crontab line to add
CHECKS=()           # description|hint|read-only bash command, OK on exit 0
                    # (split at the first two "|", so the command may pipe;
                    # never run by --apply)

HOST=$(uname -n | tr '[:upper:]' '[:lower:]')
case "$HOST" in
  hephaestus)
    APT_PACKAGES=(
      git curl
      docker.io docker-compose         # Debian packages, not docker-ce: Pi 3, 32-bit Raspbian
      skopeo                           # check-container-updates.sh
      webhook                          # Gitea repo webhook
      apticron msmtp msmtp-mta         # wiki/Update-Notifications.md
      bc                               # viessmann-exporter.sh
      fbset wireless-tools raspi-utils-core   # hephaestus-display.sh: con2fbmap, iwconfig, vcgencmd
      python3-flask python3-flask-cors # viessmann-api.py
      python3-pil python3-pip          # hephaestus-oled.py
      build-essential cmake libxml2-dev     # vcontrold build, wiki/Viessmann-Optolink.md
      iw                               # network-health: WLAN BSSID, band, bitrate
      prometheus-node-exporter-collectors # apt.prom, shared/README.md; mask its smartmon timer first
    )
    LINKS=(
      "shared/scripts/system-update.sh|/usr/local/bin/system-update"
      "shared/scripts/check-container-updates.sh|/usr/local/bin/check-container-updates.sh"
      "shared/scripts/gitea-pull.sh|$HOME/bin/gitea-pull.sh"
      "shared/apticron/apticron.conf|/etc/apticron/apticron.conf"
      "hephaestus/scripts/viessmann-exporter.sh|/usr/local/bin/viessmann-exporter.sh"
    )
    COPIES=(
      "hephaestus/tft/hephaestus-display.sh|/usr/local/bin/hephaestus-display.sh"
      "hephaestus/oled/hephaestus-oled.py|/usr/local/bin/hephaestus-oled.py"
      "hephaestus/vcontrold/vcontrold.xml|/etc/vcontrold/vcontrold.xml"
      "hephaestus/vcontrold/vito.xml|/etc/vcontrold/vito.xml"
      "hephaestus/docker/daemon.json|/etc/docker/daemon.json"
      "hephaestus/systemd/vcontrold.service|/etc/systemd/system/vcontrold.service"
      "hephaestus/systemd/viessmann-api.service|/etc/systemd/system/viessmann-api.service"
      "hephaestus/systemd/hephaestus-display.service|/etc/systemd/system/hephaestus-display.service"
      "hephaestus/systemd/hephaestus-oled.service|/etc/systemd/system/hephaestus-oled.service"
      "shared/networkmanager/50-wifi-powersave-off.conf|/etc/NetworkManager/conf.d/50-wifi-powersave-off.conf"   # then reboot or nmcli connection up
      "shared/scripts/network-health.py|/usr/local/bin/network-health"   # copy: runs as root
      "shared/systemd/network-health.service|/etc/systemd/system/network-health.service"
      "shared/systemd/network-health.timer|/etc/systemd/system/network-health.timer"
      "shared/scripts/wlan-relink.sh|/usr/local/sbin/wlan-relink"   # copy: runs as root
      "shared/systemd/wlan-relink.service|/etc/systemd/system/wlan-relink.service"   # then sudo systemctl daemon-reload
      "shared/systemd/prometheus-node-exporter-apt.service.d/textfile-collector.conf|/etc/systemd/system/prometheus-node-exporter-apt.service.d/textfile-collector.conf"   # then sudo systemctl daemon-reload
    )
    EXECUTABLES=(
      "/usr/local/sbin/vcontrold|build from source, wiki/Viessmann-Optolink.md"
      "/usr/local/bin/vclient|built together with vcontrold"
      "/usr/bin/tailscale|Tailscale apt repo (pkgs.tailscale.com), then tailscale up"
    )
    PY_MODULES=(
      "adafruit_ssd1306|adafruit-circuitpython-ssd1306"
      "board|Adafruit-Blinka"
    )
    UNITS=(
      "docker.service|enabled"
      "tailscaled.service|enabled"
      "webhook.service|enabled"
      "vcontrold.service|enabled"
      "hephaestus-display.service|enabled"
      "hephaestus-oled.service|enabled"
      "viessmann-api.service|disabled"   # write errors, see hephaestus/README.md
      "network-health.timer|enabled"
      "wlan-relink.service|enabled"   # shared/README.md, "wlan-relink.sh"
      "prometheus-node-exporter-apt.timer|enabled"
      "prometheus-node-exporter-smartmon.timer|masked"   # no SMART polling from the collectors package
    )
    FILES=(
      "/etc/systemd/system/webhook.service|host-local unit, not in the repo"
      "$REPO_ROOT/shared/webhook/hooks.json|from shared/webhook/hooks.json.example, with the HMAC secret"
      "/etc/system-update.conf|shared/README.md, system-update.sh"
      "/var/log/system-update.log|shared/README.md, Installation"
      "/etc/apticron/apticron.local.conf|recipients, wiki/Update-Notifications.md"
      "/var/log/webhook-handler.log|written by gitea-webhook-handler.sh as the login user"
      "/var/lib/node_exporter/textfile_collector|sudo mkdir -p, then group of the login user and mode 2775 for gitea-pull.sh (shared/README.md)"
      "/boot/firmware/overlays/tft35a.dtbo|overlay of the 3.5\" TFT driver"
      "/etc/ssh/sshd_config.d/10-no-password.conf|RUNBOOK \"Disable SSH Password Login\""
    )
    GROUPS_NEEDED=(docker)
    BOOT_CONFIG=/boot/firmware/config.txt
    BOOT_LINES=(
      "dtparam=i2c_arm=on"               # OLED
      "dtparam=spi=on"                   # TFT
      "dtoverlay=tft35a:rotate=270"      # TFT
    )
    USER_CRON=(
      "gitea-pull.sh|*/15 * * * * $HOME/bin/gitea-pull.sh"
      "hc-ping.com|Healthchecks ping, URL in Healthchecks.io"
    )
    ROOT_CRON=(
      "viessmann-exporter.sh|* * * * * /usr/local/bin/viessmann-exporter.sh"
    )
    ;;
  boreas)
    APT_PACKAGES=(
      git curl
      docker.io docker-compose         # Debian packages, not docker-ce: Pi 3, 32-bit Raspbian
      skopeo                           # check-container-updates.sh
      webhook                          # Gitea repo webhook
      apticron msmtp msmtp-mta         # wiki/Update-Notifications.md; msmtp also mails for Pi-hole
      unbound                          # wiki/Pi-hole-Unbound.md
      rsync openssh-client             # backup-boreas.sh
      python3-prometheus-client python3-requests python3-psutil # pihole6-exporter
      prometheus-node-exporter-collectors # apt.prom, shared/README.md; mask its smartmon timer first
    )
    LINKS=(
      "shared/scripts/system-update.sh|/usr/local/bin/system-update"
      "shared/scripts/check-container-updates.sh|/usr/local/bin/check-container-updates"
      "shared/scripts/check-container-updates.sh|/usr/local/bin/check-container-updates.sh"
      "shared/scripts/gitea-pull.sh|$HOME/bin/gitea-pull.sh"
      "shared/apticron/apticron.conf|/etc/apticron/apticron.conf"
      "boreas/scripts/backup-boreas.sh|/usr/local/bin/backup-boreas.sh"
    )
    COPIES=(
      "boreas/docker/daemon.json|/etc/docker/daemon.json"
      "boreas/systemd/pihole6-exporter.service.d/override.conf|/etc/systemd/system/pihole6-exporter.service.d/override.conf"
      "shared/scripts/network-health.py|/usr/local/bin/network-health"   # copy: runs as root
      "shared/systemd/network-health.service|/etc/systemd/system/network-health.service"
      "shared/systemd/network-health.timer|/etc/systemd/system/network-health.timer"
      "shared/systemd/prometheus-node-exporter-apt.service.d/textfile-collector.conf|/etc/systemd/system/prometheus-node-exporter-apt.service.d/textfile-collector.conf"   # then sudo systemctl daemon-reload
    )
    EXECUTABLES=(
      "/usr/local/bin/pihole|Pi-hole installer, then restore its config, wiki/Pi-hole-Unbound.md"
      "/usr/bin/tailscale|Tailscale apt repo (pkgs.tailscale.com), then tailscale up"
    )
    UNITS=(
      "docker.service|enabled"
      "tailscaled.service|enabled"
      "webhook.service|enabled"
      "pihole-FTL.service|enabled"
      "unbound.service|enabled"
      "pihole6-exporter.service|enabled"
      "network-health.timer|enabled"
      "prometheus-node-exporter-apt.timer|enabled"
      "prometheus-node-exporter-smartmon.timer|masked"   # no SMART polling from the collectors package
    )
    FILES=(
      "/etc/systemd/system/webhook.service|host-local unit, not in the repo"
      "$REPO_ROOT/shared/webhook/hooks.json|from shared/webhook/hooks.json.example, with the HMAC secret"
      "/etc/unbound/unbound.conf.d/pi-hole.conf|wiki/Pi-hole-Unbound.md"
      "/etc/systemd/system/pihole6-exporter.service|host-local unit, not in the repo"
      "/etc/pihole6-exporter.env|from boreas/pihole6-exporter/pihole6-exporter.env.example"
      "$HOME/pihole6_exporter_with_queries_time|exporter checkout the unit runs from, boreas/README.md"
      "/etc/msmtprc|credentials, boreas/README.md"
      "$HOME/.ssh/backup_key|key for backup-boreas.sh, boreas/README.md"
      "/etc/ssh/sshd_config.d/10-no-password.conf|RUNBOOK \"Disable SSH Password Login\""
      "/etc/system-update.conf|shared/README.md, system-update.sh"
      "/var/log/system-update.log|shared/README.md, Installation"
      "/etc/apticron/apticron.local.conf|recipients, wiki/Update-Notifications.md"
      "/var/log/webhook-handler.log|written by gitea-webhook-handler.sh as the login user"
      "/var/lib/node_exporter/textfile_collector|sudo mkdir -p, then group of the login user and mode 2775 for gitea-pull.sh (shared/README.md)"
    )
    GROUPS_NEEDED=(docker)
    USER_CRON=(
      "gitea-pull.sh|*/15 * * * * $HOME/bin/gitea-pull.sh"
      "hc-ping.com|Healthchecks ping, URL in Healthchecks.io"
    )
    ROOT_CRON=(
      "backup-boreas.sh|0 2 * * * /usr/local/bin/backup-boreas.sh"
    )
    ;;
  zephyros)
    APT_PACKAGES=(
      git curl
      skopeo                           # check-container-updates.sh
      webhook                          # Gitea repo webhook
      apticron msmtp msmtp-mta         # wiki/Update-Notifications.md; msmtp also mails for Pi-hole
      unbound                          # wiki/Pi-hole-Unbound.md
      rsync openssh-client             # backup-zephyros.sh
      python3-prometheus-client python3-requests python3-psutil # pihole6-exporter
      prometheus-node-exporter-collectors # apt.prom, shared/README.md; mask its smartmon timer first
    )
    LINKS=(
      "shared/scripts/system-update.sh|/usr/local/bin/system-update"
      "shared/scripts/check-container-updates.sh|/usr/local/bin/check-container-updates"
      "shared/scripts/check-container-updates.sh|/usr/local/bin/check-container-updates.sh"
      "shared/scripts/gitea-pull.sh|$HOME/bin/gitea-pull.sh"
      "shared/apticron/apticron.conf|/etc/apticron/apticron.conf"
      "zephyros/scripts/backup-zephyros.sh|/usr/local/bin/backup-zephyros.sh"
    )
    COPIES=(
      "zephyros/docker/daemon.json|/etc/docker/daemon.json"
      "zephyros/systemd/pihole6-exporter.service.d/override.conf|/etc/systemd/system/pihole6-exporter.service.d/override.conf"
      "shared/scripts/network-health.py|/usr/local/bin/network-health"   # copy: runs as root
      "shared/systemd/network-health.service|/etc/systemd/system/network-health.service"
      "shared/systemd/network-health.timer|/etc/systemd/system/network-health.timer"
      "shared/systemd/prometheus-node-exporter-apt.service.d/textfile-collector.conf|/etc/systemd/system/prometheus-node-exporter-apt.service.d/textfile-collector.conf"   # then sudo systemctl daemon-reload
    )
    EXECUTABLES=(
      "/usr/bin/docker|Docker apt repo (download.docker.com), docker-ce + docker-compose-plugin"
      "/usr/libexec/docker/cli-plugins/docker-compose|docker-compose-plugin from the Docker apt repo"
      "/usr/local/bin/pihole|Pi-hole installer, then restore its config, wiki/Pi-hole-Unbound.md"
      "/usr/bin/tailscale|Tailscale apt repo (pkgs.tailscale.com), then tailscale up"
    )
    UNITS=(
      "docker.service|enabled"
      "tailscaled.service|enabled"
      "webhook.service|enabled"
      "pihole-FTL.service|enabled"
      "unbound.service|enabled"
      "pihole6-exporter.service|enabled"
      "network-health.timer|enabled"
      "prometheus-node-exporter-apt.timer|enabled"
      "prometheus-node-exporter-smartmon.timer|masked"   # no SMART polling from the collectors package
    )
    FILES=(
      "/etc/systemd/system/webhook.service|host-local unit, not in the repo"
      "$REPO_ROOT/shared/webhook/hooks.json|from shared/webhook/hooks.json.example, with the HMAC secret"
      "/etc/unbound/unbound.conf.d/pi-hole.conf|wiki/Pi-hole-Unbound.md"
      "/etc/systemd/system/pihole6-exporter.service|host-local unit, not in the repo"
      "/etc/pihole6-exporter.env|from boreas/pihole6-exporter/pihole6-exporter.env.example, PIHOLE_HOST on :8081"
      "$HOME/pihole6_exporter_with_queries_time|exporter checkout the unit runs from, zephyros/README.md"
      "/etc/msmtprc|credentials, zephyros/README.md"
      "$HOME/.ssh/backup_key|key for backup-zephyros.sh, zephyros/README.md"
      "$REPO_ROOT/zephyros/monitoring/.env|from zephyros/monitoring/.env.example (FRITZ_*)"
      "$REPO_ROOT/zephyros/caddy/data/caddy/pki|Caddy's internal CA: restore it from the Mnemosyne backup, a new CA means re-trusting it on every client"
      "/etc/ssh/sshd_config.d/10-no-password.conf|RUNBOOK \"Disable SSH Password Login\""
      "/etc/system-update.conf|shared/README.md, system-update.sh"
      "/var/log/system-update.log|shared/README.md, Installation"
      "/etc/apticron/apticron.local.conf|recipients, wiki/Update-Notifications.md"
      "/var/log/webhook-handler.log|written by gitea-webhook-handler.sh as the login user"
      "/var/lib/node_exporter/textfile_collector|sudo mkdir -p, then group of the login user and mode 2775 for gitea-pull.sh (shared/README.md)"
    )
    GROUPS_NEEDED=(docker)
    USER_CRON=(
      "gitea-pull.sh|*/15 * * * * $HOME/bin/gitea-pull.sh"
    )
    ROOT_CRON=(
      "backup-zephyros.sh|nightly /usr/local/bin/backup-zephyros.sh, zephyros/README.md"
    )
    ;;
  daidalos)
    # No Docker here; k3s, Flux and node-exporter details: daidalos/README.md.
    APT_PACKAGES=(
      git curl smartmontools
      webhook                          # Gitea repo webhook
      apticron msmtp msmtp-mta         # wiki/Update-Notifications.md
      prometheus-node-exporter prometheus-node-exporter-collectors # --no-install-recommends: no ipmitool/openipmi
      prometheus-smartctl-exporter
      open-iscsi nfs-common            # Longhorn prerequisites, bootstrap.sh
      intel-media-va-driver-non-free vainfo intel-gpu-tools # VAAPI, bootstrap.sh
    )
    LINKS=(
      "shared/scripts/system-update.sh|/usr/local/bin/system-update"
      "shared/scripts/gitea-pull.sh|$HOME/bin/gitea-pull.sh"
      "shared/apticron/apticron.conf|/etc/apticron/apticron.conf"
    )
    COPIES=(
      "daidalos/monitoring/prometheus-node-exporter|/etc/default/prometheus-node-exporter"
      "shared/scripts/network-health.py|/usr/local/bin/network-health"   # copy: runs as root
      "shared/systemd/network-health.service|/etc/systemd/system/network-health.service"
      "shared/systemd/network-health.timer|/etc/systemd/system/network-health.timer"
    )
    EXECUTABLES=(
      "/usr/local/bin/k3s|daidalos/scripts/bootstrap.sh"
      "/usr/local/bin/flux|Flux CLI binary, see daidalos/scripts/bootstrap.sh next steps"
      "/usr/bin/tailscale|Tailscale apt repo (pkgs.tailscale.com), then tailscale up"
    )
    UNITS=(
      "k3s.service|enabled"
      "tailscaled.service|enabled"
      "webhook.service|enabled"
      "prometheus-node-exporter.service|enabled"
      "prometheus-node-exporter-apt.timer|enabled"
      "smartctl_exporter.service|enabled"
      "network-health.timer|enabled"
    )
    FILES=(
      "/etc/systemd/system/webhook.service|host-local unit, not in the repo"
      "$REPO_ROOT/shared/webhook/hooks.json|only the gitea-pull hook, daidalos/README.md"
      "/etc/rancher/k3s/k3s.yaml|written by k3s, daidalos/scripts/bootstrap.sh"
      "/etc/msmtprc|credentials, wiki/Update-Notifications.md"
      "/etc/ssh/sshd_config.d/10-no-password.conf|RUNBOOK \"Disable SSH Password Login\""
      "/etc/system-update.conf|TEXTFILE_DIR=/var/lib/prometheus/node-exporter, daidalos/README.md"
      "/var/log/system-update.log|shared/README.md, Installation"
      "/etc/apticron/apticron.local.conf|recipients, wiki/Update-Notifications.md"
      "/var/log/webhook-handler.log|written by gitea-webhook-handler.sh as the login user"
      "/var/lib/prometheus/node-exporter|created by prometheus-node-exporter; group of the login user and mode 2775 for gitea-pull.sh (shared/README.md)"
    )
    USER_CRON=(
      "gitea-pull.sh|*/15 * * * * $HOME/bin/gitea-pull.sh"
      "hc-ping.com|Healthchecks ping, URL in Healthchecks.io"
    )
    ;;
  eos)
    # Desk display, Pi 4 on Raspberry Pi OS 64-bit, no Docker: eos/README.md.
    APT_PACKAGES=(
      git curl
      webhook                          # Gitea repo webhook
      apticron msmtp msmtp-mta         # wiki/Update-Notifications.md
      prometheus-node-exporter prometheus-node-exporter-collectors
      python3-pygame python3-yaml python3-icalendar # desk_client.py, sources.py
      libegl1 libegl-mesa0 libgles2 libgl1-mesa-dri # SDL KMSDRM needs EGL/GLES; pygame does not pull them in
      fonts-ibm-plex fontconfig        # fontconfig brings fc-match, which the client resolves fonts with
      plymouth                         # boot splash, eos/plymouth/
      iw                               # network-health: WLAN BSSID, band, bitrate
    )
    LINKS=(
      "shared/scripts/system-update.sh|/usr/local/bin/system-update"
      "shared/scripts/gitea-pull.sh|$HOME/bin/gitea-pull.sh"
      "shared/apticron/apticron.conf|/etc/apticron/apticron.conf"
      "eos/systemd/desk-display.service|$HOME/.config/systemd/user/desk-display.service"
    )
    COPIES=(
      "eos/modprobe/rpi-brcmfmac.conf|/etc/modprobe.d/rpi-brcmfmac.conf"   # WLAN firmware hang, reboot after copying
      "eos/journald/50-persistent.conf|/etc/systemd/journald.conf.d/50-persistent.conf"
      "eos/udev/90-desk-backlight.rules|/etc/udev/rules.d/90-desk-backlight.rules"   # dark boot, applies from the next boot
      "eos/timesyncd/50-eos-retry.conf|/etc/systemd/timesyncd.conf.d/50-eos-retry.conf"   # NTP soon after WLAN at boot
      "eos/plymouth/plymouthd.conf|/etc/plymouth/plymouthd.conf"   # then sudo update-initramfs -u
      "eos/systemd/plymouth-quit.service.d/retain-splash.conf|/etc/systemd/system/plymouth-quit.service.d/retain-splash.conf"
      "eos/polkit/50-eos-power.rules|/etc/polkit-1/rules.d/50-eos-power.rules"   # power dialog, group eos-power
      "eos/scripts/wlan-watchdog.sh|/usr/local/sbin/eos-wlan-watchdog"   # copy: runs as root
      "eos/systemd/eos-wlan-watchdog.service|/etc/systemd/system/eos-wlan-watchdog.service"   # then sudo systemctl daemon-reload
      "shared/networkmanager/50-wifi-powersave-off.conf|/etc/NetworkManager/conf.d/50-wifi-powersave-off.conf"   # then reboot or nmcli connection up
      "shared/scripts/network-health.py|/usr/local/bin/network-health"   # copy: runs as root
      "shared/systemd/network-health.service|/etc/systemd/system/network-health.service"
      "shared/systemd/network-health.timer|/etc/systemd/system/network-health.timer"
      "shared/scripts/wlan-relink.sh|/usr/local/sbin/wlan-relink"   # copy: runs as root
      "shared/systemd/wlan-relink.service|/etc/systemd/system/wlan-relink.service"   # then sudo systemctl daemon-reload
    )
    # Plymouth theme, one copy per file: the initramfs takes copies, so a
    # link into the home directory would be empty there.
    for theme_file in "$REPO_ROOT"/eos/plymouth/eos/*; do
      COPIES+=("eos/plymouth/eos/${theme_file##*/}|/usr/share/plymouth/themes/eos/${theme_file##*/}")
    done
    EXECUTABLES=(
      "/usr/bin/tailscale|Tailscale apt repo (pkgs.tailscale.com), then tailscale up"
    )
    UNITS=(
      "tailscaled.service|enabled"
      "webhook.service|enabled"
      "prometheus-node-exporter.service|enabled"
      "eos-wlan-watchdog.service|enabled"   # eos/README.md, "WLAN watchdog"
      "network-health.timer|enabled"
      "wlan-relink.service|enabled"   # shared/README.md, "wlan-relink.sh"
      "getty@tty1.service|masked"      # no login text on the panel; Ctrl+Alt+F2 still gets one
    )
    USER_UNITS=(
      "desk-display.service|enabled"   # after the link above: systemctl --user daemon-reload
    )
    FILES=(
      "/etc/systemd/system/webhook.service|host-local unit, not in the repo"
      "$REPO_ROOT/shared/webhook/hooks.json|only the gitea-pull hook, as on Daidalos"
      "/var/lib/systemd/linger/$(id -un)|sudo loginctl enable-linger $(id -un) (user units start at boot)"
      "$HOME/.config/desk-display.env|DESK_CALENDAR_* for the client, mode 600, eos/README.md"
      "/usr/local/share/ca-certificates/caddy-mnemosyne.crt|Caddy root CA, then sudo update-ca-certificates, eos/README.md"
      "/usr/lib/NetworkManager/system-connections/eos-wlan.nmconnection|WLAN profile as a read-only copy, eos/README.md"
      "/usr/lib/NetworkManager/system-connections/eos-wlan-away.nmconnection|second WLAN profile (other location), eos/README.md"
      "/etc/cloud/cloud-init.disabled|sudo touch /etc/cloud/cloud-init.disabled (only the Imager's first boot needs it; ~2.4 s before the desk client)"
      "/etc/msmtprc|credentials, wiki/Update-Notifications.md"
      "/etc/ssh/sshd_config.d/10-no-password.conf|RUNBOOK \"Disable SSH Password Login\""
      "/etc/system-update.conf|TEXTFILE_DIR=/var/lib/prometheus/node-exporter, as on Daidalos"
      "/var/log/system-update.log|shared/README.md, Installation"
      "/etc/apticron/apticron.local.conf|recipients, wiki/Update-Notifications.md"
      "/var/log/webhook-handler.log|written by gitea-webhook-handler.sh as the login user"
      "/var/lib/prometheus/node-exporter|created by prometheus-node-exporter; group of the login user and mode 2775 for gitea-pull.sh (shared/README.md)"
    )
    GROUPS_NEEDED=(video render input   # manual client runs: backlight, DRM, touch
                   eos-power)           # power dialog (eos/polkit/); reboot after adding
    BOOT_CONFIG=/boot/firmware/config.txt
    BOOT_LINES=(
      # Touch Display 2 loaded explicitly instead of display_auto_detect=1,
      # with the panel marked as turned: console and Plymouth come out
      # landscape. Scanout stays portrait (vc4 cannot turn by 90), so the
      # desk client still turns its frame itself (eos/README.md).
      "display_auto_detect=0"
      "dtoverlay=vc4-kms-dsi-ili9881-7inch,rotation=90"   # 270 showed console and splash upside down
    )
    CMDLINE_FILE=/boot/firmware/cmdline.txt
    # splash starts Plymouth; console=serial0 is on the line too, and without
    # ignore-serial-consoles Plymouth falls back to plain text.
    CMDLINE_TOKENS=(quiet loglevel=3 logo.nologo vt.global_cursor_default=0
                    splash plymouth.ignore-serial-consoles)
    USER_CRON=(
      "gitea-pull.sh|*/15 * * * * $HOME/bin/gitea-pull.sh"
      "hc-ping.com|Healthchecks ping, URL in Healthchecks.io"
    )
    ;;
  pandora)
    # Workstation, ClockworkPi uConsole (CM5) on Rex's Debian 13 image:
    # pandora/README.md. Dotfiles come from shared/workstations/install.sh,
    # not from here. No webhook, cron or apticron: updates by hand with
    # system-update, metrics for the update alerts, no ntfy push (receiving
    # ntfy is ntfyDesktop, see EXECUTABLES).
    APT_PACKAGES=(
      git fish shellcheck socat bubblewrap   # repo work, Claude Code sandbox
      python3-yaml python3-jinja2            # scripts/ci/check_configs.py
      docker-cli docker-compose              # client only: compose config needs no daemon
      ksshaskpass                            # agent confirm dialog; without recommends (no KDE)
      waybar fuzzel foot btop fastfetch espeak-ng cliphist wtype   # desktop, pandora/README.md
      fonts-jetbrains-mono fonts-inter papirus-icon-theme
      plymouth plymouth-label                # boot splash
      syncthing syncthingtray                # vault sync (3_Homelab only, #150)
      lazygit ripgrep python3-pylsp          # Neovim, shared/workstations/dotfiles/README.md
      aerc                                   # mail, pandora/README.md "Mail (aerc)"
      libkf6notifications6 libkf6xmlgui6 libkf6coreaddons6   # ntfyDesktop: its .deb declares no
      libkf6i18n6 libkf6widgetsaddons6 libqt6sql6-sqlite     # dependencies (pandora/README.md, ntfy)
      libfuse2t64 zlib1g-dev                 # Obsidian AppImage; -dev for the unversioned libz.so (pandora/README.md, Obsidian)
      fonts-hack                             # code font of the Obsidian theme Asteria Neon
    )
    LINKS=(
      "shared/scripts/system-update.sh|/usr/local/bin/system-update"   # pandora/README.md "System updates"
    )
    COPIES=(
      "shared/workstations/journald/50-journal-size.conf|/etc/systemd/journald.conf.d/50-journal-size.conf"   # overrides the image's Storage=volatile
      "shared/networkmanager/50-wifi-powersave-off.conf|/etc/NetworkManager/conf.d/50-wifi-powersave-off.conf"   # then reboot
      "pandora/firefox/policies.json|/etc/firefox/policies/policies.json"   # Caddy roots for Firefox
      "pandora/systemd/prometheus-node-exporter.service.d/listen-tailscale.conf|/etc/systemd/system/prometheus-node-exporter.service.d/listen-tailscale.conf"   # before the package, see EXECUTABLES
      "pandora/plymouth/plymouthd.conf|/etc/plymouth/plymouthd.conf"   # a conffile: copy, never link
      "pandora/plymouth/splash-info|/usr/local/sbin/pandora-splash-info"
      "pandora/plymouth/initramfs-hook|/etc/initramfs-tools/hooks/pandora-splash"   # then sudo update-initramfs -u -k all
      "pandora/systemd/pandora-splash-info.service|/etc/systemd/system/pandora-splash-info.service"
      "pandora/systemd/pandora-splash-shutdown.service|/etc/systemd/system/pandora-splash-shutdown.service"   # then sudo systemctl daemon-reload
    )
    for theme_file in "$REPO_ROOT"/pandora/plymouth/pandora/*; do
      COPIES+=("pandora/plymouth/pandora/${theme_file##*/}|/usr/share/plymouth/themes/pandora/${theme_file##*/}")
    done
    # Not in APT_PACKAGES: they come from other repos or GitHub, and Debian's
    # packages of the same name are too old (kubectl 1.32, promtool 2.53) or
    # another program (/usr/bin/gt of genometools).
    EXECUTABLES=(
      "/usr/bin/tailscale|Tailscale apt repo (pkgs.tailscale.com), then tailscale up"
      "/usr/bin/kubectl|apt repo pkgs.k8s.io core:/stable:/v1.36, not Debian's kubectl (vault Pandora_Roadmap.md)"
      "/usr/bin/claude|Claude Code apt repo, channel stable (code.claude.com/docs/en/setup)"
      "/usr/bin/gt|gitea-cli .deb from gitea.com/gitea/cli"
      "/usr/local/bin/promtool|GitHub release of prometheus/prometheus in Mnemosyne's version, SHA256 checked"
      "/usr/local/bin/amtool|GitHub release of prometheus/alertmanager in Mnemosyne's version, SHA256 checked"
      "/usr/local/bin/flux|GitHub release of fluxcd/flux2, SHA256 checked"
      "/usr/bin/prometheus-node-exporter|copy the drop-in first, then sudo apt-get install --no-install-recommends prometheus-node-exporter (pandora/README.md, Node Exporter)"
      "/usr/local/bin/obsidian|arm64 AppImage from obsidian.md as ~/Applications/Obsidian.AppImage, then link it (pandora/README.md, Obsidian)"
      "/usr/local/bin/nvim|GitHub release of neovim/neovim (arm64 tarball in /opt), not Debian's 0.10 (pandora/README.md, Neovim)"
      "/usr/bin/ntfyDesktop|aarch64 .deb from GitHub emmaexe/ntfyDesktop, SHA256 checked (pandora/README.md, ntfy)"
    )
    UNITS=(
      "tailscaled.service|enabled"
      "ssh.service|enabled"
      "prometheus-node-exporter.service|enabled"
      "pandora-splash-info.service|enabled"
      "pandora-splash-shutdown.service|enabled"
      # Image leftover listening on port 111 in every WLAN; the package stays
      # (rpd-common needs nfs-common needs rpcbind), pandora/README.md "Image leftovers"
      "rpcbind.service|masked"
      "rpcbind.socket|masked"
    )
    USER_UNITS=(
      "ssh-agent.socket|enabled"       # Debian's socket, pandora/README.md "ssh-agent"
      "syncthing.service|enabled"
    )
    FILES=(
      "$HOME/.gitconfig.local|[user] name and email, before install.sh links the shared .gitconfig"
      "$HOME/.ssh/authorized_keys|keys of AstraeusNX and the phone (Termius), before 10-no-password.conf"
      "/etc/ssh/sshd_config.d/10-no-password.conf|RUNBOOK \"Disable SSH password login\", once authorized_keys works"
      "/usr/local/share/ca-certificates/caddy-mnemosyne.crt|RUNBOOK \"Import Caddy root certificate on a new device\" (Debian)"
      "/usr/local/share/ca-certificates/caddy-zephyros.crt|same RUNBOOK section, the Zephyros root"
      "/etc/apt/sources.list.d/kubernetes.list|pkgs.k8s.io repo; raise its version with a k3s minor update"
      "/etc/apt/sources.list.d/claude-code.list|Claude Code apt repo"
      "$HOME/.ssh/id_ed25519_claude_ro|RUNBOOK \"Set up Claude Code read-only SSH\""
      "$HOME/.kube/config|claude-ro kubeconfig, same RUNBOOK section, Kubernetes"
      "$HOME/.config/gitea-cli/hosts.yml|gt auth login --credential-store file, RUNBOOK \"Gitea CLI for issues\""
      "$REPO_ROOT/.claude/settings.local.json|vault path for Claude Code, RUNBOOK \"Harden a workstation for Claude Code\""
      "/var/log/system-update.log|shared/README.md, Installation (or the first system-update run creates it)"
      "/etc/system-update.conf|TEXTFILE_DIR=/var/lib/prometheus/node-exporter, pandora/README.md \"System updates\""
      "/etc/cloud/cloud-init.disabled|sudo touch /etc/cloud/cloud-init.disabled, pandora/README.md \"Image leftovers\""
      "$HOME/.config/aerc/accounts.conf|both mail accounts, mode 600, pandora/README.md \"Mail (aerc)\""
      "$HOME/.config/aerc/microsoft-token|pandora/scripts/aerc_microsoft_token.py, pandora/README.md \"Mail (aerc)\""
    )
    CHECKS=(
      # The image's keys carry root@clockworkpi; ssh-keygen -A names them root@<hostname>
      "SSH host keys regenerated after flashing|pandora/README.md \"Image leftovers\"|grep -q ' root@pandora$' /etc/ssh/ssh_host_ed25519_key.pub"
      "Xsession starts no ssh-agent of its own|no-use-ssh-agent in /etc/X11/Xsession.options, pandora/README.md \"ssh-agent\"|grep -qx no-use-ssh-agent /etc/X11/Xsession.options"
      "LightDM starts the labwc session|autologin-session and user-session labwc in /etc/lightdm/lightdm.conf, pandora/README.md \"Desktop\"|grep -qx autologin-session=labwc /etc/lightdm/lightdm.conf && grep -qx user-session=labwc /etc/lightdm/lightdm.conf"
      "Tailscale routes accepted|sudo tailscale set --accept-routes, pandora/README.md \"Tailscale routes\"|ip route show table 52 | grep -q '^192.168.1.10 dev tailscale0'"
      "gt is gitea-cli, not genometools|remove genometools, install the gitea-cli .deb|dpkg -S /usr/bin/gt | grep -q '^gitea-cli:'"
      "GTK look set in gsettings|the six gsettings lines in pandora/README.md \"Desktop\"|gsettings list-recursively org.gnome.desktop.interface | grep -cxE \"org.gnome.desktop.interface (color-scheme 'prefer-dark'|gtk-theme 'Adwaita-dark'|accent-color 'teal'|icon-theme 'Papirus-Dark'|font-name 'Inter 10'|cursor-size 36)\" | grep -qx 6"
      # Without SD_QUIRKS=1 the CM5 does not boot from SD; flashing stays a
      # manual step (vault Pandora_Roadmap.md, "EEPROM über eine Recovery-Karte flashen")
      "EEPROM has SD_QUIRKS=1|flash it from a recovery card, vault Pandora_Roadmap.md|rpi-eeprom-config | grep -qx SD_QUIRKS=1"
      "a staged EEPROM update keeps SD_QUIRKS=1|don't reboot; sudo rpi-eeprom-update -r drops the staged update|[ ! -e /boot/firmware/pieeprom.upd ] || rpi-eeprom-config /boot/firmware/pieeprom.upd | grep -qx SD_QUIRKS=1"
    )
    ;;
  *)
    echo "No host branch for '$HOST' in $0 yet (configured: hephaestus, boreas, zephyros, daidalos, eos, pandora)." >&2
    exit 2
    ;;
esac

PROBLEMS=0

# say <STATUS> <text> [hint]
say() {
  printf '%-8s%s\n' "$1" "$2"
  if [ -n "${3:-}" ]; then
    printf '        -> %s\n' "$3"
  fi
  case "$1" in
    MISSING|WRONG) PROBLEMS=$((PROBLEMS + 1)) ;;
  esac
}

pkg_installed() {
  dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q 'install ok installed' # intentional: an unknown package is "not installed"
}

missing_packages() {
  local p
  for p in "${APT_PACKAGES[@]}"; do
    pkg_installed "$p" || echo "$p"
  done
}

apply_packages() {
  local missing
  mapfile -t missing < <(missing_packages)
  if [ "${#missing[@]}" -eq 0 ]; then
    echo "apt: nothing to install"
    return
  fi
  echo "apt: installing ${missing[*]}"
  sudo apt-get update
  sudo apt-get install -y --no-install-recommends "${missing[@]}"
}

# Creates absent links only. An existing file or a link elsewhere is left
# alone and reported by check_links: it may be a deliberate local change.
apply_links() {
  local entry src dst
  for entry in "${LINKS[@]}"; do
    src="$REPO_ROOT/${entry%%|*}"
    dst="${entry#*|}"
    if [ -e "$dst" ] || [ -L "$dst" ]; then
      continue
    fi
    echo "link: $dst -> $src"
    if [ "${dst#"$HOME"/}" != "$dst" ]; then
      mkdir -p "$(dirname "$dst")"
      ln -s "$src" "$dst"
    else
      sudo mkdir -p "$(dirname "$dst")"
      sudo ln -s "$src" "$dst"
    fi
  done
}

# Copies absent files only, with the repo file's mode (a copied script stays
# executable). A copy that differs is left alone and reported by
# check_copies: it may be a deliberate local change.
apply_copies() {
  local entry src dst
  for entry in "${COPIES[@]}"; do
    src="$REPO_ROOT/${entry%%|*}"
    dst="${entry#*|}"
    # sudo test: the target may sit in a root-only directory
    if [ -e "$dst" ] || sudo test -e "$dst"; then
      continue
    fi
    echo "copy: $src -> $dst"
    sudo install -D -m "$(stat -c %a "$src")" "$src" "$dst"
  done
}

# Appends missing lines to $BOOT_CONFIG, under [all] so that a trailing model
# filter ([pi5], [cm4], ...) does not limit them. Another line for the same
# setting stays where it is and is named: config.txt has no single rule for
# which one wins (overlays load twice), so it is removed by hand.
apply_boot() {
  local line setting last_section changed=0
  [ -n "$BOOT_CONFIG" ] && [ -e "$BOOT_CONFIG" ] || return 0
  for line in "${BOOT_LINES[@]}"; do
    grep -qxF "$line" "$BOOT_CONFIG" && continue
    if [ "$changed" -eq 0 ]; then
      sudo cp "$BOOT_CONFIG" "$BOOT_CONFIG.host-setup.bak"
      last_section=$(grep -E '^\[' "$BOOT_CONFIG" | tail -n 1 || true)
      if [ -n "$last_section" ] && [ "$last_section" != "[all]" ]; then
        echo "[all]" | sudo tee -a "$BOOT_CONFIG" > /dev/null
      fi
      changed=1
    fi
    echo "boot: $line"
    printf '%s\n' "$line" | sudo tee -a "$BOOT_CONFIG" > /dev/null
    # display_auto_detect=0 -> display_auto_detect, dtoverlay=x,rotation=90
    # -> dtoverlay=x,rotation; a bare dtoverlay/dtparam is no single setting
    setting="${line%=*}"
    case "$setting" in dtoverlay|dtparam|"$line") continue ;; esac
    awk -v s="$setting=" -v l="$line" 'index($0, s) == 1 && $0 != l {
      printf "  note: %s line %d: %s - remove it if it is the old value\n", FILENAME, NR, $0
    }' "$BOOT_CONFIG"
  done
  if [ "$changed" -eq 1 ]; then
    echo "boot: backup in $BOOT_CONFIG.host-setup.bak; takes effect after a reboot"
  fi
}

# Appends missing words to the single line of $CMDLINE_FILE.
apply_cmdline() {
  local token words line changed=0
  [ -n "$CMDLINE_FILE" ] && [ -r "$CMDLINE_FILE" ] || return 0
  for token in "${CMDLINE_TOKENS[@]}"; do
    words=" $(tr -s '[:space:]' ' ' < "$CMDLINE_FILE") "
    [[ "$words" == *" $token "* ]] && continue
    if [ "$changed" -eq 0 ]; then
      sudo cp "$CMDLINE_FILE" "$CMDLINE_FILE.host-setup.bak"
      changed=1
    fi
    echo "cmdline: $token"
    line=$(head -n 1 "$CMDLINE_FILE")
    printf '%s %s\n' "$line" "$token" | sudo tee "$CMDLINE_FILE" > /dev/null
  done
  if [ "$changed" -eq 1 ]; then
    echo "cmdline: backup in $CMDLINE_FILE.host-setup.bak; takes effect after a reboot"
  fi
}

check_packages() {
  local p
  for p in "${APT_PACKAGES[@]}"; do
    if pkg_installed "$p"; then
      say OK "apt $p"
    else
      say MISSING "apt $p" "host-setup.sh --apply"
    fi
  done
}

check_links() {
  local entry src dst sudo
  for entry in "${LINKS[@]}"; do
    src="$REPO_ROOT/${entry%%|*}"
    dst="${entry#*|}"
    # same rule as apply_links: below $HOME the link belongs to the user
    sudo="sudo "
    if [ "${dst#"$HOME"/}" != "$dst" ]; then
      sudo=""
    fi
    if [ ! -e "$src" ]; then
      say WRONG "link $dst" "source missing in the repo: $src"
    elif [ -L "$dst" ] && [ "$(readlink -f "$dst")" = "$(readlink -f "$src")" ]; then
      say OK "link $dst"
    elif [ -L "$dst" ]; then
      say WRONG "link $dst points to $(readlink "$dst")" "should point to $src"
    elif [ -e "$dst" ]; then
      say WRONG "link $dst is a regular file, not a link" "diff $dst $src, then: ${sudo}ln -sf $src $dst"
    else
      say MISSING "link $dst" "host-setup.sh --apply"
    fi
  done
}

check_copies() {
  local entry src dst
  for entry in "${COPIES[@]}"; do
    src="$REPO_ROOT/${entry%%|*}"
    dst="${entry#*|}"
    if [ ! -e "$dst" ]; then
      # A target in a root-only directory (polkit's rules.d) is invisible to
      # the login user; ask root if sudo is already cached, as check_files.
      if ! sudo -n true 2> /dev/null; then
        say MISSING "copy $dst" "sudo cp $src $dst (if it sits in a root-only directory: run sudo -v first)"
      elif ! sudo -n test -e "$dst"; then
        say MISSING "copy $dst" "sudo cp $src $dst"
      elif sudo -n cmp -s "$src" "$dst"; then
        say OK "copy $dst (root only)"
      else
        say WRONG "copy $dst differs from the repo" "sudo diff $src $dst"
      fi
    elif [ ! -r "$dst" ]; then
      say SKIP "copy $dst (not readable)"
    elif cmp -s "$src" "$dst"; then
      say OK "copy $dst"
    else
      say WRONG "copy $dst differs from the repo" "diff $src $dst"
    fi
  done
}

check_executables() {
  local entry path
  for entry in "${EXECUTABLES[@]}"; do
    path="${entry%%|*}"
    if [ -x "$path" ]; then
      say OK "binary $path"
    else
      say MISSING "binary $path" "${entry#*|}"
    fi
  done
}

check_py_modules() {
  local entry mod
  for entry in "${PY_MODULES[@]}"; do
    mod="${entry%%|*}"
    # intentional: the ImportError traceback is the expected "missing" case
    if python3 -c "import $mod" > /dev/null 2>&1; then
      say OK "python $mod"
    else
      say MISSING "python $mod" "pip package ${entry#*|}"
    fi
  done
}

check_units() {
  local entry unit want state
  for entry in "${UNITS[@]}"; do
    unit="${entry%%|*}"
    want="${entry#*|}"
    # is-enabled exits non-zero for "disabled" too; the printed state counts
    state=$(systemctl is-enabled "$unit" 2>&1 || true)
    if [ "$state" = "$want" ]; then
      say OK "unit $unit $state"
    elif [ "$want" = enabled ]; then
      say WRONG "unit $unit $state, expected enabled" "sudo systemctl enable --now $unit"
    elif [ "$want" = masked ]; then
      say WRONG "unit $unit $state, expected masked" "sudo systemctl mask --now $unit"
    else
      say WRONG "unit $unit $state, expected disabled" "sudo systemctl disable --now $unit"
    fi
  done
  for entry in "${USER_UNITS[@]}"; do
    unit="${entry%%|*}"
    want="${entry#*|}"
    state=$(systemctl --user is-enabled "$unit" 2>&1 || true)
    if [ "$state" = "$want" ]; then
      say OK "user unit $unit $state"
    elif [ "$want" = enabled ]; then
      say WRONG "user unit $unit $state, expected enabled" "systemctl --user enable --now $unit"
    else
      say WRONG "user unit $unit $state, expected disabled" "systemctl --user disable --now $unit"
    fi
  done
}

check_files() {
  local entry path
  for entry in "${FILES[@]}"; do
    path="${entry%%|*}"
    if [ -e "$path" ]; then
      say OK "file $path"
    # A path below a root-only directory (Caddy's data/) is invisible to the
    # login user; ask root if sudo is already cached. stderr dropped: "a
    # password is required" is the expected no-cache case.
    elif sudo -n true 2> /dev/null; then
      if sudo -n test -e "$path"; then
        say OK "file $path (root only)"
      else
        say MISSING "file $path" "${entry#*|}"
      fi
    else
      say MISSING "file $path" "${entry#*|} (if it sits in a root-only directory: run sudo -v first)"
    fi
  done
}

check_groups() {
  local g
  for g in "${GROUPS_NEEDED[@]}"; do
    if id -nG | tr ' ' '\n' | grep -qx "$g"; then
      say OK "group $g"
    elif getent group "$g" > /dev/null; then
      say MISSING "group $g" "sudo usermod -aG $g $USER, then log in again"
    else
      say MISSING "group $g (does not exist)" "sudo groupadd --system $g && sudo usermod -aG $g $USER, then log in again"
    fi
  done
}

check_boot() {
  local line
  [ -n "$BOOT_CONFIG" ] || return 0
  if [ ! -e "$BOOT_CONFIG" ]; then
    say MISSING "boot $BOOT_CONFIG"
    return 0
  fi
  if [ ! -r "$BOOT_CONFIG" ]; then
    say SKIP "boot $BOOT_CONFIG (not readable)"
    return 0
  fi
  for line in "${BOOT_LINES[@]}"; do
    if grep -qxF "$line" "$BOOT_CONFIG"; then
      say OK "boot $line"
    else
      say MISSING "boot $line" "add to $BOOT_CONFIG, then reboot"
    fi
  done
}

# The kernel command line is one line of words; each token must be one of them.
check_cmdline() {
  local token words
  [ -n "$CMDLINE_FILE" ] || return 0
  if [ ! -r "$CMDLINE_FILE" ]; then
    say MISSING "cmdline $CMDLINE_FILE"
    return 0
  fi
  words=" $(tr -s '[:space:]' ' ' < "$CMDLINE_FILE") "
  for token in "${CMDLINE_TOKENS[@]}"; do
    if [[ "$words" == *" $token "* ]]; then
      say OK "cmdline $token"
    else
      say MISSING "cmdline $token" "append to the single line in $CMDLINE_FILE, then reboot"
    fi
  done
}

# check_cron <label> <crontab text> <entry>...
check_cron() {
  local label="$1" tab="$2" entry
  shift 2
  for entry in "$@"; do
    if printf '%s\n' "$tab" | grep -v '^[[:space:]]*#' | grep -qF "${entry%%|*}"; then
      say OK "cron ($label) ${entry%%|*}"
    else
      say MISSING "cron ($label) ${entry%%|*}" "${entry#*|}"
    fi
  done
}

check_crontabs() {
  local tab
  if [ "${#USER_CRON[@]}" -gt 0 ]; then
    # "no crontab for <user>" goes to stderr and means: nothing scheduled
    tab=$(crontab -l 2>&1 || true)
    check_cron "$USER" "$tab" "${USER_CRON[@]}"
  fi
  if [ "${#ROOT_CRON[@]}" -gt 0 ]; then
    if tab=$(sudo -n crontab -l -u root 2>&1); then
      check_cron root "$tab" "${ROOT_CRON[@]}"
    else
      say SKIP "cron (root): needs sudo" "sudo crontab -l -u root, or run sudo -v first"
    fi
  fi
}

# Runs each command with bash; prints the first output line on failure, so
# "permission denied" is not mistaken for a wrong setting.
check_checks() {
  local entry desc rest hint cmd out
  for entry in "${CHECKS[@]}"; do
    desc="${entry%%|*}"
    rest="${entry#*|}"
    hint="${rest%%|*}"
    cmd="${rest#*|}"
    if out=$(bash -c "$cmd" 2>&1); then
      say OK "check $desc"
    else
      say WRONG "check $desc" "$hint"
      if [ -n "$out" ]; then
        printf '        output: %s\n' "$(printf '%s\n' "$out" | head -n 1)"
      fi
    fi
  done
}

echo "host-setup: $HOST, repo $REPO_ROOT"
if [ "$APPLY" -eq 1 ]; then
  apply_packages
  apply_links
  apply_copies
  apply_boot
  apply_cmdline
fi
echo

check_packages
check_links
check_copies
check_executables
check_py_modules
check_units
check_files
check_groups
check_boot
check_cmdline
check_crontabs
check_checks

echo
if [ "$PROBLEMS" -eq 0 ]; then
  echo "All checks passed."
else
  echo "$PROBLEMS problem(s) found."
  exit 1
fi
