"""Apple Bill of Materials (Bom) writer.

A faithful Python port of `mkbom` from bomutils (https://github.com/hogliux/bomutils,
GPL-2.0-or-later), which reverse-engineered the format. For the same input it
produces byte-identical output; tests/test_macpack.py checks that against the
real mkbom when it is installed.

The input is a list of Entry records with lsbom-style paths: ".", "./Foo.app", ...
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass

# POSIX cksum CRC-32 (polynomial 0x04C11DB7, MSB first), as used by mkbom
_TABLE = []
for _i in range(256):
    _c = _i << 24
    for _ in range(8):
        _c = ((_c << 1) ^ 0x04C11DB7) if _c & 0x80000000 else (_c << 1)
    _TABLE.append(_c & 0xFFFFFFFF)


def cksum(data: bytes) -> int:
    crc = 0
    for b in data:
        crc = (_TABLE[b ^ (crc >> 24)] ^ (crc << 8)) & 0xFFFFFFFF
    n = len(data)
    while n > 0:
        crc = (_TABLE[(n & 0xFF) ^ (crc >> 24)] ^ (crc << 8)) & 0xFFFFFFFF
        n >>= 8
    return crc ^ 0xFFFFFFFF


TYPE_FILE, TYPE_DIR, TYPE_LINK = 1, 2, 3


@dataclass
class Entry:
    path: str  # "." or "./a/b"
    mode: int  # full st_mode, e.g. 0o100755
    uid: int
    gid: int
    mtime: int
    size: int = 0
    checksum: int = 0
    link: str = ""

    @property
    def kind(self) -> int:
        fmt = self.mode & 0o170000
        if fmt == 0o040000:
            return TYPE_DIR
        if fmt == 0o100000:
            return TYPE_FILE
        if fmt == 0o120000:
            return TYPE_LINK
        raise ValueError(f"unsupported file type for {self.path}")


class _Store:
    HEADER_SIZE = 512

    def __init__(self) -> None:
        self.blocks: list[bytearray] = []
        self.vars: list[tuple[str, int]] = []

    def add(self, data: bytes) -> int:
        self.blocks.append(bytearray(data))
        return len(self.blocks)  # block 0 is the null block

    def get(self, index: int) -> bytearray:
        return self.blocks[index - 1]

    def add_var(self, name: str, data: bytes) -> None:
        self.vars.append((name, self.add(data)))

    def serialize(self) -> bytes:
        var_bytes = struct.pack(">I", len(self.vars)) + b"".join(
            struct.pack(">IB", idx, len(name)) + name.encode("ascii") for name, idx in self.vars
        )
        base = self.HEADER_SIZE + len(var_bytes)
        table, entries, pos = [struct.pack(">I", len(self.blocks) + 1), struct.pack(">II", 0, 0)], b"", 0
        for blk in self.blocks:
            table.append(struct.pack(">II", base + pos, len(blk)))
            entries += blk
            pos += len(blk)
        table_bytes = b"".join(table)
        free_list = struct.pack(">I", 0) + struct.pack(">IIII", 0, 0, 0, 0)
        header = b"BOMStore" + struct.pack(
            ">6I", 1, len(self.blocks), base + len(entries), len(table_bytes) + len(free_list),
            self.HEADER_SIZE, len(var_bytes),
        )
        header += b"\0" * (self.HEADER_SIZE - len(header))
        return header + var_bytes + entries + table_bytes + free_list


def _tree(child: int, block_size: int, count: int) -> bytes:
    return b"tree" + struct.pack(">4IB", 1, child, block_size, count, 0)


def _paths_header(is_leaf: int, count: int, forward: int, backward: int) -> bytes:
    return struct.pack(">HHII", is_leaf, count, forward, backward)


def write_bom(entries: list[Entry]) -> bytes:
    by_path = {e.path: e for e in entries}
    if "." not in by_path:
        raise ValueError('BOM needs a "." root entry')

    # tree of names; children sorted bytewise like std::map<std::string>
    children: dict[str, list[str]] = {}
    for p in by_path:
        parent = "" if p == "." else p.rsplit("/", 1)[0]
        if parent and parent not in by_path:
            raise ValueError(f'parent of "{p}" is missing')
        children.setdefault(parent, []).append(p)
    for lst in children.values():
        lst.sort(key=lambda q: q.rsplit("/", 1)[-1].encode())

    num = len(by_path)
    st = _Store()
    st.add_var("BomInfo", struct.pack(">3I", 1, num + 1, 1 if num else 0) + (b"\0" * 16 if num else b""))

    num_paths = math.ceil(num / 256)
    root_indices: list[tuple[int, int]] = []
    queue: list[tuple[int, str]] = [(0, "")]
    j = k = 0
    paths: bytearray | None = None
    last_file_info = last_paths_id = 0
    while queue:
        parent_id, parent_path = queue.pop(0)
        for p in children.get(parent_path, []):
            e = by_path[p]
            name = p.rsplit("/", 1)[-1]
            if k == 0:
                new_paths_id = 0
                if paths is not None:
                    new_paths_id = st.add(paths)
                    if last_paths_id:
                        struct.pack_into(">I", st.get(last_paths_id), 4, new_paths_id)
                    root_indices.append((new_paths_id, last_file_info))
                n = min(256, num - j)
                paths = bytearray(_paths_header(1, n, 0, new_paths_id) + b"\0" * (8 * n))
                last_paths_id = new_paths_id
            link = (e.link.encode() + b"\0") if e.kind == TYPE_LINK else b""
            info2 = struct.pack(
                ">BBHHIIIIBII", e.kind, 1, 3, e.mode & 0xFFFF, e.uid, e.gid, e.mtime, e.size, 1, e.checksum, len(link)
            ) + link
            info1 = struct.pack(">II", j + 1, st.add(info2))
            index0 = st.add(info1)
            last_file_info = st.add(struct.pack(">I", parent_id) + name.encode() + b"\0")
            struct.pack_into(">II", paths, 12 + 8 * k, index0, last_file_info)
            queue.append((j + 1, p))
            j += 1
            k = (k + 1) % 256

    assert paths is not None
    if num_paths > 1:
        final_id = st.add(paths)
        struct.pack_into(">I", st.get(last_paths_id), 4, final_id)
        root_indices.append((final_id, last_file_info))
        root = _paths_header(0, num_paths, 0, 0) + b"".join(struct.pack(">II", a, b) for a, b in root_indices)
        child = st.add(root)
    else:
        child = st.add(paths)
    st.add_var("Paths", _tree(child, 4096, num))

    empty = _paths_header(1, 0, 0, 0)
    st.add_var("HLIndex", _tree(st.add(empty), 4096, 0))
    vtree = st.add(_tree(st.add(empty), 128, 0))
    st.add_var("VIndex", struct.pack(">3IB", 1, vtree, 0, 0))
    st.add_var("Size64", _tree(st.add(empty), 4096, 0))
    return st.serialize()
