"""Seleção incremental de arquivos pelo nome, sem esconder nem recarregar itens."""
import re
import unicodedata

_ASCII_SEPARATORS = re.compile(r"[^a-z0-9]+")


def normalize(text):
    """Caixa e acentos ignorados; separadores e pontuação não participam."""
    if text.isascii():
        return _ASCII_SEPARATORS.sub("", text.lower())
    text = unicodedata.normalize("NFKD", text).casefold()
    return "".join(char for char in text if char.isalnum())


def build_index(names, stop):
    """Prepare os nomes na ordem final da listagem, fora da thread gráfica."""
    result = []
    for name in names:
        if stop.is_set():
            return ()
        result.append(normalize(name))
    return tuple(result)


class IncrementalSearch:
    """Mantém uma pilha de estados para filtrar apenas os candidatos anteriores.

    ``index`` contém os nomes já normalizados, na mesma ordem das linhas do
    modelo. Cada estado guarda o texto exibido, a consulta normalizada e as
    linhas correspondentes, permitindo que Backspace recupere o conjunto
    anterior sem varrer novamente a pasta.
    """

    def __init__(self, index=()):
        self.index = tuple(index)
        self.states = []

    def set_index(self, index):
        self.index = tuple(index)
        self.reset()

    def reset(self):
        self.states.clear()

    @property
    def active(self):
        return bool(self.states)

    @property
    def query(self):
        return self.states[-1][0] if self.states else ""

    @property
    def normalized(self):
        return self.states[-1][1] if self.states else ""

    @property
    def rows(self):
        return self.states[-1][2] if self.states else ()

    def feed(self, text):
        if not text:
            return False
        raw = self.query + text
        query = normalize(raw)
        if not self.states:
            if not query:
                return False
            matches = tuple(row for row, name in enumerate(self.index) if query in name)
        else:
            _, previous, previous_rows = self.states[-1]
            if query == previous:
                matches = previous_rows
            elif query.startswith(previous):
                matches = tuple(row for row in previous_rows if query in self.index[row])
            else:
                matches = tuple(row for row, name in enumerate(self.index) if query in name)
        self.states.append((raw, query, matches))
        return True

    def backspace(self):
        if not self.states:
            return False
        self.states.pop()
        return self.active
