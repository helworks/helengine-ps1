# PS1 Code · execução MIPS

[psx_execution.py](psx_execution.py) fornece uma observação complementar em uma geração própria do Mednafen. O controle nativo avisa que o depurador pode alterar o tempo do PSX. Manter as quatro partidas frias A1, A2, B1 e B2 com entradas idênticas e sem paradas adicionais para medir a primeira diferença e comparar o quadro X. Usar a observação abaixo em partidas separadas para localizar a instrução que implementa CodeGain.

## Integração

Para o disco com módulos que compartilham a mesma área de memória, iniciar pela [descoberta de código residente](RESIDENCY.md). Ela inclui a revalidação dos bytes em cada parada da chamada abaixo.

O chamador controla launch, identidade da mídia, entradas, log bruto e stop em finally. Usar o mesmo MCP d1d301c e Mednafen 2b24d3c das provas. O argumento call recebe nome do método e dicionário, devolve o JSON de sucesso e levanta exceção em erro. Entrar com a geração CUE em frozen, sem breakpoint ou evento pendente, na cena já carregada. O tempo limite cobre a espera pelos eventos. Cada chamada MCP precisa do limite do cliente.

```python
from psx_execution import observe

# w vem de symbols/mips.witnesses para a função identificada no ELF desta mídia.
sample = observe(call, entry=w['entry'], site=w['site'], opcode=w['opcode'], witness=w)
trace = sample['gainTrace']
```

1. A sonda confere geração, identidade CUE, processo e suporte à leitura em cpu_callback_park. Ela arma breakpoint exec por endereço virtual KSEG0, chama resume e espera poll_events e status congelado. A pausa por evento posiciona o PC antes da instrução. Um pause solicitado pelo host não garante esse endereço.
2. Na entrada salva os registradores, incluindo a0, sp e ra. Ao buscar o ponto do cálculo, vigia reentrada e retorno antecipado. Exige coincidência entre evento e get_state da CPU main e igualdade das palavras lidas em cpu e ram física. O argumento opcional return_pc restringe o ra observado ao endereço esperado no chamador.
3. Cada passo usa step com unit instructions e count 1. Exige recibo completo, PC e NPC esperados, registrador de destino correto e palavra do cálculo intacta. Sem witness acompanha só uma operação linear. Com witness compara a soma parcial e o resultado módulo 2³². A sequência linear exige INBD zero. A variante R5 trata explicitamente o delay slot descrito abaixo. A presença de uma palavra na RAM não inspeciona a cache de instruções.
4. A última parada atinge o endereço de continuação lido de ra, com sp original. Isso identifica o retorno observado no chamador. Não registra o salto jr nem cada instrução do epílogo. O relatório continua com qualification=false. Confirmar Tick positivo, sua origem no estado da cena, o vínculo do cálculo ao marcador e a diferença A/B na execução sem depurador.

## PresentCode R5

Os deslocamentos abaixo são relativos à entrada da função. A sequência do objeto foi comunicada pela frente de símbolos. O [extrator](../symbols/mips.py) exige o formato conhecido da função de 0x348 bytes e calcula o alvo s4 do par lui/addiu ligado em +0x38 e +0x58. A identificação definitiva depende dos endereços do ELF de cada disco. A sonda usa o modo jalr-delay e compara as seguintes paradas.

| Local | Instrução ou observação | Verificação |
|---|---|---|
| +0x3c | 00029040 em A ou 00029080 em B | sll s2,v0,1 ou 2 produz duas ou quatro vezes o Tick observado em v0 |
| +0x40 | 02429021 | addu s2,s2,v0 produz três ou cinco vezes o Tick |
| +0x190 | 0280f809 | Outro breakpoint verifica o mesmo produto em s2, SP do cálculo e s4 igual ao alvo ligado |
| +0x194 | 26520001 | Após um passo sobre jalr, INBD diferente de zero, NPC igual a s4, ra em +0x198 e s2 ainda contendo o produto |
| Alvo de s4 | Primeira parada antes do corpo chamado | Após um passo sobre addiu s2,s2,1, verificar o resultado em s2 antes que o corpo chamado possa alterá-lo |
| +0x198 | Continuação da chamada | Conferir ra, SP e s2 preservado |
| +0x1a8 | 02402825 | Conferir s2 após outra chamada e executar or a1,s2,zero até +0x1ac para verificar o argumento a1 |

Entre +0x44 e +0x190, o extrator verifica as instruções permitidas e rejeita escritas diretas inesperadas em s2 e s4. As chamadas intermediárias executam livremente. A sonda comprova os valores nos pontos observados e não enumera cada instrução dos corpos chamados. As guardas rejeitam reentrada em PresentCode, repetição do shift e retorno precoce. O valor de a1 não comprova por si só que a interface desenhou o marcador.

## Correção confirmada no Linux

Em flip-step-VfmjmGOL o lote de leitura CPU para 0x800d82e4 foi rejeitado como fora das janelas anunciadas. A versão corrigida usa read_memory_batch na RAM física em PC − 0x80000000 e read_memory direto no endereço inteiro da CPU. Exige bytes idênticos, geração, relógio mednafen.frame e épocas do lote preenchidas. O breakpoint permanece no endereço virtual da CPU.

Em flip-step-r2-9M5W2mrO, conferi no servidor os metadados de data/res.jsonl, SHA-256 `d5dce347ccee0b4c667a91ac3fb2bd87683984a5b0800551061ec80ca3795e10`. A geração `launch-01m9xv080wb8vspsdzh130ctqa` parou no quadro 686, em cpu_callback. O evento coincidiu com os registradores. A leitura CPU de oito bytes em 0x800d82e4 coincidiu com a leitura de oito bytes na RAM em 0x000d82e4, com épocas f686#s3. Dois passos concluídos de uma instrução na CPU main avançaram o PC para 0x800d82e8 e 0x800d82ec. O NPC apontou sempre para PC+4, INBD permaneceu zero. O quadro permaneceu 686 e o contador de callbacks avançou de 1 a 3. O processo encerrou com after=exited. Essa prova cobre o controle em GPU::flip. O coletor lê quatro bytes por instrução.

## Testes

Nesta pasta, executar `python -B -m unittest` e `python -B -O -m unittest`. Os 24 testes de execução, [residência](RESIDENCY.md) e [coleta](FRAME-SCAN.md) passaram. O registro histórico confirma o evento em 0x800d82e4, psyqo::GPU::flip, e os registradores da parada no quadro 4502. Os fluxos Code são sintéticos, incluindo Tick 72 com 217 em A e 361 em B. A integração com scheduled usa um trecho sintético. Ainda falta confirmar PC, NPC, INBD e efeito do delay slot na cena real.
