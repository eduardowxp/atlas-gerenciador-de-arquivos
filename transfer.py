"""Motor extraído de copia-segura-main/copia_segura.py, sem a interface Tk."""
import ctypes
import errno
import hashlib
import os
import stat
import tempfile
from operations import Cancelled, Decisions, check_size, check_target, explain, identity as fingerprint
import time
from pathlib import Path
BLOCK = 4 * 1024 * 1024


def publish(temporary, target):
    # RENAME_NOREPLACE publica atomicamente sem substituir um arquivo concorrente.
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(temporary), -100, os.fsencode(target), 1):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), target)


def digest(stream, check, consume):
    result = hashlib.sha256()
    while chunk := stream.read(BLOCK):
        check()
        result.update(chunk)
        consume(chunk)
    return result.digest()


def plan(sources, destination, check, decisions=None):
    entries = []
    roots = set()

    def visit(source, target):
        check()
        info = source.lstat()
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise ValueError(f"Tipo de arquivo não aceito: {source}")
        expected = None
        if decisions:
            target, expected = decisions.resolve(source,target)
            if target is None:
                return
        if stat.S_ISDIR(info.st_mode):
            entries.append((source, target, info, True, expected))
            for child in source.iterdir():
                visit(child, target / child.name)
        else:
            entries.append((source, target, info, False, expected))

    for source in sources:
        target = destination / source.name
        if target in roots:
            raise ValueError(f"Duas origens usariam o mesmo nome no destino: {target.name}")
        roots.add(target)
        resolved = source.resolve()
        if resolved == destination or resolved in destination.parents or (not decisions and resolved == target):
            raise ValueError("Não é possível copiar uma pasta para dentro de si mesma.")
        visit(source, target)
    return entries


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def copy_job(sources, destination, stop, emit, ask=None, filesystem=""):
    context = "read"
    decisions = Decisions(ask) if ask else None
    def check():
        if stop.is_set():
            raise Cancelled

    try:
        destination = destination.resolve(strict=True)
        destination_id = fingerprint(destination.stat())[:2]
        def check_volume():
            try:
                current = fingerprint(destination.stat())[:2]
            except FileNotFoundError:
                current = None
            if current != destination_id:
                raise OSError(errno.ENODEV, "Destino indisponível")

        entries = plan(sources, destination, check, decisions)
        check()
        for _, _, info, directory, _ in entries:
            if not directory:
                check_size(info.st_size, filesystem)
        total = sum(info.st_size * 2 for _, _, info, directory, _ in entries if not directory)
        done = copied = identical = 0
        count = sum(not folder for *_,folder,_ in entries)
        stage = "Copiando"
        last = 0.0

        def advance(chunk):
            nonlocal done, last
            done += len(chunk)
            now = time.monotonic()
            if now - last >= 0.08:
                emit("detail", (stage, copied+identical+1, count, done, total))
                emit("progress", min(99,100 * done / max(total,1)))
                last = now

        for source, target, info, directory, expected in entries:
            check()
            stage = "Copiando"
            context = "write"
            check_volume()
            if target.parent.resolve(strict=True) != target.parent:
                raise ValueError("A pasta de destino mudou durante a operação.")
            if directory:
                try:
                    target.mkdir(mode=0o700)
                except FileExistsError:
                    if decisions:
                        if expected is None:
                            raise
                        check_target(target,expected)
                    if not stat.S_ISDIR(target.lstat().st_mode):
                        raise ValueError(f"Já existe um item incompatível em {target}")
                else:
                    sync_directory(target.parent)
                    emit("log", f"Pasta criada · {target}")
                continue

            temporary = None
            context = "read"
            try:
                with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as origin:
                    if fingerprint(os.fstat(origin.fileno())) != fingerprint(info):
                        raise ValueError(f"A origem mudou durante a operação: {source}")
                    try:
                        existing = target.lstat()
                    except FileNotFoundError:
                        existing = None

                    if decisions and existing is not None and not expected:
                        raise FileExistsError(errno.EEXIST, "O destino mudou", target)
                    if existing is not None and not expected:
                        if not stat.S_ISREG(existing.st_mode) or existing.st_size != info.st_size:
                            raise ValueError(f"Já existe um item diferente em {target}")
                        stage = "Comparando"
                        original_hash = digest(origin, check, advance)
                        with os.fdopen(os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as current:
                            if fingerprint(os.fstat(current.fileno())) != fingerprint(existing):
                                raise ValueError(f"O destino mudou durante a operação: {target}")
                            stage = "Verificando"
                            verified_hash = digest(current, check, advance)
                            if fingerprint(target.lstat()) != fingerprint(existing):
                                raise ValueError(f"O destino mudou durante a operação: {target}")
                    else:
                        context = "write"
                        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".copia-segura-", delete=False) as output:
                            temporary = Path(output.name)

                            def write(chunk):
                                nonlocal context
                                context = "write"
                                output.write(chunk)
                                context = "read"
                                advance(chunk)

                            context = "read"
                            original_hash = digest(origin, check, write)
                            context = "write"
                            output.flush()
                            os.utime(output.fileno(), ns=(info.st_atime_ns, info.st_mtime_ns))
                            os.fsync(output.fileno())
                            written = fingerprint(os.fstat(output.fileno()))
                            output.seek(0)
                            stage = "Verificando"
                            context = "read"
                            verified_hash = digest(output, check, advance)

                    if fingerprint(source.lstat()) != fingerprint(info):
                        raise ValueError(f"A origem mudou durante a operação: {source}")
                    if original_hash != verified_hash:
                        raise ValueError(f"O conteúdo no destino diverge da origem: {target}")
                    check()
                    if temporary is not None:
                        if fingerprint(temporary.lstat()) != written:
                            raise ValueError("O arquivo temporário mudou durante a cópia.")
                        context = "write"
                        check_volume()
                        if expected:
                            check_target(target,expected)
                            os.replace(temporary,target)
                        else:
                            publish(temporary, target)
                        temporary = None
                        sync_directory(target.parent)
                        copied += 1
                        emit("log", f"Copiado e verificado · {target}")
                    else:
                        identical += 1
                        emit("log", f"Já era idêntico · {target}")
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)

        emit("progress", 100)
        summary = f"{copied} arquivo(s) copiado(s) e verificado(s)."
        if identical:
            summary += f" {identical} já eram idênticos."
        if decisions and decisions.skipped:
            summary += f" {decisions.skipped} item(ns) ignorado(s)."
        emit("success", summary)
    except Cancelled:
        emit("cancelled", "Cópia cancelada. Os itens concluídos permanecem no destino.")
    except (OSError, ValueError, AttributeError) as error:
        message = explain(error,context)
        if getattr(error,"filename",None):
            message += f" {error.filename}"
        emit("error",message)
