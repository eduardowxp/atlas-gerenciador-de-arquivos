# Desenvolvimento do Atlas

## 2026-12-25 · Codex · Cópia do caminho pelo menu de contexto

- Em atlas.py, o campo de localização preserva a seleção quando o menu assume temporariamente o foco. Antes, o Atlas ocultava o campo antes da ação Copiar e a área de transferência mantinha o texto antigo.
- Em test_atlas.py, o teste de regressão falhou na versão anterior e passou com a correção. Cobre a colagem em outro campo, cópia parcial, Ctrl+V e Esc. Confirmada também a leitura por outro processo com xclip em X11 isolado (Xephyr). O teste offscreen reativa a janela para testar os atalhos separadamente após o fechamento do menu.
- Validação final em 100% e 150% com Qt offscreen. Por escala passaram 104 testes do Atlas e 37 do Silica.

## 2026-12-25 · Codex · Senhas em compactados

- Em archive_dialog.py e atlas.py, diálogo Silica com exibição opcional da senha, nova tentativa, cancelamento e memória por identidade do arquivo até fechar a janela. Em archive_passwords.py e archives.py, leitura via entrada padrão do 7-Zip, fonte conferida por descritor e saída privada com limite de tempo e tamanho. Nenhum caminho interno é extraído pelo utilitário.
- archive_tasks.py, archive_model.py, archive_extract.py, widgets.py, details.py e silica_preview.py integram abertura, cabeçalhos, extração, colagem, detalhes, arraste após desbloqueio e Espaço. Hover não pede senha. A abertura reutiliza o temporário validado para não decodificar o conteúdo duas vezes. Dependência opcional descrita em instalar.sh, README.md e docs/arquivos-compactados.md.
- Em test_archive_ui.py passaram os casos de diálogo, cancelamento sem publicação parcial, nova tentativa, leitura de texto com Espaço, abertura externa simulada, lote ZIP AES e nomes ocultos 7z. RAR sem amostra de validação. A validação anterior à publicação ocupa espaço temporário adicional.
- Validação final com Qt offscreen a 100% e 150%. Por escala passaram 103 testes do Atlas e 37 do Silica. Conferência adicional com diálogo real e Enter na listagem 7z cifrada e na prévia ampliada. Sintaxe do instalador verificada com bash -n.

## 2026-12-25 · Codex · AVIF e imagens grandes

- Em `artwork.py`, a grade local e virtual inclui AVIF. Em `preview_worker.py`, a identificação por assinatura permite reconhecer também AVIF com extensão JPG. A leitura da imagem principal usa libheif e heif-thumbnailer no processo limitado, com saída em memfd. `instalar.sh` verifica o auxiliar opcional. O `README.md` registra limites e dependências.
- Mantidos os tetos de 384 MiB de espaço virtual, 64 MiB de entrada de imagem e 3 s de CPU. Dimensões limitadas a 64 MP, ou 128 MP para JPEG com redução no decodificador. O limite não garante decodificação para todo formato ou combinação de canais.
- Reproduzidos os dois casos locais em modo de leitura. AVIF de 3271 × 2180 com extensão JPG e PNG de 7790 × 4382 geraram saída de grade e prévia. Teste adicional de JPEG de 80 MP produziu prévia de 768 × 614. `test_preview.py` inclui AVIF sintético, entrada truncada e limites de PNG e JPEG.
- Validação em 100% e 150% com Qt offscreen. 101 testes do Atlas e 37 do Silica passaram por escala. Após corrigir a indicação de AVIF na prévia e no cache (silica_preview.py e preview_data.py), os 13 testes de prévia passaram novamente em cada escala. Conferência automatizada da grade e da prévia ampliada com as duas extensões e o PNG de 34,1 MP.

## 2026-12-25 · Codex · Acabamento da lista e validação integrada

- Em `atlas.py`, o tom dos títulos da lateral clara passa a `#354e5b`. Contraste medido de 5,44:1 sobre `#bfced5` no modo opaco. O escuro segue usando `Dark.muted`.
- Em `widgets.py`, as larguras automáticas reservam espaço para a data. Em colunas estreitas, as reticências à esquerda preservam a numeração final de arquivos parecidos. O ajuste manual tem precedência. Painéis muito estreitos mantêm rolagem horizontal.
- Em `test_atlas.py`, cobertura para 730, 780 e 1180 px, ajustes manuais, contraste e as extensões simples e compostas já preservadas pela grade compartilhada.
- Qt offscreen a 100% e 150% em configurações isoladas. Todos os 98 testes do Atlas e 37 do Silica 4 passaram em cada escala. A falha de segmentação intermediária não se repetiu nas três execuções completas seguintes com faulthandler. A causa permanece desconhecida. Observar estabilidade em uso contínuo e confirmar o arraste para aplicativos externos no desktop.
## 2026-12-25 · Codex · Arraste de itens virtuais

- `widgets.py` e `atlas.py` preparam a seleção em uma thread de trabalho. O Qt inicia o arraste de cópia na thread gráfica quando os arquivos estão prontos. O painel mostra uma dica após 150 ms. Soltar antes do início, Esc, sair da origem ou fechar a janela cancela a tarefa. O fechamento aguarda o término sem bloquear eventos.
- `archives.py` e `archive_extract.py` propagam o cancelamento à consulta do catálogo e à pré-verificação. O limite de 256 MiB vale também para os bytes realmente escritos. A preparação deixa de percorrer toda a árvore duas vezes antes de extrair e de reter todos os eventos de progresso. Temporários de operações canceladas são descartados.
- `docs/arquivos-compactados.md` e `test_archive_ui.py` cobrem o novo fluxo. Os três testes focados e a suíte de 97 testes passaram em Qt offscreen na repetição. A primeira execução completa terminou com falha de segmentação sem diagnóstico. Verificar estabilidade nas duas escalas. O destino externo do arraste nativo não foi testado em sessão gráfica real.

## 2026-12-25 · Codex · Primeira tecla da seleção incremental

- Objetivo e decisão. Tirar a normalização de nomes da thread gráfica. Os leitores de pastas grandes e compactados entregam uma tupla na ordem da listagem, descartada junto com ela. Diretórios pequenos seguem sob demanda. Há um custo adicional de CPU e memória durante a listagem, mesmo sem digitação.
- Arquivos. `typeahead.py`, `large_directory.py`, `archive_model.py`, `atlas.py`, `test_atlas.py` e `test_archive_ui.py`.
- Validação. Sete testes de busca e navegação passaram. Com 50 mil arquivos TXT e Qt offscreen, o tratamento da primeira tecla A passou de 145,5 ms em uma amostra para 23,4, 21,6 e 35,2 ms em três aberturas. O tempo exclui a repintura posterior e não garante latência para seleções fragmentadas.
- Continuidade. Verificar cancelamento e limpeza do arraste virtual.

## 2026-12-25 · OpenCode · Seleção incremental pelo nome (typeahead)

### Objetivo
Permitir digitar letras e números com a grade ou a lista em foco para selecionar progressivamente os arquivos cujo nome corresponde ao texto, sem esconder itens, recarregar o modelo ou ler o disco a cada tecla.

### Alterações realizadas
- Novo `typeahead.py`: `normalize()` ignora caixa, acentos e separadores (NFKD, `casefold`, apenas alfanuméricos); `IncrementalSearch` mantém uma pilha de consultas e filtros, restringindo apenas os candidatos anteriores a cada tecla e recuperando o conjunto anterior com Backspace. Separadores só entram durante busca ativa e não iniciam uma busca.
- `atlas.py`: `Pane` cria o controlador e um índice normalizado em memória sob demanda a partir de `LargeFiles.names`, `VirtualFiles.nodes` ou `Files.fileName()` para pastas locais menores. A seleção é aplicada em uma única `QItemSelection` contígua, preservando o item atual quando ainda corresponde, com um único `setCurrentIndex`/`scrollTo`. O índice é invalidado em troca de pasta, mudança de modelo, ordenação, recarga e inserção/remoção/realocação de linhas. Enter abre a correspondência somente se houver item selecionado; Esc limpa a busca e a seleção; Backspace recupera o estado anterior ou encerra; após 1,5 s sem digitação a busca termina mantendo a seleção. O rodapé mostra `Busca: "<texto>" · N de M itens` e preserva o aviso de compactado somente leitura.
- O filtro de eventos do painel intercepta letras, números, Espaço (durante a busca), Backspace, Enter e Esc apenas nas views do painel, ignorando Ctrl/Alt/Meta e encerrando a busca em navegação por setas, Tab, clique ou perda de foco. Cada painel mantém estado independente.
- `silica_preview.py`: durante busca ativa, Espaço e Esc pertencem ao campo de busca e a prévia é cancelada; o hover também é suspenso enquanto o painel está em busca. Fora da busca, Espaço/Esc mantêm o comportamento anterior.
- Sílica 4.0 (`palette.py`, `grid.py`, `README.md`): novos tokens `Dark.match` (`#363636`) e `Dark.match_border` (`#8A8A8A`); `GridDelegate` destaca correspondências com contorno mais claro no escuro e preenchimento azul mais forte no claro. `atlas.py` aplica a propriedade dinâmica `typeahead` às views e ao QSS, mudando apenas a seleção durante a busca e restaurando o estilo normal ao terminar.
- `README.md`: documentados os atalhos e o comportamento da busca incremental.

### Arquivos afetados
- Atlas: novos `typeahead.py` e `test_typeahead.py`; modificados `atlas.py`, `silica_preview.py`, `test_atlas.py`, `test_archive_ui.py`, `test_preview.py`, `README.md`, `DEVELOPMENT.md`.
- Externos ao repositório Git do Atlas: `silica-4.0/silica4/palette.py`, `silica4/grid.py`, `README.md`.
- `AGENTS.md` não foi alterado nem incluído no commit.

### Decisões técnicas
- Índice normalizado em memória construído no primeiro caractere e filtrado incrementalmente sobre os candidatos anteriores, em vez de `QSortFilterProxyModel` ou `keyboardSearch` nativo; evita I/O por tecla e funciona igual em modelos locais, grandes e virtuais.
- A seleção múltipla temporária usa o próprio modelo de seleção do Qt, sem alterar linhas filtradas; o estilo distinto vem de propriedade dinâmica/QSS e do delegate, sem mudar a seleção normal.
- O tempo limite encerra apenas a consulta e o estilo de busca; a seleção resultante permanece e pode ser aberta ou copiada normalmente.

### Testes executados
- `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest -q` no Atlas — 95 testes OK (~32 s).
- Sílica 4.0: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest -q` — 27 testes OK.
- Novos testes cobrem normalização/acentos/separadores, filtragem incremental e Backspace, ausência de resultado e recuperação, Enter/Esc/Backspace, tempo limite, Espaço versus prévia, filtragem de ocultos, pastas grandes (`LargeFiles`), arquivos compactados (`VirtualFiles`), painel ativo na divisão, lista detalhada e cores de seleção em ambos os temas.
- Verificação direta com 50.000 nomes normalizados: consulta de 10 caracteres em ~26 ms; capturas offscreen confirmaram cores distintas de seleção normal e de correspondência nos temas claro e escuro.

### Problemas conhecidos e limitações
- A correspondência é por substring do nome normalizado (sem pontuação/separadores), não por iniciais ou subsequência arbitrária.
- O tempo limite é fixo em 1,5 s e não é configurável na interface.
- O índice cobre apenas os itens visíveis na camada atual (ocultos seguem a preferência do painel); a busca global dentro de compactados continua em Ctrl+F.

## 2026-12-25 · OpenCode · Confirmação de executáveis por conteúdo e miniaturas com +x

### Objetivo
Refinar a detecção de executáveis do Atlas para distinguir permissão de execução de conteúdo executável, sem enfraquecer as garantias de segurança: imagens reais com bit `+x` devem gerar miniatura e abrir como imagens; scripts, binários e sufixos perigosos continuam exigindo confirmação e permanecem sem prévia.

### Alterações realizadas
- `atlas.py`: novas funções `inert_mime`, `risky_executable_path` e `risky_executable_entry`. A confirmação agora considera sufixos perigosos (`DANGEROUS_SUFFIXES`), tipo MIME por conteúdo (`QMimeDatabase.MatchContent` para caminhos reais e `mimeTypeForData` para o início de entradas virtuais) e só alerta para `+x` quando o arquivo não é um tipo inerte reconhecido (`image/*`, `audio/*`, `video/*` ou PDF). Em caso de erro ao consultar o tipo, mantém a confirmação por segurança.
- `preview_worker.py`: o bit `+x` deixa de bloquear miniaturas dos tipos inertes `photo`, `video`, `music` e `pdf`, que continuam restritos às assinaturas e formatos aceitos pelo leitor isolado; scripts, binários e demais tipos executáveis seguem sem prévia. Conteúdo executável disfarçado de imagem ou vídeo continua rejeitado sem executar o marcador.
- `README.md` e `docs/arquivos-compactados.md`: documentada a decisão por conteúdo/MIME e o comportamento de imagens com bit de execução.

### Arquivos afetados
- `atlas.py`, `file_safety.py`, `silica_preview.py`, `preview_worker.py`, `test_atlas.py`, `test_preview.py`, `test_archive_ui.py`, `README.md`, `docs/arquivos-compactados.md`, `DEVELOPMENT.md`.
- `AGENTS.md` não foi alterado.

### Testes executados
- `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest -q` — 85 testes OK.
- Novos testes: imagem PNG 0755 gera miniatura e abre sem confirmação; script com shebang `+x`, ELF renomeado `.jpg` com `+x` e `.desktop` continuam pedindo confirmação; script e ELF disfarçados de imagem não geram miniatura nem executam marcador; imagem com `+x` dentro de ZIP abre via temporário `0600` sem confirmação, enquanto script e ELF no ZIP continuam confirmando.
- Verificação direta nos wallpapers reais (somente leitura, sem alterar arquivos): `3-sunset-scenery-minimalist.jpg` e `02-outono-xp.jpg` agora geram miniatura; `photo-1493514789931-586cb221d7a7.jpg` (AVIF com extensão `.jpg`) e `17-wallpaper.png` (acima de 32 MP) permanecem sem miniatura pelos limites conhecidos do leitor.

### Correção complementar: Silica Preview
- O `silica_preview.py` ainda bloqueava qualquer arquivo com `+x` antes de consultar o tipo, exibindo “Executável · somente informações” para as imagens do segundo HD. A regra foi alinhada: o bit `+x` só bloqueia a prévia flutuante quando o conteúdo/sufixo é realmente executável; imagens com `+x` voltam a exibir a prévia ampliada.
- As funções de classificação foram movidas de `atlas.py` para o novo módulo `file_safety.py`, compartilhado por `atlas.py` e `silica_preview.py`. Novo teste de interface garante prévia de imagem `0755` e mantém arquivo de texto `+x` como somente informações. Suíte completa: 85 testes OK.

### Correção complementar: vídeos e demais mídias com +x
- Os vídeos da pasta `Gravacoes` no segundo HD têm permissão `0755`, e o `preview_worker.py` ainda bloqueava qualquer tipo diferente de `photo` quando havia bit `+x`. A regra foi alinhada à classificação de `file_safety.py`: mídia (`photo`, `video`, `music`) e PDF com `+x` podem gerar miniatura/prévia, mantendo validação de assinatura, formatos restritos, seccomp, limites e timeout do leitor isolado; binário disfarçado de `.mp4` não chega ao decodificador.
- Testes adicionados para vídeo AVI `0755` no leitor isolado e na grade, além de ELF renomeado `.mp4`. Verificação somente leitura nos três MP4 reais de `Gravacoes` confirmou miniaturas geradas. Suíte completa: 86 testes OK.

### Decisões técnicas e riscos
- A confirmação continua conservadora: qualquer erro de leitura do tipo, conteúdo desconhecido com `+x` ou sufixo perigoso mantém o diálogo. A lista de tipos inertes é intencionalmente restrita a mídia e PDF.
- Entradas virtuais são verificadas pelo início do fluxo (8 KiB) antes da preparação; a cópia temporária continua sempre `0600` e sem bits de execução.
- Permanecem como limitações conhecidas: AVIF não suportado pelo Pillow do sistema e imagens acima de 32 megapixels recusadas pelo leitor isolado.

## 2026-12-24/25 · OpenCode · Modo escuro monocromático oficial

### Objetivo
Experimentar um modo escuro monocromático no Sílica 4.0 e validá-lo no Atlas, sem alterar o modo claro nem funcionalidades. O tema permanece experimental até aprovação explícita; só então será registrado como modo escuro oficial.

### Alterações realizadas
- Em `/media/andb/dados/0projetos/estetica1/silica-4.0/silica4/palette.py`, as cores do modo escuro foram centralizadas em `Dark`, com `MonoDark` (experimento) e `LegacyDark` (valores anteriores) selecionados por `EXPERIMENTAL_DARK`. A paleta experimental usa `#080808`, `#101010`, `#161616`, `#202020`, `#2B2B2B`, `#292929`, `#E5E5E5` e `#969696`, além de cinzas derivados e cores semânticas para erro, alerta, confirmação e perigo.
- `silica4/__init__.py`, `components.py`, `surface.py`, `grid.py`, `motion.py`, `controls.py`, `glass.py`, `fileicons.py` e `vault.py` passaram a consumir os tokens do tema escuro em estilos, superfícies, reflexos, foco, seleção, menus, ícones e estados. Ardósia e Grafite no escuro são neutros; Malva e Verde continuam disponíveis como cores de destaque escolhidas pelo usuário. O modo claro mantém os valores e caminhos anteriores.
- No Atlas, `atlas.py`, `artwork.py` e `widgets.py` usam os novos tokens do Sílica apenas nos ramos escuros (texto secundário, bordas, fundo de seleção, zebra da lista detalhada e ícones de símbolo), eliminando cinzas azulados residuais.

### Arquivos afetados
- Externos ao repositório do Atlas: `silica-4.0/silica4/palette.py`, `__init__.py`, `components.py`, `surface.py`, `grid.py`, `motion.py`, `controls.py`, `glass.py`, `fileicons.py`, `vault.py`. O diretório do Sílica não é um repositório Git; a reversão do experimento pode ser feita com `EXPERIMENTAL_DARK = False` em `palette.py` ou restaurando a paleta anterior.
- Atlas: `atlas.py`, `artwork.py`, `widgets.py`, `DEVELOPMENT.md`.
- `AGENTS.md` não foi alterado por esta etapa.

### Testes executados
- Sílica 4.0: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest -q` — 27 testes OK.
- Atlas: `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest -q` — 82 testes OK.
- Capturas offscreen do Sílica (serviços, formulário, aparência, arquivos) e do Atlas (grade, menu, confirmação) conferidas visualmente; contraste calculado: texto principal ≥14:1 sobre superfícies, texto secundário ≥6:1, cores semânticas ≥9:1 sobre `#161616`, botão primário ≥7:1.

### Ajuste visual após teste em wallpapers escuros
- Contorno externo da janela mais visível: novos tokens `Dark.outline` (`#484848`) e `Dark.outline_dim` (`#323232`) no gradiente do vidro, com traço de 1,25 px apenas no modo escuro.
- Painel principal ajustado de `#161616` para `#121212`; menus, diálogos e controles elevados usam `Dark.elevated` (`#161616`) para manter a hierarquia.
- Sombra externa do modo escuro refeita em 20 faixas graduais sobrepostas, com queda suave de opacidade e deslocamento inferior discreto, preservando os cantos transparentes e a geometria da janela.
- Validação adicional por composição offscreen sobre fundos escuro, médio e claro; alfa da sombra varia suavemente de 1 a 63 até a borda. Testes: Sílica 27 OK, Atlas 82 OK.

### Promoção a modo escuro oficial (2026-12-25)
- Após aprovação explícita do usuário, o experimento foi promovido a modo escuro oficial do Sílica 4.0: `silica4/palette.py` agora expõe diretamente a classe `Dark` monocromática, sem `EXPERIMENTAL_DARK`, `MonoDark` ou `LegacyDark`; `components.py` usa os valores neutros de Ardósia e Grafite diretamente.
- O `README.md` do Sílica 4.0 foi atualizado com a paleta escura oficial, os tokens de contorno/sombra e a orientação das placas de ícones.
- O modo claro permanece inalterado. Testes executados após a promoção: Sílica 27 OK; Atlas 82 OK.

## 2026-12-24 · OpenCode

### Objetivo
Implementar navegação e extração segura de arquivos compactados como pastas virtuais, somente leitura, com suporte a ZIP, TAR/TAR.GZ/TAR.XZ/TAR.BZ2, 7Z e RAR, integração à interface, testes e documentação.

### Etapas concluídas

#### 1–2. Camada virtual, leitura e extração segura (núcleo) · commit `52b7ec5`
- `vfs.py`: `VirtualPath` distingue locais virtuais de `pathlib.Path`, registra provedores por esquema e converte caminhos virtuais de/para a barra de endereços (`fonte.zip!/camada/interno`). Inclui MIME próprio para arraste/colagem, `open_location`, `parent_location`, `real_directory` e limpeza de provedores.
- `archives.py`:
  - detecção por assinatura de conteúdo (não apenas extensão), preservando contêineres de documentos (DOCX, ODF, EPUB, APK etc.) para os aplicativos padrão;
  - backend ZIP/TAR pela biblioteca padrão, com identidade própria para entradas duplicadas e nomes normalizados/seguros;
  - backend 7Z/RAR via `libarchive.so.13` com `ctypes`, carregado sob demanda e com mensagem clara quando ausente;
  - catálogo em árvore com limite de entradas/profundidade, proteção contra Zip Slip, caminhos absolutos, letras de unidade e NUL;
  - cache por identidade do arquivo (dispositivo, inode, tamanho, mtime/ctime), invalidado quando o original muda ou por `invalidate()`;
  - leitura em fluxo por blocos, limites de tamanho/descompressão e teto de descompressão ao listar TAR comprimido;
  - compactados aninhados materializados em diretório temporário privado (0700/0600), com limpeza no encerramento e de diretórios antigos;
  - propriedades sem extração completa (tamanho original, compactado e taxa quando disponível);
  - `ArchiveProvider` com `listdir`/`listdir_force`/`index`/`inspect`/`entry_format`/`nested_location`/`extract_to_temp`/`open_stream`/`cleanup`.
- `archive_extract.py`: extração seletiva ou total com descritores de diretório e `O_NOFOLLOW`, publicação atômica sem sobrescrita (`renameat2` com `RENAME_NOREPLACE`/`RENAME_EXCHANGE`), conflitos (substituir/manter ambos/mesclar/ignorar), progresso e cancelamento, orçamento total e pré-verificação de espaço; links simbólicos/arquivos especiais são ignorados com aviso e nunca criados; permissões de execução não são preservadas.

#### 3–5. Interface, busca, prévia e formatos adicionais
- `archive_model.py`: `VirtualFiles` carrega diretórios em `QThreadPool`, atualiza por observador com atraso, ordena pastas primeiro com ordenação natural, respeita ocultos, fornece `node`/`location`/`fileInfo`/`by_path` e miniaturas virtuais via cache de prévias.
- `atlas.py`: `Pane` alterna entre `Files`, `LargeFiles` e `VirtualFiles`; histórico, abas, divisão, barra de endereços e retorno ao diretório real aceitam locais mistos. Duplo clique reconhece compactados por `vfs.open_location`, abre camadas aninhadas e arquivos externos por cópia temporária segura com confirmação para executáveis. Ações de escrita são bloqueadas com mensagens em português. Menu e opções virtuais oferecem apenas ações compatíveis. Extração selecionada/total, cópia/colagem virtual, arraste, detalhes, busca (Ctrl+F), atualização (F5) e falhas de leitura com reversão de histórico foram integrados.
- `archive_tasks.py`: threads `ArchiveExtract` e `ArchivePrepare` para extração com conflitos/cancelamento e preparação/abertura segura sem bloquear a interface.
- `archive_search.py`: pesquisa por nome/pasta na camada atual em segundo plano, com limite de 1.000 resultados e seleção/navegação pelo item escolhido.
- `silica_preview.py`: prévia de arquivos virtuais com extração temporária limitada, remoção imediata e chave de cache por identidade do compactado/camada/item/tamanho/modificação.
- `artwork.py`: miniaturas da grade para itens virtuais (imagens/PDF/vídeos até 64 MiB) extraem temporariamente o item e usam o mesmo leitor isolado; temporários removidos ao final.
- `details.py`: propriedades de item, pasta e seleção virtual com tamanhos, taxa, tipo, permissões, vínculo, senha e contagem de entradas inseguras ignoradas.
- `widgets.py`: destino inicial real para extração, arraste/colagem de seleções virtuais, recusa de soltar em painel virtual e bloqueio de links no destino.

#### 6. Endurecimento, testes e documentação
- Limites de descompressão aplicados também na detecção e listagem; verificação de identidade do compactado durante extração; defesa contra links no destino coberta por teste.
- Escapes de `!/` e barras invertidas na barra de endereços corrigidos, preservando caminhos reais existentes com `!`.
- Testes formais de interface adicionados em `test_archive_ui.py`; novos testes de núcleo para compactado alterado durante extração e ataque de links no destino.
- Documentação criada em `docs/arquivos-compactados.md` e resumida no `README.md`.

### Decisões técnicas
- Locais reais continuam sendo `pathlib.Path`; locais virtuais são `VirtualPath`, evitando confundir caminhos de arquivos compactados com caminhos do sistema.
- O núcleo (`vfs.py`, `archives.py`, `archive_extract.py`) não importa Qt, permitindo testes diretos e reutilização por futuros provedores (SFTP, ISO, remotos).
- O formato é validado pelo conteúdo; extensões conhecidas de documentos que usam ZIP não abrem automaticamente como arquivo compactado.
- O diretório temporário privativo usa `XDG_RUNTIME_DIR/atlas-archives` quando disponível, com fallback para o diretório temporário do sistema.
- A interface usa `vfs.provider_for` para listagem, busca, inspeção, preparação e extração virtual, mantendo o código específico de compactados concentrado no provedor e nos módulos de apoio.
- O arraste virtual é materializado de forma síncrona para preservar o contrato existente de `QDrag.exec`, com teto de 256 MiB e mensagem orientando extrair seleções maiores.
- Senhas não são solicitadas: entradas criptografadas são identificadas e recusadas com mensagem clara.

### Arquivos afetados
- Novos: `vfs.py`, `archives.py`, `archive_extract.py`, `archive_model.py`, `archive_tasks.py`, `archive_search.py`, `test_archives.py`, `test_archive_ui.py`, `docs/arquivos-compactados.md`, `DEVELOPMENT.md`.
- Modificados: `atlas.py`, `artwork.py`, `details.py`, `silica_preview.py`, `widgets.py`, `README.md`.
- Não modificado por esta tarefa (alteração pré-existente preservada): `AGENTS.md`.

### Testes executados
- `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest -q` — 82 testes OK (~25 s), incluindo 12 testes de núcleo, 8 de interface de compactados e a suíte de regressão existente.

### Problemas conhecidos, riscos e limitações
- Sem suporte a escrita/edição dentro de compactados, por decisão de projeto.
- Sem diálogo de senha; apenas detecção e aviso.
- Amostra RAR não foi gerada/validada localmente; o backend usa libarchive com RAR5 quando presente no sistema.
- Previews/miniaturas virtuais extraem temporariamente o item completo antes de ler (com limite de tamanho); não há leitura parcial de imagem/PDF/vídeo.
- Alguns formatos externos podem omitir tamanho compactado por entrada, exibindo taxa como indisponível.
- Arraste virtual bloqueia a interface durante a cópia temporária da seleção (limitada a 256 MiB).

### Próximos passos sugeridos
- Validar RAR com amostras reais em máquina com libarchive completo.
- Avaliar suporte opcional a senha e leitura parcial de mídias grandes em prévias virtuais.
- Considerar materialização assíncrona do arraste mantendo compatibilidade com o teste/contrato de `QDrag`.
