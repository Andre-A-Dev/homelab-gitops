# user@host in fish's default prompt in Pandora's colour from the bash prompt
# (scripts/prompt.sh: 1;38;5;208 = bold #ff8700), host also over SSH.
# Global, so it shadows universal fish_color_* values.
set -g fish_color_user --bold ff8700
set -g fish_color_host --bold ff8700
set -g fish_color_host_remote --bold ff8700

# Same [role·site] tag as scripts/prompt.sh, appended to fish's prompt_login.
# The guard keeps a second `source` of this file from copying the wrapper
# onto itself (endless recursion).
functions -q __default_prompt_login
or functions --copy prompt_login __default_prompt_login
function prompt_login
    __default_prompt_login
    echo -n -s ' ' (set_color $fish_color_user) '[ws·mobile]' (set_color --reset)
end
