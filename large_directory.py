"""Listagem plana para evitar a criação síncrona de milhares de nós do Qt."""
import heapq
import os
import re
import threading
from PySide6.QtCore import (QItemSelection, QItemSelectionModel, QFileInfo, QFileSystemWatcher,
    QLocale, QModelIndex, QObject, QRunnable, QThreadPool, QTimer, Qt, Signal)
from PySide6.QtGui import QStandardItemModel
from details import size_text
from typeahead import build_index


def large_directory(path):
    # Sondagem limitada, sem buscar metadados de cada entrada.
    try:
        with os.scandir(path) as entries:
            return any(i == 1024 for i, _ in enumerate(entries))
    except OSError:
        return False


_digits = re.compile(r"([0-9]+)")

def natural(name):
    return tuple(int(s) if i%2 else s for i,s in enumerate(_digits.split(name.casefold())))


class Result(QObject):
    ready = Signal(object, object, object, object)


class Scan(QRunnable):
    def __init__(self, path, hidden, column, order, token, result):
        super().__init__()
        self.path, self.hidden, self.column = path, hidden, column
        self.reverse = order == Qt.DescendingOrder
        self.token, self.result = token, result

    def run(self):
        groups = ([], [])
        try:
            with os.scandir(self.path) as entries:
                for entry in entries:
                    if self.token.is_set():
                        return
                    name = entry.name
                    if not self.hidden and name.startswith("."):
                        continue
                    try:
                        folder = entry.is_dir()
                        if self.column == 1:
                            key = 0 if folder else entry.stat().st_size
                        elif self.column == 2:
                            key = "Atalho" if entry.is_symlink() else "Pasta" if folder else (
                                os.path.splitext(name)[1][1:].upper() or "Arquivo")
                        elif self.column == 3:
                            key = entry.stat().st_mtime_ns
                        else:
                            key = 0
                    except OSError:
                        folder, key = False, "" if self.column == 2 else -1
                    groups[int(not folder)].append((key, natural(name), name))
            names = []
            for group in groups:
                if self.token.is_set():
                    return
                # Limite o tempo de posse do GIL na ordenação de entradas aleatórias.
                chunks = []
                for i in range(0, len(group), 2048):
                    if self.token.is_set():
                        return
                    chunks.append(sorted(group[i:i+2048],reverse=self.reverse))
                for row in heapq.merge(*chunks, reverse=self.reverse):
                    if self.token.is_set():
                        return
                    names.append(row[2])
                chunks.clear()
                group.clear()
            positions = {name:i for i,name in enumerate(names)}
            search_index = build_index(names, self.token)
        except OSError:
            names, positions, search_index = None, None, ()
        if not self.token.is_set():
            self.result.ready.emit(self.token,names,positions,search_index)


# Evite converter enums do Qt para cada papel de cada célula.
_DISPLAY = Qt.DisplayRole
_ICON = Qt.DecorationRole
_ALIGN = Qt.TextAlignmentRole
_ROLES = frozenset((_DISPLAY, _ICON, _ALIGN))


class LargeFiles(QStandardItemModel):
    """O Qt gerencia os índices em C++. Só materialize dados das células visíveis."""
    directoryLoaded = Signal(str)

    def __init__(self, pane, files):
        super().__init__(0,4,pane)
        self.pane = pane
        self.files = files
        self.cache = files.cache
        self.visible = {}
        self.locale = QLocale()
        self.forget = QTimer(self, singleShot=True, interval=0)
        self.forget.timeout.connect(self.visible.clear)
        self.names, self.positions, self.search_index = [], {}, ()
        self.path = None
        self.column, self.order = 0, Qt.AscendingOrder
        self.token = threading.Event()
        self.cancel = [self.token]
        self.destroyed.connect(lambda *_, active=self.cancel: active[0].set())
        self.result = Result()
        self.result.ready.connect(self.apply)
        self.watcher = QFileSystemWatcher(self)
        self.delay = QTimer(self, singleShot=True, interval=120)
        self.delay.timeout.connect(self.reload)
        self.watcher.directoryChanged.connect(self.schedule)
        self.pending = False
        self.running = False
        files.events.changed.connect(self.refresh_icon)

    def stop(self):
        self.token.set()
        self.visible.clear()
        self.delay.stop()
        if self.watcher.directories():
            self.watcher.removePaths(self.watcher.directories())
        self.setRowCount(0)
        self.path = None
        self.names, self.positions, self.search_index = [], {}, ()
        self.pending = self.running = False

    def setRootPath(self,path):
        self.stop()
        self.path = path
        self.watcher.addPath(path)
        self.reload()
        return QModelIndex()

    def sort(self, column, order=Qt.AscendingOrder):
        self.column, self.order = column, order
        self.reload()

    def schedule(self, path):
        if path == self.path:
            if self.running:
                self.pending = True
            else:
                self.delay.start()

    def reload(self):
        if self.path:
            self.running = True
            self.pending = False
            self.delay.stop()
            self.token.set()
            self.token = threading.Event()
            self.cancel[0] = self.token
            QThreadPool.globalInstance().start(Scan(self.path,self.pane.owner.show_hidden,
                self.column,self.order,self.token,self.result))

    def apply(self,token,names,positions,search_index):
        if token is not self.token or token.is_set():
            return
        self.running = False
        self.visible.clear()
        if self.pending:
            self.delay.start()
        if names is None:
            self.pane.count()
            self.pane.owner.message("Não foi possível ler esta pasta.")
            return
        if names == self.names:
            self.pane.stack.currentWidget().viewport().update()
        else:
            views = [self.pane.stack.widget(i) for i in range(2)]
            saved = []
            if self.names:
                for view in views:
                    # Guarde nomes em vez dos índices, que mudam na ordenação.
                    selected = []
                    for span in view.selectionModel().selection():
                        if span.left() == 0:
                            selected.extend(self.names[span.top():span.bottom()+1])
                    current = view.currentIndex().siblingAtColumn(0).data()
                    saved.append((view, selected, current, view.verticalScrollBar().value()))
            if self.pane.stack.currentIndex() == 1:
                # Calcule as linhas agora e pinte no próximo ciclo de eventos.
                viewport = views[1].viewport()
                if viewport.updatesEnabled():
                    viewport.setUpdatesEnabled(False)
                    QTimer.singleShot(1, viewport, lambda: viewport.setUpdatesEnabled(True))
            self.setRowCount(0)
            self.names, self.positions, self.search_index = names, positions, search_index
            self.setRowCount(len(names))
            if self.pane.stack.currentIndex() == 1:
                views[1].doItemsLayout()
            for view, selected, current, scroll in saved:
                selection = view.selectionModel()
                if current in positions:
                    selection.setCurrentIndex(self.index(positions[current],0), QItemSelectionModel.NoUpdate)
                ranges = QItemSelection()
                rows = sorted(positions[name] for name in selected if name in positions)
                # Muitos itens contíguos formam uma única faixa de seleção.
                first = 0
                for i, row in enumerate(rows):
                    if i+1 == len(rows) or rows[i+1] != row+1:
                        ranges.select(self.index(rows[first],0),self.index(row,3 if view is views[1] else 0))
                        first = i+1
                if not ranges.isEmpty():
                    selection.select(ranges,QItemSelectionModel.Select)
                view.verticalScrollBar().setValue(scroll)
        self.directoryLoaded.emit(self.path)

    def by_path(self,path):
        if os.path.dirname(path)!=self.path:
            return QModelIndex()
        return self.index(self.positions.get(os.path.basename(path),-1),0)

    def filePath(self,index):
        if self.path and index.isValid() and index.row() < len(self.names):
            return os.path.join(self.path,self.names[index.row()])
        return ""

    def fileInfo(self,index):
        return QFileInfo(self.filePath(index))

    def isDir(self,index):
        return self.fileInfo(index).isDir()

    def refresh_icon(self,path):
        if self.path:
            index = self.by_path(path)
            if index.isValid():
                self.dataChanged.emit(index,index,[Qt.DecorationRole])

    def headerData(self,section,orientation,role=Qt.DisplayRole):
        return self.files.headerData(section,orientation,role)

    def data(self,index,role=Qt.DisplayRole):
        if role not in _ROLES or not index.isValid():
            return None
        column = index.column()
        if role == _ALIGN:
            return Qt.AlignRight | Qt.AlignVCenter if column == 1 else None
        if role == _ICON and column:
            return None
        row = index.row()
        if row >= len(self.names):
            return None
        if role == _DISPLAY and not column:
            return self.names[row]
        # Uma consulta de metadados por linha e por ciclo de pintura.
        info = self.visible.get(row)
        if info is None:
            if not self.visible:
                self.forget.start()
            info = self.fileInfo(index)
            if len(self.visible) < 256:
                self.visible[row] = info
        if role == _ICON:
            return self.files.decoration(info)
        if column == 1:
            return "" if info.isDir() else size_text(info.size())
        if column == 2:
            return self.files.provider.type(info)
        return self.locale.toString(info.lastModified(),QLocale.ShortFormat)
