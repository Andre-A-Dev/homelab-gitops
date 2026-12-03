# Proteus

Acer Switch Alpha 12 (N16P3) on CachyOS, the mobile secondary workstation.
Its 4 GB of RAM are soldered. Dotfiles and user units come from
`shared/workstations/` like on every workstation; this folder holds the
system files only Proteus needs. Nothing deploys them: copy them by hand
(see "Deploy").

## Files

| File | Target | Purpose |
|---|---|---|
| `tmpfiles/zswap.conf` | `/etc/tmpfiles.d/` | Turns zswap on at boot |
| `systemd/user/slice.d/50-oomd-pressure.conf` | `/etc/systemd/user/slice.d/` | Memory pressure limit 50 % for the user session |
| `oomd/10-swap-limit.conf` | `/etc/systemd/oomd.conf.d/` | `SwapUsedLimit=85%`, backstop behind the pressure limit |
| `journald/50-journal-size.conf` | `/etc/systemd/journald.conf.d/` | `SystemMaxUse=500M` instead of the CachyOS cap of 50M |

Not in the repo, set up by hand (see "Deploy"): the `@swap` subvolume with
the swapfile, its two `/etc/fstab` lines, and the symlink that disables
zram.

## Memory and swap

Proteus has 3.7 GiB of usable RAM. Plasma, VS Code and Firefox together
need more than that, so a desktop with a few apps lives on swap.

**zswap with an 8 GiB swapfile on the SSD, no zram.** zswap is a
compressed pool in RAM (at most 20 % of it) in front of the swapfile; its
shrinker writes the coldest pages to the SSD. Idle apps and background tabs
leave RAM instead of filling a zram device that itself lives in RAM. The
CachyOS default (zram the size of RAM) holds less and freezes the desktop
once it is full. The kernel already has zstd and the shrinker on; CachyOS
only switches zswap off while zram is in use.

The swapfile sits in its own top-level subvolume `@swap`, mounted at
`/swap`: btrfs cannot snapshot a subvolume with an active swapfile, and
snapper only snapshots `@`. Blocks of an active swapfile cannot be
balanced either; `swapoff` before a `btrfs balance`.

## Out-of-memory handling

Without a userspace OOM killer the kernel thrashes swap instead of killing,
and the desktop freezes until a hard reset. systemd-oomd kills the app with
the most swap or memory stall as a whole cgroup, e.g. all of Steam.

`cachyos-settings` provides the policy: `ManagedOOMSwap=kill` and
`ManagedOOMMemoryPressure=kill` (limit 80 %) on `system.slice` and, through
`cachyos-oomd-generator`, on every slice of the user session;
`session.slice` (Plasma, KWin) is exempt with `ManagedOOMPreference=omit`.
The service itself has to be enabled by hand.

With 8 GiB of disk swap the swap rule (RAM and swap both above
`SwapUsedLimit`) fires late, after a long stall on the SSD. Memory pressure
is therefore the main trigger: 50 % for the user session (the Fedora
default) instead of 80 %. The swap limit stays as a backstop.

Trade-off: unsaved work in the killed app is lost. A hard reset loses it
in every app.

## Deploy

Run the `install` lines from the repo root: from anywhere else the relative
source path does not exist, and `install -D` still creates the empty target
directory. All commands work in fish and bash.

Swapfile (once):

```
sudo mount --mkdir -o subvolid=5 UUID=17c4800a-12f1-4656-b5a3-8638a9e3250d /run/btrfs-root
sudo btrfs subvolume create /run/btrfs-root/@swap
sudo umount /run/btrfs-root
sudo mkdir /swap
sudoedit /etc/fstab
```

Add these two lines to `/etc/fstab`:

```
UUID=17c4800a-12f1-4656-b5a3-8638a9e3250d /swap          btrfs   subvol=/@swap,defaults,noatime 0 0
/swap/swapfile                            none           swap    defaults 0 0
```

Then:

```
sudo systemctl daemon-reload
sudo mount /swap
sudo btrfs filesystem mkswapfile --size 8g /swap/swapfile
sudo swapon /swap/swapfile
```

Config files, zswap on, zram off:

```
sudo install -Dm644 proteus/tmpfiles/zswap.conf /etc/tmpfiles.d/zswap.conf
sudo install -Dm644 proteus/systemd/user/slice.d/50-oomd-pressure.conf /etc/systemd/user/slice.d/50-oomd-pressure.conf
sudo install -Dm644 proteus/oomd/10-swap-limit.conf /etc/systemd/oomd.conf.d/10-swap-limit.conf
sudo install -Dm644 proteus/journald/50-journal-size.conf /etc/systemd/journald.conf.d/50-journal-size.conf
sudo systemd-tmpfiles --create /etc/tmpfiles.d/zswap.conf
sudo ln -s /dev/null /etc/systemd/zram-generator.conf
sudo systemctl enable --now systemd-oomd.service
```

`enable` also enables `systemd-oomd.socket` (`Also=` in the unit). Reboot
afterwards: that drops the zram device and loads the user drop-in into the
user manager.

Rollback: remove `/etc/systemd/zram-generator.conf` (the symlink) and
`/etc/tmpfiles.d/zswap.conf`, delete the two `fstab` lines, reboot; the
subvolume can stay.

## Verify

- `swapon --show`: only `/swap/swapfile`, 8G, no `/dev/zram0`.
- `cat /sys/module/zswap/parameters/enabled`: `Y`. Once swap is in use,
  `/proc/meminfo` shows `Zswap` (pool size) and `Zswapped` (data in it).
- `oomctl`: swap used limit 85 %; the slices under `user@1000.service`
  (`app.slice`, `background.slice`, ...) list a memory pressure limit of
  50 %, `system.slice` keeps 80 %. If the lists are empty, reboot once.
- `systemd-analyze cat-config systemd/journald.conf`: `50-journal-size.conf`
  comes after the CachyOS `00-journal-size.conf`.
- After a kill: `journalctl -u systemd-oomd` names the killed cgroup.

## If it still freezes

Alt+SysRq+F (SysRq is on PrtSc, on the Switch keyboard possibly with Fn)
triggers the kernel OOM killer by hand; `kernel.sysrq = 1` allows it. Then
check `journalctl -b -1` around the freeze, and the Node Exporter metrics
`node_memory_SwapFree_bytes` and `node_pressure_memory_stalled_seconds_total`
for the minutes before it.
