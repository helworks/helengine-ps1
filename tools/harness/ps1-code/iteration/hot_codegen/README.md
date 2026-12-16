# Conversão persistente do Harness para PS1

Este experimento usa o [mesmo projeto isolado e opções](../live_codegen.py) da iteração de Code. A meta de um segundo foi atingida **na conversão de gameplay com o processo já aberto**. A preparação do helper, a abertura inicial do projeto, a etapa MIPS e os demais passos do build completo têm custos separados.

## Integração Python

Antes de criar qualquer temporário, solicitar uma pasta ao MCP com storage.request_folder e conferir titular e vencimento com storage.get_lease. Guardar o caminho absoluto e o vencimento. Definir HELWORKS_SWEET_TEMP, TEMP, TMP e TMPDIR com esse caminho no processo que vai chamar Python. Usar Python com -B. O cliente confere a localização e a existência do diretório. A confirmação da vigência no MCP cabe ao chamador. Não há diretório alternativo.

A partir de iteration, criar o projeto isolado dentro dessa lease e fornecer os dois conteúdos C# em bytes. O método emit grava os dois arquivos antes de pedir a conversão.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from hot_codegen.client import BASE, HotConverter, sweet_root
from live_codegen import Converter, PS1_OPTIONS

with TemporaryDirectory(dir=sweet_root(), prefix="harness-") as project_dir:
    live = Converter(BASE, Path(project_dir), reference)
    with HotConverter(live.project, live.tool, live.catalog, live.env, PS1_OPTIONS) as worker:
        for component, state in edits:
            output = live.emit(component, state, worker)
            report = output / "cpp-conversion-report.json"
```

O cliente compila o pequeno helper .NET 9 uma vez na entrada do contexto, com NuGet local, dois processos MSBuild no máximo e sem servidor de compilação compartilhado. A primeira chamada inicia o processo. O caminho de codegen.exe identifica o conjunto de DLLs publicado. O servidor recebe uma linha JSON por requisição, com o campo output indicando uma pasta inédita diretamente abaixo da pasta do projeto. A resposta JSON informa sucesso e elapsedMs ou o erro. stdout é exclusivo do protocolo. Os diagnósticos seguem para um arquivo privado e o cliente inclui o trecho final em caso de falha. O tempo limite padrão por conversão é 120 segundos. Uma sessão deve ser usada em série. Se houver timeout, iniciar outra sessão.

Para uso direto, gravar os dois fontes na pasta sources e chamar `worker.convert(output)`. O retorno traz conversionMs, workerMs e report. O diretório pertence ao chamador e contém os mesmos produtos e relatório da conversão. O cliente encerra o processo e limpa apenas a pasta privada do helper ao sair do contexto.

## Edições de gameplay com runtime já compilado

Com `HotConverter(..., gameplay_only=True)`, a primeira emissão bem-sucedida usa todos os templates publicados. Depois disso, o processo privado configura `CS2_RUNTIME_ROOT` com cópias de `system/console.cpp` e `runtime/native_string.hpp`, os dois arquivos exigidos pelo resolvedor publicado. Isso reduz a cópia de arquivos em cada nova edição. A sessão continua executando o conversor e os diagnósticos para os dois fontes completos.

**As saídas seguintes são parciais.** Use somente os quatro arquivos C++ do Harness e o relatório para conferir o contrato com o runtime residente. A sessão de gameplay deve rejeitar mudanças incompatíveis na interface, nos recursos ou nos requisitos do runtime. Para compilar o runtime ou consumir a árvore completa, mantenha o padrão `gameplay_only=False`.

Para verificar o perfil de varejo, rode `python -B probe.py --retail-dec15 --gameplay-only --compare-cli --paired-edits` com a lease configurada. A sonda usa também as referências A/B históricas. A medição pareada alterna a ordem dos dois processos no mesmo projeto isolado, muda o incremento de Tick a cada pedido e compara os quatro arquivos e oito campos do relatório. A mediana cobre as últimas 20 de 24 edições e inclui escrita dos dois fontes e leitura do relatório.

## Como ocorre o reaproveitamento

O processo abre uma única vez o Harness.csproj em MSBuildWorkspace. Para cada pedido, lê HarnessSceneComponent.cs e HarnessState.cs, substitui os documentos alterados via Roslyn e cria um novo CPPCodeConverter com as opções do parser publicado. A partir do projeto aberto executa OnProjectOpened, o pipeline original e WriteOutput. Cada emissão ganha novas regras e contexto. Nenhum código gerado é editado. A validação rejeita erros Roslyn, relatórios com erro ou contagem diferente de dois tipos. O projeto só é substituído em memória após emissão bem-sucedida.

A sessão confere SHA-256 do projeto, catálogo de recursos, GlobalUsings.g.cs, DLLs codegen, cs2.core, cs2.cpp e referências helengine resolvidas. Reiniciar ao mudar opções, SDK, modelos de runtime, demais dependências ou ambiente. A sonda só cobre os dois documentos do Harness. Ela não autoriza reutilização de um build nativo anterior. Antes da etapa seguinte, conferir as mudanças na interface emitida, nos recursos e no conjunto de dependências do runtime.

**Iniciar a sessão com uma referência conhecida A ou B.** A primeira emissão bem-sucedida fixa a árvore de declarações dos dois documentos. Nas edições seguintes, [HotStructure](HotStructure.cs) usa Roslyn para comparar as árvores completas, desconsiderando apenas os corpos de métodos e os literais inteiros de campos const uint. As árvores de comparação não são emitidas. O conversor sempre recebe o texto real. A sessão recusa diretivas de pré-processamento, mudanças em campos, atributos, tipos, usings, assinaturas, construtores e outros inicializadores. Uma edição recusada não substitui a referência nem avança o projeto em memória. Mudanças estruturais exigem conversão completa.

## Reprodução offline e medições

Executar `python -B probe.py` nesta pasta com o SDK .NET 9, o conversor publicado em builds/helengine-ps1/code-iteration, os arquivos da referência e as duas saídas nativas link-singleA e link-editB. O teste consulta as referências em leitura e cria as subpastas hot-codegen-probe-* e hot-codegen-worker-* na lease. O cliente configura TEMP, TMP, TMPDIR e DOTNET_CLI_HOME nesse mesmo diretório para os subprocessos. A sonda remove as duas subpastas ao terminar e mantém a lease sob controle do chamador.

A execução padrão usa somente o helper e as saídas de referência. A opção `--compare-cli` acrescenta as conversões independentes do conversor publicado. No ensaio de migração para Sweet Storage, sem essa opção, A/B/A/B/A levaram 5.125, 422, 328, 281 e 234 ms. A alteração de HarnessState levou 313 ms. A sonda confirmou a equivalência dos quatro arquivos das variantes, a recusa de mudanças estruturais e a recuperação após erros.

Na última execução de 15/12/2026 em Windows, os tempos abaixo abrangem live.emit, desde a escrita dos dois fontes até a leitura do relatório. A comparação posterior de hashes e bytes fica fora do cronômetro. A preparação do helper também fica fora.

| Pedido | Tempo em ms |
|---|---:|
| Primeiro A, inclui abertura | 3.453 |
| B | 172 |
| A | 203 |
| B | 219 |
| A | 172 |
| Alteração de InitialDigest em HarnessState | 235 |

Os quatro pedidos quentes de ganho tiveram mediana de 187,5 ms. As cinco emissões A/B coincidiram byte a byte com os arquivos .cpp e .hpp gravados das duas classes. O teste comparou ainda a última versão A, uma alteração isolada de InitialDigest de 2166136261u para 2166136263u e uma modificação no corpo de Advance com novas execuções independentes do conversor publicado. Os quatro arquivos e os campos buildFeatures, registeredRuntimeRequirements e activeProfiles coincidiram nos três casos. A mudança da constante alterou o cabeçalho da classe e o novo corpo alterou o .cpp.

O teste inseriu um erro deliberado de compilação, tentou acrescentar campo e atributo e alterou tipo, using, assinatura e expressão de constante. Confirmou a recusa e a recuperação na mesma sessão. Recusou também uma pasta de saída já usada e uma mudança posterior no projeto. As medições não incluem linkedição, empacotamento ou execução no emulador.
