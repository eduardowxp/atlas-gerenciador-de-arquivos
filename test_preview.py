import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QSettings
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSpinBox
from atlas import Atlas, application
from preview_data import ImageCache, read_preview
from silica_preview import placement


class PreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = application()
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.settings = QSettings(str(self.root/"test.ini"), QSettings.IniFormat)
        self.settings.setValue("previews",False)
        config = patch("silica4.QSettings",return_value=self.settings)
        config.start()
        self.addCleanup(config.stop)
        self.folder = self.root/"exemplos"
        self.folder.mkdir()
        self.txt = self.folder/"nota.txt"
        self.txt.write_text("<b>texto simples</b>")
        self.pic = self.folder/"foto.png"
        self.image = QImage(140,100,QImage.Format_RGB32)
        self.image.fill(Qt.red)
        self.image.save(str(self.pic))
        self.w = Atlas(self.folder,False)
        self.addCleanup(self.w.close)
        self.w.resize(750,520)
        self.w.show()
        self.ctrl = self.w.silica_preview
        self.popup = self.ctrl.popup
        self.pane = self.w.pane()
        self.view = self.pane.stack.currentWidget()
        self.view.setFocus()
        self.wait(lambda:self.view.model().rowCount(self.view.rootIndex())==2)
        self.wait(lambda:not self.ctrl.paused.isActive())

    def wait(self,predicate):
        limit=time.monotonic()+5
        while time.monotonic()<limit:
            QTest.qWait(15)
            if predicate():
                return
        self.fail("Tempo de espera esgotado")

    def point(self,path):
        return self.view.visualRect(self.view.model().index(str(path))).center()

    def hover(self,path):
        viewport = self.view.viewport()
        QTest.mouseMove(viewport,QPoint(5,viewport.height()-12))
        QTest.mouseMove(viewport,self.point(path))

    def test_hover_click_and_escape(self):
        self.assertEqual(self.ctrl.delay,200)
        self.hover(self.txt)
        QTest.qWait(80)
        self.assertFalse(self.popup.isVisible())
        self.wait(lambda:self.popup.content.text().startswith("<b>"))
        self.assertEqual(self.popup.content.textFormat(),Qt.PlainText)
        self.assertIs(self.app.focusWidget(),self.view)
        self.assertTrue(self.popup.windowFlags() & Qt.WindowTransparentForInput)
        self.assertTrue(self.popup.width()<=328 and self.popup.height()<=272)
        QTest.mouseClick(self.view.viewport(),Qt.LeftButton,pos=self.point(self.txt))
        self.assertFalse(self.popup.isVisible())
        self.assertEqual(self.pane.selection(),[self.txt])
        QTest.keyClick(self.view,Qt.Key_Space)
        self.wait(self.popup.isVisible)
        self.assertTrue(self.ctrl.expanded)
        self.assertTrue(self.popup.width()<=720 and self.popup.height()<=540)
        QTest.keyClick(self.view,Qt.Key_Escape)
        self.assertFalse(self.popup.isVisible())

    def test_motion_switch_and_thumbnail(self):
        from PySide6.QtGui import QIcon, QPixmap
        info = self.view.model().fileInfo(self.view.model().index(str(self.pic)))
        key = (info.absoluteFilePath(),info.size(),info.lastModified().toMSecsSinceEpoch(),
               info.metadataChangeTime().toMSecsSinceEpoch())
        self.view.model().cache[key] = QIcon(QPixmap.fromImage(self.image))
        release = threading.Event()
        def decode(path,kind,size,token):
            release.wait(3)
            return {"detail":"140 × 100 px"},self.image
        viewport = self.view.viewport()
        self.hover(self.txt)
        QTest.qWait(120)
        QTest.mouseMove(viewport,self.point(self.txt)+QPoint(12,0))
        QTest.qWait(100)
        self.assertFalse(self.popup.isVisible())
        self.wait(lambda:bool(self.popup.content.text()))
        self.assertEqual(self.popup.fade.duration(),80)
        with patch("silica_preview.read_preview",side_effect=decode):
            try:
                QTest.mouseMove(viewport,self.point(self.pic))
                self.assertEqual(self.ctrl.timer.interval(),80)
                self.assertTrue(self.popup.isVisible())
                self.wait(lambda:self.popup.title.text()==self.pic.name)
                pixels = self.popup.content.pixmap().toImage()
                self.assertEqual(pixels.pixelColor(10,10).name(),"#ff0000")
            finally:
                release.set()
            self.wait(lambda:"px" in self.popup.detail.text())
            self.assertIs(self.popup,self.ctrl.popup)

    def test_list_cache_and_change(self):
        self.pane.mode(1)
        self.view=self.pane.stack.currentWidget()
        self.view.setFocus()
        self.view.setCurrentIndex(self.view.model().index(str(self.pic)))
        with patch("silica_preview.read_preview",wraps=read_preview) as reader:
            for _ in range(2):
                QTest.keyClick(self.view,Qt.Key_Space)
                self.wait(lambda:"px" in self.popup.detail.text())
                self.assertTrue(self.ctrl.cache.used>0)
                QTest.keyClick(self.view,Qt.Key_Space)
                self.assertFalse(self.popup.isVisible())
            self.assertEqual(reader.call_count,1)
            QTest.keyClick(self.view,Qt.Key_Space)
            self.wait(self.popup.isVisible)
            self.image.fill(Qt.blue)
            self.image.save(str(self.pic))
            self.wait(lambda:not self.popup.isVisible())
            self.assertEqual(self.ctrl.cache.used,0)
            QTest.keyClick(self.view,Qt.Key_Space)
            self.wait(lambda:"px" in self.popup.detail.text())
            self.assertEqual(reader.call_count,2)
            self.w.purge_previews()
            self.assertFalse(self.popup.isVisible())
            self.assertEqual(self.ctrl.cache.used,0)

    def test_cancel_and_scroll(self):
        self.ctrl.delay=200
        started=threading.Event()
        stopped=threading.Event()
        def read(path,kind,size,token):
            started.set()
            if token.wait(2):
                stopped.set()
            return {"text":"antigo"},QImage()
        with patch("silica_preview.read_preview",side_effect=read):
            self.hover(self.txt)
            self.wait(started.is_set)
            self.hover(self.pic)
            self.wait(stopped.is_set)
            self.view.verticalScrollBar().sliderPressed.emit()
            self.assertIsNone(self.ctrl.path)
            self.assertFalse(self.popup.isVisible())
        self.ctrl.enabled=False
        self.hover(self.txt)
        self.assertFalse(self.ctrl.timer.isActive())

    def test_limits(self):
        cache = ImageCache(self.image.sizeInBytes())
        for n in range(3):
            cache.put((n,),{},self.image,threading.Event())
        self.assertIsNone(cache.get((1,)))
        self.assertIsNotNone(cache.get((2,)))
        self.assertLessEqual(cache.used,cache.limit)
        area=QRect(-900,60,480,320)
        for pos in (area.topLeft(),area.bottomRight()):
            for expanded in (True,False):
                self.assertTrue(area.contains(placement(area,pos,QSize(720,540),expanded)))

    def test_static_only(self):
        marker=self.root/"executado"
        self.txt.write_text("#!/bin/sh\ntouch "+str(marker))
        self.txt.chmod(0o700)
        self.assertEqual(read_preview(self.txt,"script",300,threading.Event())[0],{})
        self.assertFalse(marker.exists())
        # Imagem válida com bit de execução ainda gera miniatura.
        self.pic.chmod(0o755)
        data,image = read_preview(self.pic,"photo",300,threading.Event())
        self.assertFalse(image.isNull())
        self.assertIn("px",data.get("detail",""))
        # Conteúdo executável disfarçado de imagem continua sem miniatura.
        fake=self.folder/"falso.jpg"
        fake.write_bytes(b"\x7fELF\x02\x01\x01"+b"\0"*128)
        fake.chmod(0o755)
        self.assertTrue(read_preview(fake,"photo",300,threading.Event())[1].isNull())
        disguised=self.folder/"script.png"
        disguised.write_text("#!/bin/sh\ntouch "+str(marker))
        disguised.chmod(0o755)
        self.assertTrue(read_preview(disguised,"photo",300,threading.Event())[1].isNull())
        self.assertFalse(marker.exists())
        self.pic.write_bytes(b"not an image")
        self.assertTrue(read_preview(self.pic,"photo",300,threading.Event())[1].isNull())
        with self.pic.open("wb") as f:
            f.truncate(70<<20)
        self.assertTrue(read_preview(self.pic,"photo",300,threading.Event())[1].isNull())
        archive=self.root/"teste.zip"
        with zipfile.ZipFile(archive,"w") as z:
            z.writestr("../executado","dados")
        data,_ = read_preview(archive,"archive",300,threading.Event())
        self.assertEqual(data["text"],"../executado")
        self.assertFalse(marker.exists())

    def test_avif_thumbnail(self):
        import base64
        from artwork import PREVIEWS
        self.assertIn("avif", PREVIEWS)
        if not Path("/usr/bin/heif-thumbnailer").exists():
            self.skipTest("heif-thumbnailer indisponível")
        # Imagem de teste 64 × 48, cor sólida gerada localmente com libheif.
        payload = base64.b64decode(
            b"AAAAHGZ0eXBhdmlmAAAAAG1pZjFhdmlmbWlhZgAAANZtZXRhAAAAAAAAACFoZGxyAAAAAAAA"
            b"AABwaWN0AAAAAAAAAAAAAAAAAAAAAA5waXRtAAAAAAABAAAAImlsb2MAAAAAREAAAQABAAAA"
            b"AAD6AAEAAAAAAAAAJwAAACNpaW5mAAAAAAABAAAAFWluZmUCAAAAAAEAAGF2MDEAAAAAVmlw"
            b"cnAAAAA4aXBjbwAAAAxhdjFDgQAMAAAAABRpc3BlAAAAAAAAAEAAAAAwAAAAEHBpeGkAAAAA"
            b"AwgICAAAABZpcG1hAAAAAAAAAAEAAQOBAgMAAAAvbWRhdBIACgkYFX+9ggIaDQgyGBgACiii"
            b"hAC023sVZU1Hc6FQvmkpIBequA=="
        )
        for name in ("foto.avif", "renomeada.jpg"):
            path = self.folder/name
            path.write_bytes(payload)
            path.chmod(0o755)
            data, image = read_preview(path,"photo",144,threading.Event())
            self.assertEqual(image.size(), QSize(64,48))
            self.assertEqual(data["detail"], "64 × 48 px")
            self.assertEqual(data["format"], "AVIF")
        path.write_bytes(payload[:24])
        self.assertTrue(read_preview(path,"photo",144,threading.Event())[1].isNull())

    def test_jpeg_reduced_during_decode(self):
        import subprocess
        path = self.folder/"80mp.jpg"
        subprocess.run(["/usr/bin/python3","-I","-c",
                        "from PIL import Image; import sys; "
                        "Image.new('L',(10000,8000),127).save(sys.argv[1])",
                        str(path)],check=True,timeout=10)
        data, image = read_preview(path,"photo",768,threading.Event())
        self.assertEqual(data["detail"],"10000 × 8000 px")
        self.assertEqual(image.width(),768)

    def test_large_png(self):
        import struct, zlib
        def chunk(kind, body):
            return (struct.pack(">I", len(body))+kind+body+
                    struct.pack(">I", zlib.crc32(kind+body)))
        def png(width,height):
            header = struct.pack(">IIBBBBB",width,height,8,0,0,0,0)
            block = bytes(width+1)
            encoder = zlib.compressobj(1)
            payload = b"".join(encoder.compress(block) for _ in range(height))
            return (b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",header)+
                    chunk(b"IDAT",payload+encoder.flush())+chunk(b"IEND",b""))
        self.pic.write_bytes(png(8192,4096))
        data, image = read_preview(self.pic,"photo",768,threading.Event())
        self.assertEqual(data["detail"],"8192 × 4096 px")
        self.assertEqual(image.size(),QSize(768,384))
        self.pic.write_bytes(png(8192,8192))
        data, image = read_preview(self.pic,"photo",144,threading.Event())
        self.assertTrue(image.isNull())
        self.assertIn("limite",data["detail"])

    def test_executable_bit_video_preview(self):
        import shutil, subprocess
        if not all(shutil.which(cmd) for cmd in ("ffmpegthumbnailer","gst-launch-1.0")):
            self.skipTest("Ferramentas de vídeo indisponíveis")
        path = self.folder/"gravação.mp4"
        subprocess.run(["gst-launch-1.0","-q","videotestsrc","num-buffers=10","!","videoconvert","!",
                        "jpegenc","!","avimux","!","filesink","location="+str(path)],check=True,timeout=10)
        path.chmod(0o755)
        data,image = read_preview(path,"video",300,threading.Event())
        self.assertFalse(image.isNull())
        self.assertEqual(data.get("detail"),"Fotograma")
        # Binário disfarçado de vídeo, mesmo com +x, não chega ao decodificador.
        fake = self.folder/"falso.mp4"
        fake.write_bytes(b"\x7fELF\x02\x01\x01"+b"\0"*128)
        fake.chmod(0o755)
        self.assertTrue(read_preview(fake,"video",300,threading.Event())[1].isNull())

    def test_executable_bit_image_preview(self):
        self.pic.chmod(0o755)
        self.hover(self.pic)
        self.wait(lambda: self.popup.isVisible()
                  and "px" in self.popup.detail.text())
        pixels = self.popup.content.pixmap().toImage()
        self.assertEqual(pixels.pixelColor(10,10).name(), "#ff0000")
        QTest.keyClick(self.view,Qt.Key_Escape)
        self.txt.chmod(0o755)
        self.hover(self.txt)
        self.wait(lambda: self.popup.isVisible()
                  and "Executável" in self.popup.detail.text())

    def test_typeahead_uses_space_and_escape_before_preview(self):
        self.view.setFocus()
        QTest.keyClicks(self.view, "nota")
        self.assertTrue(self.pane.typeahead.active)
        self.assertEqual(self.pane.selection(), [self.txt])
        self.assertFalse(self.popup.isVisible())
        QTest.keyClick(self.view, Qt.Key_Space)
        self.assertEqual(self.pane.typeahead.query, "nota ")
        self.assertTrue(self.pane.typeahead.active)
        self.assertFalse(self.popup.isVisible())
        QTest.keyClick(self.view, Qt.Key_Escape)
        self.assertFalse(self.pane.typeahead.active)
        self.assertEqual(self.pane.selection(), [])
        self.assertFalse(self.popup.isVisible())

    def test_preferences(self):
        from PySide6.QtCore import QTimer
        from silica4 import Switch
        def change():
            dialog=QApplication.activeModalWidget()
            dialog.findChild(QSpinBox).setValue(900)
            dialog.findChild(Switch).click()
            dialog.accept()
        QTimer.singleShot(25,change)
        self.ctrl.configure()
        self.assertFalse(self.ctrl.enabled)
        self.assertEqual(self.settings.value("preview/delay"),900)
