# PS1 Code no Demo Disc

Este diagnóstico compara o par Windows de [iteration/measurements.json](../iteration/measurements.json). O ganho muda de 3 para 5 em `HarnessSceneComponent.cs`. Os dois bytes modificados do disco correspondem ao cálculo e à legenda em `PresentCode`. Os endereços vêm do ELF da variante. A [prova parcial de R5](../RESULTS.md) usa outros binários e seis amostras por sessão.

## Preparação offline

Use Python 3.11 e uma pasta exclusiva obtida de `storage.request_folder`. Defina `HELWORKS_SWEET_TEMP`, `TEMP`, `TMP` e `TMPDIR` com o caminho absoluto da reserva. A partir da raiz de `helengine-ps1`, execute o comando abaixo.

```powershell
py -3.11 -I -B tools/harness/ps1-code/rerun/code_rerun.py
```

O argumento opcional `--builds` aponta para a pasta que contém `code-iteration/game`, `code-loop/game` e `code-loop/evidence/{A,B}`. O comando compara as duas árvores, verifica os sete artefatos de cada versão e converte os setores de 2048 para 2352 bytes. Ele confere o conteúdo, a correção de erros e o SHA-256 de cada conjunto CUE/BIN. Grava `preflight.json` e `result.json` em uma subpasta nova. O resultado padrão tem `emulatorRun=false`.

## Reexecução com autorização para emular e capturar quadros

A opção `--run` recebe o caminho absoluto do executável EmuCap MCP. Use junto com `--movie` e o caminho de um JSON que contenha uma lista de botões por quadro, de F1 até X. Por exemplo, `[[],["cross"],[]]` dura três quadros. Para o ensaio da cena Code é preciso chegar ao HUD com Tick positivo. A execução requer Pillow, o backend aprovado em [psx_execution.py](../execution/psx_execution.py), firmware e caminhos visíveis no mesmo host. A sessão recusa perfis de hardware modificados.

1. O controlador inicia A1, A2, B1 e B2 em gerações congeladas distintas com o mesmo filme. Cada sessão verifica a cópia privada do disco e o vínculo do processo.
2. O coletor usa a Timeline para registrar memória e registradores desde F0 e pixels desde F1. Cada par precisa se repetir integralmente. O relatório separa o primeiro desvio de memória, registradores, estado combinado e imagem.
3. No quadro X, o coletor relê as cinco regiões e os 117 registradores e verifica os hashes. O comparador exige que o componente ativo, a função carregada, o Tick, o contador de quadros do jogo e os textos do HUD na RAM concordem com os resultados esperados. O hash RGB mede os pixels separadamente.
4. O relatório lista os registradores divergentes, o total de bytes alterados e até 64 intervalos por região. O fim de cada intervalo é exclusivo. O campo `truncated` indica se há mais intervalos.

Guarde os arquivos de sessão em local privado. Os journals contêm respostas completas do MCP, inclusive leituras de memória. O resultado conserva `qualification=false`. A preparação foi verificada nos discos reais. A orquestração das quatro execuções foi testada com respostas simuladas. A ordem e a terminação dos textos do HUD ainda precisam de confirmação em execução.

## Ensaios separados

[checkpoint.py](checkpoint.py) exige a mesma sessão e a mesma mídia para restaurar um estado. O contador de quadros do host continua avançando. A reexecução A/B sempre parte de F0.

[mednafen/patch_mednafen.py](mednafen/patch_mednafen.py) gera uma proposta de alteração do núcleo para a troca de código de R5 durante uma pausa. Essa proposta exige fontes e bytes específicos de R5. Ainda falta a integração com o MCP. O diagnóstico Windows acima não aplica o patch.

O comando abaixo roda os testes do controlador sem abrir emulador.

```powershell
py -3.11 -B -m unittest discover -s tools/harness/ps1-code/rerun
```
