# Demo Disc PS1 com menu e Code

## Prova pública de 16/12/2026

A [execução ps1-code-20261216-r1](ps1-code-20261216-r1.json) passou nas 47 verificações da política e na validação completa do site. A [wiki](https://helworks.github.io/wiki.html#ps1/codeRerun) inclui a [gravação muda](https://helworks.github.io/data/proof/codeRerun/ps1/clip-h264.mp4) e o [recibo público](https://helworks.github.io/data/proof/codeRerun/ps1/receipt.json). O campo `privateAudit.qualification` permanece falso por desenho. O comparador isolado não decide a aprovação. A validação do pacote exige também os vídeos, o diário de eventos e a política externa.

Foram conferidas 92.795 chamadas internas e 13.294 eventos. As duas passagens por cada versão coincidiram em todos os quadros observados. Na comparação entre versões, a imagem divergiu em F3230. O HUD exibido em F3300 tem duas atualizações de atraso em relação ao texto preparado na RAM. A revisão visual dos dois vídeos confirmou os números da imagem.

| Disco | Ganho | Atualizações exibidas | Resultado exibido | Tick em RAM | Resultado em RAM |
| --- | ---: | ---: | ---: | ---: | ---: |
| A | 3 | 43 | 130 | 45 | 136 |
| B | 5 | 39 | 196 | 41 | 206 |

Os ganhos são constantes compiladas. O número de atualizações do jogo também mudou entre os discos. Para os tempos de edição e execução da cena direta em F900, consulte as [medições locais](../iteration/LOCAL.md).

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

Os ensaios sem vídeo de 16/12/2026 passaram por [controle direto](mcp-menu-01.json) e [servidor stdio](stdio-menu-01.json). As 79.559 chamadas internas do segundo ensaio incluem as observações adicionais do servidor. Em cada caso os estados de A1 e A2 coincidiram de F0 a F3300, assim como B1 e B2. A primeira diferença em RAM apareceu em F636. Uma [sonda independente](first-ram-636.json) leu F635 e F636 e encontrou 31 bytes diferentes nos 32 bytes do hash do módulo. Os registradores divergiram em F2962, a VRAM em F3228 e os pixels em F3230. Em F3300 a comparação contou 5.332 bytes diferentes nas cinco regiões observadas. A execução volta ao início controlado e usa o outro disco. Ela não transfere um save entre builds nem troca código em execução.

## Gravação do Demo Disc e auditoria

Com autorização para gravar os quadros internos, use os mesmos caminhos WSL do teste, uma pasta nova e a opção `--video`. A política [ps1-code-menu/1](policy-v1.json) é fixada antes da execução. Em cada partida, o coletor confere os bytes e o PC em uma função do ELF e verifica o avanço de `CompletedFrames` na inicialização, no menu e na cena. No destino, compara o objeto da cena com as strings do HUD em RAM. Os pixels apresentados podem mostrar uma atualização anterior. As quatro recusas precisam preservar o estado congelado.

```bash
out="$b/ps1-gpu-8000/dense/$run_id"
bash "$u/run-mcp.sh" --check-server --video --out "$out" --journal "$out.jsonl" --pair "$pair" --manifest-sha "$pin"
```

Use um identificador novo em `run_id`. O registro de eventos acompanha o relógio dos quadros do jogo. A1, A2, B1 e B2 começam em 0, 55, 110 e 165 segundos. Cada avanço de F0 até F3300 gera 3.300 imagens internas, uma após cada comando de avanço. O quadro F0 ainda não tem pixels. A duração de 220 s a 60 fps exclui o tempo de espera do computador entre os comandos.

No Windows, com Python 3.11, Pillow, FFmpeg, ffprobe, Node e a reserva `HELWORKS_SWEET_TEMP` verificada, use o mesmo identificador em `$runId`. A pasta de exportação deve estar livre. A auditoria e o codificador usam os mesmos arquivos de entrada e podem rodar em paralelo após o encerramento do servidor.

```powershell
$u = 'tools/harness/ps1-code/menu-route'
$b = 'C:/dev/helworks/builds/helengine-ps1'
$dir = "$b/ps1-gpu-8000/dense/$runId"
$env:TEMP = $env:TMP = $env:TMPDIR = $env:HELWORKS_SWEET_TEMP
$audit = py -3.11 -B "$u/audit_route.py" $dir --pair "$b/menu-route-20261216" --stdio "$dir.jsonl" --video
if ($LASTEXITCODE) {throw 'Falha na auditoria de quadros'}
[IO.File]::WriteAllLines("$dir/audit.json", [string[]]$audit, [Text.UTF8Encoding]::new($false))
py -3.11 -B "$u/encode_proof.py" $dir "$dir/video"
if ($LASTEXITCODE) {throw 'Falha na codificação'}
py -3.11 -B "$u/package_proof.py" --run-dir $dir --audit "$dir/audit.json" --journal "$dir.jsonl" --export "$env:HELWORKS_SWEET_TEMP/$runId-public"
if ($LASTEXITCODE) {throw 'Falha na validação do pacote'}
```

O empacotador repete a auditoria, vincula cada evento aos diários e chama o validador do site com a política externa. O master preserva os pixels RGB após redimensionar a imagem inteira para 320 × 240. Os dois arquivos públicos comprimidos conservam todos os quadros e não contêm áudio. Verifique visualmente os trechos de menu e resultado antes de publicar. Guarde `bundle`, o master, os diários, as imagens originais e o par de discos fora do site.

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
