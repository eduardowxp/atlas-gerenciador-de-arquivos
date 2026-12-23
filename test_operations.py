import errno
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from operations import Decisions, InvalidMove, check_size, disk_error, explain, move_items
from transfer import copy_job, publish


class Operations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root/"origem"
        self.dest = self.root/"destino"
        self.src.mkdir()
        self.dest.mkdir()
        self.file = self.src/"nota.md"
        self.file.write_text("nova")
        self.old = self.dest/self.file.name
        self.old.write_text("anterior")

    def copy(self, ask, paths=None, target=None):
        events = []
        copy_job(paths or [self.file],target or self.dest,threading.Event(),
                 lambda *e: events.append(e),ask)
        return events[-1][0]

    def test_choices(self):
        for action in ("skip","cancel","both","replace"):
            status = self.copy(lambda *_:(action, False))
            self.assertEqual(status,"cancelled" if action=="cancel" else "success")
            self.assertEqual(self.old.read_text(),"nova" if action=="replace" else "anterior")
        self.assertEqual((self.dest/"nota (cópia).md").read_text(),"nova")
        self.assertEqual(self.file.read_text(),"nova")

    def test_same(self):
        for _ in range(2):
            self.assertEqual(self.copy(lambda *_:("both",False),target=self.src),"success")
        self.assertTrue((self.src/"nota (cópia 2).md").exists())
        ask = Mock(return_value=("skip",False))
        move_items([self.file],self.src,Decisions(ask),publish,Mock())
        self.assertEqual(ask.call_args.args[0],"same_move")
        with self.assertRaises(InvalidMove):
            move_items([self.src],self.src,Decisions(ask),publish,Mock())

    def test_bulk_merge(self):
        folder = self.dest/self.src.name
        folder.mkdir()
        for n in ("um","dois"):
            (self.src/n).touch()
            (folder/n).write_text("anterior")
        ask = Mock(side_effect=[("merge",True),("skip",True)])
        self.assertEqual(self.copy(ask,[self.src]),"success")
        self.assertEqual(ask.call_count,2)
        self.assertEqual((folder/"um").read_text(),"anterior")
        self.assertTrue((folder/"nota.md").exists())
        self.assertEqual(self.copy(lambda *_:("both",False),[self.src]),"success")
        self.assertTrue((self.dest/"origem (cópia)"/"dois").exists())

    def test_move_merge(self):
        folder = self.dest/self.src.name
        folder.mkdir()
        old = folder/self.file.name
        old.write_text("velha")
        ask = Mock(side_effect=[("merge",False),("replace",False)])
        move_items([self.src],self.dest,Decisions(ask),publish,Mock())
        self.assertFalse(self.src.exists())
        self.assertEqual(old.read_text(),"nova")

    def test_failure_keeps_original(self):
        with patch("transfer.os.fsync",side_effect=OSError(errno.ENOSPC,"full")):
            self.assertEqual(self.copy(lambda *_:("replace",False)),"error")
        self.assertEqual(list(self.dest.iterdir()),[self.old])
        self.assertEqual(self.old.read_text(),"anterior")
        def changed(*args):
            self.old.write_text("alterado durante a decisão")
            return "replace",False
        self.assertEqual(self.copy(changed),"error")
        self.assertEqual(self.old.read_text(),"alterado durante a decisão")

    def test_errors(self):
        for number, expected in [(errno.ENOSPC,"espaço"),(errno.EROFS,"leitura"),
                                 (errno.ENODEV,"desconectado"),(errno.ENOTSUP,"compatível")]:
            self.assertIn(expected,explain(OSError(number,"")))
        self.assertIn("ler",explain(OSError(errno.EIO,""),"read"))
        self.assertIn("gravar",explain(OSError(errno.EIO,""),"write"))
        self.assertIn("administrativos",disk_error("UDisks2.Error.NotAuthorized","mount"))
        self.assertIn("processo",disk_error("DeviceBusy","unmount"))
        check_size(2**32-1,"vfat")
        with self.assertRaises(OSError):
            check_size(2**32,"vfat")
        check_size(2**32,"exfat")

    def test_changed_destination(self):
        def replace_mount(*args):
            self.dest.rename(self.root/"anterior")
            self.dest.mkdir()
            return "replace",False
        self.assertEqual(self.copy(replace_mount),"error")
        self.assertFalse(any(self.dest.iterdir()))
        self.assertEqual((self.root/"anterior"/"nota.md").read_text(),"anterior")

    def test_unlike_items_never_replaced(self):
        self.old.rename(self.dest/"original")
        self.old.symlink_to(self.dest/"original")
        ask = Mock(return_value=("both",False))
        self.assertEqual(self.copy(ask),"success")
        self.assertEqual(ask.call_args.args[0],"mixed")
        self.assertTrue(self.old.is_symlink())
        self.assertEqual(self.old.read_text(),"anterior")
        self.assertEqual((self.dest/"nota (cópia).md").read_text(),"nova")
