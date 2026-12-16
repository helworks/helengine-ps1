# Iteração do PS1 com uma linkedição

A cena `harness-code` usa o executável residente sem módulos carregados do disco. O plano precisa ter correspondência exata entre módulos e slots antes de entrar nesse caminho. Com zero slots, a primeira passagem já usa o script de linker definitivo e os metadados finais. A medição da BSS, a conferência da base do heap, a reserva de RAM, a validação do executável e a criação do disco continuam obrigatórias.

Com overlays, continuam as três passagens. A primeira mede a BSS, a segunda reserva os slots e fixa a ABI, e a terceira incorpora os hashes dos módulos. A regressão com overlay usou um linker simulado. Os ensaios com o GCC MIPS real desta rodada cobrem o caminho sem overlay.

## De C# ao disco verificado

O [ensaio em memória](replay_native.py) fez quatro alterações de ganho na cena. A mediana da edição em C# até a conferência dos sete produtos foi **5,891 s**. O primeiro A aquece a sessão e fica fora da mediana. As [medições](single-pass.json) são de uma sessão local no Windows.

| Etapa | Conversão e conferência do C# | Build nativo | Edição até conferência dos produtos |
| --- | ---: | ---: | ---: |
| A inicial | 3,750 s | 1,019 s | 4,843 s |
| A → B | 3,297 s | 1,612 s | 4,969 s |
| B → A | 3,797 s | 1,930 s | 5,781 s |
| A → B | 3,578 s | 2,358 s | 6,000 s |
| B → A | 4,688 s | 3,713 s | 8,485 s |

Uma segunda sessão A → B → A confirmou o SHA-256 da DLL do conversor, do driver de linkedição e dos 373 objetos antes da inicialização. A ida a B levou 5,250 s e a volta a A, 5,078 s. Esses dois tempos ficam fora da mediana da primeira sessão.

A preparação inicial levou 2,047 s. O processo com Docker durou 37,703 s incluindo inicialização, cinco conversões, cinco discos e encerramento. A sessão envia o novo cabeçalho ao contêiner via entrada padrão. O [conversor local](live_codegen.py) altera apenas a cópia temporária do componente, executa o codegen e exige que os quatro arquivos C++ de gameplay coincidam com a variante de referência. Os sete produtos de cada passo são verificados por SHA-256 em duas pastas antes da próxima edição. Apenas dois dos 373 objetos recompilaram a cada troca. Os arquivos novos ficam em memória até a saída do contêiner.

O caminho rápido é específico para o ganho 3 ou 5 na cena conhecida. Ele reutiliza a engine, os assets, o plano de partição e os objetos previamente verificados. A sessão sem `--csharp` começa com C++ já gerado e levou de 1,423 s a 1,843 s por troca. Não extrapolar esses resultados para edições estruturais, outras cenas ou para a duração da CLI geral.

Para repetir, na pasta do repositório PS1, use as pastas locais preservadas em `builds/helengine-ps1`. São necessárias `code-iteration` com `stage-control/inputs.tar`, projeto de gameplay, ferramentas e `restoredA.json`, além de `link-singleA` e `link-editB`. A imagem fixada precisa estar disponível localmente. O Docker usa um contêiner sem rede com o arquivo de entrada somente para leitura.

```powershell
$iter = 'C:\dev\helworks\helengine-ps1\tools\harness\ps1-code\iteration'
py -3.11 -B "$iter\replay_native.py" --csharp --sequence ABABA
```

A rodada integrada `singlePassA` foi interrompida pela verificação de entradas. O arquivo `scripts/build-authored.ps1` mudou durante a análise de candidatos enquanto o suporte a vídeo estava em desenvolvimento. O ensaio isolado usou o código nativo e o Makefile preservados antes dessa mudança, conferidos contra o manifesto original. A CLI atual com vídeo ainda não tem medição integral. Não foram executados emuladores nem publicadas provas dessa sessão.

## Testes isolados

| Trabalho | Antes | Depois |
| --- | ---: | ---: |
| Restaurar núcleo em árvore existente, mediana da [sonda de 1.244 arquivos](managed/README.md) | 5,692 s | 1,444 s |
| Analisar 569 candidatos e 21 unidades do núcleo no Docker, com cache | 37,094 s | 31,438 s |
| Montar o disco A com objetos prontos, dentro da chamada ao Docker | 53,003 s | 24,908 s |

Os três intervalos têm escopos distintos. Não se deve somar esses ganhos para estimar o tempo da CLI. O Windows executou as provas MIPS em contêineres Linux sem rede. A carga do host variou entre as amostras.

### Análise de símbolos

A comparação com três workers preservou o arquivo de entrada do ensaio inicial e fez duas cópias do cache. A segunda recebeu apenas os três scripts novos de candidatos, núcleo e toolchain. O `nm` analisa grupos de até 32 objetos quentes por chamada e repete individualmente caso a saída não identifique todos os grupos na ordem esperada. O compilador continua verificando as dependências. Os hashes compartilhados de includes valem só para a execução em curso e são conferidos novamente no fim.

Os 590 objetos mantiveram conteúdo e tempo de escrita nas duas cópias. Os relatórios de símbolos e de importações permaneceram idênticos. Para repetir com o controle local já preparado, execute na pasta do repositório PS1.

```powershell
$iter = 'C:\dev\helworks\helengine-ps1\tools\harness\ps1-code\iteration'
$slot = 'C:\dev\helworks\builds\helengine-ps1\code-iteration'
py -3.11 -B "$iter\stage_inputs.py" "$slot" --jobs 3 --compare-warm
```

### Etapa nativa

Cada medição começou com uma cópia independente dos insumos e objetos. O relógio inclui a chamada ao Docker e exclui a cópia inicial e a auditoria posterior. Em A, o log de compilação passou de três chamadas ao Make para uma. O recibo de medição de memória de A preservou o SHA-256 `3456ad19ff3a8d26901e8394005e42d4f8ec8d1b3413dae1ddc4a8d303087cc9`.

O ensaio separado com os insumos de B e os objetos de A levou **29,582 s**. Os únicos arquivos recompilados foram `HarnessSceneComponent.cpp` e `GeneratedRuntimeHarnessSceneComponentDeserializer.cpp`. Nos três ensaios, os sete produtos intermediários e as sete cópias de saída conferiram com os hashes de referência da respectiva variante, incluindo o ELF e o mapa.

## Verificação

O teste `scripts/test-resident-links.py` verifica a quantidade de linkedições, os metadados finais, o limite de memória e a rejeição de uma base de heap incorreta antes de liberar o disco. Os testes do wrapper e das travas usaram diretórios temporários próprios. O [roteiro Windows](WINDOWS.md) preserva as referências iniciais A e B.

A opção `-Timings` em `run_iteration.ps1` grava intervalos consecutivos no relatório. O primeiro começa em `workspace-ready`. Os finais são `generated-core-ready`, `containers-written`, a última escrita do log do analisador e `platform-packaged`. A fronteira pelo log é aproximada. A duração inteira da CLI inclui o início e o encerramento fora desses intervalos. A auditoria rejeita tempos de um log anterior quando essa opção está ativa.
