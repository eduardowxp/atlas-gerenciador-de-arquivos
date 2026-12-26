"""Modelo Qt para diretórios virtuais de arquivos compactados."""
import os
from pathlib import Path
import threading
from typeahead import build_index

from PySide6.QtCore import (QDateTime, QFileSystemWatcher, QLocale, QModelIndex, QObject,
                            QRunnable, Qt, QThreadPool, QTimer, Signal)
from PySide6.QtGui import QStandardItemModel

import archives
from artwork import PREVIEWS, THUMB_LIMIT, Preview, folder, named_icon
from details import size_text
from large_directory import natural
from vfs import VirtualPath, parse_location


class _EmptyNode:
    name = ""
    kind = "special"
    size = None
    mtime = None


class VirtualInfo:
    """Subconjunto de QFileInfo usado pelas vistas e pela pré-visualização."""

    def __init__(self, node, location):
        self.node = node
        self.location = location

    def fileName(self):
        return self.node.name

    def isDir(self):
        return self.node.kind == "dir"

    def isSymLink(self):
        return self.node.kind == "link"

    def isFile(self):
        return self.node.kind == "file"

    def suffix(self):
        return Path(self.node.name).suffix[1:]

    def size(self):
        return self.node.size or 0

    def lastModified(self):
        mtime = self.node.mtime
        if mtime is None:
            return QDateTime()
        return QDateTime.fromSecsSinceEpoch(int(mtime))

    def metadataChangeTime(self):
        return self.lastModified()

    def absoluteFilePath(self):
        return str(self.location)


class VirtualResult(QObject):
    ready = Signal(object, object, object)


def _type_label(node):
    if node.kind == "dir":
        return "Pasta"
    if node.kind == "link":
        return "Atalho"
    if node.kind == "special":
        return "Especial"
    return Path(node.name).suffix[1:].upper() or "Arquivo"


def _sort_key(node, column):
    if column == 1:
        return 0 if node.kind == "dir" else (node.size if node.size is not None else -1)
    if column == 2:
        return _type_label(node)
    if column == 3:
        return int(node.mtime * 1_000_000_000) if node.mtime is not None else -1
    return natural(node.name)


class VirtualLoad(QRunnable):
    def __init__(self, location, hidden, column, order, token, result, force):
        super().__init__()
        self.location = location
        self.hidden = hidden
        self.column = column
        self.reverse = order == Qt.DescendingOrder
        self.token = token
        self.result = result
        self.force = force

    def run(self):
        from archive_passwords import access
        with access(self.result.passwords, self.token):
            self.execute()

    def execute(self):
        try:
            from vfs import provider_for
            provider = provider_for(self.location)
            if self.force and hasattr(provider, "listdir_force"):
                catalog, children = provider.listdir_force(self.location, self.token)
            else:
                catalog, children = provider.listdir(self.location, self.token)
            if self.token.is_set():
                return
            nodes = list(children)
            if not self.hidden:
                nodes = [node for node in nodes if not node.name.startswith(".")]
            if self.token.is_set():
                return
            folders = [n for n in nodes if n.kind == "dir"]
            files = [n for n in nodes if n.kind != "dir"]
            def key(node):
                return _sort_key(node, self.column), natural(node.name)
            folders.sort(key=key, reverse=self.reverse)
            files.sort(key=key, reverse=self.reverse)
            ordered = folders + files
            search_index = build_index((node.name for node in ordered), self.token)
            if self.token.is_set():
                return
            self.result.ready.emit(self.token, (catalog, ordered, search_index), None)
        except archives.Cancelled:
            if not self.token.is_set():
                self.result.ready.emit(self.token, None, "Desbloqueio cancelado.")
            return
        except archives.ArchiveError as error:
            if not self.token.is_set():
                self.result.ready.emit(self.token, None, str(error))
        except MemoryError:
            if not self.token.is_set():
                self.result.ready.emit(self.token, None,
                    "O arquivo compactado exige memória acima do limite permitido.")
        except Exception:
            if not self.token.is_set():
                self.result.ready.emit(self.token, None,
                    "Não foi possível ler o arquivo compactado.")


class VirtualFiles(QStandardItemModel):
    directoryLoaded = Signal(str)
    failed = Signal(str)

    def __init__(self, pane, settings):
        super().__init__(0, 4, pane)
        self.pane = pane
        self.settings = settings
        self.locale = QLocale()
        self.current = None
        self.catalog = None
        self.nodes = []
        self.search_index = ()
        self.token = threading.Event()
        self.running = False
        self.column, self.order = 0, Qt.AscendingOrder
        self.result = VirtualResult()
        self.result.passwords = pane.owner.passwords
        self.result.ready.connect(self.apply)
        self.cancel = [self.token]
        self.destroyed.connect(lambda *_, active=self.cancel: active[0].set())
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(self.source_changed)
        self.delay = QTimer(self, singleShot=True, interval=150)
        self.delay.timeout.connect(self.changed_reload)
        self.pending_reload = False
        events = pane.owner.previews
        self.cache = events.cache
        self.pending = events.pending
        self.pool = events.pool
        self.events = events
        self.events.changed.connect(self.loaded)

    def stop(self):
        self.token.set()
        self.delay.stop()
        if self.watcher.files():
            self.watcher.removePaths(self.watcher.files())
        self.setRowCount(0)
        self.current = None
        self.catalog = None
        self.nodes = []
        self.search_index = ()
        self.running = False
        self.pending_reload = False

    def _watch(self, path):
        wanted = str(path)
        if self.watcher.files():
            current = self.watcher.files()
            if current != [wanted]:
                self.watcher.removePaths(current)
        if os.path.isfile(wanted) and wanted not in self.watcher.files():
            self.watcher.addPath(wanted)

    def setRootPath(self, location, force=False):
        if not isinstance(location, VirtualPath):
            location = parse_location(str(location))
        self.token.set()
        self.delay.stop()
        self.current = location
        self.catalog = None
        self.nodes = []
        self.search_index = ()
        self.setRowCount(0)
        self._watch(location.source)
        self._start(force)
        return QModelIndex()

    def _start(self, force=False):
        if self.current is None:
            return
        self.token.set()
        self.token = threading.Event()
        self.cancel[0] = self.token
        self.running = True
        self.pending_reload = False
        QThreadPool.globalInstance().start(VirtualLoad(
            self.current, self.pane.owner.show_hidden, self.column, self.order,
            self.token, self.result, force))

    def reload(self, force=False):
        if self.current is not None:
            self._start(force)

    def source_changed(self, path):
        if self.current is None or str(self.current.source) != path:
            return
        if self.running:
            self.pending_reload = True
        else:
            self.delay.start()

    def changed_reload(self):
        if self.current is not None:
            self._watch(self.current.source)
            self._start(True)

    def apply(self, token, payload, error):
        if token is not self.token or token.is_set():
            return
        self.running = False
        if error is not None:
            self.failed.emit(error)
            return
        catalog, nodes, self.search_index = payload
        self.catalog = catalog
        self.nodes = nodes
        self.setRowCount(len(nodes))
        self._watch(self.current.source)
        if self.pending_reload:
            self.delay.start()
        self.directoryLoaded.emit(str(self.current))

    def sort(self, column, order=Qt.AscendingOrder):
        column = max(0, min(3, int(column)))
        self.column, self.order = column, order
        if self.current is not None:
            self.reload(False)

    def node(self, index):
        if not index.isValid():
            return None
        row = index.row()
        if 0 <= row < len(self.nodes):
            return self.nodes[row]
        return None

    def location(self, index):
        node = self.node(index)
        if node is None or self.current is None:
            return None
        return self.current.child(node.name)

    def filePath(self, index):
        location = self.location(index)
        return str(location) if location is not None else ""

    def fileInfo(self, index):
        node = self.node(index)
        location = self.location(index)
        if node is None or location is None:
            return VirtualInfo(_EmptyNode(), location)
        return VirtualInfo(node, location)

    def isDir(self, index):
        node = self.node(index)
        return bool(node and node.kind == "dir")

    def by_path(self, target):
        if self.current is None:
            return QModelIndex()
        if isinstance(target, str):
            try:
                target = parse_location(target)
            except ValueError:
                return QModelIndex()
        if not isinstance(target, VirtualPath):
            return QModelIndex()
        if (target.source != self.current.source or target.layers != self.current.layers
                or target.parts[:-1] != self.current.parts):
            return QModelIndex()
        name = target.parts[-1] if target.parts else None
        if name is None:
            return QModelIndex()
        for row, node in enumerate(self.nodes):
            if node.name == name:
                return self.index(row, 0)
        return QModelIndex()

    def flags(self, index):
        if not index.isValid():
            return Qt.NoItemFlags
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal and 0 <= section < 4:
            return ("Nome", "Tamanho", "Tipo", "Modificação")[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        node = self.node(index)
        if node is None:
            return None
        column = index.column()
        if role == Qt.DecorationRole:
            if column:
                return None
            light = self.pane.owner.light
            if node.kind == "dir":
                return folder("#84a7bf")
            if node.kind == "link":
                return named_icon(node.name, "link", light=light)
            if (self.events.enabled and node.kind == "file"
                    and Path(node.name).suffix.lower()[1:] in PREVIEWS
                    and (node.size is None or node.size <= THUMB_LIMIT)):
                location = self.location(index)
                identity = self.catalog.identity if self.catalog is not None else None
                key = (str(location), node.size or 0,
                       int((node.mtime or 0) * 1000), identity)
                if key in self.cache:
                    self.cache.move_to_end(key)
                    if self.cache[key]:
                        return self.cache[key]
                elif key not in self.pending and len(self.pending) < 32:
                    self.pending.add(key)
                    self.pool.start(Preview(key, self.events, location))
            return named_icon(node.name, light=light)
        if role == Qt.DisplayRole:
            if not column:
                return node.name
            if column == 1:
                if node.kind == "dir" or node.size is None:
                    return ""
                return size_text(node.size)
            if column == 2:
                return _type_label(node)
            if node.mtime is None:
                return ""
            return self.locale.toString(QDateTime.fromSecsSinceEpoch(int(node.mtime)),
                                        QLocale.ShortFormat)
        if role == Qt.TextAlignmentRole and column == 1:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.ToolTipRole and column == 1 and node.kind == "file":
            if node.entry is not None and node.entry.compressed_size is not None:
                return (f"Original · {size_text(node.size or 0)}\n"
                        f"Compactado · {size_text(node.entry.compressed_size)}\n"
                        f"Taxa de compressão · {archives.ratio_text(node.size, node.entry.compressed_size)}")
        return None

    def loaded(self, path):
        if self.current is None:
            return
        try:
            location = parse_location(path)
        except ValueError:
            return
        if (not isinstance(location, VirtualPath)
                or location.source != self.current.source
                or location.layers != self.current.layers
                or location.parts[:-1] != self.current.parts
                or not location.parts):
            return
        row = self.find_row(location.parts[-1])
        if row >= 0:
            index = self.index(row, 0)
            self.dataChanged.emit(index, index, [Qt.DecorationRole])

    def find_row(self, name):
        for row, node in enumerate(self.nodes):
            if node.name == name:
                return row
        return -1
