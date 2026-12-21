#!/bin/bash
# Cross-build waybar from sid as a trixie backport for Pandora (arm64).
# Runs inside a debian:trixie amd64 container on an x86 workstation; the
# packages and build.log land in /out. See pandora/README.md, "waybar
# backport", for the docker command.
set -euo pipefail

VERSION=0.16.0-1
# Below an official backport of the same version (~bpo13+1), so apt
# replaces this build once trixie-backports ships one; above trixie's 0.12.
BPO_VERSION="${VERSION}~bpo13+0~local1"
OUT=/out

if [[ ! -f /.dockerenv && ! -f /run/.containerenv ]]; then
  echo "Refusing to run outside a container: this script changes apt sources." >&2
  exit 1
fi
: "${HOST_UID:?set HOST_UID to own the results}" "${HOST_GID:?set HOST_GID}"
# Also on failure, or the user cannot delete the root-owned results
trap 'chown -R "$HOST_UID:$HOST_GID" "$OUT"' EXIT

exec > >(tee "$OUT/build.log") 2>&1
export DEBIAN_FRONTEND=noninteractive

dpkg --add-architecture arm64

# sid sources only, no sid binaries. apt verifies the signed Release ->
# Sources -> file checksum chain when it downloads them.
cat > /etc/apt/sources.list.d/sid-src.sources <<'EOF'
Types: deb-src
URIs: http://deb.debian.org/debian
Suites: sid
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF

# waybar 0.16 always builds ext-background-effect-v1 (bar blur), which
# trixie's wayland-protocols 1.44 lacks; protocol/meson.build's '>=1.41'
# guard does not help, src/bar.cpp includes the header unconditionally.
# wayland-protocols is build-time XML only, so this adds no runtime Depends.
cat > /etc/apt/sources.list.d/trixie-backports.sources <<'EOF'
Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie-backports
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF

apt-get update
apt-get install -y --no-install-recommends \
  build-essential crossbuild-essential-arm64 devscripts dpkg-dev ca-certificates

for older in "${VERSION}~bpo13+1" "$VERSION"; do
  if ! dpkg --compare-versions "$BPO_VERSION" lt "$older"; then
    echo "BPO_VERSION $BPO_VERSION is not below $older" >&2
    exit 1
  fi
done

mkdir -p /build
cd /build
apt-get source --download-only "waybar=$VERSION"
dpkg-source -x "waybar_$VERSION.dsc"
cd "waybar-${VERSION%-*}"

DEBFULLNAME="Local backport" DEBEMAIL="backport@localhost" \
  dch --force-bad-version --newversion "$BPO_VERSION" \
  --distribution trixie-backports --force-distribution \
  "Rebuild for trixie, cross-built for arm64."
dpkg-parsechangelog -S Version

apt-get build-dep -y --no-install-recommends -a arm64 ./
apt-get install -y --no-install-recommends -t trixie-backports wayland-protocols
dpkg-query -W wayland-protocols
dpkg-buildpackage -a arm64 -B -us -uc

cd /build
cp -v ./*.deb ./*.buildinfo ./*.changes "$OUT/"

echo "=== verification"
main_deb=$(find "$OUT" -maxdepth 1 -name "waybar_${BPO_VERSION}_arm64.deb")
dpkg-deb -I "$main_deb"
echo "--- ext/workspaces module (man page):"
# meson drops the module silently when wayland-protocols is too old
if ! dpkg-deb -c "$main_deb" | grep 'waybar-ext-workspaces.5'; then
  echo "ext/workspaces missing: waybar-ext-workspaces.5 is not in the package" >&2
  exit 1
fi
echo "--- sha256"
sha256sum "$OUT"/*.deb
