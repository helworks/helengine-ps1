# Iteração do PS1 Code · 15 de dezembro de 2026

A [medição completa no Windows](WINDOWS.md) parte da edição de HarnessSceneComponent.cs e termina no pacote verificado. As medições isoladas abaixo servem para localizar o custo de cada etapa.

Para iterar em C# na cena já preparada, use o [monitor de edições do PS1](GAMEPLAY.md). O roteiro descreve os dois arquivos aceitos, a verificação dos discos, os pré-requisitos e as medições de salvamento até entrega.

## Medição com a toolchain MIPS

O ensaio usou a [R5](../BUILD.md), o Makefile e os scripts já instalados no servidor. Cada pasta j1 e j2 em `iteration-ml6MBHf4` recebeu uma cópia independente do cache A com 373 objetos e uma pasta de trabalho própria. A sincronização por conteúdo preservou os tempos dos arquivos iguais. O plano de cada destino veio da respectiva compilação completa. O teste usou o slot 0 reservado com flock, Docker sem rede, dois núcleos e 6 GiB por execução. As chamadas foram sequenciais. O limite de tarefas do Make veio de `MAKEFLAGS`.

| Alteração | Workers | Sincronização medida | Docker e etapa nativa | Objetos distintos regravados |
| --- | ---: | ---: | ---: | ---: |
| A → B | 1 | 66 ms | 10,813 s | 5 |
| A → B | 2 | 67 ms | 7,438 s | 5 |
| B → B | 2 | 69 ms | 6,336 s | 3 |
| B → A | 1 | 76 ms | 11,064 s | 5 |
| B → A | 2 | 68 ms | 7,207 s | 5 |

Houve uma execução por condição. Nas primeiras duas linhas os arquivos B já tinham sido sincronizados durante o preparo. A coluna registra a segunda passagem do rsync e a cópia do plano. A volta para A incluiu a transferência das mudanças. A etapa nativa foi cerca de 31% e 35% mais curta com dois workers em cada sentido, respectivamente. O relógio inclui o contêiner, os links, as verificações de memória e o empacotamento. A preparação do projeto, o conversor, o plano de candidatos, o wrapper PowerShell e o lançamento do emulador ficaram fora. Os 578,178 e 579,188 segundos anteriores são de builds completos de diagnóstico e têm escopo diferente.

As cinco comparações com `cmp` coincidiram byte por byte em BIN, PS-X EXE e ELF. O BIN de A tem SHA-256 `44acd4f95a7d8481315da0a0e998bf87157e1e5c545b9d3b4e7298ee94c0245e` e o de B, `cb281d05af805adc5787ca6a3f78c1edd1e161aab35ea113f4f8e2dcbba99c6a`. A diferença de ganho recompilou HarnessSceneComponent e GeneratedRuntimeHarnessSceneComponentDeserializer. Mesmo sem edição, a versão do servidor regravou os metadados, Ps1AuthoredScene e Ps1SceneBootstrap. Os contadores não somam compilações repetidas do mesmo objeto nas três etapas de link.

## Wrapper completo no Windows

O primeiro conjunto gerado, em `builds/helengine-ps1/ps1`, antecede a declaração virtual de TryUpdateSkinnedVertices em RuntimeModel. A compilação falhou no override atual de Ps1RuntimeModel. Mantive a verificação e usei a geração compatível de `skeletal/optimized-native`. Esse projeto tem 256 fontes residentes previstas no plano, sem módulos de overlay. É uma carga diferente da cena Code no servidor.

Com quatro workers e a versão do SDK fixada no projeto, o wrapper executou a partir do C++ gerado, conteúdo e plano pré-existentes. A pasta de teste foi `builds/helengine-ps1/iteration-real-r2/native`. O disco de 923.648 bytes manteve SHA-256 `8e9f165a5eaf8497a240193d5354a138796489bf0be8cf9c2521c4032db29a6e` nas quatro chamadas.

| Chamada | Tempo | Resultado |
| --- | ---: | --- |
| 1 | 173,677 s | Compilação com cache vazio, validação de memória e disco |
| 2 | 143,764 s | Reconstrução depois de alterações nos scripts do wrapper e dos candidatos |
| 3 | 6,099 s | Sete produtos verificados, zero dos 374 objetos regravados |
| 4 | 5,758 s | Sete produtos verificados, zero dos 374 objetos regravados |

O primeiro teste esperava reuso na segunda chamada e falhou nessa asserção. Os hashes dos dois scripts mudaram entre o inventário inicial e o segundo. A reconstrução foi apropriada. As chamadas 3 e 4 usaram os scripts estáveis e conferiram o tempo de gravação de cada objeto, a indicação de reuso do manifesto e o hash completo do disco. As medições incluem o wrapper, a preparação e o inventário. Não incluem edição do projeto, conversor, análise de candidatos nem boot do jogo.

## Varredura local

O wrapper anterior percorria 31.240 arquivos em out antes de ignorá-los. Na mesma árvore local, os algoritmos antigo e novo produziram os mesmos 1.719 pares de caminho e SHA-256 do material preparado, e os mesmos 3.540 pares do repositório. A conferência separada levou 2.279 e 9.072 ms com o algoritmo anterior, 212 e 1.127 ms com o novo. Os tempos foram obtidos em sequência e podem incluir efeito de cache do sistema de arquivos. A otimização evita enumerar saídas, usa um único objeto SHA-256 e produz registros sem concatenar um vetor a cada arquivo.

## Uso do código local

* Para iterar, manter o mesmo projeto, cache gerenciado, pasta de saída e `HELENGINE_PS1_BUILD_RUN_ROOT`. Definir `PS1_BUILD_JOBS=2` para reproduzir o orçamento de duas tarefas. O executor repassa o limite aos dois contêineres. O [agendador](parallel/README.md) limita a concorrência por fase. A [chave do núcleo](managed/README.md) preserva o catálogo e a identidade das ferramentas.
* Para duas variantes concorrentes, usar diretórios pai diferentes para o build nativo, caches separados e árvores de geração e publicação próprias. Os candidatos e o cache nativo são irmãos de RunRoot. As travas exclusivas do executor permanecem até a cópia final. O wrapper reserva o RunRoot e o cache antes de preparar os objetos. Uma disputa pela mesma pasta falha sem limpar os produtos da outra execução.
* Um plano que mudou só a raiz de geração mantém a identidade dos objetos. O índice SHA-256 controla os tempos dos arquivos na cópia de compilação. Uma troca de nomes ou de configuração exige reconstrução. Um arquivo gerado obsoleto na cópia de trabalho interrompe o build e requer um RunRoot limpo. O indicador de sucesso é gravado por último.
* Em cena idêntica, o wrapper confere entradas, toolchain e os sete produtos. Se todos os hashes batem, a saída dispensa o Docker da etapa final e o manifesto registra `reused_verified_artifacts`. A etapa anterior de análise de candidatos ainda pode rodar. Um disco adulterado exige novo empacotamento.

## Verificação local

No checkout PS1 `7b475ff032e673caef6f09031ff37c85a6f9f234` e engine `aab847c909a642846a3fb4fad79e6a90cd824276`, ambos com edições locais, passaram 138 testes do builder, 18 do cache gerenciado, 5 do cache de candidatos e 6 de paralelismo. A suíte de planos passou dez verificações. O teste PowerShell de identidade alterou cada um dos sete produtos individualmente. O teste do wrapper simulou Git e Docker em oito chamadas, com cinco compilações e três reutilizações.

```powershell
# Em helengine-ps1
./scripts/test-native-iteration.ps1
./scripts/test-native-wrapper-cache.ps1
py -3.11 -B scripts/test-candidate-cache.py
py -3.11 -B scripts/test-scene-module-parallel.py
```

Na amostra Windows com duas unidades C++20 e dois workers, o cache dos candidatos levou 1,723 s a frio, 0,334 s repetindo sem compilar e 0,741 s após uma edição que recompilou uma unidade. O compilador foi o GCC do host. Também executei o teste `scripts/test-mips-iteration.py` no contêiner MIPS fixado por toolchain.lock.json, sem rede e com duas CPUs. A amostra juntou dois arquivos de teste e as unidades geradas AmbientLightComponent e AliasedContentStreamSource do Demo Disc. A primeira compilação levou 2,726 s, a repetição 0,771 s, a edição de GAIN 0,828 s e a volta ao original 0,848 s. Com o limite de workers removido da identidade do subprocesso GCC, o último ensaio repetiu a sequência em 2,509 s, 0,788 s, 0,956 s e 0,981 s. Os quatro objetos eram ELF MIPS32 little-endian. Só a fórmula recompilou com a edição e todos os hashes originais voltaram em A. Os tempos cobrem a chamada Python de candidatos dentro do contêiner. O tempo até o primeiro quadro do jogo continua fora da medição. Os [resultados no emulador](../RESULTS.md) se referem à R5.

Para repetir a amostra MIPS no Windows, executar em helengine-ps1 com a imagem local e a geração existente do Demo Disc. O contêiner grava os objetos somente em memória temporária.

```powershell
$repo=(Get-Location).Path
$generated=(Resolve-Path ..\builds\helengine-ps1\ps1\generated-core).Path
$image=(Get-Content toolchain.lock.json -Raw|ConvertFrom-Json).image.reference
docker run --rm --pull=never --network=none --cpus=2 --memory=3g --memory-swap=3g --pids-limit=128 --read-only --tmpfs '/tmp:rw,size=512m' `
    --mount "type=bind,source=$repo/scripts,target=/workspace/helengine-ps1/scripts,readonly" `
    --mount "type=bind,source=$repo/src,target=/workspace/helengine-ps1/src,readonly" `
    --mount "type=bind,source=$repo/third_party,target=/workspace/helengine-ps1/third_party,readonly" `
    --mount "type=bind,source=$generated,target=/generated,readonly" `
    --workdir  /tmp --env PS1_BUILD_JOBS=2 `
    $image python3 -B /workspace/helengine-ps1/scripts/test-mips-iteration.py /generated
```
