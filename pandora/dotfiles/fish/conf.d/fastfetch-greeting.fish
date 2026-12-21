# Local sessions only: fastfetch as greeting in the first interactive shell
# of a login session, a plain prompt in every later window. Over SSH fish
# keeps its default greeting.
# The marker lives in $XDG_RUNTIME_DIR (tmpfs) and carries logind's session
# ID, so the next login greets again even while the runtime directory
# survives (lingering, an open SSH session). Quoted: unquoted, an unset ID
# would expand the whole path to nothing.
if status is-interactive; and not set -q SSH_TTY
    function fish_greeting
        set -q XDG_RUNTIME_DIR; or return
        set -l marker "$XDG_RUNTIME_DIR/fastfetch-greeted-$XDG_SESSION_ID"
        test -e $marker; and return
        touch $marker
        fastfetch
    end
end
