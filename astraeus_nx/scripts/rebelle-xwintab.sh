#!/usr/bin/env bash
# Build XWinTab from a pinned tag and install it into the Rebelle Wine prefix.
#
# Wine's builtin wintab32 finds the tablet through XWayland, but Rebelle never
# receives a packet from it. XWinTab (https://github.com/Graham--M/XWinTab,
# MIT) replaces wintab32.dll and reads the stylus over its own X11 connection.
# It is built here from source, not vendored.
#
# Usage: rebelle-xwintab.sh [WINEPREFIX]
# Needs: git, wine (winegcc), mingw-w64-gcc
set -euo pipefail

readonly XWINTAB_REPO="https://github.com/Graham--M/XWinTab.git"
readonly XWINTAB_TAG="v0.5.0"
readonly XWINTAB_COMMIT="ce23c85b14d1adece10880112ce91fbf46a10ae3"

usage() {
  cat <<EOF
Usage: $(basename "$0") [WINEPREFIX]

Builds XWinTab $XWINTAB_TAG and installs it next to every Rebelle*.exe under
WINEPREFIX/drive_c/Program Files, then sets the wintab32 DLL override to native.
Default WINEPREFIX: ~/.local/share/wineprefixes/rebelle

Run it again after installing a new Rebelle version (new install directory)
or when pen pressure stops working after a Wine update.
EOF
}

case "${1:-}" in
  -h|--help) usage; exit 0 ;;
esac

prefix="${1:-$HOME/.local/share/wineprefixes/rebelle}"

for cmd in git wine winegcc x86_64-w64-mingw32-gcc; do
  if ! command -v "$cmd" >/dev/null; then
    echo "Missing command: $cmd" >&2
    exit 1
  fi
done

shopt -s nullglob
targets=()
for exe in "$prefix/drive_c/Program Files/"Rebelle*/Rebelle*.exe; do
  targets+=("$(dirname "$exe")")
done
if (( ${#targets[@]} == 0 )); then
  echo "No Rebelle installation found under $prefix/drive_c/Program Files" >&2
  exit 1
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

git -c advice.detachedHead=false clone --quiet --depth 1 --branch "$XWINTAB_TAG" "$XWINTAB_REPO" "$work/src"
commit=$(git -C "$work/src" rev-parse HEAD)
if [[ $commit != "$XWINTAB_COMMIT" ]]; then
  echo "Tag $XWINTAB_TAG points to $commit, expected $XWINTAB_COMMIT. Review upstream before trusting it." >&2
  exit 1
fi

# Same commands as upstream build.sh
winegcc -o "$work/XWinTabHelper.dll.so" -shared -O2 \
  "$work/src/src/XWinTabHelper.c" "$work/src/src/XWinTabHelper.dll.spec" \
  -lxcb -lxcb-xinput
x86_64-w64-mingw32-gcc -shared -O2 -o "$work/wintab32.dll" "$work/src/src/WinTab.c"

for dir in "${targets[@]}"; do
  cp "$work/wintab32.dll" "$work/XWinTabHelper.dll.so" "$dir/"
  echo "Installed XWinTab $XWINTAB_TAG into $dir"
done

# native only: if XWinTab fails to load, fail visibly instead of silently
# falling back to Wine's builtin wintab32 without pressure.
WINEPREFIX="$prefix" wine reg add 'HKCU\Software\Wine\DllOverrides' \
  /v wintab32 /t REG_SZ /d native /f
