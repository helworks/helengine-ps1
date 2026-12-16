# Harness do PS1

Para iterar no Windows, consulte o [monitor local](ps1-code/iteration/LOCAL.md). Para gravar o caminho até Code e reexecutar com outro binário, use o [servidor MCP do par com menu](ps1-code/menu-route/README.md). O monitor usa a cena direta. A prova completa percorre o menu e lê cada quadro.

O [guia de edição](ps1-code/iteration/CURRENT.md) mostra como recompilar a cena Code e comparar os discos gerados. A [preparação para Windows](ps1-code/iteration/WINDOWS.md) usa os checkouts irmãos `helengine`, `helengine-ps1` e `csharpcodegen` e um projeto Demo Disc separado.

Para experimentar streaming, veja os [perfis de hardware](hardware-profiles/README.md). O controle de velocidade exige o Mednafen e o MCP recompilados com os patches da harness.

O [ensaio de Code sem interface](ps1-code/rerun/README.md#ensaio-sem-interface) mede o resultado de uma alteração em quatro partidas do Demo Disc. O [tracer de GPU](ps1-gpu-trace/README.md) associa palavras enviadas pela CPU e pelo DMA aos despachos do Mednafen. Os testes unitários usam dados sintéticos. O repositório não inclui mídia, firmware, capturas ou dumps de memória.
