"""Leitura estática de um arquivo em processo descartável, sem interface Qt."""
import json
import os
import resource
import stat
import subprocess
import sys


def restrict():
    for key, limit in ((resource.RLIMIT_AS, 384 << 20), (resource.RLIMIT_CPU, 3),
                       (resource.RLIMIT_FSIZE, 4 << 20), (resource.RLIMIT_CORE, 0),
                       (resource.RLIMIT_NOFILE, 48)):
        resource.setrlimit(key, (limit, limit))
    os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:2])
    # Os decodificadores também herdam a proibição de abrir conexões.
    import ctypes as c
    import errno
    lib = c.CDLL("libseccomp.so.2")
    lib.seccomp_init.restype = c.c_void_p
    ctx = c.c_void_p(lib.seccomp_init(0x7fff0000))  # SCMP_ACT_ALLOW
    if not ctx:
        raise RuntimeError
    for name in (b"socket", b"connect", b"ptrace"):
        nr = lib.seccomp_syscall_resolve_name(name)
        if nr >= 0 and lib.seccomp_rule_add(ctx, 0x50000 | errno.EPERM, nr, 0):
            raise RuntimeError
    if lib.seccomp_load(ctx):
        raise RuntimeError
    lib.seccomp_release(ctx)


MAX_PIXELS = 64_000_000
MAX_JPEG_PIXELS = 128_000_000


def is_avif(head):
    if head[4:8] != b"ftyp":
        return False
    end = min(int.from_bytes(head[:4], "big"), len(head))
    return end >= 16 and any(head[i:i+4] in (b"avif", b"avis")
                             for i in range(8, end-3, 4) if i != 12)


def avif_size(path):
    """Consulte a imagem principal antes de pedir a decodificação ao libheif."""
    import ctypes as c

    class Error(c.Structure):
        _fields_ = [("code",c.c_int),("subcode",c.c_int),("message",c.c_char_p)]

    lib = c.CDLL("libheif.so.1")
    ptr = c.c_void_p
    lib.heif_context_alloc.restype = ptr
    lib.heif_context_read_from_file.argtypes = (ptr,c.c_char_p,ptr)
    lib.heif_context_read_from_file.restype = Error
    lib.heif_context_get_primary_image_handle.argtypes = (ptr,c.POINTER(ptr))
    lib.heif_context_get_primary_image_handle.restype = Error
    lib.heif_image_handle_get_width.argtypes = (ptr,)
    lib.heif_image_handle_get_height.argtypes = (ptr,)
    lib.heif_image_handle_release.argtypes = (ptr,)
    lib.heif_image_handle_release.restype = None
    lib.heif_context_free.argtypes = (ptr,)
    lib.heif_context_free.restype = None
    ctx = lib.heif_context_alloc()
    if not ctx:
        raise MemoryError
    handle = ptr()
    try:
        if lib.heif_context_read_from_file(ctx,os.fsencode(path),None).code:
            raise ValueError
        if lib.heif_context_get_primary_image_handle(ctx,c.byref(handle)).code:
            raise ValueError
        return lib.heif_image_handle_get_width(handle),lib.heif_image_handle_get_height(handle)
    finally:
        if handle:
            lib.heif_image_handle_release(handle)
        lib.heif_context_free(ctx)


def avif_thumbnail(path, fd, size):
    from PIL import Image
    if not os.path.isfile("/usr/bin/heif-thumbnailer"):
        return None, "AVIF · instale heif-thumbnailer"
    width,height = avif_size(path)
    if min(width,height) <= 0 or max(width,height) > 65535 or width*height > MAX_PIXELS:
        return None,"Imagem acima do limite"
    # Entrada e saída por descritores. O processo herda seccomp e os limites.
    with os.fdopen(os.memfd_create("atlas-avif"),"w+b") as output:
        out = output.fileno()
        subprocess.run(["/usr/bin/heif-thumbnailer","-s",str(size),path,f"/proc/self/fd/{out}"],
                       pass_fds=(fd,out),timeout=3,check=True,
                       stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL)
        output.seek(0)
        with Image.open(output,formats=("PNG",)) as image:
            if max(image.size) > size:
                raise ValueError
            return image.convert("RGBA"), f"{width} × {height} px"


def raster(stream, kind, size, head):
    from PIL import Image, ImageOps
    from io import BytesIO
    Image.MAX_IMAGE_PIXELS = MAX_JPEG_PIXELS if head.startswith(b"\xff\xd8\xff") else MAX_PIXELS
    fd = stream.fileno()
    path = f"/proc/self/fd/{fd}"
    if kind == "photo" and is_avif(head):
        return avif_thumbnail(path, fd, size)
    if kind == "pdf":
        if not head.startswith(b"%PDF-"):
            return None, ""
        args = ["/usr/bin/pdftoppm","-f","1","-l","1","-singlefile","-scale-to",str(size),"-png",path]
        detail = "Primeira página"
    elif kind == "video":
        # Não entregue listas de reprodução, URLs ou texto ao demultiplexador.
        if not (head[4:8] in (b"ftyp",b"moov",b"mdat") or
                head.startswith((b"\x1aE\xdf\xa3",b"OggS",b"FLV",b"\x00\x00\x01\xba",b"\x30\x26\xb2\x75")) or
                (head.startswith(b"RIFF") and head[8:12]==b"AVI ") or
                (head[0:1]==head[188:189]==b"G") or (head[4:5]==head[196:197]==b"G")):
            return None, ""
        args = ["/usr/bin/ffmpegthumbnailer","-i",path,"-o","-","-s",str(size),"-c","png"]
        detail = "Fotograma"
    else:
        args = None
    stream.seek(0)
    if args:
        raw = subprocess.check_output(args, pass_fds=(fd,), timeout=3, stdin=subprocess.DEVNULL)
        stream = BytesIO(raw)
    with Image.open(stream,formats=("PNG","JPEG","GIF","BMP","WEBP","TIFF")) as im:
        if im.width * im.height > Image.MAX_IMAGE_PIXELS or max(im.size) > 65535:
            return None,"Imagem acima do limite"
        if not args:
            detail = f"{im.width} × {im.height} px"
        if im.format == "JPEG" and im.width * im.height > MAX_PIXELS:
            # Reduza no decodificador antes de alocar o raster inteiro.
            im.draft("RGB", (size, size))
            if im.width * im.height > MAX_PIXELS:
                return None, "Imagem acima do limite"
        im.thumbnail((size,size),Image.Resampling.LANCZOS)
        thumb = ImageOps.exif_transpose(im)
        mode = "RGBA" if "A" in thumb.getbands() or "transparency" in im.info else "RGB"
        return thumb.convert(mode),detail


def describe(stream, kind, size, length):
    head = stream.read(8192)
    stream.seek(0)
    if kind in ("photo","video","pdf"):
        if length > (512 if kind=="video" else 64) << 20:
            return {},None
        image,detail = raster(stream,kind,size,head)
        data = {"detail":detail}
        if image is not None and kind == "photo" and is_avif(head):
            data["format"] = "AVIF"
        return data,image
    if kind in ("text","code","markdown","config","data","script","file"):
        if b"\x00" not in head:
            text = head.decode("utf-8-sig",errors="replace")
            if text.count("\ufffd") <= 2:
                return {"text":text[:4096].expandtabs(4),"detail":"Trecho" if length>4096 else "Texto"},None
    if kind == "music" and length <= 128 << 20:
        import mutagen
        track = mutagen.File(stream)
        if track is not None and hasattr(track.info,"length"):
            m,s = divmod(int(track.info.length),60)
            return {"detail":f"{m}:{s:02} de duração"},None
    if kind in ("archive","document","sheet","slides","book","package") and head.startswith(b"PK\x03\x04") and length <= 32 << 20:
        import zipfile
        with zipfile.ZipFile(stream) as archive:
            entries = archive.infolist()
            # Somente o diretório central. Não extraia nem abra itens internos.
            names = "\n".join(i.filename[:120] for i in entries[:12]) if kind=="archive" else ""
            return {"detail":f"{len(entries)} entradas","text":names},None
    return {},None


def main():
    restrict()
    path,kind,limit = sys.argv[1:]
    size = min(768,int(limit))
    fd = os.open(path,os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd,"rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return
        # Mídia e PDF são apenas decodificados, nunca executados. O bit +x não
        # impede a prévia de um conteúdo inerte válido; scripts, binários e
        # demais tipos seguem sem prévia. A decodificação continua restrita
        # aos formatos e assinaturas aceitos por describe/raster.
        if info.st_mode & 0o111 and kind not in ("photo", "video", "music", "pdf"):
            return
        data,image = describe(stream,kind,size,info.st_size)
        if image:
            data["size"] = image.size
            data["alpha"] = image.mode == "RGBA"
        sys.stdout.buffer.write(json.dumps(data).encode()+b"\n")
        if image:
            sys.stdout.buffer.write(image.tobytes())


if __name__ == "__main__":
    main()
