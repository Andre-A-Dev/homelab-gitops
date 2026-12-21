# ~/homelab-infra/shared/workstations/dotfiles/fish/functions/pandora-clip.fish
#
# Moves the clipboard between this workstation and Pandora over SSH, with
# wl-clipboard on both ends. Both directions run here: the workstations run
# no SSH server, so Pandora cannot push. The SSH session has no Wayland
# environment, hence XDG_RUNTIME_DIR and WAYLAND_DISPLAY for Labwc's socket.
# --no-newline on wl-paste: without it every hop appends a newline.
function pandora-clip --description "Send the clipboard to Pandora or fetch Pandora's clipboard"
    # LAN alias by default; away from home: pandora-clip send pandora-ts
    set -l host pandora
    if set -q argv[2]
        set host $argv[2]
    end
    # Single quotes: $(id -u) expands on Pandora, not here
    set -l wl 'env XDG_RUNTIME_DIR=/run/user/$(id -u) WAYLAND_DISPLAY=wayland-0'

    switch "$argv[1]"
        case send
            wl-paste --no-newline | ssh $host "$wl wl-copy"
        case get
            ssh $host "$wl wl-paste --no-newline" | wl-copy
        case '*'
            echo "Usage: pandora-clip send|get [host]" >&2
            return 1
    end
end
