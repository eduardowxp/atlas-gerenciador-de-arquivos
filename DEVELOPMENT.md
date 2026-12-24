# Desenvolvimento do Atlas

## 2026-12-24 · OpenCode

### Objetivo
Implementar navegação e extração segura de arquivos compactados como pastas virtuais, somente leitura, com suporte a ZIP, TAR/TAR.GZ/TAR.XZ/TAR.BZ2, 7Z e RAR, integração à interface, testes e documentação.

### Etapas concluídas

#### Camada virtual, leitura e extração segura (núcleo)
- Criada a camada independente de Qt `vfs.py`: `VirtualPath` distingue locais virtuais de `pathlib.Path`, registra provedores por esquema e converte caminhos virtuais de/para a barra de endereços (`fonte.zip!/camada/interno`).
- Criado `archives.py`:
  - detecção por assinatura de conteúdo (não apenas extensão), preservando contêineres de documentos (DOCX, ODF, EPUB, APK etc.) para os aplicativos padrão;
  - backend ZIP/TAR pela biblioteca padrão, com identidade própria para entradas duplicadas e nomes normalizados/seguros;
  - backend 7Z/RAR via `libarchive.so.13` com `ctypes`, carregado sob demanda e com mensagem clara quando ausente;
  - catálogo em árvore com limite de entradas/profundidade, proteção contra Zip Slip, caminhos absolutos, letras de unidade e NUL;
  - cache por identidade do arquivo (dispositivo, inode, tamanho, mtime/ctime), invalidado quando o original muda ou por `invalidate()`;
  - leitura em fluxo por blocos, limites de tamanho/descompressão e teto de descompressão ao listar TAR comprimido;
  - arquivos compactados aninhados materializados em diretório temporário privado (0700/0600), com limpeza no encerramento e de diretórios antigos;
  - propriedades sem extração completa (tamanho original, compactado e taxa quando disponível).
- Criado `archive_extract.py`: extração seletiva ou total com descritores de diretório e `O_NOFOLLOW`, publicação atômica sem sobrescrita (`renameat2` com `RENAME_NOREPLACE`/`RENAME_EXCHANGE`), tratamento de conflitos (substituir/mesclar/manter ambos/ignorar), progresso e cancelamento, orçamento total e pré-verificação de espaço; links simbólicos/arquivos especiais são ignorados com aviso e nunca criados; permissões de execução não são preservadas.

### Decisões técnicas
- Locais reais continuam sendo `pathlib.Path`; locais virtuais são `VirtualPath`, evitando confundir caminhos de arquivos compactados com caminhos do sistema.
- O núcleo não importa Qt, permitindo testes diretos e reutilização por futuros provedores (SFTP, ISO, remotos).
- O formato é validado pelo conteúdo; extensões conhecidas de documentos que usam ZIP não abrem automaticamente como arquivo compactado.
- O diretório temporário privativo usa `XDG_RUNTIME_DIR/atlas-archives` quando disponível, com fallback para o diretório temporário do sistema.

### Arquivos afetados
- `vfs.py` (novo)
- `archives.py` (novo)
- `archive_extract.py` (novo)
- `test_archives.py` (novo)
- `DEVELOPMENT.md` (novo)

### Testes executados
- `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest -v test_archives` — 11 testes OK.

### Pendências e próximos passos
- Integrar modelo virtual `archive_model.py` à navegação do `Pane`/`Atlas`.
- Extração, abertura externa segura, cópia/colagem, arraste, detalhes, prévia e pesquisa na interface.
- Testes de interface, documentação em `docs/arquivos-compactados.md` e validação completa da suíte.
