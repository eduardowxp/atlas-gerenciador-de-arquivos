"""Decisões locais a uma operação. Não depende da interface."""
import errno
import os
import stat

ERRORS = {
    errno.ENOSPC: "Não há espaço suficiente no destino.",
    errno.EDQUOT: "Não há espaço suficiente no destino.",
    errno.ENODEV: "O dispositivo foi desconectado durante a operação.",
    errno.ENXIO: "O dispositivo foi desconectado durante a operação.",
    errno.ESTALE: "O dispositivo foi desconectado durante a operação.",
    errno.EBUSY: "Este dispositivo está sendo utilizado por outro processo.",
    errno.EROFS: "Este local permite apenas leitura.",
    errno.EFBIG: "O arquivo excede o tamanho máximo permitido pelo sistema de arquivos.",
    errno.EOPNOTSUPP: "Este sistema de arquivos não é compatível com a operação.",
    errno.ENOSYS: "Este sistema de arquivos não é compatível com a operação.",
    errno.EEXIST: "Este nome já está em uso.",
    errno.ENOTEMPTY: "Este nome já está em uso.",
    errno.EXDEV: "Entre volumes, use a cópia segura e confira o resultado antes de remover a origem.",
    errno.ENAMETOOLONG: "O nome é longo demais para este destino.",
}


def explain(error, context="write"):
    if not isinstance(error, OSError):
        return str(error)
    if error.errno in ERRORS:
        return ERRORS[error.errno]
    if isinstance(error, PermissionError):
        return {"folder":"Você não tem permissão para acessar esta pasta.",
                "read":"Não foi possível acessar este arquivo."}.get(context,
                "Você não tem permissão para modificar este arquivo.")
    if isinstance(error, FileNotFoundError):
        return "O arquivo ou a pasta não está mais disponível."
    return ("Não foi possível ler os dados do arquivo." if context in ("read","folder")
            else "Não foi possível gravar os dados no destino.")


def disk_error(text, action):
    low = text.lower()
    for tags, message in [
        (("notauthorizeddismissed","cancelled"), "Autorização cancelada."),
        (("notauthorized","accessdenied","not authorized"), "Esta operação requer privilégios administrativos."),
        (("devicebusy","busy","ocupado"), ERRORS[errno.EBUSY]),
        (("notsupported","unknownfilesystem","unknown filesystem"), ERRORS[errno.EOPNOTSUPP]),
        (("no such device","disconnected","unknownobject"), ERRORS[errno.ENODEV]),
        (("read-only",), ERRORS[errno.EROFS]),
    ]:
        if any(tag in low for tag in tags):
            return message
    if action in ("mount","unlock"):
        return "Não foi possível montar este dispositivo. " + text
    return text or "Não foi possível concluir a operação."


class InvalidMove(ValueError):
    pass


class Cancelled(Exception):
    pass


def identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def available(target, directory=False):
    stem, suffix = (target.name, "") if directory else (target.stem, target.suffix)
    i = 1
    while True:
        label = "cópia" if i == 1 else f"cópia {i}"
        candidate = target.with_name(f"{stem} ({label}){suffix}")
        if not os.path.lexists(candidate):
            return candidate
        i += 1


class Decisions:
    def __init__(self, ask):
        self.ask = ask
        self.rules = {}
        self.skipped = 0

    def choose(self, kind, source, target):
        action = self.rules.get(kind)
        if not action:
            action, repeat = self.ask(kind, source, target)
            if not action or action == "cancel":
                raise Cancelled
            if repeat:
                self.rules[kind] = action
        return action

    def resolve(self, source, target, moving=False):
        origin = source.lstat()
        directory = stat.S_ISDIR(origin.st_mode)
        if directory and target.parent.resolve().is_relative_to(source.resolve()):
            verb = "mover" if moving else "copiar"
            raise InvalidMove(f"Não é possível {verb} uma pasta para dentro de si mesma.")
        try:
            current = target.lstat()
        except FileNotFoundError:
            return target, None
        if os.path.samestat(origin,current):
            kind = "same_move" if moving else "same_copy"
        elif directory and stat.S_ISDIR(current.st_mode):
            kind = "folder"
        elif stat.S_ISREG(origin.st_mode) and stat.S_ISREG(current.st_mode):
            kind = "file"
        else:
            kind = "mixed"
        action = self.choose(kind,source,target)
        if action == "skip":
            self.skipped += 1
            return None, None
        if action == "both":
            return available(target,directory), None
        if (kind,action) not in (("folder","merge"),("file","replace")):
            raise Cancelled
        expected = identity(current)
        check_target(target,expected)
        return target, expected


def check_target(target, expected):
    if identity(target.lstat()) != expected:
        raise ValueError(f"O destino mudou durante a operação. Confira novamente. {target}")


def check_size(size, filesystem):
    if filesystem.lower() in ("fat","vfat","fat32","msdos") and size >= 2**32:
        raise OSError(errno.EFBIG, "FAT32")


def move_items(paths, destination, decisions, publish, moved):
    destination = destination.resolve(strict=True)

    def move(source, parent):
        original = identity(source.lstat())
        parent_id = identity(parent.stat())[:2]
        if original[0] != parent.stat().st_dev:
            raise OSError(errno.EXDEV, "volume")
        target, existing = decisions.resolve(source,parent/source.name,True)
        if not target:
            return
        if identity(parent.stat())[:2] != parent_id:
            raise ValueError("A pasta de destino mudou durante a operação.")
        if identity(source.lstat()) != original:
            raise ValueError(f"A origem mudou durante a operação. {source}")
        if not existing:
            publish(source,target)
        elif stat.S_ISDIR(source.lstat().st_mode):
            for child in list(source.iterdir()):
                if identity(target.lstat())[:2] != existing[:2]:
                    raise ValueError("A pasta de destino mudou durante a operação.")
                move(child,target)
            if any(source.iterdir()):
                return
            source.rmdir()
        else:
            check_target(target,existing)
            os.replace(source,target)
        moved(source,target)

    for path in paths:
        move(path,destination)
