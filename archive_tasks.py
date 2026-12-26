"""Trabalhos em segundo plano ligados à interface para arquivos compactados."""
from pathlib import Path
import re
import threading
import time

from PySide6.QtCore import QStorageInfo, QThread, Signal

import archive_extract
from archive_passwords import access
import archives
from operations import Cancelled, explain


def _filesystem(path):
    return bytes(QStorageInfo(str(path)).fileSystemType()).decode(errors="replace")


class ArchiveExtract(QThread):
    event = Signal(str, object)
    raw_total = True

    def __init__(self, locations, target, parent, all_contents=False):
        super().__init__(parent)
        self.locations = list(locations)
        self.target = target
        self.all_contents = all_contents
        self.passwords = parent.passwords
        self.stop = threading.Event()

    def ask(self, kind, source, target):
        ready = threading.Event()
        result = []
        self.event.emit("conflict", (kind, source, target, ready, result))
        while not ready.wait(.1):
            if self.stop.is_set():
                raise Cancelled
        return result[0] if result else ("cancel", False)

    def run(self):
        with access(self.passwords, self.stop):
            self.execute()

    def execute(self):
        try:
            def emit(key, value):
                if key not in ("status", "log"):
                    self.event.emit(key, value)
            archive_extract.extract_job(
                self.locations, self.target, self.stop, emit, self.ask,
                self.all_contents, _filesystem(self.target))
        except Exception:
            self.event.emit("error", "Não foi possível concluir a extração.")


class ArchivePrepare(QThread):
    event = Signal(str, object)
    raw_total = True

    def __init__(self, location, action, parent, limit=None, suffix=""):
        super().__init__(parent)
        self.location = location
        self.action = action
        self.limit = limit
        self.suffix = suffix
        self.passwords = parent.passwords
        self.stop = threading.Event()
        self.last = 0.0
        self.stage = "Preparando arquivo"

    def progress(self, done, total):
        now = time.monotonic()
        if now - self.last < 0.08:
            return
        self.last = now
        if total:
            percent = min(99, int(done * 100 / max(total, 1)))
            shown_total = total
        else:
            percent = 0
            shown_total = max(done, 1)
        self.event.emit("detail", (self.stage, 1, 1, done, shown_total))
        self.event.emit("progress", percent)

    def open_file(self):
        import vfs
        provider = vfs.provider_for(self.location)
        name = Path(self.location.source).name
        try:
            name = provider.inspect(self.location).get("name", name)
        except archives.ArchiveError:
            pass
        suffix = Path(name).suffix[:16]
        if not re.fullmatch(r"\.[A-Za-z0-9]{1,12}", suffix):
            suffix = ""
        path, _ = provider.extract_to_temp(
            self.location, limit=self.limit, stop=self.stop,
            suffix=suffix, progress=self.progress)
        if self.stop.is_set():
            try:
                path.unlink()
            except OSError:
                pass
            raise Cancelled
        self.event.emit("open_ready", str(path))

    def run(self):
        with access(self.passwords, self.stop, reuse_limit=self.limit):
            self.execute()

    def execute(self):
        try:
            import vfs
            provider = vfs.provider_for(self.location)
            action = self.action
            if action == "smart":
                self.stage = "Verificando arquivo"
                if provider.entry_format(self.location, self.stop, self.progress) is not None:
                    action = "nested"
                else:
                    action = "open"
            if action == "nested":
                self.stage = "Preparando arquivo compactado"
                location = provider.nested_location(
                    self.location, self.stop, self.progress)
                if self.stop.is_set():
                    raise Cancelled
                self.event.emit("navigate", location)
            elif action == "open":
                self.stage = "Preparando arquivo"
                self.open_file()
            else:
                raise ValueError("Ação de preparação inválida.")
            self.event.emit("progress", 100)
        except Cancelled:
            self.event.emit("cancelled", "Preparação cancelada.")
        except archives.ArchiveError as error:
            self.event.emit("error", str(error))
        except (OSError, ValueError) as error:
            message = explain(error, "read")
            if getattr(error, "filename", None):
                message += f" {error.filename}"
            self.event.emit("error", message)
        except Exception:
            self.event.emit("error", "Não foi possível preparar o arquivo.")
