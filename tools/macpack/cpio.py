"""Portable ("odc", magic 070707) cpio writer: the payload format of Apple packages."""
from __future__ import annotations

from .bom import Entry


def _header(ino: int, mode: int, uid: int, gid: int, nlink: int, mtime: int, name: bytes, size: int) -> bytes:
    return (
        b"070707"
        + b"%06o" % 0          # dev
        + b"%06o" % ino
        + b"%06o" % mode
        + b"%06o" % uid
        + b"%06o" % gid
        + b"%06o" % nlink
        + b"%06o" % 0          # rdev
        + b"%011o" % mtime
        + b"%06o" % (len(name) + 1)
        + b"%011o" % size
        + name + b"\0"
    )


def write_cpio(entries: list[Entry], contents: dict[str, bytes]) -> bytes:
    """entries in archive order; contents maps file/link paths to their bytes."""
    out = bytearray()
    for ino, e in enumerate(entries, start=1):
        data = b""
        if e.kind != 2:  # files and symlinks carry data (a symlink's data is its target)
            data = contents[e.path]
        nlink = 2 if e.kind == 2 else 1
        out += _header(ino, e.mode, e.uid, e.gid, nlink, e.mtime, e.path.encode(), len(data)) + data
    out += _header(0, 0, 0, 0, 1, 0, b"TRAILER!!!", 0)
    return bytes(out)
