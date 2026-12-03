"""Read PNG metadata preceding the first image-data chunk."""
import struct
import zlib
from pathlib import Path


def read_png(file: Path) -> tuple[int | None, int | None, dict[str, str]]:
    width = height = None
    texts = {}
    with file.open("rb") as stream:
        if stream.read(8) != b"\x89PNG\r\n\x1a\n":
            return width, height, texts
        while header := stream.read(8):
            if len(header) != 8:
                break
            length, kind = struct.unpack(">I4s", header)
            if kind in (b"IDAT", b"IEND"):
                break
            if kind not in (b"IHDR", b"tEXt", b"zTXt", b"iTXt"):
                stream.seek(length + 4, 1)
                continue
            payload = stream.read(length)
            if len(payload) != length or len(stream.read(4)) != 4:
                break
            if kind == b"IHDR":
                if length == 13:
                    width, height = struct.unpack_from(">II", payload)
                continue
            try:
                key, value = payload.split(b"\0", 1)
                encoding = "latin1"
                if kind == b"zTXt":
                    if value[:1] != b"\0":
                        continue
                    value = zlib.decompress(value[1:])
                elif kind == b"iTXt":
                    if value[:2] not in (b"\0\0", b"\1\0"):
                        continue
                    flag = value[0]
                    _, _, value = value[2:].split(b"\0", 2)
                    if flag:
                        value = zlib.decompress(value)
                    encoding = "utf8"
                texts[key.decode("latin1")] = value.decode(encoding)
            except (ValueError, zlib.error):
                continue
    return width, height, texts
