"""Verifique o lançador com uma instância Qt isolada e uma pasta com espaços."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class Startup(unittest.TestCase):
    def test_launcher_opens_requested_directory(self):
        probe = """
import runpy, sys
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

app = QApplication([])
folder = Path(sys.argv[1])

def inspect():
    for window in app.topLevelWidgets():
        if window.windowTitle() == 'Atlas' and window.isVisible():
            if window.pane().path == folder and 'trash_view' not in sys.modules:
                window.close()
                app.exit(0)
                return
    app.exit(1)

QTimer.singleShot(100, inspect)
runpy.run_path('iniciar.py', run_name='__main__')
"""
        with tempfile.TemporaryDirectory() as home:
            folder = Path(home)/"Minha pasta"
            folder.mkdir()
            env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=home, XDG_DATA_HOME=home,
                       XDG_CACHE_HOME=home, QT_QPA_PLATFORM="offscreen")
            subprocess.run([sys.executable,"-E","-s","-B","-c",probe,str(folder)],
                           cwd=Path(__file__).parent,env=env,timeout=15,check=True)
