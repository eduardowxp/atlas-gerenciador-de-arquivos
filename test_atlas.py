import os
import tempfile
import unittest
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch
from PySide6.QtTest import QTest
from PySide6.QtGui import QImage
from PySide6.QtCore import Qt, QSettings, QPoint
from atlas import Atlas, application, COLORS, destination
from transfer import copy_job
from disks import volumes, operate, SERVICE


class Tests(unittest.TestCase):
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
        self.dest = self.root/"destino"
        self.dest.mkdir()
        self.src = self.root/"dados"
        self.src.mkdir()
        self.file = self.src/"nota.txt"
        self.file.write_text("Atlas")
        QSettings("Silica","Atlas").clear()

    def wait(self,check):
        start=time.monotonic()
        while time.monotonic()-start<5:
            QTest.qWait(30)
            time.sleep(0.002)  # Libere o GIL para os leitores em segundo plano.
            if check():
                return
        self.fail("Tempo limite excedido")

    def window(self):
        w=Atlas(self.root,False)
        w.show()
        self.addCleanup(w.close)
        self.wait(lambda:w.pane().model.rowCount(w.pane().stack.currentWidget().rootIndex())==2)
        return w

    def test_large_directory_navigation(self):
        w = self.window()
        pane = w.pane()
        for n in range(1050):
            (self.src/f"item-{n}.txt").touch()
        (self.src/".oculto").touch()
        child = self.src/"pasta"
        child.mkdir()
        pane.go(self.src)
        self.assertIs(pane.model,pane.large)
        self.wait(lambda:pane.model.rowCount()==1052)
        model = pane.model
        self.assertEqual(model.index(0,0).data(),"pasta")
        self.assertTrue(model.isDir(model.index(0,0)))
        self.assertLess(model.by_path(str(self.src/"item-2.txt")).row(),
                        model.by_path(str(self.src/"item-10.txt")).row())
        item = model.by_path(str(self.file))
        self.assertEqual(item.siblingAtColumn(2).data(),"TXT")
        self.assertFalse(item.data(Qt.DecorationRole).isNull())
        grid = pane.stack.currentWidget()
        grid.setFocus()
        grid.setCurrentIndex(item)
        self.wait(lambda: not w.silica_preview.paused.isActive() and
                  grid.viewport().rect().intersects(grid.visualRect(item)))
        self.assertEqual(pane.selection(),[self.file])
        QTest.keyClick(grid,Qt.Key_Space)
        self.wait(w.silica_preview.popup.isVisible)
        QTest.keyClick(grid,Qt.Key_Escape)
        self.assertFalse(w.silica_preview.popup.isVisible())
        w.hidden()
        self.wait(lambda:model.rowCount()==1053)
        self.assertEqual(pane.selection(),[self.file])
        pane.mode(1)
        view = pane.stack.currentWidget()
        view.setCurrentIndex(model.by_path(str(self.file)))
        view.header().setSortIndicator(1,Qt.DescendingOrder)
        self.wait(lambda:model.index(1,0).data()=="nota.txt")
        self.assertEqual(pane.selection(),[self.file])
        view.selectAll()
        self.assertIn("1053 selecionados",pane.status.text())
        added = self.src/"novo.txt"
        added.touch()
        self.wait(lambda:model.by_path(str(added)).isValid())
        self.assertIn("1053 selecionados",pane.status.text())
        self.assertFalse(view.selectionModel().isSelected(model.by_path(str(added))))
        added.unlink()
        self.wait(lambda:not model.by_path(str(added)).isValid())
        pane.go(self.root)
        self.wait(lambda:pane.model.rowCount(view.rootIndex())==2)
        self.assertIs(pane.model,pane.default_model)
        pane.go(self.src)
        old = pane.large.token
        pane.go(self.root)
        self.assertTrue(old.is_set())
        pane.large.apply(old,["atrasado"],{"atrasado":0},("atrasado",))
        self.assertEqual(pane.large.rowCount(),0)
        self.assertEqual(pane.path,self.root)

    def test_directory_provider(self):
        w = self.window()
        pane = w.pane()
        (self.src/"livre").touch()
        (self.src/"foto.JpG").touch()
        (self.src/"link").symlink_to(self.file)
        (self.src/"pasta.txt").mkdir()
        pane.go(self.src)
        model = pane.model
        root = pane.stack.currentWidget().rootIndex()
        self.wait(lambda:model.rowCount(root)==5)
        for mode in (0,1):
            pane.mode(mode)
            for name,kind in (("livre","Arquivo"),("foto.JpG","JPG"),("link","Atalho"),
                              ("pasta.txt","Pasta"),("nota.txt","TXT")):
                idx = model.index(str(self.src/name))
                self.assertEqual(idx.siblingAtColumn(2).data(),kind)
                self.assertFalse(idx.data(Qt.DecorationRole).isNull())
        model.sort(2,Qt.AscendingOrder)
        self.wait(lambda:model.index(str(self.src/"foto.JpG")).row() <
                  model.index(str(self.file)).row())
        model.sort(2,Qt.DescendingOrder)
        self.wait(lambda:model.index(str(self.src/"foto.JpG")).row() >
                  model.index(str(self.file)).row())

    def test_file_icons(self):
        from artwork import family, trash_icon, EXTENSIONS
        from silica4 import file_icon
        from silica4.fileicons import FACES
        self.assertFalse(set(EXTENSIONS.values()) - FACES.keys())
        for name, key in (("backup.tar.GZ","archive"), ("Foto.png","photo"),
                          ("notas.md","markdown"), ("a.py","code"), ("a.ts","code"),
                          ("x.xlsx","sheet"), ("README","text"), ("a.zzzzzz","file")):
            self.assertEqual(family(name),key)
        self.assertEqual(trash_icon("application/pdf",True).cacheKey(), file_icon("pdf").cacheKey())
        self.assertEqual(family("link.zip","link"),"link")
        w = self.window()
        model = w.pane().model
        path = self.root/"foto.png"
        image = QImage(120,60,QImage.Format_RGB32)
        image.fill(Qt.red)
        image.save(str(path))
        idx = model.index(str(path))
        def icon():
            return model.data(idx, Qt.DecorationRole)
        w.toggle_previews(False)
        self.assertEqual(icon().cacheKey(),file_icon("photo").cacheKey())
        w.toggle_previews(True)
        self.wait(lambda: icon().cacheKey()!=file_icon("photo").cacheKey())
        preview = icon().pixmap(104,86).toImage()
        self.assertEqual(preview.pixelColor(preview.rect().center()).name(),"#ff0000")
        w.toggle_previews(False)
        self.assertEqual(icon().cacheKey(),file_icon("photo").cacheKey())

    def test_dark_palette(self):
        from silica4 import Dark, file_icon
        from artwork import trash_icon
        w = self.window()
        pane = w.pane()
        pane.go(self.src)
        idx = pane.model.index(str(self.file))
        for light in (True, False, True):
            w.set_light(light)
            self.app.processEvents()
            doc = file_icon("text","txt",light=light)
            self.assertEqual(idx.data(Qt.DecorationRole).cacheKey(),doc.cacheKey())
            self.assertEqual(trash_icon("text/plain",light,"nota.txt").cacheKey(),doc.cacheKey())
            if not light:
                w.set_dense(True)
                shot = w.grab().toImage()
                scale = shot.devicePixelRatio()
                for x in (145,w.width()-400):
                    y = w.titlebar.geometry().center().y()
                    color = shot.pixelColor(round(x*scale),round(y*scale))
                    self.assertEqual(color.name().upper(),Dark.frame)

    def test_navigation_and_drag_feedback(self):
        w = self.window()
        pane = w.pane()
        view = pane.stack.currentWidget()
        self.assertTrue(pane.go(self.src))
        self.assertTrue(view.viewport().graphicsEffect().isEnabled())
        pane.step(-1)
        self.assertEqual(pane.path,self.root)
        self.assertEqual(view.viewport()._reveal.duration(), 110)
        self.wait(lambda: not view.viewport().graphicsEffect().isEnabled())
        self.assertFalse(view.viewport().graphicsEffect().isEnabled())
        view.setCurrentIndex(pane.model.index(str(self.src)))
        with patch("widgets.QDrag") as drag:
            view.startDrag(Qt.CopyAction)
            ghost = drag.return_value.setPixmap.call_args.args[0].toImage()
            self.assertTrue(170 < ghost.pixelColor(ghost.rect().center()).alpha() < 195)
            drag.return_value.exec.assert_called_once_with(Qt.CopyAction|Qt.MoveAction, Qt.CopyAction)

    def test_compact_frame(self):
        w = self.window()
        for change in (w.showNormal, w.showMaximized, w.showNormal):
            change()
            self.app.processEvents()
            shadow = 0 if w.isMaximized() else 18
            self.assertLessEqual(w.height() - shadow - w.workspace.geometry().bottom() - 1, 7)
            self.assertFalse(w.info.isVisible())
            height = w.tabs.height()
            w.message("Concluído")
            self.app.processEvents()
            self.assertTrue(w.info.isVisible())
            w.message("")
            self.app.processEvents()
            self.assertEqual(w.tabs.height(), height)

    def test_address_clipboard(self):
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QContextMenuEvent
        from PySide6.QtWidgets import QLineEdit

        w = self.window()
        pane = w.pane()
        field = pane.address
        clipboard = self.app.clipboard()
        self.addCleanup(clipboard.clear)
        clipboard.setText("anterior")
        QTest.mouseClick(pane.place_name, Qt.LeftButton)

        def copy_from_menu():
            menu = self.app.activePopupWidget()
            if menu:
                action = next(a for a in menu.actions() if a.objectName() == "edit-copy")
                action.trigger()
                menu.close()

        pos = field.rect().center()
        QTimer.singleShot(75, copy_from_menu)
        self.app.sendEvent(field, QContextMenuEvent(
            QContextMenuEvent.Mouse, pos, field.mapToGlobal(pos)))
        self.app.processEvents()
        self.wait(lambda: self.app.activePopupWidget() is None)
        target = QLineEdit()
        target.paste()
        self.assertEqual(target.text(), str(self.root))
        w.activateWindow()
        pane.edit_path()
        self.wait(field.hasFocus)
        field.setSelection(1, 3)
        QTest.keyClick(field, Qt.Key_C, Qt.ControlModifier)
        self.assertEqual(clipboard.text(), str(self.root)[1:4])
        field.selectAll()
        QTest.keyClick(field, Qt.Key_V, Qt.ControlModifier)
        self.assertEqual(field.text(), clipboard.text())
        QTest.keyClick(field, Qt.Key_Escape)
        self.assertTrue(pane.place_name.isVisible())

    def test_compact_split_location(self):
        w = self.window()
        w.resize(730,490)
        w.split()
        QTest.qWait(50)
        pane = w.pane()
        pane.edit_path()
        self.assertGreaterEqual(pane.location_box.width(), 90)
        self.assertTrue(pane.address.isVisible())
        w.resize(1400,740)
        QTest.qWait(50)
        self.assertEqual(pane.toolbar.indexOf(pane.location_box), 1)
        self.assertEqual(pane.address.text(), str(self.root))

    def test_integrated_header(self):
        w = self.window()
        left = w.pane()
        self.assertTrue(w.titlebar.isAncestorOf(left.bar))
        self.assertLessEqual(w.titlebar.height(),36)
        self.assertLess(left.place_name.width(),left.location_box.width())
        QTest.keyClick(w,Qt.Key_L,Qt.ControlModifier)
        self.assertTrue(left.address.hasFocus())
        QTest.keyClick(left.address,Qt.Key_Escape)
        w.resize(730,490)
        QTest.qWait(30)
        self.assertGreaterEqual(left.location_box.width(),90)
        self.assertLessEqual(w.titlebar.height(),36)
        QTest.keyClick(w,Qt.Key_F3)
        right = w.pane()
        self.assertIsNot(right,left)
        self.assertTrue(left.isAncestorOf(left.bar))
        self.assertTrue(right.isAncestorOf(right.bar))
        right.go(self.dest)
        left.go(self.src)
        left.prev.click()
        self.assertEqual(left.path,self.root)
        self.assertEqual(right.path,self.dest)
        w.new_tab(self.src)
        single = w.pane()
        self.assertTrue(w.titlebar.isAncestorOf(single.bar))
        w.tabs.setCurrentIndex(0)
        self.assertFalse(single.bar.isVisible())
        w.split()
        self.assertTrue(w.titlebar.isAncestorOf(left.bar))
        w.tabs.setCurrentIndex(1)
        self.assertTrue(w.titlebar.isAncestorOf(single.bar))
        w.close_tab(1)
        self.assertTrue(w.titlebar.isAncestorOf(left.bar))

    def test_list_stripes(self):
        w = self.window()
        pane = w.pane()
        pane.mode(1)
        view = pane.stack.currentWidget()
        for light in (True,False):
            w.set_light(light)
            view.clearSelection()
            self.app.processEvents()
            first = pane.model.index(0,0,view.rootIndex())
            second = pane.model.index(1,0,view.rootIndex())
            def sample(index):
                shot = w.grab().toImage()
                pos = view.visualRect(index).center()
                pos.setX(view.viewport().width()-25)
                point = view.viewport().mapTo(w,pos)
                scale = shot.devicePixelRatio()
                return shot.pixelColor(round(point.x()*scale),round(point.y()*scale))
            stripe, plain = sample(first), sample(second)
            contrast = stripe.lightness() - plain.lightness()
            self.assertGreater(-contrast if light else contrast, 5)
            view.setCurrentIndex(first)
            self.assertNotEqual(sample(first),stripe)
            view.clearSelection()
            self.assertEqual(sample(first),stripe)

    def test_compact_columns_and_section_contrast(self):
        from PySide6.QtWidgets import QLabel
        from silica4 import Dark
        from silica4.grid import caption_lines

        def luminance(color):
            def linear(value):
                return value / 12.92 if value <= .04045 else ((value + .055) / 1.055)**2.4
            return sum(k*linear(v) for k,v in zip((.2126,.7152,.0722),color.getRgbF()))

        w = self.window()
        w.set_dense(True)
        pane = w.pane()
        pane.mode(1)
        view = pane.stack.currentWidget()
        for light in (True,False):
            w.set_light(light)
            for width in (730,780,1180):
                w.resize(width,520)
                QTest.qWait(50)
                self.assertEqual(view.horizontalScrollBar().maximum(),0)
                self.assertGreaterEqual(view.columnWidth(3),
                    view.fontMetrics().horizontalAdvance("00/00/0000 00:00")+12)
                self.assertEqual(view.textElideMode(),Qt.ElideLeft if width<800 else Qt.ElideMiddle)
            label = w.findChild(QLabel,"section")
            foreground = label.palette().windowText().color()
            if not light:
                self.assertEqual(foreground.name(),Dark.muted.lower())
            pos = label.mapTo(w,QPoint(label.width()-16,label.height()//2))
            image = w.grab().toImage()
            background = image.pixelColor(pos*image.devicePixelRatio())
            low,high = sorted((luminance(foreground),luminance(background)))
            self.assertGreaterEqual((high+.05)/(low+.05),4.5)
        view.setColumnWidth(0,290)
        w.resize(1050,550)
        QTest.qWait(50)
        self.assertEqual(view.columnWidth(0),290)
        for name, suffix in (("documento-0.txt",".txt"),("relatório-final.tar.gz",".tar.gz")):
            lines = caption_lines(name,view.font(),view.fontMetrics().horizontalAdvance(name)-2)
            self.assertEqual("".join(lines), name)
            self.assertTrue(lines[-1].endswith(suffix))

    def test_shared_grid_and_header(self):
        from silica4 import GridDelegate
        w = self.window()
        pane = w.pane()
        grid = pane.stack.widget(0)
        self.assertIsInstance(grid.itemDelegate(), GridDelegate)
        self.assertEqual(grid.gridSize(), GridDelegate.SIZE)
        self.assertEqual(pane.status.indent(), GridDelegate.INSET)
        self.assertEqual(pane.place_name.font().pixelSize(),16)
        self.assertEqual(pane.place_name.font().weight(),600)
        self.assertEqual(w.theme_button.size(),pane.prev.size())
        self.assertIs(w.theme_button.parentWidget(),w.density.parentWidget())
        pane.mode(1)
        self.assertEqual(pane.status.indent(),6)
        pane.mode(0)
        self.assertEqual(pane.status.indent(),GridDelegate.INSET)

    def test_long_header_path(self):
        w = self.window()
        long_path = self.root/("Exemplo & " * 15)
        long_path.mkdir()
        w.resize(730,490)
        pane = w.pane()
        pane.go(long_path)
        QTest.qWait(30)
        self.assertIn("…",pane.place_name.text())
        self.assertIn(str(long_path),pane.place_name.toolTip())
        pane.place_name.click()
        self.assertTrue(pane.address.isVisible())
        self.assertEqual(pane.address.text(),str(long_path))

    def test_split_tabs(self):
        w=self.window()
        left=w.pane()
        w.split()
        right=w.pane()
        self.assertIsNot(left,right)
        right.go(self.dest)
        left.go(self.src)
        left.step(-1)
        self.assertEqual(left.path,self.root)
        self.assertEqual(right.path,self.dest)
        w.new_tab(self.src)
        self.assertEqual(w.tabs.count(),2)
        w.close_tab(1)
        w.split()
        self.assertEqual(w.page().count(),1)
        w.set_light(False)
        w.pane().mode(1)
        self.assertFalse(w.grab().isNull())

    def test_copy_selection(self):
        w=self.window()
        left=w.pane()
        left.go(self.src)
        w.split()
        right=w.pane()
        right.go(self.dest)
        left.activate()
        self.wait(lambda:left.model.index(str(self.file)).isValid())
        left.stack.currentWidget().setCurrentIndex(left.model.index(str(self.file)))
        self.assertEqual(left.selection(),[self.file])
        w.copy()
        right.activate()
        w.paste()
        self.wait(lambda:w.transfer is None)
        self.assertEqual((self.dest/self.file.name).read_bytes(),self.file.read_bytes())
        self.wait(lambda:right.model.rowCount(right.stack.currentWidget().rootIndex())==1)
        self.app.clipboard().clear()

    def test_edit_and_trash(self):
        w = self.window()
        with patch("atlas.ask",return_value="Pasta"):
            w.mkdir()
        path = self.root/"Pasta"
        self.assertTrue(path.is_dir())
        pane = w.pane()
        pane.mode(1)
        self.wait(lambda:pane.model.index(str(path)).isValid())
        pane.stack.currentWidget().setCurrentIndex(pane.model.index(str(path)))
        self.assertEqual(pane.selection(), [path])
        with patch("atlas.ask",return_value="Nova"):
            w.rename()
        path=self.root/"Nova"
        self.wait(lambda:pane.model.index(str(path)).isValid())
        pane.stack.currentWidget().setCurrentIndex(pane.model.index(str(path)))
        with patch("atlas.Confirm") as dialog:
            dialog.return_value.exec.return_value=True
            w.trash()
        self.assertFalse(path.exists())

    def test_undo_trash_and_collision(self):
        w=self.window()
        pane=w.pane()
        pane.stack.currentWidget().setCurrentIndex(pane.model.index(str(self.src)))
        w.trash()
        self.assertTrue(w.undo_button.isVisible())
        self.src.mkdir()
        w.undo()
        self.assertTrue(w.undo_button.isVisible())
        self.src.rmdir()
        w.undo_button.click()
        self.assertEqual(self.file.read_text(),"Atlas")

    def test_copy_decision(self):
        w=self.window()
        old=self.dest/self.file.name
        old.write_text("antigo")
        with patch("atlas.conflict",return_value=("replace",False)) as ask:
            w.start_copy([self.file],self.dest)
            self.wait(lambda:w.transfer is None)
            self.assertEqual(ask.call_args.args[1],"file")
        self.assertEqual(old.read_text(),"Atlas")

    def test_typeahead_selection_shortcuts_and_timeout(self):
        w = self.window()
        pane = w.pane()
        names = ("Vídeos-de-Natal-2025.mp4", "video-aula.mp4", "foto.png",
                 "Vídeos_de_Natal_extra.mp4", "nota.txt")
        for name in names:
            (self.src / name).write_text("x")
        (self.src / ".oculto").write_text("x")
        pane.go(self.src)
        view = pane.stack.currentWidget()
        self.wait(lambda: pane.model.rowCount(view.rootIndex()) == len(names))
        QTest.qWait(350)
        view.setFocus()

        QTest.keyClicks(view, "v")
        self.assertTrue(pane.typeahead.active)
        self.assertEqual(pane.typeahead.query, "v")
        self.assertEqual(len(pane.selection()), 3)
        self.assertIn('Busca: "v"', pane.status.text())
        self.assertIn("3 de 5 itens", pane.status.text())
        self.assertTrue(view.property("typeahead"))
        self.assertTrue(view.viewport().property("typeahead"))

        QTest.keyClicks(view, "ideos-de natal2")
        self.assertEqual(pane.typeahead.query, "videos-de natal2")
        self.assertEqual(pane.selection(), [self.src / "Vídeos-de-Natal-2025.mp4"])
        self.assertEqual(view.currentIndex().data(), "Vídeos-de-Natal-2025.mp4")
        self.assertIn("1 de 5 itens", pane.status.text())

        QTest.keyClick(view, Qt.Key_Backspace)
        self.assertEqual(len(pane.selection()), 2)
        self.assertIn("2 de 5 itens", pane.status.text())

        QTest.keyClick(view, Qt.Key_Escape)
        self.assertFalse(pane.typeahead.active)
        self.assertEqual(pane.selection(), [])
        self.assertFalse(view.property("typeahead"))
        self.assertIn("5 itens", pane.status.text())

        # Sem resultado a seleção fica vazia; Backspace restaura o conjunto.
        QTest.keyClicks(view, "zzz")
        self.assertEqual(pane.selection(), [])
        self.assertIn("0 de 5 itens", pane.status.text())
        QTest.keyClick(view, Qt.Key_Backspace)
        self.assertTrue(pane.typeahead.active)
        self.assertTrue(view.property("typeahead"))
        QTest.keyClick(view, Qt.Key_Return)
        self.assertFalse(pane.typeahead.active)
        QTest.keyClicks(view, "oculto")
        self.assertEqual(pane.selection(), [])
        self.assertIn("0 de 5 itens", pane.status.text())
        QTest.keyClick(view, Qt.Key_Escape)

        # Apagar a última letra também encerra a busca e limpa a seleção.
        QTest.keyClicks(view, "q")
        QTest.keyClick(view, Qt.Key_Backspace)
        self.assertFalse(pane.typeahead.active)
        self.assertEqual(pane.selection(), [])
        self.assertFalse(view.property("typeahead"))

        # Enter abre o item atual e encerra a busca.
        QTest.keyClicks(view, "foto")
        self.assertEqual(pane.selection(), [self.src / "foto.png"])
        with patch("atlas.QDesktopServices.openUrl", return_value=True) as launch:
            QTest.keyClick(view, Qt.Key_Return)
        launch.assert_called_once()
        self.assertFalse(pane.typeahead.active)

        # O tempo encerra a busca, mas preserva a seleção com cor normal.
        pane._typeahead_timer.setInterval(50)
        QTest.keyClicks(view, "foto")
        self.wait(lambda: not pane.typeahead.active)
        self.assertEqual(pane.selection(), [self.src / "foto.png"])
        self.assertFalse(view.property("typeahead"))
        pane._typeahead_timer.setInterval(1500)

        # Espaço faz parte da consulta somente enquanto a busca está ativa.
        QTest.keyClicks(view, "foto")
        QTest.keyClick(view, Qt.Key_Space)
        self.assertEqual(pane.typeahead.query, "foto ")
        self.assertTrue(pane.typeahead.active)
        self.assertFalse(w.silica_preview.popup.isVisible())
        QTest.keyClick(view, Qt.Key_Escape)

        # A lista detalhada usa a mesma seleção incremental.
        pane.mode(1)
        view = pane.stack.currentWidget()
        view.setFocus()
        QTest.keyClicks(view, "nota")
        self.assertEqual(pane.selection(), [self.src / "nota.txt"])
        self.assertTrue(view.property("typeahead"))
        QTest.keyClick(view, Qt.Key_Escape)

    def test_typeahead_large_directory_and_active_pane(self):
        w = self.window()
        pane = w.pane()
        for n in range(1050):
            (self.src / f"item-{n}.txt").touch()
        pane.go(self.src)
        view = pane.stack.currentWidget()
        self.wait(lambda: pane.model is pane.large and pane.model.rowCount() == 1051)
        QTest.qWait(100)
        view.setFocus()
        self.assertEqual(len(pane.model.search_index), pane.model.rowCount())
        QTest.keyClicks(view, "item-1049")
        self.assertIs(pane.typeahead.index, pane.model.search_index)
        self.assertTrue(pane.typeahead.active)
        self.assertEqual(pane.selection(), [self.src / "item-1049.txt"])
        self.assertIn("1 de 1051 itens", pane.status.text())
        QTest.keyClick(view, Qt.Key_Escape)

        w.split()
        other = w.pane()
        original = w.other()
        other.go(self.dest)
        original.activate()
        original_view = original.stack.currentWidget()
        original_view.setFocus()
        QTest.keyClicks(original_view, "item-500")
        self.assertEqual(original.selection(), [self.src / "item-500.txt"])
        self.assertEqual(other.selection(), [])
        self.assertFalse(other.stack.currentWidget().property("typeahead"))

    def test_typeahead_visual_colors(self):
        w = self.window()
        pane = w.pane()
        (self.src / "foto-um.png").write_text("x")
        (self.src / "foto-dois.png").write_text("x")
        pane.go(self.src)
        for mode in (0, 1):
            pane.mode(mode)
            view = pane.stack.currentWidget()
            self.wait(lambda: pane.model.rowCount(view.rootIndex()) == 3)
            QTest.qWait(350)
            view.setFocus()
            for light in (False, True):
                w.set_light(light)
                self.app.processEvents()
                QTest.qWait(30)
                view.clearSelection()
                view.setCurrentIndex(pane.model.index(0, 0, view.rootIndex()))
                self.app.processEvents()
                normal = self.sample_item_color(w, view, mode, light)
                QTest.keyClicks(view, "foto")
                self.app.processEvents()
                match = self.sample_item_color(w, view, mode, light)
                self.assertNotEqual(normal, match, (mode, light))
                QTest.keyClick(view, Qt.Key_Escape)
                QTest.qWait(30)

    def sample_item_color(self, window, view, mode, light):
        shot = window.grab().toImage()
        index = view.model().index(0, 0, view.rootIndex())
        rect = view.visualRect(index)
        if mode == 0:
            pos = rect.topLeft() + QPoint(8, 50)
        else:
            pos = QPoint(view.viewport().width() - 25, rect.center().y())
        point = view.viewport().mapTo(window, pos)
        scale = shot.devicePixelRatio()
        return shot.pixelColor(round(point.x() * scale), round(point.y() * scale)).name()

    def test_extension_and_exec(self):
        w=self.window()
        pane=w.pane()
        pane.go(self.src)
        idx=pane.model.index(str(self.file))
        pane.stack.currentWidget().setCurrentIndex(idx)
        self.file.chmod(0o700)
        with patch("atlas.Confirm.exec",return_value=0), patch("atlas.ask",return_value="nota.sh"), patch("atlas.QDesktopServices.openUrl") as launch:
            w.rename()
            pane.open_index(idx)
            launch.assert_not_called()
        self.assertTrue(self.file.exists())

    def test_executable_bit_images_and_content_detection(self):
        from silica4 import file_icon
        w = self.window()
        pane = w.pane()
        image = self.src/"foto.png"
        canvas = QImage(120,60,QImage.Format_RGB32)
        canvas.fill(Qt.red)
        canvas.save(str(image))
        image.chmod(0o755)
        script = self.src/"script.txt"
        script.write_text("#!/bin/sh\necho oi\n")
        script.chmod(0o755)
        elf = self.src/"disfarcado.jpg"
        elf.write_bytes(b"\x7fELF\x02\x01\x01"+b"\0"*128)
        elf.chmod(0o755)
        shortcut = self.src/"atalho.desktop"
        shortcut.write_text("[Desktop Entry]\nType=Application\nExec=true\n")
        shortcut.chmod(0o644)
        pane.go(self.src)
        self.wait(lambda: all(pane.model.index(str(path)).isValid()
                              for path in (image, script, elf, shortcut)))
        # Miniatura de imagem com bit +x continua sendo gerada.
        idx = pane.model.index(str(image))
        def icon():
            return pane.model.data(idx, Qt.DecorationRole)
        w.toggle_previews(False)
        self.assertEqual(icon().cacheKey(), file_icon("photo").cacheKey())
        w.toggle_previews(True)
        self.wait(lambda: icon().cacheKey() != file_icon("photo").cacheKey())
        preview = icon().pixmap(104,86).toImage()
        self.assertEqual(preview.pixelColor(preview.rect().center()).name(), "#ff0000")
        # Imagens com +x abrem sem aviso; executáveis reais seguem confirmando.
        for path, expected in ((image, False), (self.file, False),
                               (script, True), (elf, True), (shortcut, True)):
            idx = pane.model.index(str(path))
            with patch("atlas.Confirm.exec", return_value=0) as confirm, \
                    patch("atlas.QDesktopServices.openUrl", return_value=True) as launch:
                pane.open_index(idx)
            if expected:
                self.assertTrue(confirm.called, path.name)
                launch.assert_not_called()
            else:
                confirm.assert_not_called()
                self.assertEqual(launch.call_count, 1)

    def test_undo_move_and_rename(self):
        w=self.window()
        w.move_to([self.file],self.dest)
        w.undo()
        self.assertEqual(self.file.read_text(),"Atlas")
        pane=w.pane()
        pane.stack.currentWidget().setCurrentIndex(pane.model.index(str(self.src)))
        with patch("atlas.ask",side_effect=["destino","novo"]),patch("atlas.Confirm.exec",return_value=1):
            w.rename()
        self.assertTrue((self.root/"novo").is_dir())
        w.undo()
        self.assertTrue(self.src.is_dir())

    def test_conflict_dialog(self):
        from decisions import conflict
        from PySide6.QtCore import QTimer
        from silica4 import Button
        w = self.window()
        def choose():
            dialog = self.app.activeModalWidget()
            buttons = {b.text(): b for b in dialog.findChildren(Button)}
            buttons["Aplicar a todos os conflitos deste tipo"].click()
            buttons["Manter ambas"].click()
        QTimer.singleShot(20, choose)
        self.assertEqual(conflict(w,"folder",self.src,self.dest),("both",True))

    def test_trash_sidebar(self):
        w = self.window()
        item = w.sidebar.findItems("Lixeira",Qt.MatchExactly)[0]
        with patch("trash_view.Trash") as dialog:
            w.visit(item)
            dialog.return_value.open.assert_called_once()
        from widgets import Destination
        picker = Destination(w)
        self.assertFalse(picker.places.findItems("Lixeira",Qt.MatchExactly))
        picker.close()

    def test_compact_location(self):
        w = self.window()
        self.assertFalse(w.tabs.tabBar().isVisible())
        w.location()
        self.assertTrue(w.pane().address.isVisible())
        w.pane().address.setText(str(self.src))
        QTest.keyClick(w.pane().address,Qt.Key_Return)
        self.assertEqual(w.pane().path,self.src)
        self.assertTrue(w.pane().place_name.isVisible())
        w.new_tab()
        self.assertTrue(w.tabs.tabBar().isVisible())

    def test_trash_confirmation(self):
        from trash_view import Trash, QTreeWidgetItem, trash_icon
        w = self.window()
        with patch.object(Trash,"reload"):
            dialog=Trash(w)
        for name,kind in (("Foto.png","image/png"),("Livros","folder")):
            item=QTreeWidgetItem([name,"/tmp",""])
            item.setData(0,Qt.UserRole,{"name":name,"uri":"trash:///"+name})
            item.setIcon(0,trash_icon(kind,True))
            self.assertFalse(item.icon(0).isNull())
            dialog.listing.addTopLevelItem(item)
        dialog.listing.setCurrentItem(dialog.listing.topLevelItem(0))
        dialog.search.setText("Foto")
        with patch("trash_view.Confirm.exec",return_value=0), patch.object(dialog,"run") as run:
            dialog.remove.click()
            dialog.empty.click()
            run.assert_not_called()
        with patch("trash_view.Confirm.exec",return_value=1), patch.object(dialog,"run"), patch.object(dialog,"process") as proc:
            import json
            dialog.remove.click()
            self.assertEqual(len(json.loads(proc.write.call_args.args[0])),1)
            dialog.empty.click()
            self.assertEqual(len(json.loads(proc.write.call_args.args[0])),2)
        dialog.close()

    def test_icons(self):
        image=QImage(100,80,QImage.Format_RGB32)
        image.fill(Qt.red)
        image.save(str(self.src/"foto.png"))
        w=self.window()
        w.color(self.src,COLORS["Mel"])
        model=w.pane().model
        self.assertEqual(model.index(str(self.src)).data(Qt.DecorationRole).cacheKey(),model.colors[COLORS["Mel"]].cacheKey())
        w.pane().go(self.src)
        self.wait(lambda:bool(model.cache))
        self.assertTrue(next(iter(model.cache.values())))

    def job(self,stop=False):
        events=[]
        cancel=threading.Event()
        if stop:
            cancel.set()
        copy_job([self.src],self.dest,cancel,lambda *args:events.append(args))
        return events[-1][0]

    def test_verified_copy(self):
        self.assertEqual(self.job(),"success")
        self.assertEqual(self.job(),"success")
        self.file.write_text("outro")
        self.assertEqual(self.job(),"error")
        self.assertEqual((self.dest/"dados/nota.txt").read_text(),"Atlas")

    def test_cancel_link_and_invalid_name(self):
        self.assertEqual(self.job(True),"cancelled")
        (self.src/"link").symlink_to(self.file)
        self.assertEqual(self.job(),"error")
        self.assertFalse(any(self.dest.iterdir()))
        with self.assertRaises(ValueError):
            destination(self.root,"../escape")

    def test_destination_dialog_and_move(self):
        from widgets import Destination
        w=self.window()
        left=w.pane()
        w.split()
        w.pane().go(self.dest)
        left.activate()
        dialog=Destination(w,True)
        dialog.show()
        self.assertEqual(dialog.path,self.dest)
        dialog.go(self.root)
        self.wait(lambda:dialog.model.index(str(self.dest)).isValid())
        dialog.folders.setCurrentIndex(dialog.model.index(str(self.dest)))
        self.assertEqual(dialog.location.text(),str(self.dest))
        dialog.accept()
        self.assertEqual(dialog.path,self.dest)
        w.move_to([self.file],self.dest)
        self.assertEqual((self.dest/self.file.name).read_text(),"Atlas")
        self.assertFalse(self.file.exists())

    def test_panel_drop(self):
        from PySide6.QtCore import QMimeData,QUrl,QPoint,QPointF
        from PySide6.QtGui import QDropEvent,QDragEnterEvent
        w=self.window()
        left=w.pane()
        left.go(self.src)
        w.split()
        right=w.pane()
        right.go(self.dest)
        right.mode(1)
        left.activate()
        grid=left.stack.currentWidget()
        self.wait(lambda:grid.model().index(str(self.file)).isValid())
        index=grid.model().index(str(self.file))
        self.assertTrue(grid.model().flags(index)&Qt.ItemIsDragEnabled)
        self.assertTrue(grid.dragEnabled())
        self.wait(lambda:grid.visualRect(index).width()>0)
        pos=grid.visualRect(index).center()
        with patch("widgets.QDrag") as drag:
            QTest.mousePress(grid.viewport(),Qt.LeftButton,Qt.NoModifier,pos)
            QTest.mouseMove(grid.viewport(),pos+QPoint(30,0),20)
            QTest.mouseMove(grid.viewport(),pos+QPoint(45,0),20)
            QTest.mouseRelease(grid.viewport(),Qt.LeftButton,Qt.NoModifier,pos+QPoint(45,0))
            drag.return_value.exec.assert_called_once()
        view=right.stack.currentWidget()
        self.assertTrue(view.viewport().acceptDrops())
        mime=QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(self.file))])
        for event in (QDragEnterEvent(QPoint(12,12),Qt.CopyAction,mime,Qt.LeftButton,Qt.NoModifier),
                      QDropEvent(QPointF(12,12),Qt.CopyAction,mime,Qt.LeftButton,Qt.NoModifier)):
            self.app.sendEvent(view.viewport(),event)
            self.assertTrue(event.isAccepted())
        self.wait(lambda:w.transfer is None)
        self.assertEqual((self.dest/self.file.name).read_bytes(),self.file.read_bytes())
        self.assertTrue(self.file.exists())

    def test_video(self):
        import shutil,subprocess
        if not all(shutil.which(cmd) for cmd in ("ffmpegthumbnailer","gst-launch-1.0")):
            self.skipTest("Ferramentas de vídeo indisponíveis")
        path=self.src/"Vídeo.avi"
        subprocess.run(["gst-launch-1.0","-q","videotestsrc","num-buffers=10","!","videoconvert","!",
                        "jpegenc","!","avimux","!","filesink","location="+str(path)],check=True,timeout=10)
        path.chmod(0o755)
        w=self.window()
        w.pane().go(self.src)
        self.wait(lambda:bool(w.pane().model.cache))
        icon=next(iter(w.pane().model.cache.values()))
        self.assertTrue(icon and not icon.isNull())

    def test_external_disk(self):
        from disks import DRIVE,BLOCK,ENC,FS,detach
        disk={
            "/usb":{DRIVE:{"ConnectionBus":"usb","CanPowerOff":True}},
            "/one":{BLOCK:{"Drive":"/usb"},FS:{"MountPoints":[b"/media/data\0"]}},
            "/two":{BLOCK:{"Drive":"/usb"},ENC:{"CleartextDevice":"/clear"}},
            "/clear":{BLOCK:{"CryptoBackingDevice":"/two"},FS:{"MountPoints":[b"/media/secret\0"]}}
        }
        events=[]
        def call(path,interface,method):
            events.append((path,method))
            if method=="Unmount":
                disk[path][FS]["MountPoints"]=[]
            if method=="Lock":
                del disk["/clear"]
        with patch("disks.snapshot",return_value=disk):
            detach(None,disk,"/one","poweroff",call)
        self.assertCountEqual(events[:2],[("/clear","Unmount"),("/one","Unmount")])
        self.assertEqual(events[2:],[("/two","Lock"),("/usb","PowerOff")])

    def test_busy_disk_and_system(self):
        from disks import DRIVE,BLOCK,FS,detach
        disk={"/usb":{DRIVE:{"Removable":True,"CanPowerOff":True}},
              "/vol":{BLOCK:{"Drive":"/usb"},FS:{"MountPoints":[b"/\0"]}}}
        call=MagicMock(side_effect=RuntimeError("ocupado"))
        with self.assertRaises(ValueError):
            detach(None,disk,"/vol","poweroff",call)
        call.assert_not_called()
        disk["/vol"][FS]["MountPoints"]=[b"/media/test\0"]
        with self.assertRaises(RuntimeError):
            detach(None,disk,"/vol","poweroff",call)
        call.assert_called_once_with("/vol","Filesystem","Unmount")

    def test_fixed_disks(self):
        from PySide6.QtWidgets import QProgressBar
        w=self.window()
        w.disk_data=[dict(name="SSD",fstype="ext4",mountpoint="/",size="1G",capacity=1000,available=300)]
        w.build_side()
        QTest.qWait(50)
        rect=w.disks.geometry()
        for i in range(12):
            p=self.src/str(i)
            p.mkdir()
            w.toggle_favorite(p)
        QTest.qWait(50)
        self.assertLessEqual(abs(w.disks.y()-rect.y()),1)
        self.assertEqual(w.disks.height(),rect.height())
        self.assertEqual(w.disks.itemWidget(w.disks.item(0)).findChild(QProgressBar).value(),70)
        self.assertEqual(w.preferences.value("favorites",[],type=list),w.favorites)
        w.toggle_favorite(p)
        self.assertNotIn(str(p),w.favorites)

    def test_folder_size(self):
        from details import summarize
        (self.src/"link").symlink_to(self.root)
        self.assertEqual(summarize([self.src]),(5+len(os.fsencode(self.root)),2,0))

    def test_copy_footer(self):
        w=self.window()
        w.start_copy([self.file],self.dest)
        self.assertTrue(w.copy_box.isVisible())
        self.wait(lambda:w.transfer is None)
        self.assertFalse(w.copy_box.isVisible())
        self.assertEqual((self.dest/self.file.name).read_text(),"Atlas")

    def test_disk_assistant(self):
        locked=dict(type="part",fstype="crypto_LUKS",mountpoint=None)
        self.assertEqual(list(volumes([locked])),[locked])
        child=dict(type="crypt",fstype="ext4",mountpoint="/mnt/test")
        self.assertEqual(list(volumes([dict(locked,children=[child])])),[child])
        bus=MagicMock()
        manager,enc,volume=MagicMock(),MagicMock(),MagicMock()
        bus.get_object.side_effect=[manager,enc,volume]
        manager.GetManagedObjects.return_value={"/locked":{SERVICE+".Block":{"Device":b"/dev/example\0"}}}
        enc.Unlock.return_value="/clear"
        volume.Mount.return_value="/mnt/example"
        self.assertEqual(operate(bus,"/dev/example","unlock","dummy"),"/mnt/example")
        self.assertEqual(bus.get_object.call_args.args[-1],"/clear")
        enc.Unlock.assert_called_once()
        volume.Mount.assert_called_once()


if __name__=="__main__":
    unittest.main()
