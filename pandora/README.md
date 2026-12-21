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
| `dotfiles/fish/functions/claude.fish` | `~/.config/fish/functions/claude.fish` (linked by `install.sh`) | Starts Claude Code with `VISUAL=nvim`, so `Ctrl+G` writes the prompt in Neovim with spell check and word completion, see "Neovim". Only for `claude`: git prefers `VISUAL` over `EDITOR` and stays on nano |
| `dotfiles/labwc/autostart` | `~/.config/labwc/autostart` | Starts kanshi, swaybg, waybar, dunst, the cliphist watchers and the XDG autostart entries, see "Desktop" |
| `dotfiles/labwc/environment` | `~/.config/labwc/environment` | Environment of the session, carried over from the Pi session, see "Desktop" |
| `dotfiles/labwc/rc.xml` | `~/.config/labwc/rc.xml` | Keybinds (see "Keybinds"), run or raise for Firefox, Obsidian and aerc, notifications through `dunstctl`, every normal window opens maximized, without a titlebar; dialogs keep one with only minimize and close; the bar popups out of the window switcher; fonts, no corner radius; right button held plus trackball scrolls |
| `dotfiles/labwc/speak-status` | `~/.config/labwc/speak-status` (linked by `install.sh`) | Speaks the time and the battery level in English with espeak-ng; a second press stops it, `--print` prints the sentence instead. Problems show up as a notification. Needs the `espeak-ng` package |
| `dotfiles/labwc/speak-status.conf` | `~/.config/labwc/speak-status.conf` (linked by `install.sh`) | Voice (`SPEAK_VOICE`) and speed (`SPEAK_SPEED`) of `speak-status`; takes effect with the next key press |
| `dotfiles/labwc/clipboard-history` | `~/.config/labwc/clipboard-history` (linked by `install.sh`) | `pick` or `delete` an entry of the clipboard history in fuzzel; `Esc` or an empty history changes nothing. The two `wl-paste --watch cliphist store` lines in `autostart` keep the newest 30 entries, in plain text in `~/.cache/cliphist/db`: also copied passwords, unless the source marks them sensitive. `cliphist wipe` empties it. Needs the `cliphist` package |
| `dotfiles/labwc/night-light` | `~/.config/labwc/night-light` (linked by `install.sh`) | Switches a warm colour filter (3500 K) on or off, started from fuzzel as "Night light". The filter is a background `gammastep -O`: labwc drops the gamma ramps when it exits, so the next start kills it. Manual only, no schedule, and off again after a new login. Problems show up as a notification. Needs the `gammastep` package |
| `dotfiles/labwc/themerc-override` | `~/.config/labwc/themerc-override` | Window borders, titlebars, menus and window switcher in the palette, the menu sized and coloured like fuzzel with teal headings; large, spaced titlebar buttons for the trackball |
| `dotfiles/labwc/menu.xml` | `~/.config/labwc/menu.xml` | Desktop menu (right click on the desktop, click on `PANDORA`, `Super+M`) in three sections: APPS (terminal, Firefox, Obsidian, aerc with its own app_id for `Super+E`), GO (window list, SSH to the servers over their `-ts` aliases, Homelab sites and Pandora's Syncthing GUI, since the tray icon needs the trackball), SYSTEM (status, show desktop, extras: night light, calendar, fuzzel, reconfigure, restart bar, Konsole; lock, session). One column of 12 entries fills the height under the bar: labwc menus have no columns, a new entry goes into a submenu. Every entry has its own letter within its menu (labwc's accelerators): `Super+M`, `o` starts Obsidian, `Super+M`, `s`, `m` opens a shell on Mnemosyne |
| `dotfiles/labwc/menu-status` | `~/.config/labwc/menu-status` (linked by `install.sh`) | The menu's "Status" submenu, a labwc pipe menu run each time it opens: battery with an estimate of the time left, SSID, WLAN and Tailscale IP, uptime. A click on the battery opens the system monitor, on the WLAN `nmtui`, on an IP copies it. A value it cannot read shows `unknown`. With `--fuzzel` the bar picker (`Super+P`): one fuzzel row per bar module except the tray, Tab and Shift+Tab move, Enter acts like a click on the module, `Alt+1` like a right click |
| `dotfiles/kanshi/config` | `~/.config/kanshi/config` | Rex's output profiles plus `scale 1.25` on the 720x1280 panel |
| `dotfiles/waybar/` | `~/.config/waybar/config.jsonc`, `style.css` | Top bar: `PANDORA` opens the desktop menu on a click (through `wtype`, see "Keybinds") and fuzzel on a right click, the desktops 1–4 (`ext/workspaces`, needs the waybar backport; the active one teal and underlined, a click switches), tray (Syncthing Tray), Tailscale, WLAN, CPU temperature, battery (`axp20x-battery`), time. No taskbar: every window is maximized, `Alt+Tab` switches. No gaps between the values (padding instead of spacing), so the trackball always hits one; WLAN, CPU and battery open the same status page and form one wide target. No tooltips: details open on click or key, see "Keybinds" |
| `dotfiles/waybar/popup` | `~/.config/waybar/popup` | Opens or closes a foot page under the bar, maximized like every window: the status page (btop with CPU, battery and network) for WLAN, CPU and battery, a calendar for the time; a right click on WLAN opens `nmtui connect` to switch networks (NetworkManager never leaves a connected WLAN for a preferred one on its own). The `pandora-popup-*` window rule in `rc.xml` keeps the pages out of the window switcher. A second click or keypress, `q`, `Esc` (calendar) or Alt+F4 closes it |
| `dotfiles/waybar/btop.conf` | `~/.config/waybar/btop.conf` | btop settings of the status page (theme `TTY` = foot's colours, CPU and network boxes). `popup` runs btop on a copy in `$XDG_RUNTIME_DIR`, so btop never writes into the repo |
| `dotfiles/foot/foot.ini` | `~/.config/foot/foot.ini` | Terminal; ANSI colours from the shared Konsole scheme Asteria Neon; keys to copy without the trackball, see "Keybinds" |
| `dotfiles/fuzzel/fuzzel.ini` | `~/.config/fuzzel/fuzzel.ini` | Launcher, text only (no icons), fuzzy matching on names and `Keywords=` |
| `dotfiles/dunst/dunstrc` | `~/.config/dunst/dunstrc` | Notifications; `dunstctl context` lists actions and links in fuzzel (`dmenu`), the default `dmenu` is not installed |
| `dotfiles/aerc/aerc.conf` | `~/.config/aerc/aerc.conf` | Mail client: styleset, editor and viewer filters, no accounts, see "Mail (aerc)" |
| `dotfiles/aerc/stylesets/pandora` | `~/.config/aerc/stylesets/pandora` | aerc's selection, borders and titles in the palette of `foot.ini`: the built-in defaults (colour 15 on 12) are near-white on light blue there |
| `scripts/aerc_microsoft_token.py` | — (run from the checkout) | Gets the Microsoft refresh token for aerc, see "Mail (aerc)" |
| `scripts/build-waybar-backport.sh` | — (run in a container on AstraeusNX) | Cross-builds waybar from sid as an arm64 trixie backport, see "waybar backport" |
| `dotfiles/applications/obsidian.desktop` | `~/.local/share/applications/obsidian.desktop` | Obsidian in fuzzel and as handler of `obsidian://` links, see "Obsidian" |
| `dotfiles/applications/night-light.desktop` | `~/.local/share/applications/night-light.desktop` (linked by `install.sh`) | "Night light" in fuzzel, runs `labwc/night-light`. Fuzzel starts `Exec=` without a shell, hence `sh -c` for `$HOME` |
| `dotfiles/applications/claude-homelab.desktop` | `~/.local/share/applications/claude-homelab.desktop` (linked by `install.sh`) | "Claude homelab" in fuzzel: Claude Code in foot, started in the checkout `~/Projects/Gitea/homelab-infra` through fish, so the `claude` function (nvim as prompt editor) applies. The window closes when Claude Code exits |
| `dotfiles/background/grid.png` | `~/.local/share/backgrounds/pandora-grid.png` | 40x40 background tile: graphite with a faint teal grid line |
| `plymouth/pandora/` | `/usr/share/plymouth/themes/pandora/` (copied) | Boot and shutdown splash, Plymouth script theme, see "Boot splash" |
| `plymouth/render_background.py` | — | Writes the theme's `background.png` and progress line PNGs (standard library); `test_render_background.py` checks them |
| `plymouth/splash-info` | `/usr/local/sbin/pandora-splash-info` (copied) | Reports battery, WLAN and uptime to the splash; `test_splash_info.sh` tests it with stubs |
| `plymouth/initramfs-hook` | `/etc/initramfs-tools/hooks/pandora-splash` (copied) | Copies JetBrains Mono into the initramfs |
| `plymouth/plymouthd.conf` | `/etc/plymouth/plymouthd.conf` (copied, a conffile) | Selects the theme |
| `systemd/pandora-splash-info.service`, `systemd/pandora-splash-shutdown.service` | `/etc/systemd/system/` (copied) | Start `splash-info` at boot and at shutdown |
| `systemd/prometheus-node-exporter.service.d/listen-tailscale.conf` | `/etc/systemd/system/prometheus-node-exporter.service.d/` (copied) | Node Exporter listens on the Tailscale IP only, see "Node Exporter" |
| `firefox/policies.json` | `/etc/firefox/policies/policies.json` (copied) | Installs both Caddy roots into every Firefox profile, see "Caddy root CA", and Vimium for link hints, see "Keybinds" |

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

## Caddy root CA

Both roots go into the system store as in the RUNBOOK ("Import Caddy root
certificate on a new device", Debian), which covers curl, Git and Python.
Firefox does not see them: Debian's `libnssckbi.so` is Mozilla's own root
list, not p11-kit as on CachyOS, and the enterprise roots import works only
on Windows and macOS. `firefox/policies.json` points Firefox at the two
files in `/usr/local/share/ca-certificates/` instead:

```bash
sudo install -D -m 644 ~/Projects/Gitea/homelab-infra/pandora/firefox/policies.json /etc/firefox/policies/policies.json
```

Restart Firefox completely; `about:policies` lists `Certificates` as
active. A file in `/etc/firefox/policies/` replaces one in Firefox's
`distribution/` directory, it does not merge with it.

## Tailscale routes

Pandora accepts the subnet routes Mnemosyne advertises (Boreas and
Mnemosyne, two `/32`), so `.home` resolves and loads away from home too.
Set once, Tailscale keeps it across reboots:

```bash
sudo tailscale set --accept-routes
ip route show table 52 | grep 192.168   # .78 and .87 via tailscale0
```

The trade-off, see `wiki/Tailscale.md`: replies to `.78` and `.87` now
leave through the tunnel, so anything Mnemosyne or Boreas opens to Pandora
must use its Tailscale IP, never its LAN IP (the Prometheus scrape target,
see "Node Exporter", Syncthing's device address on Mnemosyne). At home the
traffic to both hosts also goes through WireGuard, and Pi-hole logs Pandora's
queries under Mnemosyne.

## Node Exporter

Prometheus on Mnemosyne scrapes Pandora's Tailscale IP with
`ephemeral="true"` (#130): off or away shows grey on Eos and raises no
alert. The Debian package listens on every interface; Pandora joins foreign
WLANs and hotspots, so the drop-in binds it to the Tailscale IP only. Copy
the drop-in before installing, so the package never starts it on every
interface.
`--no-install-recommends` leaves out `prometheus-node-exporter-collectors`:
workstations report no pending-update metrics (`wiki/Update-Strategy.md`).

```bash
sudo install -D -m 644 ~/Projects/Gitea/homelab-infra/pandora/systemd/prometheus-node-exporter.service.d/listen-tailscale.conf \
  /etc/systemd/system/prometheus-node-exporter.service.d/listen-tailscale.conf
sudo systemctl daemon-reload
sudo apt-get install --no-install-recommends prometheus-node-exporter
ss -tln | grep 9100   # only 100.x.x.x:9100
```

At boot the bind fails until `tailscaled` has the address; systemd retries
every 5 s, so one or two failed starts in the journal are expected.

## System updates

`system-update` (`shared/scripts/system-update.sh`, linked by
`host-setup.sh --apply`) runs the apt cycle by hand, when Pandora is due;
`scripts/update-hosts.sh` covers the servers only. Each run writes
`system_update.prom` into the Node Exporter's textfile directory, so the
update alerts in `alerts.yml` see a failed run, failed units and a pending
reboot while Pandora is online. `SystemUpdateOverdue` skips it
(`ephemeral="true"`): there is no monthly window here. No `NTFY_TOPIC`, no
ntfy push per run. Set once (the Debian package reads that directory, not
the script's default):

```bash
echo 'TEXTFILE_DIR=/var/lib/prometheus/node-exporter' | sudo tee /etc/system-update.conf
```

The reboot check misses kernel updates here: Rex's kernel comes from the
package `akrex-kernel` (fixed `kernel8.img`, `kernel_2712.img`), not from a
`linux-image-*` package, and `uname -r` carries no flavour after the `+`.
After a run that upgraded `akrex-kernel`, reboot even though the script
reports "No reboot required". Before any reboot after a run, run
`host-setup.sh`: it fails if a staged EEPROM update lost `SD_QUIRKS=1`,
without which the CM5 does not boot from the card.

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

## waybar backport

Pandora runs waybar 0.16 as a local backport from sid: trixie ships 0.12,
which lacks the `ext/workspaces` module (ext-workspace-v1) for a desktop
indicator in the bar. `scripts/build-waybar-backport.sh` cross-builds it in
a `debian:trixie` container on AstraeusNX, where Docker needs `sudo`. Create
the output folder first, or Docker creates it as root:

```bash
mkdir -p ~/waybar-bpo
sudo docker run --rm -e HOST_UID=$(id -u) -e HOST_GID=$(id -g) \
  -v ~/Projects/Gitea/homelab-infra/pandora/scripts/build-waybar-backport.sh:/build.sh:ro \
  -v ~/waybar-bpo:/out debian:trixie bash /build.sh
```

The script prints `dpkg-deb -I`, the `waybar-ext-workspaces.5` man page
(proof that the module is built; without it the script fails) and the
sha256 sums; `build.log` holds the rest. Copy `waybar_<version>_arm64.deb`
to Pandora (the `dbgsym` package is not needed) and install it with
`sudo apt install ./waybar_<version>_arm64.deb`; the running bar keeps the
old binary until waybar starts again.

- `wayland-protocols` comes from trixie-backports during the build: waybar
  0.16 always builds the `ext-background-effect` protocol (bar blur), which
  trixie's 1.44 lacks. It is build-time XML only, so the package depends on
  trixie libraries alone and Pandora needs no backports repo.
- The `cava` module is missing: the build cannot fetch libcava as a meson
  subproject.
- apt brings no updates for it, security fixes included. The version
  (`~bpo13+0~local1`) sorts below an official backport of the same release,
  so an official waybar from trixie-backports (if enabled) or the upgrade to
  forky replaces it. A newer release: change `VERSION` in the script, as
  long as sid still has it.

## WLAN power save

brcmfmac turns WLAN power save on, and the sleeping radio misses ARP
broadcasts: other LAN hosts get `No route to host` for Pandora until
Pandora itself sends them something (Tailscale still works, it connects
outward). `shared/networkmanager/50-wifi-powersave-off.conf`, shared with
Eos and Hephaestus, turns it off. Reachability on the LAN wins over battery
runtime. `host-setup.sh --apply` copies it; by hand:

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

Packages (`host-setup.sh --apply` installs them; by hand):

```bash
sudo apt install waybar fuzzel foot fonts-jetbrains-mono fonts-inter papirus-icon-theme btop fastfetch cliphist wtype
```

trixie's `waybar` is 0.12; the bar needs the backport on top, see "waybar
backport".

`btop` serves the bar popups, `wtype` the click on `PANDORA` (it presses
`Ctrl+Alt+M`: labwc has no IPC), `fastfetch` the fish greeting, the calendar
popup and the menu's Status use `python3`; both
`python3` and `swaylock` (the menu's Lock) come with the image.

GTK 3 on Wayland takes theme, icons, font and pointer size from gsettings,
not from `~/.config/gtk-3.0/settings.ini`. Set once (dconf, not a file):

```bash
gsettings set org.gnome.desktop.interface color-scheme prefer-dark
gsettings set org.gnome.desktop.interface gtk-theme Adwaita-dark
gsettings set org.gnome.desktop.interface accent-color teal
gsettings set org.gnome.desktop.interface icon-theme Papirus-Dark
gsettings set org.gnome.desktop.interface font-name 'Inter 10'
gsettings set org.gnome.desktop.interface cursor-size 36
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

## Keybinds

One window per screen: every normal window opens maximized (window rule in
`rc.xml`), `Alt+Tab` switches between them. Dialogs keep their size. Super
is `Fn+Alt` on the uConsole, so most Super keys have a `Ctrl+Alt` twin.
`Fn+Space` belongs to the keyboard itself (backlight).

| Keys | Action | Source |
|---|---|---|
| `Alt+Tab`, `Alt+Shift+Tab` | Next, previous window | Labwc default |
| `Super+A` or `Ctrl+Alt+↑` | Maximize on or off | Default, own twin |
| `Super+←/→/↑/↓` | Window to a half of the screen | Labwc default |
| `Super+D` or `Ctrl+Alt+D` | Show the desktop on or off | Default, own twin |
| `Alt+F4` or `Ctrl+Alt+Q` | Close the window | Default, own twin |
| `Alt+Space` | Window menu | Labwc default |
| `Ctrl+Alt+1`–`4` | Desktop 1–4, again: back to the last | Own |
| `Ctrl+Alt+Shift+1`–`4` | Move the window to desktop 1–4 and follow it | Own |
| `Super+F` or `Ctrl+Alt+F` | Firefox: to its window on any desktop, or start it | Own |
| `Super+O` or `Ctrl+Alt+O` | Obsidian: to its window, or start it | Own |
| `Super+E` or `Ctrl+Alt+E` | aerc: to its window, or start it in foot (app_id `aerc`) | Own |
| `Super+Enter` or `Ctrl+Alt+T` | foot | Own |
| `Super+Space` or `Ctrl+Alt+Space` | fuzzel | Own |
| `Super+M` or `Ctrl+Alt+M` | Desktop menu under `PANDORA`, then an entry's letter (see `menu.xml`); the bar's click presses `Ctrl+Alt+M` with `wtype` | Own |
| `Super+W` or `Ctrl+Alt+W` | Open windows on all desktops, under the bar; the menu's Windows presses it with `wtype` | Own |
| `Super+B` or `Ctrl+Alt+B` | Show or hide the bar | Own |
| `Super+I` or `Ctrl+Alt+I` | Status page (btop: CPU, battery, network), again: close | Own |
| `Super+K` or `Ctrl+Alt+K` | Calendar, again: close | Own |
| `Super+P` or `Ctrl+Alt+P` | Bar picker: the bar's modules in fuzzel, Tab to move, Enter clicks, `Alt+1` right-clicks, typing filters (`menu-status --fuzzel`) | Own |
| `Super+S` or `Ctrl+Alt+S` | Speak time and battery, again: stop | Own |
| `Super+V` or `Ctrl+Alt+V` | Clipboard history: copy an older entry back, then `Ctrl+V` | Own |
| `Super+Shift+V` or `Ctrl+Alt+Shift+V` | Clipboard history: delete an entry | Own |
| `Super+N` or `Ctrl+Alt+N` | Close the newest notification | Own |
| `Super+Shift+N` or `Ctrl+Alt+Shift+N` | Close all notifications | Own |
| `Super+,` or `Ctrl+Alt+,` | Bring back the last closed notification | Own |
| `Super+.` or `Ctrl+Alt+.` | Actions and links of the shown notifications in fuzzel | Own |
| Volume, brightness keys | `wpctl`, `brightnessctl` with Rex's OSD scripts | Own, from the Pi desktop |
| Right click on the desktop | Menu (`menu.xml`), also on `PANDORA` and `Super+M` | Own |

`<default />` in `rc.xml` loads the Labwc defaults (labwc-config(5)); an own
keybind on the same keys replaces the default (`Super+Enter` starts foot, not
`lab-sensible-terminal`). The window switcher (`Alt+Tab`) looks like fuzzel:
text only, app name and title, same font, size and selection bar.

After a change to `rc.xml`: `labwc --reconfigure` in the session, or over
SSH `pkill -HUP -x labwc`.

Run or raise (`Super+F`, `O`, `E`) matches the Wayland app_id: aerc
started from fuzzel (Debian's `aerc.desktop`, `Terminal=true`) runs as
`foot` and is not found. Labwc takes these keys from every app.

foot, without the trackball (`foot.ini`):

| Keys | Action | Source |
|---|---|---|
| `Ctrl+Shift+O` | Open a visible URL by its jump label | foot default |
| `Ctrl+Shift+Y` | Copy a visible URL by its jump label | Own |
| `Ctrl+Shift+I` | Copy a visible IPv4 address by its jump label | Own |
| `Ctrl+Shift+H` | Copy a visible git hash or sha256 by its jump label | Own |
| `Ctrl+Shift+G` | Copy the output of the last command (fish marks it with OSC 133) | Own |
| `Ctrl+Shift+R`, then `Shift+arrows` or `Ctrl+W`, `Ctrl+Shift+C` | Search the scrollback, extend the selection, copy it | foot default |
| `Ctrl+Shift+Z`, `Ctrl+Shift+X` | Previous, next prompt | foot default |

Firefox gets Vimium from `firefox/policies.json` (`ExtensionSettings`,
force-installed, also in private windows): `f` labels every link, `j`/`k`
scroll, `T` searches the tabs, `?` lists the keys. Install the file as in
"Caddy root CA"; `about:policies` then lists `ExtensionSettings` too.
Extensions do not run on `about:` pages and addons.mozilla.org.

## Obsidian

Obsidian has no .deb for arm64, only the AppImage from obsidian.md. It
needs `libfuse2t64` and `zlib1g-dev`: the AppImage loads the unversioned
`libz.so`, which only the `-dev` package provides. Both are in
`host-setup.sh`, so they are marked manual and an `autoremove` keeps them;
without `libz.so` Obsidian fails at once with `error while loading shared
libraries`, and from fuzzel or the menu nothing appears at all. It lives
as `~/Applications/Obsidian.AppImage`, without the version in the name,
so a new download replaces it and the link below stays valid. `Exec=` in
a `.desktop` file expands neither `~` nor `$HOME`, so a link in
`/usr/local/bin` puts it on the `PATH`: the `.desktop` file, the desktop
menu and a terminal all call `obsidian`. Once, after `install.sh` linked
the `.desktop` file:

```bash
sudo ln -s ~/Applications/Obsidian.AppImage /usr/local/bin/obsidian
xdg-mime default obsidian.desktop x-scheme-handler/obsidian
```

The icon comes from the AppImage itself (hicolor, 16–512 px), not from the
repo: Obsidian is proprietary, and Papirus has no app icon for it. Again
after an update that changes the icon:

```bash
cd "$(mktemp -d)"
~/Applications/Obsidian.AppImage --appimage-extract 'usr/share/icons/*'
mkdir -p ~/.local/share/icons
cp -r squashfs-root/usr/share/icons/hicolor ~/.local/share/icons/
```

Obsidian's Wayland `app_id` is `md.obsidian.Obsidian` (the
`StartupWMClass` of the `.desktop` file inside the AppImage).

From foot: `setsid -f obsidian`. A plain `obsidian &` dies with the
terminal: fish passes the SIGHUP on to its background jobs. The vault is
`~/Documents/ObsidianVault/Main`, synced by Syncthing (`3_Homelab` only,
#150).

The theme Asteria Neon (`shared/workstations/dotfiles/obsidian/`) sets
code in Hack, so `host-setup.sh` installs `fonts-hack` next to JetBrains
Mono. Without it Obsidian falls back to its default monospace font.

## ntfy

Pandora receives ntfy notifications with ntfyDesktop, like the other
workstations: `lxsession-xdg-autostart` starts it from the shared autostart
entry, dunst shows the notifications. Debian 13 packages only the `ntfy`
CLI, so the aarch64 `.deb` comes from the GitHub releases of
emmaexe/ntfyDesktop. That `.deb` declares no dependencies: apt neither
pulls in nor keeps the KF6 and Qt libraries the binary links against, so
`host-setup.sh --apply` installs them (`APT_PACKAGES`). By hand, with the
version of the current release:

```bash
cd "$(mktemp -d)"
curl -fLO https://github.com/emmaexe/ntfyDesktop/releases/download/v1.6.0/ntfyDesktop-1.6.0-aarch64.deb
curl -fLO https://github.com/emmaexe/ntfyDesktop/releases/download/v1.6.0/ntfyDesktop-1.6.0-aarch64.deb.sha256
sha256sum -c ntfyDesktop-1.6.0-aarch64.deb.sha256
sudo apt-get install --no-install-recommends libkf6notifications6 libkf6xmlgui6 libkf6coreaddons6 libkf6i18n6 libkf6widgetsaddons6 libqt6sql6-sqlite
sudo apt install ./ntfyDesktop-1.6.0-aarch64.deb
```

No apt repo behind it: neither apt nor `system-update` sees a new release.
Repeat the steps with the new version; `apt install` upgrades in place.

The topics are not in the repo: on ntfy.sh the topic name is the secret.
Subscribe to them in ntfyDesktop's window, the same set as on the other
workstations.

Check: `pgrep -a ntfyDesktop` shows it after a login, its icon sits in the
bar's tray, and a message to a subscribed topic opens a dunst popup.

## Neovim

The shared config (`shared/workstations/dotfiles/README.md` "Neovim")
needs Neovim 0.12 or later. Debian 13 ships 0.10, which current plugins no
longer support (gitsigns needs 0.11), so Neovim comes from the official
arm64 tarball in `/opt`, linked into `/usr/local/bin` like Obsidian.
Debian's `neovim` package stays uninstalled, so there is one `nvim`.
Install, and update the same way when a new release is out (apt and
`system-update` don't cover it):

```bash
cd "$(mktemp -d)"
curl -LO https://github.com/neovim/neovim/releases/latest/download/nvim-linux-arm64.tar.gz
sha256sum nvim-linux-arm64.tar.gz   # compare with the sha256 on the release page
sudo rm -rf /opt/nvim-linux-arm64
sudo mkdir -p /opt   # may be missing: no package on Pandora owns it
sudo tar -C /opt -xzf nvim-linux-arm64.tar.gz
sudo ln -sf /opt/nvim-linux-arm64/bin/nvim /usr/local/bin/nvim
```

Neovim finds its runtime through the link (`/opt/nvim-linux-arm64/share`).
lazygit, ripgrep and `python3-pylsp` come from apt (`host-setup.sh`).

Long Claude Code prompts are easier in Neovim than on the small keyboard:
`Ctrl+G` in Claude Code opens the prompt there (`claude.fish` sets
`VISUAL`), with the prose mode of the shared config
(`shared/workstations/dotfiles/README.md` "Neovim"). Save and quit puts
the text back into the prompt. The first `Ctrl+G` asks to download the German spell file into
`~/.local/share/nvim/site/spell/`; answer yes once. Claude started from
Neovim (`<leader>ac`) does not pass the wrapper and keeps nano.

## Mail (aerc)

aerc replaces Thunderbird (#163): it runs in foot with the shared font and
colours, reads better on the 5" panel and is a fraction of the size. The
package comes from Debian (`host-setup.sh`), `aerc.desktop` puts it into
fuzzel. `dotfiles/aerc/aerc.conf` holds only settings; the two accounts
live in `~/.config/aerc/accounts.conf`, local only and mode 600: it holds
the Google app password. Pandora only reads mail: the accounts have no
`outgoing`, so aerc cannot send, not even by accident. Mail is sent from
the other devices.

The accounts sign in differently:

- **Google:** an app password (needs 2-Step Verification), created at
  `myaccount.google.com/apppasswords`. Google revokes it when the account
  password changes. No OAuth client, no Cloud project.
- **Microsoft:** personal Outlook.com accounts accept only OAuth2 for IMAP
  since September 2024. With `token_endpoint` in the URL aerc
  exchanges a refresh token for access tokens itself; the first refresh
  token comes from `scripts/aerc_microsoft_token.py`, with the IMAP scope
  only. It uses
  Thunderbird's public client ID, so no app registration of our own, but
  that ID is Thunderbird's, not ours: Microsoft may block it for other
  clients at any time. Then an own Entra app registration replaces it
  (`CLIENT_ID` in the script, `client_id` in `accounts.conf`).
  The token sits in `~/.config/aerc/microsoft-token` and reaches aerc
  through `source-cred-cmd`, not inline in the URL: it contains
  characters that would need percent-encoding there, and copying it
  through the clipboard would leave it in cliphist's history.

Set up, before the first start of aerc (without `accounts.conf` aerc
opens its account wizard):

```bash
mkdir -p ~/.config/aerc
pandora/scripts/aerc_microsoft_token.py --login-hint <address> ~/.config/aerc/microsoft-token
nano ~/.config/aerc/accounts.conf   # template below
chmod 600 ~/.config/aerc/accounts.conf
```

The script prints a sign-in URL; open it in any browser. Microsoft then
redirects to `http://127.0.0.1/?code=…`, which fails to load: paste that
address into the script. The code is single-use and expires within
minutes, so it may pass through the clipboard.

`accounts.conf`, with the real values in the `<…>` places, brackets
included. In the user part of a URL `@` is written `%40`; the app password
without spaces. `from` is a mail header: the name stays bare, only the
address goes in angle brackets (a name in brackets fails with "trailing
dot in atom"), and a name with a dot goes in double quotes per RFC 5322
(`"A. Name" <user@example.com>`):

```ini
[Google]
source            = imaps://<user>%40gmail.com:<app password>@imap.gmail.com:993
from              = <name> <<user>@gmail.com>

[Outlook]
source            = imaps+xoauth2://<user>%40<domain>@outlook.office365.com:993?token_endpoint=https://login.microsoftonline.com/common/oauth2/v2.0/token&client_id=9e5f94bc-e8a4-4e73-b8be-63364c29d753&scope=https://outlook.office.com/IMAP.AccessAsUser.All
source-cred-cmd   = cat ~/.config/aerc/microsoft-token
from              = <name> <<user>@<domain>>
```

aerc keeps using the refresh token from the file and does not store the
new ones Microsoft hands out. Once Microsoft stops accepting it, aerc
reports a sign-in error for the Outlook account: run the script again.

Check: both accounts list their folders, an HTML-only mail renders as text
(`html` filter, w3m).

Thunderbird stays until aerc has been in use for a while. Then simulate
first, as with every removal on this image ("Image leftovers"):

```bash
sudo apt-get -s remove --autoremove thunderbird
sudo apt-get remove --autoremove thunderbird
rm -rf ~/.thunderbird
```

## Boot splash

Own Plymouth theme `pandora` in the desktop's look (#162) instead of Rex's
`clockworkpi` theme. Boot: wordmark with a short glitch every few seconds,
progress line, the current boot step (a hang shows where it hangs),
battery, and WLAN SSID · IPv4 once connected (SSID cut at 16 characters).
Shutdown and reboot: a fixed line, battery and uptime. `Esc` switches to
the boot log, as with every Plymouth theme.

- The theme draws all text with `Image.Text` in JetBrains Mono through
  `label-pango`, sizes in `px` (a bare number means points). Debian's
  plymouth hook copies only the `fc-match` default fonts into the
  initramfs, so `initramfs-hook` adds JetBrains Mono Regular and Bold.
- `splash-info` sends `pandora:bat:<pct>:<state>`,
  `pandora:net:<ip>:<ssid>` (SSID last, it may contain `:`) and
  `pandora:up:<text>` as status messages; the theme treats every other
  status as a unit name. It ends when Plymouth quits, after 120 s at the
  latest. No unit is ordered after its two units, so neither delays boot
  or shutdown; a missing value stays at its placeholder.
- The status line maps units to steps in `pandora.script` (`step[...]`);
  unlisted units keep the last step.
- Layout and colours follow the approved mock (linked in #162).
  `background.png` holds the grid, the corner brackets and the rule above
  the bottom row; after changing it run
  `pandora/plymouth/render_background.py` and commit the PNGs.

Tests, on any machine:

```bash
python3 pandora/plymouth/test_render_background.py
sh pandora/plymouth/test_splash_info.sh
```

Install: `host-setup.sh --apply` copies the files, except
`plymouthd.conf`: the image ships one, so the check reports it as differing
and it is copied by hand. Enabling the units and the initramfs stay manual.
Needs `fonts-jetbrains-mono` (see "Desktop") and `plymouth-label` (in the
image). `/etc/plymouth/plymouthd.conf` is a conffile of `plymouth`: copy
it, never link it; dpkg keeps a changed copy across upgrades. By hand:

```bash
cd ~/Projects/Gitea/homelab-infra/pandora
sudo cp -r plymouth/pandora /usr/share/plymouth/themes/
sudo install -m 755 plymouth/splash-info /usr/local/sbin/pandora-splash-info
sudo install -m 755 plymouth/initramfs-hook /etc/initramfs-tools/hooks/pandora-splash
sudo cp systemd/pandora-splash-info.service systemd/pandora-splash-shutdown.service /etc/systemd/system/
sudo cp plymouth/plymouthd.conf /etc/plymouth/plymouthd.conf
sudo systemctl daemon-reload
sudo systemctl enable pandora-splash-info pandora-splash-shutdown
sudo update-initramfs -u -k all
lsinitramfs /boot/firmware/initramfs8 | grep -i -e jetbrains -e themes/pandora
sudo reboot
```

`-k all`: Rex's image installs two kernels (`akrex-kernel`) and boots
`-v8+`, since `config.txt` sets `kernel=kernel8.img` for `[pi5]`, which
covers the CM5; the firmware then loads `initramfs8`. Plain
`update-initramfs -u` rebuilds only the newest version (`-v8-16k+`), which
Rex's post-update hook `clockworkpi-initramfs` copies to `initramfs_2712`,
unused here. A kernel update builds its own initramfs, hook included.

The initramfs holds a copy of the theme: after changing `plymouth/pandora/`,
`plymouthd.conf` or the hook, copy again and run
`update-initramfs -u -k all`. `splash-info` and the units are read from the
root file system.

Test without a reboot, as root over SSH (stopping LightDM ends the desktop
session; plymouthd started by hand reads the theme from the root file
system, not from the initramfs):

```bash
systemctl stop lightdm
plymouthd --debug --debug-file=/tmp/plymouth.log && plymouth show-splash
plymouth update --status=pandora:bat:12:discharging
plymouth update --status=pandora:net:192.168.1.x:home-5G
plymouth update --status=NetworkManager-wait-online.service
plymouth quit
plymouthd --mode=shutdown --debug --debug-file=/tmp/plymouth.log && plymouth show-splash
plymouth update --status=pandora:up:3 h 12 min
plymouth quit
systemctl start lightdm
grep -iE "script|error" /tmp/plymouth.log | tail
```

Run the lines one by one: each `update` changes the screen.

Rollback to Rex's theme:

```bash
sudo sed -i 's/^Theme=pandora$/Theme=clockworkpi/' /etc/plymouth/plymouthd.conf
sudo systemctl disable pandora-splash-info pandora-splash-shutdown
sudo update-initramfs -u -k all
```

To remove it completely, also delete the copied files from the table under
"Files" and run `update-initramfs -u -k all` once more.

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
(`ssh-keygen -R <ip>`). `host-setup.sh` checks that the host keys are new
(their comment is `root@pandora`, the image's `root@clockworkpi`) but never
deletes keys itself. A machine-id left from the image cannot be told apart
from a new one: only this step guards it.

Two services of the image stay off:

```bash
sudo systemctl mask --now rpcbind.service rpcbind.socket
sudo touch /etc/cloud/cloud-init.disabled
```

`rpcbind` listens on port 111 on every interface, in any WLAN Pandora
joins, and nothing here mounts NFS. The package cannot go: `rpd-common`
depends on `nfs-common`, which depends on `rpcbind`, and removing
`rpd-common` takes `rpd-wayland-core` and with it `labwc` and LightDM.
`cloud-init` only did the first-boot setup; the file is its documented
off switch. Removing the package instead would touch the netplan setup
that NetworkManager's WLAN profiles go through. `host-setup.sh` checks
both.

The packages of the image that Pandora does not use (Chromium, VNC,
`rpi-connect`, CUPS, the developer toolchain, Thonny, Geany, VLC and the
small Raspberry Pi OS desktop tools) were removed on purpose. Before
removing more: `labwc`, LightDM and most of the session are marked
automatic and hang only on the `rpd-*` metapackages, so simulate first
(`apt-get -s remove --autoremove ...`) and stop if one of them is in the
list.

## Restore a fresh card

Target: under 15 minutes from flashing to `host-setup.sh` exiting 0. The
EEPROM keeps `SD_QUIRKS=1` across cards; the check warns if it is gone
(flashing it: vault `Pandora_Roadmap.md`).

1. Flash Rex's image with Raspberry Pi Imager, without customisation (it
   breaks the boot). First boot wizard: user, WLAN, hostname `pandora`.
2. "Image leftovers" above, then reboot.
3. Tailscale (repo `pkgs.tailscale.com`, `tailscale up`), then
   "Tailscale routes".
4. SSH keys and their distribution (vault `SSH-Verbindungen.md`), the Gitea
   key in the web UI. Copy `ssh_config` from AstraeusNX for the `git.home`
   alias, `sudo apt install git`, clone to `~/Projects/Gitea/homelab-infra`,
   create `~/.gitconfig.local`.
5. The tools from other sources (`host-setup.sh` lists them under
   "binary" with their source): apt repos of Kubernetes and Claude Code,
   the `gitea-cli` .deb, `promtool`, `amtool` and `flux` from GitHub. Not
   listed there: the waybar backport ("waybar backport").
6. `shared/scripts/host-setup.sh --apply`, then work through every
   `MISSING`/`WRONG` with its hint: the Node Exporter drop-in before its
   package, `plymouthd.conf`, units, Caddy roots, gsettings, LightDM,
   `Xsession.options`.
7. `shared/workstations/install.sh --dry-run`, then `install.sh`; the
   initramfs (`update-initramfs -u -k all`), reboot.
8. Claude Code: RUNBOOK "Set up Claude Code read-only SSH" (new
   `claude-ro` line, `setup-claude-ro.sh` on every host and on Pandora
   itself), kubeconfig, `gt` token, `.claude/settings.local.json`.
9. Password login off (RUNBOOK "Disable SSH password login") once every
   client logs in to Pandora by key (the other workstations, the phone:
   the RUNBOOK's `Accepted password` check comes back empty), then
   `shared/scripts/host-setup.sh` until it exits 0.
