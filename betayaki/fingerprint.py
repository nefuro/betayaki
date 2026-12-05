"""Bounded content identity for generated media."""
from hashlib import sha256
from pathlib import Path


def fingerprint(path: Path) -> str:
    block = 64 * 1024
    with path.open("rb", buffering=0) as stream:
        size = stream.seek(0, 2)
        stream.seek(0)
        digest = sha256(stream.read(min(size, 2 * block) if size <= 2 * block else block))
        if size > 2 * block:
            stream.seek(-block, 2)
            digest.update(stream.read(block))
    return f"v1:{size}:{digest.hexdigest()}"
