#!/usr/bin/env bash
# Exercita a RAM real do núcleo sem iniciar o driver, o carregador ou a interface.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd -P)
core=$(cd "$1" && pwd -P)
test -f "$core/include/config.h"
test -f "$core/src/psx/emucap_profile.h"
work=$(mktemp -d)
cd "$work"
flags=(-std=gnu++11 -fno-pie -O1 -ffunction-sections -fdata-sections -DHAVE_CONFIG_H
       -I"$core/include" -idirafter "$core/src" -I"$core/intl" -I"$core/src/psx")
for f in psx cpu gte; do
    nice -n 10 g++ "${flags[@]}" -c "$core/src/psx/$f.cpp" -o "$f.o"
done
# A inscrição estática do módulo puxaria CD, vídeo, BIOS e front-end.
# Apenas a cópia para este teste de memória exclui esse inicializador.
objcopy --remove-section=.init_array psx.o ram.o
nice -n 10 gcc -O1 -ffunction-sections -fdata-sections -idirafter "$core/src" \
    -I"$core/include" -c "$core"/src/trio/*.c
nice -n 10 g++ "${flags[@]}" -no-pie -Wl,--gc-sections "$here/test_map.cpp" \
    cpu.o gte.o ram.o trio*.o -o check-map
env -i ./check-map
