"""Testes de integração da interface com arquivos compactados."""
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import time
import threading
import unittest
from unittest.mock import patch
import zipfile

from PySide6.QtCore import QMimeData, QPoint, QPointF, QSettings, Qt, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel

import archive_extract
import archives
import vfs
from atlas import Atlas, application
from archive_search import ArchiveSearch
from details import DetailsDialog
from vfs import VIRTUAL_MIME, VirtualPath, decode_locations, location_text
from widgets import Destination


class ArchiveUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["XDG_CONFIG_HOME"] = cls.tmp.name
        os.environ["XDG_DATA_HOME"] = cls.tmp.name
        cls.app = application()
        cls.app.setQuitOnLastWindowClosed(False)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.src = self.root / "dados"
        self.src.mkdir()
        self.dest = self.root / "destino"
        self.dest.mkdir()
        QSettings("Silica", "Atlas").clear()
        archives.invalidate()
        archives.TEMP.cleanup()
        self.addCleanup(archives.TEMP.cleanup)
        self.addCleanup(self.app.clipboard().clear)

    def wait(self, check, timeout=6):
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            QTest.qWait(30)
            time.sleep(0.002)
            if check():
                return True
        self.fail("Tempo limite excedido")

    def window(self, path=None):
        w = Atlas(path or self.root, False)
        w.show()
        self.addCleanup(w.close)
        self.wait(lambda: w.pane().model is not None)
        return w

    def make_zip(self, name="pacote.zip", entries=None, location=None):
        path = (location or self.src) / name
        items = entries.items() if isinstance(entries, dict) else (entries or [])
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for item, data in items:
                if item.endswith("/"):
                    archive.writestr(item, b"")
                else:
                    archive.writestr(item, data)
        return path

    def open_archive(self, w, path):
        pane = w.pane()
        pane.go(path.parent)
        def index_for():
            index = pane.model.index(str(path))
            if not index.isValid() and hasattr(pane.model, "by_path"):
                index = pane.model.by_path(str(path))
            return index
        self.wait(lambda: index_for().isValid())
        index = index_for()
        self.assertTrue(index.isValid())
        pane.open_index(index)
        location = VirtualPath(path)
        self.wait(lambda: pane.model is pane.virtual and pane.path == location
                  and not pane.virtual.running)
        return pane, location

    def select(self, pane, location):
        index = pane.virtual.by_path(location)
        self.assertTrue(index.isValid())
        view = pane.stack.currentWidget()
        view.setCurrentIndex(index)
        return view, index

    def test_navigation_history_tabs_split_and_address_bar(self):
        path = self.make_zip(entries=[
            ("pasta/", b""),
            ("pasta/arquivo.txt", b"conteudo"),
            ("vazia/", b""),
            ("raiz.txt", b"raiz"),
        ])
        w = self.window()
        pane, location = self.open_archive(w, path)
        self.assertEqual(pane.path, location)
        names = [pane.virtual.index(i, 0).data() for i in range(pane.virtual.rowCount())]
        self.assertEqual(names, ["pasta", "vazia", "raiz.txt"])
        self.assertIn("somente leitura", pane.status.text())
        self.assertIn("Arquivo compactado", pane.place_name.toolTip())
        self.assertEqual(pane.address.text(), location_text(location))
        self.assertEqual(w.tabs.tabToolTip(0).count("somente leitura"), 1)

        folder = VirtualPath(path, (), ("pasta",))
        view, index = self.select(pane, folder)
        pane.open_index(index)
        self.wait(lambda: pane.path == folder and not pane.virtual.running
                  and pane.virtual.rowCount() == 1)
        self.assertEqual(pane.virtual.index(0, 0).data(), "arquivo.txt")
        # Voltar/avançar entre locais virtuais e reais.
        pane.step(-1)
        self.wait(lambda: pane.path == location and not pane.virtual.running)
        pane.step(1)
        self.wait(lambda: pane.path == folder and not pane.virtual.running)
        pane.step(-1)
        self.wait(lambda: pane.path == location and not pane.virtual.running)
        pane.go(pane.path.parent)  # subir da raiz volta ao diretório real
        self.wait(lambda: pane.path == self.src and pane.model is pane.default_model)

        # Barra de endereços virtual.
        pane.edit_path()
        pane.address.setText(location_text(folder))
        pane.enter_path()
        self.wait(lambda: pane.path == folder and not pane.virtual.running)
        self.assertEqual(pane.address.text(), location_text(folder))

        # Pesquisa seleciona um arquivo dentro da pasta atual.
        file_location = VirtualPath(path, (), ("pasta", "arquivo.txt"))
        pane.show_location(file_location)
        self.wait(lambda: pane.selection() == [file_location])
        self.assertEqual(pane.path, folder)

        # Abas e divisão preservam o local virtual.
        w.new_tab(folder)
        self.wait(lambda: w.tabs.count() == 2 and w.pane() is not pane
                  and w.pane().path == folder and not w.pane().virtual.running)
        second = w.pane()
        self.assertEqual(second.virtual.rowCount(), 1)
        w.close_tab(1)
        self.wait(lambda: w.tabs.count() == 1)
        self.assertEqual(w.pane(), pane)
        w.split()
        self.wait(lambda: w.other() is not None and w.other().path == folder
                  and not w.other().virtual.running)
        self.assertEqual(w.other().virtual.rowCount(), 1)
        w.split_with(VirtualPath(path))
        self.wait(lambda: w.pane().path == location and not w.pane().virtual.running)
        w.split()  # reunir painéis
        self.assertIsNone(w.other())
        # Fechar a janela limpa temporários privados.
        temp_root = archives.TEMP.root
        w.close()
        self.assertTrue(temp_root is None or not temp_root.exists())

    def test_read_only_actions_and_context_menu(self):
        import atlas
        path = self.make_zip(entries=[("pasta/nota.txt", b"Atlas")])
        w = self.window()
        pane, location = self.open_archive(w, path)
        folder = VirtualPath(path, (), ("pasta",))
        view, index = self.select(pane, folder)
        pane.open_index(index)
        self.wait(lambda: pane.path == folder and not pane.virtual.running
                  and pane.virtual.rowCount() == 1)
        file_location = VirtualPath(path, (), ("pasta", "nota.txt"))
        view, index = self.select(pane, file_location)
        self.assertEqual(pane.selection(), [file_location])

        with patch("atlas.ask") as ask:
            w.mkdir()
            ask.assert_not_called()
        self.assertIn("somente leitura", w.info.text())
        w.rename()
        self.assertIn("somente leitura", w.info.text())
        w.trash()
        self.assertIn("somente leitura", w.info.text())
        w.move()
        self.assertIn("somente leitura", w.info.text())
        w.paste()
        self.assertIn("somente leitura", w.info.text())
        w.favorite_current()
        self.assertIn("favoritos", w.info.text())
        w.color(file_location, "#ffffff")
        w.start_copy(pane.selection(), self.dest)
        self.wait(lambda: w.transfer is None)
        self.assertFalse((self.dest / "nota.txt").exists())
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(archive.read("pasta/nota.txt"), b"Atlas")

        # Menu de contexto virtual omite ações destrutivas/de escrita.
        captured = []
        original_exec = atlas.Menu.exec

        def inspect(menu, *args, **kwargs):
            captured.append([action.text() for action in menu.actions()])
            return None
        with patch.object(atlas.Menu, "exec", inspect):
            pos = view.visualRect(view.currentIndex()).center()
            pane.menu(pos)
        self.assertTrue(captured)
        labels = captured[-1]
        self.assertIn("Copiar", labels)
        self.assertTrue(any("Extrair seleção" in label for label in labels))
        self.assertTrue(any("Pesquisar no arquivo" in label for label in labels))
        for forbidden in ("Renomear", "Nova pasta", "Mover para a lixeira",
                          "Cópia segura para…", "Colar com verificação"):
            self.assertFalse(any(forbidden in label for label in labels), labels)

        # Clique em área vazia mostra somente ações compatíveis.
        captured.clear()
        with patch.object(atlas.Menu, "exec", inspect):
            pane.menu(QPoint(2, view.viewport().height() - 3))
        labels = captured[-1]
        self.assertTrue(any("Extrair todo o arquivo" in label for label in labels))
        self.assertFalse(any("Nova pasta" in label or "Colar com" in label
                             for label in labels), labels)

    def test_extraction_conflicts_cancel_clipboard_and_drag(self):
        path = self.make_zip(entries=[
            ("a.txt", b"novo conteudo"),
            ("pasta/", b""),
            ("pasta/b.txt", b"segundo"),
        ])
        w = self.window()
        pane, location = self.open_archive(w, path)
        file_location = VirtualPath(path, (), ("a.txt",))
        view, index = self.select(pane, file_location)
        (self.dest / "a.txt").write_text("antigo")

        with patch("atlas.conflict", return_value=("skip", False)) as ask:
            w.start_extract(pane.selection(), self.dest, False)
            self.wait(lambda: w.transfer is None)
            self.assertTrue(ask.called)
            self.assertEqual(ask.call_args.args[1], "file")
        self.assertEqual((self.dest / "a.txt").read_text(), "antigo")
        self.assertIn("conflito", w.info.text())
        self.assertFalse(w.copy_box.isVisible())

        with patch("atlas.conflict", return_value=("replace", False)):
            w.start_extract(pane.selection(), self.dest, False)
            self.wait(lambda: w.transfer is None)
        self.assertEqual((self.dest / "a.txt").read_text(), "novo conteudo")

        with patch("atlas.conflict", return_value=("both", False)):
            w.start_extract(pane.selection(), self.dest, False)
            self.wait(lambda: w.transfer is None)
        self.assertTrue((self.dest / "a (cópia).txt").exists())

        with patch("atlas.conflict", return_value=("cancel", False)):
            w.start_extract(pane.selection(), self.dest, False)
            self.wait(lambda: w.transfer is None)
        self.assertIn("cancelada", w.info.text())

        # Extração de pasta pelo menu com diálogo de destino real.
        folder = VirtualPath(path, (), ("pasta",))
        _, index = self.select(pane, folder)
        other = self.root / "saida"
        other.mkdir()
        with patch.object(w, "pick_destination", return_value=other) as pick:
            w.extract_selection()
            self.wait(lambda: w.transfer is None)
            self.assertTrue(pick.called)
            self.assertTrue(pick.call_args.kwargs.get("extraction"))
        self.assertEqual((other / "pasta" / "b.txt").read_text(), "segundo")

        all_target = self.root / "tudo"
        all_target.mkdir()
        with patch.object(w, "pick_destination", return_value=all_target):
            w.extract_all()
            self.wait(lambda: w.transfer is None)
        self.assertTrue((all_target / "a.txt").exists())
        self.assertTrue((all_target / "pasta" / "b.txt").exists())

        # Cancelamento pela interface durante uma extração maior.
        big = self.make_zip("grande.zip", {"grande.bin": os.urandom(3 << 20)})
        pane.go(VirtualPath(big))
        self.wait(lambda: not pane.virtual.running and pane.virtual.rowCount() == 1)
        _, index = self.select(pane, VirtualPath(big, (), ("grande.bin",)))
        target = self.root / "cancelar"
        target.mkdir()
        old_block = archives.READ_BLOCK
        archives.READ_BLOCK = 4096
        try:
            w.start_extract(pane.selection(), target, False)
            self.wait(lambda: w.transfer is not None and w.copy_box.isVisible())
            w.stop_copy()
            self.wait(lambda: w.transfer is None)
        finally:
            archives.READ_BLOCK = old_block
        self.assertFalse((target / "grande.bin").exists())

        # Copiar/colar locais virtuais usando MIME próprio.
        pane.go(location)
        self.wait(lambda: not pane.virtual.running)
        _, index = self.select(pane, file_location)
        w.copy()
        self.assertIsNotNone(w.clipboard_virtual())
        self.assertTrue(w.can_paste())
        destination = self.root / "colado"
        destination.mkdir()
        pane.go(destination)
        self.wait(lambda: pane.model is pane.default_model)
        w.paste()
        self.wait(lambda: w.transfer is None)
        self.assertEqual((destination / "a.txt").read_text(), "novo conteudo")

        # Arrastar prepara cópia temporária privada e soltar extrai no destino.
        pane.go(location)
        self.wait(lambda: not pane.virtual.running)
        view, index = self.select(pane, file_location)
        with patch("widgets.QDrag") as drag_class:
            view.startDrag(Qt.CopyAction)
            self.wait(lambda: w.drag_task is None)
            self.assertTrue(drag_class.return_value.exec.called)
            mime = drag_class.return_value.setMimeData.call_args.args[0]
        self.assertTrue(mime.hasFormat(VIRTUAL_MIME))
        self.assertEqual(decode_locations(bytes(mime.data(VIRTUAL_MIME))), [file_location])
        urls = mime.urls()
        self.assertEqual(len(urls), 1)
        prepared = Path(urls[0].toLocalFile())
        self.assertTrue(prepared.is_file())
        self.assertEqual(prepared.stat().st_mode & 0o777, 0o600)
        self.assertEqual(prepared.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(prepared.read_bytes(), b"novo conteudo")

        # Soltar dentro de um painel virtual é recusado; no real extrai.
        w.split()
        right = w.pane()
        drop_dest = self.root / "solto"
        drop_dest.mkdir()
        right.go(drop_dest)
        self.wait(lambda: right.path == drop_dest and right.model is right.default_model)
        right_view = right.stack.currentWidget()
        drop_mime = QMimeData()
        drop_mime.setUrls(urls)
        drop_mime.setData(VIRTUAL_MIME, mime.data(VIRTUAL_MIME))
        enter = QDragEnterEvent(QPoint(12, 12), Qt.CopyAction, drop_mime,
                                Qt.LeftButton, Qt.NoModifier)
        drop = QDropEvent(QPointF(12, 12), Qt.CopyAction, drop_mime,
                          Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(right_view.viewport(), enter)
        self.app.sendEvent(right_view.viewport(), drop)
        self.wait(lambda: w.transfer is None)
        self.assertEqual((drop_dest / "a.txt").read_text(), "novo conteudo")

        # O painel virtual recusa arquivos soltos.
        pane.activate()
        right.go(location)
        self.wait(lambda: right.model is right.virtual and not right.virtual.running)
        virtual_view = right.stack.currentWidget()
        refused = QDropEvent(QPointF(12, 12), Qt.CopyAction, drop_mime,
                             Qt.LeftButton, Qt.NoModifier)
        self.app.sendEvent(virtual_view.viewport(), refused)
        self.assertFalse(refused.isAccepted())
        right.go(self.dest)
        self.wait(lambda: right.path == self.dest and right.model is right.default_model)

        # Destino inicial usa diretório real quando o painel está virtual.
        pane.activate()
        dialog = Destination(w, False, True)
        self.assertFalse(vfs.is_virtual(dialog.path))
        self.assertEqual(dialog.path, self.dest)
        dialog.deleteLater()

    def test_drag_preparation_cancel(self):
        path = self.make_zip(entries={"a.txt": b"teste"})
        w = self.window()
        pane, _ = self.open_archive(w, path)
        location = VirtualPath(path, (), ("a.txt",))
        view, _ = self.select(pane, location)
        root = archives.TEMP.directory()
        entered = threading.Event()
        original = archive_extract._preflight

        def slow(prepared, destination, stop, drag):
            entered.set()
            stop.wait(3)
            return original(prepared, destination, stop, drag)

        with patch("archive_extract._preflight", side_effect=slow), patch("widgets.QDrag") as drag:
            for operation in ("esc", "release", "navigate", "close"):
                if operation == "close":
                    pane, _ = self.open_archive(w, path)
                    view, _ = self.select(pane, location)
                entered.clear()
                view.startDrag(Qt.CopyAction)
                self.wait(entered.is_set)
                self.wait(lambda: "Preparando arraste" in pane.status.text())
                self.assertTrue(w.drag_task.isRunning())
                if operation == "esc":
                    QTest.keyClick(view, Qt.Key_Escape)
                elif operation == "release":
                    QTest.mouseRelease(view.viewport(), Qt.LeftButton)
                elif operation == "navigate":
                    pane.go(self.dest)
                else:
                    w.close()
                self.wait(lambda: w.drag_task is None)
                self.assertFalse(list(root.glob("drag-*")))
                self.assertNotIn("Preparando arraste", pane.status.text())
                drag.assert_not_called()
        self.assertFalse(w.isVisible())

    def test_drag_cancel_after_preparation(self):
        path = self.make_zip(entries={"a.txt": b"teste"})
        w = self.window()
        pane, _ = self.open_archive(w, path)
        view, _ = self.select(pane, VirtualPath(path, (), ("a.txt",)))
        root = archives.TEMP.directory()
        with patch("widgets.QDrag") as drag:
            drag.return_value.exec.return_value = Qt.IgnoreAction
            view.startDrag(Qt.CopyAction)
            self.wait(lambda: w.drag_task is None)
            drag.return_value.exec.assert_called_once_with(Qt.CopyAction, Qt.CopyAction)
            self.wait(lambda: not list(root.glob("drag-*")))
        with patch("archive_extract.DRAG_LIMIT", 2), patch("widgets.QDrag") as drag:
            view.startDrag(Qt.CopyAction)
            self.wait(lambda: w.drag_task is None)
            self.assertIn("grande demais", w.info.text())
            self.assertFalse(list(root.glob("drag-*")))
            drag.assert_not_called()

    def test_nested_open_preview_details_search_and_errors(self):
        inner = self.make_zip("interno.zip", {"dentro.txt": b"aninhado"},
                              location=self.root)
        outer = self.src / "externo.zip"
        with zipfile.ZipFile(outer, "w") as archive:
            archive.write(inner, "sub/interno.zip")
            archive.writestr("texto.txt", "primeira versão")
            archive.writestr("executar.sh", "#!/bin/sh\necho oi\n")
            archive.writestr("../inseguro.txt", "malicioso")
        w = self.window()
        pane, location = self.open_archive(w, outer)
        names = [pane.virtual.index(i, 0).data() for i in range(pane.virtual.rowCount())]
        self.assertEqual(names, ["sub", "executar.sh", "texto.txt"])

        # Navegar em arquivo compactado aninhado ao abrir pelo teclado.
        sub = VirtualPath(outer, (), ("sub",))
        _, index = self.select(pane, sub)
        pane.open_index(index)
        self.wait(lambda: pane.path == sub and not pane.virtual.running
                  and pane.virtual.rowCount() == 1)
        inner_entry = VirtualPath(outer, (), ("sub", "interno.zip"))
        _, index = self.select(pane, inner_entry)
        pane.open_index(index)
        nested = VirtualPath(outer, (("sub", "interno.zip"),), ())
        self.wait(lambda: pane.path == nested and not pane.virtual.running
                  and pane.virtual.rowCount() == 1)
        self.assertEqual(pane.virtual.index(0, 0).data(), "dentro.txt")
        inside = VirtualPath(outer, (("sub", "interno.zip"),), ("dentro.txt",))
        view, index = self.select(pane, inside)
        opened = []

        def open_url(url):
            temp = Path(url.toLocalFile())
            self.assertTrue(temp.is_file())
            self.assertEqual(temp.stat().st_mode & 0o777, 0o600)
            self.assertEqual(temp.read_text(), "aninhado")
            opened.append(temp)
            return True
        with patch("atlas.QDesktopServices.openUrl", side_effect=open_url):
            pane.open_index(index)
            self.wait(lambda: w.transfer is None and bool(opened))
        self.assertTrue(opened[0].exists())

        # Arquivo executável pede confirmação e nunca executa diretamente.
        pane.go(location)
        self.wait(lambda: not pane.virtual.running)
        shell = VirtualPath(outer, (), ("executar.sh",))
        view, index = self.select(pane, shell)
        with patch("atlas.Confirm.exec", return_value=0) as confirm, \
                patch("atlas.QDesktopServices.openUrl") as launch:
            pane.open_index(index)
            self.assertTrue(confirm.called)
            self.assertIsNone(w.transfer)
            launch.assert_not_called()

        # Pré-visualização virtual e invalidação após mudar o compactado.
        text = VirtualPath(outer, (), ("texto.txt",))
        view, index = self.select(pane, text)
        w.silica_preview.request(view, index, True)
        self.wait(lambda: w.silica_preview.popup.isVisible()
                  and w.silica_preview.popup.content.text() == "primeira versão")
        self.assertIn("Texto", w.silica_preview.popup.detail.text())
        w.silica_preview.cancel()

        replacement = self.root / "novo.zip"
        with zipfile.ZipFile(replacement, "w") as archive:
            archive.writestr("texto.txt", "segunda versão atualizada")
            archive.writestr("../inseguro.txt", "malicioso")
        os.replace(replacement, outer)
        expected_size = len("segunda versão atualizada".encode())
        self.wait(lambda: not pane.virtual.running
                  and any(node.name == "texto.txt" and node.size == expected_size
                          for node in pane.virtual.nodes))
        view, index = self.select(pane, text)
        w.silica_preview.request(view, index, True)
        self.wait(lambda: w.silica_preview.popup.isVisible()
                  and w.silica_preview.popup.content.text() == "segunda versão atualizada")
        w.silica_preview.cancel()

        # Propriedades mostram tamanhos e avisos de segurança.
        dialog = DetailsDialog(w, [text])
        dialog.show()
        QTest.qWait(20)
        texts = [label.text() for label in dialog.findChildren(QLabel)]
        joined = "\n".join(texts)
        self.assertIn("Tamanho compactado", joined)
        self.assertIn("Taxa de compressão", joined)
        self.assertIn("ZIP", joined)
        dialog.close()
        dialog.deleteLater()
        unsafe = DetailsDialog(w, [location])
        unsafe.show()
        QTest.qWait(20)
        joined = "\n".join(label.text() for label in unsafe.findChildren(QLabel))
        self.assertIn("insegura", joined)
        unsafe.close()
        unsafe.deleteLater()

        # Pesquisa por nome na camada atual.
        search = ArchiveSearch(w, location)
        search.show()
        self.wait(lambda: search.catalog is not None)
        search.search.setText("texto")
        self.wait(lambda: search.listing.topLevelItemCount() == 1)
        item = search.listing.topLevelItem(0)
        search.listing.setCurrentItem(item)
        self.assertEqual(search.chosen, text)
        self.assertEqual(search.chosen_kind, "file")
        search.reject()
        search.deleteLater()

        # Arquivo corrompido e dependência ausente exibem mensagem clara.
        bad = self.src / "ruim.zip"
        bad.write_bytes(b"PK\x03\x04quebrado")
        pane.go(self.src)
        self.wait(lambda: pane.model is pane.default_model)
        self.wait(lambda: pane.model.index(str(bad)).isValid()
                  or pane.model.by_path(str(bad)).isValid())
        index = pane.model.index(str(bad))
        if not index.isValid():
            index = pane.model.by_path(str(bad))
        pane.open_index(index)
        self.wait(lambda: pane.path == self.src and not pane.virtual.running
                  and "corrompido" in w.info.text())

        if shutil.which("7z"):
            folder = self.root / "sete"
            folder.mkdir()
            (folder / "f.txt").write_text("7z")
            sample = self.src / "amostra.7z"
            subprocess.run(["7z", "a", "-y", str(sample), "f.txt"], cwd=folder,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           check=True)
            with patch("archives._library",
                       side_effect=archives.MissingDependency(
                           "O suporte a 7Z e RAR requer a biblioteca libarchive.")):
                pane.go(VirtualPath(sample))
                self.wait(lambda: pane.path == self.src and not pane.virtual.running)
            self.assertIn("libarchive", w.info.text())

        # Arquivo removido durante a navegação volta ao diretório real.
        pane.go(location)
        self.wait(lambda: pane.path == location and not pane.virtual.running)
        outer.unlink()
        self.wait(lambda: pane.path == self.src and pane.model is pane.default_model)
        self.assertIn("disponível", w.info.text())
        self.assertFalse(pane.prev.isEnabled())

    def test_encrypted_archive_messages(self):
        if not shutil.which("7z"):
            self.skipTest("7z não está disponível para gerar a amostra")
        folder = self.root / "segredo"
        folder.mkdir()
        (folder / "secreto.txt").write_text("segredo")
        path = self.src / "protegido.zip"
        subprocess.run(["7z", "a", "-pSenha123", "-mem=ZipCrypto", str(path),
                        "secreto.txt"], cwd=folder,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       check=True)
        w = self.window()
        pane, location = self.open_archive(w, path)
        entry = VirtualPath(path, (), ("secreto.txt",))
        view, index = self.select(pane, entry)
        with patch("archive_dialog.ask_password", return_value=None) as ask:
            w.start_extract([entry], self.dest, False)
            self.wait(lambda: w.transfer is None)
            ask.assert_called_once()
        self.assertFalse((self.dest / "secreto.txt").exists())
        self.assertFalse(list(self.dest.iterdir()))

        with patch("archive_dialog.ask_password", side_effect=[b"errada", b"Senha123"]) as ask:
            w.start_extract([entry], self.dest, False)
            self.wait(lambda: w.transfer is None)
            self.assertEqual([call.args[2] for call in ask.call_args_list], [False, True])
        self.assertEqual((self.dest / "secreto.txt").read_text(), "segredo")
        with patch("archive_dialog.ask_password") as ask, patch.object(w, "open_prepared") as opened:
            pane.open_index(index)
            self.wait(lambda: w.transfer is None)
            self.assertEqual(Path(opened.call_args.args[0]).read_text(), "segredo")
            ask.assert_not_called()
        w.passwords.saved.clear()
        with patch("archive_dialog.ask_password", return_value=b"Senha123") as ask:
            w.silica_preview.request(view, index, True)
            self.wait(lambda: w.silica_preview.popup.isVisible()
                      and "segredo" in w.silica_preview.popup.content.text())
            ask.assert_called_once()
            w.silica_preview.cancel()

    @unittest.skipUnless(shutil.which("7z"), "Requer 7-Zip")
    def test_encrypted_headers_and_aes(self):
        for extension, flag in (("7z", "-mhe=on"), ("zip", "-mem=AES256")):
            path = self.src / ("privado." + extension)
            names = ["ação [1].txt", "outro.txt"]
            for name in names:
                (self.root / name).write_text(name)
            subprocess.run(["7z", "a", "-pExemplo", flag, str(path), *names],
                           cwd=self.root, stdout=subprocess.DEVNULL, check=True)
            dest = self.dest / extension
            dest.mkdir()
            w = self.window()
            with patch("archive_dialog.ask_password", return_value=b"Exemplo") as ask:
                pane, location = self.open_archive(w, path)
                w.start_extract([location], dest, True)
                self.wait(lambda: w.transfer is None)
                self.assertEqual(ask.call_count, 1)
                for name in names:
                    self.assertEqual((dest / name).read_text(), name)
            w.close()
            self.assertFalse(w.passwords.saved)

    def test_password_dialog(self):
        from PySide6.QtCore import QTimer
        from silica4 import Button, Field
        from archive_dialog import ask_password
        w = self.window()
        states = []
        def fill():
            dialog = self.app.activeModalWidget()
            field = dialog.findChild(Field)
            states.append((field.echoMode(), dialog.confirm.isEnabled()))
            field.setText("exemplo")
            next(b for b in dialog.findChildren(Button) if b.isCheckable()).click()
            states.append((field.echoMode(), dialog.confirm.isEnabled()))
            QTest.keyClick(field, Qt.Key_Return)
        QTimer.singleShot(50, fill)
        self.assertEqual(ask_password(w, "arquivo.zip", False), b"exemplo")
        self.assertEqual(states, [(Field.Password, False), (Field.Normal, True)])

    def test_large_archive_listing_and_hidden(self):
        path = self.make_zip(entries=[
            *[(f"item-{i}.txt", b"") for i in range(2500)],
            (".oculto.txt", b"oculto"),
        ])
        w = self.window()
        pane = w.pane()
        pane.go(path.parent)
        self.wait(lambda: pane.model.index(str(path)).isValid()
                  or pane.model.by_path(str(path)).isValid())
        view = pane.stack.currentWidget()
        self.assertTrue(view.acceptDrops())
        start = time.monotonic()
        pane.go(VirtualPath(path))
        elapsed = time.monotonic() - start
        self.assertLess(elapsed, 1.0)  # carregamento não bloqueia a interface
        self.wait(lambda: not pane.virtual.running
                  and pane.virtual.rowCount() == 2500, timeout=15)
        self.assertEqual(pane.virtual.rowCount(), 2500)
        names = [pane.virtual.index(i, 0).data() for i in range(20)]
        self.assertLess(names.index("item-2.txt"), names.index("item-10.txt"))
        w.hidden()
        self.wait(lambda: pane.virtual.rowCount() == 2501, timeout=10)
        self.assertTrue(pane.virtual.by_path(
            VirtualPath(path, (), (".oculto.txt",))).isValid())
        w.hidden()
        self.wait(lambda: pane.virtual.rowCount() == 2500, timeout=10)

    def test_virtual_grid_thumbnail_and_temp_cleanup(self):
        image_path = self.root / "mini.png"
        image = QImage(40, 30, QImage.Format_RGB32)
        image.fill(QColor("#336699"))
        self.assertTrue(image.save(str(image_path)))
        path = self.make_zip("miniaturas.zip", [
            ("foto.png", image_path.read_bytes()),
            ("texto.txt", b"nao e miniatura"),
        ])
        w = self.window()
        pane, location = self.open_archive(w, path)
        photo = VirtualPath(path, (), ("foto.png",))
        index = pane.virtual.by_path(photo)
        self.assertTrue(index.isValid())
        self.assertIsNotNone(pane.virtual.data(index, Qt.DecorationRole))
        def cached():
            return any(str(key[0]) == location_text(photo) and value
                       for key, value in w.previews.cache.items())
        self.wait(lambda: cached() and not w.previews.pending, timeout=12)
        key = next(key for key in w.previews.cache
                   if str(key[0]) == location_text(photo))
        self.assertIs(pane.virtual.data(index, Qt.DecorationRole), w.previews.cache[key])
        # A extração temporária da miniatura é privada e removida ao final.
        if archives.TEMP.root is not None:
            self.assertEqual(list(archives.TEMP.root.iterdir()), [])

    def test_empty_archive_and_unicode_bang_names(self):
        path = self.make_zip("nomes.zip", [
            ("pasta! bangs/", b""),
            ("pasta! bangs/ação!.txt", "Olá".encode()),
            ("pasta! bangs/👍.txt", b"x"),
        ])
        w = self.window()
        pane, location = self.open_archive(w, path)
        folder = VirtualPath(path, (), ("pasta! bangs",))
        _, index = self.select(pane, folder)
        pane.open_index(index)
        self.wait(lambda: pane.path == folder and not pane.virtual.running
                  and pane.virtual.rowCount() == 2)
        text = VirtualPath(path, (), ("pasta! bangs", "ação!.txt"))
        view, index = self.select(pane, text)
        self.assertEqual(pane.selection(), [text])
        self.assertEqual(vfs.parse_location(location_text(text)), text)
        pane.go(folder)
        self.wait(lambda: pane.path == folder and not pane.virtual.running
                  and pane.virtual.rowCount() == 2)
        pane.edit_path()
        self.assertEqual(pane.address.text(), location_text(folder))
        pane.address.setText(location_text(folder))
        pane.enter_path()
        self.wait(lambda: pane.path == folder and not pane.virtual.running
                  and pane.virtual.rowCount() == 2)
        view, index = self.select(pane, text)
        self.assertEqual(pane.selection(), [text])
        w.start_extract(pane.selection(), self.dest, False)
        self.wait(lambda: w.transfer is None)
        self.assertEqual((self.dest / "ação!.txt").read_text(), "Olá")
        empty = self.make_zip("vazio.zip")
        pane.go(VirtualPath(empty))
        self.wait(lambda: pane.path == VirtualPath(empty)
                  and not pane.virtual.running and pane.virtual.rowCount() == 0)
        self.assertIn("0 itens", pane.status.text())
        self.assertIn("somente leitura", pane.status.text())

    def test_typeahead_in_virtual_archive(self):
        path = self.make_zip(entries=[
            ("Vídeos-de-Natal-2025.mp4", b"x"),
            ("video-aula.mp4", b"x"),
            ("foto.png", b"x"),
            ("Vídeos_de_Natal_extra.mp4", b"x"),
        ])
        w = self.window()
        pane, location = self.open_archive(w, path)
        view = pane.stack.currentWidget()
        view.setFocus()
        self.assertEqual(len(pane.model.search_index), pane.model.rowCount())
        QTest.keyClicks(view, "videos-de natal2")
        self.assertIs(pane.typeahead.index, pane.model.search_index)
        self.assertTrue(pane.typeahead.active)
        self.assertEqual(pane.typeahead.query, "videos-de natal2")
        self.assertEqual(pane.selection(), [
            VirtualPath(path, (), ("Vídeos-de-Natal-2025.mp4",))])
        self.assertIn("1 de 4 itens", pane.status.text())
        self.assertIn("somente leitura", pane.status.text())
        self.assertTrue(view.property("typeahead"))
        QTest.keyClick(view, Qt.Key_Backspace)
        self.assertEqual(len(pane.selection()), 2)
        QTest.keyClick(view, Qt.Key_Escape)
        self.assertFalse(pane.typeahead.active)
        self.assertEqual(pane.selection(), [])
        self.assertFalse(view.property("typeahead"))

    def test_executable_image_in_archive(self):
        image = self.root/"wall.png"
        canvas = QImage(80,60,QImage.Format_RGB32)
        canvas.fill(QColor("#ff0000"))
        canvas.save(str(image))
        image.chmod(0o755)
        script = self.root/"run.sh"
        script.write_text("#!/bin/sh\necho oi\n")
        script.chmod(0o755)
        fake = self.root/"falso.jpg"
        fake.write_bytes(b"\x7fELF\x02\x01\x01"+b"\0"*128)
        fake.chmod(0o755)
        path = self.src/"seguro.zip"
        with zipfile.ZipFile(path, "w") as archive:
            archive.write(image, "imagem.png")
            archive.write(script, "executar.sh")
            archive.write(fake, "disfarcado.jpg")
        w = self.window()
        pane, location = self.open_archive(w, path)
        # Imagem com bit +x não pede confirmação; cópia temporária é 0600.
        virtual = VirtualPath(path, (), ("imagem.png",))
        view, index = self.select(pane, virtual)
        opened = []
        def open_url(url):
            temp = Path(url.toLocalFile())
            self.assertEqual(temp.stat().st_mode & 0o777, 0o600)
            opened.append(temp)
            return True
        with patch("atlas.Confirm.exec", return_value=0) as confirm, \
                patch("atlas.QDesktopServices.openUrl", side_effect=open_url):
            pane.open_index(index)
            self.wait(lambda: w.transfer is None and bool(opened))
        confirm.assert_not_called()
        # Scripts e binários reais continuam pedindo confirmação.
        for name in ("executar.sh", "disfarcado.jpg"):
            virtual = VirtualPath(path, (), (name,))
            view, index = self.select(pane, virtual)
            with patch("atlas.Confirm.exec", return_value=0) as confirm, \
                    patch("atlas.QDesktopServices.openUrl") as launch:
                pane.open_index(index)
                self.assertTrue(confirm.called, name)
                self.assertIsNone(w.transfer)
                launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
