"""Volumes locais e operações normais do UDisks2 sob a conta do usuário."""
from pathlib import Path
import os
import json
import subprocess
import sys

SERVICE = "org.freedesktop.UDisks2"
ROOT = "/org/freedesktop/UDisks2"


def volumes(nodes):
    for dev in nodes:
        if dev["type"] in ("loop", "zram"):
            continue
        children = dev.get("children", [])
        locked = dev["fstype"] == "crypto_LUKS"
        mount = dev["mountpoint"]
        if (dev["fstype"] and dev["fstype"] not in
                ("swap", "LVM2_member", "linux_raid_member", "zfs_member") and
                not (locked and children) and not (mount or "").startswith(("/boot", "[", "/snap/"))):
            yield dev
        yield from volumes(children)


def scan():
    result = subprocess.check_output(
        ["/usr/bin/lsblk", "-J", "-o", "NAME,PATH,TYPE,FSTYPE,LABEL,MOUNTPOINT,SIZE,MAJ:MIN,UUID"],
        timeout=8)
    return list(volumes(json.loads(result)["blockdevices"]))


BLOCK = SERVICE+".Block"
DRIVE = SERVICE+".Drive"
FS = SERVICE+".Filesystem"
ENC = SERVICE+".Encrypted"


def snapshot(bus):
    return bus.get_object(SERVICE, ROOT).GetManagedObjects(
        dbus_interface="org.freedesktop.DBus.ObjectManager")


def block_path(objects,device):
    return next((key for key, interfaces in objects.items()
                 if BLOCK in interfaces and
                 os.path.realpath(os.fsdecode(bytes(interfaces[BLOCK]["Device"]).rstrip(b"\0")))
                 == os.path.realpath(device)), None)


def backing(objects,path):
    return objects.get(path,{}).get(BLOCK,{}).get("CryptoBackingDevice","/")


def drive_of(objects,path):
    parent = backing(objects,path)
    return objects.get(path if parent=="/" else parent,{}).get(BLOCK,{}).get("Drive","/")


def removable(objects,drive):
    props = objects.get(drive,{}).get(DRIVE,{})
    if not props.get("CanPowerOff") or not (props.get("Removable") or props.get("ConnectionBus")=="usb"):
        return False
    sibling = props.get("SiblingId")
    return not sibling or not any(
        key!=drive and data.get(DRIVE,{}).get("SiblingId")==sibling for key,data in objects.items())


def mounts(objects,path):
    return [os.fsdecode(bytes(mp).rstrip(b"\0")) for mp in
            objects.get(path,{}).get(FS,{}).get("MountPoints",[])]


def protected(mount):
    path = Path(mount)
    return (path == Path("/") or path in Path.home().parents or path == Path.home()
            or any(path == Path(prefix) or Path(prefix) in path.parents
                   for prefix in ("/boot","/usr","/etc","/var","/sys","/proc","/dev","/opt")))


def members(objects,drive):
    return [key for key,data in objects.items() if BLOCK in data and drive_of(objects,key)==drive]


def describe(devices,objects):
    for d in devices:
        path = block_path(objects,d["path"])
        if not path:
            continue
        drive = drive_of(objects,path)
        d["encrypted"] = backing(objects,path)!="/"
        if removable(objects,drive):
            group = members(objects,drive)
            points = [point for key in group for point in mounts(objects,key)]
            if not any(protected(point) for point in points):
                d["power"] = True
                d["points"] = points
                d["drive"] = str(drive)
    return devices


def detach(bus,objects,path,action,call):
    power = action=="poweroff"
    drive = drive_of(objects,path)
    if power and not removable(objects,drive):
        raise ValueError("O sistema não permite desligar este disco com segurança.")
    group = members(objects,drive) if power else [path]
    locks = {backing(objects,key) for key in group} - {"/"}
    if action=="lock" and not locks:
        raise ValueError("O volume desbloqueado não foi identificado.")
    mounted = []
    for key in group:
        if objects[key].get(SERVICE+".Swapspace",{}).get("Active"):
            raise ValueError("O disco está em uso pelo sistema.")
        if power and ENC in objects[key]:
            clear = objects[key][ENC].get("CleartextDevice","/")
            if clear!="/" and (clear not in group or FS not in objects[clear]):
                raise ValueError("Há um volume aberto com estrutura não suportada.")
        for point in mounts(objects,key):
            if protected(point):
                raise ValueError("Um volume do sistema está neste disco.")
            mounted.append((point,key))
    done = set()
    for point,key in sorted(mounted, key=lambda pair:len(Path(pair[0]).parts), reverse=True):
        if key not in done:
            call(key,"Filesystem","Unmount")
            done.add(key)
    if action=="unmount":
        return
    for parent in locks:
        current = snapshot(bus)
        if any(backing(current,key)==parent for key in current):
            call(parent,"Encrypted","Lock")
        current = snapshot(bus)
        if any(backing(current,key)==parent for key in current):
            raise ValueError("O volume ainda está desbloqueado.")
    if power:
        current = snapshot(bus)
        if not removable(current,drive) or any(mounts(current,key) for key in members(current,drive)):
            raise ValueError("Não foi possível confirmar a desmontagem do disco.")
        call(drive,"Drive","PowerOff")


def operate(bus, device, action, secret, identity=None, uuid=None, expected_drive=None):
    objects = snapshot(bus)
    path = block_path(objects, device)
    if not path:
        raise ValueError("O dispositivo não foi encontrado pelo UDisks.")
    block = objects[path][BLOCK]
    if identity is not None:
        number = block["DeviceNumber"]
        if identity != f"{os.major(number)}:{os.minor(number)}" or (uuid and block["IdUUID"]!=uuid):
            raise ValueError("O disco mudou. Atualize e tente novamente.")
    if action=="poweroff" and expected_drive != drive_of(objects,path):
        raise ValueError("O dispositivo mudou. Confira o disco selecionado.")

    def call(target, interface, method, *args):
        obj = bus.get_object(SERVICE, target)
        return getattr(obj, method)(*args, {}, dbus_interface=SERVICE+"."+interface, timeout=120)

    if action in ("unmount","lock","poweroff"):
        detach(bus,objects,path,action,call)
        return ""
    if action == "unlock":
        path = call(path, "Encrypted", "Unlock", secret)
        if not path or path == "/":
            raise ValueError("Não foi possível identificar o volume desbloqueado.")
    return str(call(path, "Filesystem", "Mount"))


if __name__ == "__main__":
    try:
        import dbus
        if sys.argv[1:] == ["list"]:
            devices = scan()
            for device in devices:
                point = device.get("mountpoint")
                if point and os.path.isabs(point):
                    try:
                        fs = os.statvfs(point)
                        device["capacity"] = fs.f_frsize * fs.f_blocks
                        device["available"] = fs.f_frsize * fs.f_bavail
                    except OSError:
                        pass
            try:
                describe(devices,snapshot(dbus.SystemBus()))
            except dbus.DBusException:
                pass
            print(json.dumps(devices))
            sys.exit(0)
        action, device, identity, uuid, drive = sys.argv[1:]
        current = next((d for d in scan() if d["path"] == device and
                        d["maj:min"] == identity and (d["uuid"] or "") == uuid), None)
        if not current or action not in ("unlock", "mount", "unmount", "lock", "poweroff"):
            raise ValueError("A lista de discos mudou. Atualize e tente novamente.")
        if action == "unmount" and current["mountpoint"] in ("/", "/home", "/usr", "/var"):
            raise ValueError("Volume do sistema em uso.")
        secret = sys.stdin.buffer.read().decode() if action == "unlock" else ""
        print(operate(dbus.SystemBus(), device, action, secret, identity, uuid, drive))
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
