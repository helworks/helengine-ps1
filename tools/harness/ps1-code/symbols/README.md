# PS1 Code · da cena ao MIPS

A hipótese é a alteração de um único byte em CodeGain. A prova pede observar o mesmo roteiro em duas compilações. Ela não demonstra aplicação de um patch durante a execução nem restauração do estado de uma função entre executáveis.

## Resultado estático do diagnóstico R5

[targets.json](targets.json) contém os dois alvos para o [diagnóstico de compilação](../BUILD.md). A leitura dos ELF e a comparação no host de build confirmaram que as seis seções carregáveis com bytes, incluindo o cabeçalho, coincidem com os respectivos executáveis. Cada executável de 880640 bytes aparece exatamente uma vez no disco, no deslocamento 83968 indicado pela entrada BOOT.EXE. As imagens MODE2/2048 diferem somente nos bytes de índice 329816 e 329976, contados a partir de zero. O primeiro muda o deslocamento de um para dois bits em 0x8004b858. O segundo muda o imediato de 3 para 5 em 0x8004b8f8, usado para exibir o ganho.

| Ponto em A e B | Endereço |
| --- | --- |
| HarnessSceneComponent.Update | 0x8004cdb0 |
| HarnessState.Advance | 0x8004d268 |
| HarnessSceneComponent.PresentState | 0x8004cc3c |
| HarnessSceneComponent.PresentCode, 840 bytes | 0x8004b81c |
| sll e addu | 0x8004b858 e 0x8004b85c |
| jalr e addiu em slot | 0x8004b9ac e 0x8004b9b0 |
| RangeInitialize e retorno | 0x800291ac e 0x8004b9b4 |
| Cópia de s2 para a1 | 0x8004b9c4 |
| Ponteiros das tabelas virtuais de componente e estado | 0x800dd620 e 0x800dd68c |
| Diagnóstico de quadros e completedFrames | 0x800e5558 e 0x800e5564 |

Os getters nos objetos de compilação indicam Scenario em a0 + 40, State em a0 + 68 e Tick em State + 4. As duas cargas em PresentCode confirmam os dois últimos deslocamentos. ComponentInitialized chama PresentState em 0x8004d184 e deixa ra em 0x8004d18c. Excluir essa chamada inicial. Update transfere controle para PresentState por jr t9 em 0x8004cec0, e PresentState faz o mesmo para PresentCode por jr t9 em 0x8004cd4c. Essas duas transferências preservam o endereço de retorno do chamador original.

Os dados acima vieram de consultas de símbolos, instruções selecionadas e comparações de bytes no Linux. O comando abaixo permite repetir a conferência com [verify_r5.py](verify_r5.py) num ambiente que já contenha a ferramenta e os dois diretórios originais. Não houve instalação da ferramenta pelo autor desta inspeção no host de build. A versão R5 inclui um ajuste de compilação documentado na receita. Uma nova compilação requer nova identificação.

```bash
python3 -I -B verify_r5.py /caminho/code-pilot-20261215/freestanding
```

## Pontos de origem

Os três arquivos estão sob assets. O leitor [ps1_symbols.py](ps1_symbols.py) exige os hashes completos usados no estudo anterior e verifica o valor de Scenario no arquivo binário da cena.

| Origem | Âncora |
| --- | --- |
| scenes/diagnostics/harness-code.helen | DemoDisc.Harness.HarnessSceneComponent com Scenario 6 |
| codebase/Harness/HarnessSceneComponent.cs | CodeRevision 1 na linha 5, CodeGain 3 em A ou 5 em B na linha 7, byte 526 a partir de zero |
| codebase/Harness/HarnessState.cs | Advance na linha 39, incremento de Tick na linha 41 |
| HarnessSceneComponent.cs | Update na linha 87 chama Advance na 99 e PresentState em seguida |
| HarnessSceneComponent.cs | PresentState na 127 escolhe PresentCode quando Scenario vale 6, linhas 141 e 142 |
| HarnessSceneComponent.cs | PresentCode na 207 calcula RESULT na 210, escreve ganho e resultado nas linhas 212 e 213 e posiciona o marcador na 216 |

O resultado equivale a (Tick × CodeGain + 1) módulo 2³². O marcador fica em 8 + RESULT módulo 288, com o resto tomado antes da soma de 8. Tick zero confunde as variantes no resultado. Tick 144 confunde as posições do marcador. A inicialização também chama PresentState. Usar Tick positivo e comprovar o contador do próprio jogo, sem presumir uma atualização por quadro.

## Identificação de compilação

Executar em host que já possua os arquivos de ambas as compilações. NATIVE deve conter generated-core e scene-modules. ASSETS deve apontar para a raiz assets do projeto daquela variante. Os parâmetros opcionais --track-A e --track-B recebem caminhos de trilhas MODE2/2352 para conferir os 2.048 bytes úteis de cada setor com o disco de build.

```bash
python3 -I -B ps1_symbols.py --A "$NATIVE_A" "$ASSETS_A" --B "$NATIVE_B" "$ASSETS_B"
```

Também é possível fornecer uma só variante para inspecionar os candidatos. Não escolher automaticamente um PC se houver ambiguidade. O relatório registra os hashes de C#, cena, C++ gerado, mapa, mídia, ELF, seções e funções. Os números de linha do código gerado são âncoras textuais. A associação com o MIPS usa nome de símbolo, intervalo de função e análise de instruções. Não pressupõe informações DWARF de linha C#.

[artifacts.py](artifacts.py) lê a raiz ISO9660 da imagem helengine_ps1.bin e exige a ligação BOOT.EXE ↔ helengine_ps1.ps-exe ↔ helengine_ps1.elf. Para MODnnnnn.BIN confere o cabeçalho HPM1 v2, a política numérica, o identificador residente e os bytes carregáveis do ELF correspondente. Somente módulos publicados na raiz do disco entram na análise. O digest de uma trilha binária e a identidade cue_graph do transporte são campos diferentes. O último precisa ser verificado pelo lançador.

[mips.py](mips.py) aceita duas sequências. Na forma linear acompanha os registradores de Tick e do produto por até 18 instruções a partir de um sll fora de slot de atraso. A forma `jalr-delay` corresponde à geração freestanding com a inclusão de RoundedRectComponent.hpp na linha 19 de HarnessSceneComponent.cpp. O cálculo C# da linha 210 corresponde à linha 184 gerada. Na fase de objetos, PresentCode ocupa 0x348 bytes e contém os deslocamentos abaixo, relativos à entrada do símbolo. O extrator recalcula a sequência sobre o ELF vinculado ao disco.

| Deslocamento | Instrução | Observação |
| --- | --- | --- |
| +0x2c, +0x34 | lw v0,68(a0) e lw v0,4(v0) | Estado e Tick |
| +0x3c | sll s2,v0,1 em A e sll s2,v0,2 em B | 00029040 e 00029080 |
| +0x40 | addu s2,s2,v0 | Produto por 3 ou por 5 |
| +0x190 | jalr s4 | Produto em s2. O destino de s4 é calculado pelo par lui e addiu em +0x38 e +0x58, com extensão de sinal na parte baixa |
| +0x194 | addiu s2,s2,1 | Slot de atraso do jalr. O resultado aparece na entrada da função chamada |
| +0x198 | retorno da chamada | Resultado preservado em s2 |
| +0x1a8 | or a1,s2,zero | Transferência para o registrador de argumento |

Há chamadas entre o produto e a soma. O formato `jalr-delay` guarda apenas o par sll e addu contíguo em `words`. Os campos callSite, revisionSite e useSite e seus opcodes identificam as operações seguintes. Conferir o destino de jalr, o produto antes da chamada, o +1 no slot e o resultado após o retorno. A posição estática da instrução não comprova sua execução.

Para cada variante, o dicionário em targets pode ser entregue a [psx_execution.observe](../execution/psx_execution.py) pelos parâmetros entry, site, opcode e witness. Em MIPS O32, o valor de a0 na entrada é um candidato à base do componente de uma função de instância. Confirmar a tabela virtual e os deslocamentos compilados antes de usá-lo. [runtime.py](runtime.py) confere a função residente completa, a ligação entre componente e estado, o cenário e o Tick em uma imagem privada de RAM de 2 MiB. Exige o layout da própria compilação. Cruzar esse Tick com o registrador observado na instrução do ganho e com o resultado medido após a revisão. A função de comparação pressupõe um recibo já validado pelo coletor de execução, sem atribuir qualificação.

## Deslocamentos de campos

O campo `fields.evidence` distingue funções no disco dos getters presentes somente em objetos de compilação. Se existir `NATIVE/../scene-module-candidates/object-symbols.json`, o leitor confere o hash da unidade C++ e examina o objeto correspondente. Só aceita um getter direto de três instruções `lw v0, campo(a0)`, `jr ra` e `nop`, sem relocação na seção. A origem de cada deslocamento acompanha o resultado. Um objeto relocável nunca fornece um endereço de execução. O leitor recusa deslocamentos contraditórios. Os valores em `fields.layout` são candidatos para a inspeção privada. Verificar o receptor da chamada em a0, as duas tabelas virtuais, o cenário e o Tick. O campo `fields.complete` indica apenas a presença dos três deslocamentos esperados.

Por exemplo, sobre os 2 MiB já congelados na entrada da função de instância, em uma coleta com `fields.complete` verdadeiro e sem recompilação entre amostras, usar

```python
layout = dict(build['fields']['layout'], component=execution['entry']['regs']['g0.a0'])
record = runtime.compare_frame(ram, build, witness, execution, layout)
```

O contador `completedFrames` em `helengine_ps1_frame_diagnostics` pertence ao runtime. Ler por `runtime.frame_diagnostics` somente se o símbolo e a ABI de 32 bytes tiverem sido verificados. O Tick da fórmula é o campo de HarnessState.

[initial.json](initial.json) registra as tentativas anteriores ao link. A geração C++ em freestanding A/B mostrou o ganho nos cabeçalhos e o cálculo na mesma linha do arquivo .cpp. O `get_Tick` dos objetos da primeira tentativa freestanding retornou o campo +4 nas duas variantes. Essa observação é provisória e precisa ser refeita sobre os artefatos vinculados à coleta.

## Teste local

```powershell
py -3.11 -B test_symbols.py -v
py -3.11 -B -O test_symbols.py
```

O controle negativo real utiliza builds/helengine-ps1/ps1. A imagem com SHA-256 0843f1a969b5a3730cca971a263b5a627c2ca6d2c3cd603395edee9b60f3f6d2 publica apenas BOOT.EXE, MOD00000.BIN e MOD00001.BIN como executáveis. O MOD00002.elf existente no diretório de build está fora dessa mídia. Nenhum dos três executáveis publicados contém a função procurada nessa compilação. Os testes de cálculo e de objetos em RAM usam endereços artificiais. Nenhum teste lê RAM de um processo ou inicializa um emulador.
