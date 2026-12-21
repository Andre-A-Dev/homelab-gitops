# ~/homelab-infra/shared/workstations/dotfiles/fish/functions/sysup.fish
function sysup --description "Full system update (paru, Flatpak) + AUR rebuild check"
    paru -Syu $argv
    echo -e "\n--- Flatpak updates ---"
    flatpak update
    echo -e "\n--- AUR packages needing rebuild ---"
    checkrebuild
end