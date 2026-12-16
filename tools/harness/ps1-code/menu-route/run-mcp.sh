#!/usr/bin/env bash
# Windows/WSL2. One private mount namespace and temporary home per invocation.
set -euo pipefail
umask 077
lease=${HELWORKS_SWEET_TEMP:?set the WSL path of the verified Sweet Storage lease}
test "$(dirname "$lease")" = /mnt/c/sweet-temp
test "$(realpath -e "$lease")" = "$lease"
here=$(dirname "$(realpath -e "$0")")
project=$(realpath -e "$here/../../../..")
test "$PWD" = "$project"
builds=$(realpath -e "$project/../builds/helengine-ps1")
assets="$builds/ps1-gpu-8000"
repo=$(realpath -e "${EMUCAP_REPO_ROOT:-$project/../reference/emucap}")
for adapter in mesen2 mame-pc98 mednafen; do
    test -f "$repo/adapters/$adapter/launch.sh"
done
mkdir -p "$lease/mcp-home"
test "$(realpath -e "$lease/mcp-home")" = "$lease/mcp-home"
test -z "$(ls -A "$lease/mcp-home")"
program=mcp_route.py
if [[ ${1:-} == --check-server ]]; then
    shift
    program=check_server.py
fi
exec unshare --user --map-root-user --mount --propagation private env -i \
    PATH=/usr/bin:/bin HOME="$lease/mcp-home" TMPDIR="$lease/mcp-home" HELWORKS_SWEET_TEMP="$lease" \
    EMUCAP_REPO_ROOT="$repo" MEDNAFEN_BIN="$assets/dense/mednafen" \
    EMUCAP_MEDNAFEN_FIRMWARE="$assets/firmware" SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy \
    LD_LIBRARY_PATH="$assets/runtime" sh -ec '
        mount -t tmpfs -o size=512m,mode=0700,nosuid,nodev tmpfs "$HOME"
        exec python3 -B "$@"
    ' sh "$here/$program" --mcp "$assets/dense/emucap-mcp" "$@"
