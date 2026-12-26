"""Leitura de membros protegidos via 7-Zip, sem extrair caminhos no disco."""
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
import os
import selectors
import shutil
import subprocess
import tempfile
import time

import archives
from operations import Cancelled

_access = ContextVar("archive_access", default=None)


@contextmanager
def access(session, stop, interactive=True, reuse_limit=None):
    # A abertura inspeciona a assinatura antes de solicitar os mesmos bytes.
    with ExitStack() as resources:
        cache = {} if reuse_limit is not None else None
        token = _access.set((session, stop, interactive, resources, cache, reuse_limit))
        try:
            yield
        finally:
            _access.reset(token)


def _run(tool, backend, password, stop, output, entry, limit):
    listing = entry is None
    args = ["l", "-slt", "-ba"] if listing else ["x", "-so"]
    fd, _ = archives._open_source(backend.path, backend.identity)
    try:
        cmd = [tool, *args, "-bd", "-y", "-spd", "-ssc", "-sccUTF-8",
               "-t" + backend.format, "--", f"/proc/self/fd/{fd}"]
        if not listing:
            cmd.append(entry.raw_name)
        proc = subprocess.Popen(cmd, pass_fds=(fd,), stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    finally:
        os.close(fd)
    errors = bytearray()
    with proc, selectors.DefaultSelector() as poll:
        try:
            deadline = time.monotonic() + 120
            try:
                proc.stdin.write(password + b"\n")
                proc.stdin.close()
            except BrokenPipeError:
                pass
            poll.register(proc.stdout, selectors.EVENT_READ)
            poll.register(proc.stderr, selectors.EVENT_READ)
            while poll.get_map() or proc.poll() is None:
                if stop.is_set():
                    raise Cancelled
                if time.monotonic() > deadline:
                    raise archives.LimitExceeded("O 7-Zip excedeu o tempo de leitura.")
                if not poll.get_map():
                    try:
                        proc.wait(timeout=.1)
                    except subprocess.TimeoutExpired:
                        pass
                    continue
                for key, _ in poll.select(.1):
                    block = os.read(key.fd, 65536)
                    if not block:
                        poll.unregister(key.fd)
                    elif key.fileobj is proc.stderr:
                        errors.extend(block[:4096-len(errors)])
                    elif output.tell() + len(block) > limit:
                        raise archives.LimitExceeded("O conteúdo protegido excede o limite seguro.")
                    else:
                        output.write(block)
        finally:
            if proc.poll() is None:
                proc.kill()
    if proc.returncode:
        if b"wrong password" in errors.lower():
            return False
        raise archives.ArchiveError("O 7-Zip não conseguiu ler o arquivo. Verifique o formato e a integridade.")
    if not listing and output.tell() != entry.size:
        raise archives.CorruptArchive("O tamanho do arquivo protegido não confere.")
    output.seek(0)
    return True


@contextmanager
def unlocked(backend, entry=None):
    context = _access.get()
    if not context:
        raise archives.EncryptedArchive("Este arquivo está protegido por senha.")
    session, stop, interactive, resources, cache, reuse_limit = context
    tool = shutil.which("7zz") or shutil.which("7z")
    if not tool:
        raise archives.MissingDependency("Instale o 7-Zip para abrir arquivos protegidos por senha.")
    limit = 32 << 20
    if entry is not None:
        limit = entry.size
        if limit is None or not 0 <= limit <= archives.MAX_ENTRY_BYTES:
            raise archives.LimitExceeded("Tamanho inválido para o arquivo protegido.")
    key = (str(backend.path), backend.identity)
    if entry is not None and cache is not None:
        if limit > reuse_limit:
            raise archives.LimitExceeded("O arquivo excede o limite seguro de abertura.")
        member = (key, entry.seq)
        if member in cache:
            stream = cache[member]
            stream.seek(0)
            yield stream
            return
    password = session.saved.get(key)
    retry = False
    while not stop.is_set():
        if not password:
            if not interactive:
                raise archives.EncryptedArchive("Abra o item com Espaço e informe a senha antes de arrastar.")
            password = session.request(backend.path.name, retry, stop)
            if not password or stop.is_set():
                raise Cancelled
        # Nenhum byte é entregue antes da validação final pelo 7-Zip.
        with ExitStack() as attempt:
            output = attempt.enter_context(tempfile.TemporaryFile())
            if _run(tool, backend, password, stop, output, entry, limit):
                if stop.is_set():
                    raise Cancelled
                session.saved[key] = password
                if entry is not None and cache is not None:
                    resources.enter_context(attempt.pop_all())
                    cache[member] = output
                yield output
                return
        session.saved.pop(key, None)
        password = None
        retry = True
    raise Cancelled


def protected_listing(backend):
    """Cabeçalhos cifrados. Só nomes validados pelo catálogo viram destinos."""
    with unlocked(backend) as output:
        records = []
        fields = {}
        for line in output:
            if not line.strip():
                if fields:
                    records.append(_entry(fields, len(records)))
                    fields = {}
                continue
            if b" = " not in line:
                if not fields and not records and line.startswith(b"Enter password"):
                    continue
                raise archives.CorruptArchive("Listagem protegida inválida.")
            name, value = line.rstrip(b"\r\n").split(b" = ", 1)
            if name in fields or len(fields) > 64:
                raise archives.CorruptArchive("Listagem protegida ambígua.")
            fields[name] = value
        if fields:
            records.append(_entry(fields, len(records)))
        return records


def _entry(fields, seq):
    if seq >= archives.MAX_ENTRIES:
        raise archives.LimitExceeded("O compactado contém entradas demais.")
    try:
        name = fields[b"Path"].decode()
        size = int(fields[b"Size"])
        packed = int(fields.get(b"Packed Size") or 0) or None
    except (KeyError, ValueError):
        raise archives.CorruptArchive("Metadados protegidos inválidos.") from None
    attr = fields.get(b"Attributes", b"")
    mode = attr.split()[-1] if attr else b""
    kind = "file"
    if attr.startswith(b"D") or fields.get(b"Folder") == b"+" or mode.startswith(b"d"):
        kind = "dir"
    elif mode.startswith(b"l") or b"Symbolic Link" in fields or b"Hard Link" in fields:
        kind = "link"
    elif len(mode) >= 10 and not mode.startswith(b"-"):
        kind = "special"
    return archives.Entry(seq, name, (), kind, size, packed,
                          mode=0o111 if b"x" in mode else 0, encrypted=True)
