# ~/homelab-infra/shared/workstations/dotfiles/fish/functions/eos-mock.fish
#
# Runs the Eos desk client in a window against mock_state.json, its clock
# started at a fixed moment (DESK_DISPLAY_NOW):
#   day     the mock's own moment, so its calendar is current
#   night   a night with no meteor shower active (Leonids over, Geminids
#           not yet begun); the mock's own night is the Leonids' maximum
#   shower  a strong shower's maximum (Quadrantids), with its hint
# The mock data does not move with the clock: away from its day the
# calendar is empty. "snapshot" renders every screen to images instead.
# Needs the checkout's .venv; see eos/README.md, "Run on a workstation".
function eos-mock --description "Run the Eos desk client in a window against the mock (day|night|shower, snapshot)"
    argparse h/help r/real -- $argv
    or return 1

    if set -q _flag_help; or not contains -- "$argv[1]" '' day night shower snapshot
        echo "Usage: eos-mock [day|night|shower] [--real]" >&2
        echo "       eos-mock snapshot [dir]   (default /tmp/desk)" >&2
        return 1
    end

    # The checkout this file is linked from (install.sh)
    set -l repo (string replace -r '/shared/workstations/dotfiles/fish/functions/[^/]+$' '' (path resolve (status current-filename)))
    set -l python $repo/.venv/bin/python3
    set -l client $repo/eos/desk-display/desk_client.py
    set -l state file://$repo/eos/desk-display/mock_state.json
    if not test -x $python
        echo "eos-mock: no $python, see eos/README.md" >&2
        return 1
    end

    set -l now
    switch "$argv[1]"
        case snapshot
            set -l dir /tmp/desk
            if set -q argv[2]
                set dir $argv[2]
            end
            env DESK_DISPLAY_STATE=$state $python $client --snapshot $dir
            return
        case night
            set now 2026-12-02T22:59
        case shower
            set now 2027-01-03T22:59
        case '*'
            set now 2026-11-16T21:47
    end

    # real: the panel's physical size, needs DESK_DISPLAY_PX_PER_MM
    set -l preview dev
    if set -q _flag_real
        set preview real
    end
    env DESK_DISPLAY_BACKEND=window DESK_DISPLAY_STATE=$state DESK_DISPLAY_NOW=$now \
        DESK_DISPLAY_PREVIEW=$preview $python $client
end
