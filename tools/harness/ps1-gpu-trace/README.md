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

Com leitura a 8× ou 16× e busca a 1×, o último desenho ocorreu em F80. As duas execuções de 900 quadros falharam no critério de atividade após a troca. A combinação de CPU a 8000% desde o boot e leitura e busca a 16× excedeu o tempo do avanço. Os multiplicadores programados não medem a taxa de dados entregue. Contar despachos também não mede FPS.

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
