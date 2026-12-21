# CachyOS only; on Debian (Pandora) the file does not exist
if test -f /usr/share/cachyos-fish-config/cachyos-config.fish
    source /usr/share/cachyos-fish-config/cachyos-config.fish
end
# Repo commands linked by install.sh; on CachyOS cachyos-config.fish adds it too
fish_add_path -g ~/.local/bin

# overwrite greeting
# potentially disabling fastfetch
#function fish_greeting
#    # smth smth
#end
alias lumux="source ~/.venv/lumux/bin/activate.fish && python -m lumux"

# Public mirror clone as the default target; expands on space, so the full
# command is visible before it runs (see shared/workstations/README.md)
abbr -a sync-public 'sync-public ~/Projects/Github/homelab-gitops'

# sudoedit and git fall back to vi, which CachyOS does not install
set -gx EDITOR nano

# Added by LM Studio CLI (lms)
set -gx PATH $PATH /home/<user>/.lmstudio/bin
# End of LM Studio CLI section

