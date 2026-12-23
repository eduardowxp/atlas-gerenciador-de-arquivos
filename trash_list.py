"""GIO helper. Only delete top-level trash entries from a confirmed snapshot."""
import json
import os
import sys
from gi.repository import Gio, GLib


def items():
    root = Gio.File.new_for_uri("trash:///")
    fields = ("standard::name,standard::display-name,standard::type,standard::size,"
              "standard::content-type,trash::orig-path,trash::deletion-date,id::file,time::modified")
    files = root.enumerate_children(fields, Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, None)
    try:
        for entry in files:
            path = entry.get_attribute_byte_string("trash::orig-path")
            yield {"name": entry.get_display_name(),
                   "path": os.fsdecode(path) if path else "",
                   "date": entry.get_attribute_string("trash::deletion-date") or "",
                   "uri": files.get_child(entry).get_uri(),
                   "id": entry.get_attribute_string("id::file"),
                   "modified": entry.get_attribute_uint64("time::modified"),
                   "size": entry.get_size(),
                   "kind": "folder" if entry.get_file_type()==Gio.FileType.DIRECTORY else
                           "link" if entry.get_file_type()==Gio.FileType.SYMBOLIC_LINK else
                           entry.get_content_type() or "application/octet-stream"}
    finally:
        files.close(None)


def process(request, restore=False):
    current = {item["uri"]:item for item in items()}
    if not request or any(current.get(row["uri"]) != row for row in request):
        raise ValueError("A lixeira mudou. Confira os itens novamente.")
    failures = []
    for row in request:
        file = Gio.File.new_for_uri(row["uri"])
        if not file.has_uri_scheme("trash") or not file.get_parent().equal(Gio.File.new_for_uri("trash:///")):
            raise ValueError("Item fora da lixeira.")
        try:
            if not restore:
                file.delete(None)
                continue
            path = row["path"]
            if not os.path.isabs(path) or not os.path.isdir(os.path.dirname(path)):
                failures.append("O local original deste arquivo não existe mais.")
            elif os.path.lexists(path):
                failures.append("Já existe um arquivo com este nome no local original.")
            else:
                # Sem OVERWRITE. O próprio GIO rejeita colisões após a checagem.
                file.move(Gio.File.new_for_path(path), Gio.FileCopyFlags.NOFOLLOW_SYMLINKS,
                          None, None, None)
        except GLib.Error as exc:
            if exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.EXISTS):
                failures.append("Já existe um arquivo com este nome no local original.")
            elif exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.PERMISSION_DENIED):
                failures.append("Você não tem permissão para modificar este arquivo.")
            else:
                failures.append(str(exc))
    if failures:
        summary = ("Alguns itens não puderam ser restaurados." if restore
                   else "Alguns itens não puderam ser excluídos.")
        raise ValueError(f"{summary} {len(failures)} de {len(request)}. " +
                         " ".join(dict.fromkeys(failures)))


if __name__ == "__main__":
    try:
        if sys.argv[1:] in (["erase"], ["restore"]):
            process(json.load(sys.stdin), sys.argv[1] == "restore")
        else:
            print(json.dumps(list(items())))
    except (GLib.Error, ValueError, KeyError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
