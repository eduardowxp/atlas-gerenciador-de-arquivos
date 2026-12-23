"""Lixeira do Atlas, com ações confirmadas sobre uma lista de itens."""
import json
from pathlib import Path

from PySide6.QtCore import Qt, QProcess, QSize
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem, QHeaderView, QAbstractItemView, QHBoxLayout
from silica4 import Menu, Button, Confirm, Field
from artwork import trash_icon

HELPER = str(Path(__file__).with_name("trash_list.py"))


class Trash(Confirm):
    def __init__(self, owner):
        super().__init__(owner, "Lixeira", "Carregando…", "Restaurar")
        self.resize(min(880, owner.width()-32), min(570, owner.height()-24))
        self.status = self.layout().itemAt(1).widget()
        self.status.setTextFormat(Qt.PlainText)
        top = QHBoxLayout()
        self.search = Field("Buscar na lixeira",search=True)
        top.addWidget(self.search,1)
        self.refresh = Button("Atualizar")
        self.refresh.clicked.connect(self.reload)
        top.addWidget(self.refresh)
        self.empty = Button("Esvaziar lixeira…")
        self.empty.clicked.connect(lambda:self.erase(True))
        top.addWidget(self.empty)
        self.layout().insertLayout(2,top)
        self.listing = QTreeWidget()
        self.listing.setRootIsDecorated(False)
        self.listing.setIconSize(QSize(34,32))
        self.listing.setUniformRowHeights(True)
        self.listing.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.listing.setHeaderLabels(["Nome","Pasta original","Excluído em"])
        self.listing.setColumnWidth(0,265)
        self.listing.header().setStretchLastSection(False)
        self.listing.header().setSectionResizeMode(1,QHeaderView.Stretch)
        self.listing.setColumnWidth(2,165)
        self.layout().insertWidget(3,self.listing,1)
        buttons = self.layout().itemAt(4).layout()
        self.close_button = buttons.itemAt(1).widget()
        self.close_button.setText("Fechar")
        self.remove = Button("Apagar seleção…")
        self.remove.clicked.connect(lambda:self.erase(False))
        buttons.insertWidget(0,self.remove)
        self.remove.setStyleSheet("color:"+("#9b363d" if owner.light else "#ffa7a7"))
        for button in self.findChildren(Button):
            button.setDefault(False)
            button.setAutoDefault(False)
        self.process = QProcess(self)
        self.process.finished.connect(self.finished_job)
        self.process.errorOccurred.connect(self.failed)
        self.listing.setContextMenuPolicy(Qt.CustomContextMenu)
        self.listing.customContextMenuRequested.connect(self.item_menu)
        self.listing.itemSelectionChanged.connect(self.selection)
        self.search.textChanged.connect(self.filter)
        shortcut = QShortcut(QKeySequence.Delete,self.listing,activated=lambda:self.erase(False))
        shortcut.setContext(Qt.WidgetShortcut)
        self.job = None
        self.reload()

    def item_menu(self,pos):
        item = self.listing.itemAt(pos)
        if self.job or item is None:
            return
        if not item.isSelected():
            self.listing.clearSelection()
            item.setSelected(True)
        menu = Menu(self)
        menu.addAction("Restaurar",self.accept)
        menu.addAction("Apagar definitivamente…",lambda:self.erase(False))
        menu.exec(self.listing.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def filter(self):
        query = self.search.text().casefold()
        for n in range(self.listing.topLevelItemCount()):
            item = self.listing.topLevelItem(n)
            hidden = query not in (item.text(0)+" "+item.text(1)).casefold()
            if hidden:
                item.setSelected(False)
            item.setHidden(hidden)
        self.selection()

    def selection(self):
        count = len(self.listing.selectedItems())
        self.confirm.setEnabled(not self.job and count > 0)
        self.remove.setEnabled(not self.job and count > 0)
        self.empty.setEnabled(not self.job and self.listing.topLevelItemCount()>0)
        self.confirm.setText(f"Restaurar ({count})" if count else "Restaurar")

    def run(self,job,program,args):
        self.job = job
        self.refresh.setEnabled(False)
        self.listing.setEnabled(False)
        self.close_button.setEnabled(job=="list")
        self.selection()
        self.process.start(program,args)

    def reload(self):
        if not self.job:
            self.status.setText("Carregando…")
            self.run("list","/usr/bin/python3",["-I",HELPER])

    def erase(self,all_items):
        if self.job:
            return
        chosen = ([self.listing.topLevelItem(i) for i in range(self.listing.topLevelItemCount())]
                  if all_items else self.listing.selectedItems())
        rows = [item.data(0,Qt.UserRole) for item in chosen]
        if not rows:
            return
        title = "Esvaziar a lixeira?" if all_items else "Apagar definitivamente?"
        if all_items:
            body = f"Deseja excluir permanentemente todos os itens da lixeira? Isso inclui os que estão fora da busca. Total de itens: {len(rows)}."
        else:
            body = ("Este arquivo será excluído permanentemente." if len(rows)==1 and rows[0].get("kind")!="folder" else "Os itens selecionados serão excluídos permanentemente.")
        names = "\n".join("• "+row["name"] for row in rows[:4])
        if len(rows)>4:
            names += f"\n… e mais {len(rows)-4}."
        dialog = Confirm(self,title,body,"Esvaziar" if all_items else "Apagar")
        detail = dialog.layout().itemAt(1).widget()
        detail.setTextFormat(Qt.PlainText)
        detail.setText(body+"\n\n"+names)
        dialog.confirm.setStyleSheet("background:#a03943;color:white")
        dialog.layout().itemAt(2).layout().itemAt(1).widget().setFocus()
        approved = dialog.exec()
        dialog.deleteLater()
        if approved:
            self.status.setText("Apagando…")
            self.run("erase","/usr/bin/python3",["-I",HELPER,"erase"])
            self.process.write(json.dumps(rows).encode())
            self.process.closeWriteChannel()

    def accept(self):
        if self.job:
            return
        rows = [item.data(0,Qt.UserRole) for item in self.listing.selectedItems()]
        if rows:
            self.status.setText("Restaurando nas pastas originais…")
            self.run("restore","/usr/bin/python3",["-I",HELPER,"restore"])
            self.process.write(json.dumps(rows).encode())
            self.process.closeWriteChannel()

    def reject(self):
        if self.job in ("restore","erase"):
            return
        if self.job == "list":
            self.process.kill()
            self.process.waitForFinished(1000)
        super().reject()

    def failed(self,error):
        if error==QProcess.FailedToStart:
            self.finished_job(1)

    def finished_job(self,code,*args):
        job,self.job = self.job,None
        self.refresh.setEnabled(True)
        self.close_button.setEnabled(True)
        self.listing.setEnabled(True)
        error = bytes(self.process.readAllStandardError()).decode(errors="replace").strip()
        output = bytes(self.process.readAllStandardOutput())
        if job in ("restore","erase"):
            success = "Restauração concluída." if job=="restore" else "Exclusão concluída."
            self.result_message = (error or "Operação incompleta.") if code or (args and args[0]!=QProcess.NormalExit) else success
            self.reload()
            return
        self.listing.clear()
        try:
            rows = json.loads(output) if not code else None
        except ValueError:
            rows = None
        if rows is None:
            self.status.setText(error or "Não foi possível consultar a lixeira. Verifique o GVfs.")
            self.selection()
            return
        for row in sorted(rows,key=lambda r:r["date"],reverse=True):
            path = row["path"]
            date = row["date"].replace("T"," ")[:16]
            item = QTreeWidgetItem([row["name"],str(Path(path).parent) if path else "—",date])
            item.setToolTip(1,path)
            item.setToolTip(0,row["name"])
            item.setData(0,Qt.UserRole,row)
            item.setIcon(0,trash_icon(row["kind"],self.parent().light,row["name"]))
            self.listing.addTopLevelItem(item)
        summary = "1 item" if len(rows)==1 else (f"{len(rows)} itens" if rows else "A lixeira está vazia.")
        self.status.setText((getattr(self,"result_message","")[:250]+"  "+summary).strip())
        self.result_message = ""
        self.filter()
