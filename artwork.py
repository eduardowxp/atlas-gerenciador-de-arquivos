"""Miniaturas locais em memória e ícones do Atlas."""
from pathlib import Path
import os
import hashlib
from functools import lru_cache
from PySide6.QtCore import QStandardPaths, QMimeDatabase
from silica4 import Dark, file_icon, framed_preview
from collections import OrderedDict
import threading
from preview_data import read_preview

from PySide6.QtCore import (Qt, QObject, Signal, QSize, QRunnable, QThreadPool)
from PySide6.QtGui import (QAbstractFileIconProvider, QColor, QIcon, QImage,
                           QPainter, QPixmap)
from PySide6.QtWidgets import QFileSystemModel
from PySide6.QtSvg import QSvgRenderer

COLORS = {"Azul":"#629cce", "Sálvia":"#74a48c", "Mel":"#dba453", "Coral":"#df7f70",
          "Lavanda":"#a48acc", "Grafite":"#8193a1", "Rosa":"#ce82a5"}
PATHS = {
    "atlas":"M12 2a10 10 0 1 0 0 20a10 10 0 1 0 0-20 M16 7l-2.5 6.5L7 17l3-7z",
    "archive":"M3 4h18v5H3zM5 9v11h14V9M10 13h4",
    "link":"M10 14l4-4M8 11l-3 3a4 4 0 0 0 6 6l3-3M16 13l3-3a4 4 0 0 0-6-6l-3 3",
    "code":"M7 6l-5 6 5 6m10-12 5 6-5 6M14 4l-4 16",
    "trash":"M3 6h18M9 6V3h6v3M5 6l1 14q0 1 2 1h8q2 0 2-1l1-14M10 10v7M14 10v7",
    "back":"M15 5l-7 7 7 7", "forward":"M9 5l7 7-7 7", "up":"M5 12l7-7 7 7M12 5v15",
    "add":"M5 12h14M12 5v14", "more":"M5 12h.5M12 12h.5M19 12h.5",
    "grid":"M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
    "list":"M4 6h1M9 6h11M4 12h1M9 12h11M4 18h1M9 18h11",
    "split":"M3 4h18v16H3zM12 4v16", "home":"M3 11l9-8 9 8M5 10v10h5v-6h4v6h5V10",
    "disk":"M3 15l3-10h12l3 10v4H3zM3 15h18M16 17h1",
    "lock":"M5 10h14v11H5zM8 10V7a4 4 0 0 1 8 0v3",
    "folder":"M3 19V5h7l2 3h9v11z", "download":"M12 3v12m-5-5 5 5 5-5M4 17v3h16v-3",
    "photo":"M3 4h18v16H3zM3 17l6-6 5 5 3-3 4 4M15 8h1",
    "file":"M6 3h8l4 4v14H6zM14 3v5h4M9 12h6M9 16h6",
    "music":"M9 17V6l11-3v12M9 17a3 3 0 1 1-3-3h3M20 15a3 3 0 1 1-3-3h3",
    "video":"M3 6h12v12H3zM15 10l6-3v10l-6-3",
    "desktop":"M3 4h18v13H3zM12 17v3M8 20h8",
    "close":"M6 6l12 12M18 6L6 18",
}


def symbol(key, light):
    ink = "#344e5b" if light else Dark.text
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path fill="none" stroke="{ink}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="{PATHS[key]}"/></svg>'
    pix = QPixmap(48, 48)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        QSvgRenderer(svg.encode()).render(p)
    return QIcon(pix)


@lru_cache(maxsize=100)
def folder(color,mark=None):
    """Vidro azul acetinado com a cor escolhida para a pasta."""
    c = QColor(color)
    top = c.lighter(122).name()
    bottom = c.darker(108).name()
    if color == "#84a7bf":
        top, bottom = "#b1cedf", "#789cb2"
    stamp = ""
    if mark:
        stamp = f'<path transform="translate(39 47) scale(1.42)" d="{PATHS[mark]}" fill="none" stroke="#243f50" stroke-opacity=".72" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"/>'
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 112 104">
    <defs><linearGradient id="glass" x2="0" y2="1">
    <stop stop-color="{top}"/><stop offset="1" stop-color="{bottom}"/>
    </linearGradient></defs>
    <rect x="4" y="42" width="104" height="54" rx="11" fill="#324d61" opacity=".10"/>
    <path d="M4 21Q4 11 15 11H44L57 23H98Q108 23 108 34V82Q108 93 97 93H15Q4 93 4 82Z"
          fill="url(#glass)" stroke="{c.darker(108).name()}" stroke-width="1.1"/>
    <path d="M6 35H106" stroke="#d9e8ef" stroke-width="2.2" stroke-linecap="round"/>
    {stamp}</svg>"""
    pix = QPixmap(224,208)
    pix.fill(Qt.transparent)
    with QPainter(pix) as painter:
        QSvgRenderer(svg.encode()).render(painter)
    return QIcon(pix)


VIDEOS = {"avi","mp4","m4v","mov","mkv","webm","mpg","mpeg","ogv","wmv","flv","ts","mts","3gp","m2ts"}
PREVIEWS = VIDEOS | {"avif","png","jpg","jpeg","webp","bmp","gif","pdf"}


FORMATS = {
    "archive": "zip zipx rar 7z tar gz gzip tgz bz bz2 tbz tbz2 xz txz lz lzo lz4 lzma z zst tzst cab arj ace cpio jar war cbz cbr",
    "package": "deb rpm appimage flatpak flatpakref snap apk msi pkg exe dll so bin run desktop dylib wasm",
    "disk": "iso img raw vhd vhdx vdi qcow qcow2 vmdk dmg",
    "document": "doc docx docm odt ott rtf pages tex wps",
    "pdf": "pdf",
    "text": "txt log nfo rst srt ass vtt",
    "markdown": "md markdown mdx",
    "sheet": "xls xlsx xlsm ods csv tsv numbers",
    "slides": "ppt pptx odp pps ppsx key",
    "book": "epub mobi azw azw3 djvu fb2",
    "code": "py pyw js mjs ts tsx jsx vue rs c h cpp hpp cc cs go java kt swift rb php html htm css scss lua dart r sql ipynb",
    "script": "sh bash zsh fish cmd bat ps1",
    "data": "json jsonl xml yaml yml toml parquet",
    "database": "sqlite sqlite3 db db3 mdb accdb",
    "config": "ini conf cfg env properties service rules reg",
    "lock": "gpg pgp asc pem crt cer p12 pfx enc kdbx",
    "photo": "png webp bmp jpg jpeg gif tif tiff heic avif psd xcf kra dng",
    "vector": "svg svgz eps ai cdr",
    "model": "obj stl gltf glb blend 3mf fbx step",
    "music": "mp3 flac ogg opus wav m4a aac midi mid wma aiff",
    "video": " ".join(VIDEOS - {"ts"}),
    "font": "ttf otf woff woff2 ttc",
    "mail": "eml msg mbox",
    "calendar": "ics vcal",
    "link": "lnk url",
}
EXTENSIONS = {ext: group for group, values in FORMATS.items() for ext in values.split()}


@lru_cache(maxsize=512)
def family(name, mime=""):
    if mime == "link":
        return "link"
    ext = Path(name).suffix.lower()[1:]
    if ext in EXTENSIONS:
        return EXTENSIONS[ext]
    if name.lower() in (".env", ".gitignore", ".editorconfig", ".bashrc"):
        return "config"
    if name.lower() in ("readme", "license", "changelog", "authors"):
        return "text"
    # Só a extensão. A pintura da lista nunca abre o conteúdo.
    if not mime:
        mime = QMimeDatabase().mimeTypeForFile(name, QMimeDatabase.MatchExtension).name()
    for group, tokens in (
        ("archive", ("compressed","archive","zip","x-tar","x-rar","x-7z","x-xz","zstd")),
        ("pdf", ("application/pdf",)), ("sheet", ("spreadsheet","excel","csv")),
        ("slides", ("presentation","powerpoint")), ("document", ("word","opendocument.text")),
        ("book", ("epub","mobipocket")), ("code", ("python","javascript","html")),
        ("script", ("shellscript",)), ("data", ("json","xml")), ("database", ("sqlite",)),
        ("font", ("font",)), ("package", ("executable","sharedlib","package")),
    ):
        if any(token in mime for token in tokens):
            return group
    return {"text":"text", "image":"photo", "audio":"music", "video":"video",
            "model":"model", "message":"mail"}.get(mime.partition("/")[0], "file")


def trash_icon(kind, light, name=""):
    if kind == "folder":
        return folder("#85a9c4")
    return named_icon(name, kind, light=light)


def named_icon(name, mime="", *, light=True):
    group = family(name, mime)
    suffix = Path(name).suffix[1:]
    if group == "link":
        return file_icon("link", light=light)
    if not name:
        return file_icon(group, light=light)
    return file_icon(group, suffix, light=light)


def special_folders():
    places = [("Desktop","desktop"),("Documents","file"),("Pictures","photo"),
              ("Download","download"),("Music","music"),("Movies","video")]
    return {QStandardPaths.writableLocation(getattr(QStandardPaths,loc+"Location")):key
            for loc,key in places}


def color_key(path):
    # Keep directory names out of color preference keys.
    return "colors/"+hashlib.sha256(os.fsencode(path)).hexdigest()


class Previews(QObject):
    ready = Signal(object, QImage, int)
    changed = Signal(str)
    limit = 160
    # framed_preview produz um pixmap RGBA de 208 × 172.
    byte_limit = 20 << 20
    item_bytes = 208 * 172 * 4

    def __init__(self, owner):
        super().__init__(owner)
        self.cache = OrderedDict()
        self.pending = set()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.enabled = owner.preferences.value("previews",True,type=bool)
        self.generation = 0
        self.abort = threading.Event()
        self.ready.connect(self.loaded)

    def clear(self):
        self.abort.set()
        self.abort = threading.Event()
        self.generation += 1
        self.pool.clear()
        self.pending.clear()
        self.cache.clear()

    def loaded(self,key,image,generation):
        if generation != self.generation:
            return
        self.pending.discard(key)
        for previous in list(self.cache):
            if previous[0] == key[0] and previous != key:
                del self.cache[previous]
        self.cache[key] = (
            framed_preview(image, video=Path(key[0]).suffix.lower()[1:] in VIDEOS)
            if not image.isNull() else None
        )
        while len(self.cache)>min(self.limit,self.byte_limit//self.item_bytes):
            self.cache.popitem(last=False)
        self.changed.emit(key[0])



THUMB_LIMIT = 64 << 20


class Preview(QRunnable):
    def __init__(self, key, events, location=None):
        super().__init__()
        self.key, self.events = key, events
        self.location = location
        self.generation = events.generation
        self.abort = events.abort

    def run(self):
        path = self.key[0]
        image = QImage()
        temporary = None
        try:
            source = path
            if self.location is not None:
                import vfs
                provider = vfs.provider_for(self.location)
                temporary, _ = provider.extract_to_temp(
                    self.location, limit=THUMB_LIMIT, stop=self.abort,
                    suffix=Path(path).suffix[:16])
                source = str(temporary)
            ext = Path(path).suffix.lower()[1:]
            kind = "video" if ext in VIDEOS else "pdf" if ext=="pdf" else "photo"
            _,image = read_preview(source,kind,144,self.abort)
        except Exception:
            pass
        finally:
            if temporary is not None:
                try:
                    temporary.unlink()
                except OSError:
                    pass
        if not self.abort.is_set():
            self.events.ready.emit(self.key, image, self.generation)


class AtlasFileProvider(QAbstractFileIconProvider):
    """O modelo precisa do tipo para ordenar, mas só a vista precisa dos ícones."""

    _empty = QIcon()

    def icon(self, info):
        # Files.data fornece o ícone Silica sob demanda.
        return self._empty

    def type(self, info):
        if info.isSymLink():
            return "Atalho"
        if info.isDir():
            return "Pasta"
        return info.suffix().upper() or "Arquivo"


class Files(QFileSystemModel):
    def __init__(self, parent, settings):
        super().__init__(parent)
        self.settings = settings
        self.places = special_folders()
        self.pane = parent
        self.colors = {code:folder(code) for code in COLORS.values()}
        self.events = parent.owner.previews
        self.cache = self.events.cache
        self.pending = self.events.pending
        self.deferred = False
        self.events.changed.connect(self.loaded)
        self.pool = self.events.pool
        self.provider = AtlasFileProvider()
        self.setIconProvider(self.provider)
        self.setOption(QFileSystemModel.DontUseCustomDirectoryIcons)
        self.setReadOnly(True)

    def loaded(self, path):
        if self.pane.model is self and Path(path).parent == self.pane.path:
            self.refresh_icon(path)
        if self.deferred and len(self.pending) < 24:
            self.deferred = False
            self.pane.stack.currentWidget().viewport().update()

    def by_path(self, path):
        return self.index(path)

    def refresh_icon(self, path):
        if self.pane.model is not self:
            self.pane.model.refresh_icon(path)
            return
        idx = self.index(path)
        if idx.isValid():
            self.dataChanged.emit(idx, idx, [Qt.DecorationRole])

    def data(self, idx, role=Qt.DisplayRole):
        if idx.isValid() and idx.column() == 0 and role == Qt.DecorationRole:
            return self.decoration(self.fileInfo(idx))
        return super().data(idx, role)

    def decoration(self, info):
        path = info.absoluteFilePath()
        if info.isDir() and not info.isSymLink():
            color = self.settings.value(color_key(path))
            if color not in self.colors:
                color = "#84a7bf"
            return folder(color, self.places[path]) if path in self.places else folder(color)
        if (self.events.enabled and not info.isSymLink() and info.isFile() and
                info.suffix().lower() in PREVIEWS):
            key = (path, info.size(), info.lastModified().toMSecsSinceEpoch(), info.metadataChangeTime().toMSecsSinceEpoch())
            if key in self.cache:
                self.cache.move_to_end(key)
                if self.cache[key]:
                    return self.cache[key]
            elif key not in self.pending and len(self.pending) < 32:
                self.pending.add(key)
                self.pool.start(Preview(key, self.events))
            elif key not in self.pending:
                self.deferred = True
        return named_icon(info.fileName(), "link" if info.isSymLink() else "", light=self.pane.owner.light)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal and 0 <= section < 4:
            return ("Nome","Tamanho","Tipo","Modificação")[section]
        return super().headerData(section, orientation, role)
