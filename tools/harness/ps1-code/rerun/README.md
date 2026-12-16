# PS1 Code no Demo Disc

Este diagnóstico compara o par Windows de [iteration/measurements.json](../iteration/measurements.json). O ganho muda de 3 para 5 em `HarnessSceneComponent.cs`. Os dois bytes modificados do disco correspondem ao cálculo e à legenda em `PresentCode`. Os endereços vêm do ELF da variante. A [prova parcial de R5](../RESULTS.md) usa outros binários e seis amostras por sessão.

## Preparação offline

Use Python 3.11 e uma pasta exclusiva obtida de `storage.request_folder`. Defina `HELWORKS_SWEET_TEMP`, `TEMP`, `TMP` e `TMPDIR` com o caminho absoluto da reserva. A partir da raiz de `helengine-ps1`, execute o comando abaixo.

```powershell
py -3.11 -I -B tools/harness/ps1-code/rerun/code_rerun.py
```

O argumento opcional `--builds` aponta para a pasta que contém `code-iteration/game`, `code-loop/game` e `code-loop/evidence/{A,B}`. O comando compara as duas árvores, verifica os sete artefatos de cada versão e converte os setores de 2048 para 2352 bytes. Ele confere o conteúdo, a correção de erros e o SHA-256 de cada conjunto CUE/BIN. Grava `preflight.json` e `result.json` em uma subpasta nova. O resultado padrão tem `emulatorRun=false`.

## Ensaio sem interface

Em 16/12/2026, o controlador executou o par regenerado em quatro gerações independentes do Mednafen no Linux. Cada partida começou congelada antes da primeira instrução com 2 MiB de RAM, perfil original e controle neutro. O SHA-256 de `preflight.json` foi `55d9931cc6a77b2c4fd5c78836737d3feb3dc80df97e264064dbba801774ae11`.

| Medida | A1 e A2 | B1 e B2 |
| --- | ---: | ---: |
| CodeGain | 3 | 5 |
| Quadros completos do jogo em F900 | 230 | 230 |
| Tick em F900 | 37 | 37 |
| RESULT no texto em RAM | 112 | 186 |
| Resultado do código MIPS no Tick 38 | 115 | 191 |

Os dados de cada variante coincidiram entre as duas repetições. A e B tinham estado igual em F0. Em F900, 13 dos 117 registradores diferiram. Houve 369 bytes diferentes na RAM e 2.454 na VRAM. Scratchpad, BIOS e SPU coincidiram. O controlador encontrou duas cópias consecutivas do par de textos RESULT e REV/GAIN em cada partida. A verificação do próximo Tick acompanhou a execução de `PresentCode` da entrada até o retorno.

Em cada partida, o cliente recusou uma mídia ausente, um arquivo de formato incorreto, o alvo F901 fora do intervalo gravado e uma substituição sem mudança de código. As leituras completas antes e depois de cada uma das 16 recusas coincidiram. O cliente validou a outra variante como controle positivo. As recusas ocorreram antes do despacho ao MCP.

Use `$PAIR` para a pasta que contém `preflight.json`, `disc-A` e `disc-B` preparados acima. Informe os caminhos absolutos da pasta de resultados privada, do MCP da Timeline, do Mednafen e do firmware. O script verifica os hashes dos binários e dos discos. Use o SDL do sistema compatível com esse build. Na raiz do projeto, com autorização para executar o emulador, use uma saída nova.

```bash
set -eu
umask 077
unset DISPLAY WAYLAND_DISPLAY PULSE_SERVER
export SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy
export MEDNAFEN_BIN EMUCAP_MEDNAFEN_FIRMWARE EMUCAP_REPO_ROOT
mkdir "$OUT"
for label in A1 A2 B1 B2; do
  python3 -B tools/harness/ps1-code/rerun/headless.py "$PAIR" "$OUT" --run "$label" --binary "$MCP"
done
python3 -B tools/harness/ps1-code/rerun/audit_headless.py "$PAIR" "$OUT"
```

O auditor relê os comandos e respostas no caminho original, reconstrói os dois pontos de parada, repete as verificações de mídia e MIPS e calcula as diferenças por região. A auditoria das quatro partidas conferiu 1.503 chamadas por geração. Cada arquivo de sessão ocupa cerca de 165 MiB. Mantenha os arquivos brutos no servidor privado.

O resultado mantém `qualification=false`. Esse ensaio usa uma cena direta e compara F0 e F900. A prova pública ainda requer a operação de Code no servidor, a navegação pelo menu na mesma execução, a primeira divergência por quadro e a comparação de pixels com gravação. Os hashes da VRAM medem a memória de vídeo.

## Reexecução com autorização para emular e capturar quadros

A opção `--run` recebe o caminho absoluto do executável EmuCap MCP. Use junto com `--movie` e o caminho de um JSON que contenha uma lista de botões por quadro, de F1 até X. Por exemplo, `[[],["cross"],[]]` dura três quadros. Para o ensaio da cena Code é preciso chegar ao HUD com Tick positivo. A execução requer Pillow, o backend aprovado em [psx_execution.py](../execution/psx_execution.py), firmware e caminhos visíveis no mesmo host. A sessão recusa perfis de hardware modificados.

1. O controlador inicia A1, A2, B1 e B2 em gerações congeladas distintas com o mesmo filme. Cada sessão verifica a cópia privada do disco e o vínculo do processo.
2. O coletor usa a Timeline para registrar memória e registradores desde F0 e pixels desde F1. Cada par precisa se repetir integralmente. O relatório separa o primeiro desvio de memória, registradores, estado combinado e imagem.
3. No quadro X, o coletor relê as cinco regiões e os 117 registradores e verifica os hashes. O comparador exige que o componente ativo, a função carregada, o Tick, o contador de quadros do jogo e os textos do HUD na RAM concordem com os resultados esperados. O hash RGB mede os pixels separadamente.
4. O relatório lista os registradores divergentes, o total de bytes alterados e até 64 intervalos por região. O fim de cada intervalo é exclusivo. O campo `truncated` indica se há mais intervalos.

Guarde os arquivos de sessão em local privado. Os journals contêm respostas completas do MCP, inclusive leituras de memória. O resultado conserva `qualification=false`. O caminho com imagens por quadro foi testado com respostas simuladas. O ensaio sem interface confirmou a ordem e a terminação dos textos do HUD em memória nos discos reais.

## Ensaios separados

[checkpoint.py](checkpoint.py) exige a mesma sessão e a mesma mídia para restaurar um estado. O contador de quadros do host continua avançando. A reexecução A/B sempre parte de F0.

[mednafen/patch_mednafen.py](mednafen/patch_mednafen.py) gera uma proposta de alteração do núcleo para a troca de código de R5 durante uma pausa. Essa proposta exige fontes e bytes específicos de R5. Ainda falta a integração com o MCP. O diagnóstico Windows acima não aplica o patch.

O comando abaixo roda os testes do controlador sem abrir emulador.

```powershell
py -3.11 -B -m unittest discover -s tools/harness/ps1-code/rerun
```
