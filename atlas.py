"""Atlas · arquivos locais em duas vistas independentes."""
import json
import os
from pathlib import Path
import stat
import sys
import threading

from PySide6.QtCore import (QStorageInfo, QDir, QEvent, QFile, QItemSelection, QItemSelectionModel,
    QMimeData, QObject, QProcess, QSize, QStandardPaths, QThread, QTimer, QUrl, Qt, Signal)
from PySide6.QtGui import QColor, QPainter, QRadialGradient, QDesktopServices, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog,
    QHBoxLayout, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem,
    QProgressBar, QPushButton, QSizePolicy, QSplitter, QStackedWidget, QTabWidget,
    QToolButton, QTreeView, QVBoxLayout, QWidget)
from silica4 import Dark, GridDelegate, tool_group, Menu, ToolButton, reveal, application, Window, Surface, SURFACE_GAP, Button, Field, Confirm, IconButton, label
from large_directory import LargeFiles, large_directory
from artwork import Previews, color_key, Files, COLORS, folder, symbol
from transfer import copy_job, publish
from silica_preview import SilicaPreview
from decisions import conflict
from operations import InvalidMove, Cancelled, Decisions, disk_error, explain, identity, move_items
from disks import protected
from details import DetailsDialog, size_text
from widgets import Grid, Details, Destination
from archive_model import VirtualFiles
from archive_dialog import PasswordSession
from archive_tasks import ArchiveExtract, ArchivePrepare
from file_safety import DANGEROUS_SUFFIXES, risky_executable_entry, risky_executable_path
from typeahead import IncrementalSearch, normalize
import vfs
from vfs import (VIRTUAL_MIME, VirtualPath, decode_locations, encode_locations,
                 is_virtual, location_for_index, location_text, real_directory)

ROOT = Path(__file__).resolve().parent
OPEN_ARCHIVE_LIMIT = 512 << 20


def ask(parent, title, text="", secret=False):
    dialog = Confirm(parent, title, "Este dispositivo está protegido por criptografia. Digite a senha do volume." if secret else "Nome", "Desbloquear e montar" if secret else "Confirmar")
    field = Field("Senha" if secret else "Nome")
    if secret:
        field.setEchoMode(QLineEdit.Password)
    field.setText(text)
    field.selectAll()
    dialog.layout().insertWidget(2, field)
    field.returnPressed.connect(dialog.accept)
    field.setFocus()
    accepted = dialog.exec()
    value = field.text() if accepted else ""
    field.clear()
    dialog.deleteLater()
    return value


def destination(parent, name):
    if name in ("", ".", "..") or "/" in name or "\0" in name:
        raise ValueError("Escolha um nome válido, sem barras.")
    return parent / name


class Copy(QThread):
    event = Signal(str, object)

    def __init__(self, sources, target, parent):
        super().__init__(parent)
        self.sources, self.target = sources, target
        self.stop = threading.Event()

    def ask(self, kind, source, target):
        ready = threading.Event()
        result = []
        self.event.emit("conflict", (kind,source,target,ready,result))
        while not ready.wait(.1):
            if self.stop.is_set():
                raise Cancelled
        return result[0] if result else ("cancel", False)

    def run(self):
        try:
            def emit(key, value):
                if key not in ("status", "log"):
                    self.event.emit(key, value)
            fs = bytes(QStorageInfo(str(self.target)).fileSystemType()).decode(errors="replace")
            copy_job(self.sources, self.target, self.stop, emit, self.ask, fs)
        except Exception as exc:
            self.event.emit("error", str(exc))


def tool(key, tip, callback, light):
    b = ToolButton()
    b.setProperty("symbol", key)
    b.setIcon(symbol(key, light))
    b.setIconSize(QSize(18,18))
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setFixedSize(30,30)
    b.clicked.connect(lambda: callback())
    return b


class LocationBar(QWidget):
    """A mesma barra acompanha o painel entre o cabeçalho e a divisão."""
    def __init__(self, pane):
        super().__init__()
        self.pane = pane
        box = QVBoxLayout(self)
        box.setContentsMargins(0,0,0,0)
        box.setSpacing(2)
        self.row = QHBoxLayout()
        self.row.setSpacing(6)
        box.addLayout(self.row)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        location = self.pane.location_box
        inline = self.row.indexOf(location) >= 0
        narrow = self.parentWidget() is self.pane and self.contentsRect().width() < 266
        if narrow and inline:
            self.row.removeWidget(location)
            self.row.insertStretch(1)
            self.layout().addWidget(location)
        elif not narrow and not inline:
            self.layout().removeWidget(location)
            self.row.takeAt(1)
            self.row.insertWidget(1,location,1)


class Pane(QWidget):
    directoryLoaded = Signal(str)

    def __init__(self, owner, path):
        super().__init__()
        self.owner = owner
        self.model = Files(self,owner.preferences)
        self.model.setFilter(owner.filters())
        self.default_model = self.model
        self.large = LargeFiles(self,self.model)
        self.virtual = VirtualFiles(self,owner.preferences)
        self.virtual.failed.connect(self.virtual_failed)
        self.path = None
        self.history = []
        self.position = -1
        self._virtual_snapshot = None
        self._skip_virtual_snapshot = False
        self._pending_select = None
        self.typeahead = IncrementalSearch()
        self._typeahead_index = None
        self._typeahead_timer = QTimer(self, singleShot=True, interval=1500)
        self._typeahead_timer.timeout.connect(self.finish_typeahead)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(8)
        self.bar = LocationBar(self)
        layout.addWidget(self.bar)
        self.toolbar = self.bar.row
        def control(key, title, fn):
            return tool(key, title, fn, owner.light)
        self.prev = control("back","Voltar",lambda:self.step(-1))
        self.next = control("forward","Avançar",lambda:self.step(1))
        up = control("up","Subir uma pasta",lambda:self.go(self.path.parent))  # também volta ao diretório real
        self.toolbar.addWidget(tool_group(self.prev,self.next,up))
        self.address = Field("Localização")
        self.address.setMinimumWidth(90)
        self.address.returnPressed.connect(self.enter_path)
        self.location_box = QStackedWidget()
        self.location_box.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        self.place_name = Button("")
        self.place_name.setObjectName("placeName")
        self.place_name.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        self.place_name.clicked.connect(self.edit_path)
        self.location_box.addWidget(self.place_name)
        self.location_box.addWidget(self.address)
        self.location_box.setFixedHeight(32)
        self.toolbar.addWidget(self.location_box,1)
        self.grid_btn = control("grid","Miniaturas",lambda:self.mode(0))
        self.list_btn = control("list","Lista",lambda:self.mode(1))
        self.toolbar.addWidget(tool_group(self.grid_btn,self.list_btn))
        self.location_box.installEventFilter(self)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack,1)
        grid = Grid()
        grid.setItemDelegate(GridDelegate(grid))
        grid.setViewMode(QListView.IconMode)
        grid.setResizeMode(QListView.Adjust)
        grid.setMovement(QListView.Static)
        grid.setIconSize(QSize(96,80))
        grid.setGridSize(GridDelegate.SIZE)
        grid.setUniformItemSizes(True)
        grid.setWordWrap(True)
        grid.setWrapping(True)
        tree = Details()
        tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        tree.setRootIsDecorated(False)
        tree.setItemsExpandable(False)
        tree.setUniformRowHeights(True)
        tree.setIconSize(QSize(25,25))
        for view in (grid, tree):
            view.setModel(self.model)
            view.enable_drop(self)
            view.setSelectionMode(QAbstractItemView.ExtendedSelection)
            view.setEditTriggers(QAbstractItemView.NoEditTriggers)
            view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
            view.setContextMenuPolicy(Qt.CustomContextMenu)
            view.customContextMenuRequested.connect(self.menu)
            view.activated.connect(self.open_index)
            view.selectionModel().selectionChanged.connect(self.count)
            view.viewport().installEventFilter(self)
            view.installEventFilter(self)
            owner.silica_preview.attach(view)
            self.stack.addWidget(view)
        tree.header().setSectionsClickable(True)
        tree.header().setSortIndicatorShown(True)
        tree.header().setSortIndicator(0,Qt.AscendingOrder)
        tree.header().sortIndicatorChanged.connect(self.sort_model)
        self.address.installEventFilter(self)
        self.status = label("", "hint")
        self.status.setTextFormat(Qt.PlainText)
        layout.addWidget(self.status)
        for listing in (self.default_model, self.large, self.virtual):
            listing.rowsInserted.connect(self.listing_changed)
            listing.rowsRemoved.connect(self.listing_changed)
            listing.layoutChanged.connect(self.listing_changed)
            listing.modelReset.connect(self.listing_changed)
            listing.directoryLoaded.connect(self.loaded)
        if not is_virtual(path) and not path.is_dir():
            path = Path.home()
        self.go(path)
        self.mode(owner.preferences.value("mode",0,type=int))

    def path_title(self, path):
        if is_virtual(path):
            return path.name or path.source.name
        return "Início" if path == Path.home() else path.name or "Sistema"

    def fit_title(self):
        # Limite a área clicável ao texto para deixar o vidro livre para arraste.
        title = self.path_title(self.path)
        metrics = self.place_name.fontMetrics()
        width = max(0,self.location_box.width()-20)
        visible = metrics.elidedText(title, Qt.ElideMiddle, width)
        self.place_name.setText(visible.replace("&","&&"))
        self.place_name.setMaximumWidth(metrics.horizontalAdvance(title)+20)

    def edit_path(self):
        self.activate()
        self.location_box.setCurrentWidget(self.address)
        text = location_text(self.path)
        self.address.setText(text)
        self.address.setFocus()
        self.address.selectAll()

    def enter_path(self):
        text = self.address.text().strip()
        if not text:
            self.stack.currentWidget().setFocus()
            return
        try:
            target = vfs.parse_location(text)
        except ValueError as error:
            self.owner.message(str(error) or "Caminho virtual inválido.")
            return
        if self.go(target):
            self.stack.currentWidget().setFocus()

    def loaded(self, path):
        sender = self.sender()
        if self.path is None or str(self.path) != path:
            return
        if sender is self.virtual or sender is self.model:
            self.invalidate_typeahead()
            if sender is self.virtual:
                self._virtual_snapshot = None
                self.apply_pending_selection()
            self.count()
            self.directoryLoaded.emit(path)

    def listing_changed(self, *args):
        self.invalidate_typeahead()
        self.count()

    def sort_model(self, column, order):
        self.invalidate_typeahead()
        self.model.sort(column, order)

    def _typeahead_names(self):
        if self.model is self.large or self.model is self.virtual:
            return self.model.search_index
        root = self.stack.currentWidget().rootIndex()
        return tuple(normalize(self.model.fileName(self.model.index(row, 0, root)))
                     for row in range(self.model.rowCount(root)))

    def _typeahead_rows(self):
        if self._typeahead_index is None:
            self._typeahead_index = self._typeahead_names()
        self.typeahead.set_index(self._typeahead_index)
        return self._typeahead_index

    def _set_typeahead_visual(self, active):
        for view in (self.stack.widget(0), self.stack.widget(1)):
            changed = False
            for widget in (view, view.viewport()):
                if bool(widget.property("typeahead")) != active:
                    widget.setProperty("typeahead", active)
                    changed = True
            if changed:
                view.style().unpolish(view)
                view.style().polish(view)
                view.viewport().update()

    def invalidate_typeahead(self):
        self._typeahead_timer.stop()
        self.typeahead.reset()
        self.typeahead.set_index(())
        self._typeahead_index = None
        if hasattr(self, "stack"):
            self._set_typeahead_visual(False)

    def finish_typeahead(self):
        view = self.stack.widget(0)
        if not self.typeahead.active and not bool(view.property("typeahead")):
            return
        self._typeahead_timer.stop()
        self.typeahead.reset()
        self._set_typeahead_visual(False)
        self.count()

    def cancel_typeahead(self, clear_selection=True):
        self.finish_typeahead()
        if clear_selection:
            view = self.stack.currentWidget()
            view.clearSelection()
            self.owner.silica_preview.cancel()
            self.count()

    def _select_typeahead_rows(self):
        view = self.stack.currentWidget()
        model = self.model
        root = view.rootIndex()
        rows = self.typeahead.rows
        selection = view.selectionModel()
        self.owner.silica_preview.cancel()
        if not rows:
            selection.clearSelection()
            self.count()
            return
        ranges = QItemSelection()
        last_column = 3 if isinstance(view, QTreeView) else 0
        first = previous = rows[0]
        for row in rows[1:]:
            if row == previous + 1:
                previous = row
                continue
            ranges.select(model.index(first, 0, root),
                          model.index(previous, last_column, root))
            first = previous = row
        ranges.select(model.index(first, 0, root),
                      model.index(previous, last_column, root))
        current = view.currentIndex()
        target_row = current.row() if current.isValid() and current.row() in rows else rows[0]
        selection.select(ranges, QItemSelectionModel.ClearAndSelect)
        target = model.index(target_row, 0, root)
        selection.setCurrentIndex(target, QItemSelectionModel.NoUpdate)
        if not view.visualRect(target).intersects(view.viewport().rect()):
            view.scrollTo(target)
        self.count()

    def _handle_typeahead_key(self, view, event):
        key = event.key()
        if event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            return False
        if key == Qt.Key_Escape and self.typeahead.active:
            self.cancel_typeahead(clear_selection=True)
            return True
        if key == Qt.Key_Backspace and self.typeahead.active:
            if self.typeahead.backspace():
                self._typeahead_timer.start()
                self._select_typeahead_rows()
            else:
                self.cancel_typeahead(clear_selection=True)
            return True
        if key in (Qt.Key_Return, Qt.Key_Enter) and self.typeahead.active:
            current = view.currentIndex()
            selected = current.isValid() and view.selectionModel().isSelected(current)
            self.finish_typeahead()
            if selected:
                self.open_index(current)
            return True
        if self.typeahead.active and key in (
                Qt.Key_Up, Qt.Key_Down, Qt.Key_Left, Qt.Key_Right,
                Qt.Key_Home, Qt.Key_End, Qt.Key_PageUp, Qt.Key_PageDown,
                Qt.Key_Tab, Qt.Key_Backtab):
            self.finish_typeahead()
            return False
        text = event.text()
        if not text or any(char < " " for char in text):
            return False
        if not self.typeahead.active:
            if not normalize(text) or not self._typeahead_rows():
                return False
            self._set_typeahead_visual(True)
        if not self.typeahead.feed(text):
            return False
        self._typeahead_timer.start()
        self._select_typeahead_rows()
        return True

    def apply_pending_selection(self):
        target = self._pending_select
        if target is None or not is_virtual(target):
            return
        if (self.model is not self.virtual or self.path is None
                or not is_virtual(self.path) or self.virtual.running):
            return
        if (target.source != self.path.source or target.layers != self.path.layers
                or target.parts[:-1] != self.path.parts or not target.parts):
            return
        self._pending_select = None
        idx = self.virtual.by_path(target)
        if idx.isValid():
            view = self.stack.currentWidget()
            view.setCurrentIndex(idx)
            view.scrollTo(idx)

    def show_location(self, location):
        if not is_virtual(location):
            self.go(location)
            return
        parent = location.parent
        self._pending_select = location
        if parent == self.path and self.model is self.virtual and not self.virtual.running:
            self.apply_pending_selection()
        else:
            self.go(parent)

    def virtual_failed(self, message):
        location = self.virtual.current
        if location is None or not is_virtual(self.path) or self.path != location:
            return
        self._pending_select = None
        self.owner.message(message)
        snapshot = self._virtual_snapshot
        self._virtual_snapshot = None
        if snapshot is None:
            if is_virtual(self.path):
                # O arquivo mudou ou sumiu durante a navegação: volte ao diretório real
                # e descarte o histórico virtual inválido.
                fallback = real_directory(self.path)
                if not fallback.is_dir():
                    fallback = Path.home()
                self.history = [fallback]
                self.position = 0
                self._skip_virtual_snapshot = True
                try:
                    self.go(fallback, remember=False)
                finally:
                    self._skip_virtual_snapshot = False
            return
        old_path, old_history, old_position = snapshot
        self.history, self.position = old_history, old_position
        if old_path is None or old_path == location:
            fallback = real_directory(location)
            if not fallback.is_dir():
                fallback = Path.home()
            self.history = self.history[:max(self.position, 0)] + [fallback]
            self.position = len(self.history) - 1
            old_path = fallback
        self._skip_virtual_snapshot = True
        try:
            self.go(old_path, remember=False)
        finally:
            self._skip_virtual_snapshot = False

    def eventFilter(self, obj, event):
        kind = event.type()
        if obj is self.location_box and kind == QEvent.Resize and self.path:
            self.fit_title()
        if obj is self.address:
            # O menu de contexto assume o foco enquanto usa a seleção do campo.
            if kind == QEvent.FocusOut and event.reason() != Qt.PopupFocusReason:
                self.location_box.setCurrentWidget(self.place_name)
            elif kind==QEvent.KeyPress and event.key()==Qt.Key_Escape:
                self.stack.currentWidget().setFocus()
                return True
        if hasattr(self, "stack") and hasattr(self, "typeahead"):
            view = self.stack.currentWidget()
            if kind == QEvent.KeyPress and obj in (view, view.viewport()):
                if self._handle_typeahead_key(view, event):
                    return True
            elif kind == QEvent.MouseButtonPress and self.typeahead.active:
                self.finish_typeahead()
            elif (kind == QEvent.FocusOut and self.typeahead.active
                  and obj in (self.stack.widget(0), self.stack.widget(1))):
                self.finish_typeahead()
        if kind in (QEvent.FocusIn, QEvent.MouseButtonPress):
            self.activate()
        return False

    def activate(self):
        page = self.parentWidget()
        if isinstance(page, QSplitter):
            page.active = self
            for i in range(page.count()):
                pane = page.widget(i)
                pane.place_name.setProperty("currentPane",pane is self)
                pane.place_name.style().unpolish(pane.place_name)
                pane.place_name.style().polish(pane.place_name)
                pane.address.setObjectName("activePath" if pane is self else "")
                pane.address.style().unpolish(pane.address)
                pane.address.style().polish(pane.address)
            self.owner.title()

    def mode(self, index):
        self.activate()
        self.finish_typeahead()
        self.owner.silica_preview.cancel()
        self.stack.setCurrentIndex(index)
        self.status.setIndent(GridDelegate.INSET if index == 0 else 6)
        for i, btn in enumerate((self.grid_btn,self.list_btn)):
            btn.setCheckable(True)
            btn.setChecked(i == index)
        self.owner.preferences.setValue("mode",index)
        self.count()

    def count(self):
        if not hasattr(self, "status"):
            return
        view = self.stack.currentWidget()
        n = self.model.rowCount(view.rootIndex())
        selected = sum(span.height() for span in view.selectionModel().selection()
                       if span.left() == 0 and span.parent() == view.rootIndex())
        if self.model is self.large and self.large.running and not n:
            self.status.setText("Carregando…")
            return
        if self.model is self.virtual and self.virtual.running and not n:
            self.status.setText("Carregando…")
            return
        suffix = "   ·   Arquivo compactado · somente leitura" if self.model is self.virtual else ""
        if self.typeahead.active:
            shown = len(self.typeahead.rows)
            self.status.setText(
                f'Busca: "{self.typeahead.query}"   ·   {shown} de {n} itens' + suffix)
            return
        self.status.setText(f"{n} itens" + (f"   ·   {selected} selecionados" if selected else "") + suffix)

    def selection(self):
        view = self.stack.currentWidget()
        return [location_for_index(self.model, i) for i in view.selectionModel().selectedIndexes()
                if i.column() == 0 and i.parent() == view.rootIndex()]

    def bind_model(self, model, use_large=False):
        self.invalidate_typeahead()
        previous = self.model
        if not use_large:
            self.large.stop()
        if previous is self.virtual and model is not self.virtual:
            self.virtual.stop()
        self.model = model
        grid = self.stack.widget(0)
        grid.setBatchSize(2048)
        grid.setLayoutMode(QListView.Batched if use_large else QListView.SinglePass)
        header = self.stack.widget(1).header()
        column, order = header.sortIndicatorSection(), header.sortIndicatorOrder()
        for i in range(2):
            view = self.stack.widget(i)
            old = view.selectionModel()
            view.setModel(model)
            old.deleteLater()
            view.selectionModel().selectionChanged.connect(self.count)
            view.selectionModel().selectionChanged.connect(self.owner.silica_preview.cancel)
            view.selectionModel().currentChanged.connect(self.owner.silica_preview.cancel)
        if model is self.virtual:
            model.column, model.order = max(0, min(3, column)), order
        else:
            model.sort(column, order)

    def _set_location_text(self, path):
        title = self.path_title(path)
        self.fit_title()
        text = location_text(path)
        if is_virtual(path):
            self.place_name.setToolTip(text+"  ·  Arquivo compactado · somente leitura  ·  Ctrl+L")
            self.address.setToolTip(text+"  ·  Arquivo compactado · somente leitura")
        else:
            self.place_name.setToolTip(text+"  ·  Ctrl+L")
            self.address.setToolTip(text)
        self.place_name.setAccessibleName("Editar caminho de "+title)
        self.address.setText(text)
        self.address.setCursorPosition(len(text))

    def go(self, path, remember=True, force=False):
        if self.owner.drag_task and self.owner.drag_task.view in (self.stack.widget(0), self.stack.widget(1)):
            self.owner.drag_task.stop.set()
        self.owner.silica_preview.cancel()
        if isinstance(path, str):
            try:
                path = vfs.parse_location(path)
            except ValueError as error:
                self.owner.message(str(error) or "Caminho inválido.")
                return False
        if is_virtual(path):
            return self.go_virtual(path, remember, force)
        path = Path(os.path.abspath(path))
        if not path.is_dir() or not os.access(path,os.R_OK|os.X_OK):
            if self.path is None and path != Path.home():
                return self.go(Path.home(), remember=False)
            self.owner.message("Você não tem permissão para acessar esta pasta." if path.is_dir() else "Esta pasta não está mais disponível.")
            return False
        if remember and path != self.path:
            self.history[self.position+1:] = [path]
            self.position += 1
        changed = self.path is not None and self.path != path
        self.invalidate_typeahead()
        self.path = path
        self._virtual_snapshot = None
        self._set_location_text(path)
        use_large = large_directory(path)
        model = self.large if use_large else self.default_model
        if model is not self.model:
            self.bind_model(model, use_large)
        root = self.model.setRootPath(str(path))
        for i in range(2):
            view = self.stack.widget(i)
            view.clearSelection()
            view.setRootIndex(root)
            view.scrollToTop()
        if changed and not use_large:
            reveal(self.stack.currentWidget().viewport())
        self.prev.setEnabled(self.position > 0)
        self.next.setEnabled(self.position < len(self.history)-1)
        self.activate()
        self.count()
        return True

    def go_virtual(self, path, remember=True, force=False):
        snapshot = None
        if not self._skip_virtual_snapshot:
            snapshot = (self.path, list(self.history), self.position)
        if remember and path != self.path:
            self.history[self.position+1:] = [path]
            self.position += 1
        changed = self.path is not None and self.path != path
        self.invalidate_typeahead()
        self._virtual_snapshot = snapshot
        self.path = path
        self._set_location_text(path)
        model = self.virtual
        if model is not self.model:
            self.bind_model(model, False)
        root = model.setRootPath(path, force=force)
        for i in range(2):
            view = self.stack.widget(i)
            view.clearSelection()
            view.setRootIndex(root)
            view.scrollToTop()
        if changed:
            reveal(self.stack.currentWidget().viewport())
        self.prev.setEnabled(self.position > 0)
        self.next.setEnabled(self.position < len(self.history)-1)
        self.activate()
        self.count()
        return True

    def refresh(self):
        if is_virtual(self.path):
            self.go(self.path, remember=False, force=True)
        else:
            self.go(self.path)

    def step(self, delta):
        new = self.position + delta
        if 0 <= new < len(self.history):
            self.position = new
            if not self.go(self.history[new], False):
                self.position -= delta

    def open_index(self, index):
        if not index.isValid():
            return
        if self.model is self.virtual:
            location = location_for_index(self.model, index)
            node = self.model.node(index)
            if location is None or node is None:
                return
            if node.kind == "dir":
                self.go(location)
                return
            if node.kind != "file":
                self.owner.message("Links e arquivos especiais de arquivos compactados não são abertos.")
                return
            entry = node.entry
            if risky_executable_entry(location, node.name, entry):
                if not Confirm(self.owner,"Abrir arquivo executável?",
                               "Este arquivo pode executar código no seu computador. "
                               "Ele será preparado em uma pasta temporária segura.","Abrir").exec():
                    return
            self.owner.start_archive_prepare(location, "smart", self)
            return
        path = Path(self.model.filePath(index))
        if path.is_symlink() and not path.exists():
            self.owner.message("O destino deste link não está mais disponível.")
            return
        if path.is_dir():
            self.go(path)
            return
        if not path.is_file() or not os.access(path,os.R_OK):
            self.owner.message("Não foi possível acessar este arquivo.")
            return
        try:
            target = vfs.open_location(path)
        except Exception as error:
            self.owner.message(str(error) or "Não foi possível abrir este arquivo.")
            return
        if target is not None:
            self.go(target)
            return
        if risky_executable_path(path):
            if not Confirm(self.owner,"Abrir arquivo executável?",
                           "Este arquivo pode executar código no seu computador.","Abrir").exec():
                return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            self.owner.message("Nenhum aplicativo abriu o arquivo.")

    def menu(self, pos):
        self.activate()
        owner = self.owner
        view = self.stack.currentWidget()
        idx = view.indexAt(pos)
        if not idx.isValid():
            view.clearSelection()
        elif not view.selectionModel().isSelected(idx):
            view.setCurrentIndex(idx)
        paths = self.selection()
        virtual = self.model is self.virtual
        menu = Menu(self)
        if idx.isValid():
            menu.addAction("Abrir",lambda:self.open_index(idx))
            if virtual:
                location = location_for_index(self.model, idx)
                node = self.model.node(idx)
                if node is not None and node.kind == "dir":
                    menu.addAction("Abrir em nova aba",lambda:owner.new_tab(location))
                    menu.addAction("Abrir em outro painel",lambda:owner.split_with(location))
                menu.addSeparator()
                menu.addAction("Copiar",owner.copy)
                menu.addAction("Extrair seleção…",owner.extract_selection)
                menu.addAction("Extrair todo o arquivo compactado…",owner.extract_all)
                if owner.other() and paths and not is_virtual(owner.other().path):
                    menu.addAction("Extrair seleção para o outro painel",
                                   lambda:owner.start_extract(paths,owner.other().path,False))
                menu.addAction("Detalhes    Alt+Enter",owner.details)
                menu.addSeparator()
                menu.addAction("Mostrar ocultos",owner.hidden).setCheckable(True)
                menu.actions()[-1].setChecked(owner.show_hidden)
                menu.addAction("Pesquisar no arquivo compactado…    Ctrl+F",owner.search_archive)
                menu.addAction("Atualizar    F5",owner.refresh)
            else:
                path = Path(self.model.filePath(idx))
                if path.is_dir():
                    menu.addAction("Abrir em nova aba",lambda:owner.new_tab(path))
                    owner.favorite_action(menu,path)
                    colors = Menu(menu, "Cor da pasta")
                    menu.addMenu(colors)
                    for name, code in COLORS.items():
                        colors.addAction(folder(code), name, lambda checked=False,c=code:owner.color(path,c))
                    colors.addAction("Restaurar padrão",lambda:owner.color(path,None))
                menu.addSeparator()
                menu.addAction("Copiar",owner.copy)
                menu.addAction("Cópia segura para…",owner.choose_copy)
                menu.addAction("Mover para…",owner.move)
                if owner.other():
                    menu.addAction("Copiar para o outro painel",lambda:owner.start_copy(paths,owner.other().path))
                if len(paths)==1:
                    menu.addAction("Renomear",owner.rename)
                menu.addAction("Detalhes    Alt+Enter",owner.details)
                menu.addAction("Mover para a lixeira",owner.trash)
                menu.addSeparator()
                menu.addAction("Nova pasta",owner.mkdir)
                menu.addAction("Colar com verificação",owner.paste).setEnabled(owner.can_paste())
                menu.addAction("Mostrar ocultos",owner.hidden).setCheckable(True)
                menu.actions()[-1].setChecked(owner.show_hidden)
        elif virtual:
            menu.addAction("Extrair todo o arquivo compactado…",owner.extract_all)
            menu.addAction("Pesquisar no arquivo compactado…    Ctrl+F",owner.search_archive)
            menu.addSeparator()
            menu.addAction("Mostrar ocultos",owner.hidden).setCheckable(True)
            menu.actions()[-1].setChecked(owner.show_hidden)
            menu.addAction("Atualizar    F5",owner.refresh)
        else:
            menu.addAction("Nova pasta",owner.mkdir)
            menu.addAction("Colar com verificação",owner.paste).setEnabled(owner.can_paste())
            menu.addAction("Mostrar ocultos",owner.hidden).setCheckable(True)
            menu.actions()[-1].setChecked(owner.show_hidden)
        menu.exec(view.viewport().mapToGlobal(pos))
        menu.deleteLater()


class Atlas(Window):
    def __init__(self, path=None, scan=True):
        super().__init__("Atlas", app_id="Atlas", light=True, theme_switch=True, opacity_switch=True)
        self.passwords = PasswordSession(self)
        # Restrinja o arquivo antes de gravar caminhos de favoritos.
        config = Path(self.preferences.fileName())
        try:
            config.parent.mkdir(exist_ok=True,parents=True,mode=0o700)
            fd = os.open(config,os.O_CREAT|os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
            try:
                info = os.fstat(fd)
                if stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1:
                    os.fchmod(fd,0o600)
            finally:
                os.close(fd)
        except OSError:
            print("Atlas não conseguiu restringir as permissões das preferências.",file=sys.stderr)
        self.resize(1140,740)
        self.setMinimumSize(730,490)
        self.body.setSpacing(2)
        self.caption.setObjectName("atlasCaption")
        self.docked = None
        self.brand = QLabel()
        self.brand.setPixmap(symbol("atlas",self.light).pixmap(22,22))
        self.titlebar.layout().insertWidget(0,self.brand)
        self.titlebar.layout().insertSpacing(1,2)
        self.brand.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.titlebar.layout().setContentsMargins(8,0,0,0)
        self.titlebar.layout().setSpacing(2)
        self.header_slot = QWidget()
        self.header_slot_layout = QHBoxLayout(self.header_slot)
        self.header_slot_layout.setContentsMargins(0,0,4,0)
        self.titlebar.layout().insertWidget(3,self.header_slot,1)
        self.header.setSpacing(6)
        self.tint = QColor("#84a7bf")
        self.previews = Previews(self)
        self.silica_preview = SilicaPreview(self)
        for key in self.preferences.allKeys():
            if key.startswith("folders/") and key.endswith("/color"):
                self.preferences.setValue(color_key(key[7:-6]),self.preferences.value(key))
                self.preferences.remove(key)
        self.show_hidden = self.preferences.value("hidden",False,type=bool)
        self.transfer = self.operation = None
        self.drag_task = None
        self.disk_data = []
        self.scanner = QProcess(self)
        self.scanner.finished.connect(self.scanned)
        self.scanner.errorOccurred.connect(lambda:self.message("Não foi possível listar os discos."))
        self.options_button = tool("more","Opções",self.options,self.light)
        self.header.insertWidget(0,tool_group(
            tool("add","Nova aba · Ctrl+T",self.new_tab,self.light),
            tool("split","Dividir ou reunir · F3",self.split,self.light),
            self.options_button))
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.setTabBarAutoHide(True)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.setMovable(True)
        self.tabs.setTabsClosable(False)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self.title)
        self.favorites = self.preferences.value("favorites",[],type=list)
        self.sidebar = QListWidget()
        self.disks = QListWidget()
        self.rail = Surface(recessed=True)
        side = self.rail.body
        side.setSpacing(4)
        for view,title,weight in ((self.sidebar,"Favoritos",3),(self.disks,"Discos",2)):
            view.setObjectName("side" if view is self.sidebar else "drives")
            view.setAccessibleName(title)
            view.setFixedWidth(208)
            view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
            view.setIconSize(QSize(19,19))
            view.itemClicked.connect(self.visit)
            view.installEventFilter(self)
            view.setContextMenuPolicy(Qt.CustomContextMenu)
            section = label(title.upper(), "section")
            side.addWidget(section)
            side.addWidget(view,weight)
        self.sidebar.customContextMenuRequested.connect(self.favorite_menu)
        self.disks.customContextMenuRequested.connect(self.disk_menu)
        main = QHBoxLayout()
        main.setSpacing(SURFACE_GAP)
        main.addWidget(self.rail)
        self.workspace = Surface()
        self.workspace.body.addWidget(self.tabs,1)
        main.addWidget(self.workspace,1)
        self.body.addLayout(main,1)
        footer = QHBoxLayout()
        self.info = label("", "hint")
        self.info.setTextFormat(Qt.PlainText)
        self.info.setWordWrap(True)
        self.info.hide()
        self.progress = QProgressBar()
        self.progress.setRange(0,100)
        self.progress.setFixedHeight(8)
        self.progress.setTextVisible(False)
        self.copy_box = QWidget()
        track = QVBoxLayout(self.copy_box)
        track.setContentsMargins(8,4,8,4)
        self.phase = label("", "hint")
        self.phase.setTextFormat(Qt.PlainText)
        track.addWidget(self.phase)
        track.addWidget(self.progress)
        self.copy_box.hide()
        self.cancel = Button("Cancelar")
        self.cancel.clicked.connect(self.stop_copy)
        self.progress.hide()
        self.cancel.hide()
        self.undo_items = []
        self.undo_button = Button("Desfazer")
        self.undo_button.clicked.connect(self.undo)
        self.undo_button.hide()
        footer.addWidget(self.info,1)
        footer.addWidget(self.undo_button)
        footer.addWidget(self.copy_box,3)
        footer.addWidget(self.cancel)
        self.workspace.body.setSpacing(4)
        self.workspace.body.addLayout(footer)
        self.build_side()
        self.new_tab(path or Path.home())
        self.setFocus()
        self.shortcuts()
        self.timer = QTimer(self,interval=6000)
        self.timer.timeout.connect(self.scan)
        if scan:
            self.scan()
            self.timer.start()

    def paintEvent(self,event):
        # O interior da Surface é opaco e será pintado pelo próprio painel.
        # Preserve o vidro e a sombra nas bordas arredondadas.
        if hasattr(self,"workspace") and self.workspace.isVisible():
            inner = self.workspace.rect().adjusted(9,9,-9,-12)
            inner.moveTopLeft(self.workspace.mapTo(self,inner.topLeft()))
            if inner.contains(event.rect()):
                return
        super().paintEvent(event)
        if not self.light or not hasattr(self,"tint"):
            return
        area = self.rect() if self.isMaximized() else self.rect().adjusted(15,15,-15,-20)
        glow = QRadialGradient(area.left()+120,area.top()+65,area.width()*.82)
        tint = QColor(self.tint)
        tint.setAlpha(28)
        glow.setColorAt(0,tint)
        tint.setAlpha(0)
        glow.setColorAt(1,tint)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setBrush(glow)
            painter.setPen(Qt.NoPen)
            radius = 0 if self.isMaximized() else self.radius
            painter.drawRoundedRect(area,radius,radius)

    def sync_place(self):
        if not self.page():
            return
        path = self.pane().path
        self.sidebar.clearSelection()
        self.disks.clearSelection()
        if not is_virtual(path):
            for item in self.places():
                target = item.data(Qt.UserRole)
                if isinstance(target,dict):
                    target = target.get("mountpoint")
                if target == str(path):
                    item.setSelected(True)
                    break
        color_path = real_directory(path) if is_virtual(path) else path
        tint = QColor(self.preferences.value(color_key(color_path),"#84a7bf"))
        if self.tint == tint:
            return
        self.tint = tint
        self.update()

    def extra_style(self):
        rgb = "32,56,65" if self.light else Dark.control_rgb
        ink = "#263e4c" if self.light else Dark.text
        soft = "#516671" if self.light else Dark.muted
        section = "#354e5b" if self.light else soft
        selection = "rgba(65,123,162,38)" if self.light else Dark.accent
        edge = "rgba(65,123,162,98)" if self.light else Dark.border
        match = "rgba(47,102,138,62)" if self.light else Dark.match
        match_edge = "#2f668a" if self.light else Dark.match_border
        tab = f"rgba({rgb},23)" if self.light else Dark.accent
        return f"""
        QTabWidget::pane, QListView, QTreeView, QStackedWidget, QHeaderView {{border:none;outline:none}}
        QPushButton#placeName {{color:{soft};text-align:left;padding:3px 8px}}
        QPushButton#placeName[currentPane="true"] {{color:{ink}}}
        QLabel#atlasCaption {{font-size:15px;font-weight:600}}
        QLabel#section {{font-size:12px;font-weight:600;letter-spacing:1px;color:{section};padding:4px 10px}}
        QToolButton:focus, QPushButton#placeName:focus {{border:1px solid {soft}}}
        QListWidget#side::item:selected {{background:{selection};border-color:{edge};color:{ink};font-weight:600}}
        QTabBar::tab {{color:{soft};padding:3px 10px;border-radius:11px;margin:1px}}
        QTabBar::tab:selected, QToolButton:checked {{background:{tab};color:{ink}}}
        QToolButton {{border:none;border-radius:15px}}
        QToolButton:hover, QTabBar::tab:hover {{background:rgba({rgb},17)}}
        QLineEdit {{padding:4px 9px; border-radius:12px; background:rgba({rgb},10);border:1px solid transparent}}
        QLineEdit#activePath {{border-color:rgba({rgb},43)}}
        QLineEdit:focus {{border-color:{soft}}}
        QListView::item,QTreeView::item {{border:1px solid transparent;border-radius:10px;padding:4px}}
        QListView::item:hover,QTreeView::item:hover {{background:rgba({rgb},14)}}
        QListView::item:selected,QTreeView::item:selected {{background:{selection};border-color:{edge};color:{ink}}}
        QListView[typeahead="true"]::item:selected,QTreeView[typeahead="true"]::item:selected {{background:{match};border-color:{match_edge};color:{ink}}}
        QListWidget#side::item {{padding:4px 8px; margin:1px}}
        QListWidget#drives::item {{padding:0px; margin:0px}}
        QHeaderView::section {{padding:6px; color:{soft}; background:transparent; border:none}}
        QSplitter::handle {{background:rgba({rgb},24);margin:4px 0}}
        QProgressBar {{border:none;border-radius:6px;background:rgba({rgb},20);text-align:center}}
        QProgressBar::chunk {{background:rgba({rgb},175);border-radius:4px}}
        QProgressBar#space {{background:rgba({rgb},27);border-radius:2px}}
        QProgressBar#space::chunk {{background:rgba({rgb},118);border-radius:2px}}
        QLabel#diskSpace {{font-size:12px;color:{soft}}}
        """

    def set_light(self,enabled,*,remember=True):
        super().set_light(enabled,remember=remember)
        if hasattr(self,"sidebar"):
            self.silica_preview.cancel()
            self.brand.setPixmap(symbol("atlas",self.light).pixmap(22,22))
            self.build_side()
            for b in self.findChildren(QToolButton):
                if key := b.property("symbol"):
                    b.setIcon(symbol(key,self.light))

    def message(self,text):
        self.undo_button.hide()
        self.info.setText(str(text))
        self.info.setVisible(bool(self.info.text()) and self.copy_box.isHidden())

    def page(self):
        return self.tabs.currentWidget()

    def pane(self):
        return self.page().active

    def other(self):
        page = self.page()
        if page.count()==2:
            return page.widget(1-page.indexOf(page.active))

    def resizeEvent(self,event):
        super().resizeEvent(event)
        self.align_header()

    def align_header(self):
        if self.docked is None:
            self.caption.setMaximumWidth(16777215)
            return
        # Alinhe Voltar com a margem interna do painel de arquivos.
        aligned = self.rail.width() - 18
        self.caption.setFixedWidth(max(76, min(aligned, self.width() - 720)))

    def sync_header(self):
        page = self.page()
        current = page.widget(0) if page and page.count()==1 else None
        if page and page.count() == 2:
            # Dê respiro ao puxador central sem deslocar as vistas.
            page.widget(0).bar.layout().setContentsMargins(0,0,5,0)
            page.widget(1).bar.layout().setContentsMargins(5,0,0,0)
        if self.docked is current:
            return
        if self.docked:
            old = self.docked
            old.layout().insertWidget(0,old.bar)
            old.bar.show()
        self.docked = current
        self.header_slot.setVisible(current is not None)
        if current:
            current.bar.layout().setContentsMargins(0,0,0,0)
            self.header_slot_layout.addWidget(current.bar)
            current.bar.show()
        else:
            self.caption.setMinimumWidth(0)
        self.align_header()

    def title(self):
        page = self.page()
        if page:
            self.sync_header()
            names = [self.pane_title(page.widget(i).path) for i in range(page.count())]
            self.tabs.setTabText(self.tabs.currentIndex(),"  ·  ".join(names).replace("&","&&"))
            tip = location_text(page.active.path)
            if is_virtual(page.active.path):
                tip += "  ·  Arquivo compactado · somente leitura"
            self.tabs.setTabToolTip(self.tabs.currentIndex(),tip)
            self.sync_place()

    def pane_title(self, path):
        if is_virtual(path):
            return path.name or path.source.name or "/"
        return path.name or "/"

    def new_tab(self,path=None):
        page = QSplitter(Qt.Horizontal)
        page.setChildrenCollapsible(False)
        page.setHandleWidth(2)
        pane = Pane(self,path or self.pane().path)
        page.addWidget(pane)
        page.active = pane
        self.tabs.setCurrentIndex(self.tabs.addTab(page,"Atlas"))
        close = tool("close", "Fechar aba", lambda: self.close_tab(self.tabs.indexOf(page)), self.light)
        close.setFixedSize(24,24)
        close.setIconSize(QSize(14,14))
        bar = self.tabs.tabBar()
        bar.setTabButton(self.tabs.indexOf(page),bar.ButtonPosition.RightSide,close)
        pane.activate()
        pane.stack.currentWidget().setFocus()

    def close_tab(self,index):
        if self.tabs.count()==1:
            self.close()
            return
        page = self.tabs.widget(index)
        self.tabs.removeTab(index)
        page.deleteLater()

    def split(self):
        self.silica_preview.cancel()
        page = self.page()
        if other := self.other():
            other.setParent(None)
            other.deleteLater()
        else:
            pane = Pane(self,self.pane().path)
            page.addWidget(pane)
            page.setSizes([500,500])
            pane.activate()
        self.title()

    def split_with(self, path):
        page = self.page()
        other = self.other()
        if other:
            other.go(path)
            other.activate()
        else:
            pane = Pane(self, path)
            page.addWidget(pane)
            page.setSizes([500,500])
            pane.activate()
        self.title()

    def toggle_previews(self,enabled):
        self.previews.enabled = enabled
        self.preferences.setValue("previews",enabled)
        self.purge_previews()

    def purge_previews(self):
        self.silica_preview.clear()
        self.previews.clear()
        for pane in self.findChildren(Pane):
            pane.stack.currentWidget().viewport().update()

    def options(self):
        menu = Menu(self)
        pane = self.pane()
        virtual = is_virtual(pane.path)
        if not virtual:
            self.favorite_action(menu,pane.path)
        menu.addAction("Detalhes    Alt+Enter",self.details)
        if virtual:
            menu.addAction("Extrair seleção…",self.extract_selection).setEnabled(bool(pane.selection()))
            menu.addAction("Extrair todo o arquivo compactado…",self.extract_all)
            menu.addAction("Pesquisar no arquivo compactado…    Ctrl+F",self.search_archive)
        else:
            menu.addAction("Nova pasta    Ctrl+Shift+N",self.mkdir)
            menu.addAction("Cópia segura para…",self.choose_copy).setEnabled(bool(pane.selection()))
        menu.addSeparator()
        hidden = menu.addAction("Mostrar ocultos    Ctrl+H",self.hidden)
        hidden.setCheckable(True)
        hidden.setChecked(self.show_hidden)
        menu.addAction("Silica Preview…",self.silica_preview.configure)
        preview = menu.addAction("Mostrar miniaturas")
        preview.setCheckable(True)
        preview.setChecked(self.previews.enabled)
        preview.triggered.connect(self.toggle_previews)
        menu.addAction("Limpar miniaturas da memória",self.purge_previews)
        menu.addAction("Atualizar discos    F5",self.refresh)
        button = self.options_button
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))
        menu.deleteLater()

    def shortcuts(self):
        actions = {"Alt+Return":self.details,"Alt+Enter":self.details,"Ctrl+D":self.favorite_current,
                   "Ctrl+T":self.new_tab,"Ctrl+W":lambda:self.close_tab(self.tabs.currentIndex()),
                   "F3":self.split,"Ctrl+L":self.location,"Ctrl+H":self.hidden,
                   "Ctrl+Shift+N":self.mkdir,"Ctrl+1":lambda:self.pane().mode(0),
                   "Ctrl+2":lambda:self.pane().mode(1),"Alt+Up":lambda:self.pane().go(self.pane().path.parent),
                   "Alt+Left":lambda:self.pane().step(-1),"Alt+Right":lambda:self.pane().step(1),
                   "Ctrl+C":self.copy,"Ctrl+V":self.paste,"F2":self.rename,
                   "Ctrl+F":self.search_archive,
                   "Delete":self.trash,"F5":self.refresh}
        for key,fn in actions.items():
            QShortcut(QKeySequence(key),self,activated=fn)

    def location(self):
        self.pane().edit_path()

    def filters(self):
        flags = QDir.AllEntries|QDir.NoDotAndDotDot|QDir.System
        return flags|QDir.Hidden if self.show_hidden else flags

    def hidden(self):
        self.show_hidden = not self.show_hidden
        self.preferences.setValue("hidden",self.show_hidden)
        for listing in self.findChildren(LargeFiles):
            listing.reload()
        for model in self.findChildren(Files):
            model.setFilter(self.filters())
        for listing in self.findChildren(VirtualFiles):
            listing.reload()

    def refresh(self):
        self.scan()
        self.pane().refresh()

    def color(self,path,code):
        if is_virtual(path):
            return
        key = color_key(path)
        if code:
            self.preferences.setValue(key,code)
        else:
            self.preferences.remove(key)
        for model in self.findChildren(Files):
            model.refresh_icon(str(path))
        self.sync_place()

    def mkdir(self):
        if is_virtual(self.pane().path):
            self.message("Não é possível criar pastas dentro de um arquivo compactado (somente leitura).")
            return
        name = ask(self,"Nova pasta")
        if name:
            try:
                destination(self.pane().path,name).mkdir()
            except (OSError,ValueError) as exc:
                self.message(explain(exc))

    def rename(self):
        if is_virtual(self.pane().path):
            self.message("Não é possível renomear dentro de um arquivo compactado (somente leitura).")
            return
        paths = self.pane().selection()
        if len(paths)!=1:
            return
        path = paths[0]
        name = path.name
        while True:
            name = ask(self,"Renomear",name)
            if not name or name == path.name:
                return
            try:
                target = destination(path.parent,name)
                if os.path.lexists(target):
                    raise FileExistsError
                if path.is_file() and path.suffix.lower() != target.suffix.lower():
                    if not Confirm(self,"Alterar extensão?",
                                   "Alterar a extensão pode tornar o arquivo inutilizável.","Alterar").exec():
                        return
                publish(path,target)
                self.relocated(path,target)
                self.offer_undo("Item renomeado.",[(target,path,identity(target.lstat()),None)])
                return
            except FileExistsError:
                if not Confirm(self,"Renomear","Este nome já está em uso.","Escolher outro nome").exec():
                    return
            except (OSError,ValueError) as exc:
                self.message(explain(exc))
                return

    def relocated(self,old,new):
        self.relocate_favorites(old,new)
        if code := self.preferences.value(color_key(old)):
            self.color(new,code)
            self.color(old,None)

    def offer_undo(self,text,items):
        self.message(text)
        self.undo_items = items
        self.undo_button.setVisible(bool(items) and self.copy_box.isHidden())

    def undo(self):
        if self.transfer or self.operation:
            return
        pending = []
        problem = ""
        for current,original,stamp,metadata in self.undo_items:
            try:
                if not original.parent.is_dir():
                    raise ValueError("O local original deste arquivo não existe mais.")
                if os.path.lexists(original):
                    raise ValueError("Já existe um arquivo com este nome no local original.")
                if identity(current.lstat()) != stamp:
                    raise ValueError("O item mudou. Confira o conteúdo antes de restaurar.")
                publish(current,original)
            except (OSError,ValueError) as exc:
                pending.append((current,original,stamp,metadata))
                problem = explain(exc)
                continue
            if metadata:
                info,signature = metadata
                try:
                    if identity(info.lstat()) == signature:
                        info.unlink()
                except OSError:
                    problem = "Item restaurado. Atualize a lixeira."
            else:
                self.relocated(current,original)
        self.offer_undo(problem or "Operação desfeita.",pending)

    def trash(self):
        if is_virtual(self.pane().path):
            self.message("Não é possível excluir itens de um arquivo compactado (somente leitura).")
            return
        paths = self.pane().selection()
        if not paths:
            return
        receipts = []
        failed = done = 0
        reason = ""
        for path in paths:
            item = QFile(str(path))
            if not item.moveToTrash():
                failed += 1
                if item.error() == QFile.PermissionsError:
                    reason = "Você não tem permissão para modificar este arquivo."
                elif item.error() == QFile.ResourceError:
                    reason = "Não há espaço suficiente no destino."
                continue
            done += 1
            current = Path(item.fileName())
            if current.parent.name != "files" or not current.is_absolute():
                continue
            info = current.parent.parent/"info"/(current.name+".trashinfo")
            try:
                receipts.append((current,path,identity(current.lstat()),(info,identity(info.lstat()))))
            except OSError:
                pass
        if failed == len(paths):
            text = reason or "Este local não oferece suporte à lixeira. Confira também as permissões do local."
        elif failed:
            text = f"Alguns itens não puderam ser excluídos. {done} enviado(s) à lixeira."
        else:
            text = f"{done} item(ns) enviado(s) à lixeira."
        if len(receipts) < done:
            text += " Para restaurar todos, abra a lixeira."
        self.offer_undo(text,receipts)

    def pick_destination(self, moving=False, extraction=False):
        dialog = Destination(self,moving,extraction)
        target = dialog.path if dialog.exec() == QDialog.Accepted else None
        dialog.deleteLater()
        return target

    def move(self):
        if is_virtual(self.pane().path):
            self.message("Não é possível mover itens de um arquivo compactado (somente leitura).")
            return
        paths = self.pane().selection()
        if paths and (target := self.pick_destination(True)):
            self.move_to(paths,target)

    def move_to(self,paths,target):
        if any(is_virtual(path) for path in paths) or is_virtual(target):
            self.message("Itens de arquivos compactados são somente leitura. Use Extrair para copiá-los.")
            return
        if self.transfer or self.operation:
            self.message("Aguarde o término da operação atual.")
            return
        decisions = Decisions(lambda *args: conflict(self,*args))
        completed = []
        def moved(old,new):
            self.relocated(old,new)
            completed.append((old,new))
        try:
            # Só um movimento simples permite desfazer sem reconstruir uma mesclagem.
            reversible = len(paths)==1 and not os.path.lexists(Path(target)/paths[0].name)
            move_items(paths,Path(target),decisions,publish,moved)
            receipts = []
            if reversible and len(completed)==1:
                old,new = completed[0]
                receipts.append((new,old,identity(new.lstat()),None))
            self.offer_undo(f"{len(completed)} item(ns) movido(s). {decisions.skipped} ignorado(s).",receipts)
        except InvalidMove as exc:
            notice = Confirm(self,"Mover pasta",str(exc),"Fechar")
            notice.layout().itemAt(2).layout().itemAt(1).widget().hide()
            notice.setAttribute(Qt.WA_DeleteOnClose)
            notice.open()
        except Cancelled:
            self.message(f"Movimentação cancelada. {len(completed)} item(ns) movido(s).")
        except (OSError,ValueError) as exc:
            self.message(explain(exc) + (f" {len(completed)} item(ns) já movido(s)." if completed else ""))

    def copy(self):
        paths = self.pane().selection()
        if not paths:
            return
        data = QMimeData()
        if is_virtual(paths[0]):
            data.setData(VIRTUAL_MIME, encode_locations(paths))
            QApplication.clipboard().setMimeData(data)
            self.message(f"{len(paths)} item(ns) virtuais para copiar. Escolha uma pasta real e use Ctrl+V.")
            return
        data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        QApplication.clipboard().setMimeData(data)
        self.message(f"{len(paths)} item(ns) para copiar. Escolha o destino e use Ctrl+V.")

    def clipboard_virtual(self):
        data = QApplication.clipboard().mimeData()
        if not data or not data.hasFormat(VIRTUAL_MIME):
            return None
        return decode_locations(bytes(data.data(VIRTUAL_MIME)))

    def can_paste(self):
        data = QApplication.clipboard().mimeData()
        if not data:
            return False
        if data.hasFormat(VIRTUAL_MIME):
            return decode_locations(bytes(data.data(VIRTUAL_MIME))) is not None
        return bool(data.hasUrls() and all(url.isLocalFile() and not url.host() for url in data.urls()))

    def paste(self):
        if is_virtual(self.pane().path):
            self.message("Não é possível colar dentro de um arquivo compactado (somente leitura).")
            return
        if not self.can_paste():
            return
        target = Path(self.pane().path)
        locations = self.clipboard_virtual()
        if locations is not None:
            if locations:
                self.start_extract(locations, target, False)
            else:
                self.message("A área de transferência virtual está vazia.")
            return
        self.start_copy([Path(u.toLocalFile()) for u in QApplication.clipboard().mimeData().urls()], target)

    def choose_copy(self):
        if is_virtual(self.pane().path):
            self.extract_selection()
            return
        paths = self.pane().selection()
        target = self.pick_destination()
        if target:
            self.start_copy(paths,Path(target))

    def extraction_target(self):
        target = self.pick_destination(extraction=True)
        return Path(target) if target else None

    def extract_selection(self):
        pane = self.pane()
        if not is_virtual(pane.path):
            return
        locations = pane.selection()
        if not locations:
            self.message("Selecione os itens que deseja extrair.")
            return
        target = self.extraction_target()
        if target is not None:
            self.start_extract(locations, target, False)

    def extract_all(self):
        pane = self.pane()
        if not is_virtual(pane.path):
            return
        root = VirtualPath(pane.path.source, pane.path.layers, ())
        target = self.extraction_target()
        if target is not None:
            self.start_extract([root], target, True)

    def search_archive(self):
        pane = self.pane()
        if not is_virtual(pane.path):
            self.message("A pesquisa está disponível dentro de arquivos compactados.")
            return
        from archive_search import ArchiveSearch
        dialog = ArchiveSearch(self, pane.path)
        if dialog.exec() == QDialog.Accepted and dialog.chosen is not None:
            if getattr(dialog, "chosen_kind", None) == "dir":
                pane.go(dialog.chosen)
            else:
                pane.show_location(dialog.chosen)
        dialog.deleteLater()

    def start_copy(self,paths,target):
        if is_virtual(target) or any(is_virtual(path) for path in paths):
            self.message("Itens de arquivos compactados são somente leitura. Use Extrair para copiá-los.")
            return
        if self.operation:
            self.message("Aguarde o disco ficar pronto.")
            return
        if self.transfer:
            self.message("Há uma cópia em andamento.")
            return
        if not paths:
            return
        self.progress.setRange(0,0)
        self.phase.setText("Preparando a cópia segura…")
        self.copy_box.show()
        self.progress.show()
        self.cancel.show()
        self.message("")
        self.info.hide()
        self.transfer = Copy(paths,target,self)
        self.transfer.event.connect(self.copy_status)
        self.transfer.finished.connect(self.end_copy)
        self.transfer.start()

    def start_extract(self,locations,target,all_contents=False):
        if self.operation:
            self.message("Aguarde o disco ficar pronto.")
            return
        if self.transfer:
            self.message("Há uma operação em andamento.")
            return
        if not locations:
            return
        target = Path(target)
        if not target.is_dir():
            self.message("Escolha uma pasta real existente como destino.")
            return
        self.progress.setRange(0,0)
        self.phase.setText("Preparando a extração segura…")
        self.copy_box.show()
        self.progress.show()
        self.cancel.show()
        self.message("")
        self.info.hide()
        job = ArchiveExtract(locations, target, self, all_contents)
        self.transfer = job
        job.event.connect(self.copy_status)
        job.finished.connect(self.end_copy)
        job.start()

    def start_archive_prepare(self, location, action, pane):
        if self.operation:
            self.message("Aguarde o disco ficar pronto.")
            return
        if self.transfer:
            self.message("Há uma operação em andamento.")
            return
        self.progress.setRange(0,0)
        self.phase.setText("Preparando arquivo…")
        self.copy_box.show()
        self.progress.show()
        self.cancel.show()
        self.message("")
        self.info.hide()
        job = ArchivePrepare(location, action, self, limit=OPEN_ARCHIVE_LIMIT)
        job.pane = pane
        self.transfer = job
        job.event.connect(self.copy_status)
        job.finished.connect(self.end_copy)
        job.start()

    def open_prepared(self, path):
        if not os.path.isfile(path):
            self.message("O arquivo temporário não está mais disponível.")
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            self.message("Nenhum aplicativo abriu o arquivo.")

    def copy_status(self,key,value):
        if key=="conflict":
            kind,source,target,ready,result = value
            try:
                if self.transfer and not self.transfer.stop.is_set():
                    result.append(conflict(self,kind,source,target))
            finally:
                ready.set()
        elif key=="progress":
            self.progress.setRange(0,100)
            self.progress.setValue(int(value))
        elif key=="detail":
            if self.transfer and self.transfer.stop.is_set():
                return
            stage,index,count,done,total = value
            percent = min(99,int(done*100/max(total,1)))
            shown_total = total if getattr(self.transfer,"raw_total",False) else total//2
            self.phase.setText(f"{stage}   ·   {index} de {count}   ·   {size_text(shown_total)} no total   ·   {percent}%")
        elif key=="navigate":
            job = self.transfer if getattr(self.transfer,"pane",None) is not None else self.sender()
            pane = getattr(job,"pane",None)
            if pane is not None:
                pane.go(value)
        elif key=="open_ready":
            self.open_prepared(value)
        else:
            self.message(value)

    def stop_copy(self):
        if self.transfer:
            self.transfer.stop.set()
            self.phase.setText("Cancelando…")

    def end_copy(self):
        if self.transfer is not None:
            self.transfer.deleteLater()
        self.transfer = None
        self.copy_box.hide()
        self.info.setVisible(bool(self.info.text()))
        self.progress.hide()
        self.cancel.hide()
        if self.timer.isActive():
            self.scan()

    def details(self):
        try:
            dialog = DetailsDialog(self,self.pane().selection() or [self.pane().path])
            dialog.setAttribute(Qt.WA_DeleteOnClose)
            dialog.open()
        except (OSError, ValueError) as exc:
            self.message(explain(exc))
        except Exception as exc:
            self.message(str(exc) or "Não foi possível abrir os detalhes.")

    def places(self):
        for view in (self.sidebar,self.disks):
            for i in range(view.count()):
                yield view.item(i)

    def favorite_action(self,menu,path):
        if str(path) not in self.standard:
            title = "Remover dos favoritos" if str(path) in self.favorites else "Adicionar aos favoritos"
            menu.addAction(title,lambda:self.toggle_favorite(path))

    def favorite_current(self):
        if is_virtual(self.pane().path):
            self.message("Arquivos compactados não podem ser adicionados aos favoritos.")
            return
        paths = self.pane().selection()
        path = paths[0] if len(paths)==1 and paths[0].is_dir() else self.pane().path
        self.toggle_favorite(path)

    def relocate_favorites(self,old,new):
        updated = [str(new / Path(p).relative_to(old)) if Path(p).is_relative_to(old) else p for p in self.favorites]
        if updated != self.favorites:
            self.favorites = list(dict.fromkeys(updated))
            self.preferences.setValue("favorites",self.favorites)
            self.build_side()

    def toggle_favorite(self,path):
        if is_virtual(path):
            self.message("Arquivos compactados não podem ser adicionados aos favoritos.")
            return
        key = str(path)
        if key in self.standard:
            self.message("Esta pasta já está nos favoritos padrão.")
            return
        adding = key not in self.favorites
        if adding:
            self.favorites.append(key)
        else:
            self.favorites.remove(key)
        self.preferences.setValue("favorites",self.favorites)
        self.build_side()
        if adding:
            self.sidebar.scrollToBottom()
        self.message("Pasta adicionada aos favoritos." if adding else "Atalho removido dos favoritos.")

    def favorite_menu(self,pos):
        item = self.sidebar.itemAt(pos)
        path = item.data(Qt.UserRole) if item else None
        if path in self.favorites:
            menu = Menu(self)
            self.favorite_action(menu,Path(path))
            menu.exec(self.sidebar.viewport().mapToGlobal(pos))
            menu.deleteLater()

    def build_side(self):
        self.sidebar.clear()
        def add(text,key,value,hint):
            item = QListWidgetItem(symbol(key,self.light),text)
            item.setData(Qt.UserRole,value)
            item.setToolTip(hint)
            self.sidebar.addItem(item)
        seen = set()
        for name,key,loc in (("Início","home","Home"),("Área de trabalho","desktop","Desktop"),
                             ("Documentos","file","Documents"),("Downloads","download","Download"),
                             ("Imagens","photo","Pictures"),("Músicas","music","Music"),
                             ("Vídeos","video","Movies")):
            path = QStandardPaths.writableLocation(getattr(QStandardPaths,loc+"Location"))
            if path and path not in seen and Path(path).is_dir():
                add(name,key,path,path)
                seen.add(path)
        self.standard = seen
        add("Lixeira","trash",None,"Ver e restaurar itens excluídos")
        self.sidebar.item(self.sidebar.count()-1).setData(Qt.UserRole+1,"trash")
        for path in self.favorites:
            if path not in seen:
                add(Path(path).name or "/", "folder", path, path)
        self.build_disks()

    def build_disks(self):
        scroll = self.disks.verticalScrollBar().value()
        self.disks.clear()
        root = next((d for d in self.disk_data if d["mountpoint"]=="/"),None)
        entries = [root or {"mountpoint":"/","fstype":"","size":"","name":"Sistema"}]
        entries.extend(d for d in self.disk_data if d["mountpoint"]!="/")
        for d in entries:
            point = d["mountpoint"]
            name = "Sistema" if point=="/" else d.get("label") or d["name"]
            if name.startswith("luks-"):
                name = "Volume"
            locked = d["fstype"]=="crypto_LUKS"
            icon = symbol("lock" if locked else "disk",self.light)
            item = QListWidgetItem()
            item.setData(Qt.AccessibleTextRole,name)
            item.setData(Qt.UserRole+2,name)
            item.setData(Qt.UserRole+3,icon)
            item.setData(Qt.UserRole,d)
            item.setSizeHint(QSize(194,59))
            item.setToolTip(point or ("Desbloquear e montar" if locked else "Montar"))
            self.disks.addItem(item)
            box = QWidget()
            box.setAttribute(Qt.WA_TransparentForMouseEvents)
            layout = QVBoxLayout(box)
            layout.setContentsMargins(9,4,12,5)
            layout.setSpacing(2)
            head = QHBoxLayout()
            mark = QLabel()
            mark.setPixmap(icon.pixmap(17,17))
            head.addWidget(mark)
            title = QLabel()
            title.setTextFormat(Qt.PlainText)
            title.setText(title.fontMetrics().elidedText(name,Qt.ElideRight,157))
            head.addWidget(title,1)
            layout.addLayout(head)
            total = d.get("capacity",0)
            if total:
                available = d["available"]
                text = f"{size_text(available)} livres de {size_text(total)}"
                bar = QProgressBar()
                bar.setObjectName("space")
                bar.setTextVisible(False)
                bar.setFixedHeight(4)
                bar.setValue(max(0,min(100,round(100*(total-available)/total))))
                layout.addWidget(bar)
                item.setToolTip(f"{name} · {point}\n{text}")
            else:
                text = " · ".join(filter(None,(d["size"],"Bloqueado" if locked else "Não montado" if not point else "Montado")))
            metric = label(text,"diskSpace")
            layout.addWidget(metric)
            self.disks.setItemWidget(item,box)
        self.disks.verticalScrollBar().setValue(scroll)
        self.sync_place()

    def scan(self):
        if self.scanner.state()==QProcess.NotRunning:
            self.scanner.start("/usr/bin/python3",["-I",str(ROOT/"disks.py"),"list"])

    def scanned(self,code,status):
        try:
            data = json.loads(bytes(self.scanner.readAllStandardOutput()))
            if data != self.disk_data:
                self.disk_data = data
                self.build_disks()
        except (ValueError,KeyError):
            self.message("Não foi possível atualizar os volumes.")

    def eventFilter(self, obj, event):
        if obj in (self.sidebar,self.disks) and event.type() == QEvent.KeyPress and event.key() in (Qt.Key_Enter, Qt.Key_Return):
            if obj.currentItem():
                self.visit(obj.currentItem())
            return True
        return super().eventFilter(obj,event)

    def visit(self,item):
        if item.data(Qt.UserRole+1)=="trash":
            from trash_view import Trash
            dialog = Trash(self)
            dialog.finished.connect(self.sync_place)
            dialog.setAttribute(Qt.WA_DeleteOnClose)
            dialog.open()
            return
        value = item.data(Qt.UserRole)
        if isinstance(value,str):
            self.pane().go(Path(value))
        elif value:
            if value["mountpoint"]:
                self.pane().go(Path(value["mountpoint"]))
            elif self.operation is None:
                self.disk_action(value,"unlock" if value["fstype"]=="crypto_LUKS" else "mount")

    def disk_menu(self,pos):
        item = self.disks.itemAt(pos)
        data = item.data(Qt.UserRole) if item else None
        if not isinstance(data,dict) or (data["mountpoint"] and protected(data["mountpoint"])):
            return
        menu = Menu(self)
        if data["mountpoint"]:
            menu.addAction("Desmontar",lambda:self.disk_action(data,"unmount"))
        if data.get("encrypted"):
            title = "Desmontar e bloquear" if data["mountpoint"] else "Bloquear volume"
            menu.addAction(title,lambda:self.disk_action(data,"lock"))
        if data.get("power"):
            menu.addAction("Remover com segurança…",lambda:self.disk_action(data,"poweroff"))
        if not menu.isEmpty():
            menu.exec(self.disks.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def disk_action(self,dev,action):
        if self.operation or self.transfer:
            self.message("Aguarde a operação atual.")
            return
        secret = ""
        if action=="unlock":
            secret = ask(self,"Desbloquear "+dev["name"],secret=True)
            if not secret:
                return
        if action=="poweroff":
            name = dev["name"]
            count = len(dev.get("points",[]))
            prompt = (f"O disco inteiro de {name} será desligado. "
                      f"Pontos de montagem afetados: {count}. "
                      "Os volumes criptografados serão bloqueados.")
            if not Confirm(self,"Remover disco com segurança?",prompt,"Remover").exec():
                return
        self.disk_task = (action,dev)
        self.message("Aguarde a confirmação antes de desconectar." if action=="poweroff" else "Preparando volume…")
        proc = self.operation = QProcess(self)
        proc.finished.connect(self.disk_done)
        proc.errorOccurred.connect(lambda err:self.disk_done(1) if err==QProcess.FailedToStart else None)
        proc.start("/usr/bin/python3",["-I",str(ROOT/"disks.py"),action,dev["path"],dev["maj:min"],dev["uuid"] or "",dev.get("drive","")])
        if secret:
            proc.write(secret.encode())
        proc.closeWriteChannel()

    def disk_done(self,code,*args):
        proc = self.operation
        self.operation = None
        target = bytes(proc.readAllStandardOutput()).decode(errors="replace").strip()
        error = bytes(proc.readAllStandardError()).decode(errors="replace").strip()
        proc.deleteLater()
        action,dev = self.disk_task
        if code or (args and args[0]!=QProcess.NormalExit):
            prefix = "Não desconecte o disco. " if action=="poweroff" else ""
            self.message(prefix+disk_error(error,action))
        elif target:
            self.message("Volume montado.")
            self.pane().go(Path(target))
        else:
            self.purge_previews()
            points = dev.get("points",[]) if action=="poweroff" else [dev["mountpoint"]]
            for pane in self.findChildren(Pane):
                base = real_directory(pane.path) if is_virtual(pane.path) else pane.path
                if any(mp and base.is_relative_to(mp) for mp in points):
                    pane.go(Path.home())
            if action=="poweroff":
                text = f"O dispositivo pode ser removido com segurança. {dev['name']}"
                self.message(text)
                notice = Confirm(self,"Remoção segura concluída",text,"Entendi")
                for button in notice.findChildren(Button):
                    if button != notice.confirm:
                        button.hide()
                notice.confirm.setDefault(True)
                notice.setAttribute(Qt.WA_DeleteOnClose)
                notice.open()
            elif action=="lock":
                self.message("Volume bloqueado.")
            else:
                self.message("Volume desmontado. Use Remover com segurança antes de desconectar." if dev.get("power") else "Volume desmontado.")
        self.scan()

    def closeEvent(self,event):
        if self.drag_task:
            self.drag_task.stop.set()
            self.drag_task.retry_close = True
            event.ignore()
            return
        if self.transfer or self.operation:
            self.message("Aguarde a operação ou cancele antes de fechar.")
            event.ignore()
            return
        if self.scanner.state()!=QProcess.NotRunning:
            self.scanner.kill()
            self.scanner.waitForFinished(500)
        for pane in self.findChildren(Pane):
            pane.virtual.stop()
            pane.large.stop()
        self.previews.clear()
        self.silica_preview.clear()
        self.silica_preview.pool.waitForDone()
        self.previews.pool.waitForDone()
        self.passwords.saved.clear()
        vfs.cleanup()
        super().closeEvent(event)


def main():
    app = application()
    app.setApplicationName("Atlas")
    app.setDesktopFileName("atlas")
    app.setWindowIcon(QIcon(str(ROOT/"atlas.svg")))
    path = Path(sys.argv[1]).expanduser() if len(sys.argv)>1 else Path.home()
    window = Atlas(path)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
