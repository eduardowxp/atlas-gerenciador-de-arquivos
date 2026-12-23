import errno, threading, tempfile, unittest, signal, subprocess, sys
from pathlib import Path
from unittest.mock import patch
import transfer

class Integrity(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        env = patch.dict("os.environ", {"XDG_STATE_HOME":str(self.root/"state")})
        env.start()
        self.addCleanup(env.stop)
        self.source=self.root/'arquivo'
        self.data=b'ABC'*3000000
        self.source.write_bytes(self.data)
        self.dest=self.root/'destino'
        self.dest.mkdir()
        self.target=self.dest/self.source.name
        self.target.write_bytes(b'anterior')
        self.stop=threading.Event()

    def run_copy(self,action=lambda:None):
        events=[]
        def emit(kind,value):
            if kind=='progress' and 'progress' not in events:
                action()
            events.append(kind)
        transfer.copy_job([self.source],self.dest,self.stop,emit,lambda *_:('replace',False))
        return events[-1]

    def intact(self):
        self.assertEqual(self.target.read_bytes(),b'anterior')
        self.assertEqual(self.source.read_bytes(),self.data)
        self.assertEqual(list(self.dest.iterdir()),[self.target])

    def test_cancel_mid_copy(self):
        self.assertEqual(self.run_copy(self.stop.set),'cancelled')
        self.intact()

    def test_corrupt_temporary(self):
        def damage():
            with next(self.dest.glob('.copia-segura-*')).open('r+b') as f:
                f.write(b'X')
        self.assertEqual(self.run_copy(damage),'error')
        self.intact()

    def test_source_changed(self):
        self.assertEqual(self.run_copy(lambda:self.source.write_bytes(b'nova')),'error')
        self.assertEqual(self.source.read_bytes(),b'nova')
        self.assertEqual(self.target.read_bytes(),b'anterior')

    def test_target_changed(self):
        self.assertEqual(self.run_copy(lambda:self.target.write_bytes(b'concorrente')),'error')
        self.assertEqual(self.target.read_bytes(),b'concorrente')

    def test_volume_removed(self):
        self.assertEqual(self.run_copy(lambda:self.dest.rename(self.root/'offline')),'error')
        self.assertEqual((self.root/'offline'/'arquivo').read_bytes(),b'anterior')
        self.assertEqual(self.source.read_bytes(),self.data)

    def test_full_or_device_error(self):
        for code in (errno.ENOSPC,errno.ENODEV,errno.EIO):
            with patch('transfer.os.fsync',side_effect=OSError(code,'falha')):
                self.assertEqual(self.run_copy(),'error')
            self.intact()

    def test_crash_retry(self):
        # Processo isolado para não bifurcar uma aplicação Qt com threads.
        child = """
import os, signal, threading, sys
from pathlib import Path
from transfer import copy_job
def interrupt(kind, value):
    if kind == "progress":
        os.kill(os.getpid(), signal.SIGKILL)
copy_job([Path(sys.argv[1])], Path(sys.argv[2]), threading.Event(), interrupt,
         lambda *_: ("replace", False))
"""
        result = subprocess.run([sys.executable, "-B", "-c", child, self.source, self.dest],
                                cwd=Path(transfer.__file__).parent, timeout=15)
        self.assertEqual(result.returncode, -signal.SIGKILL)
        self.assertEqual(len(list(self.dest.glob(".copia-segura-*"))), 1)
        self.assertEqual(self.target.read_bytes(),b'anterior')
        self.assertEqual(self.source.read_bytes(),self.data)
        self.assertEqual(self.run_copy(),'success')
        self.assertEqual(self.target.read_bytes(),self.data)
        self.assertFalse(list(self.dest.glob('.copia-segura-*')),'Temporário órfão após repetir a cópia')

    def test_late_concurrent_write(self):
        exchange=transfer.exchange
        first = True
        def interleave(temp,path):
            nonlocal first
            if first:
                first = False
                path.write_bytes(b'concorrente')
            exchange(temp,path)
        with patch('transfer.exchange',side_effect=interleave):
            outcome=self.run_copy()
        self.assertEqual(outcome,"error")
        self.assertEqual(self.target.read_bytes(),b"concorrente")

    def test_sync_after_publish(self):
        with patch('transfer.sync_directory',side_effect=OSError(errno.EIO,'falha')):
            self.assertEqual(self.run_copy(),'error')
        self.intact()

    def test_new_file_sync_failure(self):
        self.target.unlink()
        with patch("transfer.sync_directory",side_effect=[OSError(errno.EIO,"falha"),None]):
            self.assertEqual(self.run_copy(),"error")
        self.assertFalse(list(self.dest.iterdir()))
        self.assertEqual(self.source.read_bytes(),self.data)

    def test_changed_before_rollback(self):
        def edit(_):
            self.target.write_bytes(b"outra edicao")
            raise OSError(errno.EIO,"falha")
        with patch("transfer.sync_directory",side_effect=edit):
            self.assertEqual(self.run_copy(),"error")
        self.assertEqual(self.target.read_bytes(),b"outra edicao")
        backup, = self.dest.glob(".copia-segura-*")
        self.assertEqual(backup.read_bytes(),b"anterior")

    def test_active_and_unrelated_files(self):
        unrelated = self.dest/".copia-segura-pessoal"
        unrelated.write_bytes(b"pessoal")
        with transfer.staging(self.target) as active:
            active.write(b"em curso")
            active.flush()
            self.assertEqual(self.run_copy(),"error")
            self.assertEqual(Path(active.name).read_bytes(),b"em curso")
        self.assertEqual(self.run_copy(),"success")
        self.assertEqual(unrelated.read_bytes(),b"pessoal")


if __name__=='__main__':
    unittest.main(verbosity=2)
