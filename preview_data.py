"""Comunicação limitada com o leitor. Sem cache em disco."""
from collections import OrderedDict
import json
import os
from pathlib import Path
import signal
import subprocess
import threading
import time

from PySide6.QtGui import QImage

WORKER = str(Path(__file__).resolve().with_name("preview_worker.py"))


def read_preview(path, kind, size, cancel):
    if cancel.is_set():
        return {},QImage()
    # O limite de tamanho do auxiliar também se aplica à saída em memória.
    with os.fdopen(os.memfd_create("silica-preview"),"w+b") as output:
        proc = subprocess.Popen(["/usr/bin/python3","-I","-B",WORKER,str(path),kind,str(size)],
                    stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.DEVNULL,
                    start_new_session=True,cwd="/",env={"HOME":"/nonexistent","LANG":"C.UTF-8",
                    "XDG_CACHE_HOME":"/nonexistent","PATH":"/usr/bin:/bin"})
        deadline = time.monotonic()+4
        while proc.poll() is None:
            if cancel.wait(.025) or time.monotonic() >= deadline:
                try:
                    os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
                return {},QImage()
        if proc.returncode or cancel.is_set():
            return {},QImage()
        output.seek(0)
        try:
            data = json.loads(output.readline(65536))
            if not isinstance(data,dict):
                return {},QImage()
            result = {k:data[k][:4096] for k in ("text","detail") if isinstance(data.get(k),str)}
            if data.get("format") == "AVIF":
                result["format"] = "AVIF"
            if "size" in data:
                w,h = data["size"]
                if type(w)==type(h)==int and 0<w<=size and 0<h<=size:
                    stride,fmt = (4,QImage.Format_RGBA8888) if data.get("alpha") else (3,QImage.Format_RGB888)
                    raw = output.read(w*h*stride)
                    if len(raw)==w*h*stride:
                        return result,QImage(raw,w,h,stride*w,fmt).copy()
            return result,QImage()
        except (ValueError,TypeError,RecursionError):
            return {},QImage()


class ImageCache:
    """LRU por bytes. Guarde apenas pixels e dimensões, nunca trechos de texto."""
    def __init__(self, limit=24 << 20):
        self.limit = limit
        self.used = 0
        self.items = OrderedDict()
        self.lock = threading.Lock()

    def get(self,key):
        with self.lock:
            if key in self.items:
                self.items.move_to_end(key)
                return self.items[key]

    def remove(self,path=None):
        with self.lock:
            for key in list(self.items):
                if path is None or key[0]==path:
                    self.used -= self.items.pop(key)[1].sizeInBytes()

    def put(self,key,data,image,cancel):
        cost = image.sizeInBytes()
        if not cost or cost > self.limit:
            return
        with self.lock:
            if cancel.is_set():
                return
            for old in list(self.items):
                if old[0] == key[0]:
                    self.used -= self.items.pop(old)[1].sizeInBytes()
            metadata = {"detail":data.get("detail","")}
            if data.get("format") == "AVIF":
                metadata["format"] = "AVIF"
            self.items[key] = (metadata,image)
            self.used += cost
            while self.used > self.limit or len(self.items)>96:
                self.used -= self.items.popitem(last=False)[1][1].sizeInBytes()
