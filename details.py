"""Contagem isolada de diretórios, sem seguir links ou cruzar volumes."""
import json
import os
from pathlib import Path
import stat
import sys


def summarize(paths):
    total = count = skipped = 0
    for path in paths:
        try:
            first = os.lstat(path)
            if not stat.S_ISDIR(first.st_mode):
                total += first.st_size
                count += 1
                continue
            def error(_):
                nonlocal skipped
                skipped += 1
            for root, dirs, files, fd in os.fwalk(path,onerror=error,follow_symlinks=False):
                keep = []
                for name in dirs+files:
                    try:
                        info = os.stat(name,dir_fd=fd,follow_symlinks=False)
                        if info.st_dev != first.st_dev:
                            skipped += 1
                        elif stat.S_ISDIR(info.st_mode):
                            keep.append(name)
                        else:
                            total += info.st_size
                            count += 1
                    except OSError:
                        skipped += 1
                dirs[:] = keep
        except OSError:
            skipped += 1
    return total,count,skipped


if __name__=="__main__":
    print(json.dumps(summarize(json.load(sys.stdin))))
    sys.exit(0)

from datetime import datetime
from PySide6.QtCore import QProcess,Qt
from PySide6.QtWidgets import QFormLayout,QLabel
from silica4 import Confirm,label


def size_text(value):
    for unit in ("B","KiB","MiB","GiB","TiB","PiB"):
        if value < 1024 or unit == "PiB":
            return f"{value:.0f} B" if unit=="B" else f"{value:.1f} {unit}".replace(".",",")
        value /= 1024


class DetailsDialog(Confirm):
    def __init__(self,parent,paths):
        super().__init__(parent,"Detalhes", "", "Fechar")
        self.setMinimumWidth(420)
        self.layout().itemAt(1).widget().hide()
        self.layout().itemAt(2).layout().itemAt(1).widget().hide()
        form = QFormLayout()
        form.setVerticalSpacing(14)
        self.layout().insertLayout(2,form)
        def field(title,text):
            value = QLabel()
            value.setTextFormat(Qt.PlainText)
            value.setWordWrap(True)
            value.setMaximumWidth(405)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            value.setText(text)
            form.addRow(label(title,"hint"),value)
            return value
        self.worker = None
        from vfs import VirtualPath
        if isinstance(paths[0], VirtualPath):
            self.virtual_details(form, field, paths)
            return
        path = paths[0]
        field("Nome",path.name if len(paths)==1 else f"{len(paths)} itens")
        field("Local",str(path.parent))
        self.amount = field("Tamanho","Calculando…")
        if len(paths)==1:
            info = path.lstat()
            link = stat.S_ISLNK(info.st_mode)
            directory = stat.S_ISDIR(info.st_mode)
            kind = "Link simbólico" if link else "Pasta" if directory else path.suffix[1:].upper() or "Arquivo"
            field("Tipo",kind)
            field("Modificado",datetime.fromtimestamp(info.st_mtime).strftime("%d/%m/%Y às %H:%M"))
            field("Permissões",stat.filemode(info.st_mode))
            if link:
                field("Aponta para",os.readlink(path))
            if not directory:
                self.show_amount(info.st_size)
                return
        self.worker = QProcess(self)
        self.worker.finished.connect(self.measured)
        self.worker.errorOccurred.connect(lambda *_: self.amount.setText("Indisponível"))
        self.worker.start(sys.executable,["-I",str(Path(__file__).resolve())])
        self.worker.write(json.dumps([str(p) for p in paths]).encode())
        self.worker.closeWriteChannel()

    @staticmethod
    def exact_size(value):
        if value is None:
            return ""
        exact = f"{value:,}".replace(",", ".")
        return f" ({exact} bytes)" if value >= 1024 else ""

    def virtual_details(self, form, field, paths):
        import archives
        try:
            descriptions = [archives.describe(path) for path in paths]
        except (archives.ArchiveError, ValueError) as error:
            field("Nome", paths[0].name if len(paths) == 1 else f"{len(paths)} itens")
            field("Local", str(paths[0]))
            self.amount = field("Tamanho", "Indisponível")
            field("Observação", str(error))
            self.adjustSize()
            return
        if len(paths) == 1:
            data = descriptions[0]
            field("Nome", data["name"])
            field("Local", data["folder"])
            total = data["size"]
            extra = ""
            if data["is_dir"]:
                extra = f" · {data['files']} arquivo(s) e {data['dirs']} pasta(s)"
            text = ("Indisponível" if total is None else
                    size_text(total) + self.exact_size(total) + extra)
            self.amount = field("Tamanho", text)
            compressed = data["compressed"]
            field("Tamanho compactado",
                  "Indisponível" if compressed is None
                  else size_text(compressed) + self.exact_size(compressed))
            field("Taxa de compressão", data["ratio"])
            kind = "Pasta" if data["is_dir"] else data["kind"]
            field("Tipo", f"{kind} · {data['format']}")
            field("Modificado", data["mtime"])
            mode = data.get("mode")
            if mode:
                if stat.S_IFMT(mode) == 0:
                    mode |= stat.S_IFDIR if data["is_dir"] else stat.S_IFREG
                field("Permissões", stat.filemode(mode))
            if data.get("link"):
                field("Aponta para", data["link"])
            if data.get("encrypted"):
                field("Proteção", "Senha (ainda não suportada)")
            if data.get("skipped"):
                field("Observação",
                      f"{data['skipped']} entrada(s) insegura(s) ignorada(s) na listagem.")
            field("Arquivo compactado", data["archive"])
            field("Caminho", data["location"])
        else:
            field("Nome", f"{len(paths)} itens")
            field("Local", descriptions[0]["folder"])
            known = all(d["size"] is not None for d in descriptions)
            total = sum(d["size"] for d in descriptions) if known else None
            text = ("Indisponível" if total is None else
                    size_text(total) + self.exact_size(total))
            self.amount = field("Tamanho", text)
            compressed_known = all(d["compressed"] is not None for d in descriptions)
            compressed = sum(d["compressed"] for d in descriptions) if compressed_known else None
            field("Tamanho compactado",
                  "Indisponível" if compressed is None
                  else size_text(compressed) + self.exact_size(compressed))
            field("Taxa de compressão",
                  archives.ratio_text(total, compressed))
            formats = sorted({d["format"] for d in descriptions})
            field("Tipo", "Seleção em " + ", ".join(formats))
            archives_used = sorted({d["archive"] for d in descriptions})
            field("Arquivo compactado", archives_used[0] if len(archives_used) == 1
                  else f"{len(archives_used)} arquivos compactados")
            files = sum(d["files"] for d in descriptions)
            folders = sum(d["dirs"] for d in descriptions)
            field("Conteúdo", f"{files} arquivo(s) e {folders} pasta(s)")
        self.adjustSize()

    def show_amount(self,total,extra=""):
        exact = f"{total:,}".replace(",",".")
        suffix = f" ({exact} bytes)" if total>=1024 else ""
        self.amount.setText(size_text(total)+suffix+extra)
        self.adjustSize()

    def measured(self,*args):
        try:
            total,count,skipped = json.loads(bytes(self.worker.readAllStandardOutput()))
        except ValueError:
            self.amount.setText("Indisponível")
            return
        extra = f" · {count} item(ns)"
        if skipped:
            extra += f" · parcial, {skipped} ignorado(s)"
        self.show_amount(total,extra)

    def done(self,result):
        if self.worker and self.worker.state()!=QProcess.NotRunning:
            self.worker.kill()
            self.worker.waitForFinished(1000)
        super().done(result)
