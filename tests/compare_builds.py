#!/usr/bin/env python3
"""Reproducibility gate: every artifact built on both hosts must have the same SHA-256.

    python tests/compare_builds.py <linux-dist> <windows-dist>
"""
from __future__ import annotations

import sys
from pathlib import Path


def sums(d: Path) -> dict[str, str]:
    out = {}
    for line in (d / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, name = line.split(None, 1)
        out[name.strip()] = digest
    return out


def main() -> None:
    linux, windows = (Path(a) for a in sys.argv[1:3])
    a, b = sums(linux), sums(windows)
    common = sorted(set(a) & set(b))
    bad = [n for n in common if a[n] != b[n]]
    width = max(len(n) for n in sorted(set(a) | set(b)))
    for n in sorted(set(a) | set(b)):
        if n in a and n in b:
            state = "identical" if a[n] == b[n] else "DIFFERENT"
        else:
            state = f"only on {'Linux' if n in a else 'Windows'}"
        print(f"  {n:<{width}}  {state:<16} {a.get(n, b.get(n))[:16]}…")
    if not common:
        sys.exit("nothing to compare")
    if bad:
        sys.exit(f"reproducibility gate FAILED: {', '.join(bad)} differ between Linux and Windows builds")
    print(f"reproducibility gate passed: {len(common)} artifacts bit-for-bit identical on Linux and Windows")


if __name__ == "__main__":
    main()
