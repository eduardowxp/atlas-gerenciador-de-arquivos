"""Locais reais e virtuais do Atlas, independentes da interface.

Caminhos reais continuam sendo `pathlib.Path`. Caminhos virtuais são
`VirtualPath`, que identificam o provedor, o recurso de origem, eventuais
camadas de arquivos compactados aninhados e os componentes internos.
Provedores adicionais (SFTP, ISO, remoto) podem ser registrados por esquema
sem alterar a navegação.
"""
from dataclasses import dataclass
import json
from pathlib import Path
import os


SCHEME_ARCHIVE = "archive"
VIRTUAL_MIME = "application/x-atlas-virtual-paths"


@dataclass(frozen=True)
class VirtualPath:
    source: Path
    layers: tuple = ()
    parts: tuple = ()
    scheme: str = SCHEME_ARCHIVE

    def __post_init__(self):
        object.__setattr__(self, "source", Path(self.source))
        object.__setattr__(self, "layers",
            tuple(tuple(str(part) for part in layer) for layer in self.layers))
        object.__setattr__(self, "parts", tuple(str(part) for part in self.parts))
        if not self.scheme:
            raise ValueError("Esquema virtual inválido.")

    @property
    def name(self):
        if self.parts:
            return self.parts[-1]
        if self.layers:
            return self.layers[-1][-1]
        return self.source.name

    @property
    def parent(self):
        if self.parts:
            return VirtualPath(self.source, self.layers, self.parts[:-1], self.scheme)
        if self.layers:
            return VirtualPath(self.source, self.layers[:-1], self.layers[-1][:-1], self.scheme)
        return self.source.parent

    def child(self, name):
        if not name or "/" in name or "\0" in name or name in (".", ".."):
            raise ValueError("Nome de item virtual inválido.")
        return VirtualPath(self.source, self.layers, self.parts + (name,), self.scheme)

    def __str__(self):
        return location_text(self)


def is_virtual(location):
    return isinstance(location, VirtualPath)


def _escape_chunk(text):
    """Escapa apenas sequências que colidiriam com o delimitador ``!/``."""
    out = []
    length = len(text)
    for index, char in enumerate(text):
        if char == "\\":
            out.append("\\\\")
        elif char == "!" and index + 1 < length and text[index + 1] == "/":
            out.append("\\!")
        else:
            out.append(char)
    return "".join(out)


def _split_chunks(text):
    """Divide o texto nos delimitadores ``!/`` sem confundir nomes literais."""
    chunks = []
    current = []
    delimiter = False
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\" and index + 1 < length and text[index + 1] in ("\\", "!"):
            current.append(text[index + 1])
            index += 2
            continue
        if char == "!" and index + 1 < length and text[index + 1] == "/":
            chunks.append("".join(current))
            current = []
            delimiter = True
            index += 2
            continue
        current.append(char)
        index += 1
    chunks.append("".join(current))
    return chunks, delimiter


def location_text(location):
    """Texto editável que representa o caminho, real ou virtual."""
    if not isinstance(location, VirtualPath):
        return str(location)
    text = _escape_chunk(str(location.source))
    for layer in location.layers:
        text += "!/" + _escape_chunk("/".join(layer))
    text += "!/" + _escape_chunk("/".join(location.parts))
    return text


def location_name(location):
    return location.name if is_virtual(location) else location.name


def parent_location(location):
    if is_virtual(location):
        return location.parent
    return location.parent


def real_directory(location):
    """Diretório real que contém o arquivo compactado mais externo."""
    if is_virtual(location):
        return location.source.parent
    return location


def parse_location(text):
    """Converte texto da barra de endereços em `Path` ou `VirtualPath`."""
    text = os.path.expanduser(str(text))
    try:
        if os.path.exists(text):
            return Path(os.path.abspath(text))
    except (OSError, ValueError):
        pass
    pieces, virtual = _split_chunks(text)
    if not virtual:
        return Path(os.path.abspath(text))
    if not pieces[0]:
        raise ValueError("Caminho virtual inválido.")
    source = Path(os.path.abspath(pieces[0]))
    def components(chunk):
        parts = tuple(part for part in chunk.split("/") if part)
        if any(part in (".", "..", "\0") for part in parts):
            raise ValueError("Caminho virtual inválido.")
        return parts
    layers = tuple(components(chunk) for chunk in pieces[1:-1])
    if any(not layer for layer in layers):
        raise ValueError("Caminho virtual inválido.")
    return VirtualPath(source, layers, components(pieces[-1]))


def encode_locations(locations):
    """Serializa locais virtuais para a área de transferência do Atlas."""
    return json.dumps([location_text(location) for location in locations]).encode("utf-8")


def decode_locations(data):
    """Valida locais virtuais recebidos da área de transferência."""
    try:
        raw = bytes(data).decode("utf-8")
        values = json.loads(raw)
    except (TypeError, ValueError, UnicodeError):
        return None
    if not isinstance(values, list) or len(values) > 200_000:
        return None
    result = []
    for text in values:
        if not isinstance(text, str):
            return None
        try:
            location = parse_location(text)
        except ValueError:
            return None
        if not isinstance(location, VirtualPath):
            return None
        result.append(location)
    return result


def location_for_index(model, index):
    """Obtém o local correspondente a um índice de qualquer modelo do Atlas."""
    method = getattr(model, "location", None)
    if method is not None:
        return method(index)
    return Path(model.filePath(index))


_PROVIDERS = {}


def register_provider(scheme, provider):
    _PROVIDERS[scheme] = provider


def provider_for(location, scheme=None):
    """Resolve o provedor de um local virtual, carregando-o sob demanda."""
    if scheme is None:
        if not is_virtual(location):
            raise ValueError("O local não é virtual.")
        scheme = location.scheme
    provider = _PROVIDERS.get(scheme)
    if provider is None:
        if scheme == SCHEME_ARCHIVE:
            import archives
            archives.register()
            provider = _PROVIDERS.get(scheme)
        if provider is None:
            raise ValueError("Provedor de arquivos virtuais não está disponível.")
    return provider


def open_location(path):
    """Entrada de arquivo real reconhecida por um provedor virtual registrado."""
    if is_virtual(path):
        return path
    path = Path(path)
    if SCHEME_ARCHIVE not in _PROVIDERS:
        try:
            provider_for(None, scheme=SCHEME_ARCHIVE)
        except ValueError:
            pass
    for scheme, provider in list(_PROVIDERS.items()):
        recognizes = getattr(provider, "recognizes", None)
        if recognizes is not None and recognizes(path):
            return VirtualPath(path, scheme=scheme)
    return None


def cleanup():
    """Libera recursos temporários de todos os provedores registrados."""
    for provider in list(_PROVIDERS.values()):
        release = getattr(provider, "cleanup", None)
        if release is not None:
            release()
