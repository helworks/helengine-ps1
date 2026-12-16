# Demo Disc PS1 com menu e Code

O preparador lê `C:\dev\helprojs\demodisc` e cria projetos privados em uma reserva do Sweet Storage. Usa duas cenas reais. O primeiro item de Rendering passa de Video Playback a Code Iteration nos dois projetos. Os campos gravados em `DemoDiscMainMenu.helen` controlam o menu em execução. O catálogo de autoria original continua intacto. Regenerar o menu pelo editor desfaz a adaptação.

A sequência gravada começa com o controle neutro. Cross fica pressionado de F2701 a F2718 em Rendering e de F2801 a F2818 em Code Iteration. Todos os demais quadros até F3300 são neutros. As outras linhas podem apontar para cenas ausentes desse subconjunto.

## Servidor local de Code

O servidor `helworks-ps1-code` oferece três ferramentas MCP por stdio. Ele controla o EmuCap Linux por MCP, com o [patch psx_dense](../dense-native/mcp/README.md). Cada partida usa Mednafen com áudio desligado, SDL dummy, sem exibição ou captura da tela. Os hashes de imagem vêm do RGB24 interno. A API é específica da harness PS1 e do par conferido na inicialização. O catálogo geral do EmuCap continua separado.

| Ferramenta | Chamada e resultado |
| --- | --- |
| `code_record` | Sem argumentos. Inicializa A em F0, grava os comandos e estados e congela no destino. Devolve `recording_id`, caminhos A e B em `discs`, quadro, identidade e observações. |
| `code_status` | Sem argumentos. Relê o quadro congelado, a geração e os hashes de registradores, memória e imagem. |
| `code_rerun` | Recebe `recording_id`, `build_b` com um dos caminhos CUE devolvidos e `target` entre 1 e o último quadro. Reinicia a partir de F0, compara a sequência e deixa o destino congelado. Retorna as primeiras diferenças, os registradores alterados e as faixas de memória diferentes. |

O controle com A deve reproduzir todo o prefixo. Se o destino for anterior ao fim da gravação, o servidor executa A primeiro para recuperar os bytes exatos naquele ponto. Apenas o último estado completo é mantido em memória. O servidor recusa identificador desconhecido, mídia ausente ou fora do par e destino inválido antes de encerrar o jogo atual. Fechar a entrada padrão encerra a sessão.

## Teste no WSL

Use uma reserva ativa confirmada pelo MCP Sweet Storage. No WSL, atribua a `HELWORKS_SWEET_TEMP` o caminho correspondente sob `/mnt/c/sweet-temp`. Na raiz de `helengine-ps1`, com autorização para rodar o emulador, use uma saída nova. O script cria um espaço de montagem privado por processo e monta uma pasta em RAM com modo 0700 sob a reserva. Requer WSL com suporte a namespaces de usuário e às bibliotecas SDL do build. A pasta local `ps1-gpu-8000` deve conter `dense/{emucap-mcp,mednafen,mednafen.emucap-build.json}`, `runtime` e `firmware/scph550{0,1,2}.bin` do OpenBIOS 12c22eed.

```bash
u=tools/harness/ps1-code/menu-route
b=/mnt/c/dev/helworks/builds/helengine-ps1
pair="$b/menu-route-20261216"
out="$b/ps1-gpu-8000/dense/stdio-menu-02"
pin=43fa169999ed9b9c171cd9283c6660eccd6af1671af6bfdb2429e120401b2961
bash "$u/run-mcp.sh" --check-server --out "$out" --journal "$out.jsonl" --pair "$pair" --manifest-sha "$pin"
python3 -B "$u/audit_route.py" "$out" --pair "$pair" --stdio "$out.jsonl"
```

Para conectar um cliente interativo, substitua `--check-server` por `--stdio`, use outra saída e retire `--journal`. O script de teste abre A1, verifica quatro recusas, repete A e executa B duas vezes. O modo sem essas opções roda diretamente o controlador e grava `summary.json`. Os diários privados incluem leituras de memória. Apenas os resumos da auditoria são adequados para compartilhamento.

O [controle histórico](stdio-history-01.json) usa o par da cena direta com `--historical` em lugar de `--manifest-sha`. O teste por stdio comparou 21.959 chamadas do MCP interno. O primeiro efeito na memória apareceu em F496 e o primeiro efeito nos pixels em F835. Em F900 o jogo produziu 112 e 186. Cada versão repetiu seu estado. A auditoria mantém `qualification=false` e não altera a pontuação pública.

## Preparação e verificação

Na raiz de helengine-ps1, use uma reserva exclusiva de `storage.request_folder` confirmada em `get_lease`. Defina `HELWORKS_SWEET_TEMP` com o caminho absoluto. Execute em PowerShell com a CLI local de PS1 CD, .NET 9 e a imagem Docker do lock já disponível.

```powershell
$u='tools/harness/ps1-code/menu-route'
$t=$env:HELWORKS_SWEET_TEMP
$env:TEMP=$env:TMP=$env:TMPDIR=$env:DOTNET_CLI_HOME=$t
$env:DOTNET_CLI_TELEMETRY_OPTOUT='1'
$env:DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE='1'
python -B "$u/test_prepare.py"
$root=python -I -B "$u/prepare.py"
if ($LASTEXITCODE) {throw 'Preparation failed'}
$cli='C:/dev/helworks/builds/helengine-ps1/ps1/cd/managed/bin/helengine.buildcli/debug'
$refs=Get-ChildItem 'C:/Program Files/dotnet/packs/Microsoft.NETCore.App.Ref/9.0.20/ref/net9.0/' -Filter '*.dll' | ForEach-Object {"/r:$($_.FullName)"}
dotnet 'C:/Program Files/dotnet/sdk/9.0.308/Roslyn/bincore/csc.dll' /nologo /nostdlib $refs /r:$cli/helengine.editor.dll /r:$cli/helengine.files.dll /r:$cli/helengine.core.dll /out:$t/route.dll "$u/CheckRoute.cs"
if ($LASTEXITCODE) {throw 'Compilation failed'}
dotnet exec --runtimeconfig $cli/helengine.buildcli.runtimeconfig.json --depsfile $cli/helengine.buildcli.deps.json $t/route.dll $root
if ($LASTEXITCODE) {throw 'Route mismatch'}
& "$u/build.ps1" -Root $root -Variant A -Attempt cd
& "$u/build.ps1" -Root $root -Variant B -Attempt cd
python -I -B "$u/verify.py" $root cd
```

A verificação compara os arquivos dos projetos, a constante gerada, os pacotes, os ELF, os bytes do disco e o cálculo MIPS. O destino durável `builds/helengine-ps1/menu-route-20261216` precisa estar livre. Cada variante guarda o pacote MODE2/2048 e a mídia MODE2/2352 em `disc`. O relatório `pair.json` conserva `qualification=false`. Os hashes e endereços da cena direta são de outros executáveis.
