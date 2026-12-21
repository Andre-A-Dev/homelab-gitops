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
