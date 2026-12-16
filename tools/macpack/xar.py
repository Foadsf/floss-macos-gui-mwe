"""XAR archive writer (the container format of flat .pkg installers).

Layout: 28-byte big-endian header, zlib-compressed XML table of contents, then
the heap. The heap starts with the SHA-1 of the compressed TOC; file data
follows. "application/x-gzip" in XAR means a zlib stream, as in xar itself.
"""
from __future__ import annotations

import hashlib
import struct
import time
import zlib
from dataclasses import dataclass, field
from xml.sax.saxutils import escape

CKSUM_SHA1 = 1


@dataclass
class Node:
    name: str
    data: bytes | None = None  # None means directory
    compress: bool = True
    mode: int = 0o644
    children: list["Node"] = field(default_factory=list)


def write_xar(roots: list[Node], mtime: int) -> bytes:
    heap = bytearray()
    next_id = [1]
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(mtime))

    def emit(node: Node, depth: int) -> str:
        pad = " " * depth
        fid = next_id[0]
        next_id[0] += 1
        xml = f'{pad}<file id="{fid}">\n'
        if node.data is not None:
            stored = zlib.compress(node.data, 9) if node.compress else node.data
            offset = 20 + len(heap)  # the TOC checksum occupies the first 20 heap bytes
            heap.extend(stored)
            encoding = "application/x-gzip" if node.compress else "application/octet-stream"
            xml += (
                f"{pad} <data>\n"
                f"{pad}  <length>{len(stored)}</length>\n"
                f"{pad}  <offset>{offset}</offset>\n"
                f"{pad}  <size>{len(node.data)}</size>\n"
                f'{pad}  <encoding style="{encoding}"/>\n'
                f'{pad}  <extracted-checksum style="sha1">{hashlib.sha1(node.data).hexdigest()}</extracted-checksum>\n'
                f'{pad}  <archived-checksum style="sha1">{hashlib.sha1(stored).hexdigest()}</archived-checksum>\n'
                f"{pad} </data>\n"
            )
        xml += (
            f"{pad} <ctime>{stamp}</ctime>\n{pad} <mtime>{stamp}</mtime>\n{pad} <atime>{stamp}</atime>\n"
            f"{pad} <group>wheel</group>\n{pad} <gid>0</gid>\n{pad} <user>root</user>\n{pad} <uid>0</uid>\n"
            f"{pad} <mode>{(0o755 if node.data is None else node.mode):04o}</mode>\n"
            f"{pad} <type>{'directory' if node.data is None else 'file'}</type>\n"
            f"{pad} <name>{escape(node.name)}</name>\n"
        )
        for child in node.children:
            xml += emit(child, depth + 1)
        return xml + f"{pad}</file>\n"

    files = "".join(emit(n, 2) for n in roots)
    toc = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<xar>\n <toc>\n'
        '  <checksum style="sha1">\n   <offset>0</offset>\n   <size>20</size>\n  </checksum>\n'
        f"  <creation-time>{stamp}</creation-time>\n{files} </toc>\n</xar>\n"
    ).encode("utf-8")
    toc_z = zlib.compress(toc, 9)
    header = struct.pack(">4sHHQQI", b"xar!", 28, 1, len(toc_z), len(toc), CKSUM_SHA1)
    return header + toc_z + hashlib.sha1(toc_z).digest() + bytes(heap)


def read_xar(blob: bytes) -> dict[str, bytes]:
    """Minimal reader used by the tests: returns {path: extracted bytes} and verifies checksums."""
    import xml.etree.ElementTree as ET

    magic, hsize, _ver, clen, ulen, alg = struct.unpack_from(">4sHHQQI", blob, 0)
    if magic != b"xar!" or alg != CKSUM_SHA1:
        raise ValueError("not a sha1 xar archive")
    toc_z = blob[hsize: hsize + clen]
    toc = zlib.decompress(toc_z)
    if len(toc) != ulen:
        raise ValueError("TOC length mismatch")
    heap = blob[hsize + clen:]
    if heap[:20] != hashlib.sha1(toc_z).digest():
        raise ValueError("TOC checksum mismatch")
    out: dict[str, bytes] = {}

    def walk(elem, prefix):
        for f in elem.findall("file"):
            name = prefix + f.findtext("name")
            data = f.find("data")
            if data is not None:
                off, length = int(data.findtext("offset")), int(data.findtext("length"))
                stored = heap[off: off + length]
                if hashlib.sha1(stored).hexdigest() != data.findtext("archived-checksum"):
                    raise ValueError(f"archived checksum mismatch: {name}")
                raw = zlib.decompress(stored) if "gzip" in data.find("encoding").get("style") else stored
                if hashlib.sha1(raw).hexdigest() != data.findtext("extracted-checksum"):
                    raise ValueError(f"extracted checksum mismatch: {name}")
                out[name] = raw
            walk(f, name + "/")

    walk(ET.fromstring(toc).find("toc"), "")
    return out
