# shared/workstations

Files for every workstation (AstraeusNX, Proteus, Pandora). A file tied to one
machine's hardware stays in its node folder (`astraeus_nx/dotfiles/`); files
for the servers, or for servers and workstations alike, live directly in
`shared/`.

| Path | Contents |
|---|---|
| [`install.sh`](install.sh) | Symlinks the dotfiles below plus the host's own into place (private, not in the public mirror) |
| [`dotfiles/`](dotfiles/README.md) | fish config, SSH client config, session-wide `ssh-agent`, Claude Code user config, autostart entries, Kando menus, RetroArch controller profile |
| [`plasmoids/local.homelab.roomclimate/`](plasmoids/local.homelab.roomclimate/README.md) | Room Climate panel widget (Netatmo values from Prometheus) |
| [`scripts/health_checks/`](scripts/health_checks/README.md) | Hardware health checks; `disk_health.py` runs on every workstation, AIO and GPU checks need the AstraeusNX hardware |
| `scripts/obsidian_export.py` | Export the Obsidian vault flat for Claude project knowledge; not linked, run with `python3` (private) |
| [`scripts/video_split/`](scripts/video_split/README.md) | Split a digitized tape into clips at its black or noise gaps and encode them; not linked (private) |
| `systemd/disk-health.{service,timer}` | Weekly SMART snapshot via `/usr/local/bin/disk-health`, see the health checks README (private) |
| `journald/50-journal-size.conf` | journald drop-in: `SystemMaxUse=500M` instead of the CachyOS cap of 50M, see "journald" |
| `modprobe.d/hid-steam.conf` | `hid-steam` option: Steam Controller without lizard mode, see "Steam Controller" |

## install.sh

Links the workstation dotfiles from the repo checkout into `$HOME`. A file
for every workstation is listed in `COMMON_LINKS` (Room Climate plasmoid,
fish, SSH config, `ssh-agent`, Claude Code, autostart of Syncthing Tray and
ntfyDesktop, RetroArch controller profile); a host's own configs (OpenRGB, CoolerControl,
KDE, EasyEffects on AstraeusNX) live in `<host>/dotfiles/` and are added by
the `case` on the hostname. An unknown hostname aborts: add the host there
first.

It also links two repo commands into `~/.local/bin`: `sync-public`
(`scripts/sync_public.py`) and `audit-repo` (`scripts/audit_repo.py`).
`dotfiles/fish/config.fish` puts `~/.local/bin` on the `PATH` only if it
exists, so they work in shells started after the first run. In fish, the
abbreviation `sync-public` (in `dotfiles/fish/config.fish`) expands to
`sync-public ~/Projects/Github/homelab-gitops`, the mirror clone.

```fish
shared/workstations/install.sh --dry-run   # show what would be linked or backed up
shared/workstations/install.sh
```

Idempotent. An existing file or a stale link at a target is moved to
`~/.dotfiles-backup/<timestamp>/` before the link is created. Re-run it after
a pull that moves a linked file; until then `~/.ssh/config` may point
nowhere, so the SSH aliases (`git.home`, `<host>-ro`) are missing.

At the end it checks the tools for working on the repo and prints a
`paru -S --needed ...` line for whatever is missing, required and optional
separately. Without `paru` (Pandora, Debian) it prints the Arch package
names only, to look up the local ones. It never installs anything.
Required: `REQUIRED_TOOLS` and `REQUIRED_PY_MODULES` (CI checks,
`shellcheck`, `kubectl`, `flux`, the `-ro` SSH path); optional:
`OPTIONAL_TOOLS` (`actionlint`, `kubeconform`). A missing tool does not change the exit code. `kubectl` still needs the
`claude-ro` kubeconfig from RUNBOOK "Set up Claude Code read-only SSH"; it
holds a token and is never linked from the repo.

KDE and EasyEffects write their settings through the links into the repo, so
a change in their GUI shows up in `git diff`. That is why KDE configs stay in
the host folder: a shared `kwinrc` would be rewritten by both workstations.

## journald

CachyOS caps the journal at 50M, a few hours of a desktop session; the boots
before a freeze or crash are gone by the time you look. The drop-in raises
the cap to 500M. On Pandora the image keeps the journal in RAM only
(`40-rpi-volatile-storage.conf`); the drop-in's `Storage=persistent` keeps
it on the SD card instead. `install.sh` does not link it: journald reads its
config as root, and a link into the home directory would put a file the user
can edit under `/etc`. Copy it once per workstation, from the repo root (from
anywhere else the relative path does not exist and `install -D` creates only
the empty directory):

```
sudo install -Dm644 shared/workstations/journald/50-journal-size.conf /etc/systemd/journald.conf.d/50-journal-size.conf
sudo systemctl restart systemd-journald
```

Check: `systemd-analyze cat-config systemd/journald.conf` lists
`50-journal-size.conf` after the CachyOS `00-journal-size.conf`, and
`journalctl --disk-usage` grows past 50M over the next days. On Pandora it
comes after `40-rpi-volatile-storage.conf`, and `journalctl --list-boots`
lists more than the current boot after the next reboot.

## Steam Controller

The Steam Controller (2026, Bluetooth) plays RomM games through Ludo and
RetroArch **without Steam**. With Steam running, Steam Input decides by the
focused window which layout applies; it does not see native Wayland windows
and falls back to the desktop layout (A = Enter, B = Escape). Forcing Ludo
and RetroArch onto X11 fixed Ludo but not RetroArch.

Without Steam, the kernel driver `hid-steam` exposes a plain gamepad
(`Steam Controller`, `28DE:1303`), independent of the focused window. It
also keeps lizard mode on, which sends Enter and Escape alongside the
gamepad buttons; `modprobe.d/hid-steam.conf` turns it off. Trade-off: with
Steam closed, the controller no longer moves the desktop mouse. Steam, once
started, takes the controller over as before, so Steam games are not
affected.

RetroArch has no profile for this device;
`dotfiles/retroarch/steam-controller-hid-steam.cfg` maps it by label (the
button marked A is A), and `install.sh` links it. Change the mapping in
that file, not with "Save Controller Profile", which writes a second
profile for the same device next to it.

The modprobe option is read as root, like the journald drop-in: copy it
once per workstation, from the repo root:

```
sudo install -Dm644 shared/workstations/modprobe.d/hid-steam.conf /etc/modprobe.d/hid-steam.conf
echo N | sudo tee /sys/module/hid_steam/parameters/lizard_mode
```

The second line applies it until the next boot; reconnect the controller
afterwards (Steam+B+R1 for about 2 s).

Check: `cat /sys/module/hid_steam/parameters/lizard_mode` prints `N`. With
Steam closed, `/proc/bus/input/devices` lists `Steam Controller` with a
`js` handler, the right trackpad no longer moves the mouse, and RetroArch
reports the controller as configured.
