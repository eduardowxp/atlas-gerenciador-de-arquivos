"""Pesquisa por nomes dentro de um arquivo compactado."""
from pathlib import Path
import threading

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QHeaderView, QTreeWidget,
                               QTreeWidgetItem)
from silica4 import Button, Confirm, Field
from artwork import folder, named_icon
from details import size_text
import archives
import vfs

SEARCH_LIMIT = 1000


class SearchResult(QObject):
    ready = Signal(object, object)


class SearchLoad(QRunnable):
    """Percorre o catálogo em segundo plano sem extrair conteúdo."""

    def __init__(self, location, token, result):
        super().__init__()
        self.location = location
        self.token = token
        self.result = result

    def run(self):
        try:
            import vfs
            provider = vfs.provider_for(self.location)
            catalog, records = provider.index(self.location, self.token)
            if not self.token.is_set():
                self.result.ready.emit(self.token, (catalog, records))
        except archives.Cancelled:
            return
        except archives.ArchiveError as error:
            if not self.token.is_set():
                self.result.ready.emit(self.token, str(error))
        except MemoryError:
            if not self.token.is_set():
                self.result.ready.emit(
                    self.token, "O arquivo compactado exige memória acima do limite permitido.")
        except Exception:
            if not self.token.is_set():
                self.result.ready.emit(
                    self.token, "Não foi possível pesquisar neste arquivo compactado.")


class ArchiveSearch(Confirm):
    def __init__(self, owner, location):
        super().__init__(owner, "Pesquisar no arquivo compactado",
                         "Carregando índice do arquivo compactado…", "Mostrar")
        self.resize(min(820, owner.width()-32), min(540, owner.height()-24))
        self.owner = owner
        self.location = location
        self.records = []
        self.catalog = None
        self.chosen = None
        self.chosen_kind = None
        self.render = QTimer(self, singleShot=True, interval=110)
        self.render.timeout.connect(self.refresh_results)
        self.status = self.layout().itemAt(1).widget()
        self.status.setTextFormat(Qt.PlainText)
        top = QHBoxLayout()
        self.search = Field("Buscar por nome ou pasta", search=True)
        top.addWidget(self.search, 1)
        self.layout().insertLayout(2, top)
        self.listing = QTreeWidget()
        self.listing.setRootIsDecorated(False)
        self.listing.setUniformRowHeights(True)
        self.listing.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.listing.setIconSize(QSize(25, 25))
        self.listing.setHeaderLabels(["Item", "Caminho no arquivo", "Tamanho", "Tipo"])
        self.listing.setColumnWidth(0, 230)
        self.listing.setColumnWidth(2, 95)
        self.listing.setColumnWidth(3, 90)
        self.listing.header().setStretchLastSection(False)
        self.listing.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.layout().insertWidget(3, self.listing, 1)
        buttons = self.layout().itemAt(4).layout()
        self.close_button = buttons.itemAt(1).widget()
        self.close_button.setText("Fechar")
        for button in self.findChildren(Button):
            button.setDefault(False)
            button.setAutoDefault(False)
        self.confirm.setDefault(True)
        self.confirm.setEnabled(False)
        self.search.textChanged.connect(lambda: self.render.start())
        self.listing.itemSelectionChanged.connect(self.selection)
        self.listing.itemActivated.connect(lambda *_: self.accept())
        self.token = threading.Event()
        self.destroyed.connect(lambda *_, token=self.token: token.set())
        self.result = SearchResult()
        self.result.ready.connect(self.loaded)
        self.search.setFocus()
        QThreadPool.globalInstance().start(SearchLoad(location, self.token, self.result))

    def selection(self):
        chosen = self.listing.selectedItems()
        self.confirm.setEnabled(bool(chosen) and len(chosen) == 1)
        if len(chosen) == 1:
            self.chosen = chosen[0].data(0, Qt.UserRole)
            self.chosen_kind = chosen[0].data(0, Qt.UserRole + 1)
        elif not chosen:
            self.chosen = None
            self.chosen_kind = None

    def loaded(self, token, payload):
        if token is not self.token or token.is_set():
            return
        if isinstance(payload, str):
            self.status.setText(payload)
            return
        self.catalog, self.records = payload
        self.status.setText(
            f"{len(self.records)} item(ns) no arquivo. Digite para filtrar.")
        self.refresh_results()

    def refresh_results(self):
        if self.catalog is None:
            return
        query = self.search.text().strip().casefold()
        self.listing.clear()
        self.chosen = None
        self.chosen_kind = None
        if not query:
            self.status.setText(
                f"{len(self.records)} item(ns) no arquivo. Digite para filtrar.")
            self.selection()
            return
        matches = []
        for parts, kind, size in self.records:
            text = "/".join(parts)
            if query in text.casefold():
                matches.append((parts, kind, size, text))
                if len(matches) >= SEARCH_LIMIT + 1:
                    break
        limited = len(matches) > SEARCH_LIMIT
        if limited:
            matches = matches[:SEARCH_LIMIT]
        for parts, kind, size, text in matches:
            name = parts[-1]
            folder_text = "/".join(parts[:-1]) or "Raiz do arquivo"
            if kind == "dir":
                icon = folder("#84a7bf")
                size_text_value = ""
                kind_text = "Pasta"
            elif kind == "link":
                icon = named_icon(name, "link", light=self.owner.light)
                size_text_value = ""
                kind_text = "Atalho"
            elif kind == "special":
                icon = named_icon(name, "file", light=self.owner.light)
                size_text_value = ""
                kind_text = "Especial"
            else:
                icon = named_icon(name, light=self.owner.light)
                size_text_value = "—" if size is None else size_text(size)
                kind_text = Path(name).suffix[1:].upper() or "Arquivo"
            item = QTreeWidgetItem([name, folder_text, size_text_value, kind_text])
            item.setIcon(0, icon)
            item.setToolTip(0, text)
            item.setToolTip(1, text)
            item.setData(0, Qt.UserRole, vfs.VirtualPath(
                self.location.source, self.location.layers, parts))
            item.setData(0, Qt.UserRole + 1, kind)
            item.setTextAlignment(2, int(Qt.AlignRight | Qt.AlignVCenter))
            self.listing.addTopLevelItem(item)
        if not matches:
            self.status.setText("Nenhum item encontrado.")
        elif limited:
            self.status.setText(
                f"Mostrando os primeiros {SEARCH_LIMIT} resultados. Refine a busca.")
        else:
            count = len(matches)
            self.status.setText("1 item encontrado." if count == 1
                                else f"{count} itens encontrados.")
        self.selection()

    def accept(self):
        item = self.listing.currentItem()
        selected = self.listing.selectedItems()
        if not selected:
            return
        chosen = selected[0] if len(selected) == 1 else item if item in selected else selected[0]
        self.chosen = chosen.data(0, Qt.UserRole)
        self.chosen_kind = chosen.data(0, Qt.UserRole + 1)
        super().accept()

    def reject(self):
        self.token.set()
        self.render.stop()
        super().reject()
