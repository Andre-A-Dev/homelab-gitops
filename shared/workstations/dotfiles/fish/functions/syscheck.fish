# ~/homelab-infra/shared/workstations/dotfiles/fish/functions/syscheck.fish
#
# Quick health check after an update (sysup): reboot needed, failed units,
# pending .pacnew/.pacsave files, orphans, errors in this boot, btrfs usage,
# latest snapshots. Reads only, changes nothing. The last two sections need
# sudo (snapper's root config allows no users), so they run last.
function syscheck --description "Quick post-update system health check"
    # A kernel upgrade removes the running kernel's module directory
    if not test -d /usr/lib/modules/(uname -r)
        set_color yellow; echo "!! Kernel updated — reboot required"; set_color normal
    end

    # Empty output reads like a missing check, so empty sections say "none";
    # only when the command succeeded, a failure shows its own error instead
    echo "== Failed system units =="
    if set -l out (systemctl --failed --no-legend --plain)
        test -n "$out"; and printf '%s\n' $out; or echo none
    end

    echo "== Failed user units =="
    if set -l out (systemctl --user --failed --no-legend --plain)
        test -n "$out"; and printf '%s\n' $out; or echo none
    end

    echo "== Pending .pacnew/.pacsave files (merge with: sudo pacdiff) =="
    if set -l out (pacdiff --output)
        test -n "$out"; and printf '%s\n' $out; or echo none
    end

    echo "== Orphaned packages =="
    pacman -Qdtq; or echo none

    echo "== Errors in this boot (last 15, some are harmless) =="
    journalctl -b -p err --no-pager | tail -n 15

    echo "== Btrfs usage =="
    sudo btrfs filesystem usage -h / | head -n 8

    echo "== Latest snapshots =="
    sudo snapper -c root list | tail -n 5
end
