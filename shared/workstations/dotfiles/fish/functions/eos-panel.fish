# ~/homelab-infra/shared/workstations/dotfiles/fish/functions/eos-panel.fish
#
# Turns the Eos desk panel off and on over SSH. "off" leaves the marker
# ~/.config/desk-display.off and stops the desk client, which leaves the
# backlight at 0; with the marker the unit does not start, not even at boot,
# and the webhook handler leaves it off. "on" removes the marker and starts
# the client. Not "systemctl disable": the unit is a link into the checkout,
# and disabling it removes the link. See eos/README.md, "Service".
function eos-panel --description "Turn the Eos desk panel off or on (off survives reboots and deploys)"
    # LAN alias by default; away from home: eos-panel off eos-ts
    set -l host eos
    if set -q argv[2]
        set host $argv[2]
    end

    switch "$argv[1]"
        case off
            ssh $host 'touch ~/.config/desk-display.off && systemctl --user stop desk-display'
        case on
            ssh $host 'rm -f ~/.config/desk-display.off && systemctl --user start desk-display'
        case status
            # is-active prints the state; its exit code does not matter here
            ssh $host 'echo "desk-display: $(systemctl --user is-active desk-display), switched $([ -e ~/.config/desk-display.off ] && echo off || echo on); backlight $(cat /sys/class/backlight/panel_backlight@1/brightness)/31"'
        case '*'
            echo "Usage: eos-panel on|off|status [host]" >&2
            return 1
    end
end
