# PS1 no Mednafen

Candidato experimental para o EmuCap Linux `36f5284b0d3001297bb8c6800f0dd346c42e249f`. A prova de frames em `../../ps1-frames/recapture/producer/record_frames.py` e a de timeline em `../../ps1-timeline/probe-tools/probe_timeline_ps1.py` usam Mednafen. Os binários das provas anteriores não implementam este perfil. O PSoXide continua fora deste ensaio.

## Streaming e armazenamento

Para comparar o leitor original com um perfil de leitura 4× e busca 2×, execute no diretório `hardware-profiles` o comando abaixo. Ele só exibe o plano.

```sh
python hardware.py plan ps1 --cpu 100 --ram 2 --cd-read 4 --cd-seek 2
```

Cada multiplicador aceita inteiros de 1 a 16. Omitir todos mantém o protocolo antigo. Especificar qualquer um define os demais em 1×. O perfil explícito de 1× tem identidade própria para permitir testes de controle.

| Opção da CLI | Campo em `hardware_profile.io` | Efeito no tempo emulado |
| --- | --- | --- |
| `--cd-read` | `cd_read` | Divide o intervalo dos setores de dados em ReadN e ReadS. |
| `--cd-seek` | `cd_seek` | Divide a espera calculada no início da leitura e na busca lógica SeekL. |
| `--card-read` | `card_read` | Reduz o período serial e a espera de ACK depois do comando de leitura do cartão. |
| `--card-write` | `card_write` | Aplica o mesmo ajuste à escrita do cartão. |

Com o leitor em modo duplo e 4×, o intervalo programado passa de 225.792 a 56.448 ciclos. O teto teórico para setores de 2.048 bytes passa de 300 para 1.200 KiB/s. A CPU, o DMA, as interrupções e os buffers do jogo podem limitar a taxa entregue. Confira também perdas de setores e integridade dos dados ao elevar a velocidade. Os modos CD-DA e de áudio XA (`MODE_STRSND`) preservam a cadência original. O CD é somente leitura. O cartão usa a configuração da geração isolada.

O pedido ao MCP para o exemplo usa `"io":{"cd_read":4,"cd_seek":2,"card_read":1,"card_write":1}` dentro de `hardware_profile`. A resposta precisa confirmar os quatro valores e a origem `mednafen.psx.R3000A.issue+MainRAM+IO`. A identidade do save e do replay inclui os fatores. O ensaio fica fora do ranking.

Depois de compilar o adaptador abaixo, use `python experiment.py ps1 "$MCP" "$CUE" "$OUTPUT" --cd-read 4 --cd-seek 2` com caminhos absolutos e uma saída nova. A CLI verifica cada configuração e encerra a geração congelada. Para executar um teste de streaming, use `experiment.session` com o perfil retornado por `hardware.plan` e execute o produtor dentro do contexto.

## Alcance do experimento

```json
{
  "system": "psx",
  "psx_backend": "mednafen",
  "start_frozen": true,
  "hardware_profile": {"cpu_percent": 125, "ram_mib": {"ram": 8}}
}
```

Acrescente o caminho do disco em `content_path`. O orquestrador usa a plataforma `ps1`. O executável MCP cria uma geração com ambiente separado e define `EMUCAP_PSX_PROFILE` só para o processo filho. Sem o pedido ele esvazia essa variável, preserva a CPU padrão e os quatro espelhos de 2 MiB. A reserva estática do candidato tem 8 MiB em ambos os modos. Um pedido explícito de 100% e 2 MiB tem identidade própria.

* **CPU** aceita inteiros de 100 a 200. O núcleo desconta ciclos de emissão de instruções do R3000A em `cpu.cpp` com um acumulador de fase inteiro. Em 125%, cada grupo de 125 emissões básicas que pagariam um ciclo consome 100 ciclos. A primeira emissão após reset consome um ciclo. Os atrasos de memória, preenchimento de cache, GTE, multiplicação e divisão, o DMA e os relógios dos periféricos conservam seus custos. A taxa indica esse multiplicador experimental. Não equivale a uma medição em MHz ou à aceleração do jogo inteiro.
* **RAM** aceita 2 ou 8 MiB. A janela física começa em zero. Com 8 MiB, `0x200000`, `0x400000` e `0x600000` deixam de repetir o primeiro banco. A máscara vale para leitura, escrita, DMA e depurador. As três regiões da CPU em `0`, `0x80000000` e `0xa0000000` apontam para o mesmo armazenamento. A janela `ram` do batch e da timeline contém cada byte uma vez. SPU, VRAM e PIO conservam seu tamanho. O modelo não reproduz uma placa de desenvolvimento específica e o jogo precisa saber usar a área extra.
* **Mídia** exige a inicialização por CD no núcleo. O carregador de executáveis diretos em `psx.cpp` mascara `TextStart` com 21 bits. Esses executáveis e PSF são recusados quando há perfil.
* **Admissão** exige a geração atual congelada, a revisão do pacote, o hash dos patches e o SHA-256 do executável descrito em `<binário>.emucap-build.json`. O bridge compara a identidade compilada com a recebida, lê o percentual e a máscara ativos, verifica cada página de 64 KiB nos três mapas rápidos e o tamanho do espaço do depurador. O MCP confere `hardware_profile_launch_id`, `system=psx`, `adapter=mednafen`, os valores solicitados, `verified=true` e `source=mednafen.psx.R3000A.issue+MainRAM`. O campo verificado atesta configuração e mapeamento. O desempenho requer medição separada.
* **Estados** gravam a fase e o perfil na seção `EMUCAP_PSX_PROFILE` antes da RAM. A camada comum vincula saves, checkpoints e material de replay ao perfil. Use exclusivamente o MCP gerenciado. Binários legados desconhecem a seção nova.

## Aplicação isolada

Use uma árvore nova da revisão indicada, com LF, e defina `H` como caminho absoluto de `hardware-profiles`. A camada MCP depende dos três patches do diretório irmão `dolphin`. Basta aplicá-los uma vez. Construir o Dolphin é dispensável para PS1.

```bash
set -eu
for p in "$H"/dolphin/0*.patch "$H"/ps1/01-mednafen.patch "$H"/ps1/02-mcp.patch; do
  git apply --check --whitespace=nowarn "$p"
  git apply --whitespace=nowarn "$p"
done
cargo check --frozen --all-targets
cargo test --frozen --lib -- hardware_profile producer_managed_receipts_bind_exact_generation_boundary_and_bytes
cargo build --frozen --release --bin emucap-mcp
bash adapters/mednafen/build.sh
core=adapters/mednafen/work/mednafen
g++ -std=c++17 -Wall -Wextra -Werror -fsanitize=undefined \
  -I"$core/src/psx" -I"$core/src/drivers" "$H/ps1/test_profile.cpp" -o "$core/test-profile"
"$core/test-profile"
```

O script do Mednafen usa seu próprio diretório de trabalho e pode buscar dependências faltantes. Aponte `MEDNAFEN_BIN` para o caminho absoluto do novo `$core/src/mednafen` e mantenha o arquivo adjacente de identidade. Com home vazia, o launcher precisa de `EMUCAP_MEDNAFEN_FIRMWARE` apontando para um diretório absoluto previamente autorizado.

## Identidade e verificação local

O teste `test_profile.cpp` verifica os 65.536 conjuntos de multiplicadores e os 202 perfis de CPU e RAM. O teste `test_card.sh` recebe a árvore configurada e uma pasta de trabalho exclusiva. O patch 0040 já contém as mudanças do cartão. O histórico de compilação após a tabela descreve a versão anterior à inclusão de I/O.

| Entrada | SHA-256 |
|---|---|
| Mednafen 1.32.1 tar.xz | `de7eb94ab66212ae7758376524368a8ab208234b33796625ca630547dbc83832` |
| Adaptador antes do patch 0040 | `daee4c1dd441cc66dbf9e3c5cc2e339c98dfa263e270b7e5d473fb068d46e40e` |
| Adaptador após 0040 | `87cebce5021f153f2e2e215a1eef2be55a2222336e0d7e7254f068910beabe37` |

Em cópia isolada, os dois patches passaram em `git apply --check`. O WSL aplicou as 40 correções ao tarball verificado, executou as injeções do build, recalculou o hash e compilou `psx.cpp`, `cpu.cpp`, `dma.cpp` e `debug.cpp` em GNU C++11 e `drivers/emucap.cpp` em GNU C++17 com o `config.h` da compilação Linux. Os cinco objetos passaram na ligação parcial com `ld -r`. O teste sintético em C++ com UBSan passou nas 202 combinações, incluindo fronteiras de batch, entradas inválidas, fase e máscaras. O MCP passou em `cargo check --frozen --all-targets` no Windows.

Os cinco testes Rust selecionados passaram. Eles cobrem domínio do perfil, admissão por geração, rejeição de material de replay entre perfis PS1 com CPU ou RAM distinta, vínculo dos recibos e recusa de saves e checkpoints externos antes de alterar uma máquina sintética.

## Regressão nativa de 2 MiB

Execute `bash "$H/ps1/test_map.sh" "$core"` no Linux com os headers de desenvolvimento disponíveis e `include/config.h` gerado para o núcleo com debugger. Se necessário indique os diretórios de headers adicionais via `CPATH`. O script compila objetos de teste em um diretório temporário e executa o teste com ambiente vazio. Usa o código de `psx.cpp`, `cpu.cpp`, `gte.cpp` e Trio. Para isolar o acesso à RAM, exclui a inscrição estática do módulo apenas na cópia de teste de `psx.o` e descarta as funções não referenciadas na ligação. O teste monta os mapas com `SetFastMap` e usa `PeekMem` e `PokeMem` reais. Não inicializa CD, BIOS, driver, interface ou jogo.

O teste passou no WSL. Verificou os acessos de 8, 16 e 32 bits, os quatro espelhos nas três regiões do barramento, os bancos separados no perfil de 8 MiB, a volta a 2 MiB e a recusa do atestado após desviar uma página. Sem perfil e com 100% e 2 MiB explícitos, cada uma de 100 mil emissões consecutivas cobrou um ciclo. A revisão dos fontes confirmou que, com 2 MiB, a máscara de DMA alinhado segue em `0x1ffffc`, o OTC e o depurador usam `0x1fffff` e a seção MAIN salva 2 MiB. O carregador direto mantém seus limites. A leitura de um estado convencional pode registrar a ausência da nova seção opcional. Esse teste não executa instruções de jogo, transferências de DMA ou ciclos reais de save e load.

## Limite da compilação completa

No WSL local, o `configure` com as opções do adaptador parou com `*** libflac >= 1.3.0 not found!`. Também faltava `pkg-config`. Uma segunda cópia com `--without-libflac` completou a configuração e reconheceu os headers e a versão 2.30.0 do SDL2 pelo `sdl2-config`.

O WSL não tem a biblioteca dinâmica SDL2. Usando as opções do Makefile gerado, a tentativa de ligar um programa mínimo com `SDL_Init(SDL_INIT_VIDEO)`, como em `src/drivers/main.cpp`, com a `libSDL2.a` disponível e as bibliotecas X11, Wayland e DRM locais deixou 159 diagnósticos de referências pendentes a ALSA, PulseAudio, libsamplerate, libdecor e Xss. O programa de teste de ligação não foi executado. A seleção de vídeo dummy acontece depois da ligação e não resolve esse requisito. O modo de biblioteca do Mednafen omite o driver necessário ao EmuCap. Não houve instalação ou obtenção de software nesta tentativa.

Ainda faltam a ligação final do emulador, o boot real em geração isolada e a medição de compatibilidade, restauração e desempenho com disco autorizado. Nenhum emulador completo foi iniciado. Os ensaios não usaram BIOS, imagem ou dump.
