# PS1 Code no Windows · 15 de dezembro de 2026

A cena única `harness-code` vem do Demo Disc em `C:\dev\helprojs\demodisc`. O roteiro usa um projeto descartável local em `builds/helengine-ps1/code-loop/game` e um registro próprio do builder. O projeto original não é editado. A versão A tem ganho 3 e a B tem ganho 5. O script de execução confere o componente antes de editá-lo. Após o build, o auditor verifica os hashes do C#, do estado e da cena conhecidos pela [análise de símbolos](../symbols/README.md). O conversor local incluiu RoundedRectComponent.hpp sem modificação posterior do C++ gerado.

A [rodada seguinte com linkedição única](SINGLE-PASS.md) mede o ciclo de edição em uma sessão Linux em memória, com as duas variantes conhecidas e a engine previamente compilada.

## Execução

Defina `HELWORKS_SWEET_TEMP` para a pasta ativa que o MCP Sweet Storage concedeu para a tarefa, conforme [o roteiro de uso](GAMEPLAY.md). No Windows, usar o SDK .NET e pacotes NuGet locais, Docker com contêineres Linux, a imagem de toolchain.lock.json, Python 3.11 e o SDK do PS1 já preparado. Executar os comandos na pasta desta nota, cada qual em seu próprio processo de PowerShell. A preparação só se aplica a um projeto de teste novo. Se a pasta game já existe, conservar a mesma instalação, usar rótulos novos e iniciar pelo primeiro build.

```powershell
powershell -NoProfile -File .\prepare_iteration.ps1
powershell -NoProfile -File .\run_iteration.ps1 -Variant A -Label startA
powershell -NoProfile -File .\run_iteration.ps1 -Variant B -Label editedB -Previous startA
powershell -NoProfile -File .\run_iteration.ps1 -Variant A -Label backA -Previous editedB -Baseline startA
```

O script de execução protege o projeto com uma trava durante a edição e o build. Se o arquivo divergir de ambas as versões conhecidas, o script para e preserva a alteração. O parâmetro `-Slot code-iteration` seleciona a segunda pasta de controle já preparada. O parâmetro `-ObserveOnly` audita uma compilação já finalizada na pasta atual, sem editar ou compilar. Os arquivos `.ms` medem só o processo da CLI. A auditoria posterior fica fora desse tempo. Na volta a A, `-Previous editedB` mede as recompilações desde B e `-Baseline startA` exige que os sete produtos, o código observado, os campos e o início do heap coincidam com o primeiro A. O relatório registra a referência em `matchedBaseline`.

## Identidade

| Componente | Revisão de base ou SHA-256 |
| --- | --- |
| helengine | aab847c909a642846a3fb4fad79e6a90cd824276 |
| helengine-ps1 | 7b475ff032e673caef6f09031ff37c85a6f9f234 |
| csharpcodegen | 4ff71ad0488923aaca497a563f1462294b1dee8c |
| builder integrado DLL | ddf28ef49098793893cae3e30725f311f4460afeaade72eaffc1352d8927d709 |
| HarnessSceneComponent.cpp em A | d175bcfebcda8f9d1ce4e89356e2ed14659d12bd731d32fa1c5a3926c0c087f4 |

Os três checkouts continham alterações locais. A execução usou a CLI e o builder em Debug com o perfil de jogo Release e o conversor em Release. O primeiro ensaio de referência em `code-iteration` usou o mesmo executável de conversão. O segundo compilou a CLI e o builder em outra pasta e recebeu uma cópia do conversor publicado. O roteiro de preparação acima publica o conversor diretamente no destino.

## Análise de candidatos

Em Windows o executor envia os arquivos de entrada a um contêiner Linux usando uma sequência tar na entrada padrão. O contêiner usa um sistema de arquivos temporário em memória e mantém os mesmos caminhos que o GCC via antes. A única pasta persistente montada nessa fase é a saída de candidatos. O executor verifica os hashes dos arquivos originais novamente antes de aceitar o relatório. Um arquivo removido, incluído ou alterado invalida a execução. No Linux e nos planos com pastas de inclusão extras ou candidatos externos, o executor mantém a montagem direta.

| Caso | Workers | Duração |
| --- | ---: | ---: |
| Pastas compartilhadas, code-iteration | 4 | cerca de 933 s |
| Arquivo em memória, code-loop | 4 | cerca de 177 s |
| Controle isolado com as entradas originais, cache vazio | 3 | 180,266 s |
| Repetição do controle sem mudanças | 3 | 45,062 s |

As duas primeiras linhas medem o intervalo aproximado entre o registro de containers-written no build e a gravação de candidate-compile.stderr.log pelo executor. Incluem preparação, diagnóstico e inicialização do Docker. São observações individuais em pastas distintas, com sobreposição de carga. A comparação direta dos dois relatórios encontrou os mesmos 569 caminhos relativos, hashes dos fontes, símbolos definidos e indefinidos e 296 importações nativas.

O [controle](stage_inputs.py) usou os caminhos originais e uma pasta independente. Seu arquivo de entrada de 41.451.520 bytes levou 20,703 s para ser preparado com Python, uma vez, fora do intervalo cronometrado. Os 569 objetos de candidatos e os 21 do núcleo coincidiram byte a byte com os arquivos correspondentes da montagem direta. O relatório object-symbols.json teve SHA-256 `b8d945ed98c274196ebb1b7caebad6288bae35602ddb8e07565fb4aad8c08096`. O relatório native-symbols.json teve SHA-256 `4cbb34506f5e0009e84d1cdadc1d28ff38c0d5419a26e7cd3923312eeea4ed2d`. A repetição preservou o relatório e os tempos de escrita dos objetos.

## Resultados dos discos

A primeira execução da CLI em code-iteration levou 1.350,699 s. A execução em code-loop com o transporte em memória levou 661,145 s. As duas partiram de caches independentes e os sete arquivos gerados tiveram hashes idênticos. As medições incluem o build da cena na CLI e excluem a compilação prévia das ferramentas, a auditoria posterior e o emulador.

O primeiro A → B com o transporte novo levou 299,503 s. A assinatura da engine mudou entre as chamadas e o log registrou inputs-changed. A variável CODEX_TOOL_CALL_ID estava presente, mudava em cada invocação e era consumida na assinatura. A correção remove só essa variável adicional do ambiente do gerador PS1 e da entrada correspondente na assinatura. Os demais alvos mantêm o ambiente anterior.

Na pasta de controle, a atualização do editor e do builder exigiu uma nova base A. A CLI levou 359,060 s nessa transição. As 590 unidades da análise recompilaram sem nenhuma mudança nos bytes dos objetos. Os 373 objetos nativos permaneceram intocados e os sete produtos de A foram reutilizados. A nova DLL do editor tem SHA-256 `0160f0075dd15ad50e5fe3e00dce465816e2f76b12b8084321d052878e760f42` e a do builder, `026e5681d9b28077309a2131327277732d7392268974490c5d554f93750b3d9c`.

O segundo A → B, com a correção, levou **164,328 s** e registrou engine-cache-hit com a assinatura `7340267ede103148c9e73e51b0eca1ddcef96eef4a9349fb0af6a7ff444b0713`. O resultado de B bateu em todos os sete arquivos com a outra pasta. O tempo até workspace-ready foi cerca de 18 s. A verificação e restauração da engine ocuparam 45 s até generated-core-ready, o cook e o código do jogo cerca de 7 s e a análise de candidatos cerca de 35 s. A etapa nativa e o empacotamento consumiram os 60 s restantes. Os intervalos são aproximados e os testes individuais ocorreram com carga diferente.

A volta de B para A levou **121,763 s** e também registrou `engine-cache-hit`. Os sete hashes coincidiram com os da primeira compilação de A. A comparação das [seis execuções](measurements.json) confirmou que cada variante reproduziu exatamente seus produtos, símbolos e campos verificados. O SHA-256 do componente C# no projeto original continuou igual ao de A.

Nas duas direções, a assinatura do núcleo nativo foi preservada nas 21 unidades. Duas das 569 unidades candidatas e dois dos 373 objetos do build final recompilaram. Apenas um objeto por grupo teve conteúdo diferente. O segundo era o desserializador dependente do cabeçalho atualizado.

| Variante | CodeGain | SHA-256 do disco MODE2/2048 |
| --- | ---: | --- |
| A | 3 | `54020226d8d1dc44ea5912d8451b6feba05ea05e2478b1b2172ea6b3752c2ebd` |
| B | 5 | `e3bb2917e636bba00b64a202ff74d00cee4a3de6686abb4cdd7e92821d218c2e` |

Os dois discos têm 966.656 bytes. No deslocamento 329.500, o byte 0x40 passa a 0x80. Em 329.660 o valor 3 passa a 5. A nova entrada de PresentCode está em 0x8004b6e0 e a instrução de deslocamento fica em 0x8004b71c. O delay slot que soma a revisão está em 0x8004b874. O auditor confirmou esses endereços a partir dos executáveis atuais. Os endereços do [diagnóstico anterior no Mednafen](../RESULTS.md) pertencem a outro par de mídias.

A pasta local `builds/helengine-ps1/code-loop/evidence` preserva os produtos originais de A e B em subpastas. Esses discos não foram executados no emulador nem publicados.

## Verificação

Passaram 147 testes do builder, 20 de cache do editor e sete do comparador de iterações. A auditoria em modo `-ObserveOnly` da volta a A registrou `matchedBaseline` igual a `a1`. O [auditor](audit_iteration.py) valida o formato do disco, as instruções e os endereços extraídos dos executáveis desta compilação, a entrega de cada produto e os objetos declarados de análise. Nenhum resultado desta etapa concede pontos ao ranking.
