"""Set a PNG's physical resolution (pHYs chunk).

AppKit sizes an image in points from its DPI: a 144-DPI PNG of 1240 px is
drawn 620 points wide, i.e. as a sharp @2x image on Retina displays.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path


def _chunk(kind: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))


def set_dpi(path: Path, dpi: float) -> None:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path} is not a PNG")
    ppm = round(dpi / 0.0254)
    out, off = bytearray(data[:8]), 8
    while off < len(data):
        length = struct.unpack(">I", data[off: off + 4])[0]
        kind = data[off + 4: off + 8]
        end = off + 12 + length
        if kind != b"pHYs":
            out += data[off:end]
        if kind == b"IHDR":
            out += _chunk(b"pHYs", struct.pack(">IIB", ppm, ppm, 1))
        off = end
    path.write_bytes(bytes(out))
