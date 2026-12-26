# Arquivos compactados no Atlas

O Atlas navega por arquivos compactados como pastas virtuais somente leitura, sem extrair todo o conteúdo para listar. O recurso faz parte da interface normal: abas, divisão de painéis, histórico, barra de endereços, busca, detalhes, prévia e área de transferência continuam funcionando.

## Formatos e dependências

- **ZIP** e **TAR**, incluindo **TAR.GZ**, **TAR.XZ** e **TAR.BZ2**: biblioteca padrão do Python.
- **7Z** e **RAR** (inclusive RAR5 quando a biblioteca do sistema oferece suporte): `libarchive.so.13` via `ctypes`, carregada sob demanda. Se ela não estiver disponível, o Atlas informa que o suporte a 7Z/RAR requer a biblioteca e volta ao diretório real de origem.
- O formato é identificado pelo conteúdo, não apenas pela extensão. Contêineres que também são ZIP, como DOCX, XLSX, ODT, EPUB, APK, JAR e WHL, continuam abrindo nos aplicativos padrão. Uma extensão conhecida com conteúdo inválido é tratada como arquivo corrompido ao ser aberta como compactado.

## Navegação virtual

- Abra um arquivo compactado com duplo clique ou Enter. O conteúdo aparece como uma pasta virtual; a barra de endereços usa o formato `caminho/do/arquivo.zip!/pasta/item` e a interface indica **Arquivo compactado · somente leitura**.
- Voltar, avançar, subir, abas, divisão de painéis e endereço digitado aceitam tanto caminhos reais quanto virtuais. Subir a partir da raiz do compactado (Alt+↑) volta ao diretório real que contém o arquivo.
- Dentro de um compactado é possível entrar em pastas e abrir compactados aninhados. As camadas internas são materializadas sob demanda em um diretório temporário privado (`0700`, arquivos `0600`) e removidas ao fechar o Atlas. Entradas muito grandes ou com taxa de descompressão suspeita são recusadas com mensagem clara.
- A listagem usa o catálogo de metadados em segundo plano. Pastas vazias, nomes Unicode, nomes com `!` ou barra invertida, entradas duplicadas e milhares de itens são suportados. Duplicados recebem nomes determinísticos como `dup (2).txt`; nomes com `../`, caminho absoluto, letra de unidade, NUL ou profundidade excessiva são ignorados e contados nas propriedades.
- Links simbólicos, links rígidos e arquivos especiais aparecem como itens não abertos e nunca são seguidos, criados ou extraídos.
- Um observador (F5 também força a leitura) recarrega a pasta quando o compactado muda. Se o arquivo for removido ou alterado de modo incompatível durante a navegação, o Atlas avisa e retorna ao diretório real, descartando o histórico virtual inválido.

## Ações somente leitura

Dentro de um compactado, criar pasta, renomear, excluir, mover, colar, favoritar e alterar cores ficam indisponíveis ou exibem uma mensagem explicativa. O menu de contexto oferece apenas ações compatíveis: abrir, abrir em aba/painel, copiar, extrair seleção, extrair todo o arquivo compactado, detalhes, mostrar ocultos, pesquisar e atualizar.

- **Copiar / colar**: Ctrl+C em uma seleção virtual guarda caminhos virtuais em um formato próprio do Atlas. Ctrl+V em uma pasta real extrai a seleção para lá. Colar em um painel virtual é recusado.
- **Extrair seleção…** e **Extrair todo o arquivo compactado…** pedem uma pasta real de destino, com progresso e botão de cancelamento no rodapé. Itens já concluídos permanecem no destino após o cancelamento.
- **Conflitos** seguem o mesmo diálogo do restante do Atlas: substituir, manter ambos (`nome (cópia).txt`), mesclar pastas ou ignorar, com opção de aplicar a decisão aos conflitos do mesmo tipo. A publicação é atômica e não sobrescreve sem decisão explícita; o arquivo de origem continua intacto.
- **Arrastar** uma seleção virtual para outra pasta ou painel real prepara cópias temporárias privadas em segundo plano e extrai ao soltar. Mantenha o botão do mouse pressionado até o arraste começar. Esc, soltar antes da hora ou trocar de pasta cancela a preparação. O limite para arrastar é 256 MiB; seleções maiores devem usar Extrair seleção. Soltar dentro de um painel virtual é recusado.
- **Abrir externamente** um arquivo virtual o extrai para uma cópia temporária privada sem bits de execução e entrega o caminho ao aplicativo padrão. Compactados aninhados são abertos como nova camada virtual. Executáveis reais (conteúdo executável ou extensões perigosas como `.desktop`, `.sh`, `.appimage`, `.exe`, `.bat`, `.run`) pedem confirmação antes; imagens, áudio, vídeo e PDF com bit de execução não pedem confirmação. O Atlas nunca executa o conteúdo diretamente.
- **Pesquisar no arquivo compactado (Ctrl+F)** percorre nomes e pastas da camada atual em segundo plano. O resultado mostra o caminho interno, tamanho e tipo; escolher um item seleciona o arquivo na pasta correspondente e escolher uma pasta navega até ela. A lista exibe no máximo 1.000 resultados e pede para refinar a busca quando necessário.
- **Detalhes (Alt+Enter)** mostram tamanho original e compactado, taxa de compressão quando fornecida pelo formato, tipo, modificação, permissões, proteção por senha, vínculo e avisos de entradas ignoradas, para um item, uma pasta ou uma seleção.
- **Prévia**: o Silica Preview e as miniaturas da grade funcionam em arquivos virtuais compatíveis (imagens, PDF, vídeo, texto e código, entre outros), com limites próprios de tamanho; cada item é extraído para um temporário privado e removido depois. Pastas, links, executáveis reais, itens protegidos no hover e formatos incompatíveis ficam com ícone e informações básicas.

## Segurança e limites

- Detecção pelo conteúdo e leitura em fluxo; a listagem não busca os dados dos arquivos. TAR comprimido tem teto de descompressão durante a varredura.
- Limites padrão: até 200.000 entradas, nomes de até 4.096 bytes, 128 componentes de caminho, 2 GiB por entrada extraída, 8 GiB por operação de extração e 1 GiB para compactados aninhados. Entradas com mais de 16 MiB e proporção original/compactado acima de 1000:1 são tratadas como possível bomba de descompressão.
- Antes de extrair, o Atlas confere o tamanho total, o espaço livre no destino e a identidade do compactado. Durante a extração, a origem é conferida periodicamente; se o arquivo mudar ou sumir, a operação é interrompida.
- A extração usa descritores de diretório e `O_NOFOLLOW` em cada componente, temporários `0600` e publicação atômica (`renameat2`). Links simbólicos ou especiais no destino nunca são seguidos; permissões de execução, setuid e setgid não são preservadas.
- Para ZIP tradicional e AES, 7z e RAR compatíveis com o 7-Zip instalado, o Atlas pede a senha ao ler cabeçalhos cifrados, abrir, colar, extrair ou ampliar com Espaço. O campo permite revelar a senha. Esc cancela. Uma senha incorreta permite nova tentativa. Itens já concluídos em um lote são mantidos.
- Pastas temporárias usam `XDG_RUNTIME_DIR/atlas-archives` quando disponível, com fallback para o diretório temporário do sistema, sempre com permissão privada. Resíduos próprios com mais de 24 horas são removidos ao iniciar o suporte a compactados.

## Arquitetura e extensão

- `vfs.py` define `VirtualPath` (origem, camadas aninhadas e componentes internos), conversão de ida e volta para a barra de endereços, MIME próprio para arraste/colagem e um registro de provedores por esquema. Caminhos reais continuam sendo `pathlib.Path`.
- `archives.py` implementa os backends ZIP/TAR e libarchive, o catálogo em cache por identidade, o armazenamento temporário privado e o `ArchiveProvider` (`listdir`, `index`, `inspect`, `entry_format`, `nested_location`, `extract_to_temp`, `open_stream`).
- `archive_extract.py` concentra a extração segura e a preparação de arraste, sem depender de Qt.
- `archive_model.py` fornece o modelo Qt `VirtualFiles` carregado em segundo plano; `archive_tasks.py` executa extração e preparação em threads; `archive_search.py` implementa a busca. A interface conversa com esses componentes por eventos e pelo provedor, permitindo acrescentar outros esquemas virtuais (por exemplo, SFTP ou ISO) sem espalhar verificações de compactados pelas telas.

## Testes

Execute a suíte completa em modo offscreen:

```sh
QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest
```

Os testes de núcleo (`test_archives.py`) cobrem caminhos virtuais, formatos, limites, corrupção, aninhamento, extração segura, conflitos, cancelamento, alteração do compactado, defesa contra links no destino, dependência ausente e 7Z. Os testes de interface (`test_archive_ui.py`) cobrem navegação, abas/painéis, barra de endereços, somente leitura, extração e conflitos, cancelamento, cópia/colagem, arraste, abertura externa, busca, detalhes, prévia, miniaturas virtuais, arquivo alterado/removido, compactado vazio, nomes Unicode e senha. Amostras RAR não são geradas automaticamente; o suporte depende do libarchive instalado.

## Limitações conhecidas

- Não há criação, edição, exclusão ou renomeação dentro de compactados.
- A senha validada fica na memória da janela por caminho e identidade do compactado. A senha vai pela entrada padrão do 7-Zip. Miniaturas e hover não pedem senha. Para arrastar, desbloqueie primeiro com Espaço ou abrindo o item. O leitor valida a saída em temporário privado antes de entregá-la, o que exige espaço adicional. Limites por leitura de 120 segundos e 32 MiB para a listagem de cabeçalhos protegidos. O suporte a RAR depende dos codecs disponíveis.
- O arraste externo precisa de arquivos locais prontos antes de começar. O preparo permite cancelamento e limita a saída a 256 MiB. Para seleções maiores use Extrair seleção.
- O catálogo em cache mantém até 8 compactados por identidade; alguns metadados de formatos externos (como RAR/7Z via libarchive) podem não informar tamanho compactado por entrada, deixando a taxa de compressão como indisponível.
- O suporte a RAR/7Z depende de `libarchive.so.13` e dos filtros instalados no sistema.
