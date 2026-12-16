# Perfis de hardware para PS1

Para comparar a configuração original com 256 MiB de RAM e emissão de instruções a 8000%, gere os quatro controles de CPU e memória. O perfil exige as versões modificadas do Mednafen e do EmuCap.

```sh
python hardware.py plan ps1 --cpu 8000 --ram 256
python hardware.py plan ps1 --cpu 8000 --gpu 8000 --ram 256 --cd-read 16
```

O segundo comando adiciona controles independentes de GPU e leitura, gerando 16 combinações. O percentual da CPU afeta a emissão de instruções do R3000A. O percentual da GPU afeta o tempo de desenho. O jogo pode usar a [área alta de streaming](ps1/guest/) para dados acessados pela CPU. O DMA continua com seus limites originais. O [tracer](../ps1-gpu-trace/README.md) permite inspecionar cada despacho de desenho.

Dentro desta pasta, gere o plano para comparar leitura em velocidade original e em 4× mantendo CPU, RAM, busca e cartão iguais.

```sh
python hardware.py plan ps1 --cpu 100 --ram 2 --cd-read 4
```

Use `--cd-seek` para testar acesso aleatório e `--card-read` e `--card-write` para o cartão. Cada opção aceita valores de 1 a 16. O plano combina os perfis de I/O com os controles de CPU e RAM solicitados. Ele não inicia o emulador.

O [guia de integração](ps1/README.md) descreve a compilação, a confirmação dos fatores ativos e os limites do experimento. Os patches compartilhados da pasta `dolphin` são dependências da camada de lançamento. O comparador de [benchmarks](benchmarks/README.md) agrupa os resultados pela identidade do perfil e da mídia.

Para conferir o plano e a validação das respostas sem acesso a um console, use `python -B -m unittest discover -s .` e `python -B -m unittest discover -s benchmarks` com os diretórios temporários apontando para uma pasta de teste reservada.
