# Over SSH only: user@host in fish's default prompt in Pandora's colour from
# the bash prompt (scripts/prompt.sh: 1;38;5;208 = bold #ff8700) plus its
# [role·site] tag. Local sessions keep their own prompt.
# sshd sets SSH_TTY for sessions with a terminal; fish's prompt_login checks
# the same variable to pick fish_color_host_remote.
if set -q SSH_TTY
    # Global, so it shadows universal fish_color_* values
    set -g fish_color_user --bold ff8700
    set -g fish_color_host_remote --bold ff8700

    # The guard keeps a second `source` of this file from copying the wrapper
    # onto itself (endless recursion). `set_color normal`, not `--reset`:
    # Debian's fish 4.0 does not know that option.
    functions -q __default_prompt_login
    or functions --copy prompt_login __default_prompt_login
    function prompt_login
        __default_prompt_login
        echo -n -s ' ' (set_color $fish_color_user) '[ws·mobile]' (set_color normal)
    end
end
