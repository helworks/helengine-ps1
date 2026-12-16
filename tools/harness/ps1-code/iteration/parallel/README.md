# PS1 · Paralelismo da compilação nativa

Em 15/12/2026, os dois comandos Python em `helengine-ps1/scripts` passam a aceitar `--jobs N`. A linha de comando prevalece sobre `PS1_BUILD_JOBS` no ambiente **do processo Python**. Na ausência de ambos, solicitam quatro tarefas. A quantidade efetiva é o menor valor entre a solicitação, as CPUs da afinidade e as cotas de CPU visíveis dos cgroups v1 ou v2, arredondadas para baixo com mínimo de uma tarefa. Uma cota de 2,5 CPUs admite duas tarefas. O limite é de processos de ferramenta simultâneos por etapa. Não estima memória nem divide automaticamente uma cota entre contêineres diferentes. O executor C# e o wrapper PowerShell propagam a variável aos dois contêineres.

* `compile-scene-module-candidates.py` mantém o nome de cada objeto e log por fonte e rejeita colisões antes de despachar o lote. A consulta canônica dos alvos nativos permanece em ordem. `scene_module_native_kernel.py` usa as linhas obtidas do Makefile e distribui as compilações e a leitura dos símbolos em dois lotes sucessivos. Os candidatos começam só depois de medir o kernel.
* `build-scene-modules.py` distribui as compilações de cada par módulo/fonte, inclusive registros. Só então lê as definições e importações com nm. Mantém a ordem das fontes e dos objetos no link. As três etapas do residente executam sequencialmente, cada uma com um único `make -jN`. O SDK recursivo herda o controle de concorrência do GNU Make. A medição, os links com dependências, o empacotamento e a publicação continuam em ordem.
* Cada subprocesso dos lotes Python tem seus próprios canais de saída. O coordenador anexa os registros ao log em ordem de entrada. O GNU Make agrupa a saída por alvo no Linux, onde a ordem de término dos alvos pode variar. O MinGW Make 4.4.1 falhou ao propagar o mutex da opção de sincronização na chamada recursiva, por isso essa opção fica desativada no Windows.
* Uma falha interrompe o envio de novas tarefas assim que detectada e aguarda as já iniciadas. A exceção escolhida corresponde à primeira falha na ordem do plano. Os lotes seguintes não começam. Os objetos e logs úteis à análise podem permanecer. A execução seguinte regenera os objetos de kernel e módulos. Cada candidato conserva o objeto quando compilador, pré-processamento, dependências, flags e hashes do objeto e log coincidem. O residente mantém o cache incremental do Makefile.

## Isolamento

Os comandos Python reservam o diretório de saída dos candidatos ou os diretórios `scene-modules` e `NATIVE_OBJECT_ROOT` até o final da execução. Outro processo cooperante que dispute os mesmos caminhos falha antes de modificar os produtos. A trava usa o diretório em Linux e um arquivo local no Windows. O wrapper PowerShell reserva o cache antes da limpeza e do cálculo de identidade. O executor C# mantém as reservas do diretório pai, da geração e da publicação até a cópia final. Para duas variantes simultâneas, reservar diretórios de trabalho e caches separados desde o início, incluindo o cache do SDK. Não executar limpeza concorrente de um cache em uso.

## Verificação local

Na pasta `helengine-ps1` em Windows, com Python 3.11, g++ 16.1, GNU nm 2.46 e GNU Make 4.4.1, foram aprovados os seis testes novos, quatro testes de mapeamento de caminhos e sete verificações de cada suíte de planos e slots. As duas últimas usaram uma pasta de teste isolada em `builds/helengine-ps1/parallel-tests/edecc64e776244358b106b4ceaa8e515` com cópia do plano para a verificação de slots.

```powershell
py -3.11 -B scripts/test-scene-module-parallel.py -v
py -3.11 -B tests/host/test_scene_module_paths.py
```

O teste novo gera fontes mínimas em diretório temporário sob `builds/helengine-ps1/parallel-tests`. Compara os hashes dos objetos, arquivos de dependência e logs, as listas de símbolos, os manifestos e a ordem dos objetos com uma e três tarefas. Exercita filas simultâneas, falha de compilação nas três famílias, erro no SDK recursivo, colisões, afinidade e cotas. A consulta dos comandos nativos é substituída por uma lista de teste e o SDK por um Makefile mínimo. O compilador hospedeiro e o GNU Make são reais.

Ainda falta comparar os artefatos MIPS do jogo em builds equivalentes com uma e várias tarefas. Para uma medição reproduzível, manter idênticos os caminhos vistos pelo compilador, configuração, SDK e fontes, usar caches frios independentes e separar as medições de recompilação incremental. O teste local não mede a aceleração do jogo nem inicia emulador.
