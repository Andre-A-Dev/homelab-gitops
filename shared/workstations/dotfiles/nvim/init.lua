-- Neovim config for every workstation, linked to ~/.config/nvim by
-- shared/workstations/install.sh. Needs Neovim 0.12+ (vim.pack, vim.lsp.config).
-- Plugins are pinned in nvim-pack-lock.json next to this file; vim.pack writes
-- it through the link, so plugin updates show up in `git diff`.

vim.g.mapleader = ' '
vim.g.maplocalleader = ' '

vim.o.number = true
vim.o.signcolumn = 'yes'   -- room for git and diagnostic signs, no text jumping
vim.o.undofile = true
vim.o.ignorecase = true
vim.o.smartcase = true
vim.o.splitright = true
vim.o.splitbelow = true
vim.o.scrolloff = 4
vim.o.confirm = true
vim.o.expandtab = true
vim.o.shiftwidth = 2       -- ftplugins override it (Python: 4)
vim.o.list = true          -- show tabs and trailing whitespace
vim.o.listchars = 'tab:» ,trail:·,nbsp:␣'
vim.o.completeopt = 'menuone,noselect,popup'

-- Plugins ---------------------------------------------------------------------

local gh = function(repo) return 'https://github.com/' .. repo end
local release = vim.version.range('*')   -- newest semver tag, not the branch head

vim.pack.add({
  { src = gh('folke/snacks.nvim'), version = release },
  { src = gh('lewis6991/gitsigns.nvim'), version = release },
  { src = gh('coder/claudecode.nvim'), version = release },
})

-- snacks: file picker, lazygit window, terminal for claudecode. Icons off: they
-- need a Nerd Font, which not every workstation has.
require('snacks').setup({
  picker = { enabled = true, icons = { files = { enabled = false } } },
  lazygit = { enabled = true, config = { gui = { nerdFontsVersion = '' } } },
  terminal = { enabled = true },
})

local map = vim.keymap.set
map('n', '<leader>ff', function() Snacks.picker.files() end, { desc = 'Find files' })
map('n', '<leader>fg', function() Snacks.picker.grep() end, { desc = 'Grep' })
map('n', '<leader>fb', function() Snacks.picker.buffers() end, { desc = 'Buffers' })
map('n', '<leader>gg', function() Snacks.lazygit() end, { desc = 'lazygit' })

require('gitsigns').setup({
  on_attach = function(bufnr)
    local gs = require('gitsigns')
    local function bmap(mode, lhs, rhs, desc)
      map(mode, lhs, rhs, { buffer = bufnr, desc = desc })
    end
    bmap('n', ']c', function() gs.nav_hunk('next') end, 'Next hunk')
    bmap('n', '[c', function() gs.nav_hunk('prev') end, 'Previous hunk')
    bmap('n', '<leader>hs', gs.stage_hunk, 'Stage hunk')
    bmap('n', '<leader>hr', gs.reset_hunk, 'Reset hunk')
    bmap('v', '<leader>hs', function() gs.stage_hunk({ vim.fn.line('.'), vim.fn.line('v') }) end, 'Stage lines')
    bmap('v', '<leader>hr', function() gs.reset_hunk({ vim.fn.line('.'), vim.fn.line('v') }) end, 'Reset lines')
    bmap('n', '<leader>hp', gs.preview_hunk, 'Preview hunk')
    bmap('n', '<leader>hb', function() gs.blame_line({ full = true }) end, 'Blame line')
  end,
})

-- claudecode: the claude CLI in a split, connected like the VS Code extension
-- (selection as context, proposed edits as diffs). The CLI keeps its own
-- settings, sandbox included.
require('claudecode').setup({})
map('n', '<leader>ac', '<cmd>ClaudeCode<cr>', { desc = 'Toggle Claude' })
map('n', '<leader>af', '<cmd>ClaudeCodeFocus<cr>', { desc = 'Focus Claude' })
map('n', '<leader>ar', '<cmd>ClaudeCode --resume<cr>', { desc = 'Resume Claude' })
map('n', '<leader>aC', '<cmd>ClaudeCode --continue<cr>', { desc = 'Continue Claude' })
map('n', '<leader>ab', '<cmd>ClaudeCodeAdd %<cr>', { desc = 'Add buffer to Claude' })
map('v', '<leader>as', '<cmd>ClaudeCodeSend<cr>', { desc = 'Send selection to Claude' })
map('n', '<leader>aa', '<cmd>ClaudeCodeDiffAccept<cr>', { desc = 'Accept diff' })
map('n', '<leader>ad', '<cmd>ClaudeCodeDiffDeny<cr>', { desc = 'Deny diff' })

-- LSP -------------------------------------------------------------------------
-- Built-in client, no nvim-lspconfig. Each server starts only where it is
-- installed: Debian packages pylsp only, Arch all three. Default keymaps:
-- K hover, grn rename, gra code action, grr references, gO symbols.

local servers = {
  pylsp = { cmd = { 'pylsp' }, filetypes = { 'python' }, root_markers = { 'pyproject.toml', '.git' } },
  bashls = { cmd = { 'bash-language-server', 'start' }, filetypes = { 'sh', 'bash' }, root_markers = { '.git' } },
  yamlls = { cmd = { 'yaml-language-server', '--stdio' }, filetypes = { 'yaml' }, root_markers = { '.git' } },
}
for name, cfg in pairs(servers) do
  vim.lsp.config(name, cfg)
  if vim.fn.executable(cfg.cmd[1]) == 1 then
    vim.lsp.enable(name)
  end
end

vim.diagnostic.config({ virtual_text = { current_line = true } })

-- Completion as you type; Ctrl-N/Ctrl-P to move, Ctrl-Y to accept.
vim.api.nvim_create_autocmd('LspAttach', {
  group = vim.api.nvim_create_augroup('user.lsp', {}),
  callback = function(ev)
    local client = assert(vim.lsp.get_client_by_id(ev.data.client_id))
    if client:supports_method('textDocument/completion') then
      vim.lsp.completion.enable(true, client.id, ev.buf, { autotrigger = true })
    end
  end,
})

-- Prose -----------------------------------------------------------------------
-- Started by Claude Code (Ctrl+G edits the prompt in $VISUAL, which Pandora's
-- `claude` wrapper points at nvim): spell check in German and English, and
-- word completion as you type from the text and both spell dictionaries.
-- VimEnter, because the spellfile plugin that offers to download the missing
-- German dictionary loads only after init.lua.
if vim.env.CLAUDECODE then
  vim.api.nvim_create_autocmd('VimEnter', {
    group = vim.api.nvim_create_augroup('user.prose', {}),
    callback = function()
      vim.o.spell = true
      vim.o.spelllang = 'de,en'
      vim.o.complete = '.^5,kspell^5'   -- at most 5 words from each source
      vim.o.autocomplete = true
    end,
  })
end
