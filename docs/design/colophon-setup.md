# Design: Colophon's installer, first window and programs (draft 1, public-safe body)
True as of pdfmd 3.36.85 and Colophon 0.6.48 (2026-12-29: checked Pandoc download and mandatory checksums built; `programs.json`, jobs, first window and installer remain open).
Words, sizes and drawings are the maintainer's; what counts for the code is here. What is a proposal says so.

## 1. Current truth (one screen)
- There is no published installer for Colophon. An earlier one for Windows carried Pandoc and Typst inside; it never went out and is dropped (2026-12-29), its reader-only variant with it.
- **The new one only copies** Colophon, pdfmd and a Python of their own. Every choice stands in Colophon's first window, the same drawing for Windows and the Mac, so nobody gets a program without having ticked it.
- What exists to build on: `pdfmd --install` (lib/pdfmd_install) with its folders (`tools-dir`), the program settings `pandoc-path`, `typst-path` and so on (lib/pdfmd_engines/tools.py), `--doctor`, and the
  server's jobs (lib/pdfmd_serve/jobs.py).
- What stands in the way: `programs.json`, job-backed downloads and the first window are not built yet (`--install pandoc` as a checked download without pip and mandatory SHA-256 checksums for all program downloads are built as of 3.36.85).
- Nothing may cost money: no signature on Windows until 4.0, no store.

## 2. Order of work
Before the next release: the checked Pandoc, the list, the jobs, the first window, the installer, in this order. The live view without Pandoc, the programs under More, removal and the Mac come after it.
Nobody outside tries Colophon on Windows with the installer before it is built; then contributors do.

### Pandoc as a checked download
Built (3.36.85, `lib/pdfmd_install/__init__.py` and `lib/pdfmd_install/pins.py`). Pandoc (30 to 46 MB) comes from `jgm/pandoc`'s latest GitHub release into pdfmd's tools folder (`destination("pandoc")`, overridden by `pandoc-dir`), as Typst does, for Windows (x86_64, also used on Windows ARM), macOS (arm64 and x86_64) and Linux (amd64 and arm64), with the SHA-256 that GitHub lists and no `pip` call.
- **No download without a checksum.** `download_file()` refuses any missing or malformed SHA-256, and every program installer (Pandoc, Typst, Tectonic, D2, resvg, Node, Calibre, Windows Ghostscript) resolves its asset through `checked_asset()` and stops with `install-no-checksum` when no SHA-256 can be verified.
- **Pinned-release fallback.** `lib/pdfmd_install/pins.py` (refreshed by `scripts/pin_programs.py [--check|--write]`) holds pinned versions, asset names and SHA-256 digests for Pandoc, Typst and Tectonic. When GitHub's release list cannot be read (403, 429, offline API), is unusable (empty/null assets, error object, or a new release missing this machine's file yet), or omits a digest, the pinned file is fetched from its fixed release URL and verified against the pinned SHA-256, emitting `install-pinned-release` — unless a working copy of the same or newer version is already in pdfmd's own folder, which is kept as-is.
- **Slow networks.** On an interactive terminal, downloads rewrite one progress line (`N of M MB`) at most twice a second (silent on non-TTY, quiet runs and `--json`); `download_file()` also takes an optional `progress(received, total)` callback for the upcoming job runner. Each socket read carries the `open_url()` timeout (120 s) and reports how far it came; `IncompleteRead` or fewer bytes than `Content-Length` is classified as `offline` (`broke off after N of M MB`), never `damaged`.
- **Search order and legacy copies.** Tool lookup keeps `*-path` settings, `PATH`, pdfmd's own copy, then usual install folders (`use_managed_tools()` runs before `use_tex_install()` and `use_found_tools()`). `--install pandoc` and its groups (`core`, `core:typst`, `full`, `core:tex`, `cortex`) use the checked download; existing `pypandoc_binary` copies remain usable (including under an earlier `pandoc-dir/<major.minor>/`).
- `extract_executable()` extracts only the single regular executable (importing `lzma` lazily so a Python without `_lzma` still starts and unpacks non-`.tar.xz` archives; refusing damaged/truncated archives, links, and oversized or deceptive bombs above `install-max-mb`, default 512 MB), stages it beside the destination, starts it once with `--version` via `probe_executable()` under `install-probe-timeout` (default 60 s, 0 = no limit, machine setup only) before atomically replacing an existing copy, and classifies failures with `ProgramInstallError.reason` (`damaged`, `broken`, `no-room` including `EDQUOT`, `blocked`, `offline`, `no-checksum`) without advising to switch protections off (suggesting `GITHUB_TOKEN` only on HTTP 403/429). Temporary cleanup swallows `OSError` so locked files never fail a good install or mask an error.
- Left to verify: real runs on Windows (including replacing a running `pandoc.exe`) and Linux.

### One list of programs
Not built. `programs.json`, one list that `--install`, `--doctor`, the first window and the Kits page read. Nobody keeps a second list; a test holds that every row in the first window is in it.
- A row: id, goal, name, size for each system, way (checked download, Python package, the program's own installer, only a link), address or package, what it needs, licence, and whether it is ticked, shown or left out at the start.
- The words stand in the page's file of words, not in the list.
- **git is a row**: after Pandoc and before the programs for PDFs, not ticked. On Windows it is MinGit from Git for Windows' release (about 40 MB, checked); on a Mac Apple's own installer is opened, since
  git comes with Apple's command line tools. pdfmd needs git for kits from outside GitHub, and later for History; whoever leaves it out gets the same offer there.

### Downloads as jobs
Not built. The server fetches programs as jobs, one after another: bytes so far, Stop for each, a reason when one fails (the others go on). Closing the window stops nothing. Only programs of the list can be
asked for, by their id, never an address from the page. The free space is looked at first.

### The first window
Partly built. The window itself is in the page (`gui/web/js/setup.js`, its words in `gui/web/words/en.json`, shown by `index.html?setup=1`; tests/test_web_setup.py). Open: the server's answers it relies
on (`/api/programs`, with "Downloads as jobs"), the shells that open it the first time and pick files for it (`__colophonHost.pick`), the line about a running download once it is closed, and its rows under
File > Kits…. It comes once, when Colophon starts without a file for the first time; File > Kits… has the same rows later.
- One column: Pandoc (ticked), git (not ticked), for PDFs Typst (ticked) and Tectonic (not ticked). TinyTeX, LibreOffice and the lines under More follow when they can be fetched: **a row stands there only when
  Colophon can fetch that program.**
- Without Pandoc the rows that need it lose their box and say so. Programs that are there already show a tick and their version; one that is too old is offered again.
- One folder for all downloads, always in sight with its free space; Change… picks another. TeX fails in a path with letters outside English or with spaces, so the choice avoids one.
- "I Have It Already…" for each program: a file or folder is picked, started with `--version` and kept as the program's `-path` setting. git, Tectonic, TeX, Calibre and qpdf have no such setting yet.
  What a person showed is never changed, updated or removed.
- A program that the system refuses to start is said to be blocked, with what still works. Nothing advises switching a protection off.
- As long as the live view needs Pandoc, the window does not say otherwise.

### The Windows installer
Not built. Inno Setup, one page, no choice of folder, no page at the end: Colophon opens by itself. For the person who runs it, without an administrator.
- The packed Python is closed to every other one on the PC (its `._pth` file names all its folders); archives are taken only with the SHA-256 written down for them; pdfmd is packed from a commit, not from the working tree.
- Open With for the file types that are ticked, never the default program; only `.mdz`, `.kit` and `.hst` may become Colophon's own. The cheaper form is Inno's own list of tasks.
- WebView2 comes by Microsoft's small bootstrapper when it is missing.
- An update asks nothing again. Whether Colophon asks about unsaved texts when the installer closes it is tried first.

### The programs under More
Not built, after the release: TinyTeX (somebody has to run `tlmgr install` for a missing package; pdfmd names the command), LibreOffice and Calibre by their own installers, the Python packages (pip run from its
own wheel, since the packed Python has none), Mermaid inside the page. First the fault that `--doctor` sees RDKit in pdfmd's own Python folder and a build does not.

### Removal and the Mac
Not built, after the release. Removing leaves texts always and settings unless ticked; downloaded programs go unless a pdfmd in the terminal uses them, and shown ones stay. On the Mac, Python and pdfmd have to be
inside the app first; then a disk image with the steps for opening an unsigned app.

### The live view without Pandoc
Not built, after the release, and before search and long texts in the live view, which change the same place. The page's own reader (`gui/web/preview`) draws the live view and a plain PDF when Pandoc is missing. It
lacks the title block, jumping between text and view, and print styles. Nothing new may need the built-in renderer, which leaves the wheel at 4.0.

## 3. Work that contributors do by themselves
On Windows, one pull request for each piece, without version numbers and changelog entries: memory with many PDF tabs; the reader's states and dark look; the print window (colophon.md: "PDF reader: states,
look and menu", "Standalone PDF reader", "Print preview and output"). None of it holds up a release. Left alone by them: the reader's box of tool options and the pens at the side until the colour picker is
there, everything of this file, the live view, History, and editing Markdown in the rendered view (not before 0.7).

## 4. Rules not to re-ask
The installer carries no Pandoc and no Typst. No download without a checksum. No signature that costs money. No Kazakh interface for now; no Russian words before the author has read them.
