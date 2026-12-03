# Proteus

Acer Switch Alpha 12 (N16P3) on CachyOS, the mobile secondary workstation.
Its 4 GB of RAM are soldered. Dotfiles and user units come from
`shared/workstations/` like on every workstation; this folder holds the
system files only Proteus needs. Nothing deploys them: copy them by hand
(see "Deploy").

## Files

| File | Target | Purpose |
|---|---|---|
| `oomd/10-swap-limit.conf` | `/etc/systemd/oomd.conf.d/` | `SwapUsedLimit=85%`: systemd-oomd kills before the desktop freezes |
| `journald/50-journal-size.conf` | `/etc/systemd/journald.conf.d/` | `SystemMaxUse=500M` instead of the CachyOS cap of 50M |

## Out-of-memory handling

Proteus has 3.7 GiB of usable RAM plus a zram swap of the same size
(`zram-size = ram` from `cachyos-settings`). When both fill up, the kernel
OOM killer does not step in: zram keeps compressing, the system thrashes and
the desktop freezes until a hard reset.

systemd-oomd ends that by killing the app with the most swap (or the most
memory stall) as a whole cgroup, e.g. all of Steam. `cachyos-settings`
already provides the policy: `ManagedOOMSwap=kill` and a memory pressure
limit of 80 % on `system.slice` and, through a user generator, on every
slice of the user session; `session.slice` (Plasma, KWin) is exempt with
`ManagedOOMPreference=omit`. The service itself has to be enabled by hand.

The swap rule fires only when used RAM (`MemTotal` minus `MemAvailable`)
and used swap both exceed `SwapUsedLimit`. The default of 90 % left
`MemAvailable` right at the edge during the freezes; 85 % catches them and
stays clear of normal use.

Trade-off: unsaved work in the killed app is lost. A hard reset loses it
in every app.

## Deploy

From the repo root on Proteus (fish or bash):

```
sudo install -Dm644 proteus/oomd/10-swap-limit.conf /etc/systemd/oomd.conf.d/10-swap-limit.conf
sudo install -Dm644 proteus/journald/50-journal-size.conf /etc/systemd/journald.conf.d/50-journal-size.conf
sudo systemctl restart systemd-journald
sudo systemctl enable --now systemd-oomd.service
```

`enable` also enables `systemd-oomd.socket` (`Also=` in the unit).

## Verify

- `oomctl`: the swap used limit reads 85 %, and the monitored cgroups list
  `system.slice` plus the slices under `user@1000.service` (`app.slice`,
  `background.slice`, ...). If the lists are empty, reboot once.
- `systemd-analyze cat-config systemd/journald.conf`: `50-journal-size.conf`
  comes after the CachyOS `00-journal-size.conf`.
- After a kill: `journalctl -u systemd-oomd` names the killed cgroup.

## If it still freezes

Alt+SysRq+F (SysRq is on PrtSc, on the Switch keyboard possibly with Fn)
triggers the kernel OOM killer by hand; `kernel.sysrq = 1` allows it. Then
check `journalctl -b -1` around the freeze, and the Node Exporter metrics
`node_memory_SwapFree_bytes` and `node_pressure_memory_stalled_seconds_total`
for the minutes before it.
