---
paths:
  - "**/Dockerfile"
  - "**/.dockerignore"
---

# Dockerfile rules — local builds (update class C)

Applies to every `Dockerfile` in the repo.

## Context

- Every service with `build:` is class C and is built on the target host:
  Mnemosyne is arm64, so the base image and every wheel or npm package must
  exist for `linux/arm64`.
- A changed file in a build context is a deploy: the handler runs
  `docker compose build` and recreates the service. A failed build turns the
  job red before the recreate, so the old container keeps running.
- Base images get updates only through `docker compose build --pull` in the
  update window (`container-updates` skill). The handler's build does not
  pull.
- Don't touch a Dockerfile for style alone: every edit rebuilds and
  recreates its container (see "Surgical changes" in `CLAUDE.md`).

## Rules

- **Base image:** the official `python:3.X-slim` or `node:<major>-slim`.
  Tag at major.minor (Python) or major (Node), no patch, no digest. No
  Alpine for Python: musl has no prebuilt wheels for many packages, so pip
  compiles on the Pi.
- **Copy named paths** (`COPY app/ ./app/`, `COPY exporter.py .`). The
  build context of a stack directory holds `.env` and data directories on
  the host. `COPY . .` only together with a `.dockerignore` that excludes
  `.env`, data directories and `.git` (example:
  `mnemosyne/stacks/galatea/.dockerignore`).
- **Installs:** `pip install --no-cache-dir -r requirements.txt`,
  `npm ci --omit=dev`. Dependencies belong in `requirements.txt` or
  `package.json`, not inline in the `RUN` line (existing inline installs
  stay until the file is touched for another reason).
- **Non-root:** a new image runs as a non-root user: `USER nobody` when the
  app writes nothing, otherwise a fixed numeric UID that owns its data
  directory (pattern: `discord-inactivity`), or `user:` in the compose file
  (pattern: `galatea`). Switching an existing image means the bind-mounted
  data on the host must be re-owned first: name the `chown` as a manual
  step in the commit proposal and ask before proposing it.
- **Unbuffered output** when the app uses `print()`: `PYTHONUNBUFFERED=1`
  or `python -u` (both in use), otherwise `docker logs` lags behind.

## Verification

- `docker compose -f <stack>/docker-compose.yml config --quiet`
- No Docker daemon on the workstations: the build itself runs on deploy
  or as my step (`cd ~/stacks/<stack> && docker compose build`). Say so in
  the report instead of claiming the image builds.
- New base tag: confirm it lists `linux/arm64` on Docker Hub.
