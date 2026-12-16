# PS1 Code · perfil retail-dec15

Para editar e repetir a cena neste PC, use o [modo rápido local](LOCAL.md). Em 16/12, a mediana das nove alterações inéditas até o disco pronto foi de 849 ms. A medição inclui a criação da faixa MODE2/2352 para o Mednafen.

A CLI gerou dois discos da cena `harness-code` com o PS1 de 2 MiB, sem vídeo externo e sem overlays. A [sessão de gameplay](gameplay_session.py) reproduziu os **sete hashes** de cada variante. A conferência de B incluiu também os quatro arquivos C++ gerados a partir das fontes C#.

A mediana de oito salvamentos até a entrega foi **1,945 s**, incluindo a detecção da alteração. O tempo de inicialização de cada sessão e a primeira compilação A ficam fora dessa mediana. Os [registros](current-results.json) são medições locais de 15 de dezembro de 2026 no Windows com Docker Linux. A referência histórica tinha outro executável e outra contagem de objetos.

## Uso

Antes de iniciar, solicite uma pasta ao MCP Sweet Storage com `storage.request_folder`. Confira o titular, o caminho e o vencimento com `storage.get_lease`. Defina `HELWORKS_SWEET_TEMP` com o caminho absoluto devolvido para a tarefa. Use uma lease válida durante toda a execução. Os scripts interrompem o trabalho se a pasta não estiver configurada. Os detalhes de operação e os limites de edição estão no [guia do monitor](GAMEPLAY.md).

```powershell
Set-Location C:\dev\helworks\helengine-ps1
$iter = 'C:\dev\helworks\helengine-ps1\tools\harness\ps1-code\iteration'
$edits = 'C:\dev\helworks\builds\helengine-ps1\gameplay-edit'
py -3.11 -B "$iter\gameplay_session.py" --profile retail-dec15 --watch "$edits" --disc-only
```

O monitor entrega um diretório numerado a cada compilação válida. O arquivo `latest.json` aponta para o CUE mais recente. A opção `--disc-only` deixa o ELF e o mapa na memória do contêiner após conferir seus hashes. Ctrl+C encerra a sessão. Para reproduzir o ensaio com cópias temporárias, execute `py -3.11 -B "$iter\check_watch.py" --profile retail-dec15`.

## Resultados

| Salvamento | Rodada 1 | Rodada 2 |
| --- | ---: | ---: |
| Mudar o cálculo e o texto do resultado | 2,015 s | 2,078 s |
| Avançar o contador de dois em dois | 1,547 s | 1,688 s |
| Restaurar o cálculo e o texto | 2,000 s | 1,906 s |
| Restaurar o contador | 1,516 s | 1,984 s |

Cada salvamento recompilou um dos 374 objetos nativos. A primeira sessão começou em 4,578 s e levou mais 4,797 s para conferir A. Na segunda sessão, esses intervalos foram de 3,297 s e 4,578 s. Um lote independente alternou os ganhos 3, 5, 7 e 3. As trocas de constante recompilaram o componente e seu desserializador.

## Captura e controles

A primeira tentativa da CLI encerrou a análise ao detectar que o lançador Linux tinha sido editado. A segunda reutilizou o núcleo gerado, concluiu em 330,042 s e produziu a referência A. A captura conferiu os arquivos da cópia preservada contra o manifesto da CLI. O perfil contém as entradas, os 374 objetos, os arquivos de dependências, as referências gerenciadas, a imagem fixada e os hashes dos produtos de A.

O builder corrigido levou 235,025 s na CLI B. Entre os builds houve alterações externas em código de vídeo e no lançador. O cache da engine funcionou, mas o cache nativo foi reconstruído. A análise de candidatos agora inclui apenas os quatro scripts que o compilador e a sonda usam. A mudança posterior na chave de cache nativa mantém lançadores e testes no inventário e os exclui da assinatura de compilação. Essa segunda correção foi testada com 11 chamadas simuladas do wrapper. A execução cronometada da CLI B ocorreu antes dela.

A [captura](capture_profile.ps1) gera outro perfil com nome novo em uma lease própria do chamador. Ela requer a CLI e o DemoDisc A já preparados em `code-iteration`, os checkouts locais, o SDK .NET, as dependências NuGet e a imagem Docker do projeto. O [exportador](build_profile.py) verifica a identidade dos insumos antes de gravar o perfil. Ele rejeita layouts com overlays, CPU em modo de perfil, vídeos externos ou memória de 8 MiB. O comparador [compare_profile.py](compare_profile.py) confere um build de CLI contra um passo da sessão.

```powershell
powershell -NoProfile -File "$iter\capture_profile.ps1" -ProfileName retail-outro
```

Os resultados completos ficaram em `builds/helengine-ps1/gameplay-profiles/retail-dec15` para A e `builds/helengine-ps1/gameplay-proofs/retail-dec15/B` para B. A verificação cobre a estrutura dos discos, os binários, os símbolos e o limite de memória. A execução no emulador e a qualificação no ranking continuam pendentes.
