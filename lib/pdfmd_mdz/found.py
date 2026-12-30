"""Which `.mdz` a run without a named archive means: `pdfmd` in a folder without Markdown files, and `pdfmd report` where only report.mdz has that name.

Markdown comes first: a bare run looks here only when the folder has none, a name only when no Markdown file is called exactly so. Reads of pdfmd:
`display_path`, `name_candidates`, `priority_enabled`."""

from __future__ import annotations

import sys
import unicodedata
from pathlib import Path

from pdfmd_base import UsageError, core
from pdfmd_log import emit

from . import SUFFIX


def archives(folder: Path) -> list[Path]:
    """The archives of ``folder``, by name; hidden ones are left out."""
    try:
        return sorted((path for path in folder.iterdir() if path.suffix.casefold() == SUFFIX and not path.name.startswith(".") and path.is_file()),
                      key=lambda path: path.name.casefold())
    except OSError:
        return []


def pick(folder: Path, newest: bool = False) -> tuple[Path | None, str, list[str]]:
    """(the archive that a bare `pdfmd` builds, what it beat, warnings). Several are ranked by their names and then by age, as Markdown files are;
    nothing in them is read for it. UsageError when `--no-auto priority` leaves the choice to the person."""
    files = archives(folder)
    if len(files) < 2:
        return (files[0] if files else None), "", []
    if not newest and not core.priority_enabled(folder):
        raise UsageError(f"No Markdown files found in the current directory, and several archives: {', '.join(path.name for path in files)}\nName one of them.")
    from pdfmd_ranking import Candidate, Ranking, RankingError, choose
    from pdfmd_ranking.choice import ranking_layers

    try:
        ranking = Ranking.from_layers(ranking_layers(files, document_options={path: {} for path in files})[0])
    except RankingError as error:
        raise UsageError(f"ranking: {error}") from error
    choice = choose([Candidate(path, mtime_ns=path.stat().st_mtime_ns) for path in files], ranking, by=["newest"] if newest else None, show=core.display_path)
    if choice.winner is None:
        raise UsageError(choice.error or "No archive could be chosen.")
    return choice.winner, choice.beaten(core.display_path), [f"WARN  ranking: {text}" for text in ranking.warnings] + choice.warnings


def bare(folder: Path, newest: bool = False) -> Path | None:
    """The archive that a bare build in ``folder``, which has no Markdown file, means; says so."""
    chosen, beaten, warnings = pick(folder, newest)
    if chosen is None:
        return None
    for line in warnings:
        emit("warning", "ranking-selection", line, file=sys.stderr)
    emit("normal", "MDZ", f"AUTO MDZ   {core.display_path(chosen)}" + (f"  (over {beaten})" if beaten else ""))
    return Path(chosen.name)


def named(value: Path) -> Path | None:
    """The archive called exactly ``value`` (any case, as for Markdown files), when no file is ``value`` itself and no Markdown file has that name."""
    if value.suffix.casefold() in {".md", ".markdown", ".pdf", SUFFIX} or any(sign in value.name for sign in "*?[") or value.name in {"", "-", ".", ".."}:
        return None
    if value.exists():
        return None

    def plain(text: str) -> str:
        return unicodedata.normalize("NFC", text).casefold()

    wanted = [plain(name) for name in core.name_candidates(value.name)]
    folder = value.parent
    if any(plain(path.stem) in wanted for place in {folder, Path()} for path in place.glob("*.md")):
        return None
    found = {plain(path.stem): path for path in archives(folder)}
    return next((found[name] for name in wanted if name in found), None)
