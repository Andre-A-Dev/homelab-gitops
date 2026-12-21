# Ctrl+G in Claude Code edits the prompt in $VISUAL: nvim with spell check
# and word completion (shared/workstations/dotfiles/nvim/init.lua, "Prose").
# Set for claude only: git prefers VISUAL over EDITOR and stays on nano.
function claude --wraps claude --description 'Claude Code with nvim as prompt editor'
    VISUAL=nvim command claude $argv
end
