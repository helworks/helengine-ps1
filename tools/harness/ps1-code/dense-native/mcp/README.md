# Transporte MCP experimental para psx_dense

A fonte de entrada é a árvore Linux EmuCap 36f5284b0d3001297bb8c6800f0dd346c42e249f com o suporte a perfis de hardware já aplicado, na variante warmcd. O patch pressupõe os arquivos `src/launch/psx_profile.rs`, `contracts/catalog.json` e a implementação existente de Timeline. A árvore de referência ff472032 não contém essa implementação.

Na raiz de helengine-ps1 no WSL, use uma reserva própria verificada em `HELWORKS_SWEET_TEMP`, o compilador local em `PATH` e o cache offline em `CARGO_HOME`. A verificação usou Rust 1.95.0. Execute `bash tools/harness/ps1-code/dense-native/mcp/build.sh "$WARMCD"` com a origem absoluta. O script prepara uma cópia em `mcp-dense`, compila em `mcp-dense-target` e executa somente testes Rust. O executável fica em `mcp-dense-target/debug/emucap-mcp`. Uma exportação de fontes sem metadados Git informa `server_build=unknown-dirty`. Ancore a execução no SHA-256 do arquivo local.

## Contrato

Use o servidor MCP real com `MEDNAFEN_BIN` apontando para o Mednafen dense e seu recibo adjacente. `EMUCAP_REPO_ROOT` precisa dos marcadores originais `adapters/{mesen2,mednafen,mame-pc98}/launch.sh`. A pasta privada de sessões deve honrar permissões Unix 0700. A montagem padrão de volumes Windows no WSL pode apresentar 0777. A checagem de privacidade continua ativa.

O ensaio exige PSX, início congelado, sem perfil de hardware, som desativado e sem exibição. O adaptador denso usa SDL dummy para áudio e vídeo, `-sound 0`, vídeo softfb e `-psx.bios_sanity 0` para o OpenBIOS de ensaio. Confira o hash do firmware no controlador antes de iniciar. O recibo nativo é validado pelo lançador, inclusive o SHA-256 do arquivo. A rota exige que a identidade recebida no handshake tenha os hashes exatos de binário e patchset desta variante.

1. Consulte `status` completo e verifique a geração e o contrato validado.
2. Solicite `debug` com `{"operation":"describe"}`. Prossiga somente se `operations.psx_dense` existir.
3. Com a sessão congelada em limite de quadro, solicite `debug` com `{"operation":"psx_dense","arguments":{},"known_capability_revision":"..."}`, usando a revisão devolvida em `capability_revision`. Refaça a descoberta quando a geração ou revisão mudar.

O retorno é o recibo nativo documentado em [dense-native](../README.md). A validação cobre os cinco intervalos do perfil de 2 MiB, o digest combinado, a geração, as épocas, o quadro e o formato de imagem. A operação não avança o jogo. F0 não tem pixels.

## Replay

`timeline_start`, `timeline_advance`, `timeline_seek` e `timeline_end` continuam condicionados à capacidade composta do backend. O avanço aceita uma sequência `movie` ou `frames` e `buttons`. Com vários quadros por chamada, só o último quadro e os checkpoints têm garantia de digest de memória completo. Para observar cada quadro, use avanço unitário e leia `get_state` e `psx_dense` na mesma parada. O digest interno da Timeline continua usando os lotes de memória existentes. Após um restore sem novo quadro, a leitura RGB densa pode ser recusada. Nunca substitua pixels por hashes de VRAM nem transporte checkpoints entre variantes. A rota não anuncia `code_rerun` ou qualificação.
