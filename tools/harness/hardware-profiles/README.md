# Perfis de hardware para PS1

Dentro desta pasta, gere o plano para comparar leitura em velocidade original e em 4× mantendo CPU, RAM, busca e cartão iguais.

```sh
python hardware.py plan ps1 --cpu 100 --ram 2 --cd-read 4
```

Use `--cd-seek` para testar acesso aleatório e `--card-read` e `--card-write` para o cartão. Cada opção aceita valores de 1 a 16. O plano combina os perfis de I/O com os controles de CPU e RAM solicitados. Ele não inicia o emulador.

O [guia de integração](ps1/README.md) descreve a compilação, a confirmação dos fatores ativos e os limites do experimento. Os patches compartilhados da pasta `dolphin` são dependências da camada de lançamento. O comparador de [benchmarks](benchmarks/README.md) agrupa os resultados pela identidade do perfil e da mídia.

Para conferir o plano e a validação das respostas sem acesso a um console, use `python -B -m unittest discover -s .` e `python -B -m unittest discover -s benchmarks` com os diretórios temporários apontando para uma pasta de teste reservada.
