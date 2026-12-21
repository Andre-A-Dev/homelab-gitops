## What is tracked here

All files are linked into place by [`../install.sh`](../README.md#installsh).

| Path | Purpose |
|---|---|
| [`ssh_config`](ssh_config) | SSH client config covering all homelab hosts (private, not in the public mirror) |
| [`git/gitconfig`](git/gitconfig) | Git config, linked to `~/.gitconfig`: Meld as diff and merge tool, includes `~/.gitconfig.local` for the identity and, for repos under `~/Projects/Github/`, `~/.config/git/github.inc` for the GitHub identity (both kept out of the repo) |
| [`fish/config.fish`](fish/config.fish) | Fish config, linked to `~/.config/fish/config.fish`: CachyOS defaults (where installed), `~/.local/bin` on `PATH`, `lumux` alias, `sync-public` abbreviation, `EDITOR=nano`, LM Studio CLI on `PATH` |
| [`fish/functions/sysup.fish`](fish/functions/sysup.fish) | `sysup [paru args]`: full update (`paru -Syu`, then `flatpak update`), then `checkrebuild` lists AUR packages that need a rebuild; run `syscheck` afterwards |
| [`fish/functions/syscheck.fish`](fish/functions/syscheck.fish) | `syscheck`: read-only check after an update: reboot needed (running kernel's modules gone), failed system and user units, pending `.pacnew`/`.pacsave`, orphans, errors in this boot, btrfs usage, latest `root` snapshots. The last two need sudo |
| [`fish/functions/alertmanager-tunnel.fish`](fish/functions/alertmanager-tunnel.fish) | `alertmanager-tunnel [host]`: SSH tunnel to Alertmanager (`http://localhost:19093`) for silences, since `alertmanager.home` is read-only. Host defaults to `mnemosyne`, away from home `mnemosyne-ts` |
| [`fish/functions/eos-panel.fish`](fish/functions/eos-panel.fish) | `eos-panel on\|off\|status [host]`: turn the Eos desk panel off (marker file `~/.config/desk-display.off`, client stopped, backlight 0, stays off through reboots and deploys) and on again. Host defaults to `eos`, away from home `eos-ts`; see `eos/README.md` "Service" |
| [`fish/functions/eos-mock.fish`](fish/functions/eos-mock.fish) | `eos-mock [day\|night\|shower] [--real]`: run the Eos desk client in a window against `mock_state.json`, its clock at the mock's day, a night without a meteor shower or a Quadrantids maximum; `eos-mock snapshot [dir]` renders every screen. Needs the checkout's `.venv`; see `eos/README.md` "Run on a workstation" |
| [`fish/functions/pandora-clip.fish`](fish/functions/pandora-clip.fish) | `pandora-clip send\|get [host]`: copy the clipboard to Pandora or fetch Pandora's clipboard, over SSH with `wl-clipboard` on both ends. Runs on the workstation in both directions (no SSH server there). Host defaults to `pandora`, away from home `pandora-ts` |
| [`fish/functions/homelab-keys.fish`](fish/functions/homelab-keys.fish) | `homelab-keys open [main\|backup]` / `homelab-keys close`: open and lock the offline key stick at `/mnt/keys`, see RUNBOOK "Offline key stick" |
| [`environment.d/ssh-agent.conf`](environment.d/ssh-agent.conf) | Session-wide `ssh-agent` socket + ksshaskpass, see RUNBOOK "Set up Claude Code read-only SSH" |
| [`environment.d/node-ca.conf`](environment.d/node-ca.conf) | `NODE_EXTRA_CA_CERTS` to the system bundle, so Node processes (VS Code extensions) trust the Caddy roots, see RUNBOOK "Import Caddy root certificate on a new device" |
| [`claude/CLAUDE.md`](claude/CLAUDE.md) | Claude Code user instructions for all projects, linked to `~/.claude/CLAUDE.md` |
| [`claude/settings.json`](claude/settings.json) | Claude Code user settings, linked to `~/.claude/settings.json` |
| [`autostart/`](autostart/) | XDG autostart entries for Syncthing Tray and ntfyDesktop, linked into `~/.config/autostart/` |
| [`kando/`](kando/) | Kando pie menu (Flatpak): `config.json` and `menus.json` plus the Flatpak override that lets the sandbox reach them (private, not in the public mirror) |
| [`prusaslicer/print/`](prusaslicer/print/) | PrusaSlicer user print presets (Flatpak), linked to `~/.var/app/com.prusa3d.PrusaSlicer/config/PrusaSlicer/print/`; PrusaSlicer saves new ones there. `filament/` and `printer/` hold no user preset yet and are not linked; physical printers stay local (host, PrusaLink login) |
| [`konsole/Main.profile`](konsole/Main.profile) | Konsole terminal profile (Hack 10, Asteria Neon colours, teal block cursor), linked to `~/.local/share/konsole/Main.profile`. The default profile is set in `~/.config/konsolerc`, which stays local (window state); bookmarks stay local too |
| [`konsole/Asteria-Neon.colorscheme`](konsole/Asteria-Neon.colorscheme) | Konsole colour scheme of `Main.profile`: slate background (blue-grey, low saturation), teal accent, 95 % opacity with blur (KWin), linked to `~/.local/share/konsole/Asteria-Neon.colorscheme` |
| [`kde/Asteria-Neon.colors`](kde/Asteria-Neon.colors) | KDE colour scheme from the same palette as the Konsole scheme: slate windows and views, teal selection and accent with dark text, the terminal's ANSI colours for links and states; meant for the Breeze style and window decoration. Linked to `~/.local/share/color-schemes/Asteria-Neon.colors`; the active scheme is set in `~/.config/kdeglobals`, which stays local |
| [`kde/look-and-feel/Asteria-Neon/`](kde/look-and-feel/Asteria-Neon/) | KDE global theme "Asteria Neon", linked to `~/.local/share/plasma/look-and-feel/Asteria-Neon/`: the colour scheme above, Breeze style, Plasma style and window decoration, plus the icon theme `Breeze Chameleon Dark`, the cursor theme `PearDarkCursors` and the window switcher `modern_informative`. Those three come from the KDE Store and are installed per workstation (System Settings > Get New…); a missing one falls back to the default without a warning. No desktop layout and no preview image: the layout holds per-host panels and widget settings |
| [`code-oss/asteria-neon/`](code-oss/asteria-neon/) | Colour theme extension from the same palette, for Code - OSS and VSCodium (both read `~/.vscode-oss/extensions/`): slate workbench, teal accent, the Konsole ANSI colours in the integrated terminal; syntax: keywords violet, strings green, functions blue, types light teal, numbers and constants yellow, comments grey italic, invalid code red. Linked to `~/.vscode-oss/extensions/local.asteria-neon`; Code - OSS selects it in `code-oss/settings.json`, VSCodium in its own local settings |
| [`code-oss/settings.json`](code-oss/settings.json) | Code - OSS user settings, linked to `~/.config/Code - OSS/User/settings.json`; Code - OSS has no Settings Sync, so the repo syncs them. The settings UI writes through the link, so its changes show up as diffs here. Keybindings and installed extensions stay local |
| [`obsidian/asteria-neon/`](obsidian/asteria-neon/) | Obsidian theme "Asteria Neon" from the same palette, dark only: slate editor and sidebars, teal accent and headings with dark text on teal, internal links teal, external links blue, tags yellow (graph included), callouts in the Konsole ANSI colours, bold in the intense white, quotes grey italic, code blocks in Hack with the syntax colours of the Code - OSS theme. Sets CSS variables only. Linked to `~/Documents/ObsidianVault/Main/.obsidian/themes/Asteria Neon/`; select it once in Settings > Appearance > Themes |
| [`fastfetch/`](fastfetch/) | fastfetch config, linked to `~/.config/fastfetch/`: the Asteria mark as text logo (`asteria.txt`) in place of the distro logo, in ANSI colours so the terminal scheme sets the shades; default module list. On CachyOS the fish greeting runs fastfetch |
| [`nvim/`](nvim/) | Neovim config (0.12+), linked to `~/.config/nvim/`: built-in plugin manager `vim.pack` with snacks.nvim (file picker, lazygit window), gitsigns.nvim and claudecode.nvim, built-in LSP client; see "Neovim" |
| [`retroarch/steam-controller-hid-steam.cfg`](retroarch/steam-controller-hid-steam.cfg) | RetroArch controller profile for the Steam Controller through `hid-steam`, linked into `~/.config/retroarch/autoconfig/udev/`; see `../README.md` "Steam Controller" |

## SSH config

Linked to `~/.ssh/config`.

Covers:
- `mnemosyne` / `boreas` / `hephaestus` / `daidalos` / `eos` / `pandora` — LAN
  hosts by IP
- `git.home` — Gitea SSH on port 2222 via Mnemosyne's Tailscale IP (the remote
  LAN shares the subnet, so the LAN IP is unreachable there)
- `mnemosyne-ts` / `boreas-ts` / `hephaestus-ts` / `daidalos-ts` / `eos-ts` /
  `pandora-ts` — Tailscale FQDN entries
- `zephyros` — Tailscale IP (remote node, no LAN access)
- `<host>-ro` — read-only user `claude-ro` for Claude Code, via Tailscale IP

## Claude Code

Only the user-level config is linked. Everything else in `~/.claude/` stays
local: `.credentials.json` holds the login token, and the session transcripts
(`projects/*/*.jsonl`) are keyed by the absolute repo path and full of tool
output.

Claude Code writes `settings.json` itself (`/config`, `/model`, effort), so
such changes show up in `git diff` like the KDE ones.

The auto-memory (`~/.claude/projects/<encoded-repo-path>/memory/`) is synced
between the workstations and Mnemosyne by Syncthing, not by this repo: it
holds private notes that must not reach the public mirror. Both workstations
need the repo at the same absolute path, or the encoded folder names differ.
Each Syncthing folder is the `memory/` directory itself, never the project
directory above it: that would sync the session transcripts to every device
and into Mnemosyne's nightly backup, which archives the folders under
`/mnt/codex/syncthing/claude/memory/`.

## Neovim

`nvim/init.lua` needs Neovim 0.12 or later (`vim.pack`, `vim.lsp.config`).
Arch ships it; Debian 13 has 0.10, so Pandora runs the official arm64
tarball (`pandora/README.md` "Neovim"). `EDITOR` stays `nano`.

Packages: `neovim lazygit ripgrep`, plus the language servers wanted
(`python-lsp-server bash-language-server yaml-language-server` on Arch,
`python3-pylsp` on Debian, which has no package for the other two). Each
server starts only where its program is installed. No Nerd Font needed:
the picker and lazygit icons are off.

Plugins (snacks.nvim, gitsigns.nvim, claudecode.nvim) follow their newest
release tag and are pinned in `nvim/nvim-pack-lock.json`:

- First start on a workstation: Neovim asks to install them, at the
  lockfile's revisions.
- `:packupdate` shows the pending updates; `:write` applies them and
  rewrites the lockfile through the link, so it shows up in `git diff`.
- Another workstation after a pull with a changed lockfile:
  `:packupdate ++lockfile`.

Leader is Space. `<leader>ff`/`fg`/`fb` files, grep, buffers;
`<leader>gg` lazygit; `]c`/`[c` and `<leader>h…` hunks (stage, reset,
preview, blame); `<leader>a…` Claude Code (`ac` toggle, `as` send the
selection, `aa`/`ad` accept or deny a proposed diff). LSP keeps Neovim's
defaults (`K`, `grn`, `gra`, `grr`, `gO`).

claudecode.nvim runs the `claude` CLI in a split and connects to it like
the VS Code extension, so the CLI's settings and sandbox apply unchanged.

Prose mode: a Neovim started by Claude Code (`CLAUDECODE` set, e.g. the
prompt editor behind `Ctrl+G` when `VISUAL` is `nvim`, as on Pandora)
turns on spell check for German and English and completion as you type,
from the text and both spell dictionaries (`'autocomplete'`, `kspell`).
`Ctrl+N`/`Ctrl+P` move, `Ctrl+Y` accepts; Enter keeps the typed text
and breaks the line.
`]s`/`[s` jump between misspelled words, `z=` lists corrections.
