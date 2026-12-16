"""Build a macOS product archive (.pkg) the way `productbuild` lays it out.

    Distribution                installer script: title, pages, checks, choices
    Resources/                  background images and localized HTML pages
    <name>.pkg/Bom              bill of materials (bom.py)
    <name>.pkg/Payload          gzip'd odc cpio of the files to install (cpio.py)
    <name>.pkg/PackageInfo      component metadata

File modes are decided from content, not from the build host's file system,
so a package built on Windows is identical to one built on Linux.
"""
from __future__ import annotations

import gzip
import io
import os
from dataclasses import dataclass, field
from pathlib import Path
from xml.sax.saxutils import quoteattr

from .bom import Entry, cksum, write_bom
from .cpio import write_cpio
from .xar import Node, write_xar

ADMIN_GID = 80  # /Applications is root:admin, 0775


def _is_executable(data: bytes) -> bool:
    return data[:4] in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe") or data[:2] == b"#!"


def collect(root: Path, mtime: int, root_mode: int = 0o40775, root_gid: int = ADMIN_GID):
    """Walk a staging directory into (entries in payload order, {path: bytes})."""
    entries = [Entry(".", root_mode, 0, root_gid, mtime)]
    contents: dict[str, bytes] = {}

    def walk(directory: Path, rel: str) -> None:
        for child in sorted(directory.iterdir(), key=lambda p: p.name.encode()):
            path = f"{rel}/{child.name}"
            if child.is_symlink():
                target = os.readlink(child).encode()
                contents[path] = target
                entries.append(Entry(path, 0o120755, 0, 0, mtime, len(target), cksum(target), target.decode()))
            elif child.is_dir():
                entries.append(Entry(path, 0o40755, 0, 0, mtime))
                walk(child, path)
            else:
                data = child.read_bytes()
                contents[path] = data
                mode = 0o100755 if _is_executable(data) else 0o100644
                entries.append(Entry(path, mode, 0, 0, mtime, len(data), cksum(data)))

    walk(root, ".")
    return entries, contents


def _gzip(data: bytes) -> bytes:
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, mtime=0, compresslevel=9) as gz:
        gz.write(data)
    return buf.getvalue()


@dataclass
class PackageSpec:
    title: str
    identifier: str            # package identifier, e.g. org.example.lumen.pkg
    version: str
    bundle_id: str
    bundle_version: str        # CFBundleVersion
    app_name: str              # "Lumen" -> Lumen.app
    min_macos: str
    install_location: str = "/Applications"
    resources: dict[str, bytes] = field(default_factory=dict)  # "background.png", "en.lproj/welcome.html", ...
    pages: dict[str, str] = field(default_factory=dict)        # {"welcome": "welcome.html", ...}
    backgrounds: dict[str, str] = field(default_factory=dict)  # {"background": "bg.png", "background-darkAqua": ...}


def _distribution(spec: PackageSpec, component: str, kbytes: int) -> bytes:
    q = quoteattr
    pages = "".join(
        f'    <{tag} file={q(f)} mime-type={q("text/html")}/>\n' for tag, f in spec.pages.items()
    )
    bgs = "".join(
        f'    <{tag} file={q(f)} mime-type="image/png" alignment="bottomleft" scaling="none"/>\n'
        for tag, f in spec.backgrounds.items()
    )
    pid = q(spec.identifier)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<installer-gui-script minSpecVersion="2">\n'
        f"    <title>{spec.title}</title>\n"
        f"{pages}{bgs}"
        '    <options customize="never" require-scripts="false" hostArchitectures="x86_64,arm64"/>\n'
        '    <domains enable_anywhere="false" enable_currentUserHome="false" enable_localSystem="true"/>\n'
        "    <volume-check>\n        <allowed-os-versions>\n"
        f"            <os-version min={q(spec.min_macos)}/>\n"
        "        </allowed-os-versions>\n    </volume-check>\n"
        "    <choices-outline>\n        <line choice=\"default\">\n"
        f"            <line choice={pid}/>\n        </line>\n    </choices-outline>\n"
        '    <choice id="default"/>\n'
        f'    <choice id={pid} visible="false">\n        <pkg-ref id={pid}/>\n    </choice>\n'
        f'    <pkg-ref id={pid} version={q(spec.version)} onConclusion="none" installKBytes="{kbytes}">'
        f"#{component}</pkg-ref>\n"
        f"    <pkg-ref id={pid}>\n        <bundle-version>\n"
        f"            <bundle CFBundleShortVersionString={q(spec.version)} CFBundleVersion={q(spec.bundle_version)}"
        f" id={q(spec.bundle_id)} path={q(spec.app_name + '.app')}/>\n"
        "        </bundle-version>\n    </pkg-ref>\n"
        "</installer-gui-script>\n"
    ).encode("utf-8")


def _package_info(spec: PackageSpec, files: int, kbytes: int) -> bytes:
    q = quoteattr
    bundle = q(spec.bundle_id)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<pkg-info overwrite-permissions="true" relocatable="false" identifier={q(spec.identifier)} '
        f'postinstall-action="none" version={q(spec.version)} format-version="2" '
        f'generator-version="macpack" install-location={q(spec.install_location)} auth="root">\n'
        f'    <payload numberOfFiles="{files}" installKBytes="{kbytes}"/>\n'
        f'    <bundle path={q("./" + spec.app_name + ".app")} id={bundle} '
        f"CFBundleShortVersionString={q(spec.version)} CFBundleVersion={q(spec.bundle_version)}/>\n"
        f"    <bundle-version>\n        <bundle id={bundle}/>\n    </bundle-version>\n"
        f"    <upgrade-bundle>\n        <bundle id={bundle}/>\n    </upgrade-bundle>\n"
        "    <update-bundle/>\n    <atomic-update-bundle/>\n"
        f"    <strict-identifier>\n        <bundle id={bundle}/>\n    </strict-identifier>\n"
        "    <relocate/>\n"
        "</pkg-info>\n"
    ).encode("utf-8")


def build_pkg(stage_root: Path, spec: PackageSpec, output: Path, mtime: int) -> dict:
    entries, contents = collect(stage_root, mtime)
    payload = _gzip(write_cpio(entries, contents))
    bom = write_bom(entries)
    kbytes = max(1, (sum(len(v) for v in contents.values()) + 1023) // 1024)
    component = f"{spec.app_name}.pkg"

    resources: dict[str, Node] = {}
    res_root = Node("Resources")
    for rel, data in sorted(spec.resources.items()):
        parts = rel.split("/")
        parent = res_root
        for i, part in enumerate(parts[:-1]):
            key = "/".join(parts[: i + 1])
            if key not in resources:
                resources[key] = Node(part)
                parent.children.append(resources[key])
            parent = resources[key]
        parent.children.append(Node(parts[-1], data, compress=not rel.endswith(".png")))

    roots = [
        Node("Distribution", _distribution(spec, component, kbytes)),
        res_root,
        Node(component, children=[
            Node("Bom", bom),
            Node("Payload", payload, compress=False),
            Node("PackageInfo", _package_info(spec, len(entries), kbytes)),
        ]),
    ]
    output.write_bytes(write_xar(roots, mtime))
    return {"files": len(entries), "installKBytes": kbytes, "payload_bytes": len(payload)}
