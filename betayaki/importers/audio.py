"""Read duration and text metadata from FLAC, Ogg, MP3 and WAV."""
import struct
import sys
from pathlib import Path

_MAX_TAG = 64 * 1024 * 1024
_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}
_MPEG1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_MPEG2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)


def _comments(data, tags):
    if len(data) < 4:
        return
    pos = 4 + struct.unpack_from("<I", data)[0]
    if pos + 4 > len(data):
        return
    count, = struct.unpack_from("<I", data, pos)
    pos += 4
    for _ in range(count):
        if pos + 4 > len(data):
            break
        length, = struct.unpack_from("<I", data, pos)
        pos += 4
        if pos + length > len(data):
            break
        key, sep, value = data[pos:pos + length].partition(b"=")
        if sep:
            tags.setdefault(key.decode("ascii", "replace").lower(), value.decode("utf8", "replace"))
        pos += length


def _flac(stream, size, tags):
    duration = None
    for index in range(128):
        header = stream.read(4)
        if len(header) != 4 or (index and header == b"\0\0\0\0"):
            break
        kind = header[0] & 127
        length = int.from_bytes(header[1:], "big")
        end = stream.tell() + length
        if end > size:
            break
        if kind == 0 and length >= 18:
            packed = int.from_bytes(stream.read(18)[10:], "big")
            rate = packed >> 44
            samples = packed & ((1 << 36) - 1)
            if rate and samples:
                duration = samples / rate
        elif kind == 4:
            _comments(stream.read(length), tags)
        stream.seek(end)
        if header[0] & 128:
            break
    return duration


def _packets(stream):
    serial = None
    packet = bytearray()
    while len(header := stream.read(27)) == 27 and header[:4] == b"OggS":
        lacing = stream.read(header[26])
        length = sum(lacing)
        body = stream.read(length)
        if len(lacing) != header[26] or len(body) != length:
            return
        if serial is None:
            serial = header[14:18]
        if header[14:18] != serial:
            continue
        pos = 0
        for n in lacing:
            packet.extend(body[pos:pos + n])
            pos += n
            if len(packet) > _MAX_TAG:
                return
            if n < 255:
                yield serial, packet
                packet = bytearray()


def _ogg(stream, size, tags):
    packets = _packets(stream)
    serial, head = next(packets, (None, b""))
    skip = 0
    if head.startswith(b"OpusHead"):
        skip, = struct.unpack_from("<H", head, 10)
        rate, prefix = 48000, b"OpusTags"
    elif head.startswith(b"\x01vorbis"):
        rate, = struct.unpack_from("<I", head, 12)
        prefix = b"\x03vorbis"
    else:
        return None
    _, comment = next(packets, (None, b""))
    if comment.startswith(prefix):
        _comments(comment[len(prefix):], tags)
    stream.seek(max(0, size - 131072))
    tail = stream.read(131072)
    pos = len(tail)
    while (pos := tail.rfind(b"OggS", 0, pos)) >= 0:
        if len(tail) >= pos + 27 and tail[pos + 14:pos + 18] == serial:
            granule, = struct.unpack_from("<q", tail, pos + 6)
            if granule >= 0:
                return (granule - skip) / rate if rate and granule > skip else None


def _synchsafe(raw):
    return raw[0] << 21 | raw[1] << 14 | raw[2] << 7 | raw[3]


def _id3(stream, limit, tags):
    start = stream.tell()
    header = stream.read(10)
    if len(header) != 10 or header[:3] != b"ID3" or max(header[6:]) > 127:
        stream.seek(start)
        return
    version, flags = header[3], header[5]
    length = _synchsafe(header[6:])
    end = stream.tell() + length
    if end <= limit and version in (3, 4) and length <= _MAX_TAG:
        body = stream.read(length)
        if version == 3 and flags & 128:
            body = body.replace(b"\xff\0", b"\xff")
        pos = 0
        if flags & 64 and len(body) >= 4:
            pos = _synchsafe(body[:4]) if version == 4 else 4 + int.from_bytes(body[:4], "big")
        while pos + 10 <= len(body) and body[pos]:
            name = body[pos:pos + 4]
            raw = body[pos + 4:pos + 8]
            n = _synchsafe(raw) if version == 4 else int.from_bytes(raw, "big")
            frame_flags = body[pos + 9]
            unsupported = frame_flags & (0x4d if version == 4 else 0xe0)
            if version == 4 and frame_flags & 2 and not flags & 128:
                unsupported = True
            pos += 10
            if pos + n > len(body):
                break
            frame = body[pos:pos + n]
            pos += n
            if name != b"TXXX" or unsupported or not frame or frame[0] > 3:
                continue
            if version == 4 and flags & 128:
                # ID3v2.4 frame sizes include the inserted bytes.
                frame = frame.replace(b"\xff\0", b"\xff")
            codec = ("latin1", "utf-16", "utf-16-be", "utf8")[frame[0]]
            width = 2 if frame[0] in (1, 2) else 1
            for i in range(1, len(frame), width):
                if frame[i:i + width] == bytes(width):
                    key = frame[1:i].decode(codec, "replace").strip().lower()
                    if key:
                        tags.setdefault(key, frame[i + width:].decode(codec, "replace").rstrip("\0"))
                    break
    stream.seek(min(limit, end + (10 if version == 4 and flags & 16 else 0)))


def _frame(block, pos):
    if pos + 4 > len(block) or block[pos] != 255:
        return None
    flags, rates = block[pos + 1:pos + 3]
    version = flags >> 3 & 3
    bitrate, rate = rates >> 4, rates >> 2 & 3
    if flags & 0xe6 != 0xe2 or version == 1 or bitrate in (0, 15) or rate == 3:
        return None
    kbps = (_MPEG1 if version == 3 else _MPEG2)[bitrate]
    return version, _RATES[version][rate], kbps


def _mp3(stream, size):
    start = stream.tell()
    # Include room to validate the next header for a sync near the search limit.
    block = stream.read(65536 + 1441 + 4)
    for pos in range(min(65536, len(block))):
        frame = _frame(block, pos)
        if frame is None:
            continue
        version, sample_rate, kbps = frame
        padding = block[pos + 2] >> 1 & 1
        length = (144000 if version == 3 else 72000) * kbps // sample_rate + padding
        following = _frame(block, pos + length)
        if following is None or following[:2] != frame[:2]:
            continue
        channel = block[pos + 3]
        mono = channel >> 6 == 3
        side = (17 if mono else 32) if version == 3 else (9 if mono else 17)
        crc_size = 0 if block[pos + 1] & 1 else 2
        info = pos + 4 + crc_size + side
        if (info + 12 <= len(block) and block[info:info + 4] in (b"Xing", b"Info")
                and block[info + 7] & 1):
            frames = int.from_bytes(block[info + 8:info + 12], "big")
            if frames:
                return frames * (1152 if version == 3 else 576) / sample_rate
        return (size - start - pos) * 8 / (kbps * 1000)


def _wav(stream, size, tags):
    byte_rate = data_size = None
    for _ in range(256):
        if stream.tell() + 8 > size:
            break
        header = stream.read(8)
        if len(header) != 8:
            break
        name, length = struct.unpack("<4sI", header)
        if byte_rate is not None and data_size is not None and not all(32 <= c <= 126 for c in name):
            break
        start = stream.tell()
        if name == b"data" and (not length or length > size - start):
            length = size - start
        end = start + length
        if end > size:
            break
        if name == b"fmt " and length >= 12:
            byte_rate, = struct.unpack_from("<I", stream.read(12), 8)
        elif name == b"data":
            data_size = length
        elif name.lower() == b"id3 ":
            _id3(stream, end, tags)
        elif name == b"LIST" and length <= _MAX_TAG:
            body = stream.read(length)
            pos = 4
            while body[:4] == b"INFO" and pos + 8 <= len(body):
                key, n = struct.unpack_from("<4sI", body, pos)
                pos += 8
                if pos + n > len(body):
                    break
                value = body[pos:pos + n].split(b"\0", 1)[0]
                tags.setdefault(key.decode("ascii", "replace").lower(), value.decode("utf8", "replace"))
                pos += n + (n & 1)
        stream.seek(min(size, end + (length & 1)))
    return data_size / byte_rate if byte_rate and data_size is not None else None


def read_audio(file: Path) -> tuple[float | None, dict[str, str]]:
    """Return duration in seconds and lower-cased text tags, tolerating damaged files."""
    tags = {}
    try:
        with file.open("rb") as stream:
            size = stream.seek(0, 2)
            stream.seek(0)
            _id3(stream, size, tags)
            start = stream.tell()
            magic = stream.read(4)
            if magic == b"fLaC":
                duration = _flac(stream, size, tags)
            elif magic == b"OggS":
                stream.seek(start)
                duration = _ogg(stream, size, tags)
            elif magic == b"RIFF" and (riff := stream.read(8))[4:] == b"WAVE":
                riff_end = start + 8 + int.from_bytes(riff[:4], "little")
                duration = _wav(stream, min(size, riff_end), tags)
            else:
                stream.seek(start)
                duration = _mp3(stream, size)
            return duration, tags
    except (OSError, ValueError, IndexError, struct.error, OverflowError):
        return None, tags


if __name__ == "__main__":
    for name in sys.argv[1:]:
        seconds, found = read_audio(Path(name))
        print(name, seconds, {key: len(value) for key, value in found.items()})
