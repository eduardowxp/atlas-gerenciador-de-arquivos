"""Pedido de senha na thread gráfica para leitores em segundo plano."""
import threading

from PySide6.QtCore import QObject, Signal, Slot, Qt
from PySide6.QtWidgets import QLabel, QLineEdit
from silica4 import Button, Confirm, Field


def ask_password(owner, name, retry):
    message = ("Senha incorreta ou arquivo danificado. Tente novamente." if retry
               else "Digite a senha para acessar o conteúdo protegido.")
    dialog = Confirm(owner, "Desbloquear arquivo", message, "Desbloquear")
    caption = QLabel()
    caption.setTextFormat(Qt.PlainText)
    caption.setText(caption.fontMetrics().elidedText(name, Qt.ElideMiddle, 320))
    field = Field("Senha", "Senha do arquivo")
    field.setMaxLength(512)
    field.setEchoMode(QLineEdit.Password)
    show = Button("Mostrar senha")
    show.setCheckable(True)

    def toggle(visible):
        field.setEchoMode(QLineEdit.Normal if visible else QLineEdit.Password)
        show.setText("Ocultar senha" if visible else "Mostrar senha")

    show.toggled.connect(toggle)
    for i, widget in enumerate((caption, field, show), 2):
        dialog.layout().insertWidget(i, widget)
    dialog.confirm.setDefault(True)
    dialog.confirm.setEnabled(False)
    field.textChanged.connect(lambda text: dialog.confirm.setEnabled(
        bool(text) and not any(c in text for c in "\r\n\0")))
    field.setFocus()
    try:
        if dialog.exec():
            return field.text().encode("utf-8")
    finally:
        field.clear()
        dialog.deleteLater()


class PasswordSession(QObject):
    requested = Signal(object)

    def __init__(self, owner):
        super().__init__(owner)
        self.saved = {}
        self.prompting = False
        self.requested.connect(self.prompt, Qt.QueuedConnection)

    def request(self, name, retry, stop):
        ready = threading.Event()
        result = []
        self.requested.emit((name, retry, stop, ready, result))
        while not ready.wait(.1):
            if stop.is_set():
                return None
        return result.pop() if result else None

    @Slot(object)
    def prompt(self, request):
        name, retry, stop, ready, result = request
        if stop.is_set() or self.prompting:
            ready.set()
            return
        self.prompting = True
        try:
            result.append(ask_password(self.parent(), name, retry))
        finally:
            self.prompting = False
            ready.set()
