# PS1 no Mednafen

Candidato experimental para o EmuCap Linux `36f5284b0d3001297bb8c6800f0dd346c42e249f`. A prova de frames em `../../ps1-frames/recapture/producer/record_frames.py` e a de timeline em `../../ps1-timeline/probe-tools/probe_timeline_ps1.py` usam Mednafen. Os binários das provas anteriores não implementam este perfil. O PSoXide continua fora deste ensaio.

## GPU e tempo de desenho

Use `python hardware.py plan ps1 --gpu 8000` em `hardware-profiles` para isolar a GPU. A opção `--gpu` aceita percentuais inteiros de 100 a 8000. Removê-la mantém o contrato anterior. Um pedido explícito de 100% mantém a temporização de referência com identidade própria.

O núcleo calcula o trabalho de desenho disponível em `GPU_Update` com aritmética de 64 bits. A cada ciclo, acumula `2 × gpu_percent / 100` créditos e conserva a fração em centésimos. Com fila pendente, o núcleo reparte os créditos em blocos de até 256. A fila física, os pontos de atualização de vídeo, o VBlank, o DMA e o relógio de pixels preservam a configuração anterior. Uma fila vazia ou um comando incompleto limita a vazão. O ganho observado no jogo depende também da CPU e da complexidade da cena.

O MCP envia `gpu_percent` e verifica o sufixo `+GPU` na origem do perfil, depois de `+IO` quando presente. O token nativo para o perfil máximo de CPU, RAM e GPU com leitura de CD em 16× é `8000:256:16:1:1:1:gpu=8000`. O save registra a taxa e a fase da GPU em `EMUCAP_PSX_GPU`. O [tracer de GPU](../../ps1-gpu-trace/README.md) separa submissões GP0/GP1 de despachos para o rasterizador.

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
  "hardware_profile": {"cpu_percent": 8000, "gpu_percent": 8000, "ram_mib": {"ram": 256}}
}
```

Acrescente o caminho do disco em `content_path`. O orquestrador usa a plataforma `ps1`. O executável MCP cria uma geração com ambiente separado e define `EMUCAP_PSX_PROFILE` só para o processo filho. Sem o pedido ele esvazia essa variável, preserva a CPU padrão e os quatro espelhos de 2 MiB. O núcleo reserva 256 MiB de espaço de endereços para a RAM e inicializa e salva somente o tamanho ativo. Um pedido explícito de 100% e 2 MiB tem identidade própria.

* **CPU** aceita percentuais inteiros de 100 a 8000. Em 8000% o acumulador de fase cobra um ciclo por grupo de 80 emissões básicas do R3000A. A primeira emissão após reset consome um ciclo. Esperas de memória, preenchimento de cache, GTE, multiplicação, divisão, DMA e relógios dos periféricos conservam seus custos. A velocidade do jogo depende desses outros custos.
* **RAM** aceita 2, 8 ou 256 MiB. Com 8 MiB os quatro bancos de 2 MiB são independentes. Com 256 MiB a janela física vai de `0x00000000` a `0x0fffffff`. A CPU enxerga os mesmos bytes também em `0x80000000–0x8fffffff` e `0xa0000000–0xafffffff`. O depurador expõe uma única janela `ram`. SPU, VRAM e PIO conservam seus tamanhos.
* **Streaming** usa a CPU para mover dados entre a [arena alta](guest/) e os buffers baixos do jogo. O DMA preserva os registros de 24 bits e a condição de parada do bit 23. O perfil preserva o mapa de ligação, a pilha e o heap originais do jogo.
* **Mídia** exige a inicialização por CD no núcleo. O carregador de executáveis diretos em `psx.cpp` mascara `TextStart` com 21 bits. Esses executáveis e PSF são recusados quando há perfil.
* **Admissão** exige a geração atual congelada, a revisão do pacote, o hash dos patches e o SHA-256 do executável descrito em `<binário>.emucap-build.json`. O bridge compara a identidade compilada com a recebida, lê o percentual e a máscara ativos, verifica cada página de 64 KiB nos três mapas rápidos e o tamanho do espaço do depurador. O MCP confere `hardware_profile_launch_id`, `system=psx`, `adapter=mednafen`, os valores solicitados, `verified=true` e `source=mednafen.psx.R3000A.issue+MainRAM`. O campo verificado atesta configuração e mapeamento. O desempenho requer medição separada.
* **Estados** gravam a fase e o perfil na seção `EMUCAP_PSX_PROFILE` antes da RAM. A camada comum vincula saves, checkpoints e material de replay ao perfil. Use exclusivamente o MCP gerenciado. Binários legados desconhecem a seção nova.

No perfil de 256 MiB o limite de validação do estado nativo sobe de 128 para 320 MiB. A leitura completa da RAM em lotes de 64 KiB requer 4.096 lotes e cada checkpoint pode ocupar centenas de MiB. Dimensione a pasta da sessão para os checkpoints, os arquivos de replay e as capturas. A prova de Timeline com 2 MiB continua vinculada ao perfil original.

## Aplicação isolada

Use uma árvore nova da revisão indicada, com LF, e defina `H` como caminho absoluto de `hardware-profiles`. A camada MCP depende dos três patches do diretório irmão `dolphin`. Basta aplicá-los uma vez. Construir o Dolphin é dispensável para PS1.

```bash
set -eu
for p in "$H"/dolphin/0*.patch "$H"/ps1/01-mednafen.patch "$H"/ps1/02-mcp.patch; do
  git -c core.autocrlf=false apply --check --whitespace=nowarn "$p"
  git -c core.autocrlf=false apply --whitespace=nowarn "$p"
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

O teste `test_profile.cpp` verifica os 65.536 conjuntos de multiplicadores e os 23.703 perfis de CPU e RAM. O teste `test_card.sh` recebe a árvore configurada e uma pasta de trabalho exclusiva. O patch 0040 inclui as mudanças do cartão.

| Entrada | SHA-256 |
|---|---|
| Mednafen 1.32.1 tar.xz | `de7eb94ab66212ae7758376524368a8ab208234b33796625ca630547dbc83832` |
| Adaptador antes do patch 0040 | `daee4c1dd441cc66dbf9e3c5cc2e339c98dfa263e270b7e5d473fb068d46e40e` |
| Adaptador após 0040 com GPU | `e15e49634da5f7934b93444f3b3e6b097250a3818ce13631548130912ba56cba` |

### Verificação do perfil de 256 MiB

Na árvore do Mednafen 1.32.1 extraída do arquivo conferido acima, os 40 patches foram aplicados no WSL. O hash calculado pelo script de compilação coincidiu com o valor do adaptador. A compilação e a ligação parcial com `ld -r` passaram para CPU, GTE, mapa do PS1, depurador, DMA, CD e driver EmuCap.

| Ensaio isolado | Resultado |
| --- | --- |
| `test_profile.cpp` com UBSan | As 23.703 combinações de CPU e RAM e os 65.536 perfis de I/O passaram. O leitor de estados aceitou o campo sintético de 256 MiB somente no perfil expandido e rejeitou um campo truncado. |
| `test_map.sh` | Os 128 bancos de 2 MiB conservaram valores distintos nos três mapeamentos. O teste detectou o desvio da última página em cada mapeamento. |
| `test_card.sh` | Passaram as 256 combinações de leitura e escrita, os quatro slots do multitap e o perfil máximo. |
| `test_stream_arena.c` | A cópia de ida e volta de um setor de 2.048 bytes passou nos testes nativos em C e C++. |
| `test_gpu.cpp` | Passaram as 7.901 taxas, o teste de fila interrompida, a retomada de fase e a saturação do contador. |
| `test_gpu_core.cpp` | GP0(02h) de 64 × 16 pixels em PAL e NTSC. O bit 26 de GPUSTAT passou a indicar ociosidade em 160, 128, 80 e 2 ciclos a 100%, 125%, 200% e 8000%. A cada ponto da série de 160 ciclos, o contador de vídeo e o agendamento coincidiram com a referência do mesmo padrão. |
| EmuCap | Os 11 testes Rust passaram em Windows. No WSL passaram 9 de 11. Dois testes de sessão rejeitaram permissões 0777 na montagem Windows. |

Com a árvore configurada e uma pasta de trabalho exclusiva em `TMPDIR`, execute os dois testes do núcleo com os comandos abaixo.

```bash
bash "$H/ps1/test_map.sh" "$core"
bash "$H/ps1/test_card.sh" "$core" "$TMPDIR"
```

O Mednafen e o MCP Linux x86-64 foram compilados e ligados em `builds/helengine-ps1/ps1-gpu-8000`. As bibliotecas de runtime ficam em `runtime`. A compilação do MCP requer glibc 2.39 e se identifica como `unknown-dirty` porque os fontes foram preparados sem o diretório Git.

No [ensaio do Demo Disc](../../ps1-gpu-trace/README.md#demo-disc-no-servidor-linux), a cena A do piloto de Code funcionou com 256 MiB e GPU a 8000%. A CPU a 8000% desde o boot deixou de produzir desenhos após F329. No tracer, use `--cpu 8000 --cpu-after 800` para iniciar a 100% e acelerar a partir de F801. A variante `warm` deixou de desenhar em F80 com leitura a 8× ou 16×. A [variante warmcd](../../ps1-gpu-trace/README.md#leitura-acelerada-com-pausa-do-cd) com `--cd-pause-guard` chegou a F1200 com leitura e busca a 16×. Ainda falta medir a taxa efetiva de transferência.

## Save e replay com 256 MiB

O [teste de restauração](restore_probe.py) usa o par `window` em uma geração nova com CPU a 100%, GPU a 8000% e controle neutro. Rode apenas na cópia de ensaio da cena A com o mesmo ambiente Linux do tracer. Ele escreve quatro bytes ao fim de cada banco adicional de 2 MiB. O jogo do teste usa a memória baixa. Mantenha os estados e registros na máquina do ensaio.

```bash
python3 -B ps1/restore_probe.py "$BUNDLE" "$CUE" "$OUT" --cd-read 7
```

O ensaio a 7× salvou 275.258.312 bytes em F900, avançou 24 quadros, trocou os 127 marcadores e restaurou o estado na mesma geração. Todos os marcadores voltaram e a amostra do primeiro banco coincidiu. O SHA-256 de toda a VRAM coincidiu com F900 ao restaurar e com F924 ao repetir os 24 quadros. O contador do host chegou a F948. O teste verifica amostras de RAM e toda a VRAM. Restauração em outro processo e troca de clock durante o replay ficam fora deste ensaio.

## Histórico da versão anterior aos controles de I/O

Em cópia isolada, os dois patches passaram em `git apply --check`. O WSL aplicou as 40 correções ao tarball verificado, executou as injeções do build, recalculou o hash e compilou `psx.cpp`, `cpu.cpp`, `dma.cpp` e `debug.cpp` em GNU C++11 e `drivers/emucap.cpp` em GNU C++17 com o `config.h` da compilação Linux. Os cinco objetos passaram na ligação parcial com `ld -r`. O teste sintético em C++ com UBSan passou nas 202 combinações, incluindo fronteiras de batch, entradas inválidas, fase e máscaras. O MCP passou em `cargo check --frozen --all-targets` no Windows.

Os cinco testes Rust selecionados passaram. Eles cobrem domínio do perfil, admissão por geração, rejeição de material de replay entre perfis PS1 com CPU ou RAM distinta, vínculo dos recibos e recusa de saves e checkpoints externos antes de alterar uma máquina sintética.

## Regressão nativa de 2 MiB

Execute `bash "$H/ps1/test_map.sh" "$core"` no Linux com os headers de desenvolvimento disponíveis e `include/config.h` gerado para o núcleo com debugger. Se necessário indique os diretórios de headers adicionais via `CPATH`. O script compila objetos de teste em um diretório temporário e executa o teste com ambiente vazio. Usa o código de `psx.cpp`, `cpu.cpp`, `gte.cpp` e Trio. Para isolar o acesso à RAM, exclui a inscrição estática do módulo apenas na cópia de teste de `psx.o` e descarta as funções não referenciadas na ligação. O teste monta os mapas com `SetFastMap` e usa `PeekMem` e `PokeMem` reais. Não inicializa CD, BIOS, driver, interface ou jogo.

O teste passou no WSL. Verificou os acessos de 8, 16 e 32 bits, os quatro espelhos nas três regiões do barramento, os bancos separados no perfil de 8 MiB, a volta a 2 MiB e a recusa do atestado após desviar uma página. Sem perfil e com 100% e 2 MiB explícitos, cada uma de 100 mil emissões consecutivas cobrou um ciclo. A revisão dos fontes confirmou que, com 2 MiB, a máscara de DMA alinhado segue em `0x1ffffc`, o OTC e o depurador usam `0x1fffff` e a seção MAIN salva 2 MiB. O carregador direto mantém seus limites. A leitura de um estado convencional pode registrar a ausência da nova seção opcional. Esse teste não executa instruções de jogo, transferências de DMA ou ciclos reais de save e load.

## Dependências da compilação Linux

No WSL local, o `configure` com as opções do adaptador parou com `*** libflac >= 1.3.0 not found!`. Também faltava `pkg-config`. Uma segunda cópia com `--without-libflac` completou a configuração e reconheceu os headers e a versão 2.30.0 do SDL2 pelo `sdl2-config`.

Para resolver as dependências da SDL2, os pacotes do Ubuntu foram conferidos pelo SHA-256 do catálogo do APT e extraídos isoladamente. As bibliotecas necessárias aos executáveis locais estão em `runtime` junto ao pacote do PS1. O comando `ldd` confirmou a resolução das bibliotecas sem depender da reserva temporária.

Os resultados dos componentes e seus limites estão na seção de verificação acima.
