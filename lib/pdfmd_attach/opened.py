"""Which files the engine opened (v3.35.226): `--attach-source` looks for file names in the text, and a name that a macro puts
together (`\\fig{one}` for `figs/one.pdf`) or a table that a macro reads because it lies beside a picture is not in the text.
The engine knows: LaTeX's `-recorder`, Tectonic's `--makefile-rules`, Typst's `--deps`. The list lives in `core.BUILD["read"]`:
None when no source is attached (then no engine is asked), else (folder it ran in or None, name) pairs of the last run that
made a PDF. `pdfmd_buildinfo.build` (Pandoc starts the engine) and `pdfmd_tex` (pdfmd starts it) fill it in.

Reads of pdfmd's names: `core.BUILD`, `core.which`, `core.typst_version`, `core.cache_root`, `core.LOCAL_CACHE_DIRNAME`."""

from __future__ import annotations

import json
import os
import re
import tempfile
import subprocess
from functools import lru_cache
from pathlib import Path

from pdfmd_base import core

RECORDER_ENGINES = frozenset({"lualatex", "xelatex", "pdflatex", "latexmk"})
LISTING_ENGINES = RECORDER_ENGINES | {"tectonic", "typst"}
LIST_NAME = "pdfmd-read.txt"
# Pandoc copies a document's pictures here before the engine runs, under the name the document gives them where it can
PANDOC_MEDIA = re.compile(r"(?:^|/)media-[0-9a-f]{8,}/(.+)$")
PANDOC_OWN = frozenset({"input.tex", "texput.tex"})
FONT_SUFFIXES = frozenset({".ttf", ".otf", ".ttc", ".otc", ".pfb", ".tfm", ".vf", ".map", ".enc", ".fmt"})
ENGINE_FOLDERS = re.compile(r"texmf-(?:dist|var|config|sysvar|sysconfig)$|\.?texlive\d*$|.*(?:miktex|tectonic).*|luatex-cache$",
                            re.IGNORECASE)


def begin(wanted: bool) -> None:
    core.BUILD["read"] = [] if wanted else None


def wanted() -> bool:
    return core.BUILD.get("read") is not None


def list_options(engine: str, folder: Path) -> list[str]:
    """What asks ``engine`` for its list; LaTeX writes it beside its log, the others into ``folder``."""
    if engine in RECORDER_ENGINES:
        return ["-recorder"]
    target = (Path(folder) / LIST_NAME).as_posix()
    if engine == "tectonic":
        return [f"--makefile-rules={target}"]
    if engine == "typst":
        return [f"--deps={target}"] if core.typst_version() >= (0, 14) else [f"--make-deps={target}"]
    return []


def _rule_names(text: str) -> list[str]:
    """The prerequisites of a Makefile rule: spaces in a name are escaped, a colon of a drive is not a separator."""
    _, _, names = text.replace("\\\r\n", " ").replace("\\\n", " ").partition(": ")
    return [re.sub(r"\\([ #$:])", r"\1", name).replace("$$", "$") for name in re.findall(r"(?:\\[ #$:]|\S)+", names)]


def keep_list(listing: Path) -> None:
    """Take over what ``listing`` (a `.fls`, a Makefile rule or Typst's JSON) names; a list that is not there leaves none."""
    found: list[tuple[str | None, str]] = []
    try:
        text = listing.read_text(encoding="utf-8", errors="replace")
        if listing.suffix == ".fls":
            folder = next((line[4:].strip() for line in text.splitlines() if line.startswith("PWD ")), None)
            names = [line[6:].strip() for line in text.splitlines() if line.startswith("INPUT ")]
        else:
            folder = None
            names = json.loads(text).get("inputs") or [] if text.lstrip().startswith("{") else _rule_names(text)
    except (OSError, ValueError, AttributeError):
        names, folder = [], None
    for name in dict.fromkeys(names):
        found.append((folder, name))
        plot = Path(os.path.join(folder or "", name)).with_suffix(".deps")      # a plot drawn before: what its own run read
        if name.lower().endswith(".pdf") and plot.is_file():
            try:
                found.extend((None, item) for item in json.loads(plot.read_text(encoding="utf-8")) if item != "__roots__")
            except (OSError, ValueError):
                pass
    core.BUILD["read"] = list(dict.fromkeys(found))


@lru_cache(maxsize=None)
def own_tex_trees() -> tuple[Path, ...]:
    """The TeX trees a person fills: TEXMFHOME and TEXMFLOCAL."""
    kpsewhich = core.which("kpsewhich")
    trees = []
    for variable in ("TEXMFHOME", "TEXMFLOCAL") if kpsewhich else ():
        try:
            value = subprocess.run([kpsewhich, "-var-value", variable], capture_output=True, encoding="utf-8", errors="replace",
                                   timeout=30).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
        trees += [Path(item) for item in value.split(os.pathsep) if item and os.path.isabs(item)]
    return tuple(trees)


def _under(path: Path, folder: Path) -> bool:
    return path.is_relative_to(folder) or path.resolve().is_relative_to(folder.resolve())


def _temporary(path: Path) -> bool:
    """Whether a file lies in a folder that pdfmd made for a build: `.pdfmd-*` anywhere, `pdfmd-*` in the system's temporary folder
    only, because a person may call a folder of their own so."""
    if any(part.startswith(".pdfmd-") for part in path.parts):
        return True
    root = Path(tempfile.gettempdir()).resolve()
    return path.resolve().is_relative_to(root) and any(part.startswith("pdfmd-") for part in path.resolve().relative_to(root).parts)


def opened_files(document: Path, base: Path) -> tuple[list[Path], list[Path]]:
    """(files of the project or of a folder of the person's, files of their own TeX tree) that the engine opened, in its
    order. What belongs to the engine, to pdfmd or to a folder that is gone (Pandoc's copies) is left out."""
    from pdfmd_attach import BUNDLE_SKIP_SUFFIXES, tex_distribution_roots

    mine: list[Path] = []
    tree: list[Path] = []
    program = Path(__file__).resolve().parents[1]
    cache = Path(core.cache_root())
    for folder, name in core.BUILD.get("read") or ():
        name = name.replace("\\", "/") if os.name == "nt" else name
        copied = PANDOC_MEDIA.search(name)
        if copied:
            name = copied[1]
            if name in PANDOC_OWN:
                continue
        path = next((item for root in dict.fromkeys((folder or document.parent, document.parent, base))
                     if (item := Path(os.path.abspath(os.path.join(root, name)))).is_file()), None)
        if path is None or path.suffix.lower() in FONT_SUFFIXES and not path.is_relative_to(base):
            continue
        if not path.is_relative_to(base) and path.resolve().is_relative_to(base.resolve()):
            path = base / path.resolve().relative_to(base.resolve())           # /tmp is /private/tmp to the engine
        if path.name.lower().endswith(BUNDLE_SKIP_SUFFIXES) or path == document or (
                f"/{core.LOCAL_CACHE_DIRNAME.as_posix()}/" in path.as_posix() or _under(path, cache)):
            continue
        if path.is_relative_to(base):
            target = mine
        elif any(path.is_relative_to(root) for root in own_tex_trees()):
            target = tree
        elif (_under(path, program) or any(_under(path, root) for root in tex_distribution_roots())
              or any(ENGINE_FOLDERS.fullmatch(part) for part in path.parts) or _temporary(path)):
            continue
        else:
            target = mine
        if path not in target:
            target.append(path)
    return mine, tree
