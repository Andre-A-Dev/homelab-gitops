# scripts

Repo-level tools for maintaining and publishing this repository.
Not intended for deployment on individual hosts. On the workstations,
`shared/workstations/install.sh` links `sync_public.py` and `audit_repo.py`
into `~/.local/bin` as `sync-public` and `audit-repo`.

---

## Overview

| Script | Language | Purpose |
|---|---|---|
| `repo-tree.py` | Python | Print a directory tree respecting `.gitignore` |
| `export_public.py` | Python | Export a sanitized public copy of the repo |
| `audit_repo.py` | Python | Scan repo for secrets before publishing |
| `update-hosts.sh` | Bash | Guided `system-update` run over all servers, with a Markdown report |
| `prompt.sh` | Bash | Host-aware bash prompt for all servers (sourced, not executed) |
| `deploy-prompt.sh` | Bash | Copy `prompt.sh` to all servers and Pandora and hook it into `~/.bashrc` of the login user and root |
| `sync_public.py` | Python | Sync the sanitized repo into the local clone of the public mirror; linked as `sync-public` |
| `publicignore.py`, `publiccheck.py` | Python | Blocklist and content checks shared by `export_public.py` and `sync_public.py` |
| `ci/` | Python, sh | CI checks (`check_configs.py`, `check_env_drift.py`) and the ntfy notifier, run by the Gitea and the GitHub CI; runnable locally |

---

## repo-tree.py

Prints a directory tree of the repo, respecting `.gitignore`. Useful for
documenting the current structure or reviewing what is tracked by git.

```bash
python repo-tree.py                             # current directory
python repo-tree.py ~/homelab-infra             # explicit path
python repo-tree.py --depth 3                   # limit depth
python repo-tree.py --out tree.txt              # write to file
python repo-tree.py --all                       # ignore .gitignore
```

---

## export_public.py

Exports a sanitized copy of the repo suitable for publishing on GitHub.
Replaces internal IPs, personal domains, and usernames with generic
placeholders. Removes sensitive files (`.env`, private keys, `hooks.json`).

Automatically runs `audit_repo.py` on the export before finishing.
Aborts if the repo tracks symlinks: the copy would contain the link target's
content, bypassing the blocklist. `sync_public.py` applies the same check.

Before writing anything, both scripts run the content checks in
`publiccheck.py` over every file they would publish and abort with exit
code 1 on a finding: binaries outside an allowlist (`.png`, `.ico`, `.ttf`,
`.woff2`), allowed binaries whose bytes match a sanitizer rule, database
signatures (SQLite, KeePass, PostgreSQL, Redis), private keys, password
hashes, known token formats and Kubernetes Secrets with data. SQLite files,
key stores, SOPS files and common credential files are excluded by name.

```bash
python export_public.py                         # export next to current repo
python export_public.py --out /path/to/output  # explicit output path
python export_public.py --dry-run              # show what would happen
python export_public.py --push https://github.com/you/homelab-gitops.git
python export_public.py --overwrite            # update existing export
```

---

## audit_repo.py

Scans the working tree and full git history for secrets, tokens, and sensitive
values. Used as a pre-publication check; also called automatically by
`export_public.py`.

```bash
python audit_repo.py                           # scan with console output
python audit_repo.py --no-history              # skip git history scan
python audit_repo.py --fix-hints               # include remediation hints
python audit_repo.py --template config/audit_report.html.j2  # HTML report
```

**Optional dependencies:** `pip install colorama jinja2` (colour output + HTML
report)

---

## update-hosts.sh

Runs `system-update` on all servers via SSH, one host at a time, in the order
of [wiki/Update-Strategy.md](../wiki/Update-Strategy.md#system-updates). For
the monthly update window, started by hand; every update and every reboot
asks first. Uses the admin SSH aliases (interactive `sudo` on the hosts).

Per host: dry-run → confirm (yes / skip / quit) → update → reboot if the host
requires one and you confirm → wait for a new boot ID and a finished boot. A
non-zero exit code, failed systemd units or a failed reboot stop the run
unless you confirm to continue.

```bash
./scripts/update-hosts.sh                  # all servers
./scripts/update-hosts.sh --from boreas    # resume after an abort
```

On exit, also after an abort or Ctrl-C, it writes a Markdown report to
`$UPDATE_REPORT_DIR/System-Update_<YYYY-MM-DD_HHMM>.md` (default: `$HOME`):
a summary table, then per host the exit code, failed units, reboot, kernel
and the package changes from `/var/log/apt/history.log`. Point
`UPDATE_REPORT_DIR` at a vault folder to keep the reports there (fish:
`set -Ux UPDATE_REPORT_DIR <path>`).
