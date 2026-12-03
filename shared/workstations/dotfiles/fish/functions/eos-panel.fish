# ~/homelab-infra/shared/workstations/dotfiles/fish/functions/eos-panel.fish
#
# Turns the Eos desk panel off and on over SSH. "off" disables the desk
# client, which leaves the backlight at 0; it stays off through reboots and
# deploys (the webhook handler restarts only an enabled client). "on"
# enables and starts it again. See eos/README.md, "Service".
function eos-panel --description "Turn the Eos desk panel off or on (off survives reboots and deploys)"
    # LAN alias by default; away from home: eos-panel off eos-ts
    set -l host eos
    if set -q argv[2]
        set host $argv[2]
    end

    switch "$argv[1]"
        case off
            ssh $host 'systemctl --user disable --now desk-display'
        case on
            ssh $host 'systemctl --user enable --now desk-display'
        case status
            # is-enabled/is-active print their state; their exit codes do not matter here
            ssh $host 'echo "desk-display: $(systemctl --user is-enabled desk-display), $(systemctl --user is-active desk-display); backlight $(cat /sys/class/backlight/panel_backlight@1/brightness)/31"'
        case '*'
            echo "Usage: eos-panel on|off|status [host]" >&2
            return 1
    end
end
