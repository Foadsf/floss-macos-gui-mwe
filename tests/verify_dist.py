#!/usr/bin/env python3
"""Check the built artifacts with tools that are independent of the ones that made them.

    python tests/verify_dist.py [dist/]

Always (pure Python): Mach-O slices, signatures, dylib audit; .pkg XAR checksums,
Distribution/PackageInfo XML, Payload cpio listing, Bom structure.
When installed (Linux CI installs them): bomutils mkbom (byte-identical Bom),
llvm-otool, 7z, cpio, rcodesign signature info, libdmg-hfsplus (dmg extract + hfsplus ls).
Exit status is non-zero on any failure; missing optional tools are reported, not failed.
"""
from __future__ import annotations

import gzip
import json
import shutil
import subprocess
import sys
import tempfile
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from macpack import bom, macho, xar  # noqa: E402

failures: list[str] = []
skipped: list[str] = []


def check(cond: bool, what: str) -> None:
    print(f"  [{'ok' if cond else 'FAIL'}] {what}")
    if not cond:
        failures.append(what)


def tool(*names: str) -> str | None:
    for n in names:
        p = shutil.which(n) or shutil.which(n, path="/usr/sbin:/sbin")
        if p:
            return p
    tools = ROOT / ".tools" / "tools.json"
    if tools.exists():
        known = json.loads(tools.read_text())
        for n in names:
            if n in known and Path(known[n]).exists():
                return known[n]
    return None


def sh(*cmd, **kw) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], capture_output=True, text=kw.pop("text", True), **kw)


def parse_cpio(data: bytes) -> list[tuple[str, int, int]]:
    out, off = [], 0
    while True:
        h = data[off: off + 76]
        assert h[:6] == b"070707", f"bad cpio magic at {off}"
        mode, namesize, filesize = int(h[18:24], 8), int(h[59:65], 8), int(h[65:76], 8)
        name = data[off + 76: off + 76 + namesize - 1].decode()
        off += 76 + namesize + filesize
        if name == "TRAILER!!!":
            return out
        out.append((name, mode, filesize))


def verify_binaries(dist: Path, stem: str) -> None:
    print("Mach-O executables")
    expect = {"universal": {"arm64", "x86_64"}, "arm64": {"arm64"}, "x86_64": {"x86_64"}}
    for label, archs in expect.items():
        p = dist / f"{stem}-{label}"
        sl = macho.slices(p.read_bytes())
        check({s.arch for s in sl} == archs, f"{p.name}: slices {sorted(s.arch for s in sl)}")
        check(all(s.signed for s in sl), f"{p.name}: every slice carries a code signature")
        check(not macho.audit(p), f"{p.name}: links only /usr/lib/libSystem.B.dylib")
    rc = tool("rcodesign")
    otool = tool("llvm-otool", "llvm-otool-18")
    if rc:  # `rcodesign verify` is flagged upstream as unreliable; parse the signature instead
        bundle_id = tomllib.loads((ROOT / "app.toml").read_text(encoding="utf-8"))["app"]["bundle_id"]
        r = sh(rc, "print-signature-info", dist / f"{stem}-universal")
        ids = [ln.split(":", 1)[1].strip() for ln in r.stdout.splitlines() if ln.strip().startswith("identifier:")]
        check(ids == [bundle_id, bundle_id], f"rcodesign: both slices sealed with identifier {bundle_id}")
    else:
        skipped.append("rcodesign")
    if otool:
        r = sh(otool, "-L", dist / f"{stem}-universal")
        deps = [ln.split()[0] for ln in r.stdout.splitlines() if ln.startswith("\t")]
        check(deps and set(deps) == {"/usr/lib/libSystem.B.dylib"}, f"llvm-otool -L agrees: {sorted(set(deps))}")
    else:
        skipped.append("llvm-otool")


def verify_pkg(pkg: Path) -> None:
    print(f"Installer package {pkg.name}")
    files = xar.read_xar(pkg.read_bytes())  # raises on any checksum mismatch
    check(True, "XAR header, TOC checksum and every file checksum")
    comp = [k.split("/")[0] for k in files if k.endswith("/Payload")][0]
    for need in ("Distribution", f"{comp}/Bom", f"{comp}/Payload", f"{comp}/PackageInfo",
                 "Resources/en.lproj/welcome.html", "Resources/background.png"):
        check(need in files, f"contains {need}")
    dist_xml = ET.fromstring(files["Distribution"])
    opts = dist_xml.find("options")
    check(opts is not None and opts.get("hostArchitectures") == "x86_64,arm64",
          "Distribution: hostArchitectures=x86_64,arm64 (no Rosetta prompt on Apple Silicon)")
    info = ET.fromstring(files[f"{comp}/PackageInfo"])
    check(info.get("install-location") == "/Applications", "PackageInfo: install-location=/Applications")

    entries = parse_cpio(gzip.decompress(files[f"{comp}/Payload"]))
    names = [n for n, _, _ in entries]
    exe = [(n, m) for n, m, _ in entries if "/Contents/MacOS/" in n]
    check(names[0] == "." and any(n.endswith(".app/Contents/Info.plist") for n in names),
          f"Payload: {len(entries)} entries rooted at '.' with an Info.plist")
    check(bool(exe) and all(m & 0o111 for _, m in exe), "Payload: main executable has mode 0755")
    check(int(info.find("payload").get("numberOfFiles")) == len(entries), "PackageInfo numberOfFiles matches Payload")
    check(files[f"{comp}/Bom"][:8] == b"BOMStore", "Bom: BOMStore magic")

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "Bom").write_bytes(files[f"{comp}/Bom"])
        mkbom = tool("mkbom")
        if mkbom:
            # Rebuild the Bom with the reference implementation from our own listing: must be byte-identical.
            payload = gzip.decompress(files[f"{comp}/Payload"])
            lines, contents, off = [], {}, 0
            while True:
                h = payload[off: off + 76]
                mode, uid, gid = int(h[18:24], 8), int(h[24:30], 8), int(h[30:36], 8)
                mtime, ns, fs = int(h[48:59], 8), int(h[59:65], 8), int(h[65:76], 8)
                name = payload[off + 76: off + 75 + ns].decode()
                data = payload[off + 76 + ns: off + 76 + ns + fs]
                off += 76 + ns + fs
                if name == "TRAILER!!!":
                    break
                row = f"{name}\t{mode:o}\t{uid}/{gid}\t{mtime}"
                if mode & 0o170000 == 0o100000:
                    row += f"\t{fs}\t{bom.cksum(data)}"
                lines.append(row)
            (tmp / "list.txt").write_text("\n".join(lines) + "\n")
            r = sh(mkbom, "-i", tmp / "list.txt", tmp / "ref.bom")
            same = r.returncode == 0 and (tmp / "ref.bom").read_bytes() == files[f"{comp}/Bom"]
            check(same, "Bom is byte-identical to bomutils mkbom output")
        else:
            skipped.append("mkbom")
        sevenz = tool("7z", "7za")
        if sevenz:
            r = sh(sevenz, "l", pkg)
            check(r.returncode == 0 and "Payload" in r.stdout, "7-Zip opens the .pkg as XAR")
        else:
            skipped.append("7z")
        cpio = tool("cpio")
        if cpio:
            (tmp / "payload.cpio").write_bytes(gzip.decompress(files[f"{comp}/Payload"]))
            r = sh(cpio, "-it", "--quiet", "-F", tmp / "payload.cpio")
            check(r.returncode == 0 and sorted(r.stdout.split()) == sorted(names), "GNU cpio lists the Payload")
        else:
            skipped.append("cpio")


def verify_dmg(image: Path, app: str) -> None:
    print(f"Disk image {image.name}")
    data = image.read_bytes()
    check(data[-512:-508] == b"koly", "UDIF trailer ('koly' block)")
    dmg_tool, hfs_tool = tool("dmg"), tool("hfsplus")
    if not (dmg_tool and hfs_tool):
        skipped.append("libdmg-hfsplus")
        return
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "raw.hfs"
        r = sh(dmg_tool, "extract", image, raw)
        check(r.returncode == 0, "dmg extract (UDIF -> raw HFS+)")
        root = sh(hfs_tool, raw, "ls", "/").stdout
        check(f"{app}.app" in root and "Applications" in root, "volume root holds the app and an Applications link")
        check(".VolumeIcon.icns" in root, "volume root carries the custom volume icon")
        check(".DS_Store" in root, "volume root carries the Finder window layout (.DS_Store)")
        macos = sh(hfs_tool, raw, "ls", f"/{app}.app/Contents/MacOS").stdout
        check(app in macos and "755" in macos, f"/{app}.app/Contents/MacOS/{app} is present and executable")


def main() -> None:
    dist = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "dist").resolve()
    pkgs = sorted(dist.glob("*.pkg"))
    if not pkgs:
        sys.exit(f"no .pkg in {dist}")
    stem = pkgs[0].name[: -len(".pkg")]
    app = stem.split("-")[0]
    verify_binaries(dist, stem)
    verify_pkg(pkgs[0])
    for image in dist.glob("*.dmg"):
        verify_dmg(image, app)
    sums = (dist / "SHA256SUMS").read_text().splitlines()
    check(len(sums) == len([p for p in dist.iterdir() if p.name != "SHA256SUMS"]), "SHA256SUMS covers every file")
    if skipped:
        print(f"skipped (tool not installed): {', '.join(sorted(set(skipped)))}")
    if failures:
        sys.exit(f"{len(failures)} check(s) failed")
    print("all checks passed")


if __name__ == "__main__":
    main()
