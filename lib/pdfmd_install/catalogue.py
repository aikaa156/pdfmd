"""Read-only catalogue for a bare --install; installation stays in the existing dispatch."""

from __future__ import annotations

import sys

from pdfmd_base import UsageError, core
from pdfmd_config.destinations import PYTHON_KINDS, destination, font_targets, python_folder, python_setting, search


def file_plan(files):
    """Sizes are unpacked bytes from the local catalogue, including licence files. A fifth item says whether the installer
    would skip the file, where it checks more than its existence."""
    lines = ["File | Bytes | Target | State"]
    sizes, missing = [], []
    for name, size, folder, previous, *skipped in files:
        sizes.append(size)
        if skipped[0] if skipped else (folder / name).is_file():
            state = "present (skip)"
        elif previous and (previous / name).is_file():
            state = f"old default (skip) {previous}"
        else:
            state = "missing"
            missing.append(size)
        lines.append(f"{name} | {size if size is not None else '?'} | {folder} | {state}")

    def total(values):
        return "?" if None in values else f"{sum(values)} bytes"

    lines.append(f"Total: {total(sizes)}    Missing: {total(missing)}")
    return "\n".join(lines)


def font_files(keys):
    from pdfmd_unicode import install

    for root, packages in font_targets(keys):
        previous = search("fonts", root)[1:]
        for key in packages:
            for item in install.PACKAGES[key]["files"]:
                yield item["name"], item.get("size"), root / key, previous[0] / key if previous else None


def ocr_files(names):
    """The language files `--install ocr:NAMES` would fetch, in its order: those named, then English and the orientation model.
    An older default folder does not count, since the installer looks only at the chosen one."""
    from pdfmd_unicode import tessdata

    folder = core.tessdata_directory()
    have = tessdata.installed(folder)
    codes = tessdata.resolve(names.split(","))
    for code in dict.fromkeys((*codes, *tessdata.ALWAYS)):
        yield f"{code}.traineddata", tessdata.LANGUAGES[code][1], folder, None, code in have


def table(request: str = "") -> str:
    from . import INSTALL_SPECS, command_text, pdf_tools, pip_command

    tools = str(core.tools_directory())
    fonts = str(core.fonts_directory())

    def show(kind):
        folder = destination(kind)
        return str(folder.absolute()) if folder else "disabled by PDFMD_CONFIG"

    def python_target(kind):
        if python_setting(kind):
            return str(python_folder(kind))
        return "Python environment running pdfmd"

    from . import programs

    def _repo(program_id: str, fallback: str) -> str:
        row = programs.by_id(program_id) or {}
        pin = row.get("pin") if isinstance(row.get("pin"), dict) else {}
        return str(pin.get("repository") or fallback)

    diagram = show("diagram")
    diagram_and_node = " + ".join(dict.fromkeys((diagram, tools)))
    calibre = (str(destination("calibre-app") / "calibre.app") if sys.platform == "darwin"
               else show("calibre") + " (Windows: winget)")
    pandoc = show("pandoc")
    typst = show("typst")
    pandoc_repo = _repo("pandoc", "jgm/pandoc")
    typst_repo = _repo("typst", "typst/typst")
    tectonic_repo = _repo("tectonic", "tectonic-typesetting/tectonic")
    git_repo = _repo("git", "git-for-windows/git")
    git_way = programs.way_for(programs.by_id("git") or {"way": "system"})
    if git_way == "download":
        git_row = (f"download: {git_repo} GitHub release (MinGit)", str(core.tools_directory() / "git"),
                   "delete git folder in tools folder")
    elif git_way == "installer":
        git_row = ("installer: Apple Command Line Tools (xcode-select --install)", "system (installer chooses)",
                   "remove Apple Command Line Tools")
    else:
        git_row = ("system package manager (e.g. apt, dnf, pacman)", "system (installer chooses)",
                   "remove with system package manager")
    rows = {
        "pikepdf": ("pip: pikepdf (PyPI)", python_target("pikepdf"), "pip uninstall pikepdf"),
        "pandoc": (f"download: {pandoc_repo} GitHub release", pandoc,
                   "delete pandoc in tools folder (or pip uninstall pypandoc_binary for an older copy)"),
        "git": git_row,
        "typst": (f"download: {typst_repo} GitHub release", typst, "delete typst in tools folder"),
        "core:tex": (f"download: {pandoc_repo} and {tectonic_repo} GitHub releases, and fonts:core",
                     " + ".join(dict.fromkeys((pandoc, tools, fonts))),
                     "delete pandoc and tectonic in tools folder (or pip uninstall pypandoc_binary for an older copy); --uninstall fonts:core"),
        "full": (f"download: {pandoc_repo} and {typst_repo} GitHub releases, and fonts:core",
                 " + ".join(dict.fromkeys((pandoc, typst, fonts))),
                 "delete pandoc and typst in tools folder (or pip uninstall pypandoc_binary for an older copy); --uninstall fonts:core"),
        "math": ("pip: pymd2pdf, matplotlib (PyPI)", python_target("math"), "pip uninstall pymd2pdf matplotlib"),
        "math:katex": ("download: KaTeX npm package; nodejs.org if needed", show("katex") + " + " + tools, "delete data/katex (shared node may be kept)"),
        "math:mathjax": ("download: MathJax npm packages, STIX Two font; nodejs.org if needed", show("mathjax") + " + " + tools,
                         "delete data/mathjax (shared node may be kept)"),
        "diagram:d2": ("download: terrastruct/d2 GitHub release", diagram, "delete d2 in tools folder"),
        "diagram:dot": ("download: @hpcc-js/wasm-graphviz (npm); nodejs.org if needed", show("graphviz") + " + " + diagram_and_node,
                        "delete graphviz folder and its launchers (shared node may be kept)"),
        "diagram:resvg": ("download: linebender/resvg GitHub release", diagram, "delete resvg in tools folder"),
        "diagram": ("download: D2/resvg GitHub releases, Graphviz npm; nodejs.org if needed", show("graphviz") + " + " + diagram_and_node,
                    "delete graphviz folder and its launchers, d2 and resvg in tools folder"),
        "calibre": ("package manager, or download: kovidgoyal/calibre GitHub release",
                    calibre,
                    "remove with package manager, or delete downloaded Calibre"),
        "fonts": ("list; fonts:NAME downloads font releases (GitHub)", fonts, "--uninstall fonts:NAME"),
        "emoji": ("download: Noto colour emoji font (GitHub)", show("emoji"), "--uninstall fonts:emoji"),
        "ocr": ("list; ocr:LANG downloads tessdata_fast (GitHub)", show("ocr-data"), "--uninstall ocr:LANG"),
        "eisvogel": ("bundled Eisvogel 3.5.1 (BSD-3-Clause)", str(destination("templates") / "installed"),
                     "delete the named install folder"),
        "template": ("pandoc-templates.org, GitHub or a URL", str(destination("templates") / "installed"), "delete the named install folder"),
        "csl": ("the CSL styles repository or a URL", str(destination("csl") / "installed"), "delete the named install folder"),
        "kit": ("list; kit:SOURCE copies a local folder or downloads a git repository", show("kits"), "--uninstall kit:NAME"),
        "translit": ("pip: pypinyin, anyascii (PyPI)", python_target("translit"), "pip uninstall pypinyin anyascii"),
        "tui": ("pip: prompt_toolkit (PyPI)", python_target("tui"), "pip uninstall prompt_toolkit"),
        "batchocr": ("pip: batchocr[md] (GitHub release), including PyMuPDF", python_target("batchocr"), "pip uninstall batchocr"),
    }
    for kind in pdf_tools.PACKAGES:
        argv = pdf_tools.command(kind)
        removal = "Windows installed apps" if argv[0] == pdf_tools.WINDOWS_COMMAND else f"remove with {argv[0]}"
        rows[kind] = (pdf_tools.preview(argv), pdf_tools.TARGET, removal)
    qpdf_download = programs.way_for(programs.by_id("qpdf") or {"way": "system"}) == "download"
    if qpdf_download:
        qpdf_repo = _repo("qpdf", "qpdf/qpdf")
        rows["qpdf"] = (f"download: {qpdf_repo} GitHub release", str(core.tools_directory() / "qpdf"),
                        "delete qpdf folder in tools folder")
    for alias, original in (("core", "full"), ("core:typst", "full"), ("cortex", "core:tex"), ("diagram:all", "diagram")):
        rows[alias] = rows[original]
    lines = ["Optional pieces (bare group names list choices; nothing is fetched by this table):", "",
             "Kind | Size | Fetch / source | Target | Removal"]
    keys = []
    if request == "emoji" or request.startswith("fonts:"):
        from pdfmd_unicode import install

        names = "emoji" if request == "emoji" else request.partition(":")[2]
        try:
            keys = install.resolve(names.split(","))
        except install.UnknownPackage as error:
            raise UsageError(f"No font package or group called {error.args[0]!r}. See --install fonts.") from None
    selected = request if request in rows else request.partition(":")[0]
    for kind, size in core.INSTALL_SIZES.items():
        if selected and kind != selected:
            continue
        source, target, removal = rows[kind]
        if kind == "fonts" and "emoji" in keys and show("emoji") != fonts:
            target = show("emoji") if len(keys) == 1 else fonts + " + " + show("emoji")
        if kind in PYTHON_KINDS and python_setting(kind):
            removal = removal.replace(removal.partition(";")[0], "remove only the named packages from the target")
        lines.append(f"{kind} | {size} | {source} | {target} | {removal}")
    lines += ["", "Install: pdfmd --install KIND. Use the Python running pdfmd for pip removal (python -m pip).",
              "Downloaded tools have no general --uninstall; delete only the named tool or folder. Shared node can stay."]
    if request in pdf_tools.PACKAGES and not (request == "qpdf" and qpdf_download):
        program = pdf_tools.command(request)[0]
        if program != pdf_tools.WINDOWS_COMMAND and not core.which(program):
            lines.append(f"Requires {program} on PATH. You can also install the tool with your system package manager.")
        lines.append("Review the command before confirming. Without a terminal use --yes to approve it.")
    if request == "pikepdf":
        specs = INSTALL_SPECS[request]
        folder = python_folder(request) if python_setting(request) else None
        lines += ["", command_text(pip_command(specs, folder))]
        if folder is None:
            lines.append("If Python is externally managed (PEP 668): "
                         + command_text(pip_command(specs, core.own_python_folder())))
    if request == "eisvogel":
        from .styles import eisvogel_bundle
        try:
            _, target, files = eisvogel_bundle()
            lines += ["", file_plan((path.name, path.stat().st_size, target, None) for path in files)]
        except (OSError, ValueError, KeyError) as error:
            raise UsageError(f"Cannot read the bundled Eisvogel template: {error}") from None
    if keys:
        lines += ["", file_plan(font_files(keys))]
    group, _, names = request.partition(":")
    if group == "ocr" and names.strip():
        from pdfmd_unicode import tessdata
        try:
            lines += ["", file_plan(ocr_files(names))]
        except tessdata.UnknownLanguage as error:
            raise UsageError(f"No Tesseract language called {error.args[0]!r}. `pdfmd --install ocr` lists them.") from None
    return "\n".join(lines)
