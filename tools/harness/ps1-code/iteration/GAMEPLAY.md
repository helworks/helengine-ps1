# PS1 Code · compilar ao salvar

No [perfil atual](CURRENT.md), o monitor usa os insumos da CLI compilada com o builder PS1. As medições abaixo correspondem à referência histórica anterior ao suporte a HVID.

Na sessão histórica com quatro salvamentos, o disco ficou disponível em **1,117 s na mediana**. Cada salvamento alterou um método de gameplay e recompilou um dos 373 objetos. A edição mais rápida levou 844 ms. Os resultados são de um projeto local já preparado em 15/12/2026 e incluem a detecção da mudança. Abaixo estão os [dados das cinco sessões](gameplay-results.json) e os limites do ensaio.

## Como usar

Solicite uma pasta ao MCP Sweet Storage com `storage.request_folder`, confira o caminho absoluto e a validade com `storage.get_lease` e defina `HELWORKS_SWEET_TEMP` com esse caminho na sessão do PowerShell. O monitor exige uma pasta ativa diretamente sob `C:\sweet-temp`. Guarde a data de expiração e renove a pasta antes do vencimento se a sessão continuar em uso.

Inicie a sessão a partir do repositório do PS1. O monitor lê somente os dois arquivos C# na pasta indicada. O projeto original do DemoDisc permanece separado.

```powershell
Set-Location C:\dev\helworks\helengine-ps1
$iter = 'C:\dev\helworks\helengine-ps1\tools\harness\ps1-code\iteration'
$edits = 'C:\dev\helworks\builds\helengine-ps1\gameplay-edit'
py -3.11 -B "$iter\gameplay_session.py" --profile retail-dec15 --watch "$edits" --disc-only
```

1. Aguarde a linha com `"step": 0`. A sessão compila a versão de referência e exige os sete hashes conhecidos de A.
2. Edite `HarnessSceneComponent.cs` ou `HarnessState.cs` em `$edits`. Por exemplo, altere `CodeGain = 3u` para `CodeGain = 7u` ou substitua `Tick++;` por `Tick += 2u;`. O monitor exige duas leituras iguais antes de usar a alteração. Se a pasta já diferir de A ao iniciar, a sessão também compila seu conteúdo depois da referência.
3. A primeira linha informa a pasta da sessão. Consulte `latest.json` nela para obter o caminho relativo do último `.cue` aprovado pela verificação local. Mantenha o `.bin` ao lado. Cada subpasta contém as duas fontes, o disco, os recibos e o relatório de iteração com tempos e hashes.
4. Termine com Ctrl+C ou use `--limit 4` para encerrar após quatro edições válidas. A execução de teste terminou. Nenhum monitor ficou aberto.

O modo `--disc-only` confere os sete produtos no contêiner e salva cinco no Windows. O ELF e o mapa ficam em memória. Remova a opção para preservar todos os produtos, cerca de 33 MB por edição. As saídas de cada sessão permanecem em diretórios separados.

Para conferir os ganhos conhecidos e inéditos ou repetir o ensaio automático em uma nova cópia temporária, execute um dos comandos abaixo.

```powershell
py -3.11 -B "$iter\gameplay_session.py" --profile retail-dec15 --gains 7 5 9 3 --disc-only
py -3.11 -B "$iter\check_watch.py" --profile retail-dec15
```

## O que pode mudar

A [sessão Python](gameplay_session.py) mantém o [projeto Roslyn](hot_codegen/README.md) aberto, converte o gameplay e passa as quatro unidades C++ ao [processo nativo](hot_native/README.md). Apenas arquivos diferentes são gravados. O Make usa as dependências reais do compilador. A sessão executa a verificação do limite de RAM, monta o disco e confere os hashes do executável, dos membros da imagem e dos produtos entregues. Uma saída só atualiza `latest.json` após a conferência.

A cena aceita alterações nos corpos de métodos e nos literais de constantes `uint`, desde que o layout, os recursos, as dependências e o contrato do runtime permaneçam válidos. Mudanças de assinatura, campos, atributos ou bibliotecas exigem um build completo. Se o conversor rejeitar uma edição, corrija o arquivo e salve novamente. Uma falha no build nativo encerra a sessão para evitar reutilizar objetos parciais.

Sem `--profile`, a sessão usa o snapshot anterior à integração do vídeo HVID, descrito no [ensaio de linkedição](SINGLE-PASS.md). Depende das entradas preservadas em `code-iteration` e `link-singleA`, do SDK .NET 9, dos pacotes NuGet locais, do Python 3.11 e da imagem Docker fixada e disponível localmente. Não mede a geração da engine, o preparo de assets ou a descoberta de um plano de cena novo. O contêiner roda sem rede e só recebe permissão de escrita na pasta temporária de entrega. A verificação é estática. Nenhum disco foi executado no emulador nem pontuado.

## Medições

A última sessão de monitoramento usou a pasta `gameplay-eyrajodm`. A preparação levou 3,734 s e a referência inicial levou mais 3,078 s. Ambas ficam fora da mediana das edições. O tempo nativo exclui a exportação ao Windows. A coluna final mede do início da gravação até a confirmação da saída.

| Edição | C# | Nativo | Salvar até entregar |
| --- | ---: | ---: | ---: |
| Somar 11 no resultado e atualizar o texto | 235 ms | 948 ms | 1.329 ms |
| Avançar o contador de dois em dois | 266 ms | 593 ms | 1.000 ms |
| Restaurar o cálculo e o texto | 125 ms | 976 ms | 1.234 ms |
| Restaurar o contador | 94 ms | 605 ms | 844 ms |

No último lote de ganhos, a mediana entre começar a edição e conferir os produtos foi 1,320 s. Esse lote não inclui o monitor. Os ganhos 7 e 9 geraram discos distintos e as referências 5 e 3 repetiram os sete hashes conhecidos. Cada troca de ganho recompilou o componente e o desserializador que inclui seu cabeçalho.

As cinco sessões concluídas geraram 25 resultados para sete pares de fontes. Repetições do mesmo par apresentaram os mesmos sete hashes. A carga do computador e as opções de entrega variaram entre sessões. Os tempos individuais são medições locais e não garantem latência constante.
