"""Navegação de destino e arraste de arquivos no Atlas."""
from pathlib import Path
import os
from PySide6.QtCore import QPoint, QDir, QMimeData, QSize, Qt, QUrl, QTimer
from PySide6.QtGui import QColor, QDrag, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QFileSystemModel, QHBoxLayout,
    QListView, QListWidget, QListWidgetItem, QTreeView, QWidget)
from silica4 import Dark, drag_preview, Button, Field, Confirm, label
from artwork import folder, COLORS
import archive_extract
import archives
from operations import Cancelled
from vfs import (VIRTUAL_MIME, decode_locations, encode_locations, is_virtual,
                 location_for_index, real_directory)


class Directories(QFileSystemModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.icon = folder(COLORS["Azul"])
        self.setFilter(QDir.AllDirs | QDir.NoDotAndDotDot)
        self.setReadOnly(True)

    def data(self, index, role=Qt.DisplayRole):
        if role == Qt.DecorationRole and index.column() == 0:
            return self.icon
        return super().data(index, role)


class Destination(Confirm):
    def __init__(self, owner, moving=False, extraction=False):
        other = owner.other()
        if extraction:
            if other and not is_virtual(other.path):
                initial = other.path
            else:
                initial = real_directory(owner.pane().path)
            title, lead, action = ("Extrair arquivos compactados",
                                   "Escolha a pasta real de destino para a extração.",
                                   "Extrair aqui")
        else:
            initial = (other or owner.pane()).path
            if is_virtual(initial):
                initial = real_directory(initial)
            title = "Mover no mesmo volume" if moving else "Cópia segura"
            lead = "Escolha a pasta de destino."
            action = "Mover aqui" if moving else "Copiar aqui"
        super().__init__(owner, title, lead, action)
        self.resize(700,490)
        self.path = initial
        self.location = Field("Caminho de destino")
        self.location.returnPressed.connect(self.typed)
        bar = QHBoxLayout()
        up = Button("Subir")
        up.clicked.connect(lambda:self.go(self.path.parent))
        bar.addWidget(up)
        bar.addWidget(self.location,1)
        self.layout().insertLayout(2,bar)
        self.places = QListWidget()
        self.places.setFixedWidth(182)
        self.places.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        if other:
            other_path = other.path
            if is_virtual(other_path):
                other_path = real_directory(other_path)
            self.add_place("Outro painel", other_path)
        for item in owner.places():
            data = item.data(Qt.UserRole)
            path = data.get("mountpoint") if isinstance(data,dict) else data
            if path:
                self.add_place(item.data(Qt.UserRole+2) or item.text(),Path(path),item.data(Qt.UserRole+3) or item.icon())
        self.places.currentItemChanged.connect(lambda item,_:self.go(Path(item.data(Qt.UserRole))) if item else None)
        self.model = Directories(self)
        self.folders = QListView()
        self.folders.setModel(self.model)
        self.folders.setIconSize(QSize(26,24))
        self.folders.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.folders.activated.connect(lambda index:self.go(Path(self.model.filePath(index))))
        self.folders.selectionModel().currentChanged.connect(self.selected)
        row = QHBoxLayout()
        row.addWidget(self.places)
        row.addWidget(self.folders,1)
        self.layout().insertLayout(3,row,1)
        self.hint = label("", "hint")
        self.hint.setTextFormat(Qt.PlainText)
        self.hint.setWordWrap(True)
        self.layout().insertWidget(4,self.hint)
        for button in self.findChildren(Button):
            button.setDefault(False)
            button.setAutoDefault(False)
        self.go(initial)

    def add_place(self,name,path,icon=None):
        item = QListWidgetItem(name)
        if icon:
            item.setIcon(icon)
        item.setData(Qt.UserRole,str(path))
        item.setToolTip(str(path))
        self.places.addItem(item)

    def selected(self,index):
        if index.isValid() and index.parent() == self.folders.rootIndex():
            self.location.setText(self.model.filePath(index))

    def typed(self):
        self.go(Path(self.location.text()).expanduser())

    def go(self,path):
        if is_virtual(path):
            self.hint.setText("Escolha uma pasta real como destino da operação.")
            return False
        if not path.is_absolute():
            path = self.path/path
        if not path.is_dir() or not os.access(path,os.R_OK|os.X_OK):
            self.hint.setText("Você não tem permissão para acessar esta pasta." if path.is_dir() else "Esta pasta não está mais disponível.")
            return False
        self.path = Path(os.path.abspath(path))
        self.folders.setRootIndex(self.model.setRootPath(str(self.path)))
        self.folders.clearSelection()
        self.folders.setCurrentIndex(self.model.index(-1,0))
        self.location.setText(str(self.path))
        self.hint.setText("Selecione uma pasta ou clique duas vezes para entrar.")
        return True

    def accept(self):
        if self.location.text() and self.go(Path(self.location.text()).expanduser()):
            super().accept()


class FileDrag:
    def enable_drop(self,pane):
        self.pane = pane
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDefaultDropAction(Qt.CopyAction)
        self.setDragDropOverwriteMode(False)
        self.setDropIndicatorShown(False)

    def startDrag(self,actions):
        self.pane.owner.silica_preview.cancel()
        paths = self.pane.selection()
        if not paths:
            return
        mime = QMimeData()
        virtual = [path for path in paths if is_virtual(path)]
        if virtual:
            try:
                prepared = archive_extract.prepare_drag(virtual)
            except archives.ArchiveError as error:
                self.pane.owner.message(str(error))
                return
            except Cancelled:
                self.pane.owner.message("Preparação do arraste cancelada.")
                return
            except (OSError, ValueError) as error:
                self.pane.owner.message(str(error) or "Não foi possível preparar o arraste.")
                return
            mime.setUrls([QUrl.fromLocalFile(str(path)) for path in prepared])
            mime.setData(VIRTUAL_MIME, encode_locations(virtual))
        else:
            mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        drag = QDrag(self)
        drag.setMimeData(mime)
        icon = self.model().by_path(str(paths[0])).data(Qt.DecorationRole)
        if icon and not icon.isNull():
            drag.setPixmap(drag_preview(icon))
            drag.setHotSpot(QPoint(8,8))
        drag.exec(Qt.CopyAction|Qt.MoveAction, Qt.CopyAction)
        drag.deleteLater()

    def destination(self,event):
        if is_virtual(self.pane.path):
            return None
        idx = self.indexAt(event.position().toPoint())
        if idx.isValid() and self.model().isDir(idx):
            location = location_for_index(self.model(), idx)
            if not is_virtual(location):
                return location
            return None
        return self.pane.path

    def valid(self,event):
        if is_virtual(self.pane.path):
            return False
        urls = event.mimeData().urls()
        return (bool(urls) and all(u.isLocalFile() and not u.host() for u in urls)
                and bool(event.possibleActions() & Qt.CopyAction))

    def dragEnterEvent(self,event):
        if self.valid(event):
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self,event):
        self.dragEnterEvent(event)
        if event.isAccepted():
            verb = "Mover" if event.modifiers() & Qt.ShiftModifier else "Copiar e verificar"
            target = self.destination(event)
            if target is not None:
                self.pane.owner.message(f"{verb} em {target}")

    def dragLeaveEvent(self,event):
        self.pane.owner.message("")
        event.accept()

    def dropEvent(self,event):
        if not self.valid(event):
            event.ignore()
            return
        owner = self.pane.owner
        target = self.destination(event)
        if target is None or is_virtual(target):
            event.ignore()
            return
        self.pane.activate()
        # Never ask the source application to remove files after a queued copy.
        event.setDropAction(Qt.CopyAction)
        event.accept()
        if event.mimeData().hasFormat(VIRTUAL_MIME):
            raw_virtual = bytes(event.mimeData().data(VIRTUAL_MIME))
            locations = decode_locations(raw_virtual)
            if locations:
                owner.start_extract(locations, Path(target), False)
            else:
                owner.message("Os itens virtuais arrastados não são mais válidos.")
            return
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls()]
        if event.modifiers() & Qt.ShiftModifier:
            if isinstance(event.source(),FileDrag):
                owner.move_to(paths,target)
            else:
                owner.message("Para mover, arraste entre os painéis do Atlas.")
        else:
            owner.start_copy(paths,target)


class Grid(FileDrag,QListView):
    pass


class Details(FileDrag,QTreeView):
    def drawRow(self, painter, option, index):
        # Uma faixa contínua sob todas as colunas, inclusive ao rolar na horizontal.
        if index.row() % 2 == 0 and not self.selectionModel().isSelected(index):
            light = option.palette.text().color().lightness() < 128
            if light:
                color = QColor(54,91,112,23)
            else:
                color = QColor(Dark.text)
                color.setAlpha(11)
            painter.save()
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(0, option.rect.y(), self.viewport().width(),
                                    option.rect.height(), 6, 6)
            painter.restore()
        super().drawRow(painter,option,index)
