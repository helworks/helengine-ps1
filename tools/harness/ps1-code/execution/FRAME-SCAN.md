# PS1 Code · primeira diferença

O [coletor](frame_scan.py) compara A1, A2, B1 e B2 em partidas frias distintas. Ele verifica as repetições antes de indicar o primeiro quadro divergente nas quatro séries. A diferença de memória pode começar quando o disco carrega código. A diferença de pixels pode aparecer na legenda GAIN antes de o cálculo mudar o marcador.

## Custo e cobertura

No registro da Timeline, os 207 grupos de 65 leituras levaram 0,5605 s por grupo na mediana, somando somente tempos de RPC. Os nove avanços individuais de Timeline levaram 0,9874 s na mediana. Não houve medição de tempo da nova coleta.

| Modo | Memória por ponto via MCP, antes do hexadecimal | Operação |
|---|---:|---|
| scratch | 525.312 bytes | 9 lotes de CPU e três regiões gravadas em arquivos locais temporários |
| Timeline | somente hashes | digest do checkpoint inicial e do fim de cada avanço individual |
| digest_until=-1 | zero | registradores e PNG |

O produtor de Frames usa debug dump_memory para RAM, SPU e GPU. O modo scratch verifica regions.json e state.json, lê 3.670.016 bytes no próprio host e remove apenas os temporários que criou. Acrescenta scratchpad e BIOS completos por read_memory_batch em cada quadro, compondo o mesmo hash de 4.195.328 bytes da Timeline. A redução teórica dos bytes de memória pelo transporte é de 87,48%. Há ainda registradores e imagem. Os dois processos precisam enxergar o mesmo diretório temporário.

O contrato de depuração descreve testemunho de registradores por quadro na Timeline. A resposta de timeline_advance contém um digest integral no destino. Uma chamada com vários quadros deixa os estados intermediários sem esse digest na resposta. O record_window anunciado expõe eventos de fronteira e conclusão, sem uma série de pixels ou hashes completos por quadro. A coleta faz screenshot de cada quadro concluído, lê o PNG local com Pillow e compara dimensões e SHA-256 do RGB decodificado. F0 é anterior à primeira apresentação.

## Uso privado

O coordenador inicia uma geração CUE controlada por passagem, preserva os RPCs no host e encerra a geração em finally. Usar a mesma lista de botões e parâmetros em todas as passagens. O diretório de saída deve ser novo e absoluto. A implementação espera que call lance uma exceção para erros do MCP.

```python
from pathlib import Path
from frame_scan import scan, compare

# Em cada nova geração, ainda em F0.
run = scan(call, buttons=movie, out=private_run / 'png', scratch=Path('/dev/shm'))

# Após as quatro passagens.
summary = compare(a1, a2, b1, b2)
```

Sem scratch, o padrão usa Timeline em todos os quadros. start_at_one=True usa 65 leituras únicas em F0 e inicia Timeline no primeiro quadro, caso o checkpoint de F0 seja inviável. Escolher antes das quatro partidas. digest_until=N mede memória até N inclusive, mantendo registradores e PNG até X. O campo stateThrough limita a conclusão sobre estado. Um valor ausente em first significa que não se observou diferença no intervalo coberto. Uma busca binária poderia ignorar uma diferença que desapareceu.

O callback opcional on_frame(call, frame) é somente para leituras congeladas. Usá-lo para extrair Tick e dados do jogo ou conservar observações integrais em X. A coleta não comprova sozinha consumo de cada entrada pelo código do jogo, identidade de código carregado, mudança semântica do marcador ou cobertura dos caches internos. Um PNG diferente identifica uma diferença de pixels. Atribuí-la a CodeGain exige os controles de código e da cena. A série de imagens é mantida no diretório de saída.

Os testes com `python -B -m unittest` e `python -B -O -m unittest` passaram. Dez digests históricos foram confrontados com get_state e a fórmula conjunta. Os hashes históricos de memória são os declarados pelo servidor. A equivalência entre 65 lotes e o modo scratch foi testada com regiões sintéticas. A combinação do dump e da captura de PNG ainda requer ensaio real no backend das provas.
