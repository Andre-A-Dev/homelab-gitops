# Caddy

Caddy is the reverse proxy for all services on Mnemosyne and the secondary proxy on Zephyros. It handles TLS automatically -- Let's Encrypt for public domains, an internal CA for `.home` domains.

---

## Why Caddy

- **Automatic TLS** -- no manual certificate management, no Certbot cron jobs
- **Internal CA** -- issues trusted certificates for `.home` domains without self-signed warnings, after a one-time root certificate import per client
- **Minimal config** -- adding a service is a three-line block; no YAML anchors, no label-based magic

---

## Two instances

| Instance | Host | Port | Role |
|---|---|---|---|
| Mnemosyne | Mnemosyne | `80`, `443` | Primary reverse proxy + internal CA |
| Zephyros | Zephyros | `80`, `443` | Reverse proxy → Mnemosyne via Tailscale |

The instances are independent. Each has its own CA and issues its own certificates. Clients on the remote network import the Zephyros CA; clients on the home network import the Mnemosyne CA.

---

## Mnemosyne Caddy

### Network architecture

`caddy_proxy` is an external Docker network, created once by hand (`docker network create caddy_proxy`); no stack creates it, Caddy included. Caddy and every service that should be reachable through it join this network. Caddy resolves container names directly -- no IP addresses needed in the Caddyfile.

```
Client → Caddy :443 → container-name:port (via caddy_proxy network)
```

Services that run outside Docker are proxied to host addresses: Syncthing (systemd) to the host's LAN IP, the rack display mirror (systemd) to the Docker gateway `172.24.0.1`. The compose file also maps `host.docker.internal` to the host gateway (`extra_hosts`).

### Caddyfile patterns

**Standard internal service:**

```caddy
service.home {
  tls internal
  import lan_only
  reverse_proxy container-name:port
}
```

`import lan_only` is mandatory for every `.home` site. Port 443 is forwarded from the internet for the public sites, and Caddy selects a site by SNI/Host only -- without the snippet, a `.home` site answers anyone who sends its name to the public IP. The snippet at the top of the Caddyfile aborts every connection from outside the private ranges and Tailscale (`100.64.0.0/10`). `scripts/ci/check_configs.py` fails on a `.home` site without it. Caddy publishes its ports on IPv4 only (`0.0.0.0:443:443`): over IPv6, docker-proxy hands the connection to Caddy with a Docker gateway address, which is a private range and would pass the snippet.

**Public service (Let's Encrypt):**

```caddy
cloud.yourdomain.dedyn.io {
  reverse_proxy container-name:port
}
```

No `tls` directive needed -- Caddy requests a Let's Encrypt certificate automatically for any domain it can verify via HTTP-01 or DNS-01.

**Forwarding a real IP (Vaultwarden):**

```caddy
vault.home {
  tls internal
  import lan_only
  reverse_proxy vaultwarden:80 {
    header_up X-Real-IP {remote_host}
  }
}
```

Vaultwarden logs the client IP, not Caddy's internal IP.

**Token injection (Viessmann API):**

```caddy
viessmann.home {
  tls internal
  import lan_only
  reverse_proxy http://192.168.1.13:8081 {
    header_up Authorization "Bearer {env.VIESSMANN_API_TOKEN}"
  }
}
```

The token lives in Caddy's `.env`, never in the browser or in Grafana panel HTML.

**Streaming / SSE services:**

```caddy
jobiris.home {
  tls internal
  import lan_only
  reverse_proxy jobiris-board:8042 {
    flush_interval -1
    transport http {
      versions 1.1
    }
  }
}
```

`flush_interval -1` disables response buffering for server-sent events. `versions 1.1` forces HTTP/1.1 for services that do not support HTTP/2.

### Data paths

| What | Path |
|---|---|
| TLS certificates + CA | `/mnt/vault/caddy/data/` |
| Caddy config cache | `/mnt/vault/caddy/config/` |
| Caddyfile | `~/stacks/caddy/Caddyfile` |

---

## Adding a new internal service

1. **Add a block to the Caddyfile** (`~/stacks/caddy/Caddyfile`):

```caddy
service.home {
  tls internal
  import lan_only
  reverse_proxy <container-name>:<port>
}
```

2. **Join the `caddy_proxy` network** in the service's `docker-compose.yml`:

```yaml
networks:
  caddy_proxy:
    external: true
```

And add the network to the service itself:

```yaml
services:
  myservice:
    ...
    networks:
      - caddy_proxy
```

3. **Add a DNS record** in Pi-hole: **Settings → Local DNS Records** → `service.home` → `192.168.1.10`

4. **Apply the Caddyfile change:**

```bash
cd ~/stacks/caddy && docker compose up -d --force-recreate caddy
```

> **Recreate, don't `caddy reload`.** Git and editors save atomically (write new file + rename), which swaps the inode; the running container keeps the old one, so a reload re-reads the old file. Details and the test: [Why a recreate](#why-a-recreate).

### Why a recreate

Verified on Mnemosyne on 2026-11-16:

- Caddy runs without `--watch` (`pgrep -a caddy` → `caddy run --config /etc/caddy/Caddyfile --adapter caddyfile`). It reads the Caddyfile on start and on `caddy reload`, never on its own.
- The Caddyfile is a single-file bind mount. After an atomic replace on the host, a test container with the same kind of mount saw:

| Action | Container sees |
|---|---|
| none (running container, what `caddy reload` reads) | old file |
| `docker restart` | new file |
| recreate | new file |

`restart` would pick up a Caddyfile change, but not a change to `.env` or `docker-compose.yml`. `up -d --force-recreate` covers all three and is what the deploy handler runs, so it is the one command the docs use. `--watch` would not help either: inside the container it watches the old inode.

Re-run the test (throwaway container from the local `caddy:2` image, leaves the real Caddy alone):

```bash
d=$(mktemp -d) && echo old > "$d/f"
sudo docker run -d --name inode-test -v "$d/f:/f:ro" caddy:2 sleep 300
echo new > "$d/f.tmp" && mv "$d/f.tmp" "$d/f"     # atomic save, like git/editors
echo "running:   $(sudo docker exec inode-test cat /f)"
sudo docker restart inode-test >/dev/null
echo "restart:   $(sudo docker exec inode-test cat /f)"
sudo docker rm -f inode-test >/dev/null
sudo docker run -d --name inode-test -v "$d/f:/f:ro" caddy:2 sleep 300 >/dev/null
echo "recreate:  $(sudo docker exec inode-test cat /f)"
sudo docker rm -f inode-test >/dev/null; rm -r "$d"
```

---

## Internal CA

Caddy acts as its own certificate authority for `.home` domains. On the first start it generates a root CA stored in `/mnt/vault/caddy/data/caddy/pki/authorities/local/`.

All `.home` certificates are signed by this CA. Browsers and OS certificate stores trust them after a one-time import of the root certificate.

### Extract the root certificate

```bash
docker cp caddy:/data/caddy/pki/authorities/local/root.crt ~/caddy-root.crt
```

### Import per platform

**Windows:**
Double-click `caddy-root.crt` → Install Certificate → Local Machine → Trusted Root Certification Authorities

**Android:**
Copy via Syncthing or ADB → Settings → Security → Install certificate → CA certificate

> Use Brave or Chrome for `.home` access -- Firefox on Android uses its own certificate store and ignores the system CA.

**CachyOS / Arch:**
```bash
sudo install -m 644 ~/caddy-root.crt /etc/ca-certificates/trust-source/anchors/caddy-mnemosyne.crt
sudo update-ca-trust
```

`update-ca-trust` rebuilds `/etc/ssl/certs/ca-certificates.crt`, which curl, Git, Python and Qt read. `libnssckbi.so` is a symlink to `p11-kit-trust.so` on CachyOS, so Firefox and Chromium see the system anchors too (restart the browser after the import). One file name per CA: the Mnemosyne and Zephyros roots have the same subject (`Caddy Local Authority - <year> ECC Root`) and differ only in their key. `sudo trust anchor --store` works as well, but names its file after that subject.

Mobile workstations that also connect from the remote network need the Zephyros root next to it (see [Zephyros Caddy](#zephyros-caddy)): there `.home` resolves to Zephyros, whose certificates chain to its own CA. With only the Mnemosyne root installed, curl fails with `curl: (60) unable to get local issuer certificate`.

```bash
# on Zephyros
docker exec caddy cat /data/caddy/pki/authorities/local/root.crt > ~/zephyros-ca.crt
# on the workstation, after copying the file
sudo install -m 644 ~/zephyros-ca.crt /etc/ca-certificates/trust-source/anchors/caddy-zephyros.crt
sudo update-ca-trust
```

Check: `trust list --filter=ca-anchors | grep -A2 Caddy` lists one entry per imported root.

Electron apps (VSCodium, Bitwarden desktop) ignore the system CA. Add to the NSS database:

```bash
certutil -d sql:$HOME/.pki/nssdb -A -t "CT,," -n "Caddy Local CA" -i ~/caddy-root.crt
```

---

## Zephyros Caddy

Zephyros runs a second Caddy instance as a lightweight reverse proxy. Devices on the remote network without Tailscale can access `.home` services by importing the Zephyros CA certificate once.

```
Remote device → Zephyros Caddy :443 → Mnemosyne Caddy (via Tailscale 100.x.x.x)
```

### Key differences from Mnemosyne

| | Mnemosyne | Zephyros |
|---|---|---|
| Ports | `80`, `443` | `80`, `443` (Pi-hole's web UI moved to `8081`) |
| Upstreams | Containers on `caddy_proxy`, host addresses | Mnemosyne's Tailscale IP, with the site's name as `Host` and SNI |
| Network | `caddy_proxy` (shared with services) | standalone bridge |
| Data path | `/mnt/vault/caddy/` (SSD) | `./data/` (local to repo) |
| TLS backend | own internal CA | `tls_insecure_skip_verify` (Mnemosyne CA not trusted) |

### Why `tls_insecure_skip_verify`

Zephyros forwards each request to Mnemosyne's Tailscale IP over HTTPS. Mnemosyne's Caddy presents a certificate signed by the Mnemosyne CA. Zephyros does not import that CA, so verification would fail. `tls_insecure_skip_verify` skips it -- the connection is still encrypted, just not verified by the intermediate hop.

The end-to-end trust is provided by the Zephyros CA on the client side, not by this hop.

### Caddyfile pattern (Zephyros)

Every proxied site imports one snippet with its own name:

```caddy
(mnemosyne) {
    tls internal
    reverse_proxy https://100.x.x.x {
        header_up Host {args[0]}
        transport http {
            tls_insecure_skip_verify
            tls_server_name {args[0]}
            versions 1.1
        }
    }
}

git.home {
    import mnemosyne git.home
}
```

The `header_up Host` is required -- Mnemosyne's Caddy matches the virtual host by the `Host` header. Without it, the request arrives with the wrong host and is rejected. `tls_server_name` is required too: the upstream is an IP, so without it Caddy sends no SNI, Mnemosyne's Caddy finds no certificate for the site and aborts the handshake (502).

Sites without a login of their own (`prometheus.home`, `alertmanager.home`, `alloy.home`) import `mnemosyne_readonly` instead, which answers anything but `GET` and `HEAD` with `403`: Mnemosyne trusts Zephyros' Tailscale IP like the home LAN, so every client on the remote network would otherwise get write access.

---

## Useful commands

```bash
# Validate the Caddyfile without applying
docker exec caddy caddy validate --config /etc/caddy/Caddyfile

# Certificates Caddy manages (one directory per issuer and site)
docker exec caddy find /data/caddy/certificates -name '*.crt'

# Caddy logs
docker compose -f ~/stacks/caddy/docker-compose.yml logs -f --tail 50

# Check which containers are on the proxy network
docker network inspect caddy_proxy
```

---

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `.home` domain not trusted | Root CA not imported | Import `caddy-root.crt` on the client (see above) |
| Caddyfile change not picked up after `caddy reload` | Atomic save swapped the inode; the running container keeps the old one | `docker compose up -d --force-recreate caddy` |
| `upstream dial error` | Service container not on `caddy_proxy` network | Add `caddy_proxy` to the service's `networks:` |
| `no upstream` for a new service | Compose not restarted after adding network | `docker compose up -d` in the service stack |
| Firefox on Android doesn't trust `.home` | Firefox uses own cert store | Use Brave or Chrome |
| Zephyros proxy returns 502 | Mnemosyne unreachable via Tailscale | `tailscale ping 100.x.x.x` from Zephyros |
| Streaming response buffered (SSE broken) | Missing `flush_interval -1` | Add to the relevant reverse_proxy block |
