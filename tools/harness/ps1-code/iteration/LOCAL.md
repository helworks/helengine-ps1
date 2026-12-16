# PS1 · edição e reexecução local

Use o monitor a partir de `C:\dev\helworks\helengine-ps1`. Peça uma reserva ao Sweet Storage com `storage.request_folder` e confira o caminho e a validade com `storage.get_lease`. Atribua esse caminho absoluto a `HELWORKS_SWEET_TEMP`. O [perfil](CURRENT.md) requer a captura local `retail-dec15`, a imagem Docker fixada, o conversor publicado e o .NET 9.

```powershell
$i = 'tools/harness/ps1-code/iteration'
$b = 'C:\dev\helworks\builds\helengine-ps1'
$env:TEMP = $env:TMP = $env:TMPDIR = $env:HELWORKS_SWEET_TEMP
& "$i/watch.ps1"
```

O atalho abre `$b/gameplay-edit` para leitura com `--quick --disc-only --raw`. Use `-Sources` para indicar outra pasta com os dois fontes e `-Limit` para encerrar após um número de edições válidas. A forma longa equivalente é `py -3.11 -B "$i/gameplay_session.py" --profile retail-dec15 --watch "$b/gameplay-edit" --quick --disc-only --raw`.

Aguarde a entrega da etapa 0 e salve `HarnessSceneComponent.cs` ou `HarnessState.cs`. A sessão lê os dois arquivos a cada edição estável. A pasta informada na primeira linha contém `latest.json`, com o CUE original em `cue` e o CUE MODE2/2352 em `rawCue`. NumPy é opcional e acelera a conversão de muitos setores. Ctrl+C encerra a sessão.

## Repetir até F900

Neste PC o comando é `& "$i/watch.ps1" -Rerun`. O atalho usa o OpenBIOS já conferido em `$b/ps1-gpu-8000/firmware/scph5501.bin`. A opção `-Frames` permite escolher outro destino.

O atalho com reexecução ativa `--ram-preview`. O Mednafen pré-carrega o CD de uma faixa de até 16 MiB e usa um diretório pessoal em RAM de até 64 MiB, montado sob a reserva no namespace privado do WSL. A montagem termina com o processo. O jogo continua com 2 MiB de RAM emulada. Para ambientes sem suporte a `unshare`, use `-Rerun -DiskPreview`.

### Comparação com uma captura MCP em andamento

Em [quatro sessões alternadas](ram-preview-results.json), a abertura do emulador caiu de 266 para 119 ms na mediana das edições inéditas. Cada modo teve 12 recompilações e 4 retornos à fonte original. Os cinco produtos e os resultados em F900 coincidiram para cada par de fontes, com 29 comparações repetidas. A carga variou durante a gravação e afetou também a compilação.

| Do salvamento a F900 | Mediana | Máximo |
| --- | ---: | ---: |
| Nova edição, armazenamento em disco | 3.657 ms | 5.180 ms |
| Nova edição, pré-carga e diretório em RAM | 3.194 ms | 3.631 ms |
| Desfazer, armazenamento em disco | 2.459 ms | 3.085 ms |
| Desfazer, pré-carga e diretório em RAM | 2.305 ms | 2.448 ms |

Para reproduzir, alterne o último comando de verificação com reexecução abaixo, acrescentando `--ram-preview` nas sessões 1 e 3. Passe as quatro pastas à comparação de `watch_report.py`.

Com autorização para executar o emulador, acrescente `--rerun-firmware "$openbios"`. A variável deve apontar para o OpenBIOS 12c22eed verificado. O WSL precisa de Python 3 e das dependências do [Mednafen denso](../dense-native/README.md). O executável verificado fica em `$b/ps1-gpu-8000/dense/mednafen` e as bibliotecas em `$b/ps1-gpu-8000/runtime`. Nenhum firmware acompanha o repositório.

A cada entrega, inclusive ao desfazer, o monitor inicia uma partida fria sem áudio ou janela. Ele avança de F0 até F900 com entrada neutra, lê os hashes internos e escreve `rerun.json` ao lado de `iteration.json`. A linha `delivered` indica que o disco está pronto. A linha seguinte informa o resultado da execução. Use `--frames` para escolher outro quadro de 1 a 5000. Um quadro anterior à criação do texto do jogo pode ter resultado nulo. A execução é serial. Salvamentos durante uma execução são consolidados na próxima leitura estável.

## Medições de 16/12/2026

Os [dados](local-results.json) correspondem a edições reais em cópias isoladas neste PC. O perfil preservado usa a engine `aab847c9` e o PS1 `7b475ff0` com alterações locais na captura. O checkout da engine no ensaio estava em `6ace9911`. O teste cobre a cena direta de 2 MiB. A qualificação de Code com o menu é separada.

| Ensaio após a abertura | Amostras | Mediana | Máximo |
| --- | ---: | ---: | ---: |
| Edição inédita até os dois discos, modo normal | 9 | 1.348 ms | 1.758 ms |
| Mesmas edições, modo rápido | 9 | 849 ms | 1.105 ms |
| Retorno à fonte inicial, modo rápido | 3 | 74 ms | 85 ms |
| Edição inédita até o resultado em F900 | 6 | 3.114 ms | 3.215 ms |
| Retorno à fonte inicial até F900 | 2 | 2.363 ms | 2.380 ms |

As duas sessões de entrega levaram 6,69 e 7,09 s até a primeira imagem de disco. As duas com execução levaram 15,21 e 8,83 s até o primeiro F900. O quadro acima usa a última sessão com execução. Na anterior, três edições inéditas levaram de 3,29 a 4,69 s até o resultado. A carga da máquina variou entre medições. Com dois builds nativos concorrentes, houve uma abertura de 80 s e um ciclo de 7,07 s. Para editar com menor latência, mantenha um monitor aberto e separe as compilações completas.

## Verificação

```powershell
py -3.11 -B "$i/check_watch.py" --profile retail-dec15 --raw --cycles 3
py -3.11 -B "$i/check_watch.py" --profile retail-dec15 --raw --cycles 3 --quick
py -3.11 -B "$i/check_watch.py" --profile retail-dec15 --quick --raw --recovery --cycles 5
py -3.11 -B "$i/check_watch.py" --profile retail-dec15 --rerun-firmware "$openbios" --quick --cycles 2
py -3.11 -B "$i/watch_report.py" "$normal" "$rapida" "$reexecucao"
```

Guarde os caminhos de sessão dos comandos de compilação normal, rápida e com emulação nas variáveis usadas no último. A comparação usa os hashes das duas fontes e dos cinco produtos jogáveis, incluindo os recibos. Havendo reexecução repetida, confere RAM, memória combinada, registradores, imagem e texto observado. Os testes verificam a conversão rápida contra o verificador independente de setores.

O teste `--recovery` provoca o erro CS1029 com `#error interrupted_save`, exige a preservação do disco anterior e salva as correções por substituição de arquivo. Nos ciclos seguintes à primeira compilação, a sessão compara os bytes de cada unidade gerada e informa o resultado ao Make com `--what-if` ou `--assume-old`. Isso evita recompilações causadas por datas de arquivo inconsistentes. O Make mantém as regras e dependências da plataforma.

Sob carga, [três sessões de 20 salvamentos](stress-results.json) produziram os mesmos cinco arquivos para cada par de fontes. As 15 edições inéditas na sessão de recuperação levaram 1.261 ms na mediana e 1.784 ms no pior caso. A sessão rápida seguinte registrou 1.459 e 2.253 ms. A sessão normal registrou 2.201 e 2.914 ms. Essas medições incluem a entrega dos dois formatos de disco durante as verificações do MCP. A comparação de ganho 3, 5, 7 e 11 também preservou os dois formatos e recompilou os dois objetos que dependem do cabeçalho a cada ganho inédito.

O modo rápido usa os quatro arquivos gerados e o relatório do [conversor residente](hot_codegen/README.md). O linker omite informações de depuração e seções descartadas no mapa. O ELF e o mapa internos mudam. A comparação com a referência usa os cinco produtos jogáveis. Para gerar os sete produtos de depuração, remova `--quick` e `--disc-only`.

O cache de 32 MiB guarda bytes verificados somente durante a sessão. O campo `reusedFromStep` identifica a etapa de origem. O perfil, os insumos nativos e as opções ficam fixos durante a sessão. Mudanças estruturais, de dependências ou de cena exigem uma compilação completa. O retorno a uma versão anterior preserva a posição dos compiladores. A próxima edição inédita pode recompilar as duas unidades para sincronizá-las.
