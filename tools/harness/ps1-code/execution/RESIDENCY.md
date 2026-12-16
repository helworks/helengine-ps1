# PS1 Code · endereço reutilizado por módulos

O carregador confere o arquivo e o payload antes da segunda passagem. A cópia avança no máximo um setor por vez. A limpeza da BSS avança em fatias de até 2.048 bytes. O provedor valida os inicializadores, chama flushCache, marca o módulo executável e executa a inicialização. Ao liberar, desativa o módulo, zera a arena e limpa o cache. Uma instrução isolada pode coincidir com o membro anterior ou já estar presente enquanto a cópia ainda está em andamento.

## Localização

[residency.py](residency.py) usa o relatório do [extrator de símbolos](../symbols/ps1_symbols.py) de cada build. O coordenador precisa verificar que a faixa de 2.352 bytes por setor corresponde ao disco analisado e que a cópia do CUE e da faixa na geração corresponde às entradas aprovadas. cue_graph é o digest esperado do grafo da mídia, distinto do SHA-256 do BIN. Usar uma partida dedicada a depuração, com o mesmo roteiro até a confirmação.

```python
from residency import locate, observe_loaded

build = report["A"]
w = report["targets"]["A"]
d = locate(call, build=build, witness=w, cue_graph=expected_cue_graph,
           stop=limit, stride=1, buttons=movie)
if d["confirmed"]:
    execution = observe_loaded(call, build=build, witness=w, discovery=d)
```

* A partida começa em F0 parado antes da primeira instrução, sem breakpoint. O argumento stop é inclusivo. Reservar mais um quadro de entrada para a confirmação. O padrão buttons=None mantém o controle solto. Após confirmar, o avanço livre até o breakpoint mantém a última máscara. A sonda não aplica entradas futuras durante esse avanço.
* Em cada observação, comparar o SHA-256 da função completa antes de ler a seção executável que a contém. Conferir todos os opcodes do intervalo de cálculo e o hash integral da seção. A leitura usa ram com deslocamento PC − 0x80000000, até 65.536 bytes por lote, e valida a geração, o quadro e o mesmo par de épocas em todos os lotes daquele ponto. Uma seção idêntica declarada no mesmo endereço em outra imagem é ambígua.
* Com stride=1, firstFrame é a primeira fronteira de quadro observada com esses bytes desde F0. Uma amostragem mais espaçada fornece interval entre o último ponto ausente mais um e o primeiro observado. Uma presença transitória entre amostras pode passar despercebida. Para resolver o primeiro quadro, repetir em nova partida fria com stride=1. Evitar busca binária porque a residência pode ser interrompida.
* Ao encontrar correspondência em F, exigir novo acerto após Step de um quadro até F+1, emitir Pause já congelado e comparar outra leitura da função, da seção e dos registradores. Se a assinatura sumir, confirmed permanece falso. A descoberta não arma breakpoint, mesmo diante de coincidência parcial.
* observe_loaded revalida a geração e o código antes de armar o breakpoint e novamente em cada parada, incluindo entrada, cálculo, passos e endereço de retorno. Se a RAM tiver sido reutilizada, a observação falha. A sessão permanece a cargo do coordenador, inclusive stop e conservação do diário MCP em caso de erro.

**Limites.** Mesmo a seção completa pode aparecer antes da publicação do módulo. A primeira presença observada não marca a primeira execução e não identifica o conteúdo do cache de instruções. Separar esse resultado da prova do cálculo em CPU e do vínculo de a0 ao componente do cenário 6, pelo [estado da cena](../symbols/runtime.py). O controle de Pause redundante aqui cobre apenas registradores e código.

Os sete testes de [test_residency.py](test_residency.py) usam uma seção sintética maior que um lote e metadados históricos. Cobrem cópia parcial, reaproveitamento do endereço entre descoberta e evento, desaparecimento no passo seguinte, ausência, intervalo com troca de entradas, mistura de épocas e identidade ambígua. Passaram junto com os demais testes em Python normal e otimizado. Nenhum endereço da mídia histórica foi adotado para o disco Code.
