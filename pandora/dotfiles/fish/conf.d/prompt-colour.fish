# user@host in fish's default prompt in Pandora's colour from the bash prompt
# (scripts/prompt.sh: 1;38;5;208 = bold #ff8700), host also over SSH.
# Global, so it shadows universal fish_color_* values.
set -g fish_color_user --bold ff8700
set -g fish_color_host --bold ff8700
set -g fish_color_host_remote --bold ff8700
