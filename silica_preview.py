"""Silica Preview · prévia flutuante e visualização ampliada do Atlas."""
from datetime import datetime
import os
from pathlib import Path
import stat
import threading

from PySide6.QtCore import (QEvent, QPropertyAnimation, QFileSystemWatcher, QObject, QPoint, QRect,
                            QRunnable, QSize, Qt, QThreadPool, QTimer, Signal)
from PySide6.QtGui import QCursor, QImage, QPixmap, QTextLayout, QTextOption
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QHBoxLayout, QLabel,
                               QSpinBox)
from silica4 import Confirm, Surface, Switch, label
from artwork import family, named_icon
from details import size_text
from operations import identity
from preview_data import ImageCache, read_preview


def placement(area, point, size, expanded):
    box = QRect(QPoint(),size.boundedTo(area.size()))
    if expanded:
        box.moveCenter(point)
    else:
        box.moveTopLeft(point+QPoint(18,18))
        if box.right()>area.right():
            box.moveRight(point.x()-18)
        if box.bottom()>area.bottom():
            box.moveBottom(point.y()-18)
    box.moveLeft(max(area.left(),min(box.left(),area.right()-box.width()+1)))
    box.moveTop(max(area.top(),min(box.top(),area.bottom()-box.height()+1)))
    return box


class Load(QRunnable):
    def __init__(self, controller, path, token):
        super().__init__()
        self.controller, self.path, self.token = controller, path, token

    def run(self):
        try:
            self.load()
        except (OSError, ValueError, OverflowError):
            self.controller.ready.emit(self.token,None)

    def load(self):
        info = os.lstat(self.path)
        if not stat.S_ISREG(info.st_mode) or self.token.is_set():
            self.controller.ready.emit(self.token,None)
            return
        key = (self.path,identity(info))
        cache = self.controller.cache
        kind = family(Path(self.path).name)
        saved = None
        data, image = {}, QImage()
        if info.st_mode & 0o111:
            data["detail"] = "Executável · somente informações"
        elif kind in ("photo","video","pdf","music","text","code","markdown","config","data",
                      "file","script","archive","document","sheet","slides","book","package"):
            saved = cache.get(key)
            if saved:
                data,image = saved
            else:
                if self.token.is_set():
                    return
                thumb_key = (self.path, info.st_size, info.st_mtime_ns//1000000,
                             info.st_ctime_ns//1000000)
                self.controller.loading.emit(self.token,thumb_key)
                data,image = read_preview(self.path,kind,768,self.token)
            if not data and image.isNull():
                data["detail"] = "Somente informações"
        if self.token.is_set():
            return
        if identity(os.lstat(self.path)) != key[1]:
            cache.remove(self.path)
            self.controller.ready.emit(self.token,None)
            return
        if not saved and not image.isNull():
            cache.put(key,data,image,self.token)
        date = datetime.fromtimestamp(info.st_mtime).strftime("%d/%m/%Y  %H:%M")
        self.controller.ready.emit(self.token,(data,image,size_text(info.st_size),date))


def excerpt(text, font, width, height):
    """Limite a linhas completas, sem interpretar HTML nem cortar caracteres."""
    layout = QTextLayout(text.replace("\n", "\u2028"),font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    layout.beginLayout()
    lines = []
    raw = text.encode("utf-16-le")
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width-12)
        height -= line.height()
        if height < 0:
            if lines:
                lines[-1] += "…"
            break
        start = line.textStart()*2
        lines.append(raw[start:start+line.textLength()*2].decode("utf-16-le").rstrip())
    layout.endLayout()
    return "\n".join(lines)


class PreviewWindow(Surface):
    def __init__(self,owner):
        super().__init__()
        self.setParent(owner, Qt.ToolTip | Qt.FramelessWindowHint |
                       Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput |
                       Qt.NoDropShadowWindowHint)
        self.setWindowTitle("Silica Preview")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        self.fade = QPropertyAnimation(self,b"windowOpacity",self)
        self.fade.setDuration(80)
        self.fade.setStartValue(0.8)
        self.fade.setEndValue(1.0)
        self.body.setSpacing(6)
        self.body.setSizeConstraint(self.body.SizeConstraint.SetNoConstraint)
        row = QHBoxLayout()
        self.icon = QLabel()
        self.title = label("", "heading")
        self.title.setTextFormat(Qt.PlainText)
        row.addWidget(self.icon)
        row.addWidget(self.title,1)
        self.body.addLayout(row)
        self.content = QLabel()
        self.content.setAlignment(Qt.AlignCenter)
        self.content.setTextFormat(Qt.PlainText)
        self.content.setWordWrap(False)
        self.body.addWidget(self.content,1)
        self.detail = label("", "hint")
        self.detail.setTextFormat(Qt.PlainText)
        self.body.addWidget(self.detail)
        self.meta = label("", "hint")
        self.meta.setTextFormat(Qt.PlainText)
        self.body.addWidget(self.meta)

    def display(self,path,result,expanded,point):
        data,image,length,date = result
        name = Path(path).name
        icon = named_icon(name,light=self.parentWidget().light)
        text = data.get("text","").strip()
        screen = QApplication.screenAt(point) or self.parentWidget().screen()
        area = screen.availableGeometry().adjusted(6,6,-6,-6)
        size = QSize(720,540) if expanded else QSize(328,272)
        if image.isNull() and not text and family(name) not in ("photo","video","pdf","text","code","markdown","data","config","archive","script","file"):
            size.setHeight(330 if expanded else 192)
            size.setWidth(480 if expanded else 328)
        box = placement(area,point,size,expanded)
        width = max(1,box.width()-36)
        self.title.setText(self.title.fontMetrics().elidedText(name,Qt.ElideMiddle,width-46))
        self.icon.setPixmap(icon.pixmap(32,32))
        self.content.clear()
        self.content.setAlignment(Qt.AlignCenter)
        if not image.isNull():
            bounds = QSize(width,max(1,box.height()-130))
            scaled = image.scaled(bounds,Qt.KeepAspectRatio,Qt.SmoothTransformation)
            self.content.setPixmap(QPixmap.fromImage(scaled))
        elif text:
            self.content.setAlignment(Qt.AlignLeft|Qt.AlignTop)
            self.content.setText(excerpt(text,self.content.font(),width,box.height()-126))
        else:
            side = 160 if expanded else 64
            self.content.setPixmap(icon.pixmap(side,side))
        ext = Path(name).suffix[1:].upper() or "Arquivo"
        detail = "  ·  ".join(filter(None,(ext,length,data.get("detail"))))
        self.detail.setText(self.detail.fontMetrics().elidedText(detail,Qt.ElideRight,width))
        hint = "Esc para fechar" if expanded else "Espaço para ampliar"
        self.meta.setText(f"{date}    ·    {hint}" if date else hint)
        self.setGeometry(box)
        if not self.isVisible():
            self.fade.start()
            self.show()

    def dismiss(self):
        self.fade.stop()
        self.hide()
        for widget in (self.icon,self.title,self.content,self.detail,self.meta):
            widget.clear()


class SilicaPreview(QObject):
    loading = Signal(object,object)
    ready = Signal(object,object)

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.popup = PreviewWindow(owner)
        # Não mantenha o arquivo anterior visível durante movimentos prolongados.
        self.expire = QTimer(self, singleShot=True, interval=160)
        self.expire.timeout.connect(self.popup.dismiss)
        self.paused = QTimer(self)
        self.paused.setSingleShot(True)
        self.cache = ImageCache()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.start)
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(self.changed)
        self.enabled = owner.preferences.value("preview/enabled",True,type=bool)
        self.hover_enabled = owner.preferences.value("preview/hover",True,type=bool)
        self.delay = max(200,min(3000,owner.preferences.value("preview/delay",200,type=int)))
        self.token = None
        self.path = self.view = None
        self.expanded = False
        self.loading.connect(self.placeholder)
        self.ready.connect(self.loaded)
        owner.installEventFilter(self)

    def attach(self,view):
        view.setMouseTracking(True)
        view.installEventFilter(self)
        view.viewport().installEventFilter(self)
        for bar in (view.verticalScrollBar(),view.horizontalScrollBar()):
            bar.valueChanged.connect(self.pause)
            bar.sliderPressed.connect(self.pause)
        view.selectionModel().selectionChanged.connect(self.cancel)
        view.selectionModel().currentChanged.connect(self.cancel)

    def pause(self):
        self.cancel()
        self.paused.start(160)

    def stop_pending(self):
        self.timer.stop()
        if self.token:
            self.token.set()
            self.token = None
        self.pool.clear()
        if self.watcher.files():
            self.watcher.removePaths(self.watcher.files())

    def cancel(self):
        self.stop_pending()
        self.expire.stop()
        self.popup.dismiss()
        self.path = self.view = None
        self.expanded = False

    def changed(self,path):
        self.cache.remove(path)
        if self.path == path:
            self.cancel()

    def clear(self):
        self.cancel()
        self.cache.remove()

    def configure(self):
        self.cancel()
        dialog = Confirm(self.owner,"Silica Preview","Espaço amplia a seleção. Espaço ou Esc fecha a prévia.","Salvar")
        enabled = Switch("Silica Preview",self.enabled)
        hover = Switch("Prévia ao passar o mouse",self.hover_enabled)
        delay = QSpinBox()
        delay.setAccessibleName("Tempo de espera")
        delay.setRange(200,3000)
        delay.setSingleStep(100)
        delay.setSuffix(" ms")
        delay.setValue(self.delay)
        def sync():
            hover.setEnabled(enabled.isChecked())
            delay.setEnabled(enabled.isChecked() and hover.isChecked())
        hover.toggled.connect(sync)
        enabled.toggled.connect(sync)
        sync()
        for i,(title,control) in enumerate((("Silica Preview",enabled),("Ao passar o mouse",hover),("Tempo de espera",delay))):
            row = QHBoxLayout()
            row.addWidget(label(title),1)
            row.addWidget(control)
            dialog.layout().insertLayout(i+2,row)
        if dialog.exec():
            self.enabled,self.delay = enabled.isChecked(),delay.value()
            self.hover_enabled = hover.isChecked()
            self.owner.preferences.setValue("preview/enabled",self.enabled)
            self.owner.preferences.setValue("preview/hover",self.hover_enabled)
            self.owner.preferences.setValue("preview/delay",self.delay)
            self.clear()
        dialog.deleteLater()

    def request(self,view,index,expanded):
        if not index.isValid():
            # Atravesse o pequeno intervalo entre células sem piscar.
            if not expanded and self.popup.isVisible():
                if self.path:
                    self.stop_pending()
                    self.path = None
                    self.timer.start(80)
                return
            self.cancel()
            return
        index = index.siblingAtColumn(0)
        model = view.model()
        info = model.fileInfo(index)
        if info.isDir() or info.isSymLink() or not info.isFile():
            self.cancel()
            return
        path = model.filePath(index)
        point = QCursor.pos()
        if self.path == path and self.view is view and self.expanded == expanded:
            if self.timer.isActive() and (point-self.anchor).manhattanLength() >= 5:
                self.anchor = point
                self.timer.start()
            return
        self.stop_pending()
        if self.popup.isVisible() and not self.expire.isActive():
            self.expire.start()
        self.anchor = point
        self.path,self.view,self.expanded = path,view,expanded
        if expanded:
            self.start()
        else:
            self.timer.start(80 if self.popup.isVisible() else self.delay)

    def valid(self):
        if (not self.view or not self.view.isVisible() or QApplication.activePopupWidget()
                or QApplication.activeModalWidget() or QApplication.mouseButtons()
                or self.view.state()!=QAbstractItemView.NoState):
            return False
        if self.expanded:
            return True
        viewport = self.view.viewport()
        idx = self.view.indexAt(viewport.mapFromGlobal(QCursor.pos()))
        return idx.isValid() and self.view.model().filePath(idx.siblingAtColumn(0))==self.path

    def start(self):
        if not self.path or not self.valid():
            self.cancel()
            return
        self.token = threading.Event()
        self.watcher.addPath(self.path)
        self.pool.start(Load(self,self.path,self.token))

    def placeholder(self,token,key):
        # QIcon fica na thread gráfica. Só consulte a grade após validar
        # a versão do arquivo e descartar um acerto no cache de alta resolução.
        if token is not self.token or not self.valid():
            return
        thumb = self.view.model().cache.get(key)
        image = thumb.pixmap(208,172).toImage() if thumb else QImage()
        point = self.owner.frameGeometry().center() if self.expanded else QCursor.pos()
        self.expire.stop()
        self.popup.display(self.path,({"detail":"Carregando…"},image,"",""),self.expanded,point)

    def loaded(self,token,result):
        if token is not self.token:
            return
        if not result or not self.valid():
            self.cancel()
            return
        point = self.owner.frameGeometry().center() if self.expanded else QCursor.pos()
        self.expire.stop()
        self.popup.display(self.path,result,self.expanded,point)

    def eventFilter(self,obj,event):
        if not self.enabled:
            return False
        kind = event.type()
        if kind==QEvent.ToolTip and self.path:
            return True
        if kind == QEvent.Wheel:
            self.pause()
        elif kind in (QEvent.Hide,QEvent.WindowDeactivate,QEvent.MouseButtonPress,
                    QEvent.DragEnter,QEvent.DragMove,QEvent.Drop,QEvent.ContextMenu,QEvent.Resize):
            if self.view:
                self.cancel()
        elif kind in (QEvent.Leave,QEvent.FocusOut) and not self.expanded and self.view:
            self.cancel()
        elif kind==QEvent.KeyPress and not event.modifiers():
            if event.key()==Qt.Key_Escape and self.path and not self.expanded:
                self.cancel()
                return False
            if event.key() in (Qt.Key_Space,Qt.Key_Escape) and self.expanded:
                if not event.isAutoRepeat():
                    self.cancel()
                return True
            if event.key()==Qt.Key_Space and (isinstance(obj,QAbstractItemView) or obj is self.owner):
                if obj is self.owner:
                    obj = self.owner.pane().stack.currentWidget()
                if event.isAutoRepeat():
                    return True
                if self.view is obj and self.path and self.popup.isVisible():
                    self.request(obj,obj.model().by_path(self.path),True)
                    return True
                idx = obj.currentIndex()
                if idx.isValid() and obj.selectionModel().isSelected(idx):
                    self.request(obj,idx,True)
                    return self.expanded
            if self.view:
                self.cancel()
        elif kind==QEvent.MouseMove and not self.expanded and self.hover_enabled and not self.paused.isActive():
            view = obj.parentWidget()
            if isinstance(view,QAbstractItemView) and obj is view.viewport():
                if event.buttons() or event.modifiers() or view.state()!=QAbstractItemView.NoState:
                    self.cancel()
                else:
                    self.request(view,view.indexAt(event.position().toPoint()),False)
        return False
