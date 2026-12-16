#!/usr/bin/env bash
# Usage: bash test_card.sh /path/to/configured-mednafen /path/to/exclusive-scratch
set -eu
here=$(cd "$(dirname "$0")" && pwd -P)
core=$(cd "$1" && pwd -P)
scratch=$(cd "$2" && pwd -P)
test -f "$core/include/config.h"
test -f "$core/src/psx/emucap_profile.h"
TMPDIR=$(mktemp -d "$scratch/card.XXXXXXXX")
export TMPDIR
cd "$TMPDIR"
ulimit -c 0
flags=(-std=gnu++11 -O1 -fno-pie -no-pie -ffunction-sections -fdata-sections
       -I"$core/include" -idirafter "$core/include/mednafen" -idirafter "$core/src" -I"$core/src/psx" -DHAVE_CONFIG_H)
for unit in frontio input/memcard input/multitap; do
    g++ "${flags[@]}" -c "$core/src/psx/$unit.cpp" -o "$(basename "$unit").o"
done
# Discard the module-wide peripheral catalogue in the test object only.
objcopy --remove-section=.init_array frontio.o frontio-test.o
g++ "${flags[@]}" -Wl,--gc-sections "$here/test_card.cpp" frontio-test.o memcard.o multitap.o -o card-test
./card-test
