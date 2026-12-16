# macOS software without a Mac

**A native macOS application, compiled, signed and packaged on Linux and Windows build agents of the free Azure DevOps tier. No Mac, no macOS agent, no Xcode, no Apple SDK.**

This repository is a reusable template and a working proof. The example app, **Lumen**, is a native AppKit application: real `NSWindow`, vibrancy, SF Symbols, menu bar, Dark Mode, About panel. Every push produces:

| Artifact | What it is |
|---|---|
| `Lumen-<ver>-macos-universal` | one monolithic Mach-O executable, Apple Silicon **and** Intel (Universal 2) |
| `Lumen-<ver>-macos-arm64` | monolithic executable, Apple Silicon only |
| `Lumen-<ver>-macos-x86_64` | monolithic executable, Intel only |
| `Lumen-<ver>-macos.pkg` | installer package: puts `Lumen.app` in `/Applications`, with welcome, licence and conclusion pages |
| `Lumen-<ver>-macos.dmg` | compressed disk image: `Lumen.app` next to an `Applications` link, custom volume icon |
| `SHA256SUMS` | checksums of the above |

"Monolithic" means each executable links nothing but `/usr/lib/libSystem.B.dylib`, which every Mac has. The pipeline fails if anything else sneaks in.

## How it works

```
 src/main.c ──zig cc──► arm64 Mach-O ─┐
            ──zig cc──► x86_64 Mach-O ─┴─ macpack.lipo ──► Universal 2 ──► Lumen.app ──rcodesign──► signed
                                                                                │
                              macpack.flatpkg (Bom + cpio Payload + XAR) ◄──────┤──► .pkg
                       mkfs.hfsplus + libdmg-hfsplus (Mozilla's recipe) ◄───────┘──► .dmg
```

| Step | FLOSS tool | Replaces |
|---|---|---|
| Compile and link for macOS | [Zig](https://ziglang.org) 0.16 (`zig cc`), which ships libSystem stubs | Xcode, Apple clang, `ld64`, macOS SDK |
| Reach AppKit without SDK headers | `src/objc_rt.h`: `dlopen` + typed `objc_msgSend` | `#import <Cocoa/Cocoa.h>` |
| Universal 2 merge | `tools/macpack/macho.py` (byte-identical to `llvm-lipo`) | `lipo` |
| App icon | [resvg](https://github.com/linebender/resvg) + `macpack/icns.py` | `iconutil`, `actool` |
| Code signing (ad-hoc or Developer ID), notarization | [rcodesign](https://github.com/indygreg/apple-platform-rs) | `codesign`, `notarytool`, `stapler` |
| Installer `.pkg` | `macpack/flatpkg.py`: Bom (byte-identical to bomutils `mkbom`), cpio, XAR | `pkgbuild`, `productbuild` |
| Disk image `.dmg` | `hfsprogs` + [libdmg-hfsplus](https://github.com/mozilla/libdmg-hfsplus), as Firefox does | `hdiutil` |

Everything in `tools/` is standard-library Python, so Linux and Windows run the same code. **They also produce the same bytes:** the `Verify` stage compares the SHA-256 of every artifact built on both hosts and fails the run if one differs.

### The pipeline (`azure-pipelines.yml`)

| Stage | Agent | Does |
|---|---|---|
| Build | `ubuntu-24.04` | executables + `.pkg` + `.dmg`, then verification with independent tools (`llvm-otool`, bomutils `mkbom`, GNU `cpio`, 7-Zip, libdmg) |
| Build | `windows-2025` | executables + `.pkg`, same verification where the tools exist |
| Verify | `ubuntu-24.04` | reproducibility gate (Linux = Windows, bit for bit), publishes the `macos-release` artifact |
| Publish | `ubuntu-24.04` | mirrors `main` to this GitHub repository; on a `v*` tag, creates the GitHub release with the files above |
| Acceptance *(opt-in)* | `macOS-15` | plays the **customer's** Mac: installs the `.pkg`, mounts the `.dmg`, runs every binary, renders screenshots. It never builds anything. |

The pipeline runs in a private Azure DevOps project on the free tier: 1 Microsoft-hosted job, 1,800 minutes a month, about 10–15 minutes per run. It is private because Azure DevOps stopped offering public projects to organisations that had none ([Sprint 260](https://learn.microsoft.com/azure/devops/release-notes/2025/sprint-260-update)). GitHub is the public face. Publishing there needs one secret pipeline variable, `GITHUB_MIRROR_TOKEN`: a fine-grained GitHub token with *Contents: read and write* on this repository. Without it, the Publish stage skips itself.

The acceptance stage is off by default, because the claim is about building and delivering. Tick *Consumer acceptance test* when you queue a run to get Apple's own `codesign`, `installer` and `hdiutil` checking the result.

To test a release that is already published, queue a run with *releaseTag* set, for example `v1.0.0`. Only the acceptance stage runs, and it uses the files downloaded from that GitHub release: the exact bytes users get. Publishing never replaces an existing release, so queuing a tag again is safe.

## Build locally (Linux or Windows)

```sh
python tools/bootstrap.py            # pinned Zig, rcodesign, resvg into .tools/, SHA-256 checked
python tools/build.py                # -> dist/
python tests/verify_dist.py          # independent checks
```

For the `.dmg` on Linux, first install the HFS+ tools and run `apt install hfsprogs cmake build-essential zlib1g-dev libbz2-dev liblzma-dev libssl-dev`. Then use `bootstrap.py --dmg` and `build.py --dmg`. Requires Python 3.11+.

## Make it your app

1. Edit `app.toml`: name, bundle id, version, minimum macOS, copyright, source URL.
2. Replace `src/` with your code. C via `zig cc` is shown here. Any language with a macOS cross-compiler fits the same slot:
   - Zig itself
   - Rust with `cargo-zigbuild`
   - Go with `CGO_ENABLED=0`
3. Replace `assets/icon.svg` and the installer pages in `packaging/installer/`.
4. Pin newer tools in `toolchain.toml` (URL + SHA-256).

## Installing an ad-hoc signed build

Without an Apple Developer ID, macOS lets people run the app but makes them confirm it once:

- **.dmg or .pkg from a browser:** open it, dismiss the warning, then *System Settings → Privacy & Security → Open Anyway*.
- **Standalone executable:** download it from a terminal, because `curl` sets no quarantine flag:

  ```sh
  curl -LO <url>/Lumen-1.0.0-macos-universal && chmod +x Lumen-1.0.0-macos-universal && ./Lumen-1.0.0-macos-universal
  ```

To remove the prompt entirely, queue the pipeline with *Sign with Developer ID and notarize*. This needs an Apple Developer Program membership ($99/year). Signing and notarization still run on Linux through rcodesign; no Mac is involved. You provide:

- **secure files:** `developer_id_application.p12`, `developer_id_installer.p12`, `notary_api_key.json` (made with `rcodesign encode-app-store-connect-api-key`)
- **variable group `apple-signing`:** `MACOS_APP_P12_PASSWORD`, `MACOS_INSTALLER_P12_PASSWORD`

## Honest limits

- **SDK headers:** Zig's macOS target carries libSystem headers and `.tbd` stubs derived from Apple's open-source releases. It does not carry the proprietary framework SDK. AppKit is reached at run time through the Objective-C runtime, which every Mac has.
- **No Interface Builder:** `.xib` and `.storyboard` files, asset catalogs and Metal shader libraries still need Apple's compilers. Build the UI in code, as `src/main.c` does.
- **Gatekeeper:** an ad-hoc signature satisfies Apple Silicon's rule that all code is signed. It does not satisfy Gatekeeper, which wants Developer ID plus notarization.
- **Testing:** a Linux or Windows agent cannot run the app. The build stages verify structure; the opt-in acceptance stage proves behaviour on a real macOS.

Licence: MIT (`LICENSE`). Third-party tools keep their own licences and are downloaded at build time, not vendored.
