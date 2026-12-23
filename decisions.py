from PySide6.QtCore import Qt
from silica4 import Button, Confirm

OPTIONS = {
    "file": ("Já existe um arquivo com este nome neste local.", "Substituir", "replace"),
    "folder": ("Já existe uma pasta com este nome neste local.", "Mesclar", "merge"),
    "mixed": ("Já existe um item de outro tipo com este nome.", "Manter ambos", "both"),
    "same_copy": ("O item já está neste local.", "Criar cópia", "both"),
    "same_move": ("O item já está neste local.", "Fechar", "skip"),
}


def conflict(parent, kind, source, target):
    body, title, primary = OPTIONS[kind]
    if kind.startswith("same_"):
        body = ("A pasta" if source.is_dir() else "O arquivo") + " já está neste local."
    dialog = Confirm(parent, "Conflito de nomes", "", title)
    detail = dialog.layout().itemAt(1).widget()
    detail.setTextFormat(Qt.PlainText)
    detail.setText(f"{body}\n\nOrigem · {source}\nDestino · {target}")
    row = dialog.layout().itemAt(2).layout()
    cancel = row.itemAt(1).widget()
    cancel.setFocus()
    if kind == "same_move":
        cancel.hide()
    if kind in ("folder","file"):
        both = Button("Manter ambas" if kind=="folder" else "Manter ambos")
        both.clicked.connect(lambda:dialog.done(2))
        row.insertWidget(2,both)
    if not kind.startswith("same_"):
        skip = Button("Ignorar")
        skip.clicked.connect(lambda:dialog.done(3))
        row.insertWidget(2,skip)
    repeat = Button("Aplicar a todos os conflitos deste tipo")
    repeat.setCheckable(True)
    repeat.setAutoDefault(False)
    repeat.toggled.connect(lambda checked: repeat.setText(
        "✓ Aplicar a todos os conflitos deste tipo" if checked else "Aplicar a todos os conflitos deste tipo"))
    dialog.layout().insertWidget(2,repeat)
    if kind == "same_move":
        repeat.hide()
        dialog.confirm.setFocus()
    dialog.adjustSize()
    result = dialog.exec()
    answer = {1:primary,2:"both",3:"skip"}.get(result,"cancel"),repeat.isChecked()
    dialog.deleteLater()
    return answer
