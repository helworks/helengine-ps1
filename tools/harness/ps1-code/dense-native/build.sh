#!/usr/bin/env bash
# Run from helengine-ps1 under WSL with a configured warmcd tree and its original Linux build log.
set -euo pipefail
: "${HELWORKS_SWEET_TEMP:?verified private Sweet Storage folder required}"
test "$(realpath -e "$HELWORKS_SWEET_TEMP")" = "$HELWORKS_SWEET_TEMP"
test "$(dirname "$HELWORKS_SWEET_TEMP")" = /mnt/c/sweet-temp
export TMPDIR="$HELWORKS_SWEET_TEMP" PYTHONDONTWRITEBYTECODE=1
s=$(realpath -e "${1:?warmcd build root required}")
c=$s/core
o=$PWD/tools/harness/ps1-code/dense-native
b=$HELWORKS_SWEET_TEMP/dense
meta=$(realpath -e "${2:?warmcd sidecar required}")
python3 -B "$o/apply_dense.py" "$c" "$b"
flags=(-std=gnu++17 -fsigned-char -fwrapv -fexceptions -DHAVE_CONFIG_H
       -I"$c/include" -I"$c/intl" -I"$s/deps/usr/include/SDL2" -I"$s/deps/usr/include"
       -I"$s/deps/usr/include/x86_64-linux-gnu" -I"$c/src/drivers" -O1 -g0 -fno-pie -no-pie)
g++ "${flags[@]}" "$o/test_dense.cpp" "$c/src/hash/sha256.o" -o "$b/test_dense"
"$b/test_dense" | python3 -B "$o/verify_hashes.py"
g++ "${flags[@]}" -c "$b/emucap.cpp" -o "$b/emucap.o"
python3 -B "$o/link_dense.py" "$c" "$s/warmcd.log" "$b" "$meta"
