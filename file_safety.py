"""Classificação de risco de execução pelo sufixo e pelo conteúdo."""
import os
from pathlib import Path
from PySide6.QtCore import QMimeDatabase
import vfs

DANGEROUS_SUFFIXES = (".desktop", ".sh", ".appimage", ".exe", ".bat", ".run")
INERT_MIME_PREFIXES = ("image/", "audio/", "video/")
INERT_MIME_TYPES = {"application/pdf"}


def inert_mime(mime):
    """Tipos cujo bit de execução não transforma a abertura em execução."""
    name = mime.name()
    return name in INERT_MIME_TYPES or name.startswith(INERT_MIME_PREFIXES)


def risky_executable_path(path):
    """Confirma apenas executáveis reais, não imagens com permissão +x."""
    if path.suffix.lower() in DANGEROUS_SUFFIXES:
        return True
    if not os.access(path, os.X_OK):
        return False
    try:
        mime = QMimeDatabase().mimeTypeForFile(str(path), QMimeDatabase.MatchContent)
    except Exception:
        return True
    return not inert_mime(mime)


def risky_executable_entry(location, name, entry):
    """Equivalente para entradas virtuais; em erro, mantém a confirmação."""
    if Path(name).suffix.lower() in DANGEROUS_SUFFIXES:
        return True
    if not (entry is not None and entry.mode and entry.mode & 0o111):
        return False
    try:
        with vfs.provider_for(location).open_stream(location) as stream:
            head = stream.read(8192)
        mime = QMimeDatabase().mimeTypeForData(head)
    except Exception:
        return True
    return not inert_mime(mime)
