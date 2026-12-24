"""Testes da camada virtual, leitura e extração segura de compactados."""
import io
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tarfile
import tempfile
import threading
import unittest
from unittest import mock
import zipfile

import archive_extract
import archives
import vfs


class CoreTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        archives.invalidate()
        archives.TEMP.cleanup()
        self.addCleanup(archives.TEMP.cleanup)

    def make_zip(self, name="arquivo.zip", entries=None):
        path = self.root / name
        items = entries.items() if isinstance(entries, dict) else (entries or [])
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for item, data in items:
                if item.endswith("/"):
                    archive.writestr(item, b"")
                else:
                    archive.writestr(item, data)
        return path

    def make_tar(self, path, entries=(), mode="w"):
        with tarfile.open(path, mode) as archive:
            for name, kind, data, link in entries:
                info = tarfile.TarInfo(name)
                if kind == "dir":
                    info.type = tarfile.DIRTYPE
                    archive.addfile(info)
                elif kind == "sym":
                    info.type = tarfile.SYMTYPE
                    info.linkname = link
                    archive.addfile(info)
                elif kind == "fifo":
                    info.type = tarfile.FIFOTYPE
                    archive.addfile(info)
                else:
                    info.size = len(data)
                    archive.addfile(info, io.BytesIO(data))
        return path

    def events(self):
        collected = []

        def emit(key, value):
            collected.append((key, value))
        return collected, emit

    def test_virtual_paths_and_parsing(self):
        source = self.root / "pacote.zip"
        location = vfs.VirtualPath(source, (), ("pasta", "nota.txt"))
        self.assertEqual(location.name, "nota.txt")
        self.assertEqual(location.parent, vfs.VirtualPath(source, (), ("pasta",)))
        self.assertEqual(location.parent.parent, vfs.VirtualPath(source))
        self.assertEqual(str(location), f"{source}!/pasta/nota.txt")
        self.assertEqual(vfs.parse_location(str(location)), location)
        self.assertEqual(vfs.parse_location(str(vfs.VirtualPath(source))), vfs.VirtualPath(source))
        nested = vfs.VirtualPath(source, (("sub", "interno.tar"),), ("x",))
        self.assertEqual(vfs.parse_location(str(nested)), nested)
        self.assertEqual(vfs.parent_location(vfs.VirtualPath(source)),
                         vfs.parent_location(vfs.VirtualPath(source)))
        self.assertEqual(vfs.parent_location(vfs.VirtualPath(source, (), ("a",))),
                         vfs.VirtualPath(source))
        self.assertEqual(vfs.real_directory(location), source.parent)
        with self.assertRaises(ValueError):
            vfs.parse_location(f"{source}!/../fora")
        with self.assertRaises(ValueError):
            location.child("a/b")

    def test_zip_listing_duplicates_unicode_and_protection(self):
        path = self.make_zip(entries=[
            ("pasta/", b""),
            ("pasta/olá ção.txt", b"Atlas " * 100),
            ("dup.txt", b"primeiro"),
            ("dup.txt", b"segundo"),
            ("../fora.txt", b"malicioso"),
            ("/absoluto.txt", b"malicioso"),
            ("C:/windows.txt", b"malicioso"),
            ("a/b/c.txt", b"fim"),
        ])
        self.assertEqual(archives.detect_format(path), "zip")
        self.assertTrue(archives.looks_like_archive(path))
        catalog = archives.scan_archive(path)
        self.assertEqual(catalog.label, "ZIP")
        self.assertEqual(catalog.skipped, 3)
        names = [node.name for node in catalog.listdir()]
        self.assertIn("dup.txt", names)
        self.assertIn("dup (2).txt", names)
        folder = catalog.node(("pasta",))
        self.assertTrue(folder.is_dir)
        self.assertEqual([n.name for n in folder.children.values()], ["olá ção.txt"])
        # Duplicados preservam suas identidades distintas.
        with archives.open_entry_stream(vfs.VirtualPath(path, (), ("dup.txt",))) as stream:
            self.assertEqual(stream.read(), b"primeiro")
        with archives.open_entry_stream(vfs.VirtualPath(path, (), ("dup (2).txt",))) as stream:
            self.assertEqual(stream.read(), b"segundo")
        info = archives.describe(vfs.VirtualPath(path, (), ("pasta", "olá ção.txt")))
        self.assertEqual(info["size"], 600)
        self.assertEqual(info["format"], "ZIP")
        self.assertIsNone(archives.entry_format(vfs.VirtualPath(path, (), ("dup.txt",))))

    def test_tar_variants_links_and_empty_archives(self):
        plain = self.make_tar(self.root / "a.tar", [
            ("vazia", "dir", b"", None),
            ("vazia/texto.txt", "file", b"conteudo", None),
            ("link", "sym", b"", "vazia/texto.txt"),
            ("fifo", "fifo", b"", None),
        ])
        for suffix, mode in ((".tar", "w"), (".tar.gz", "w:gz"),
                             (".tar.xz", "w:xz"), (".tar.bz2", "w:bz2")):
            path = self.root / ("b" + suffix)
            self.make_tar(path, [("dir", "dir", b"", None),
                                 ("dir/f.txt", "file", b"dados", None)], mode=mode)
            expected = {"tar": "TAR", "tar.gz": "TAR.GZ", "tar.xz": "TAR.XZ",
                        "tar.bz2": "TAR.BZ2"}[suffix[1:]]
            catalog = archives.scan_archive(path)
            self.assertEqual(catalog.label, expected)
            with archives.open_entry_stream(vfs.VirtualPath(path, (), ("dir", "f.txt"))) as stream:
                self.assertEqual(stream.read(), b"dados")
        catalog = archives.scan_archive(plain)
        self.assertEqual([(n.name, n.kind) for n in catalog.listdir()],
                         [("vazia", "dir"), ("link", "link"), ("fifo", "special")])
        info = archives.describe(vfs.VirtualPath(plain))
        self.assertEqual(info["name"], "a.tar")
        self.assertIsNone(info["compressed"])
        self.assertEqual(info["files"], 3)
        empty = self.make_zip("vazio.zip")
        self.assertEqual(list(archives.scan_archive(empty).listdir()), [])

    def test_corrupt_truncated_and_extension_mismatch(self):
        bad = self.root / "ruim.zip"
        bad.write_bytes(b"isto nao e um zip")
        with self.assertRaises(archives.CorruptArchive):
            archives.scan_archive(bad)
        good = self.make_zip(entries={"a.txt": b"x" * 5000})
        truncated = self.root / "truncado.zip"
        truncated.write_bytes(good.read_bytes()[:len(good.read_bytes()) // 2])
        with self.assertRaises(archives.CorruptArchive):
            archives.scan_archive(truncated)
        unsupported = self.root / "sem.extensao"
        unsupported.write_bytes(b"texto qualquer")
        with self.assertRaises(archives.UnsupportedArchive):
            archives.scan_archive(unsupported)
        document = self.root / "documento.docx"
        with zipfile.ZipFile(document, "w") as archive:
            archive.writestr("word/document.xml", "<w/>")
        self.assertFalse(archives.looks_like_archive(document))
        self.assertTrue(archives.looks_like_archive(self.make_zip()))

    def test_archive_change_is_detected_and_cache_invalidated(self):
        path = self.make_zip(entries={"a.txt": b"um"})
        first = archives.scan_archive(path)
        self.assertIs(archives.scan_archive(path), first)
        location = vfs.VirtualPath(path, (), ("a.txt",))
        with archives.open_entry_stream(location) as stream:
            self.assertEqual(stream.read(), b"um")
        # Substituição atômica altera a identidade do arquivo.
        replacement = self.make_zip("novo.zip", {"b.txt": b"dois"})
        os.replace(replacement, path)
        second = archives.scan_archive(path)
        self.assertNotEqual(first.identity, second.identity)
        self.assertIsNotNone(second.node(("b.txt",)))
        self.assertIsNone(second.node(("a.txt",)))
        with self.assertRaises(archives.ArchiveGone):
            archives.extract_to_temp(location)
        # Depois da mudança, o catálogo antigo não é reaproveitado.
        self.assertIsNot(second, first)

    def test_limits_entries_ratio_and_scan_bomb(self):
        path = self.make_zip(entries={"zeros.bin": b"\0" * (2 << 20)})
        old_ratio = archives.MAX_COMPRESSION_RATIO
        old_from = archives.RATIO_CHECK_FROM
        old_entry = archives.MAX_ENTRY_BYTES
        old_total = archives.MAX_TOTAL_EXTRACT
        try:
            archives.RATIO_CHECK_FROM = 1024
            archives.MAX_COMPRESSION_RATIO = 10
            dest = self.root / "dest"
            dest.mkdir()
            events, emit = self.events()
            archive_extract.extract_job([vfs.VirtualPath(path)], dest,
                                        threading.Event(), emit, all_contents=True)
            self.assertEqual(events[-1][0], "error")
            self.assertIn("bomba", events[-1][1])
            self.assertEqual(list(dest.iterdir()), [])
            archives.MAX_COMPRESSION_RATIO = old_ratio
            archives.RATIO_CHECK_FROM = old_from
            archives.MAX_ENTRY_BYTES = 1024
            with self.assertRaises(archives.LimitExceeded):
                archives.extract_to_temp(vfs.VirtualPath(path, (), ("zeros.bin",)))
        finally:
            archives.MAX_COMPRESSION_RATIO = old_ratio
            archives.RATIO_CHECK_FROM = old_from
            archives.MAX_ENTRY_BYTES = old_entry
            archives.MAX_TOTAL_EXTRACT = old_total
        # Listagem de TAR comprimido também tem teto de descompressão.
        tar = self.root / "grande.tar.gz"
        with tarfile.open(tar, "w:gz") as archive:
            data = b"x" * (1 << 20)
            info = tarfile.TarInfo("f.txt")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        old_scan = archives.MAX_SCAN_BYTES
        try:
            archives.MAX_SCAN_BYTES = 1024
            archives.invalidate()
            with self.assertRaises(archives.LimitExceeded):
                archives.scan_archive(tar, use_cache=False)
        finally:
            archives.MAX_SCAN_BYTES = old_scan
            archives.invalidate()

    def test_nested_archive_and_cache_cleanup(self):
        inner = self.make_zip("inner.zip", {"dentro/ok.txt": b"seguro"})
        outer = self.root / "outer.zip"
        with zipfile.ZipFile(outer, "w") as archive:
            archive.write(inner, "pasta/inner.zip")
        entry = vfs.VirtualPath(outer, (), ("pasta", "inner.zip"))
        self.assertEqual(archives.entry_format(entry), "zip")
        nested = archives.nested_location(entry)
        self.assertEqual(nested, vfs.VirtualPath(outer, (("pasta", "inner.zip"),), ()))
        target = nested.child("dentro").child("ok.txt")
        with archives.open_entry_stream(target) as stream:
            self.assertEqual(stream.read(), b"seguro")
        materialized = archives.TEMP.path((str(outer), archives.scan_archive(outer).identity,
                                           (("pasta", "inner.zip"),)))
        self.assertIsNotNone(materialized)
        self.assertEqual(materialized.stat().st_mode & 0o777, 0o600)
        self.assertEqual(archives.TEMP.root.stat().st_mode & 0o777, 0o700)
        self.assertEqual(archives.describe(nested)["format"], "ZIP")

    def test_extraction_selection_all_unicode_and_no_links(self):
        path = self.make_zip(entries=[
            ("dir/", b""),
            ("dir/olá.txt", b"conteudo"),
            ("dir/sub/", b""),
            ("dir/sub/mais.txt", b"mais"),
            ("dup.txt", b"1"),
            ("dup.txt", b"2"),
            ("../fora.txt", b"malicioso"),
        ])
        dest = self.root / "destino"
        dest.mkdir()
        events, emit = self.events()
        archive_extract.extract_job([vfs.VirtualPath(path)], dest, threading.Event(),
                                    emit, all_contents=True)
        self.assertEqual(events[-1][0], "success")
        self.assertEqual((dest / "dir" / "olá.txt").read_bytes(), b"conteudo")
        self.assertEqual((dest / "dup.txt").read_bytes(), b"1")
        self.assertEqual((dest / "dup (2).txt").read_bytes(), b"2")
        self.assertFalse((self.root / "fora.txt").exists())
        self.assertTrue((dest / "dir").stat().st_mode & stat.S_IXUSR)
        self.assertEqual((dest / "dir" / "olá.txt").stat().st_mode & 0o777, 0o600)

        selected = self.root / "selecao"
        selected.mkdir()
        archive_extract.extract_job([vfs.VirtualPath(path, (), ("dir", "sub"))],
                                    selected, threading.Event(), lambda *_: None)
        self.assertEqual((selected / "sub" / "mais.txt").read_bytes(), b"mais")
        self.assertFalse((selected / "olá.txt").exists())

        tar = self.make_tar(self.root / "links.tar", [
            ("ok.txt", "file", b"ok", None),
            ("link", "sym", b"", "/etc/passwd"),
            ("fifo", "fifo", b"", None),
        ])
        links_dest = self.root / "links"
        links_dest.mkdir()
        events, emit = self.events()
        archive_extract.extract_job([vfs.VirtualPath(tar)], links_dest,
                                    threading.Event(), emit, all_contents=True)
        self.assertEqual(events[-1][0], "success")
        self.assertIn("2 link", events[-1][1])
        self.assertEqual([p.name for p in links_dest.iterdir()], ["ok.txt"])
        self.assertEqual((links_dest / "ok.txt").read_bytes(), b"ok")

    def test_conflicts_skip_keep_both_replace_and_cancel(self):
        path = self.make_zip(entries={"a.txt": b"novo"})
        dest = self.root / "dest"
        dest.mkdir()
        (dest / "a.txt").write_text("antigo")
        location = vfs.VirtualPath(path, (), ("a.txt",))

        archive_extract.extract_job([location], dest, threading.Event(),
                                    lambda *_: None, ask=lambda *a: ("skip", False))
        self.assertEqual((dest / "a.txt").read_text(), "antigo")
        archive_extract.extract_job([location], dest, threading.Event(),
                                    lambda *_: None, ask=lambda *a: ("both", False))
        self.assertEqual((dest / "a (cópia).txt").read_text(), "novo")
        archive_extract.extract_job([location], dest, threading.Event(),
                                    lambda *_: None, ask=lambda *a: ("replace", False))
        self.assertEqual((dest / "a.txt").read_text(), "novo")
        events, emit = self.events()
        archive_extract.extract_job([location], dest, threading.Event(), emit,
                                    ask=lambda *a: ("cancel", False))
        self.assertEqual(events[-1][0], "cancelled")

    def test_extraction_cancel_and_permissions(self):
        path = self.make_zip(entries={"grande.bin": b"x" * (3 << 20)})
        dest = self.root / "dest"
        dest.mkdir()
        stop = threading.Event()
        events, emit = self.events()
        original = archive_extract._Extraction.progress

        def stop_soon(self, force=False):
            if not force:
                stop.set()
            original(self, force)
        archive_extract._Extraction.progress = stop_soon
        try:
            archive_extract.extract_job([vfs.VirtualPath(path)], dest, stop, emit,
                                        all_contents=True)
        finally:
            archive_extract._Extraction.progress = original
        self.assertEqual(events[-1][0], "cancelled")
        self.assertEqual(list(dest.iterdir()), [])
        # Destino sem permissão de escrita.
        locked = self.root / "travado"
        locked.mkdir(mode=0o500)
        self.addCleanup(lambda: locked.chmod(0o700))
        events, emit = self.events()
        archive_extract.extract_job([vfs.VirtualPath(path)], locked,
                                    threading.Event(), emit, all_contents=True)
        self.assertEqual(events[-1][0], "error")

    def test_archive_changed_during_extraction_and_symlink_defense(self):
        path = self.make_zip("fonte.zip", {
            "grande.bin": b"x" * (1 << 20),
            "sub/fora.txt": b"malicioso",
        })
        dest = self.root / "dest"
        dest.mkdir()
        events, emit = self.events()
        replaced = []
        original = archive_extract._Extraction.progress
        case = self

        def replace_during(self, force=False):
            if not force and not replaced:
                replacement = case.make_zip("troca.zip", {"outro.txt": b"novo"})
                os.replace(replacement, path)
                replaced.append(True)
            original(self, force)
        archive_extract._Extraction.progress = replace_during
        try:
            archive_extract.extract_job([vfs.VirtualPath(path)], dest,
                                        threading.Event(), emit, all_contents=True)
        finally:
            archive_extract._Extraction.progress = original
        self.assertTrue(replaced)
        self.assertEqual(events[-1][0], "error")
        self.assertIn("mudou", events[-1][1])
        self.assertEqual([p for p in dest.rglob("*") if p.is_file()], [])

        # Links no destino nunca podem desviar a extração para fora da pasta.
        archive = self.make_zip("links.zip", {
            "sub/fora.txt": b"nao escrever",
            "alvo.txt": b"tambem nao",
        })
        outside = self.root / "fora"
        outside.mkdir()
        (outside / "segredo.txt").write_text("original")
        safe = self.root / "seguro"
        safe.mkdir()
        (safe / "sub").symlink_to(outside, target_is_directory=True)
        (safe / "alvo.txt").symlink_to(outside / "segredo.txt")
        events, emit = self.events()
        archive_extract.extract_job([vfs.VirtualPath(archive)], safe,
                                    threading.Event(), emit, all_contents=True)
        self.assertEqual(events[-1][0], "success")
        self.assertEqual((outside / "segredo.txt").read_text(), "original")
        self.assertEqual(sorted(p.name for p in outside.iterdir()), ["segredo.txt"])
        self.assertFalse((safe / "sub" / "fora.txt").exists())
        self.assertFalse((safe / "alvo (cópia).txt").exists())

    def test_missing_dependency_and_seven_zip(self):
        old = archives._LIBARCHIVE, archives._LIBARCHIVE_ERROR
        archives._LIBARCHIVE = None
        archives._LIBARCHIVE_ERROR = None
        try:
            with mock.patch("archives.ctypes.util.find_library", return_value=None), \
                    mock.patch("archives.ctypes.CDLL", side_effect=OSError):
                with self.assertRaises(archives.MissingDependency):
                    archives._library()
        finally:
            archives._LIBARCHIVE, archives._LIBARCHIVE_ERROR = old
        if not shutil.which("7z"):
            self.skipTest("7z não está disponível para gerar a amostra")
        folder = self.root / "origem"
        folder.mkdir()
        (folder / "f.txt").write_text("sete")
        (folder / "sub").mkdir()
        (folder / "sub" / "g.txt").write_text("g")
        path = self.root / "amostra.7z"
        result = subprocess.run(["7z", "a", "-y", str(path), "f.txt", "sub"],
                                cwd=folder, capture_output=True, text=True)
        if result.returncode:
            self.skipTest("7z não conseguiu criar a amostra")
        self.assertEqual(archives.detect_format(path), "7z")
        catalog = archives.scan_archive(path)
        self.assertEqual(catalog.label, "7Z")
        location = vfs.VirtualPath(path, (), ("f.txt",))
        with archives.open_entry_stream(location) as stream:
            self.assertEqual(stream.read(), b"sete")
        self.assertEqual(archives.describe(location)["format"], "7Z")
        dest = self.root / "dest"
        dest.mkdir()
        events, emit = self.events()
        archive_extract.extract_job([vfs.VirtualPath(path)], dest,
                                    threading.Event(), emit, all_contents=True)
        self.assertEqual(events[-1][0], "success")
        self.assertEqual((dest / "sub" / "g.txt").read_text(), "g")


if __name__ == "__main__":
    unittest.main()
