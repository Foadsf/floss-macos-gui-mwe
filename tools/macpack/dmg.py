"""Compressed UDIF disk image (.dmg) on Linux, the way Mozilla builds Firefox's.

    1. an empty file is formatted as HFS+          (mkfs.hfsplus, from hfsprogs)
    2. the staged folder is copied into it         (hfsplus addall, libdmg-hfsplus)
    3. an /Applications symlink and volume icon    (hfsplus symlink / attr)
    4. the raw image is converted to zlib UDIF     (dmg build, libdmg-hfsplus)

Reference: firefox python/mozbuild/mozpack/dmg.py, mozilla/libdmg-hfsplus.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def _run(*cmd) -> None:
    subprocess.run([str(c) for c in cmd], check=True, stdout=subprocess.DEVNULL)


def find_mkfs() -> str | None:
    """mkfs.hfsplus lives in /usr/sbin, which is not on every user's PATH."""
    return shutil.which("mkfs.hfsplus") or shutil.which("mkfs.hfsplus", path="/usr/sbin:/sbin")


def tools_available(dmg_tool: Path, hfs_tool: Path) -> bool:
    return bool(find_mkfs()) and dmg_tool.exists() and hfs_tool.exists()


def build_dmg(stage: Path, volume_name: str, output: Path, work: Path, dmg_tool: Path, hfs_tool: Path,
              volume_icon: Path | None = None) -> None:
    work.mkdir(parents=True, exist_ok=True)
    payload = sum(p.stat().st_size for p in stage.rglob("*") if p.is_file())
    size = int(payload * 1.25) + 8 * 1024 * 1024  # HFS+ metadata, journal-free, plus headroom
    raw = work / "staged.hfs"
    with open(raw, "wb") as f:
        f.truncate(size)
    _run(find_mkfs(), "-v", volume_name, raw)
    _run(hfs_tool, raw, "addall", stage)
    _run(hfs_tool, raw, "symlink", "/Applications", "/Applications")
    if volume_icon is not None:
        _run(hfs_tool, raw, "add", volume_icon, "/.VolumeIcon.icns")
        _run(hfs_tool, raw, "attr", "/", "C")  # kHasCustomIcon on the volume root
    output.unlink(missing_ok=True)
    _run(dmg_tool, "build", raw, output)
