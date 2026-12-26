"""Leitura segura de arquivos compactados sem extração completa.

ZIP e TAR/TAR.GZ/TAR.XZ/TAR.BZ2 usam a biblioteca padrão. 7Z e RAR são
lidos pela libarchive do sistema, via ctypes, quando disponível. O módulo
não depende de Qt e fornece a base para extração e pré-visualização.
"""
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import ctypes
import ctypes.util
import errno
import gzip
import hashlib
import os
from pathlib import Path
import shutil
import stat
import tarfile
import tempfile
import threading
import time
import zipfile

from operations import Cancelled, identity
import vfs

try:
    import lzma
except ImportError:  # pragma: no cover - depende da compilação do Python
    lzma = None
try:
    import bz2
except ImportError:  # pragma: no cover
    bz2 = None
try:
    import zlib
except ImportError:  # pragma: no cover
    zlib = None


# Limites de segurança. Testes podem reduzi-los temporariamente.
MAX_ENTRIES = 200_000
MAX_PATH_PARTS = 128
MAX_NAME_BYTES = 4096
MAX_ENTRY_BYTES = 2 << 30          # 2 GiB por arquivo extraído
MAX_TOTAL_EXTRACT = 8 << 30        # 8 GiB por operação
MAX_COMPRESSION_RATIO = 1000       # acima disso, entradas grandes são suspeitas
RATIO_CHECK_FROM = 16 << 20
MIN_SCAN_BYTES = 16 << 20          # margem para listar TAR comprimido
MAX_SCAN_BYTES = 16 << 30          # teto de descompressão durante a listagem
MAX_NESTED_BYTES = 1 << 30         # 1 GiB para compactados aninhados
READ_BLOCK = 1 << 20

ZIP_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
SEVEN_MAGIC = b"7z\xbc\xaf\x27\x1c"
RAR_MAGIC = (b"Rar!\x1a\x07\x00", b"Rar!\x1a\x07\x01\x00")
GZIP_MAGIC = b"\x1f\x8b"
BZIP_MAGIC = b"BZh"
XZ_MAGIC = b"\xfd7zXZ\x00"

ARCHIVE_EXTENSIONS = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".txz",
                      ".tar.bz2", ".tbz2", ".tbz", ".7z", ".rar")
# Formatos que também são ZIP, mas devem continuar abrindo no aplicativo padrão.
NON_ARCHIVE_CONTAINERS = {
    "docx", "docm", "dotx", "xlsx", "xlsm", "xltx", "pptx", "pptm", "potx",
    "odt", "ods", "odp", "ott", "ots", "otp", "epub", "apk", "ipa", "whl",
    "xpi", "vsix", "nupkg", "jar", "war", "ear",
}

FORMAT_LABELS = {
    "zip": "ZIP", "tar": "TAR", "tar.gz": "TAR.GZ", "tar.xz": "TAR.XZ",
    "tar.bz2": "TAR.BZ2", "7z": "7Z", "rar": "RAR",
}


class ArchiveError(Exception):
    """Erro com mensagem adequada para exibição no Atlas."""


class UnsupportedArchive(ArchiveError):
    pass


class CorruptArchive(ArchiveError):
    pass


class EncryptedArchive(ArchiveError):
    pass


class LimitExceeded(ArchiveError):
    pass


class MissingDependency(ArchiveError):
    pass


class ArchiveGone(ArchiveError):
    pass


class ArchiveChanged(ArchiveError):
    pass


def _message_for_text(text):
    low = (text or "").lower()
    if any(token in low for token in ("passphrase", "password", "encrypted", "criptograf")):
        return EncryptedArchive("Este arquivo compactado está protegido por senha, o que ainda não é suportado.")
    if any(token in low for token in ("no such file", "não está", "no such")):
        return ArchiveGone("O arquivo compactado não está mais disponível.")
    if any(token in low for token in ("permission", "permiss")):
        return ArchiveError("Você não tem permissão para acessar este arquivo compactado.")
    return CorruptArchive("O arquivo compactado está corrompido ou incompleto.")


def _map_error(error):
    if isinstance(error, ArchiveError):
        return error
    if isinstance(error, FileNotFoundError):
        return ArchiveGone("O arquivo compactado não está mais disponível.")
    if isinstance(error, PermissionError):
        return ArchiveError("Você não tem permissão para acessar este arquivo compactado.")
    if isinstance(error, MemoryError):
        return LimitExceeded("O arquivo compactado exige memória acima do limite permitido.")
    if isinstance(error, RuntimeError):
        return _message_for_text(str(error))
    if isinstance(error, zipfile.BadZipFile):
        return CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
    if isinstance(error, tarfile.TarError):
        return CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
    if lzma is not None and isinstance(error, lzma.LZMAError):
        return CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
    if zlib is not None and isinstance(error, zlib.error):
        return CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
    if isinstance(error, (EOFError, ValueError, OSError, OverflowError)):
        return CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
    return ArchiveError("Não foi possível ler o arquivo compactado.")


def _suffix_name(path):
    return Path(path).name.lower()


def has_archive_extension(path):
    name = _suffix_name(path)
    return any(name.endswith(ext) for ext in ARCHIVE_EXTENSIONS)


def _is_document_container(path):
    name = _suffix_name(path)
    suffix = name.rsplit(".", 1)[-1] if "." in name else ""
    return suffix in NON_ARCHIVE_CONTAINERS


def _tar_header_valid(block):
    if len(block) < 512 or not any(block[:512]):
        return False
    field = block[148:156]
    text = field.split(b"\0", 1)[0].strip() or field.strip()
    try:
        expected = int(text, 8)
    except ValueError:
        return False
    data = bytearray(block[:512])
    data[148:156] = b"        "
    return sum(data) == expected


def _open_source(path, expected=None, nofollow=False):
    flags = os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK
    if nofollow:
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise ArchiveGone("O arquivo compactado não está mais disponível.")
    except PermissionError:
        raise ArchiveError("Você não tem permissão para acessar este arquivo compactado.")
    except OSError as error:
        raise _map_error(error)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ArchiveError("O arquivo compactado não é um arquivo regular.")
        current = identity(info)
        if expected is not None and current != expected:
            raise ArchiveChanged("O arquivo compactado mudou durante a operação.")
        return fd, current
    except Exception:
        os.close(fd)
        raise


def _tar_stream(stream, fmt, bound=None):
    if fmt == "tar":
        source = stream
    elif fmt == "tar.gz":
        source = gzip.GzipFile(fileobj=stream, mode="rb")
    elif fmt == "tar.bz2":
        source = bz2.BZ2File(stream, "rb")
    elif fmt == "tar.xz":
        source = lzma.LZMAFile(stream, "rb")
    else:
        raise UnsupportedArchive("Formato de arquivo compactado não suportado.")
    return _BoundedReader(source, bound) if bound is not None else source


def detect_format(path, expected=None):
    """Detecta o formato pelo conteúdo, não pela extensão."""
    fd, _ = _open_source(path, expected)
    try:
        head = os.pread(fd, 512, 0)
    finally:
        os.close(fd)
    if head.startswith(ZIP_MAGIC):
        return "zip"
    if head.startswith(SEVEN_MAGIC):
        return "7z"
    if any(head.startswith(magic) for magic in RAR_MAGIC):
        return "rar"
    compressed = None
    if head.startswith(GZIP_MAGIC):
        compressed = "tar.gz"
    elif head.startswith(BZIP_MAGIC):
        compressed = "tar.bz2"
    elif head.startswith(XZ_MAGIC):
        compressed = "tar.xz"
    if compressed:
        source = None
        try:
            fd, _ = _open_source(path, expected)
            with os.fdopen(fd, "rb") as stream:
                # A detecção precisa apenas do primeiro cabeçalho do TAR.
                source = _tar_stream(stream, compressed, max(MIN_SCAN_BYTES, 4 << 20))
                with tarfile.open(fileobj=source, mode="r:"):
                    return compressed
        except Exception:
            return None
        finally:
            if source is not None:
                try:
                    source.close()
                except Exception:
                    pass
    if b"ustar" in head[257:263] or _tar_header_valid(head):
        return "tar"
    if has_archive_extension(path):
        try:
            fd, _ = _open_source(path, expected)
            with os.fdopen(fd, "rb") as stream:
                with tarfile.open(fileobj=stream, mode="r:"):
                    return "tar"
        except Exception:
            return None
    return None


def looks_like_archive(path):
    """Indica se o clique duplo deve abrir o arquivo como compactado."""
    if _is_document_container(path):
        return False
    if not os.path.isfile(path):
        return False
    detected = detect_format(path)
    if detected:
        return True
    return has_archive_extension(path)


def clean_text(value):
    """Torna nomes de entradas seguros para a interface sem perder Unicode."""
    if not isinstance(value, str):
        return ""
    try:
        return value.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    except UnicodeError:
        return value.encode("utf-8", "replace").decode("utf-8", "replace")


def safe_parts(raw_name):
    """Normaliza e valida um nome interno, rejeitando travessia de caminho."""
    if not isinstance(raw_name, str) or not raw_name or "\0" in raw_name:
        return None
    if len(raw_name.encode("utf-8", "surrogateescape")) > MAX_NAME_BYTES:
        return None
    name = raw_name.replace("\\", "/")
    if name.startswith("/"):
        return None
    if len(name) >= 2 and name[1] == ":" and name[0].isalpha():
        return None
    parts = []
    for part in name.split("/"):
        if part in ("", "."):
            continue
        if part == ".." or "\0" in part:
            return None
        parts.append(part)
    if len(parts) > MAX_PATH_PARTS:
        return None
    return tuple(parts) or None


def suspicious_ratio(size, compressed):
    if size is None or compressed is None or size < RATIO_CHECK_FROM:
        return False
    if compressed <= 0:
        return size > 0
    return size / compressed > MAX_COMPRESSION_RATIO


class _BoundedReader:
    """Limita os bytes descomprimidos lidos durante a listagem de um TAR."""

    def __init__(self, stream, limit):
        self.stream = stream
        self.limit = max(1, int(limit))
        self.count = 0
        self.limit_error = LimitExceeded(
            "O arquivo compactado exige descompressão acima do limite seguro para ser listado.")

    def _advance(self, amount):
        self.count += amount
        if self.count > self.limit:
            raise self.limit_error

    def read(self, size=-1):
        chunk = self.stream.read(size)
        self._advance(len(chunk))
        return chunk

    def readinto(self, buffer):
        count = self.stream.readinto(buffer)
        self._advance(count)
        return count

    def seek(self, offset, whence=0):
        result = self.stream.seek(offset, whence)
        try:
            position = self.stream.tell()
        except Exception:
            position = None
        if isinstance(position, int):
            if position > self.count:
                self.count = position
            if self.count > self.limit:
                raise self.limit_error
        return result

    def tell(self):
        return self.stream.tell()

    def __getattr__(self, name):
        return getattr(self.stream, name)



@dataclass(slots=True)
class Entry:
    seq: int
    raw_name: str
    parts: tuple
    kind: str
    size: object = None
    compressed_size: object = None
    mtime: object = None
    mode: object = None
    encrypted: bool = False
    link: object = None


class Node:
    __slots__ = ("name", "parts", "kind", "entry", "children")

    def __init__(self, name, parts, kind, entry=None):
        self.name = name
        self.parts = parts
        self.kind = kind
        self.entry = entry
        self.children = {}

    @property
    def is_dir(self):
        return self.kind == "dir"

    @property
    def size(self):
        return None if self.entry is None else self.entry.size

    @property
    def compressed_size(self):
        return None if self.entry is None else self.entry.compressed_size

    @property
    def mtime(self):
        return None if self.entry is None else self.entry.mtime

    @property
    def encrypted(self):
        return bool(self.entry and self.entry.encrypted)

    def walk(self, prefix=None):
        """Percorre o nó e seus descendentes, com caminhos relativos ao topo."""
        if prefix is None:
            prefix = (self.name,)
        elif isinstance(prefix, str):
            prefix = (prefix,)
        if self.kind == "dir":
            yield prefix, self
            for child in self.children.values():
                yield from child.walk(prefix + (child.name,))
        else:
            yield prefix, self


class _RawNode:
    __slots__ = ("name", "order", "children", "entries")

    def __init__(self, name, order):
        self.name = name
        self.order = order
        self.children = {}
        self.entries = []


def _unique_name(name, used, directory, serial):
    if serial == 1 and name not in used:
        return name
    number = serial
    while True:
        if directory or "." not in name.lstrip("."):
            candidate = f"{name} ({number})"
        else:
            base, ext = os.path.splitext(name)
            if not base:
                candidate = f"{name} ({number})"
            else:
                candidate = f"{base} ({number}){ext}"
        if candidate not in used:
            return candidate
        number += 1


def build_tree(entries):
    root = _RawNode("", 0)
    order = 0
    for entry in entries:
        current = root
        for index, part in enumerate(entry.parts):
            last = index == len(entry.parts) - 1
            want_dir = not last or entry.kind == "dir"
            child = current.children.get(part)
            if child is None:
                order += 1
                child = _RawNode(part, order)
                current.children[part] = child
            if last:
                child.entries.append(entry)
            current = child

    def convert(raw, prefix):
        nodes = []
        used = set()
        children = sorted(raw.children.values(), key=lambda item: item.order)
        for raw_child in children:
            explicit_dir = [e for e in raw_child.entries if e.kind == "dir"]
            others = [e for e in raw_child.entries if e.kind != "dir"]
            is_dir = bool(raw_child.children) or bool(explicit_dir)
            if is_dir:
                serial = 1
                dir_name = _unique_name(raw_child.name, used, True, serial)
                while dir_name in used:
                    serial += 1
                    dir_name = _unique_name(raw_child.name, used, True, serial)
                used.add(dir_name)
                parts = prefix + (dir_name,)
                node = Node(dir_name, parts, "dir", explicit_dir[0] if explicit_dir else None)
                node.children = {child.parts[-1]: child for child in convert(raw_child, parts)}
                nodes.append(node)
            for index, entry in enumerate(others):
                serial = 1 if not is_dir else 2
                if index and serial == 1:
                    serial = index + 1
                name = _unique_name(raw_child.name, used, False, serial)
                while name in used:
                    serial += 1
                    name = _unique_name(raw_child.name, used, False, serial)
                used.add(name)
                parts = prefix + (name,)
                nodes.append(Node(name, parts, entry.kind, entry))
        return nodes

    display_root = Node("", (), "dir", None)
    for node in convert(root, ()):
        display_root.children[node.name] = node
    return display_root


class _Backend:
    def __init__(self, path, fmt, verified_identity):
        self.path = Path(path)
        self.format = fmt
        self.identity = verified_identity

    def scan(self, stop=None):
        raise NotImplementedError

    def open_entry(self, entry):
        raise NotImplementedError


class ZipBackend(_Backend):
    def scan(self, stop=None):
        fd, _ = _open_source(self.path, self.identity)
        raw_entries = []
        self._items = {}
        with os.fdopen(fd, "rb") as stream:
            try:
                with zipfile.ZipFile(stream) as archive:
                    for seq, info in enumerate(archive.infolist()):
                        if stop is not None and stop.is_set():
                            raise Cancelled
                        if seq >= MAX_ENTRIES:
                            raise LimitExceeded("O arquivo compactado contém entradas demais para ser navegado com segurança.")
                        mode = (info.external_attr >> 16) & 0xFFFF
                        filetype = stat.S_IFMT(mode)
                        if info.is_dir():
                            kind = "dir"
                        elif filetype == stat.S_IFLNK:
                            kind = "link"
                        elif filetype and not stat.S_ISREG(filetype):
                            kind = "special"
                        else:
                            kind = "file"
                        mtime = None
                        try:
                            mtime = datetime(*info.date_time).timestamp()
                        except (ValueError, OverflowError, OSError):
                            pass
                        size = 0 if kind == "dir" else info.file_size
                        raw_entries.append(Entry(seq, clean_text(info.filename), (), kind, size,
                                                 info.compress_size, mtime, mode,
                                                 bool(info.flag_bits & 0x1)))
                        self._items[seq] = info
            except Cancelled:
                raise
            except ArchiveError:
                raise
            except Exception as error:
                raise _map_error(error)
        return raw_entries

    @contextmanager
    def open_entry(self, entry):
        if entry.encrypted:
            raise EncryptedArchive("Este arquivo está protegido por senha, o que ainda não é suportado.")
        fd, _ = _open_source(self.path, self.identity)
        with os.fdopen(fd, "rb") as stream:
            try:
                with zipfile.ZipFile(stream) as archive:
                    info = self._items.get(entry.seq)
                    if info is None:
                        raise ArchiveChanged("O arquivo compactado mudou durante a operação.")
                    with archive.open(info) as member:
                        yield member
            except Cancelled:
                raise
            except ArchiveError:
                raise
            except Exception as error:
                raise _map_error(error)


class TarBackend(_Backend):
    def _stream(self, stream, bound=None):
        return _tar_stream(stream, self.format, bound)

    def scan(self, stop=None):
        fd, _ = _open_source(self.path, self.identity)
        raw_entries = []
        self._items = {}
        compressed_size = max(0, self.identity[2])
        limit = min(MAX_SCAN_BYTES, max(MIN_SCAN_BYTES,
                                        compressed_size * MAX_COMPRESSION_RATIO))
        with os.fdopen(fd, "rb") as stream:
            source = None
            try:
                source = self._stream(stream, limit)
                with tarfile.open(fileobj=source, mode="r:") as archive:
                    count = 0
                    for member in archive:
                        if stop is not None and stop.is_set():
                            raise Cancelled
                        if count >= MAX_ENTRIES:
                            raise LimitExceeded("O arquivo compactado contém entradas demais para ser navegado com segurança.")
                        seq = count
                        count += 1
                        if member.isdir():
                            kind = "dir"
                        elif member.isreg():
                            kind = "file"
                        elif member.issym() or member.islnk():
                            kind = "link"
                        else:
                            kind = "special"
                        mtime = float(member.mtime) if member.mtime is not None else None
                        size = 0 if kind == "dir" else member.size
                        raw_entries.append(Entry(seq, clean_text(member.name), (), kind, size,
                                                 None, mtime, member.mode, False,
                                                 clean_text(member.linkname) or None))
                        self._items[seq] = member
            except Cancelled:
                raise
            except ArchiveError:
                raise
            except Exception as error:
                raise _map_error(error)
            finally:
                if source is not None:
                    try:
                        source.close()
                    except Exception:
                        pass
        return raw_entries

    @contextmanager
    def open_entry(self, entry):
        if entry.kind != "file":
            raise ArchiveError("Este item não é um arquivo regular.")
        fd, _ = _open_source(self.path, self.identity)
        with os.fdopen(fd, "rb") as stream:
            source = None
            try:
                source = self._stream(stream)
                with tarfile.open(fileobj=source, mode="r:") as archive:
                    member = self._items.get(entry.seq)
                    if member is None:
                        raise ArchiveChanged("O arquivo compactado mudou durante a operação.")
                    extracted = archive.extractfile(member)
                    if extracted is None:
                        raise CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
                    try:
                        yield extracted
                    finally:
                        extracted.close()
            except Cancelled:
                raise
            except ArchiveError:
                raise
            except Exception as error:
                raise _map_error(error)
            finally:
                if source is not None:
                    try:
                        source.close()
                    except Exception:
                        pass


_LIBARCHIVE = None
_LIBARCHIVE_ERROR = None
_LIBARCHIVE_LOCK = threading.Lock()


def _library():
    global _LIBARCHIVE, _LIBARCHIVE_ERROR
    with _LIBARCHIVE_LOCK:
        if _LIBARCHIVE is not None:
            return _LIBARCHIVE
        if _LIBARCHIVE_ERROR is not None:
            raise _LIBARCHIVE_ERROR
        name = ctypes.util.find_library("archive") or "libarchive.so.13"
        try:
            lib = ctypes.CDLL(name)
        except OSError:
            _LIBARCHIVE_ERROR = MissingDependency(
                "O suporte a 7Z e RAR requer a biblioteca libarchive (libarchive.so.13).")
            raise _LIBARCHIVE_ERROR
        pointer = ctypes.c_void_p
        lib.archive_read_new.restype = pointer
        for name in ("archive_read_support_filter_all", "archive_read_support_format_all"):
            fn = getattr(lib, name)
            fn.argtypes = [pointer]
            fn.restype = ctypes.c_int
        lib.archive_read_open_fd.argtypes = [pointer, ctypes.c_int, ctypes.c_size_t]
        lib.archive_read_open_fd.restype = ctypes.c_int
        lib.archive_read_next_header.argtypes = [pointer, ctypes.POINTER(pointer)]
        lib.archive_read_next_header.restype = ctypes.c_int
        lib.archive_read_data.argtypes = [pointer, ctypes.c_void_p, ctypes.c_size_t]
        lib.archive_read_data.restype = ctypes.c_ssize_t
        lib.archive_read_free.argtypes = [pointer]
        lib.archive_read_free.restype = ctypes.c_int
        lib.archive_error_string.argtypes = [pointer]
        lib.archive_error_string.restype = ctypes.c_char_p
        for name in ("archive_entry_pathname", "archive_entry_pathname_utf8",
                     "archive_entry_symlink", "archive_entry_hardlink"):
            if hasattr(lib, name):
                fn = getattr(lib, name)
                fn.argtypes = [pointer]
                fn.restype = ctypes.c_char_p
        for name in ("archive_entry_size", "archive_entry_mtime"):
            fn = getattr(lib, name)
            fn.argtypes = [pointer]
            fn.restype = ctypes.c_longlong
        for name in ("archive_entry_size_is_set", "archive_entry_is_encrypted"):
            if hasattr(lib, name):
                fn = getattr(lib, name)
                fn.argtypes = [pointer]
                fn.restype = ctypes.c_int
        for name in ("archive_entry_filetype", "archive_entry_perm"):
            fn = getattr(lib, name)
            fn.argtypes = [pointer]
            fn.restype = ctypes.c_uint
        _LIBARCHIVE = lib
        return lib


def _lib_error(lib, handle):
    raw = lib.archive_error_string(handle)
    text = raw.decode("utf-8", "replace") if raw else ""
    return _message_for_text(text)


def _lib_open(lib, path, expected):
    fd, _ = _open_source(path, expected)
    handle = lib.archive_read_new()
    if not handle:
        os.close(fd)
        raise ArchiveError("Não foi possível iniciar o leitor de arquivos compactados.")
    try:
        if lib.archive_read_support_filter_all(handle) < 0:
            raise _lib_error(lib, handle)
        # format_all já registra ZIP, TAR, 7Z, RAR e RAR5 nas versões atuais.
        if lib.archive_read_support_format_all(handle) < 0:
            raise _lib_error(lib, handle)
        if lib.archive_read_open_fd(handle, fd, 1 << 18) != 0:
            raise _lib_error(lib, handle)
        return handle, fd
    except Exception:
        lib.archive_read_free(handle)
        os.close(fd)
        raise


class _LibarchiveMember:
    def __init__(self, lib, handle, fd, entry):
        self.lib, self.handle, self.fd, self.entry = lib, handle, fd, entry
        self.total = 0
        self.closed = False

    def read(self, size=-1):
        if self.closed:
            return b""
        if size is None or size < 0:
            size = READ_BLOCK
        size = max(1, min(int(size), READ_BLOCK))
        buffer = ctypes.create_string_buffer(size)
        count = self.lib.archive_read_data(self.handle, buffer, size)
        if count < 0:
            raise _lib_error(self.lib, self.handle)
        if count == 0:
            return b""
        self.total += count
        if self.entry.size is not None and self.total > self.entry.size:
            raise CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
        return buffer.raw[:count]

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.lib.archive_read_free(self.handle)
        finally:
            try:
                os.close(self.fd)
            except OSError:
                pass


class LibarchiveBackend(_Backend):
    def scan(self, stop=None):
        lib = _library()
        handle, fd = _lib_open(lib, self.path, self.identity)
        raw_entries = []
        entry_ptr = ctypes.c_void_p()
        seq = 0
        try:
            while True:
                if stop is not None and stop.is_set():
                    raise Cancelled
                result = lib.archive_read_next_header(handle, ctypes.byref(entry_ptr))
                if result == 1:  # ARCHIVE_EOF
                    break
                if result < 0:
                    raise _lib_error(lib, handle)
                if seq >= MAX_ENTRIES:
                    raise LimitExceeded("O arquivo compactado contém entradas demais para ser navegado com segurança.")
                pointer = entry_ptr
                name_fn = getattr(lib, "archive_entry_pathname_utf8", None) or lib.archive_entry_pathname
                raw_name = name_fn(pointer)
                name = clean_text(raw_name.decode("utf-8", "replace")) if raw_name else ""
                filetype = lib.archive_entry_filetype(pointer)
                symlink = None
                hardlink = None
                if hasattr(lib, "archive_entry_symlink"):
                    value = lib.archive_entry_symlink(pointer)
                    symlink = clean_text(value.decode("utf-8", "replace")) if value else None
                    value = lib.archive_entry_hardlink(pointer)
                    hardlink = clean_text(value.decode("utf-8", "replace")) if value else None
                if filetype == stat.S_IFDIR or name.endswith("/"):
                    kind = "dir"
                elif filetype == stat.S_IFLNK or symlink or hardlink:
                    kind = "link"
                elif filetype == stat.S_IFREG or filetype == 0:
                    kind = "file"
                else:
                    kind = "special"
                size_set = True
                if hasattr(lib, "archive_entry_size_is_set"):
                    size_set = bool(lib.archive_entry_size_is_set(pointer))
                size = lib.archive_entry_size(pointer) if size_set else None
                if kind == "dir":
                    size = 0
                if size is not None and size < 0:
                    size = None
                mtime = float(lib.archive_entry_mtime(pointer)) if lib.archive_entry_mtime(pointer) else None
                mode = filetype | lib.archive_entry_perm(pointer)
                encrypted = False
                if hasattr(lib, "archive_entry_is_encrypted"):
                    encrypted = bool(lib.archive_entry_is_encrypted(pointer))
                raw_entries.append(Entry(seq, name, (), kind, size, None, mtime,
                                         mode, encrypted, symlink or hardlink))
                seq += 1
        except Cancelled:
            raise
        except ArchiveError:
            raise
        except Exception as error:
            raise _map_error(error)
        finally:
            lib.archive_read_free(handle)
            try:
                os.close(fd)
            except OSError:
                pass
        return raw_entries

    @contextmanager
    def open_entry(self, entry):
        if entry.kind != "file":
            raise ArchiveError("Este item não é um arquivo regular.")
        if entry.encrypted:
            raise EncryptedArchive("Este arquivo está protegido por senha, o que ainda não é suportado.")
        lib = _library()
        handle, fd = _lib_open(lib, self.path, self.identity)
        stream = _LibarchiveMember(lib, handle, fd, entry)
        try:
            pointer = ctypes.c_void_p()
            seq = 0
            while True:
                result = lib.archive_read_next_header(handle, ctypes.byref(pointer))
                if result == 1:
                    raise ArchiveChanged("O arquivo compactado mudou durante a operação.")
                if result < 0:
                    raise _lib_error(lib, handle)
                if seq == entry.seq:
                    yield stream
                    break
                seq += 1
        except ArchiveError:
            raise
        except Exception as error:
            raise _map_error(error)
        finally:
            stream.close()


class Catalog:
    def __init__(self, path, fmt, entries, skipped, backend, verified_identity):
        self.path = Path(path)
        self.format = fmt
        self.label = FORMAT_LABELS.get(fmt, fmt.upper())
        self.entries = entries
        self.skipped = skipped
        self.backend = backend
        self.identity = verified_identity
        self.root = build_tree(entries)
        self.by_parts = {}
        self._index_nodes(self.root)
        self.mtime = datetime.fromtimestamp(
            verified_identity[3] / 1_000_000_000).strftime("%d/%m/%Y às %H:%M")

    def _index_nodes(self, node):
        if node is not self.root:
            self.by_parts[node.parts] = node
        for child in node.children.values():
            self._index_nodes(child)

    def node(self, parts):
        parts = tuple(parts)
        if not parts:
            return self.root
        return self.by_parts.get(parts)

    def listdir(self, parts=None):
        node = self.node(parts or ())
        if node is None:
            raise ArchiveGone("Esta pasta não está mais disponível dentro do arquivo compactado.")
        if not node.is_dir:
            raise UnsupportedArchive("Este item não é uma pasta.")
        return node.children.values()

    def all_nodes(self):
        return self.by_parts.values()


def _make_backend(path, fmt, verified_identity):
    if fmt == "zip":
        return ZipBackend(path, fmt, verified_identity)
    if fmt in ("tar", "tar.gz", "tar.xz", "tar.bz2"):
        return TarBackend(path, fmt, verified_identity)
    if fmt in ("7z", "rar"):
        return LibarchiveBackend(path, fmt, verified_identity)
    raise UnsupportedArchive("Formato de arquivo compactado não suportado.")


_CACHE_LOCK = threading.RLock()
_CATALOG_CACHE = OrderedDict()
_CACHE_LIMIT = 8


def _clear_stale_locked(path):
    key_path = str(path)
    for key in [key for key in _CATALOG_CACHE if key[0] == key_path]:
        del _CATALOG_CACHE[key]


def scan_archive(path, stop=None, use_cache=True):
    """Lê apenas metadados do arquivo compactado e devolve um `Catalog`."""
    path = Path(path)
    try:
        info = os.stat(path)
    except FileNotFoundError:
        raise ArchiveGone("O arquivo compactado não está mais disponível.")
    if not stat.S_ISREG(info.st_mode):
        raise ArchiveError("O arquivo compactado não é um arquivo regular.")
    fingerprint = identity(info)
    key = (str(path), fingerprint)
    if use_cache:
        with _CACHE_LOCK:
            cached = _CATALOG_CACHE.get(key)
            if cached is not None:
                _CATALOG_CACHE.move_to_end(key)
                return cached
    if stop is not None and stop.is_set():
        raise Cancelled
    fmt = detect_format(path, fingerprint)
    if fmt is None:
        if has_archive_extension(path):
            raise CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
        raise UnsupportedArchive("Formato de arquivo compactado não suportado.")
    if fmt == "zip":
        # O detector de conteúdo não deve transformar documentos ZIP em arquivos comuns.
        pass
    backend = _make_backend(path, fmt, fingerprint)
    raw_entries = backend.scan(stop)
    if stop is not None and stop.is_set():
        raise Cancelled
    entries = []
    skipped = 0
    for raw in raw_entries:
        if raw.kind == "dir" and raw.raw_name.replace("\\", "/").strip("/") in ("", "."):
            # Entrada que representa a própria raiz não precisa virar nó.
            continue
        parts = safe_parts(raw.raw_name)
        if parts is None:
            skipped += 1
            continue
        raw.parts = parts
        entries.append(raw)
    if len(entries) > MAX_ENTRIES:
        raise LimitExceeded("O arquivo compactado contém entradas demais para ser navegado com segurança.")
    catalog = Catalog(path, fmt, entries, skipped, backend, fingerprint)
    with _CACHE_LOCK:
        _clear_stale_locked(path)
        _CATALOG_CACHE[key] = catalog
        _CATALOG_CACHE.move_to_end(key)
        while len(_CATALOG_CACHE) > _CACHE_LIMIT:
            _CATALOG_CACHE.popitem(last=False)
    return catalog


def invalidate(path=None):
    """Descarta catálogos em cache; se `path` for informado, apenas os dele."""
    with _CACHE_LOCK:
        if path is None:
            _CATALOG_CACHE.clear()
        else:
            _clear_stale_locked(path)


def _storage_base():
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and os.path.isdir(runtime) and os.access(runtime, os.W_OK):
        base = Path(runtime) / "atlas-archives"
        try:
            base.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = os.lstat(base)
            if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid():
                os.chmod(base, 0o700)
                return base
        except OSError:
            pass
    return Path(tempfile.gettempdir())


class TempStore:
    """Arquivos temporários privados, com limpeza no encerramento e por idade."""

    MAX_AGE = 24 * 60 * 60

    def __init__(self):
        self.lock = threading.RLock()
        self.root = None
        self.nested = {}

    def directory(self):
        with self.lock:
            if self.root is not None and self.root.is_dir():
                return self.root
            base = _storage_base()
            try:
                self.root = Path(tempfile.mkdtemp(prefix="atlas-archive-", dir=str(base)))
                os.chmod(self.root, 0o700)
            except OSError:
                self.root = Path(tempfile.mkdtemp(prefix="atlas-archive-"))
                os.chmod(self.root, 0o700)
            return self.root

    def create(self, suffix=""):
        root = self.directory()
        fd, name = tempfile.mkstemp(prefix="item-", suffix=suffix, dir=str(root))
        os.fchmod(fd, 0o600)
        return os.fdopen(fd, "w+b"), Path(name)

    def path(self, key):
        with self.lock:
            item = self.nested.get(key)
            if item and item.is_file():
                return item
            return None

    def remember(self, key, path):
        with self.lock:
            self.nested[key] = Path(path)

    def cleanup(self):
        with self.lock:
            root = self.root
            self.root = None
            self.nested.clear()
        if root is not None:
            shutil.rmtree(root, ignore_errors=True)

    @classmethod
    def cleanup_stale(cls, base=None):
        directory = Path(base) if base else _storage_base()
        try:
            entries = list(directory.iterdir())
        except OSError:
            return
        now = time.time()
        for path in entries:
            if not path.name.startswith("atlas-archive-"):
                continue
            try:
                info = path.lstat()
                if (stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()
                        and now - info.st_mtime > cls.MAX_AGE):
                    shutil.rmtree(path, ignore_errors=True)
            except OSError:
                pass


TEMP = TempStore()


def _make_hint(entry):
    return entry.size


def _materialize(key, catalog, node, stop=None, progress=None):
    existing = TEMP.path(key)
    if existing is not None:
        return existing
    if node.kind != "file":
        raise UnsupportedArchive("Este item não é um arquivo compactado.")
    entry = node.entry
    if entry is not None and entry.encrypted:
        raise EncryptedArchive("Este arquivo está protegido por senha, o que ainda não é suportado.")
    if entry is not None and entry.size is not None and entry.size > MAX_NESTED_BYTES:
        raise LimitExceeded("O arquivo compactado aninhado excede o limite seguro para navegação.")
    if entry is not None and suspicious_ratio(entry.size, entry.compressed_size):
        raise LimitExceeded(
            "O conteúdo parece exceder os limites seguros de descompressão (possível bomba).")
    output, path = TEMP.create(suffix=".archive")
    written = 0
    try:
        with output:
            with catalog.backend.open_entry(entry) as stream:
                while True:
                    if stop is not None and stop.is_set():
                        raise Cancelled
                    chunk = stream.read(READ_BLOCK)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_NESTED_BYTES:
                        raise LimitExceeded("O arquivo compactado aninhado excede o limite seguro para navegação.")
                    output.write(chunk)
                    if progress is not None:
                        progress(written, entry.size if entry else None)
            output.flush()
            os.fsync(output.fileno())
        if entry is not None and entry.size is not None and written != entry.size:
            raise CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        raise
    TEMP.remember(key, path)
    return path


def resolve_catalog(source, layers=(), stop=None, use_cache=True):
    """Resolve o catálogo da camada mais interna indicada por `layers`."""
    source = Path(source)
    catalog = scan_archive(source, stop, use_cache)
    outer_identity = catalog.identity
    layers = tuple(layers)
    for index, layer in enumerate(layers):
        if stop is not None and stop.is_set():
            raise Cancelled
        node = catalog.node(layer)
        if node is None or node.kind != "file":
            raise ArchiveGone("O arquivo compactado aninhado não está mais disponível.")
        key = (str(source), outer_identity, layers[:index + 1])
        materialized = _materialize(key, catalog, node, stop)
        catalog = scan_archive(materialized, stop, use_cache)
    return catalog


def node_for_location(location, stop=None):
    if not isinstance(location, vfs.VirtualPath):
        raise ValueError("O local não é virtual.")
    catalog = resolve_catalog(location.source, location.layers, stop)
    node = catalog.node(location.parts)
    if node is None:
        raise ArchiveGone("Este item não está mais disponível dentro do arquivo compactado.")
    return catalog, node


def listdir(location):
    catalog, node = node_for_location(location)
    if not node.is_dir:
        raise UnsupportedArchive("Este item não é uma pasta.")
    return catalog, list(node.children.values())


def _format_time(value):
    if value is None:
        return "Desconhecido"
    try:
        return datetime.fromtimestamp(value).strftime("%d/%m/%Y às %H:%M")
    except (ValueError, OverflowError, OSError):
        return "Desconhecido"


def ratio_text(size, compressed):
    if size is None or compressed is None or size <= 0:
        return "Indisponível"
    saved = (1 - compressed / size) * 100
    if saved >= 0:
        return f"{saved:.1f}%".replace(".", ",")
    return f"{abs(saved):.1f}% (expansão)".replace(".", ",")


def describe(location):
    """Resumo para o diálogo de propriedades, sem extrair conteúdo."""
    catalog, node = node_for_location(location)
    files = dirs = 0
    total = 0
    compressed = 0
    size_known = True
    compressed_known = True
    entries = []
    if node.is_dir:
        for prefix, child in node.walk():
            if child is node:
                continue
            if child.is_dir:
                dirs += 1
                continue
            files += 1
            entries.append(child)
    else:
        entries.append(node)
    for child in entries:
        entry = child.entry
        if entry is None:
            continue
        if entry.size is None:
            size_known = False
        else:
            total += entry.size
        if entry.compressed_size is None:
            compressed_known = False
        else:
            compressed += entry.compressed_size
    if not node.is_dir:
        kind = ("Link simbólico" if node.kind == "link" else
                "Arquivo especial" if node.kind == "special" else
                Path(node.name).suffix[1:].upper() or "Arquivo")
    else:
        kind = "Pasta"
    entry = node.entry
    name = node.name
    if not name:
        if location.layers:
            name = location.layers[-1][-1]
        else:
            name = location.source.name
    mtime = entry.mtime if entry and entry.mtime is not None else None
    if mtime is None and node is catalog.root:
        mtime = catalog.identity[3] / 1_000_000_000
    return {
        "name": name,
        "kind": kind,
        "node_kind": node.kind,
        "is_dir": node.is_dir,
        "files": files,
        "dirs": dirs,
        "size": total if size_known else None,
        "compressed": compressed if compressed_known else None,
        "ratio": ratio_text(total if size_known else None,
                            compressed if compressed_known else None),
        "mtime": _format_time(mtime),
        "mtime_value": mtime,
        "identity": catalog.identity,
        "format": catalog.label,
        "archive": str(location.source),
        "location": vfs.location_text(location),
        "folder": vfs.location_text(vfs.parent_location(location)),
        "mode": entry.mode if entry else None,
        "encrypted": bool(entry and entry.encrypted),
        "link": entry.link if entry else None,
        "skipped": catalog.skipped,
    }


def _head_likely_archive(head, name):
    if _is_document_container(name):
        return None
    if head.startswith(ZIP_MAGIC):
        return "zip"
    if head.startswith(SEVEN_MAGIC):
        return "7z"
    if any(head.startswith(magic) for magic in RAR_MAGIC):
        return "rar"
    if head.startswith(GZIP_MAGIC):
        return "tar.gz"
    if head.startswith(BZIP_MAGIC):
        return "tar.bz2"
    if head.startswith(XZ_MAGIC):
        return "tar.xz"
    if b"ustar" in head[257:263] or _tar_header_valid(head):
        return "tar"
    if has_archive_extension(name):
        return "?"
    return None


def _layer_key(location, node):
    outer = scan_archive(location.source)
    layer = node.parts
    return (str(location.source), outer.identity,
            tuple(location.layers) + (layer,))


def entry_format(location, stop=None, progress=None):
    """Retorna o formato se o arquivo virtual for um compactado navegável."""
    if not isinstance(location, vfs.VirtualPath):
        return None
    catalog, node = node_for_location(location)
    if node.kind != "file":
        return None
    entry = node.entry
    if entry is not None and entry.encrypted:
        raise EncryptedArchive("Este arquivo está protegido por senha, o que ainda não é suportado.")
    with catalog.backend.open_entry(entry) as stream:
        head = stream.read(512)
    hint = _head_likely_archive(head, node.name)
    if not hint:
        return None
    if hint == "?":
        # O nome sugere compactado, mas o conteúdo não tem assinatura válida.
        raise CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
    if hint in ("zip", "7z", "rar", "tar"):
        return hint
    # TAR comprimido precisa ser materializado e confirmado pela biblioteca.
    key = _layer_key(location, node)
    materialized = _materialize(key, catalog, node, stop, progress)
    fmt = detect_format(materialized)
    if fmt is None:
        raise CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
    return fmt


def nested_location(location, stop=None, progress=None):
    """Cria o local virtual da raiz de um compactado interno."""
    catalog, node = node_for_location(location)
    if node.kind != "file":
        return None
    node_layer = node.parts
    fmt = entry_format(location, stop, progress)
    if fmt is None:
        raise UnsupportedArchive("Este arquivo não é um arquivo compactado suportado.")
    return vfs.VirtualPath(location.source, tuple(location.layers) + (node_layer,), ())


def open_entry_stream(location):
    """Abre um fluxo binário para um arquivo virtual regular."""
    catalog, node = node_for_location(location)
    if node.kind != "file":
        raise UnsupportedArchive("Este item não é um arquivo regular.")
    return catalog.backend.open_entry(node.entry)


def materialize_nested(location, stop=None, progress=None):
    catalog, node = node_for_location(location)
    key = _layer_key(location, node)
    return _materialize(key, catalog, node, stop, progress)


def extract_to_temp(location, limit=None, stop=None, suffix="", progress=None):
    """Extrai um arquivo virtual para um temporário privado e seguro.

    Retorna (caminho, tamanho). O arquivo criado tem permissão 0600 e não
    conserva bits de execução. O chamador não deve divulgar o caminho além
    do uso local pretendido.
    """
    if limit is None:
        limit = MAX_ENTRY_BYTES
    catalog, node = node_for_location(location)
    if node.kind != "file":
        raise UnsupportedArchive("Este item não é um arquivo regular.")
    entry = node.entry
    if entry is not None and entry.encrypted:
        raise EncryptedArchive("Este arquivo está protegido por senha, o que ainda não é suportado.")
    if entry is not None and entry.size is not None and entry.size > limit:
        raise LimitExceeded("O arquivo excede o limite seguro para esta operação.")
    if entry is not None and suspicious_ratio(entry.size, entry.compressed_size):
        raise LimitExceeded(
            "O conteúdo parece exceder os limites seguros de descompressão (possível bomba).")
    target_dir = TEMP.directory()
    if entry is not None and entry.size is not None and entry.size > free_space(target_dir):
        raise ArchiveError("Não há espaço suficiente para preparar o arquivo temporário.")
    output, path = TEMP.create(suffix=suffix)
    written = 0
    try:
        with output:
            with catalog.backend.open_entry(entry) as stream:
                while True:
                    if stop is not None and stop.is_set():
                        raise Cancelled
                    chunk = stream.read(READ_BLOCK)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > limit:
                        raise LimitExceeded("O arquivo excede o limite seguro para esta operação.")
                    output.write(chunk)
                    if progress is not None:
                        progress(written, entry.size if entry else None)
            output.flush()
            os.fsync(output.fileno())
        if entry is not None and entry.size is not None and written != entry.size:
            raise CorruptArchive("O arquivo compactado está corrompido ou incompleto.")
        return path, written
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        raise


def free_space(path):
    return shutil.disk_usage(path).free


class ArchiveProvider:
    scheme = vfs.SCHEME_ARCHIVE

    def recognizes(self, path):
        return looks_like_archive(path)

    def listdir(self, location, stop=None):
        catalog = resolve_catalog(location.source, location.layers, stop)
        node = catalog.node(location.parts)
        if node is None:
            raise ArchiveGone("Esta pasta não está mais disponível dentro do arquivo compactado.")
        if not node.is_dir:
            raise UnsupportedArchive("Este item não é uma pasta.")
        return catalog, list(node.children.values())

    def listdir_force(self, location, stop=None):
        catalog = resolve_catalog(location.source, location.layers, stop, use_cache=False)
        node = catalog.node(location.parts)
        if node is None:
            raise ArchiveGone("Esta pasta não está mais disponível dentro do arquivo compactado.")
        if not node.is_dir:
            raise UnsupportedArchive("Este item não é uma pasta.")
        return catalog, list(node.children.values())

    def index(self, location, stop=None):
        catalog = resolve_catalog(location.source, location.layers, stop)
        records = []
        for child in catalog.root.children.values():
            for prefix, node in child.walk():
                if stop is not None and stop.is_set():
                    raise Cancelled
                records.append((prefix, node.kind, node.size))
        return catalog, records

    def inspect(self, location):
        return describe(location)

    def entry_format(self, location, stop=None, progress=None):
        return entry_format(location, stop, progress)

    def nested_location(self, location, stop=None, progress=None):
        return nested_location(location, stop, progress)

    def extract_to_temp(self, location, limit=None, stop=None, suffix="", progress=None):
        return extract_to_temp(location, limit=limit, stop=stop, suffix=suffix,
                               progress=progress)

    def open_stream(self, location):
        return open_entry_stream(location)

    def cleanup(self):
        TEMP.cleanup()


PROVIDER = ArchiveProvider()


def register():
    TEMP.cleanup_stale()
    vfs.register_provider(vfs.SCHEME_ARCHIVE, PROVIDER)


register()
