# Pandora

ClockworkPi uConsole with a Raspberry Pi CM5 (8 GB), the cyberdeck
workstation. It runs Rex's Trixie image (Debian 13, arm64) with Labwc
instead of KDE. Dotfiles come from `shared/workstations/` like on every
workstation; this folder holds what only Pandora needs.

## Files

| File | Target | Purpose |
|---|---|---|
| `dotfiles/labwc/ssh-agent-environment` | `~/.config/labwc/environment.d/ssh-agent.env` (linked by `install.sh`) | Points the desktop session at the systemd `ssh-agent` with `ksshaskpass`. No `.env` suffix in the repo: `*.env` files are treated as secrets here |
| `dotfiles/fish/conf.d/prompt-colour.fish` | `~/.config/fish/conf.d/prompt-colour.fish` (linked by `install.sh`) | Over SSH only: colours `user@host` in fish's default prompt like the bash prompt from `scripts/prompt.sh` (orange, bold) and appends its `[ws·mobile]` tag. Local sessions keep their own prompt |
| `dotfiles/fish/conf.d/fastfetch-greeting.fish` | `~/.config/fish/conf.d/fastfetch-greeting.fish` (linked by `install.sh`) | Local sessions only: fastfetch with the shared config (Asteria logo) in the first terminal of a login session, no greeting in later ones. Needs the `fastfetch` package |
| `dotfiles/labwc/autostart` | `~/.config/labwc/autostart` | Starts kanshi, swaybg, waybar, dunst and the XDG autostart entries, see "Desktop" |
| `dotfiles/labwc/environment` | `~/.config/labwc/environment` | Environment of the session, carried over from the Pi session, see "Desktop" |
| `dotfiles/labwc/rc.xml` | `~/.config/labwc/rc.xml` | Default keybinds plus the uConsole volume and brightness keys, `Super+Enter` or `Ctrl+Alt+T` foot, `Super+Space` or `Ctrl+Alt+Space` fuzzel, `Super+B` or `Ctrl+Alt+B` shows or hides the bar (Super is `Fn+Alt` on the uConsole); fonts, no corner radius |
| `dotfiles/labwc/themerc-override` | `~/.config/labwc/themerc-override` | Window borders, titlebars, menus and window switcher in the palette |
| `dotfiles/labwc/menu.xml` | `~/.config/labwc/menu.xml` | Right-click desktop menu: terminals, Homelab sites, system monitor, lock, session |
| `dotfiles/kanshi/config` | `~/.config/kanshi/config` | Rex's output profiles plus `scale 1.25` on the 720x1280 panel |
| `dotfiles/waybar/` | `~/.config/waybar/config.jsonc`, `style.css` | Top bar: `PANDORA` opens fuzzel on click (start menu), open windows, tray (Syncthing Tray), Tailscale, WLAN, CPU temperature, battery (`axp20x-battery`), clock. No tooltips: details open on click |
| `dotfiles/waybar/popup` | `~/.config/waybar/popup` | Opens or closes a foot popup under the bar: btop for WLAN, CPU and battery, a calendar for the clock. Placed by the `pandora-popup-*` window rule in `rc.xml`, without a titlebar: a second click on the value, `q`, `Esc` (calendar) or Alt+F4 closes it |
| `dotfiles/waybar/btop.conf` | `~/.config/waybar/btop.conf` | btop settings of the popups (theme `TTY` = foot's colours). `popup` runs btop on a copy in `$XDG_RUNTIME_DIR`, so btop never writes into the repo |
| `dotfiles/foot/foot.ini` | `~/.config/foot/foot.ini` | Terminal; ANSI colours from the shared Konsole scheme Asteria Neon |
| `dotfiles/fuzzel/fuzzel.ini` | `~/.config/fuzzel/fuzzel.ini` | Launcher |
| `dotfiles/dunst/dunstrc` | `~/.config/dunst/dunstrc` | Notifications |
| `dotfiles/background/grid.png` | `~/.local/share/backgrounds/pandora-grid.png` | 40x40 background tile: graphite with a faint teal grid line |

The persistent journal comes from `shared/workstations/journald/` like on
every workstation; on Pandora it also overrides the image's
`Storage=volatile`.

## ssh-agent

On the CachyOS workstations `environment.d/ssh-agent.conf` sets the agent
socket and `ksshaskpass` for the whole session. On Pandora two things differ:

- Debian's `ssh-agent.socket` listens on `%t/openssh_agent` and sets that
  path in the systemd user environment, overriding the Arch path from
  `ssh-agent.conf`. The agent itself still gets `SSH_ASKPASS` from it.
- Labwc does not read the systemd user environment. It reads
  `~/.config/labwc/environment` and `environment.d/*.env`, hence the
  link `ssh-agent.env`. Labwc reads it only at start: log out and in after a
  change.

Not in the repo, set by hand once (system file): the Debian session start
wraps the desktop in its own `ssh-agent` without `SSH_ASKPASS`, so every
confirm would be refused. Turn it off:

```bash
sudo sed -i 's/^use-ssh-agent$/no-use-ssh-agent/' /etc/X11/Xsession.options
systemctl --user enable --now ssh-agent.socket
```

Check after the next login, in a terminal on the device:
`echo $SSH_AUTH_SOCK` prints `/run/user/<uid>/openssh_agent`, and the
second `ssh mnemosyne true` opens a Yes/No dialog instead of asking for the
passphrase.

## Desktop

Pandora runs the plain `labwc` session, not the Pi session `rpd-labwc`
(#161). `/usr/bin/labwc-pi` starts `labwc -m`, which merges Rex's
`/etc/xdg/labwc/autostart` into every session, and that file keeps
`wf-panel-pi` and `pcmanfm-pi` running under `lwrespawn`: a user file cannot
replace them. Without `-m` labwc reads only the first `autostart`, `rc.xml`
and `environment` it finds, `~/.config/labwc` first (labwc-config(5)). So
`labwc/autostart` and `labwc/environment` carry over what the Pi session
provides: kanshi, `lxsession-xdg-autostart`, Rex's environment lines,
`WLR_DRM_FORCE_LIBLIFTOFF=1` from `labwc-pi` and `QT_QPA_PLATFORMTHEME=qt5ct`
from `/usr/bin/setup_env`. An upgrade that changes those system files is not
picked up: compare them after Rex's image updates the Pi desktop.

## WLAN power save

brcmfmac turns WLAN power save on, and the sleeping radio misses ARP
broadcasts: other LAN hosts get `No route to host` for Pandora until
Pandora itself sends them something (Tailscale still works, it connects
outward). `shared/networkmanager/50-wifi-powersave-off.conf`, shared with
Eos and Hephaestus, turns it off. Reachability on the LAN wins over battery
runtime. Copied by hand until `host-setup.sh` has a `pandora)` branch
(#149):

```bash
sudo cp ~/Projects/Gitea/homelab-infra/shared/networkmanager/50-wifi-powersave-off.conf /etc/NetworkManager/conf.d/
sudo reboot
```

Check after the boot: the last line of
`journalctl -b -k --grep power_mgmt` says `power save disabled`. The image
has no `iw`.

Look: teal `#2DD4BF` on graphite `#0A0E0F`, square, 1 px lines, no blur,
shadows or animation. The formats share no variables, so each file carries
the colours itself. The output scale is 1.25, set in kanshi: kanshi
re-applies its profile on output changes and would undo a `wlr-randr` call.

Don't use the Pi tools "Appearance Settings" and "Screen Configuration"
anymore: they write `rc.xml`, `themerc-override` and the kanshi config,
which are links into this repo.

Packages (by hand until `host-setup.sh` has a `pandora)` branch, #149):

```bash
sudo apt install waybar fuzzel foot fonts-jetbrains-mono fonts-inter papirus-icon-theme btop fastfetch
```

`btop` serves the bar popups, `fastfetch` the fish greeting, the calendar
popup uses `python3`; both
`python3` and `swaylock` (the menu's Lock) come with the image.

GTK 3 on Wayland takes theme, icons and font from gsettings, not from
`~/.config/gtk-3.0/settings.ini`. Set once (dconf, not a file):

```bash
gsettings set org.gnome.desktop.interface color-scheme prefer-dark
gsettings set org.gnome.desktop.interface gtk-theme Adwaita-dark
gsettings set org.gnome.desktop.interface accent-color teal
gsettings set org.gnome.desktop.interface icon-theme Papirus-Dark
gsettings set org.gnome.desktop.interface font-name 'Inter 10'
```

Switch the session: link the files, then point LightDM's autologin at
`labwc` (`install.sh` moves the files the Pi tools wrote to
`~/.dotfiles-backup/<timestamp>/`):

```bash
ps -eo args > ~/session-rpd.txt    # processes of the Pi session, to compare
~/Projects/Gitea/homelab-infra/shared/workstations/install.sh --dry-run
~/Projects/Gitea/homelab-infra/shared/workstations/install.sh
sudo sed -i 's/^autologin-session=rpd-labwc$/autologin-session=labwc/; s/^user-session=rpd-labwc$/user-session=labwc/' /etc/lightdm/lightdm.conf
sudo systemctl restart lightdm
```

Check after the switch, against `~/session-rpd.txt`: `kanshi`, `waybar`,
`swaybg`, `dunst`, exactly one polkit agent, `pwrkey`, ntfyDesktop and
Syncthing Tray run; an X11 app starts (`xwayauth` is an XDG autostart entry
for `rpd-wayland` only); the volume and brightness keys work.

Rollback, over `ssh pandora`: set both LightDM lines back to `rpd-labwc` and
restart LightDM. The Pi session merges `~/.config/labwc` in, so for its old
look also move the labwc and kanshi files from `~/.dotfiles-backup/` back.

## Image leftovers

Rex's image ships fixed SSH host keys and a fixed `/etc/machine-id`, shared
by everyone who flashed it. After every flash, before the first SSH login
from another device:

```bash
sudo rm /etc/ssh/ssh_host_*
sudo ssh-keygen -A
sudo sshd -t && sudo systemctl restart ssh
sudo rm /etc/machine-id
sudo systemd-machine-id-setup
```

Then reboot, and on every client replace the old host key entry
(`ssh-keygen -R <ip>`). These steps belong in a `pandora)` branch of
`shared/scripts/host-setup.sh` (#149).
