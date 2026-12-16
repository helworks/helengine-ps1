# PS1 Code com hashes internos

O método de leitura `psx_dense` atende o socket autenticado do adaptador Mednafen Linux 1.32.1 do EmuCap `36f5284`, com as alterações de `warmcd`. A integração é direta. Não há operação MCP `code_rerun` nesta prova.

## Construção

No WSL, use a raiz de `helengine-ps1` como diretório de trabalho. Defina `HELWORKS_SWEET_TEMP` com o caminho absoluto WSL de uma reserva própria verificada. A variável `WARM_BUILD` deve apontar para a árvore já configurada de warmcd, contendo `core/src` com os objetos compilados, `core/include`, `deps`, `libs` e `warmcd.log` com a linha de link do g++. A variável `WARM_META` identifica o recibo original `mednafen.emucap-build.json`.

```sh
bash tools/harness/ps1-code/dense-native/build.sh "$WARM_BUILD" "$WARM_META"
```

O script confere a fonte e o pin de origem, aplica `driver.patch` em memória, cria uma pasta nova `dense` na reserva e usa uma cópia de `libmdfnsdl.a`. Substitui somente o objeto do adaptador. O identificador experimental deriva de SHA-256 sobre o domínio `psx_dense-v1` terminado em zero e os bytes dos três hashes de warmcd (patchset), emucap.cpp modificado e dense.hpp, nessa ordem. O script grava o executável e o recibo na pasta nova. O teste C++ compara três imagens sintéticas e cinco regiões com hashes Python independentes. A fonte de referência permanece intacta.

## Contrato

Use `Guest.call('psx_dense')` sem parâmetros em uma parada de quadro. O método devolve `frame`, `state`, `boundary` com geração, épocas e relógio, `windows` em ordem de Timeline, `memory_bytes`, `memory_sha256` e `image`. A imagem é nula em F0. Nos quadros seguintes inclui largura, altura e SHA-256 do RGB24 interno, após recorte e preenchimento das linhas curtas com preto, conforme `src/video/png.cpp`. Não há PNG, captura de desktop ou leitura de janela. Cada janela é lida em blocos de até 64 KiB usando a API do depurador. A memória inteira é relida em cada chamada. O método recusa uma parada de instrução e, após carregar estado, exige novo quadro para obter pixels.

## Ensaio do Demo Disc

Em 16/12/2026, o [par histórico](replay-01.json) repetiu os 901 estados e os 900 hashes RGB de cada versão nas duas partidas frias. A primeira diferença apareceu na RAM em F496. Os registradores divergiram em F830, a VRAM em F833 e os pixels em F835. O scratchpad, o firmware e a memória de áudio coincidiram em todos os quadros. Em F900 ambas as versões atingiram Tick 37. O resultado foi 112 com ganho 3 e 186 com ganho 5.

O resumo omite os identificadores das partidas. A coleta original verificou a máscara neutra em cada quadro e gravou os botões lidos. A versão atual de `read_frame` grava também a máscara aplicada e a lida, o que muda o hash do arquivo de observações.

A execução exige autorização para quatro partidas locais. A partir da mesma raiz no WSL, use uma pasta de saída nova. A variável `PAIR` identifica o par histórico com `preflight.json` e `disc-A`, `disc-B`. O diretório `RUNTIME` deve incluir as dependências SDL e libpulsecommon. O controle em `local_guest.py` exige SDL dummy, saída de som desativada e socket local autenticado.

```sh
python3 -B tools/harness/ps1-code/iteration/dense_replay.py \
  --binary "$DENSE/mednafen" --firmware "$OPENBIOS" --runtime "$RUNTIME" \
  --pair "$PAIR" --out "$DENSE/replay-01"
```

O ensaio usa a cena direta e entradas neutras, registra F0 a F900 e compara as quatro partidas com `frame_scan.compare`. A RAM em F900 é relida e vinculada aos símbolos e textos do HUD. Os arquivos guardam hashes, observações e recibos, sem imagens ou cópias de memória. A comparação verifica repetição e primeira divergência entre variantes. Não abrange navegação pelo menu, execução via servidor ou qualificação pública.
