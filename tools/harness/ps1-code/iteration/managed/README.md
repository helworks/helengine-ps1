# PS1 Code · reutilização do núcleo gerado

Em 15/12/2026, as tentativas freestanding A e B indicaram engine-cache-miss e engine-cache-published nos respectivos build.log e include.log. Os dois logs de regeneração preservados registram 228,608 e 228,866 segundos entre miss e publicação. Esses tempos incluem a geração e a publicação, sem a consulta inicial. Os builds foram simultâneos, cada um com seu próprio workspace e sua cópia de managed.

| Rodada | Subpasta em cache/v2 | Impressão digital publicada |
|---|---|---|
| A | abcfebcc73e1c1b4be7daa4b8f610e43 | f21e94d72dc2006ebd6542a96db328cd89a39c394d73dad9723c6284e8005b4d |
| B | a9fec877f99d6e6a78b4788392121c7f | 76ba7c5014865a3dee9ef17e38996fa0ae40850f3de5ecb328344a5105e61ddf |

Os manifestos de saída têm os mesmos 1.244 caminhos. Os 1.242 hashes comuns incluem os fontes da engine. As diferenças são cpp-conversion-report.json e generated_windows_handoff.cmake. A comparação usou apenas metadados. Nenhum snapshot foi copiado entre raízes. Os registros antigos não preservam os valores anteriores das entradas nem mostram se a primeira cópia persistiu até a repetição. Eles não permitem atribuir a falha dentro de cada raiz a uma variável específica.

## Mudanças

A chave antiga incluía o ambiente inteiro do lançador. No PS1, SSH_CLIENT, SSH_CONNECTION, SSH_TTY, INVOCATION_ID, SYSTEMD_EXEC_PID, JOURNAL_STREAM, CODEX_TOOL_CALL_ID e o limite nativo PS1_BUILD_JOBS agora são removidas tanto do processo filho de geração e restore quanto da identidade desse ambiente. Assim o MSBuild não pode consumir um valor removido da chave. As outras variáveis continuam participando e as demais plataformas conservam o ambiente.

O cálculo preserva o caminho absoluto da saída, a escolha do executável, o conteúdo do catálogo de recursos e a opção efetiva de símbolos dos projetos externos. A pasta do jogo permanece fora do conjunto de entradas da engine, exceto quando há uma dependência declarada. A restauração continua sob bloqueio exclusivo e confere todos os arquivos contra o manifesto antes de substituir a árvore de saída. O snapshot é publicado antes da inclusão de gameplay. Os logs distinguem ausência do snapshot, manifesto inválido, mudança de entradas, alteração dos arquivos publicados e entradas sem suporte.

Para testar o jogo em Linux, recompilar o editor privado uma vez e manter exatamente a mesma raiz do projeto, managed, SDK, perfil, cache, caminhos de saída e ambiente semântico. Conservar o bloqueio da raiz durante toda a iteração. Após a primeira publicação, editar apenas CodeGain em HarnessSceneComponent.cs e executar novamente. Exigir engine-cache-hit, regeneração do Harness e confirmação do novo ganho no jogo. A comparação fria entre A e B em raízes separadas continua independente. Um hit do núcleo não substitui a prova de que o jogo mudou.

## Validação offline no Windows

A partir da raiz helworks, com .NET SDK 9.0.308 instalado, pacotes NuGet locais e sem outro processo usando a pasta de saída, executar em PowerShell

    $out = Join-Path $PWD 'builds/helengine/ps1'
    New-Item -ItemType Directory -Force -Path $out | Out-Null
    $env:TMP = $out
    $env:TEMP = $out
    Set-Location helengine
    $flags = @('-m:2','-nodeReuse:false','-p:UseSharedCompilation=false','-p:UseArtifactsOutput=true',"-p:ArtifactsPath=$out",'-p:NuGetAudit=false')
    $proj = 'engine/helengine.editor.tests/helengine.editor.tests.csproj'
    dotnet restore $proj @flags --source "$HOME\.nuget\packages" --disable-parallel
    dotnet test $proj @flags --no-restore --filter 'FullyQualifiedName~EditorGeneratedCoreCacheTests'
    dotnet build tools/harness/ps1-code/iteration/managed/Ps1CacheProbe.csproj @flags --source "$HOME\.nuget\packages"
    dotnet "$out/bin/Ps1CacheProbe/debug/Ps1CacheProbe.dll"

Os 20 testes de cache passaram, incluindo cancelamento e comparação byte a byte da assinatura com uma implementação serial do formato v1. Essa comparação cobre arquivos repetidos, vazios, inicialmente ausentes, nomes Unicode e um arquivo maior que dois buffers. O programa auxiliar compila os próprios arquivos C# de cache, usa o SDK instalado e um projeto mínimo com gerador simulado. Mede a descoberta e a assinatura das entradas. Não executa o conversor, a compilação nativa, a criação do disco ou a emulação.

## Varredura de dependências

Cada consulta relê todos os bytes das dependências, inclusive SDK, packs e runtimes. A enumeração reaproveita os atributos obtidos com a listagem do diretório. A leitura usa buffers de 64 KiB e até quatro leitores, limitada também por Environment.ProcessorCount. O cálculo individual é paralelo e a composição da assinatura continua em ordem ordinal. A consulta não persiste hashes por timestamp. Se um caminho declarado estiver ausente, sua marca de ausência participa da chave. Falhas de acesso interrompem a leitura.

| Execução no Windows | A em s | B em s | Catálogo alterado em s |
|---|---:|---:|---:|
| Serial 1 | 68,553 | 15,031 | 21,425 |
| Serial 2 | 91,824 | 15,233 | 18,045 |
| Paralela 1 | 2,992 | 4,000 | 3,043 |
| Paralela 2 | 2,823 | 2,740 | 2,980 |
| Paralela 3 | 3,198 | 3,236 | 3,136 |

Nas cinco execuções, B mudou a conexão simulada e CodeGain de 3 para 5. A restauração recuperou a engine sem o Harness antigo. A alteração posterior do catálogo invalidou a chave. A mediana das consultas B passou de 15,132 s para 3,236 s, uma redução observada de 78,6%. As amostras são pequenas e a carga concorrente pode variar. As execuções paralelas vieram depois das seriais, com arquivos potencialmente aquecidos pelo sistema. Em especial, os tempos de A não isolam um ganho a frio. Não há medição de ganho do build real no Linux.

## Restauração do núcleo

A janela de aproximadamente 45 s no [ensaio Windows](../WINDOWS.md) abrange a consulta da chave e a restauração até generated-core-ready. Para medir a restauração isoladamente, executar após a compilação da sonda na mesma sessão PowerShell

    dotnet "$out/bin/Ps1CacheProbe/debug/Ps1CacheProbe.dll" --restore

A [sonda](Ps1RestoreProbe.cs) cria uma árvore própria de 1.244 arquivos de 24 KiB em 64 grupos, com profundidade semelhante ao cache da engine. O total de 30.572.544 bytes é sintético. Cada repetição acrescenta Gameplay.cpp à saída antes de cronometrar TryRestore. Ao final, fora da cronometragem, a sonda exige a remoção desse arquivo e compara todo o conteúdo restaurado com a fonte. A tabela omite a primeira restauração de cada processo para comparar apenas substituições de uma árvore completa.

| Implementação | Repetição 1 | Repetição 2 | Repetição 3 | Mediana |
|---|---:|---:|---:|---:|
| Anterior | 5,692 s | 5,307 s | 6,211 s | 5,692 s |
| Nova | 1,551 s | 1,444 s | 1,395 s | 1,444 s |

A mediana caiu 74,6% nesta amostra local. A variação de carga e o aquecimento do sistema de arquivos afetam a comparação. A redução não se aplica diretamente à janela de 45 s. Não houve execução da CLI nem leitura dos artefatos reais do PS1 para essa medição.

Cada percurso valida os ancestrais da raiz uma vez e examina os atributos de cada entrada antes de descer. A cópia cria cada diretório de destino uma vez e usa até quatro operações concorrentes, respeitando o limite de processadores. Todos os arquivos permanecem cópias físicas independentes. Após validar o snapshot e restaurá-lo, o cache verifica novamente o inventário completo e os hashes no destino antes de registrar acerto.

Na suíte ampliada, 22 testes passaram, inclusive a troca de arquivos homônimos em pastas distintas, a remoção de gameplay, o isolamento físico e o cancelamento. O teste de link simbólico foi pulado pela restrição do Windows à criação de links. A sonda separada com uma junction real confirmou a recusa antes da limpeza do destino. Para repetir essa última verificação após --restore, usar uma junction nova e exclusiva da sonda

    $fixture = Join-Path $out 'bin/Ps1CacheProbe/debug/restore-fixture/cache/v2/fixture/b/ps1/Release/release'
    $junction = Join-Path $fixture 'generated-core/junction-test'
    if (Test-Path -LiteralPath $junction) { throw 'Test path already exists' }
    New-Item -ItemType Junction -Path $junction -Target (Join-Path $fixture 'source') | Out-Null
    try {
        dotnet "$out/bin/Ps1CacheProbe/debug/Ps1CacheProbe.dll" --check-link
        if ($LASTEXITCODE) { throw 'Junction probe failed' }
    } finally {
        if ((Get-Item -LiteralPath $junction).LinkType -eq 'Junction') { [IO.Directory]::Delete($junction, $false) }
    }
