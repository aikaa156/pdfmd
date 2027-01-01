"""The folder in which an opened `.mdz` is edited (docs/design/mdz.md, "The working folder").

Each opened archive has a folder of its own in pdfmd's data folder (`studio/mdz/`), outside the cloud, with the surroundings that `pdfmd x.mdz` gives a build:
the settings that travel in the archive above the project, `used/`, `tex/` and `kits/` beside it. `save` keeps the record and the entries that were not unpacked beside
the project; this module adds what belongs to one opening: whether it is protected, whether its code may run, and that a program has it open. The lock is the
system's own, so it ends with the program: a folder without one, with something in it that was not saved, was left by a crash.

Two permissions, never one: `allow_editing` and `allow_code`. A file that a program runs by itself is not in the folder until its code may run.
Reads `core.display_path` and `core.atomic_write_text`."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import time
from pathlib import Path

from pdfmd_base import core

from . import FOREIGN, HELD, allow_only, allowed_in
from .container import BLOCK, MdzError, read, read_file
from .manifest import MARKDOWN, NAME, Manifest, parse
from .confine import begin
from .kits import enter
from .latex import LOOKED_INTO
from .named import FRONT, NOTHING, named_code, names_in
from .route import BESIDE, entry_of, limits, runs_by_itself, texinputs_with_dir, unpack_build_layout
from .save import OpenRecord, SaveResult, changes, close_editing, load_record, open_for_editing, record_path_for, release, save_back
from .trust import CodeItem, archive_digest, code_digest, code_item, inspect_code, is_foreign, latex_item, may_edit, record_editing, remember_trust, trusted_bytes
from .writer import is_working_file

STATE = "workspace.json"
LOCK = "lock"
CLOSED = "closed"          # in a folder that was closed and could not be taken away


class InUse(Exception):
    """The archive is open already: in another window or another program."""


class CodeChanged(Exception):
    """The code is not what the person was asked about."""


def _take_away(root: Path) -> None:
    """Removes a closed folder. Windows keeps one that another program works in or holds open: it is marked then, and the next opening tries again."""
    shutil.rmtree(root, ignore_errors=True)
    if root.is_dir():
        try:
            (root / CLOSED).touch()
        except OSError:
            pass


def _lock(root: Path):
    """The open lock file, or None when a program has the folder open."""
    handle = (root / LOCK).open("a+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


class Workspace:
    def __init__(self, root: Path, folder: Path, record: OpenRecord, lock, *, protected: bool, code: str, why: str = "", recovered: bool = False):
        self.root, self.folder, self.record, self._lock = root, folder, record, lock
        self.protected = protected          # to read only, until the person chooses to edit
        self.why = why                      # why it is foreign: the system's mark, or "not-saved-here"
        self._code = code                   # "own" | "held" | "once" | "always"
        self.recovered = recovered          # left by a program that ended without closing it
        self.chosen: str | None = None      # the main document that the person chose; the next save makes a Markdown file of them the archive's first
        self._ours: bool | None = None
        self._digests: dict[Path, tuple] = {}
        self._written: dict[Path, tuple] = {}
        self._named: dict[tuple, tuple] = {}
        self._written_latex: dict[Path, tuple] = {}

    @property
    def archive(self) -> Path:
        return Path(self.record.archive_path)

    @property
    def name(self) -> str:
        return self.archive.stem

    # ---- the first file -----------------------------------------------------------------------------------------------------

    def first(self) -> tuple[str | None, str, list[str]]:
        """The file that the archive opens first, by the rules of MDZip and never by pdfmd's ranking for folders, and why; without one the Markdown files to choose from."""
        entry, name, named = self.record.entry, self.archive.name, self.record.entry_named
        if entry and (self.folder / entry).is_file():
            return entry, f"the first file of {name}", []
        texts = sorted((path.relative_to(self.folder).as_posix() for path in self.folder.rglob("*") if path.suffix.lower() in MARKDOWN and path.is_file() and not path.is_symlink()
                        and not is_working_file(path.name) and ".backups" not in path.parts), key=lambda text: (text.count("/"), text.casefold()))
        if named:
            near = next((text for text in texts if text.casefold() == named.casefold()), None)
            return None, f"{name} names {named} as its first file, which is not in it" + (f" ({near} is)" if near else ""), texts
        return None, f"{entry}, the first file of {name}, is not there any more" if entry and entry not in self.record.not_unpacked else \
            f"{name} does not say which of its files is the first", texts

    def whole_of(self, path: Path, document_of) -> str | None:
        """The name of the document that the text ``path`` is a part of (``document_of``), in an archive of pdfmd's own: its parts are read from the folder of the
        document, so what they name is looked for there as well. MDZip has no parts; in any other archive a text stands for itself."""
        if self._ours is None:
            try:
                self._ours = parse(self.record.held(NAME)).ours
            except MdzError:                    # no manifest, or one that cannot be read
                self._ours = False
        document = document_of(path) if self._ours else None
        return document.resolve().relative_to(self.folder).as_posix() if document is not None else None

    def choose(self, name: str | None) -> None:
        self.chosen = name
        self._keep()

    def _new_first(self) -> str | None:
        """The choice that is not in the archive yet. Only a Markdown file can be its first; any other document is the main one as long as the window is open."""
        name = self.chosen
        return name if name and name != self.record.entry and name.lower().endswith(MARKDOWN) and (self.folder / name).is_file() else None

    # ---- what may be done --------------------------------------------------------------------------------------------------

    def code(self) -> list[CodeItem]:
        """The code of the project as it is now: what lies in the folder and beside it, and what is held back from it."""
        found: dict[str, CodeItem] = {}
        files: dict[str, Path] = {}
        for name, entry in self.record.entries.items():
            if entry.get("reason") == "held":
                found[name] = code_item("auto-run", name, self.record.held(name))
        for top, above in (*((self.root / name.split("/")[1], name) for name in BESIDE), (self.folder, "")):
            for path in sorted(top.rglob("*")):
                if path.is_file() and not path.is_symlink():
                    files[above + path.relative_to(top).as_posix()] = path
        # what lies above the project is settings of the archive too; it is read for names under a name of its own
        above_files = {f"pdfmd/above/{path.relative_to(self.root).as_posix()}": path for path in sorted((self.root / "mdz").rglob("*.yaml"))
                       if self.folder not in path.parents and path.is_file() and not path.is_symlink()}
        named = named_code([*files, *above_files], lambda name, settings: self._names({**above_files, **files}[name], name, settings))
        for name, path in files.items():
            kind = "auto-run" if runs_by_itself(name) else {".lua": "lua", ".qmd": "quarto"}.get(path.suffix.casefold()) or ("lua" if name in named else None)
            if kind:
                found[name] = code_item(kind, name, path.read_bytes())
        written = [item for name, path in sorted({**above_files, **files}.items()) if name.casefold().endswith(LOOKED_INTO) for item in self._latex(path, name)]
        return [*(found[name] for name in sorted(found)), *written]

    def _latex(self, path: Path, name: str) -> list[CodeItem]:
        """The LaTeX of a file that a question would show, remembered while the file stays the same."""
        found = path.stat()
        stamp = (found.st_size, found.st_mtime_ns, found.st_ino)
        if self._written_latex.get(path, (None,))[0] != stamp:
            self._written_latex[path] = (stamp, latex_item(name, path.read_bytes()))
        return self._written_latex[path][1]

    def _names(self, path: Path, name: str, settings: bool) -> tuple:
        """What the file names as code and as settings. A window asks every few seconds, so a file whose size and time stay is not read again."""
        found = path.stat()
        stamp = (found.st_size, found.st_mtime_ns, found.st_ino)
        if self._named.get((path, settings), (None,))[0] != stamp:
            with path.open("rb") as handle:
                start = handle.read(BLOCK)
                says = names_in(name, start + handle.read(), settings=settings) if settings or FRONT.match(start) else NOTHING
            self._named[path, settings] = (stamp, says)
        return self._named[path, settings][1]

    def waiting(self) -> list[CodeItem]:
        """The code that may not run and that a question would show: all of it, or what came in the archive and was not in the question that was answered."""
        return self._waiting(self.code())

    def _waiting(self, items: list[CodeItem]) -> list[CodeItem]:
        if self._code == "held":
            return items
        limited = allowed_in(self.root) if self._code != "own" else None
        return [item for item in items if item.sha256 not in limited[0] and (limited[1] is None or item.sha256 in limited[1])] if limited is not None else []

    def _allow(self, digests: set[str]) -> None:
        allow_only(self.root, digests, came=[entry["sha256"] for entry in self.record.entries.values() if entry.get("sha256")])

    def code_state(self) -> str:
        """"none" (nothing here runs), "own", "held" (something waits for an answer), "once" or "always"."""
        return self.code_told()[0]

    def code_told(self) -> tuple[str, list[CodeItem]]:
        """`code_state`, and what goes with it: the code that waits for an answer, else all of it."""
        if self._code == "own":
            return "own", []
        items = self.code()
        waits = self._waiting(items)
        return "held" if waits else "none" if self._code == "held" else self._code, waits or items

    def allow_editing(self) -> None:
        """The person edits this archive: remembered for the bytes that were shown, not for what may lie there by now."""
        self.protected = False
        if self.record.foreign:
            record_editing(self.archive, self.record.archive_sha256)
        self._keep()

    def allow_code(self, *, always: bool, shown: str) -> None:
        """The person lets the code run that was shown, for this opening or for good: ``shown`` is the `code_digest` of what was `waiting`. Raises CodeChanged when
        that is something else by now. What the archive holds besides stays held. Editing is a question of its own."""
        if self._code == "own":
            return
        items = self.waiting()
        if code_digest(items) != shown:
            raise CodeChanged()
        before = allowed_in(self.root) if self._code != "held" else None
        allowed = {item.sha256 for item in items} | (before[0] if before else set())
        if before and before[1] is not None:
            allow_only(self.root, allowed, came=before[1])
        else:
            self._allow(allowed)
        self._code = "always" if always else "once"
        self.record.code_trusted = always
        if always:
            self._remember(allowed)
        release(self.record)
        self._keep()
        if os.environ.get(FOREIGN) == str(self.root):
            os.environ.pop(HELD, None)
            self._confine()

    def _confine(self) -> None:
        """What a build may use. LaTeX of the archive goes on when the reader allowed it, and not when some came that the question did not show."""
        begin(self.root, self.folder, self.record.foreign, latex=self._code != "held" and not any(item.kind == "latex" for item in self.waiting()))

    def _remember(self, shown: set[str]) -> None:
        """The archive opens with its code allowed from now on, as long as that code stays the same: the bytes in ``shown``, whatever else it holds."""
        found = read(self.archive, limits(), True) if self.archive.is_file() and not self.outside() else None
        items = inspect_code(found, Manifest(), self.record.entry or "") if found else []
        if items:
            remember_trust(self.archive, code_digest(items), self.record.archive_sha256, [item.path for item in items], shown)

    def enter(self) -> None:
        """This process, and every run it starts, works in the folder: what is held, what is somebody else's, and where TeX finds the packed packages."""
        for name, on in ((HELD, self._code == "held"), (FOREIGN, self.record.foreign)):
            if on:
                os.environ[name] = str(self.root)
            else:
                os.environ.pop(name, None)
        self._confine()
        enter(self.root / "kits")
        if (self.root / "tex").is_dir():
            os.environ["TEXINPUTS"] = texinputs_with_dir(os.environ.get("TEXINPUTS"), self.root / "tex")

    # ---- saving ------------------------------------------------------------------------------------------------------------

    def changed(self) -> str:
        """What a save would write: "" nothing, "results" only what builds left (a PDF of a document, the history, backups), "text" more than that.
        Nothing builds in a protected folder, so whatever changed there is another program's work."""
        found = changes(self.record, self._digest, self._made)
        return "text" if found and self.protected or not self.protected and self._new_first() else found

    def gone(self) -> bool:
        """Whether this folder may be the last copy: the archive was moved, renamed or deleted. A protected one was never the person's to keep."""
        return not self.protected and not self.archive.is_file()

    def outside(self) -> bool:
        """Whether another program changed the archive since it was opened or saved here."""
        return self.archive.is_file() and self._digest(self.archive) != self.record.archive_sha256

    def _digest(self, path: Path) -> str:
        """A window asks every few seconds, so a file whose size and time stay is not read again. A save reads everything itself."""
        found = path.stat()
        stamp = (found.st_size, found.st_mtime_ns, found.st_ino)
        if self._digests.get(path, (None,))[0] != stamp:
            self._digests[path] = (stamp, archive_digest(path))
        return self._digests[path][1]

    def _made(self, path: Path, document: Path) -> bool:
        """`pdfmd_wrote`, remembered while the file stays the same. A no is asked again: the record of a build is written after its file."""
        from pdfmd_output.keep import pdfmd_wrote

        found = path.stat()
        stamp = (found.st_size, found.st_mtime_ns, found.st_ino)
        if self._written.get(path) != stamp and pdfmd_wrote(path, document):
            self._written[path] = stamp
        return self._written.get(path) == stamp

    def save(self, *, links: str = "keep") -> SaveResult:
        if self.protected:
            raise MdzError("ERR_PROTECTED", "the archive is open to read only")
        items = self.code() if self._code == "always" else []
        self.record.code_trusted = self._code == "always" and not self._waiting(items)      # a save remembers no code that waits for an answer
        result = save_back(self.record, symlink_policy=links, first=self._new_first())
        if self.record.code_trusted and self.record.foreign:
            self._remember({item.sha256 for item in items})
        self.recovered = False
        self._keep()
        return result

    # ---- the end -----------------------------------------------------------------------------------------------------------

    def unlock(self) -> None:
        if self._lock is not None:
            self._lock.close()
            self._lock = None

    def close(self) -> Path | None:
        """Takes the folder away, with what was not saved. The answer: the project's folder when it had to stay (a git repository)."""
        kept = close_editing(self.record, first=self.root / STATE)
        self.unlock()
        if kept is None:
            _take_away(self.root)
        return kept

    def _keep(self) -> None:
        state = {"folder": self.folder.relative_to(self.root).as_posix(), "archive": str(self.archive), "protected": self.protected, "code": self._code, "why": self.why, "chosen": self.chosen}
        core.atomic_write_text(self.root / STATE, json.dumps(state, indent=2, ensure_ascii=False) + "\n", newline="\n")


def open_archive(archive: Path, place: Path) -> Workspace:
    """Unpacks ``archive`` into a new folder below ``place``. Raises MdzError for an archive that is refused, and leaves nothing then."""
    archive = Path(os.path.abspath(archive))
    place.mkdir(parents=True, exist_ok=True, mode=0o700)
    for old in _roots(place):
        if (old / CLOSED).is_file():
            _take_away(old)
    root = place / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    root.mkdir(mode=0o700)
    root = root.resolve()
    lock = _lock(root)
    try:
        found = read(archive, limits())
        manifest = parse(read_file(found, NAME)) if NAME in found.files else Manifest()
        foreign, why = is_foreign(archive)
        code, trusted = "own", None
        if foreign:
            try:
                entry = entry_of(found, manifest, None)
            except MdzError:
                entry = ""                  # separate documents: none of them is the first
            items = inspect_code(found, manifest, entry)
            trusted = trusted_bytes(archive, items) if items else None
            if trusted is not None and not {item.sha256 for item in items} <= trusted:
                trusted = None              # the archive still has code that was changed before it was allowed
            code = "held" if trusted is None else "always"
        records: list[OpenRecord] = []
        layout = unpack_build_layout(found, manifest, root, lambda folder: records.append(
            open_for_editing(archive, folder, hold=runs_by_itself if code == "held" else None)))
        made = Workspace(root, layout.project_dir, records[0], lock, protected=not may_edit(archive), code=code, why=why if foreign else "")
        if trusted is not None:
            made._allow(trusted)
        made._keep()
        return made
    except BaseException:
        if lock is not None:
            lock.close()
        shutil.rmtree(root, ignore_errors=True)
        raise


def _load(root: Path) -> Workspace | None:
    """The folder ``root`` as a crash left it, locked for this program. None: it cannot be read. InUse: a program has it."""
    try:
        state = json.loads((root / STATE).read_text(encoding="utf-8"))
        folder = root / state["folder"]
        if root.resolve() not in folder.resolve().parents or not folder.is_dir():
            return None
        record = load_record(record_path_for(folder))
        if Path(record.work_dir) != folder:
            return None
        code = state["code"] if state["code"] in ("own", "held") or state["code"] in ("once", "always") and allowed_in(root) is not None else "held"
    except (OSError, ValueError, KeyError, TypeError, MdzError):
        return None
    lock = _lock(root)
    if lock is None:
        raise InUse(record.archive_path)
    made = Workspace(root, folder, record, lock, protected=state.get("protected") is not False, code=code if not record.foreign or code != "own" else "held",
                     why=str(state.get("why") or ""), recovered=True)
    made.chosen = state["chosen"] if isinstance(state.get("chosen"), str) else None
    return made


def _roots(place: Path) -> list[Path]:
    return sorted((path for path in place.resolve().iterdir() if path.is_dir() and not path.is_symlink()), reverse=True) if place.is_dir() else []


def left_over(place: Path) -> list[Workspace]:
    """What programs that ended without closing left with something unsaved in it, newest first. None of them is locked afterwards."""
    return look(place)[0]


def look(place: Path) -> tuple[list[Workspace], list[Path]]:
    """`left_over`, and the archives that a program still has open: nothing can be said of their text yet."""
    found, in_use = [], []
    for root in _roots(place):
        try:
            made = _load(root)
        except InUse as error:
            in_use.append(Path(error.args[0]))
            continue
        if made is not None:
            if made.changed() or made.gone():
                found.append(made)
            made.unlock()
    return found, in_use


def resume(archive: Path, place: Path) -> Workspace | None:
    """The folder that a crash left of ``archive``, when something in it was not saved or the archive is gone. One without changes is taken away. InUse: it is open now."""
    archive = Path(os.path.abspath(archive))
    for root in _roots(place):
        try:
            state = json.loads((root / STATE).read_text(encoding="utf-8"))
            if not isinstance(state, dict) or state.get("archive") != str(archive):
                continue
        except (OSError, ValueError):
            continue
        made = _load(root)
        if made is None:
            continue
        if made.changed() or made.gone():
            return made
        made.close()
    return None
