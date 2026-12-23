"""Motor extraído de copia-segura-main/copia_segura.py, sem a interface Tk."""
import ctypes
import fcntl
import json
from contextlib import contextmanager, ExitStack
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
    _rename(temporary, target, 1)


def _rename(temporary, target, flags):
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(-100, os.fsencode(temporary), -100, os.fsencode(target), flags):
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


def exchange(first, second):
    # RENAME_EXCHANGE deixa a versão anterior acessível pelo primeiro nome.
    _rename(first, second, 2)


def same_version(path, version):
    # rename altera ctime. Compare dispositivo, inode, tamanho e mtime.
    return fingerprint(path.lstat())[:4] == version[:4]


def commit(temporary, target, expected, written):
    if expected:
        check_target(target, expected)
        exchange(temporary, target)
    else:
        publish(temporary, target)

    try:
        if not same_version(target, written):
            raise ValueError(f"O destino foi alterado. Confira {target}.")
        if expected and not same_version(temporary, expected):
            raise ValueError(f"O destino mudou durante a substituição. Confira {target}")
        sync_directory(target.parent)
    except (OSError, ValueError) as failure:
        # Nunca desfaça por cima de uma nova edição detectada no destino.
        try:
            if not same_version(target, written):
                raise ValueError
            if expected:
                exchange(temporary, target)
            else:
                publish(target, temporary)
        except (OSError, ValueError):
            raise ValueError(
                f"Não foi possível desfazer a publicação. Confira {target} e {temporary}."
            ) from failure
        try:
            sync_directory(target.parent)
        except OSError:
            raise ValueError(
                f"Operação desfeita, mas a gravação no disco não foi confirmada. Confira {target}."
            ) from failure
        raise

    if expected:
        try:
            if not same_version(temporary, expected):
                raise ValueError
            temporary.unlink()
        except (OSError, ValueError) as error:
            raise ValueError(
                f"Cópia publicada em {target}. Versão anterior requer conferência em {temporary}."
            ) from error


@contextmanager
def staging(target):
    """Registre apenas o temporário desta operação no estado privado do usuário."""
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home()/".local/state")
    folder = state/"atlas"/"transfers"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    record = folder/hashlib.sha256(os.fsencode(target)).hexdigest()
    with os.fdopen(os.open(record, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+b") as log:
        try:
            fcntl.flock(log, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError(f"Já existe uma cópia em andamento para {target}.")
        if not os.path.samestat(record.lstat(), os.fstat(log.fileno())):
            raise ValueError(f"O registro de transferência mudou. Tente novamente em {target}.")
        previous = log.read(1024)
        if previous:
            try:
                name, device, inode = json.loads(previous)
                if not isinstance(name, str) or not name.startswith(".copia-segura-") or Path(name).name != name:
                    raise ValueError
            except (TypeError, ValueError):
                raise ValueError(f"Registro de cópia inválido. Confira {record}.")
            old = target.parent/name
            if old == target:
                raise ValueError(f"Registro de cópia incompatível. Confira {record}.")
            try:
                info = old.lstat()
            except FileNotFoundError:
                pass
            else:
                if (info.st_dev, info.st_ino) != (device, inode) or not stat.S_ISREG(info.st_mode):
                    raise ValueError(f"Versão recuperada requer conferência. Confira {old}.")
                old.unlink()

        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".copia-segura-", delete=False) as output:
            path = Path(output.name)
            identity = fingerprint(os.fstat(output.fileno()))[:2]
            try:
                log.seek(0)
                log.truncate()
                log.write(json.dumps([path.name, *identity]).encode())
                log.flush()
                os.fdatasync(log.fileno())
                yield output
            finally:
                try:
                    current = path.lstat()
                except FileNotFoundError:
                    pass
                else:
                    if fingerprint(current)[:2] == identity:
                        path.unlink()
                record.unlink(missing_ok=True)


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
            with ExitStack() as stack:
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
                        output = stack.enter_context(staging(target))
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
                        commit(temporary, target, expected, written)
                        copied += 1
                        emit("log", f"Copiado e verificado · {target}")
                    else:
                        identical += 1
                        emit("log", f"Já era idêntico · {target}")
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
