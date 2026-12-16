"""macpack: pure-Python (stdlib only) tools for packaging macOS software on any OS.

Every module runs unchanged on Linux and Windows, and produces byte-identical
output on both for the same input, so a build on either host can be checked
against the other.

    macho     read Mach-O / fat headers, merge slices (lipo), audit dylib dependencies
    icns      pack PNG renditions into an Apple .icns icon
    pngmeta   tag a PNG with a DPI so AppKit treats it as @2x
    bom       write an Apple Bill of Materials (port of bomutils' mkbom)
    cpio      write the odc cpio archive used for package payloads
    xar       write the XAR container that holds flat packages
    flatpkg   assemble a product-archive .pkg (Distribution + component package)
    dmg       compressed UDIF .dmg via mkfs.hfsplus + libdmg-hfsplus (Linux)
"""

__all__ = ["macho", "icns", "pngmeta", "bom", "cpio", "xar", "flatpkg", "dmg"]
