import subprocess
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from betayaki.importers.probe import probe_duration

from betayaki.importers.audio import read_audio


def comments(tags):
    entries = [f"{k}={v}".encode() for k, v in tags.items()]
    return struct.pack("<II", 0, len(entries)) + b"".join(struct.pack("<I", len(e)) + e for e in entries)


def flac(path, tags=None, samples=441000):
    info = bytes(10) + ((44100 << 44) | samples).to_bytes(8, "big") + bytes(16)
    body = comments(tags or {})
    path.write_bytes(b"fLaC\0\0\0\x22" + info + b"\x84" + len(body).to_bytes(3, "big") + body)


def ogg(path, tags=None, opus=True):
    if opus:
        packets = [b"OpusHead\1\2" + struct.pack("<HIhB", 312, 48000, 0, 0),
                   b"OpusTags" + comments(tags or {}), bytes(10)]
    else:
        packets = [b"\x01vorbis" + struct.pack("<IBIiiiB", 0, 2, 44100, 0, 0, 0, 184) + b"\1",
                   b"\x03vorbis" + comments(tags or {}) + b"\1", bytes(10)]
    seq = 0
    with path.open("wb") as out:
        for i, packet in enumerate(packets):
            lacing = [255] * (len(packet) // 255) + [len(packet) % 255]
            offset = 0
            while lacing:
                page, lacing = lacing[:255], lacing[255:]
                final = i == 2 and not lacing
                flags = int(bool(offset)) | (2 if seq == 0 else 0) | (4 if final else 0)
                granule = (480312 if opus else 441000) if final else (-1 if lacing else 0)
                out.write(b"OggS\0" + bytes([flags]) + struct.pack("<qIII", granule, 1, seq, 0))
                out.write(bytes([len(page)]) + bytes(page) + packet[offset:offset + sum(page)])
                offset += sum(page)
                seq += 1


def synchsafe(n):
    return bytes(n >> shift & 127 for shift in (21, 14, 7, 0))


def id3(tags, version=4, encoding=3):
    frames = b""
    codec = ("latin1", "utf-16", "utf-16-be", "utf8")[encoding]
    for k, v in tags.items():
        end = bytes(2 if encoding in (1, 2) else 1)
        body = bytes([encoding]) + k.encode(codec) + end + v.encode(codec)
        size = synchsafe(len(body)) if version == 4 else len(body).to_bytes(4, "big")
        frames += b"TXXX" + size + bytes(2) + body
    return b"ID3" + bytes([version, 0, 0]) + synchsafe(len(frames)) + frames


def mp3(path, tag=b"", info=True):
    header = b"\xff\xfb\x90\x64"
    first = header + bytes(32) + (b"Info" + struct.pack(">II", 1, 383) if info else b"")
    path.write_bytes(tag + first.ljust(417, b"\0") + (header + bytes(413)) * 383)


def chunk(name, data):
    return name + struct.pack("<I", len(data)) + data + bytes(len(data) % 2)


def wav(path, extra=b"", data_size=32000):
    fmt = struct.pack("<HHIIHH", 1, 1, 8000, 16000, 2, 16)
    chunks = chunk(b"fmt ", fmt) + extra + b"data" + struct.pack("<I", data_size) + bytes(32000)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(chunks) + 4) + b"WAVE" + chunks)


class AudioTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.file = Path(temp.name) / "test.flac"

    def test_flac(self):
        flac(self.file, {"Prompt": "歌", "prompt": "second", "Workflow": "graph"})
        self.file.write_bytes(id3({}) + self.file.read_bytes())
        self.assertEqual(read_audio(self.file), (10, {"prompt": "歌", "workflow": "graph"}))
        flac(self.file, samples=0)
        self.assertEqual(read_audio(self.file), (None, {}))

    def test_ogg(self):
        tags = {"workflow": "x" * 200000}
        for opus in (True, False):
            ogg(self.file, tags, opus)
            self.assertEqual(read_audio(self.file), (10, tags))
            self.file.write_bytes(self.file.read_bytes()[:100000])
            self.assertEqual(read_audio(self.file), (None, {}))

    def test_mp3(self):
        tags = {"prompt": "café" * 100}
        for version, encoding in ((4, 3), (3, 1), (3, 0), (4, 2)):
            mp3(self.file, id3(tags, version, encoding))
            self.assertEqual(read_audio(self.file), (383 * 1152 / 44100, tags))
        mp3(self.file, info=False)
        self.assertEqual(read_audio(self.file), (self.file.stat().st_size * 8 / 128000, {}))

    def test_wav(self):
        extra = chunk(b"LIST", b"INFO" + chunk(b"ICMT", b"note\0")) + chunk(b"id3 ", id3({"prompt": "tag"}))
        for size in (32000, 0, 0xffffffff):
            wav(self.file, extra, size)
            self.assertEqual(read_audio(self.file), (2, {"icmt": "note", "prompt": "tag"}))

    def test_unreadable(self):
        self.assertEqual(read_audio(self.file), (None, {}))
        for content in (b"", b"plain text"):
            self.file.write_bytes(content)
            self.assertEqual(read_audio(self.file), (None, {}))

    def test_duration_fallback(self):
        with patch("shutil.which", return_value=None):
            self.assertIsNone(probe_duration(self.file))
        with patch("shutil.which", return_value="ffprobe"), patch("subprocess.run") as run:
            run.return_value.stdout = '{"format":{"duration":"12.5"}}'
            self.assertEqual(probe_duration(self.file), 12.5)
            run.side_effect = subprocess.TimeoutExpired("ffprobe", 10)
            self.assertIsNone(probe_duration(self.file))
