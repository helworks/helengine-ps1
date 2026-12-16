# PS1 · Relink e disco em memória

O [Runner](runner.py) opera somente na sessão privada em `/work` do replay residente sem overlays. Instanciar uma vez com `runner = Runner()` e chamar `profile = runner.build()` após cada edição. O chamador continua responsável por conferir a seleção dos objetos e os hashes do disco. Usar um processo de controle com uma única thread Python porque a chamada aos pontos de entrada altera temporariamente `sys.argv` e a saída padrão.

O driver original, o empacotador de assets, o gerador de metadados, a validação da RAM e a montagem do disco compartilham o interpretador da sessão. Isso evita cinco inicializações de Python por edição. O driver continua responsável por make, leitura de símbolos com nm, limites de memória, ABI, recibos e cópias finais. `make -r` desliga as regras implícitas internas do GNU Make. O SDK mantém as regras dos próprios makefiles, inclusive as dependências registradas em .dep. O runner não seleciona previamente os objetos afetados, não troca os arquivos por objetos da variante final e não reutiliza os produtos finais.

## Ensaio Windows com Docker Linux sem rede

O [ensaio](bench.py) usa a imagem fixada pelo projeto, o arquivo de sessão em leitura e dois tmpfs. O relógio nativo inclui o envio dos novos bytes ao arquivo no tmpfs e a criação das sete cópias finais. A conferência de SHA-256 posterior entra apenas em `verifiedMs`. Nenhum tempo inclui C#, inicialização do contêiner ou emulador. A primeira compilação A sem alteração fica fora das medianas. Depois as oito trocas alternam B e A, com duas medições de ida e duas de volta por modo.

| Sessão em 15/12/2026 | Controle | Intervenção | Medianas de build nativo |
| --- | --- | --- | --- |
| `--python-only` | Cinco processos Python | Runner com make padrão | 3.202,04 → 2.566,08 ms |
| `--profile` | Cinco processos Python | Runner com make -r | 1.882,59 → 1.508,78 ms |
| `--paired` | Runner com make padrão | Runner com make -r | 1.472,02 → 1.237,12 ms |

A carga do host variou muito, com um controle de 11,98 s na primeira sessão. Comparar apenas dentro de cada sessão. A terceira medição aplicou o argumento -r no adaptador do benchmark e depois o mesmo argumento passou para o Runner. A tabela não estima a duração da CLI geral.

| Edição no ensaio pareado | Make padrão em ms | Make -r em ms |
| --- | ---: | ---: |
| B, primeira de cada modo | 1.711,92 | 1.236,37 |
| A, primeira de cada modo | 1.515,43 | 1.277,02 |
| B, segunda de cada modo | 1.347,86 | 1.160,41 |
| A, segunda de cada modo | 1.428,60 | 1.237,87 |

Esses tempos incluem todo o trecho nativo. O perfil marca a chegada das linhas de saída de make com sincronização por alvo. A última compilação C++ terminou aproximadamente entre 760 e 923 ms após iniciar make -r. O link acrescentou de 259 a 310 ms. A menor medição nativa de uma edição nesse ensaio chegou a 1.160,41 ms. A meta de um segundo segue pendente.

Em cada sessão, os 373 objetos originais foram conferidos. Dois mudaram de tempo de escrita a cada troca. Os sete produtos em `out` e as sete cópias em `scene-modules/build-out` mantiveram os SHA-256 de [referência](../measurements.json) em todas as nove rodadas. As medições da RAM passaram com SHA-256 `3456ad19ff3a8d26901e8394005e42d4f8ec8d1b3413dae1ddc4a8d303087cc9` em A e `93b6828ce22dbaaca904953492ffc2e4d44c4eba0875ff5377cf9bcc5cfaa2dd` em B. Essa comparação muda o ganho no cabeçalho da cena. Edições adicionais de .cpp e .hpp são encaminhadas ao mesmo make, mas não foram parte das referências A/B.

## Como reproduzir

Na pasta do checkout `helengine-ps1`, com os insumos descritos em [SINGLE-PASS.md](../SINGLE-PASS.md) e Docker local, executar separadamente.

```powershell
$test = 'tools/harness/ps1-code/iteration/hot_native'
py -3.11 -B "$test/test_runner.py" -v
py -3.11 -B "$test/bench.py" --python-only
py -3.11 -B "$test/bench.py" --profile
py -3.11 -B "$test/bench.py" --paired
```

Os cinco testes Python verificam reentrada, ordem das etapas, bloqueio do empacotamento após erro de memória, rejeição de overlays e recusa de ELF inválido pelo verificador real. Os três ensaios com geração de disco usam somente a imagem local e excluem a rede.
