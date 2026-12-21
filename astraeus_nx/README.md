# astraeus_nx

Same physical machine as `astraeus_win/`, second SSD booting CachyOS (Arch-based
Linux). CachyOS is the primary environment and the development machine for
this repo; Windows 11 (`astraeus_win/`) is only booted for a few exceptions.

## Caddy CA certificate

CachyOS uses the system trust store. Import the Caddy roots (Mnemosyne, and
Zephyros for the remote network) once, as in RUNBOOK "Import Caddy root
certificate on a new device"; background in `wiki/Caddy.md`, "Internal CA".

## Room Climate plasmoid

`shared/workstations/plasmoids/local.homelab.roomclimate/` is a Plasma 6 panel
widget showing the
Netatmo values from Prometheus. It needs the Caddy CA above.
`shared/workstations/install.sh` installs it together with the AstraeusNX
dotfiles in `dotfiles/`; settings and updates:
`shared/workstations/plasmoids/local.homelab.roomclimate/README.md`.

## PrusaSlicer

PrusaSlicer runs as the Flatpak from Flathub, branch `stable`. Flathub is
Prusa's only official Linux channel and bundles the libraries; the Arch
package `prusa-slicer` is a distro rebuild and breaks when a library it links
changes its soname.

```fish
flatpak install flathub com.prusa3d.PrusaSlicer//stable
```

Profiles live in `~/.var/app/com.prusa3d.PrusaSlicer/config/PrusaSlicer/`;
its `print/` presets are linked from
`shared/workstations/dotfiles/prusaslicer/`. `sysup` updates PrusaSlicer with
the other Flatpaks. The Flatpak owns the
`prusaslicer://` URL scheme used by the browser sign-in.

Pre-releases come from `flathub-beta` under the same app ID. Only the
current branch gets a menu entry (`man flatpak-make-current`), so a beta
installed for testing has to be started with `flatpak run --branch=beta`.

## XPPen Artist Pro 16 (Gen 2) and Rebelle

The pen display (`28bd:095b`, HDMI + USB-A) runs on the kernel's
`hid-generic`; no vendor driver or OpenTabletDriver. Pressure, tilt and
mapping work out of the box under KDE Wayland.

**Stylus buttons:** without a fix, the upper stylus button switches to the
eraser (Microsoft pen protocol) and `BTN_STYLUS2` is missing. The HID-BPF
programs in `udev-hid-bpf` fix that:

```fish
sudo pacman -S udev-hid-bpf
sudo systemd-hwdb --usr update
```

Then unplug and replug the tablet's USB. The package installs its hwdb to
`/etc/udev/hwdb.d/`, but the pacman hook only rebuilds the hwdb for changes
under `/usr/lib/udev/hwdb.d/`, so without the manual update nothing loads.
Repeat it after every `udev-hid-bpf` update. Keep `--usr`: without it the
command creates `/etc/udev/hwdb.bin`, which shadows the copy that systemd
updates. Check:

```fish
systemd-hwdb query hid-bpf:hid:b0003g0001v000028BDp0000095B   # lists *XPPen__ArtistPro16Gen2.bpf.o
grep -A7 'Artist Pro 16 (Gen2)"' /proc/bus/input/devices      # pen device: KEY=1c03 (with BTN_STYLUS2)
```

**Rebelle** (Escape Motions, Windows build) runs in a plain Wine prefix, not
Bottles: one prefix plus one script is easier to audit and rebuild.

```fish
set P $HOME/.local/share/wineprefixes/rebelle
env WINEPREFIX=$P wineboot --init
env WINEPREFIX=$P wine reg add 'HKCU\Control Panel\Desktop' /v LogPixels /t REG_DWORD /d 192 /f
env WINEPREFIX=$P wine /path/to/Rebelle_<version>_Windows_64bit.exe
```

`LogPixels` = 96 × the `[Xwayland] Scale` in `dotfiles/kde/kwinrc` (currently
2). X11 apps scale themselves there, Wine does not; change both together.

Wine's builtin `wintab32` finds the tablet through XWayland, but Rebelle
receives no packets from it, so pressure is dead. XWinTab replaces it;
`scripts/rebelle-xwintab.sh` builds it from a pinned tag and installs it into
every Rebelle directory in the prefix. Needs `mingw-w64-gcc` (~1.6 GiB):

```fish
./astraeus_nx/scripts/rebelle-xwintab.sh
```

In Rebelle: Preferences → Tablet → `Wacom compatible (WinTab)`, then restart
Rebelle; occasionally it needs a second start before pressure works. Run the
script again after installing a new Rebelle version (new install directory)
or when pressure breaks after a Wine update. Debug: start Rebelle with
`XWINTAB_LOG=1` (log in `$P/drive_c/users/$USER/XWinTabLog.txt`) or
`WINEDEBUG=+loaddll` (must show `wintab32.dll … native`).
