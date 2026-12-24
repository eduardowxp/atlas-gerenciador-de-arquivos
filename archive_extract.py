"""Extração segura e seletiva de arquivos virtuais para diretórios reais.

Não depende de Qt. Grava por descritores de diretório com O_NOFOLLOW,
nunca cria links ou arquivos especiais, nunca preserva bits de execução e
publica cada arquivo por renameat2 sem sobrescrever sem decisão explícita.
"""
import ctypes
import errno
import os
from pathlib import Path
import secrets
import shutil
import stat
import tempfile
import threading
import time

import archives
from operations import Cancelled, check_size, explain, identity
import vfs


EXTRACT_FLAGS_NOREPLACE = 1
EXTRACT_FLAGS_EXCHANGE = 2


def _renameat2(source_fd, source_name, target_fd, target_name, flags):
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                       ctypes.c_char_p, ctypes.c_uint]
    rename.restype = ctypes.c_int
    if rename(source_fd, os.fsencode(source_name), target_fd,
              os.fsencode(target_name), flags):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), target_name)


def _stat_at(parent_fd, name):
    try:
        return os.stat(name, dir_fd=parent_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _open_parent(root_fd, parts):
    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=root_fd)
    try:
        for part in parts:
            if not part or part in (".", "..") or "/" in part or "\0" in part:
                raise ValueError("Caminho de destino inválido.")
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                              | os.O_CLOEXEC, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except Exception:
        os.close(fd)
        raise


def _available_name(parent_fd, name, directory):
    if directory:
        stem, suffix = name, ""
    else:
        stem, suffix = os.path.splitext(name)
        if not stem:
            stem, suffix = name, ""
    number = 1
    while number < 100_000:
        label = "cópia" if number == 1 else f"cópia {number}"
        candidate = f"{stem} ({label}){suffix}"
        if _stat_at(parent_fd, candidate) is None:
            return candidate
        number += 1
    raise ValueError("Não foi possível encontrar um nome livre no destino.")


def _origin_identity(location):
    try:
        info = os.stat(location.source)
    except FileNotFoundError:
        raise archives.ArchiveGone("O arquivo compactado não está mais disponível.")
    if not stat.S_ISREG(info.st_mode):
        raise archives.ArchiveError("O arquivo compactado não é um arquivo regular.")
    return identity(info)


class _Extraction:
    def __init__(self, stop, emit, ask, filesystem, destination):
        self.stop = stop
        self.emit = emit
        self.ask = ask
        self.filesystem = filesystem
        self.destination = Path(destination)
        self.rules = {}
        self.skipped_conflicts = 0
        self.ignored_special = 0
        self.completed = 0
        self.count = 0
        self.total = 0
        self.done = 0
        self.written_total = 0
        self.last_emit = 0.0
        self.root_fd = None
        self.origins = {}
        self.stage = "Extraindo"

    def check_stop(self):
        if self.stop.is_set():
            raise Cancelled

    def check_origins(self):
        for path, expected in self.origins.items():
            try:
                info = os.stat(path)
            except FileNotFoundError:
                raise archives.ArchiveGone("O arquivo compactado não está mais disponível.")
            if not stat.S_ISREG(info.st_mode) or identity(info) != expected:
                raise archives.ArchiveChanged("O arquivo compactado mudou durante a operação.")

    def decide(self, kind, source, target):
        action = self.rules.get(kind)
        if action is None:
            if self.ask is None:
                action, repeat = "skip", False
            else:
                action, repeat = self.ask(kind, source, target)
            if not action or action == "cancel":
                raise Cancelled
            if kind == "folder" and action not in ("merge", "both", "skip"):
                action = "merge" if action == "replace" else "skip"
            elif kind == "file" and action not in ("replace", "both", "skip"):
                action = "both"
            elif kind == "mixed" and action not in ("both", "skip"):
                action = "both"
            if repeat:
                self.rules[kind] = action
        if action == "skip":
            self.skipped_conflicts += 1
        return action

    def progress(self, force=False):
        now = time.monotonic()
        if not force and now - self.last_emit < 0.08:
            return
        self.last_emit = now
        if self.total > 0:
            percent = min(99, int(self.done * 100 / self.total))
        elif self.count > 0:
            percent = min(99, int(self.completed * 100 / self.count))
        else:
            percent = 0
        self.emit("detail", (self.stage, min(self.completed + 1, max(self.count, 1)),
                             self.count, self.done, self.total))
        self.emit("progress", percent)

    def emit_progress_force(self):
        self.last_emit = time.monotonic()
        self.progress(True)

    def open_root(self):
        resolved = self.destination.resolve(strict=True)
        self.destination = resolved
        self.root_fd = os.open(resolved, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)

    def close_root(self):
        if self.root_fd is not None:
            try:
                os.close(self.root_fd)
            except OSError:
                pass
            self.root_fd = None

    def sync_dir(self, fd):
        os.fsync(fd)

    def _display_target(self, parts):
        return self.destination.joinpath(*parts)

    def process_directory(self, node, target_parts, origin_location):
        parent_parts, name = target_parts[:-1], target_parts[-1]
        parent_fd = _open_parent(self.root_fd, parent_parts)
        try:
            current = _stat_at(parent_fd, name)
            chosen = target_parts
            if current is None:
                os.mkdir(name, 0o755, dir_fd=parent_fd)
                self.sync_dir(parent_fd)
            elif stat.S_ISDIR(current.st_mode):
                action = self.decide("folder", vfs.location_text(origin_location),
                                     self._display_target(target_parts))
                if action == "skip":
                    return None
                if action == "merge":
                    chosen = target_parts
                else:
                    new_name = _available_name(parent_fd, name, True)
                    os.mkdir(new_name, 0o755, dir_fd=parent_fd)
                    self.sync_dir(parent_fd)
                    chosen = parent_parts + (new_name,)
            else:
                action = self.decide("mixed", vfs.location_text(origin_location),
                                     self._display_target(target_parts))
                if action == "skip":
                    return None
                new_name = _available_name(parent_fd, name, True)
                os.mkdir(new_name, 0o755, dir_fd=parent_fd)
                self.sync_dir(parent_fd)
                chosen = parent_parts + (new_name,)
            self.check_origins()
            for child in node.children.values():
                self.process_node(child, chosen + (child.name,), origin_location)
            return chosen
        finally:
            os.close(parent_fd)

    def process_file(self, node, target_parts, origin_location, catalog):
        entry = node.entry
        if entry is None:
            raise archives.CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
        if entry.encrypted:
            raise archives.EncryptedArchive("Este arquivo está protegido por senha, o que ainda não é suportado.")
        if entry.size is not None and entry.size > archives.MAX_ENTRY_BYTES:
            raise archives.LimitExceeded("Um arquivo selecionado excede o limite seguro de extração.")
        parent_parts, name = target_parts[:-1], target_parts[-1]
        parent_fd = _open_parent(self.root_fd, parent_parts)
        temp_name = None
        fd = -1
        try:
            current = _stat_at(parent_fd, name)
            existing = None
            if current is not None:
                kind = "file" if stat.S_ISREG(current.st_mode) else "mixed"
                action = self.decide(kind, vfs.location_text(origin_location),
                                     self._display_target(target_parts))
                if action == "skip":
                    return
                if action == "both":
                    name = _available_name(parent_fd, name, False)
                elif kind == "file" and action == "replace":
                    existing = identity(current)
                else:
                    action = "both"
                    name = _available_name(parent_fd, name, False)
            self.check_origins()
            temp_name = f".atlas-extract-{secrets.token_hex(10)}"
            fd = os.open(temp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
                         | os.O_CLOEXEC, 0o600, dir_fd=parent_fd)
            written = 0
            with os.fdopen(fd, "wb", closefd=True) as output:
                fd = -1
                with catalog.backend.open_entry(entry) as stream:
                    while True:
                        self.check_stop()
                        chunk = stream.read(archives.READ_BLOCK)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > archives.MAX_ENTRY_BYTES:
                            raise archives.LimitExceeded("Um arquivo selecionado excede o limite seguro de extração.")
                        if entry.size is not None and written > entry.size:
                            raise archives.CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
                        self.written_total += len(chunk)
                        if self.written_total > archives.MAX_TOTAL_EXTRACT:
                            raise archives.LimitExceeded("A extração excede o limite seguro total de dados.")
                        self.done += len(chunk)
                        self.progress()
                        self.check_origins()
                        output.write(chunk)
                output.flush()
                os.fsync(output.fileno())
            if entry.size is not None and written != entry.size:
                raise archives.CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
            self.check_stop()
            self.check_origins()
            check_size(written, self.filesystem)
            if existing is not None:
                current = _stat_at(parent_fd, name)
                if current is None or identity(current) != existing:
                    raise ValueError(f"O destino mudou durante a operação. Confira {self._display_target(target_parts)}")
                _renameat2(parent_fd, temp_name, parent_fd, name, EXTRACT_FLAGS_EXCHANGE)
                try:
                    self.sync_dir(parent_fd)
                except OSError:
                    try:
                        _renameat2(parent_fd, temp_name, parent_fd, name, EXTRACT_FLAGS_EXCHANGE)
                    except OSError:
                        pass
                    raise
                old_temp = temp_name
                temp_name = None
                try:
                    os.unlink(old_temp, dir_fd=parent_fd)
                except OSError as error:
                    raise archives.ArchiveError(
                        f"O arquivo foi extraído, mas a versão anterior não pôde ser removida em "
                        f"{self._display_target(target_parts)}.")
            else:
                _renameat2(parent_fd, temp_name, parent_fd, name, EXTRACT_FLAGS_NOREPLACE)
                temp_name = None
                try:
                    self.sync_dir(parent_fd)
                except OSError:
                    try:
                        os.unlink(name, dir_fd=parent_fd)
                    except OSError:
                        pass
                    raise
            self.completed += 1
            self.progress()
            self.emit("log", f"Extraído · {self._display_target(target_parts)}")
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
            if temp_name:
                try:
                    os.unlink(temp_name, dir_fd=parent_fd)
                except OSError:
                    pass
            os.close(parent_fd)

    def process_node(self, node, target_parts, root_location):
        self.check_stop()
        if node.kind == "dir":
            self.process_directory(node, target_parts, root_location)
        elif node.kind == "file":
            catalog = self.catalogs.get((root_location.source, root_location.layers))
            if catalog is None:
                # Cada nó mantém o próprio catálogo no mapa abaixo.
                raise archives.ArchiveError("O arquivo compactado não está mais disponível.")
            origin = vfs.VirtualPath(root_location.source, root_location.layers, node.parts)
            self.process_file(node, target_parts, origin, catalog)
        else:
            self.ignored_special += 1


def _collect_roots(locations, all_contents):
    """Devolve raízes (node, catálogo, topo, local raiz) e catálogos usados."""
    prepared = []
    for location in locations:
        if not isinstance(location, vfs.VirtualPath):
            raise ValueError("A extração aceita apenas origens dentro de arquivos compactados.")
        catalog, node = archives.node_for_location(location)
        if all_contents:
            if not node.is_dir:
                raise archives.UnsupportedArchive("Este item não é uma pasta.")
            for child in node.children.values():
                prepared.append((child, child.name, catalog, location))
        else:
            prepared.append((node, node.name, catalog, location))
    return prepared


def _preflight(prepared, destination):
    count = total = ignored = 0
    known = True
    for node, top, catalog, location in prepared:
        for _, item in node.walk(top):
            if item.kind == "dir":
                continue
            if item.kind != "file":
                ignored += 1
                continue
            entry = item.entry
            if entry is None:
                raise archives.CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
            if entry.encrypted:
                raise archives.EncryptedArchive("Este arquivo está protegido por senha, o que ainda não é suportado.")
            if entry.size is not None and entry.size > archives.MAX_ENTRY_BYTES:
                raise archives.LimitExceeded("Um arquivo selecionado excede o limite seguro de extração.")
            if archives.suspicious_ratio(entry.size, entry.compressed_size):
                raise archives.LimitExceeded(
                    "O conteúdo parece exceder os limites seguros de descompressão (possível bomba).")
            count += 1
            if entry.size is None:
                known = False
            else:
                total += entry.size
    if total > archives.MAX_TOTAL_EXTRACT:
        raise archives.LimitExceeded("A extração excede o limite seguro total de dados.")
    if known and total > archives.free_space(destination):
        raise archives.ArchiveError("Não há espaço suficiente no destino.")
    return count, total, ignored


DRAG_LIMIT = 256 << 20


def prepare_drag(locations, stop=None):
    """Materializa uma seleção virtual em cópia temporária privada para arrastar.

    O limite evita bloquear a interface com seleções muito grandes. O
    resultado são caminhos reais prontos para a área de transferência de
    arraste, removidos na limpeza do armazenamento temporário do Atlas.
    """
    locations = list(locations)
    if not locations:
        raise archives.ArchiveError("Nenhum item selecionado para arrastar.")
    total = 0
    for location in locations:
        _, node = archives.node_for_location(location)
        if node.kind not in ("dir", "file"):
            raise archives.ArchiveError("Links e arquivos especiais não podem ser arrastados.")
        for _, item in node.walk():
            if item.kind != "file" or item.entry is None:
                continue
            if item.entry.encrypted:
                raise archives.EncryptedArchive(
                    "Este arquivo está protegido por senha, o que ainda não é suportado.")
            if item.entry.size:
                total += item.entry.size
                if total > DRAG_LIMIT:
                    raise archives.LimitExceeded(
                        "A seleção é grande demais para arrastar. Use Extrair seleção…")
    root = Path(tempfile.mkdtemp(prefix="drag-", dir=str(archives.TEMP.directory())))
    os.chmod(root, 0o700)
    events = []
    stop = stop or threading.Event()
    extract_job(locations, root, stop, lambda key, value: events.append((key, value)),
                ask=None, all_contents=False)
    status, message = events[-1] if events else ("error", "Não foi possível preparar o arraste.")
    if status == "error":
        shutil.rmtree(root, ignore_errors=True)
        raise archives.ArchiveError(message)
    if status == "cancelled":
        shutil.rmtree(root, ignore_errors=True)
        raise Cancelled
    paths = []
    for location in locations:
        try:
            _, node = archives.node_for_location(location)
        except archives.ArchiveError:
            continue
        candidate = root / node.name
        if os.path.lexists(candidate):
            paths.append(candidate)
    if not paths:
        shutil.rmtree(root, ignore_errors=True)
        raise archives.ArchiveError("Nenhum item pôde ser preparado para arrastar.")
    return paths


def extract_job(locations, destination, stop, emit, ask=None, all_contents=False, filesystem=""):
    """Extrai itens virtuais para um diretório real, emitindo eventos de progresso."""
    job = None
    try:
        destination = Path(destination)
        if not destination.is_dir() or not os.access(destination, os.W_OK | os.X_OK):
            raise PermissionError(errno.EACCES, "destino", str(destination))
        prepared = _collect_roots(locations, all_contents)
        job = _Extraction(stop, emit, ask, filesystem, destination)
        for _, _, catalog, location in prepared:
            path = str(location.source)
            if path not in job.origins:
                job.origins[path] = _origin_identity(location)
        count, total, ignored = _preflight(prepared, destination)
        job.count, job.total = count, total
        job.catalogs = {}
        for node, top, catalog, location in prepared:
            job.catalogs[(location.source, location.layers)] = catalog
        job.open_root()
        job.emit_progress_force()
        for node, top, catalog, location in prepared:
            root_location = vfs.VirtualPath(location.source, location.layers, ())
            if all_contents:
                # Recalcula o local do nó no catálogo para mensagens e conferências.
                job.process_node(node, (top,), vfs.VirtualPath(location.source, location.layers, ()))
            else:
                job.process_node(node, (top,), root_location)
            job.check_stop()
        emit("progress", 100)
        summary = f"{job.completed} arquivo(s) extraído(s)."
        if job.skipped_conflicts:
            summary += f" {job.skipped_conflicts} conflito(s) ignorado(s)."
        if job.ignored_special:
            summary += f" {job.ignored_special} link(s) ou arquivo(s) especial(is) ignorado(s)."
        emit("success", summary)
    except Cancelled:
        emit("cancelled", "Extração cancelada. Os itens concluídos permanecem no destino.")
    except archives.ArchiveError as error:
        emit("error", str(error))
    except MemoryError:
        emit("error", "A extração exige memória acima do limite permitido.")
    except (OSError, ValueError) as error:
        message = explain(error, "write")
        if getattr(error, "filename", None):
            message += f" {error.filename}"
        emit("error", message)
    except Exception:
        emit("error", "Não foi possível concluir a extração.")
    finally:
        if job is not None:
            job.close_root()
