# Atlas

Gerenciador de arquivos locais para Linux em Qt 6, PySide6 e Sílica 3.0. Execute `./instalar.sh` como usuário normal. O instalador cria um ambiente local e um atalho, sem mudar o gerenciador padrão. O Sílica é instalado em modo editável de `../estetica1/silica-3.0` ou de `SILICA_DIR`. Requer Python 3.10+, venv, lsblk, UDisks2 e python3-dbus no Python do sistema. Miniaturas de PDFs usam pdftoppm do poppler-utils. Para vídeos, instale ffmpegthumbnailer.

Abra pelo menu ou execute `~/.local/bin/atlas` com um caminho opcional.

| Atalho | Ação |
|---|---|
| Ctrl+T / Ctrl+W | Nova aba / fechar aba |
| F3 | Dividir ou reunir mantendo o painel ativo |
| Ctrl+1 / Ctrl+2 | Miniaturas / lista |
| Ctrl+L | Editar caminho |
| Alt+← / Alt+→ / Alt+↑ | Voltar / avançar / subir |
| Ctrl+H | Mostrar ou ocultar arquivos ocultos |
| Ctrl+Shift+N / F2 | Criar pasta / renomear |
| Ctrl+C / Ctrl+V | Copiar / colar com verificação |
| Delete | Pedir confirmação para mover à lixeira |
| F5 | Atualizar discos e pasta |

O menu de contexto permite escolher uma cor de pasta, copiar para outro painel ou mover dentro do mesmo sistema de arquivos. As cores são preferências locais por caminho. Miniaturas de PNG, JPEG, WebP, BMP, GIF, PDF e vídeos locais ficam na memória. Alguns formatos dependem dos plugins Qt instalados.

## Arrastar e escolher o destino

Divida a janela com F3. Arraste um item para o espaço livre do outro painel para copiar com verificação, ou solte sobre uma pasta para copiar para dentro dela. Segure Shift ao soltar para mover no mesmo sistema de arquivos. O Atlas mantém a origem ao copiar. O menu de contexto oferece o seletor de destino interno para cópia e movimentação.

## Cópia segura

O motor em `transfer.py` foi extraído do projeto local `copia-segura-main`. Arquivos regulares são copiados para temporários, sincronizados e relidos para conferir SHA-256 antes da publicação atômica sem sobrescrita. O destino precisa suportar renameat2 com RENAME_NOREPLACE. Uma cópia idêntica é reutilizada. Um conflito interrompe o trabalho. O cancelamento mantém os itens concluídos. Uma queda de energia pode deixar arquivos .copia-segura- incompletos.

Não aceita links simbólicos ou arquivos especiais. Não preserva todas as permissões, ACLs ou outros metadados. Evite modificar as árvores em uso. Entre volumes, use cópia segura e confira o destino antes de descartar os originais.

## Discos

Selecione o volume para abrir ou montar. Para LUKS, informe a senha no assistente. O auxiliar local usa a API de desbloqueio do UDisks2 e pede a montagem ao sistema, sujeito às permissões da sessão. A senha é enviada por canal de entrada, sem ser salva nas preferências ou passada na linha de comando. O original continua criptografado. O fluxo automático pressupõe um sistema de arquivos montável diretamente após o desbloqueio. Se a montagem falhar depois do desbloqueio, o dispositivo pode continuar desbloqueado. No menu do botão direito, escolha a operação apropriada.

- **Desmontar** encerra o acesso ao sistema de arquivos sem solicitar explicitamente o bloqueio.
- **Desmontar e bloquear** solicita também o bloqueio do volume LUKS. Se já estiver desmontado, use **Bloquear volume**.
- **Remover com segurança** vale para o disco inteiro, inclusive as outras partições. Aparece para dispositivos externos compatíveis com desligamento pelo UDisks2. O Atlas desmonta os volumes, bloqueia os volumes criptografados e solicita o desligamento. Aguarde a confirmação antes de desconectar. Se ocorrer um erro, algumas partições podem já ter sido desmontadas. Feche os aplicativos que usam o disco e verifique os volumes antes de tentar novamente.

## Testes

Execute `QT_QPA_PLATFORM=offscreen .venv/bin/python test_atlas.py`. Os testes usam pastas temporárias e simulam as chamadas de desbloqueio e montagem.

## Lixeira

Abra **Favoritos → Lixeira** para buscar itens pelo nome ou pela pasta de origem. Selecione um ou mais itens e clique em **Restaurar**. O Atlas usa GIO e GVfs para consultar a lixeira do Linux e restaurar sem sobrescrever. Para ver arquivos de outro volume, conecte e monte o volume. Requer python3-gi, gio e gvfs.

Clique no nome da pasta atual ou pressione Ctrl+L para editar o caminho completo. A barra de abas aparece quando há duas ou mais abas. As pastas padrão têm símbolos próprios e as cores escolhidas permanecem salvas.

A lixeira mostra ícones por tipo de arquivo. **Apagar seleção** exclui definitivamente apenas os itens selecionados. **Esvaziar lixeira** abrange todos os itens listados dos volumes disponíveis, mesmo os que a busca ocultou. Cada operação pede confirmação. Se o conteúdo selecionado mudar antes da operação, atualize a lista e confira a seleção novamente.

## Navegação e privacidade

- Ctrl+D adiciona ou remove a pasta selecionada ou atual. Os favoritos têm rolagem independente dos discos. O Atlas acompanha renomeações e movimentos feitos nele. Mudanças externas podem exigir recriar o atalho.
- Alt+Enter abre Detalhes. A contagem de pastas soma tamanhos lógicos por entrada, inclusive links, sem seguir links simbólicos. Não mede blocos físicos. Entradas inacessíveis ou em outro dispositivo podem deixar o resultado parcial.
- Nos volumes montados, a barra mostra a fração indisponível ao usuário, incluindo espaço reservado. Os valores em GiB são atualizados periodicamente. Durante a cópia o progresso inclui a releitura de verificação.
- Favoritos guardam caminhos em texto nas preferências locais do Atlas. Em Linux o Atlas tenta aplicar modo 0600 ao arquivo. As cores usam um resumo do caminho, que não é criptografia. A área de transferência do sistema pode manter os caminhos copiados.
- Em Opções, desative Mostrar miniaturas para evitar gerar prévias. Limpar miniaturas da memória descarta o cache do Atlas e as prévias visíveis podem ser recriadas. Até 160 entradas são compartilhadas entre abas da janela. Esse limite não abrange a memória de decodificação, programas auxiliares ou o planejamento de árvores grandes para cópia.
# atlas-gerenciador-de-arquivos
# atlas-gerenciador-de-arquivos
