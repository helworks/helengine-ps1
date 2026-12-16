# PS1 Code · builds e execução de diagnóstico no Linux

## Identidade e isolamento

A cena direta é `harness-code.helen`, cenário 6. O par usa os mesmos arquivos de assets, settings, tools, platforms, helenui e project.heproj. Os manifestos ordenados `A/source.sha256` e `B/source.sha256` identificam a única edição em HarnessSceneComponent.cs. No deslocamento 526, o valor de CodeGain muda de 3 para 5. CodeRevision vale 1. A previsão em cada Tick é `RESULT = 1 + CodeGain × Tick`. O número de quadros do emulador e o Tick da cena têm unidades diferentes.

| Arquivo | SHA-256 |
| --- | --- |
| HarnessSceneComponent.cs em A | `62b181ad9e6dde64c072b58942b8d56ecfa904a5fd232b2d879d5444f77dd789` |
| HarnessSceneComponent.cs em B | `cfc7c32f97fc8e43e44098d6a6823612a63aa701dc8742c87d08c88c15f6f491` |
| harness-code.helen | `a55921700f4968787bf249af4ee7017945c4e316ff3dd8d882851c382d2e471d` |
| build-ps1.py de referência | `cefda493e5119954fe2382c0efdc86398259cb3fba0a8b9c5aaeb6b8686054a1` |
| helengine.buildcli.dll | `8a55501c2a92a362012822105496fb874b0432a4c759aba2df040adaf52926f1` |
| helengine.ps1.builder.dll | `bc597cade7bb34739c91e580d78c2476e779dcb7f7fcca239c6475ebe0490c67` |

O diretório raiz é `$WORKSPACE/builds/demodisc/ps1/code-pilot-20261215`. Cada tentativa mantém a saída anterior. A construção deriva de run-build-ps1.sh com um projeto por variante, cache e registro de plataformas separados. A invocação seleciona somente a cena Code em Release. Cada escopo tem dois núcleos de orçamento, 6 GiB de memória e swap desabilitado. A última tentativa usa slots 0 e 2 com cópias próprias do gerador. O servidor de teste e o Windows tinham o mesmo HEAD no engine e no PS1, com alterações locais diferentes. O registro automático do builder cita o checkout de referência do engine. Para reconstruir a cópia efetivamente usada, considerar também as alterações abaixo.

## Evolução da compilação

1. A tentativa original parou em CPP1001 em PaintCheckpointOperation. O perfil do PS1 usa falha fatal. A pintura opcional exige recuperação por exceções.
2. A tentativa `no-paint` usou uma extração Git da revisão `aab847c909a642846a3fb4fad79e6a90cd824276`. Na cópia foram omitidos os cinco fontes em painting, o serviço e opções em Core.cs e CoreInitializationOptions.cs e a referência a helengine.painting no csproj. Os hashes ficam em engine-inputs.sha256. O núcleo passou desse ponto até encontrar CPP1001 em TextMeshPageBindings.
3. A tentativa `fatal-only` reproduziu o ramo HELENGINE_CODEGEN_FATAL_ONLY dos dois arquivos TextMesh do workspace. Os hashes em LF são `728e5b0572e4fb09bf4a0e269549d566c8b0ed380a6c8bd2aa7eb9be70d6c9bb` e `c1452381189aa16081c8783c6182ee4b1aa745ec107bd1581385dcf9b9156a49`. O compilador gerou o C++ de Harness. A compilação nativa encontrou std::strtod ausente em generated-core/system/number.hpp.
4. Em `freestanding`, cada cópia de managed/bin/helengine.buildcli/debug/codegen/.net.cpp/system/number.hpp mantém a conversão normal no ambiente hospedado e usa a exceção de operação sem suporte do próprio runtime quando __STDC_HOSTED__ é zero. O SDK usa -ffreestanding. Essa alternativa segue o precedente em builds/helengine-ps1/skeletal do workspace. O caminho de conversão decimal continua indisponível nesse alvo. O template anterior tinha hash `9f13963c4559c828c1059ef5d06bf4b4196c8792c838262f1e1500c4711c8816` e o gerado nas duas árvores tem `a7ac6ac0e1d42aba01779959015443a2f497edf43a7d0eef014fc8e5ca6e7b69`.

O primeiro ensaio freestanding chegou a instanciar he_cpp_try_cast com um tipo incompleto. A unidade de diagnóstico original foi preservada em before-include. Em uma nova tentativa, a preparação da cópia de teste acrescentou o include do tipo RoundedRectComponent imediatamente antes de compilar com o SDK, após conferir o SHA-256 da unidade inicial. O hash mudou de `4931dba3483035c621844f0aad706cf8c103efda705b562fa7923c5b298849da` para `8872b9474541ed09abfa3fe839e675d2bb500698ddcf8fe15aaf5ad2409e904e` em A e B. A leitura dos dois cabeçalhos gerados confirmou a mesma revisão e os ganhos distintos. Esta intervenção é restrita ao diagnóstico. Para a prova, regenerar a unidade a partir do conversor corrigido e revisar a identidade nova.

## Controles do emulador

O controle de leitura usa o disco já verificado e o terminal de testes existente em `scratch/ps1-pad/pad_repl.py`. O survey.py é uma alternativa local que não foi instalada no servidor. A sessão começa congelada e a saída gráfica fica em Xvfb isolado. O lançamento usa Mednafen 2b24d3c e o MCP d1d301c da prova de Timeline com OpenBIOS. O script [de execução](execution/README.md) trata a parada de CPU separadamente dos testes de reexecução por quadro.

Na sessão flip-step-VfmjmGOL, a leitura em lote do endereço virtual da CPU foi recusada. A segunda sessão flip-step-r2-9M5W2mrO usou read_memory para CPU e read_memory_batch para RAM. Oito bytes coincidiram em 0x800d82e4 e 0xd82e4. A parada em GPU::flip no quadro 686 foi seguida de duas instruções e PCs 0x800d82e8 e 0x800d82ec. SHA-256 de res.jsonl `d5dce347ccee0b4c667a91ac3fb2bd87683984a5b0800551061ec80ca3795e10`.

Esses controles medem o depurador com a mídia anterior. A revisão de Code precisa vincular os executáveis de A e B, os mesmos comandos, as repetições e o efeito lido no jogo. Nenhuma destas etapas altera o ranking.
