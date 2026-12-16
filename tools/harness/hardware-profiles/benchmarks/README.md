# Comparações do módulo Benchmarks

No projeto vizinho `helprojs/demodisc`, o menu em `assets/codebase/menu.authoring/DemoDiscSceneCatalog.cs` carrega seis cenas de `assets/scenes/benchmarks`. Cada cena usa o módulo `Benchmarks`. As referências de build estão em `settings/build_config.json`. A cena `max_objects` pertence ao teste incremental anterior e fica fora deste leitor.

A fonte do formato é `assets/codebase/Benchmarks/BenchmarkSceneComponent.cs`, métodos `TickGraphics` e `TickStorage`. Eles atualizam três textos. Não encontrei um arquivo de resultados exportado por esse componente. O contrato JSON abaixo é novo e externo ao jogo. A integração deve registrar os valores finais de `StateLabel.Text`, `ResultLabel.Text` e `DetailLabel.Text` junto ao relatório da mesma execução. A identificação do lançamento e da mídia deve vir da sessão que produziu os textos. O leitor verifica a consistência desses dados, mas não autentica a origem da transcrição.

## Entrada e execução

Um arquivo JSON UTF-8 por amostra. O campo `hardware` contém o objeto integral de `helworks.hardware/1` validado em [hardware.py](../hardware.py). O exemplo em Python mostra como compor a entrada. Os textos e o contexto são ilustrativos.

```python
run = {
    "schema": "helworks.demodisc-benchmark/1",
    "hardware": report,
    "launch_id": session_launch_id,
    "platform": session_platform,
    "content_sha256": session_content_sha256,
    "scene": "benchmark_cubes",
    "context": {
        "host": "lab-01", "device": "model-A", "renderer": "Vulkan",
        "width": 960, "height": 544, "frame_cap": 60,
        "revision": "revision-do-jogo", "repeated": False,
    },
    "labels": {
        "state": "Done at 256 / 960 x 544",
        "result": "256 objects 40.0 FPS 25.0 ms",
        "detail": "Best at 30 FPS / 256 objects",
    },
}
```

`frame_cap` usa FPS inteiros e zero indica ausência de limite. `repeated` distingue o primeiro ensaio de uma repetição. Para leituras e gravações, inclua `context.storage_source` identificando a origem ou serviço de arquivos. Para gravações inclua também `context.publication` com `first` ou `replace`. Um conjunto misto de arquivos novos e substituídos não deve entrar na comparação. Exemplo de textos de armazenamento com oito blocos de 4 KiB em 8 ms.

```json
{"state":"Verified 8 / 8","result":"8000 us 4000 KiB/s","detail":"8 x 4096 B 1000.0 us / block"}
```

Execute nesta pasta com Python 3.11.

```sh
python -IB compare.py stock.json cpu.json ram.json combined.json
python -B -m unittest discover -s .
python -OB -m unittest discover -s .
```

## Interpretação

- `benchmark_sprites` e `benchmark_cubes` dobram a carga até falhar em 30 FPS ou atingir 256 objetos. O leitor compara FPS e ms apenas com a mesma carga final. O melhor resultado de 256 objetos é um limite inferior. O leitor conserva essa contagem e omite seu delta percentual. O intervalo inclui apresentação e interface.
- `benchmark_read_seq`, `benchmark_read_random`, `benchmark_write_seq` e `benchmark_write_random` usam oito blocos. O tamanho pode diminuir nas leituras. O leitor exige verificação concluída, recalcula a taxa inteira em KiB/s e confere a média arredondada. Consulte `tests/BenchmarkChecks/README.md` no Demo Disc antes de interpretar cache, publicação e persistência.
- A saída `helworks.demodisc-comparison/1` separa os grupos por plataforma, adaptador, build, conteúdo, configuração de fábrica, cena, contexto integral e carga. Dentro de cada grupo, cada digest de perfil mantém suas amostras e medianas independentes. O campo `delta_pct_vs_stock` expressa 100 × (mediana do perfil / mediana stock − 1). Um valor negativo reduz o tempo ou a taxa conforme a métrica. Sem stock compatível ou com denominador zero não há delta. A saída não admite ranking.
- Um par de lançamento e cena admite uma primeira amostra e uma repetição. Para mais repetições, use lançamentos distintos. Uma amostra inválida interrompe a leitura do conjunto. Os testes usam dados sintéticos e não medem desempenho.
