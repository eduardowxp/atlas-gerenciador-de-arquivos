# Atlas

Gerenciador de arquivos locais para Linux em Qt 6, PySide6 e Sílica 4.0. Execute `./instalar.sh` como usuário normal. O instalador cria um ambiente local e um atalho, sem mudar o gerenciador padrão. O Sílica é instalado em modo editável de `../estetica1/silica-4.0` ou de `SILICA_DIR`. Requer Python 3.10+, venv, lsblk, UDisks2 e python3-dbus no Python do sistema. Miniaturas de PDFs usam pdftoppm do poppler-utils. Para vídeos, instale ffmpegthumbnailer.

Abra pelo menu ou execute `~/.local/bin/atlas` com um caminho opcional.

| Atalho | Ação |
|---|---|
| Letras e números | Selecionar arquivos pelo nome, ignorando caixa, acentos e separadores |
| Backspace / Enter / Esc | Desfazer a última letra / abrir a correspondência / limpar a busca |
| Espaço / Esc | Ampliar a prévia de um arquivo ou fechar a janela flutuante |
| Ctrl+T / Ctrl+W | Nova aba / fechar aba |
| F3 | Dividir ou reunir mantendo o painel ativo |
| Ctrl+1 / Ctrl+2 | Miniaturas / lista |
| Ctrl+L | Editar caminho (real ou virtual) |
| Ctrl+F | Pesquisar no arquivo compactado aberto |
| Alt+← / Alt+→ / Alt+↑ | Voltar / avançar / subir |
| Ctrl+H | Mostrar ou ocultar arquivos ocultos |
| Ctrl+Shift+N / F2 | Criar pasta / renomear |
| Ctrl+C / Ctrl+V | Copiar / colar com verificação |
| Delete | Mover à lixeira com opção de desfazer |
| F5 | Atualizar discos e pasta |

Digite letras ou números com a grade ou a lista em foco para selecionar arquivos pelo nome sem esconder os demais. A seleção restringe-se progressivamente, `videos-de natal` encontra `Vídeos-de-Natal-2025.mp4` e Backspace recupera o conjunto anterior. Enter abre a correspondência selecionada; Esc limpa a busca, que também termina após 1,5 s sem digitação mantendo a seleção. Durante a busca, Espaço faz parte do texto. Funciona em pastas locais, grandes diretórios e arquivos compactados, sem leitura de disco a cada tecla.

O menu de contexto permite escolher uma cor de pasta, copiar para outro painel ou mover dentro do mesmo sistema de arquivos. As cores são preferências locais por caminho. Miniaturas de AVIF, PNG, JPEG, WebP, BMP, GIF, PDF e vídeos locais ficam na memória. Alguns formatos dependem dos plugins Qt instalados.

## Diretórios grandes

Ao abrir uma pasta com mais de 1.024 entradas, incluindo as ocultas, o Atlas lê e ordena os nomes em segundo plano. O rodapé indica o carregamento. Nessas pastas, a transição de entrada é dispensada. A troca de diretório cancela a leitura anterior. A lista acompanha inclusões e remoções, preservando a seleção por nome. Use F5 para solicitar uma nova leitura se o volume não notificar mudanças.

## Arquivos compactados

Abra ZIP, TAR, TAR.GZ, TAR.XZ, TAR.BZ2, 7Z ou RAR como pastas virtuais somente leitura. A navegação usa abas, painéis, histórico, barra de endereços (`arquivo.zip!/pasta/item`), busca (Ctrl+F), detalhes, prévia e miniaturas. Voltar ao diretório real pelo botão Subir ou Alt+↑. 7Z e RAR dependem de `libarchive.so.13`; a detecção usa o conteúdo e preserva documentos ZIP como DOCX, XLSX, ODT e EPUB.

Selecione itens para copiar/colar em pastas reais, extrair a seleção ou todo o arquivo, arrastar para outro destino (até 256 MiB) ou abrir externamente com confirmação para executáveis. Conflitos usam o mesmo diálogo de substituir/manter ambos/mesclar/ignorar. A extração é atômica, com progresso e cancelamento, limites de tamanho/proporção e proteção contra travessia de caminho, links e arquivos especiais. Compactados aninhados são abertos sob demanda em cópias temporárias privadas. Para itens protegidos, instale 7-Zip (7z ou 7zz). O Atlas solicita a senha ao abrir, extrair, colar ou ampliar com Espaço e a mantém na memória da janela até fechar. Consulte [docs/arquivos-compactados.md](docs/arquivos-compactados.md).

## Silica Preview

Passe o cursor sobre um arquivo por 200 ms na grade ou lista (padrão). Com a prévia aberta, a troca leva 80 ms de espera após estabilizar o ponteiro. A entrada dura 80 ms. O Atlas reutiliza a miniatura disponível enquanto carrega a imagem maior em segundo plano. A janela aparece junto ao ponteiro, sem capturar o foco ou cliques. Espaço amplia a prévia visível ou mostra a seleção atual. Espaço ou Esc fecha. O tamanho máximo é 328 × 272 px ao passar o mouse e 720 × 540 px ao ampliar, limitado à área útil da tela.

Em **Opções → Silica Preview…** ative ou desative o recurso, mantenha apenas o teclado ou escolha o atraso de 200 a 3000 ms. A preferência **Mostrar miniaturas** continua controlando somente os ícones da grade e da lista. **Limpar miniaturas da memória** limpa os dois caches e fecha a prévia.

- Imagens raster mostram uma prévia proporcional e as dimensões. PDF mostra a primeira página, vídeo mostra um fotograma e áudio pode exibir a duração. Texto e código aparecem como texto simples, sem interpretar marcação. ZIP mostra nomes sem extração. Pacotes de documentos compatíveis mostram a contagem de entradas. Arquivos dentro de compactados também podem ser pré-visualizados: o item é copiado para um temporário privado com limite próprio e removido ao final.
- Pastas e links não disparam o visor. Executáveis reais (por conteúdo ou sufixo perigoso), formatos incompatíveis e arquivos acima dos limites ficam com ícone e informações básicas; imagens, áudio, vídeo e PDF com bit de execução ainda geram miniatura e prévia flutuante. Nenhum aplicativo associado é aberto.
- O leitor usa o Python do sistema em processo separado com libseccomp2, sem criação de sockets. Instale python3-pil para imagens, poppler-utils para PDF, ffmpegthumbnailer para vídeo e python3-mutagen para áudio. Mantenha os decodificadores atualizados. Os limites de recursos não substituem o isolamento completo do sistema operacional.
- O limite por leitor é 384 MiB de espaço virtual, 3 s de CPU e 4 s de espera para o grupo de processos. Há um leitor de prévia e até dois para a grade. Limites de entrada em MiB: 64 para imagem/PDF, 512 para vídeo, 128 para áudio e 32 para ZIP. O leitor de texto examina os primeiros 8 KiB. O teto é de 64 megapixels ou 128 megapixels em JPEG com redução durante a decodificação. Arquivos que excedem o orçamento de memória ou tempo podem ficar sem prévia mesmo abaixo do teto. Para AVIF, instale `heif-thumbnailer` e `libheif` com suporte a AV1. A imagem principal é identificada pelo conteúdo, inclusive com extensão .jpg. A conversão usa memória anônima.
- A prévia usa até 24 MiB de pixels em memória e a grade até 20 MiB de miniaturas. O Atlas não cria um cache persistente de prévias. Trechos de texto não entram no cache. A identidade do arquivo compactado, do item e as datas de alteração invalidam os resultados antigos; miniaturas virtuais extraem temporariamente apenas imagens/PDF/vídeos de até 64 MiB.

## Arrastar e escolher o destino

Divida a janela com F3. Arraste um item para o espaço livre do outro painel para copiar com verificação, ou solte sobre uma pasta para copiar para dentro dela. Segure Shift ao soltar para mover no mesmo sistema de arquivos. O Atlas mantém a origem ao copiar. O menu de contexto oferece o seletor de destino interno para cópia e movimentação.

## Cópia segura

O motor em `transfer.py` foi extraído do projeto local `copia-segura-main`. Arquivos regulares são copiados para temporários, sincronizados e relidos para conferir SHA-256 antes da publicação atômica. Um nome livre usa renameat2 com RENAME_NOREPLACE. Só uma decisão explícita de substituir permite trocar um arquivo existente após a verificação. O cancelamento mantém os itens concluídos. A substituição usa RENAME_EXCHANGE e conserva a versão anterior até sincronizar a pasta. Em caso de conflito ou falha de sincronização, o Atlas tenta desfazer a publicação sem descartar edições detectadas. Se a reversão falhar, confira os caminhos indicados antes de repetir. Sistemas sem suporte à troca atômica podem recusar a substituição.

Cada cópia em andamento guarda um registro privado em `$XDG_STATE_HOME/atlas/transfers` (por padrão, `~/.local/state/atlas/transfers`). Ao repetir a cópia para o mesmo destino, o Atlas remove o temporário interrompido somente quando o registro está livre e a identidade confere. Se a interrupção ocorreu após a troca, a versão anterior pode permanecer em um arquivo oculto `.copia-segura-*`. Confira o conteúdo antes de removê-lo. Não há retomada parcial nem garantia de persistência em queda de energia.

Não aceita links simbólicos ou arquivos especiais. Não preserva todas as permissões, ACLs ou outros metadados. Evite modificar as árvores em uso. Entre volumes, use cópia segura e confira o destino antes de descartar os originais.

## Conflitos e permissões

- Resolva cada conflito ou marque **Aplicar a todos os conflitos deste tipo**. A decisão vale só para a operação atual. Mesclar pastas preserva outros conteúdos e pergunta separadamente pelos arquivos em conflito. Manter ambos gera nomes como “nota (cópia 2).txt”.
- No mesmo local, escolha criar uma cópia ou cancelar. Mover para dentro da própria pasta é bloqueado. Mover entre volumes continua exigindo uma cópia verificada.
- O Atlas pede confirmação antes de abrir executáveis reais ou mudar uma extensão. A decisão considera sufixos perigosos e o tipo MIME/conteúdo do arquivo: um executável com permissão `+x` continua pedindo confirmação, enquanto imagens, áudio, vídeo e PDF com `+x` abrem pelo aplicativo padrão sem o aviso de execução. A autorização de montagem, desbloqueio, desmontagem e remoção é delegada ao UDisks2 e às regras do Polkit da sessão. O Atlas não se eleva para modificar arquivos protegidos.
- Use **Desfazer** enquanto a notificação estiver visível para reverter uma renomeação, um movimento simples para nome livre ou o envio à lixeira quando o Qt identificar os itens movidos. Se o destino estiver ocupado, o Atlas mantém o item no local atual. Substituição, mesclagem e exclusão permanente não têm desfazer.
- Em lote, uma falha não reverte os itens já concluídos. Para FAT32, o Atlas verifica o limite de 4 GiB menos um byte quando o sistema identifica o formato.

## Discos

Selecione o volume para abrir ou montar. Para LUKS, informe a senha no assistente. O auxiliar local usa a API de desbloqueio do UDisks2 e pede a montagem ao sistema, sujeito às permissões da sessão. A senha é enviada por canal de entrada, sem ser salva nas preferências ou passada na linha de comando. O original continua criptografado. O fluxo automático pressupõe um sistema de arquivos montável diretamente após o desbloqueio. Se a montagem falhar depois do desbloqueio, o dispositivo pode continuar desbloqueado. No menu do botão direito, escolha a operação apropriada.

- **Desmontar** encerra o acesso ao sistema de arquivos sem solicitar explicitamente o bloqueio.
- **Desmontar e bloquear** solicita também o bloqueio do volume LUKS. Se já estiver desmontado, use **Bloquear volume**.
- **Remover com segurança** vale para o disco inteiro, inclusive as outras partições. Aparece para dispositivos externos compatíveis com desligamento pelo UDisks2. O Atlas desmonta os volumes, bloqueia os volumes criptografados e solicita o desligamento. Aguarde a confirmação antes de desconectar. Se ocorrer um erro, algumas partições podem já ter sido desmontadas. Feche os aplicativos que usam o disco e verifique os volumes antes de tentar novamente.

## Testes

Execute `QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest`. Os testes usam pastas temporárias e simulam as chamadas de desbloqueio e montagem.

## Lixeira

Abra **Favoritos → Lixeira** para buscar itens pelo nome ou pela pasta de origem. Selecione um ou mais itens e clique em **Restaurar**. O Atlas usa GIO e GVfs para consultar a lixeira do Linux e restaurar sem sobrescrever. Para ver arquivos de outro volume, conecte e monte o volume. Requer python3-gi, gio e gvfs.

Clique no nome da pasta atual ou pressione Ctrl+L para editar o caminho completo. A barra de abas aparece quando há duas ou mais abas. As pastas padrão têm símbolos próprios e as cores escolhidas permanecem salvas.

A lixeira mostra ícones por tipo de arquivo. **Apagar seleção** exclui definitivamente apenas os itens selecionados. **Esvaziar lixeira** abrange todos os itens listados dos volumes disponíveis, mesmo os que a busca ocultou. Essas duas operações irreversíveis pedem confirmação. Se a pasta original não existir, recrie-a antes de restaurar. Em caso de conflito libere o nome e tente novamente. Se o conteúdo selecionado mudar antes da operação, atualize a lista e confira a seleção novamente.

## Navegação e privacidade

- Ctrl+D adiciona ou remove a pasta selecionada ou atual. Os favoritos têm rolagem independente dos discos. O Atlas acompanha renomeações e movimentos feitos nele. Mudanças externas podem exigir recriar o atalho.
- Alt+Enter abre Detalhes. A contagem de pastas soma tamanhos lógicos por entrada, inclusive links, sem seguir links simbólicos. Não mede blocos físicos. Entradas inacessíveis ou em outro dispositivo podem deixar o resultado parcial.
- Nos volumes montados, a barra mostra a fração indisponível ao usuário, incluindo espaço reservado. Os valores em GiB são atualizados periodicamente. Durante a cópia o progresso inclui a releitura de verificação.
- Favoritos guardam caminhos em texto nas preferências locais do Atlas. Em Linux o Atlas tenta aplicar modo 0600 ao arquivo. As cores usam um resumo do caminho, que não é criptografia. A área de transferência do sistema pode manter os caminhos copiados.
- Em Opções, desative Mostrar miniaturas para evitar gerar prévias. Limpar miniaturas da memória descarta o cache do Atlas e as prévias visíveis podem ser recriadas. Até 146 entradas de miniaturas são compartilhadas entre abas da janela. Esse limite não abrange a memória de decodificação, programas auxiliares ou o planejamento de árvores grandes para cópia.
