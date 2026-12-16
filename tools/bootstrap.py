#!/usr/bin/env python3
"""Fetch the pinned FLOSS toolchain (toolchain.toml) into .tools/, verifying SHA-256.

    python tools/bootstrap.py            zig, rcodesign, resvg for this host
    python tools/bootstrap.py --dmg      also build libdmg-hfsplus (Linux; needs cmake,
                                         a C compiler, zlib/bzip2/lzma/openssl headers)
    python tools/bootstrap.py --verify-tools
                                         also build bomutils' mkbom for tests/verify_dist.py (Linux)

Writes .tools/tools.json with absolute paths that tools/build.py reads.
Runs on Linux x86_64 and Windows x86_64. Requires Python 3.11+.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tarfile
import tomllib
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / ".tools"


def host() -> str:
    machine = platform.machine().lower()
    arch = {"amd64": "x86_64", "x86_64": "x86_64"}.get(machine)
    system = {"linux": "linux", "windows": "windows"}.get(platform.system().lower())
    if not arch or not system:
        sys.exit(f"unsupported build host: {platform.system()} {platform.machine()}")
    return f"{system}-{arch}"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch(name: str, spec: dict, dest: Path) -> Path:
    archive = TOOLS / "downloads" / spec["url"].rsplit("/", 1)[-1]
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.exists() or sha256(archive) != spec["sha256"]:
        print(f"  downloading {spec['url']}")
        req = urllib.request.Request(spec["url"], headers={"User-Agent": "floss-macos-bootstrap"})
        with urllib.request.urlopen(req, timeout=300) as r, open(archive, "wb") as f:
            shutil.copyfileobj(r, f)
    got = sha256(archive)
    if got != spec["sha256"]:
        archive.unlink()
        sys.exit(f"{name}: SHA-256 mismatch\n  expected {spec['sha256']}\n  got      {got}")
    binary = dest / spec["bin"]
    if not binary.exists():
        dest.mkdir(parents=True, exist_ok=True)
        if archive.name.endswith(".zip"):
            with zipfile.ZipFile(archive) as z:
                z.extractall(dest)
        else:
            with tarfile.open(archive) as t:
                t.extractall(dest, filter="data")
        binary.chmod(binary.stat().st_mode | 0o111)
    print(f"  {name}: {binary}")
    return binary


def build_libdmg(spec: dict) -> dict:
    src = TOOLS / "libdmg-hfsplus"
    out = {"dmg": src / "build" / "dmg" / "dmg", "hfsplus": src / "build" / "hfs" / "hfsplus"}
    if all(p.exists() for p in out.values()):
        print(f"  libdmg-hfsplus: {src} (cached)")
        return {k: str(v) for k, v in out.items()}
    if not src.exists():
        subprocess.run(["git", "clone", "--quiet", spec["repo"], str(src)], check=True)
    subprocess.run(["git", "-C", str(src), "checkout", "--quiet", spec["commit"]], check=True)
    for cmd in (["cmake", "-S", str(src), "-B", str(src / "build"), "-DCMAKE_BUILD_TYPE=Release"],
                ["cmake", "--build", str(src / "build"), "--target", "dmg-bin", "hfsplus", "-j", "4"]):
        r = subprocess.run(cmd, capture_output=True, text=True)  # its C warnings are noise unless it fails
        if r.returncode:
            sys.exit(f"{' '.join(cmd)} failed:\n{r.stdout[-4000:]}\n{r.stderr[-4000:]}")
    print(f"  libdmg-hfsplus: built {spec['commit'][:12]}")
    return {k: str(v) for k, v in out.items()}


def build_bomutils(spec: dict) -> dict:
    src = TOOLS / "bomutils"
    mkbom = src / "build" / "bin" / "mkbom"
    if not mkbom.exists():
        if not src.exists():
            subprocess.run(["git", "clone", "--quiet", spec["repo"], str(src)], check=True)
        subprocess.run(["git", "-C", str(src), "checkout", "--quiet", spec["commit"]], check=True)
        r = subprocess.run(["make", "-C", str(src)], capture_output=True, text=True)
        if r.returncode:
            sys.exit(f"bomutils build failed:\n{r.stderr[-4000:]}")
    print(f"  bomutils (verification only): {mkbom}")
    return {"mkbom": str(mkbom)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dmg", action="store_true", help="also build the .dmg tools (Linux only)")
    ap.add_argument("--verify-tools", action="store_true",
                    help="also build bomutils' mkbom, the reference tests/verify_dist.py compares against (Linux)")
    args = ap.parse_args()

    spec = tomllib.loads((ROOT / "toolchain.toml").read_text(encoding="utf-8"))
    h = host()
    print(f"bootstrap for {h}")
    found = {"host": h}
    for name in ("zig", "rcodesign", "resvg"):
        found[name] = str(fetch(name, spec[name][h], TOOLS / f"{name}-{spec[name]['version']}"))
        found[f"{name}_version"] = spec[name]["version"]
    if args.dmg:
        if not h.startswith("linux"):
            sys.exit("--dmg needs Linux: mkfs.hfsplus has no Windows port")
        if not (shutil.which("mkfs.hfsplus") or shutil.which("mkfs.hfsplus", path="/usr/sbin:/sbin")):
            sys.exit("mkfs.hfsplus not found: install hfsprogs (apt-get install hfsprogs)")
        found.update(build_libdmg(spec["libdmg-hfsplus"]))
        pylib = TOOLS / "pylib"
        if not (pylib / "ds_store").exists():
            subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
                            "--no-deps", "--require-hashes", "--only-binary", ":all:", "--target", str(pylib),
                            "-r", str(ROOT / "tools" / "requirements-dmg.txt")], check=True)
        print(f"  ds_store (Finder layout): {pylib}")
        found["pylib"] = str(pylib)
    if args.verify_tools and h.startswith("linux"):
        found.update(build_bomutils(spec["bomutils"]))
    TOOLS.mkdir(exist_ok=True)
    (TOOLS / "tools.json").write_text(json.dumps(found, indent=2), encoding="utf-8")
    print(f"wrote {TOOLS / 'tools.json'}")


if __name__ == "__main__":
    main()
