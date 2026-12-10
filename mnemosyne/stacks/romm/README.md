# romm

[RomM](https://github.com/rommapp/romm) — ROM library with metadata, browser
play (EmulatorJS) and save sync across devices. Holds the Game Boy, Game Boy
Color and Game Boy Advance cartridges dumped with the GB Operator (Playback).
Reached at `https://romm.home`; RomM has its own login, the first visit
creates the admin account.

## Containers

| Container | Image | Purpose |
|---|---|---|
| `romm` | `rommapp/romm:5` | App, web UI, scanner; runs Valkey internally (task queue) |
| `romm-db` | `mariadb:12.3` | Library index, users, device sync state |

## Storage

| Path | Container path | Backup |
|---|---|---|
| `/mnt/codex/romm/data/library` | `/romm/library` | `romm-data.tar.gz` |
| `/mnt/codex/romm/data/assets` | `/romm/assets` | `romm-data.tar.gz` — saves and states, per user and ROM |
| `/mnt/codex/romm/data/config` | `/romm/config` | `romm-data.tar.gz` — optional `config.yml` |
| `/mnt/codex/romm/db` | `/var/lib/mysql` | `romm-db.sql` (`mariadb-dump`, never tar'd) |
| named volume `romm-resources` | `/romm/resources` | none — covers and screenshots, a rescan fetches them again |
| named volume `romm-redis-data` | `/redis-data` | none — task queue |

RomM's backend runs as root inside the container; only the nginx workers run
as `romm` (UID 1000). Folders and files it creates (uploads, platform folders
from the setup wizard) belong to root. The bind sources themselves belong to
the login user (UID 1000), which RomM does not need but keeps them editable
from the host.

## Library layout

RomM's default structure A, platform folders named by their slug:

```
/mnt/codex/romm/data/library/
└── roms/
    ├── gb/
    ├── gbc/
    └── gba/
```

The GBA BIOS is not needed: EmulatorJS and mGBA boot without it. If it is
wanted anyway, it goes to `library/bios/gba/`.

## Metadata

Hasheous matches ROMs by hash (no account). IGDB adds the details and covers:
a Twitch developer application, client ID and secret go into `.env`
(`IGDB_CLIENT_ID`, `IGDB_CLIENT_SECRET`). Without them, Hasheous alone still
identifies the games.

## Save sync

Browser play syncs saves with the server on its own. Native emulators sync
through RetroArch Cloud Sync or the companion apps (Argosy on Android, Grout
on muOS). The folder watcher and SSH push/pull
(`ENABLE_SYNC_FOLDER_WATCHER`, `ENABLE_SYNC_PUSH_PULL`) are not enabled; they
need an additional `/romm/sync` mount. Fallback if sync through RomM does not
work out: Syncthing, which already runs on Mnemosyne.

Playback (GB Operator) stores its saves as `.sav`; upload them to the game in
RomM, or write a save from RomM back to the cartridge with Playback's
*Upload Save*.
