# Handoff — 2026-12-15

Where the NixOS setup and the Rust port stand, and what to do next.

## Branches

| Branch | State | Pushed |
|---|---|---|
| `main` | Python app, unchanged (`f5f9e81`) | yes |
| `nixos-devshell` | NixOS flake, `launch.sh`, `.envrc` for both OSes (2 commits on `main`) | yes, no PR yet |
| `rust-port` | `nixos-devshell` + Rust port (3 commits: `741ab2c`, `8edb116`, `939fca4`) | **no** |

You are on `rust-port`. Working tree is clean apart from this file.

## Done

**NixOS (branch `nixos-devshell`)**
- `flake.nix` pins nixpkgs to the system's exact rev (`nixos-version --revision`), not the fleet's `nixos-26.05`: GTK with mismatched Mesa finds no GPU and fontconfig errors. After a NixOS upgrade: update the rev, `nix flake update`.
- `.envrc`: `use flake` where nix exists, Fedora's `.venv` otherwise. Fedora needs one `direnv allow`.
- `launch.sh` picks the environment per OS; `install.sh` points the app-grid launcher at it (installed on NixOS; run `./install.sh` once on Fedora).
- `.venv` is Fedora's — the repo is on the shared `/data` disk. Don't delete it.

**Rust port (branch `rust-port`)** — every feature of the Python app
- `src/core/`: scanner, renamer, conflicts, importer (`.part` + SHA-256 + atomic rename), ejector, settings (same JSON file as Python), metadata, thumbnailer.
- `src/ui/`: window, sidebar bars, grid, import bar, conflict dialogs, completion/eject. GTK-free decisions in `ui/logic.rs`.
- 78 tests, clippy clean. Includes a GTK end-to-end test (scan → select → import → Decide each) that needs a display.
- On 53 real files (ARW, RAF, DNG, TIFF, JPEG from NEX-7 / X100 / iPhone 6) metadata matches Python exactly; thumbnails match by eye.

## Open issues

1. **Python bug on `main`: Decide each imports nothing, then crashes.** `window._close_compare_dialog()` calls `close()`, which fires `cancelled` → `_discard_pending_and_return_to_ready()` empties `_pending_plan`, so `_start_import([], None)` runs and `_on_import_complete` raises `AttributeError: 'NoneType' object has no attribute 'destination'`. Reproduced with a real dialog; the tests miss it because they inject a fake. Fixed in Rust (`CompareDialog::finish`). Fix on `main` only if the Python app will be used before the switch.
2. **Not tested on a real card.** All timings are from local disk.
3. **No CR3 / ORF / RW2 samples.** Those go through the rawler fallback (metadata and thumbnails), untested. ORF has no rawler preview, so its tiles may show a placeholder.
4. **JPEG thumbnails ~20% slower than Python** (≈85 ms vs 64 ms; `jpeg-decoder` vs libjpeg-turbo). Probably hidden by USB reads; `turbojpeg` would fix it if not.
5. **Fedora build of the Rust version untested.** Needs `sudo dnf install gtk4-devel libadwaita-devel` plus a Rust toolchain.

## Next steps

1. Real import from a card with the Rust build, on a scratch destination first:
   `nix develop -c cargo run --release -- /run/media/$USER/<card>`
2. Find a CR3 / ORF / RW2 file if any camera produces them; run
   `PHOTO_SAMPLES=<dir> nix develop -c cargo test` (needs an `expected.tsv`: name, datetime|None, model|None — generate it from the Python `metadata.extract`).
3. Decide: push `rust-port` / open PRs; fix the Python Decide-each bug on `main` or not.
4. Switch over: `launch.sh` → Rust binary (`cargo build --release`, run `target/release/photo-importer`), delete `photo_importer/`, `tests/`, `pyproject.toml`, Python bits of the flake and `.envrc`; update README and CLAUDE.md; merge.

## Gotchas

- **Settings are real.** The app reads/writes `~/.config/photo-importer/settings.json`, whose destination is the NAS import folder. Any test run of the app must use a throwaway `HOME` (the end-to-end test does this).
- **rustup on NixOS breaks after GC.** Symptom: every crate fails to link with `.../gcc-ld/ld.lld: ... ld-wrapper.sh: No such file or directory`. Fix: point `~/.rustup/toolchains/stable-*/lib/rustlib/*/bin/gcc-ld/ld.lld` at the current rustup's `nix-support/ld-wrapper.sh` (`readlink -f $(which rustup)`), or reinstall the toolchain. Hit and fixed 2026-12-14; affects youtubeclipper too.
- **Flakes only see git-tracked files** — `git add` new files before `nix develop`.
- **Scanner sort is bytewise**: `DCIM/…` sorts before `a.jpg`.
- **Rust UI rule:** never hold a `RefCell` borrow of window state across a GTK call; GTK signals re-enter synchronously.

## Commands

```bash
nix develop -c cargo test                        # all Rust tests
nix develop -c cargo run --release -- [SOURCE]   # Rust app, optional folder to scan
PHOTO_IMPORTER_SNAPSHOT=/tmp/shot.png:6 …        # save a PNG of the window after 6 s
nix develop -c python -m pytest -q               # Python suite (361 tests)
./launch.sh                                      # Python app (current launcher)
```
