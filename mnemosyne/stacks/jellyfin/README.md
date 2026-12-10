# jellyfin

[Jellyfin](https://jellyfin.org) — media server for the series and films
ripped from my own DVDs. Reached at `https://jellyfin.home`; Jellyfin has its
own login, the first visit runs the setup wizard and creates the admin
account. Clients: the Jellyfin apps on Google TV and the phone, Swiftfin or
Infuse on Apple TV; outside the home network through Zephyros or Tailscale.

## Containers

| Container | Image | Purpose |
|---|---|---|
| `jellyfin` | `jellyfin/jellyfin:12` | Server, web UI, library scanner; SQLite database in `/config` |

## Storage

| Path | Container path | Backup |
|---|---|---|
| `/mnt/codex/jellyfin/config` | `/config` | `jellyfin-config.tar.gz` — database, users, watch state, metadata, plugins |
| `/mnt/codex/jellyfin/cache` | `/cache` | none — image cache and transcode scratch space |
| `/mnt/media/library` | `/media` (read-only) | none — the discs are the backup, a lost file is ripped again |

`/mnt/media` is the WD My Passport (USB, ext4, `nofail`). The library bind
has `create_host_path: false`: without the disk, the container refuses to
start instead of scanning an empty folder, which would drop every item and
its watch state. After remounting the disk, start it by hand:
`docker start jellyfin`. Docker does not wait for this disk at boot on
purpose; a missing media disk must not hold back every other stack. A lost
start shows up as `ServiceDown` for `jellyfin.home`.

The container runs as the login user (UID 1000), who owns all three bind
sources. Copy new rips to `/mnt/media/library/` as that user.

## Library layout

Jellyfin's naming scheme, one library per folder:

```
/mnt/media/library/
├── shows/
│   └── Star Trek Deep Space Nine (1993)/
│       └── Season 01/
│           └── Star Trek Deep Space Nine (1993) S01E01.mkv
└── movies/
    └── <Title> (<Year>)/
        └── <Title> (<Year>).mkv
```

In the setup wizard: library "Shows" (content type *Shows*) on
`/media/shows`, library "Movies" on `/media/movies`.

## Direct play only

The Pi 5 has no hardware video encoder, and Jellyfin has deprecated hardware
acceleration on the Raspberry Pi. A software transcode saturates the CPU, so
every file must play as it is. Two sides keep it that way:

- **When ripping** (HandBrake on AstraeusNX): H.264 or HEVC 8-bit at the
  original resolution, deinterlaced, MKV. DVD subtitles are bitmaps (VobSub)
  and force a transcode on clients that cannot render them: drop them, burn
  in only the forced ones, or convert them to SRT by OCR.
- **In Jellyfin** (Dashboard → Playback → Transcoding and the library
  settings): no hardware acceleration, trickplay and chapter image
  extraction off, and the internet streaming bitrate limit per user above
  the bitrate of the files, otherwise remote clients request a transcode.

The container's `cpus: 2` limit caps the damage if a transcode happens
anyway. Should transcoding become necessary, the server moves to Daidalos
(Intel Quick Sync), not to more CPU here.
