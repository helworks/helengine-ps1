# Tracer de GPU do PS1

O inspetor mostra os comandos de desenho na ordem em que o Mednafen chamou o rasterizador. Cada linha abre as palavras GP0 enviadas pela CPU ou pelo DMA e o estado da GPU no instante do despacho. A ficha mostra página de textura, recorte, deslocamento, máscara, mistura, dithering e parâmetros de vídeo. O estado completo fica disponível na mesma linha.

## Abrir o ensaio do núcleo

O pacote Linux em `builds/helengine-ps1/ps1-gpu-8000` inclui `inspector.html`, `sub.jsonl`, `exec.jsonl` e `SHA256SUMS`. O HTML funciona offline. Selecione F3 e abra o desenho de pixel para ver as palavras recebidas em F2 e a execução no quadro seguinte.

O ensaio de [test_execution.cpp](execution/test_execution.cpp) usa os componentes reais de GPU, polígonos, linhas e sprites com comandos controlados. Os dispositivos externos são simulados. Os identificadores de mídia e de sessão do exemplo são sintéticos.

| Verificação | Resultado |
| --- | --- |
| Entrada | 64 palavras em três quadros, 61 do DMA e três da CPU |
| Saída | Sete despachos, incluindo a segunda parte de um quadrilátero e a continuação de uma polilinha |
| Fila | Um despacho no quadro seguinte e um desenho sem despacho antes do reset da fila |
| Integridade | Zero palavras perdidas, zero despachos sem vínculo e arquivos idênticos com encerramento normal e saída imediata após o último quadro |

O teste confere o preenchimento de VRAM e o pixel atrasado. O fluxo de despachos sozinho não demonstra quais pixels chegaram à tela. O reset explica um descarte no ensaio controlado. Em uma captura arbitrária o relatório classifica essa lacuna como possível descarte. Os relatórios mantêm `qualification=false`.

## Demo Disc no servidor Linux

Em 16/12/2026, o ensaio usou a cena A do piloto de Code, com controle neutro e vídeo e áudio virtuais. A identidade de mídia foi `a65a234a75890d079ad16b4255d1fea96bf11b7dc4dc2061ee317e8f5ddbcb76`. Cada linha começou em uma geração nova. O último quadro com despacho permite detectar uma GPU silenciosa mesmo quando o emulador conclui o avanço solicitado.

| CPU | GPU | RAM | CD leitura / busca | Quadros | Palavras | Despachos | Último desenho |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| 100% | 100% | 2 MiB | 1× / 1× | 900 | 48.389 | 9.097 | 899 |
| 100% | 8000% | 2 MiB | 1× / 1× | 900 | 48.390 | 9.097 | 899 |
| 100% | 100% | 256 MiB | 1× / 1× | 900 | 48.389 | 9.097 | 899 |
| 100% | 8000% | 256 MiB | 1× / 1× | 900 | 48.390 | 9.097 | 899 |
| 200% | 8000% | 256 MiB | 1× / 1× | 900 | 77.766 | 15.578 | 900 |
| 8000% desde o boot | 8000% | 256 MiB | 1× / 1× | 1.800 | 7.244 | 2.155 | 329 |
| 8000% a partir de F801 | 8000% | 256 MiB | 1× / 1× | 900 | 78.570 | 15.755 | 900 |
| 8000% a partir de F801 | 8000% | 256 MiB | 1× / 1× | 1.200 | 333.087 | 71.881 | 1.200 |
| 8000% a partir de F801 | 8000% | 256 MiB | 4× / 2× | 900 | 172.958 | 36.601 | 900 |

As quatro primeiras linhas produziram a mesma VRAM em F900. A alteração da GPU mudou a sequência de comandos GP1 a partir de F330. Nas execuções com troca de CPU e CD padrão, as primeiras 9.285 palavras e os primeiros 2.322 despachos coincidiram byte a byte até F800 com a referência de 256 MiB e GPU a 8000%. As duas execuções com troca coincidiram até F900, excluídos cabeçalho e rodapé de cada arquivo. A execução de 1.200 quadros teve 6.722 palavras da CPU, 326.365 do DMA, zero rejeições, zero perdas e zero despachos sem vínculo. O SHA-256 dos despachos foi `8322ff412f906afdb962de460b7a69cc055c6af0abfc8754139c078ec500212c`.

No build `warm`, com leitura a 8× ou 16× e busca a 1×, o último desenho ocorreu em F80. As duas execuções de 900 quadros falharam no critério de atividade após a troca. A combinação de CPU a 8000% desde o boot e leitura e busca a 16× excedeu o tempo do avanço.

### Leitura acelerada com pausa do CD

A variante `warmcd` dá prioridade ao comando de pausa do leitor já em curso. Em F80, o controlador original a 8× manteve 2.048 bytes pendentes, confirmação de comando e destino no setor 16. A 7×, o buffer estava vazio e o destino chegou ao setor 20 em F83. Para evitar a entrega de mais um setor durante o processamento da pausa, [cd_pause.py](cd_pause.py) reagenda a leitura para o próximo evento do comando. A condição exclui velocidade normal, áudio CD-DA, modo XA e busca.

Prepare uma árvore independente com `prepare_build.py "$CORE" warmcd --mcp-source "$MCP_SOURCE"`. Recompile também `cdc.cpp` e instale o par e o manifesto em `$BUNDLE/warmcd`. Para repetir o teste em uma saída nova, use o ambiente da seção de captura abaixo.

```bash
python3 -B capture.py "$BUNDLE" "$CUE" "$OUT" --frames 1200 --cpu 8000 --cpu-after 800 --gpu 8000 --ram 256 --cd-read 16 --cd-seek 16 --cd-pause-guard
python3 -B inspector.py "$OUT/words.jsonl" "$OUT/dispatch.jsonl" "$OUT/inspector.html" --frame 1200
```

O relatório registra `cdPauseGuard=true` e a identidade do build. O parâmetro é opcional e requer `--cpu-after` e leitura acelerada. O par `warm` permanece disponível para comparação.

Todos os multiplicadores inteiros de leitura de 2× a 16× com busca a 1× tiveram despachos em F900. A 7×, comandos, despachos e VRAM final coincidiram com as duas execuções anteriores à correção. A tabela usa como marco o primeiro quadro com pelo menos 90 comandos de desenho submetidos. Cada um desses quadros teve 179 despachos. O recorte e a posição do buffer de vídeo podem diferir entre perfis.

| Leitura / busca | Primeiro quadro com ≥ 90 comandos | Despachos até F900 |
| --- | ---: | ---: |
| 1× / 1× (referência `warm`) | 828 | 15.755 |
| 4× / 1× | 701 | 31.037 |
| 7× / 1× | 681 | 33.093 |
| 8× / 1× | 678 | 33.467 |
| 16× / 1× | 667 | 34.589 |
| 16× / 16× | 564 | 45.163 |

A 16× / 16×, as duas execuções coincidiram byte a byte até F900 nas 211.627 palavras e nos 45.163 despachos, excluídos cabeçalhos e rodapés. Até F1200 foram 466.952 palavras, 101.470 despachos e zero perdas, rejeições ou despachos sem vínculo. O SHA-256 da trilha de despachos foi `29b69f511e5ba4cc1024a6eef4e6141e09e4258d8b7181dbc70952e31afed78b`. Os multiplicadores programados não medem a taxa de dados entregue. Contar despachos também não mede FPS.

### Antecipar o clock da CPU na cena A

Com GPU a 8000%, 256 MiB e os quatro fatores de I/O em 16×, a ativação da CPU a 8000% em F326 deixou o último desenho em F325. A ativação em F327, F328, F329, F330 e F331 chegou a F900. Esses limites dependem da mídia e do perfil. Para repetir a configuração do ensaio longo, deixe a CPU em 100% até o fim de F330.

```bash
python3 -B capture.py "$BUNDLE" "$CUE" "$OUT" --frames 1200 \
  --cpu 8000 --cpu-after 330 --gpu 8000 --ram 256 --cd-pause-guard \
  --cd-read 16 --cd-seek 16 --card-read 16 --card-write 16 --max-idle-frames 0
```

Com a troca em F331, houve 566.340 palavras e 123.392 despachos até F1200, sem perdas ou rejeições. O SHA-256 da trilha de despachos foi `dbb4b6cb4181e7d417401f4ece4de8c6b3f0da556cc915a8cebb92d0a9f9f016`. A repetição dos primeiros 900 quadros coincidiu nas 310.097 palavras e nos 66.881 despachos. Trocar em F327 também produziu os mesmos eventos até F900 e a mesma VRAM em F900. A cena não mede a velocidade do cartão.

A opção local `--max-idle-frames 0` exige desenho no último quadro. O controlador usado no servidor já registrava `last_draw_frame` e `trailing_frames`, conferidos após os ensaios. A nova opção aplica essa verificação antes de emitir o relatório. Ajuste o limite para cenas que não desenham a cada quadro. Com a troca em F81, por exemplo, a GPU ainda desenhou até F325 e depois ficou 575 quadros sem atividade. Verificar apenas a existência de um despacho após a troca deixaria esse caso passar.

## Inspeção sem emulador

Execute os comandos a partir de `tools/harness/ps1-gpu-trace` com Python 3.11. Defina `BUNDLE` com o caminho absoluto do pacote. Os comandos de escrita exigem um arquivo novo.

```bash
python3 -B execution/validate.py "$BUNDLE/sub.jsonl" "$BUNDLE/exec.jsonl"
python3 -B inspector.py "$BUNDLE/sub.jsonl" "$BUNDLE/exec.jsonl" "$OUTPUT" --diagnostic --frame 3
python3 -B report.py "$BUNDLE/sub.jsonl" --frame 2
```

[decoder.py](decoder.py) reconstitui pacotes GP0 e comandos GP1. O contador `seq` começa em zero, o quadro zero precede o primeiro `GPU_StartFrame` e os ciclos da CPU são locais ao quadro. O DMA usa timestamp nulo. Um pacote pode atravessar quadros. O decodificador mantém os hashes dos dados de upload para VRAM. Use `--partial` apenas para diagnóstico de arquivos interrompidos.

[report.py](report.py) reconstrói o estado por ordem de submissão e permite comparar dois arquivos de palavras com `--compare`. A comparação exige a mesma mídia, cobertura de quadros e ausência de perdas ou rejeições. Os ciclos da CPU ficam fora da comparação dos comandos. Uma comparação idêntica ainda pode apresentar tempos de desenho distintos.

[execution/validate.py](execution/validate.py) cruza as sequências, palavras, partes, quadros e estado efetivo do despacho com o registro de entradas. Um reset ou uma restauração invalida vínculos antigos. O validador rejeita trilhas truncadas, índices duplicados, vínculos ausentes e estados inconsistentes. Guarde os hashes separadamente se precisar verificar a origem dos arquivos posteriormente.

## Captura Linux com mídia autorizada

A captura requer o par de executáveis `window`, a biblioteca SDL2 e as dependências em `runtime`, glibc 2.39, um diretório de firmware configurado por `EMUCAP_MEDNAFEN_FIRMWARE` e uma saída nova em sistema de arquivos com permissões privadas. O CUE de uma faixa MODE2/2352 e o BIN precisam seguir o layout do Demo Disc. A opção `--submissions-only` omite o arquivo de despachos. O limite padrão é um milhão de palavras por sessão.

O comando abaixo inicia uma geração isolada após autorização. Ela começa congelada, usa controle neutro, avança até o quadro solicitado e confere a VRAM em 16 lotes no mesmo ponto de parada. A gravação encerra em `GPU_ResetTS` no fim do quadro, antes de o MCP sinalizar o processo.

```bash
export LD_LIBRARY_PATH="$BUNDLE/runtime${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
python3 -B capture.py "$BUNDLE" "$CUE" "$OUT" --frames 900 --cpu 100 --gpu 200 --ram 2
python3 -B inspector.py "$OUT/words.jsonl" "$OUT/dispatch.jsonl" "$OUT/inspector.html" --frame 900
```

Para acelerar a CPU após a inicialização, use o par `warm` e uma saída nova. O comando abaixo mantém a CPU em 100% de F1 até F800. O primeiro quadro acelerado é F801. A GPU e a RAM usam os valores pedidos desde o início. Escolha o limite conforme a cena.

```bash
python3 -B capture.py "$BUNDLE" "$CUE" "$OUT" --frames 1200 --cpu 8000 --cpu-after 800 --gpu 8000 --ram 256
python3 -B inspector.py "$OUT/words.jsonl" "$OUT/dispatch.jsonl" "$OUT/inspector.html" --frame 1200
```

O sufixo `:after=800` identifica a troca nas duas trilhas e `cpuSchedule` registra os dois intervalos no relatório. O núcleo exige emissões antes e depois da troca. A captura com despachos exige pelo menos um desenho após a mudança. Verifique `last_draw_frame` e `trailing_frames` para identificar o fim da atividade. A opção se aplica apenas ao tracer em execução contínua a partir do boot. Não use a variante com restauração de estados ou Timeline.

O perfil ativo, a mídia, o identificador de execução e os hashes das trilhas devem concordar. O arquivo `report.json` é escrito após as verificações. Trate arquivos brutos como privados, pois eles podem conter dados de textura. A montagem Windows do WSL expôs permissões 0777 durante dois testes Rust de sessão, que falharam. As proteções de sessão foram mantidas.

## Compilação e testes

Prepare cópias independentes dos fontes com os [patches de hardware](../hardware-profiles/ps1/README.md). Após a geração de `emucap_build.h` e antes da compilação final, execute `python3 -B prepare_build.py "$CORE" window --mcp-source "$MCP_SOURCE"`. Recompile a GPU e o driver do Mednafen, atualize o manifesto adjacente com o identificador calculado e o SHA-256 do executável, e recompile o MCP na cópia correspondente. O modo `trace` inclui a submissão, `dispatch` acrescenta os despachos e `window` acrescenta o fechamento explícito por quadro. Cada par tem um identificador próprio.

Para a variante com troca de CPU, substitua `window` por `warm` na preparação de uma árvore independente. Recompile também `cpu.cpp` e force a recompilação de `drivers/emucap.cpp` ao alterar `emucap_build.h`. Confira a presença do identificador calculado em ambos os executáveis antes de gerar o manifesto.

```bash
export PS1_GPU_NATIVE_TEST="$BUNDLE"
python3 -B -m unittest discover -s .
python3 -B -m unittest discover -s execution
```
