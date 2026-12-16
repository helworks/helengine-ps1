# PS1 Code no Demo Disc · 15 de dezembro de 2026

Quatro partidas independentes e duas sondas de CPU confirmaram o efeito da alteração de CodeGain de 3 para 5. A [compilação R5](BUILD.md) e a [análise de símbolos](symbols/README.md) identificam os dois discos. O registro resumido traz as seis sessões com os hashes de cada resposta completa, os resultados e os identificadores de lançamento. Os artefatos brutos ficaram na máquina de ensaio.

## Reexecução por quadro

Cada partida começou congelada. O terminal de testes do servidor avançou com o controle neutro. As duas partidas da mesma variante concordaram em todas as seis amostras. A última foi repetida sem avançar o jogo.

| Quadro do emulador | Quadros completos do jogo | Tick | Resultado A | Resultado B | Comparação A com B |
| ---: | ---: | ---: | ---: | ---: | --- |
| 0 | — | — | — | — | Estado igual, sem imagem |
| 30 | — | — | — | — | Estado e RGB iguais |
| 700 | 71 | — | — | — | Estado diferente, RGB igual |
| 900 | 230 | 37 | 112 | 186 | Estado e RGB diferentes |
| 1100 | 341 | 148 | 445 | 741 | Estado e RGB diferentes |
| 1100 repetido | 341 | 148 | 445 | 741 | Sem mudança dentro de cada sessão |

O primeiro quadro **amostrado** com diferença visual é o 900. O intervalo de 701 a 899 ainda pode conter uma diferença anterior. As leituras do componente e do texto da cena em memória satisfazem `1 + CodeGain × Tick`. A comparação das imagens usou SHA-256 de RGB24 decodificado por FFmpeg. Ela não faz reconhecimento dos dígitos.

Em cada ponto, o auditor conferiu a sessão, o conteúdo e a pausa antes e depois, duas leituras dos 117 campos de estado, as épocas dos lotes de leitura e cinco regiões que somam 4.195.328 bytes. A assinatura reúne os hashes do estado serializado com chaves ordenadas, scratchpad, OpenBIOS, RAM, SPU, GPU e RGB, nessa ordem. O hash final usa a representação Python da lista, com `None` no lugar de RGB no quadro 0.

## Execução MIPS

Em duas sessões separadas no quadro 900, a parada de entrada ocorreu em `0x8004b81c`. O hash de 840 bytes de PresentCode bateu com o da respectiva variante. Os cinco trechos lidos pelo endereço virtual da CPU conferiram com a RAM física e com esse código. Cada sessão terminou com 55 comandos sem erro.

| Ponto | A | B |
| --- | ---: | ---: |
| Tick em v0 antes do deslocamento em 0x8004b858 | 38 | 38 |
| s2 após o deslocamento | 76 | 152 |
| s2 após somar o Tick | 114 | 190 |
| s2 após somar a revisão no delay slot | 115 | 191 |
| s2 no retorno em 0x8004b9b4 | 115 | 191 |
| a1 após a cópia em 0x8004b9c4 | 115 | 191 |

O `jalr` deixou PC em `0x8004b9b0`, NPC em `0x800291ac` e INBD em 3. A instrução seguinte executou a soma da revisão antes de entrar na função de destino. O vetor `values` no JSON segue a ordem da tabela.

## Uso e limites

A [medição de iteração](iteration/README.md) verifica a recompilação em ambos os sentidos. Os [perfis experimentais de CPU e memória](../hardware-profiles/README.md) ficam separados dessas medições.

A R5 entra direto em Code e incluiu uma correção de diagnóstico no material gerado. Para qualificação pública faltam regenerar sem essa intervenção, cobrir a navegação do Demo Disc, rever o contrato de Code e gravar a prova com as verificações negativas. Nenhuma pontuação foi alterada.
