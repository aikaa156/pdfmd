"""The files around one Quarto run: when it needs a scratch copy of the document, where the result is, and what goes away again.

Quarto names its intermediates (`.tex`, `.log`, `NAME_files/` ...) after its input, writes them beside it and deletes most of them
afterwards. A file of the person's own with such a name would be gone, so the run then gets a copy with a name nobody has.
"""

import os
import re
import shutil
import signal
import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

# What a LaTeX or Typst run of Quarto writes beside its input, and deletes.
INTERMEDIATES = (".tex", ".typ", ".log", ".aux", ".toc", ".out", ".lof", ".lot", ".nav", ".snm", ".vrb", ".bbl", ".bcf", ".blg", ".idx",
                 ".ilg", ".ind", ".run.xml", ".synctex.gz")
KEEPS_RE = re.compile(r"^[ \t]*keep-(tex|typ)[ \t]*:[ \t]*(?:true|yes|on)\b", re.MULTILINE | re.IGNORECASE)
TEX_UNSAFE_RE = re.compile(r"[ <>()|:&;#?*'\\/]")          # Quarto writes `my doc.qmd` through `my-doc.tex`
CREATED_RE = re.compile(r"^Output created:[ \t]*(.+?)[ \t]*$", re.MULTILINE)


def _tex_stem(source: Path) -> str:
    return TEX_UNSAFE_RE.sub("-", source.stem)


def _project(source: Path) -> "tuple[Path, Path] | None":
    """The folder of the Quarto project ``source`` is in, and its settings file."""
    return next(((folder, folder / name) for folder in source.absolute().parents for name in ("_quarto.yml", "_quarto.yaml")
                 if (folder / name).is_file()), None)


def kept_kinds(source: Path, text: str) -> set:
    """`.tex` and `.typ`, as far as the document or its project asks Quarto to keep them: such a file is Quarto's own."""
    project = _project(source)
    if project:
        text += "\n" + project[1].read_text(encoding="utf-8", errors="replace")
    return {f".{name.lower()}" for name in KEEPS_RE.findall(text)}


def would_lose(source: Path, output: Path, text: str) -> bool:
    """Whether a run on ``source`` itself would write over or delete a file that is not its output."""
    beside, default = source.parent / output.name, source.with_suffix(output.suffix)
    if any(path.resolve() != output.resolve() and os.path.lexists(path) for path in (beside, default)):
        return True
    if output.suffix.lower() != ".pdf":
        return False
    kept = kept_kinds(source, text)
    return any(os.path.lexists(source.parent / (stem + suffix)) for stem in {source.stem, _tex_stem(source)}
               for suffix in INTERMEDIATES if suffix not in kept)


def result_of(rendered: Path, said: str) -> "Path | None":
    """The file the run made: where Quarto says it is (a project's `output-dir`), or where it was asked for. None: there is none."""
    for name in reversed(CREATED_RE.findall(said)):
        path = rendered.parent / name
        if path.name == rendered.name and path.is_file():
            return path
    return rendered if rendered.is_file() and rendered.stat().st_size else None


def carry_files(made: Path, output: Path, input_file: Path, source: Path) -> None:
    """Bring the `NAME_files` folder that ``made`` refers to beside ``output``, under the name Quarto gives it for ``source``."""
    folder = made.parent / f"{input_file.stem}_files"
    target = output.parent / f"{source.stem}_files"
    if not folder.is_dir() or folder.resolve() == target.resolve():
        return
    data = output.read_bytes()
    if data.startswith((b"%PDF-", b"PK")):
        return
    plain = output.suffix.lower() in (".tex", ".typ")
    old, new = ((name if plain else quote(name)).encode() for name in (folder.name, target.name))
    if old not in data and folder.name.encode() not in data:
        return
    shutil.copytree(folder, target, dirs_exist_ok=True)
    if folder.name != target.name:
        output.write_bytes(data.replace(old, new))


def clear(staged: Path, source: Path, wanted) -> None:
    """Remove what a run left under the scratch name; a file of the ``wanted`` kinds gets the document's name instead."""
    for path in list(staged.parent.iterdir()):
        if not path.name.startswith((f"{staged.stem}.", f"{staged.stem}_")):
            continue
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path, ignore_errors=True)
        elif path.suffix in wanted:
            path.replace(source.parent / ((_tex_stem(source) if path.suffix == ".tex" else source.stem) + path.suffix))
        else:
            path.unlink(missing_ok=True)
    project = _project(staged)
    if project:                                 # `execute: freeze` keeps results by the document's name
        shutil.rmtree(project[0] / "_freeze" / staged.absolute().parent.relative_to(project[0]) / staged.stem, ignore_errors=True)


@contextmanager
def ending_cleans_up():
    """While a run lasts, being told to end (SIGTERM, a closed terminal) unwinds like Ctrl-C, so the run and its files go too."""
    kept = {}

    def told(number, frame):
        sys.exit(128 + number)

    if threading.current_thread() is threading.main_thread():
        for name in ("SIGTERM", "SIGHUP"):
            number = getattr(signal, name, None)
            if number is not None and signal.getsignal(number) is signal.SIG_DFL:
                kept[number] = signal.signal(number, told)
    try:
        yield
    finally:
        for number, handler in kept.items():
            signal.signal(number, handler)
