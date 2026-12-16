# PS1 · arena de streaming de 240 MiB

Inclua [ps1_stream_arena.h](ps1_stream_arena.h) em código C99 ou C++11. Defina `-DHELENGINE_PS1_STREAM_256_MIB=1` apenas no jogo experimental. Antes de iniciar a CPU, confirme no lançador que o perfil da geração atual atesta `ram_mib.ram=256` e `verified=true`. A opção de compilação é uma declaração do jogo. Não detecta a RAM disponível. Sem a opção, a inicialização e a cópia falham e a alocação devolve NULL.

Use uma única arena, com acesso serializado. A faixa KSEG0 vai de `0x81000000` até `0x90000000` exclusivo. Os primeiros 16 MiB físicos permanecem fora dela. A inicialização só grava o cursor, sem sondar a RAM, alterar o linker, estender o heap ou mover a pilha. Repita a inicialização para descartar tudo quando nenhum consumidor mantiver referências. Os dados antigos não são apagados.

```c
#include "ps1_stream_arena.h"

static he_ps1_stream_arena stream;
static void *sector;

int start_stream(void) {
    if (!he_ps1_stream_init(&stream)) return 0;
    sector = he_ps1_stream_alloc(&stream, 2048, 64);
    return sector != NULL;
}

int cache_cd_sector(const void *completed_cd_buffer) {
    return he_ps1_stream_store(&stream, sector, completed_cd_buffer, 2048);
}

int prepare_gpu_sector(void *idle_gpu_buffer) {
    return he_ps1_stream_fetch(&stream, idle_gpu_buffer, sector, 2048);
}
```

A alocação exige tamanho positivo e alinhamento potência de dois. Consulte `he_ps1_stream_remaining` para obter os bytes livres antes de descontar o alinhamento. A cópia confere o intervalo usado da arena. O jogo controla o tamanho e a validade de cada bloco.

**Mantenha o DMA nos buffers baixos do jogo.** O caminho do CD é DMA para buffer baixo, espera da conclusão, barreira de aquisição e cópia por CPU para a arena. Para a GPU, copie por CPU para um buffer baixo livre, execute a barreira de liberação e só então envie o DMA. Preserve a posse do buffer até a conclusão. Use por exemplo as barreiras de `psyqo::Kernel`. As funções de cópia aceitam buffers de propriedade do chamador alinhados a 4 bytes em KSEG0 ou KSEG1, na faixa física `[0x10000, 0x1f0000)`. A validação de espaço não reserva memória baixa nem substitui os requisitos de tamanho do periférico.

No perfil Mednafen, o acesso de dados da CPU em KSEG0 e KSEG1 chega ao mesmo armazenamento. A arena guarda dados usados somente pela CPU, portanto dispensa o alias uncached KSEG1. Trocar o alias não amplia a largura do endereço DMA. Nunca mascare um endereço alto para enviá-lo ao CD ou à GPU.

## Teste nativo

Na raiz de helengine-ps1, com `LEASE` apontando para uma pasta temporária exclusiva e vigente, execute em host de 64 bits. O teste reserva duas regiões privadas de 64 KiB sem substituir mapeamentos existentes e falha se os endereços estiverem ocupados.

```bash
set -eu
export TMPDIR="$LEASE" TEMP="$LEASE" TMP="$LEASE"
src=tools/harness/hardware-profiles/ps1/guest/test_stream_arena.c
for enabled in 0 1; do
  gcc -std=gnu99 -Wall -Wextra -Werror -O2 -DHELENGINE_PS1_STREAM_256_MIB=$enabled "$src" -o "$LEASE/test-c-$enabled"
  g++ -std=c++11 -x c++ -Wall -Wextra -Werror -O2 -DHELENGINE_PS1_STREAM_256_MIB=$enabled "$src" -o "$LEASE/test-cxx-$enabled"
  "$LEASE/test-c-$enabled"
  "$LEASE/test-cxx-$enabled"
done
```

O teste cobre limites, alinhamento, esgotamento, reinicialização, validação de buffers e ida e volta de um setor. A validação nativa não exercita DMA, CPU MIPS ou emulação.
