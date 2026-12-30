"""A copy of the project for other people (`pdfmd FILE.md --share`), made for the studio's window: `/api/share`.

The command does the work, as a job like a build: it writes the copy and builds it once cut off from this computer. The copy goes into a folder of its own
in pdfmd's data folder, never into the project, where the next `.mdz` would pack it, and a request names no place for it. The window fetches it with
`GET /api/share`; the next copy and the end of the server take it away. A stopped copy is taken away at once: it was not checked.

Each server has one folder there, with a file that it keeps locked as long as it lives. The lock is the system's own, so it ends with the server however that
ended, and the next share of any server takes a folder without one away.
"""

from __future__ import annotations

import errno
import json
import os
import re
import secrets
import shutil
import subprocess
import time
from pathlib import Path

from .core import ApiError
from .jobs import Job
from .stream import Download

# what the command calls a copy that did not build, one that nothing could compare, one with files that a build runs, and choices that it could not remember
FAILED, SKIPPED, CODE, NOT_KEPT = "mdz-share-check-failed", "mdz-share-check-skipped", "mdz-share-code", "mdz-share-not-kept"

LOCK = "lock"
OURS = re.compile("[0-9a-f]{16}")               # what a server calls its folder
GONE = "gone-"                                  # before the name of one that is being deleted
HELD = (0, 0.05, 0.1, 0.2, 0.4)                 # Windows: the seconds before each try to delete a folder in which some program, a virus scanner say, has a file open


def _lock(folder: Path, *, make: bool = True):
    """The open lock file of a server's folder, or None when a server that lives has it."""
    handle = (folder / LOCK).open("a+b") if make else (folder / LOCK).open("r+b")
    try:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        handle.close()
        if error.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES, errno.EDEADLK):
            raise                               # a disk that knows no locks
        return None
    return handle


def _take_away(folder: Path, lock) -> None:
    """Deletes a server's folder. Its lock is held until it is gone, so no other server can take it for its own meanwhile. Windows deletes and renames no
    folder with an open file: there the folder gets a name that no server takes first, which fails when another one has the lock file open by then. A new
    file is often open for a moment, to be looked at, so it is tried a few times; what is still held then goes with a later share."""
    if os.name == "nt":
        if lock is not None:
            lock.close()
        gone = folder.with_name(GONE + folder.name)
        for pause in HELD:
            time.sleep(pause)
            try:
                if folder.exists():             # else it has its new name, or another server took it away
                    folder.rename(gone)
            except OSError:
                continue
            shutil.rmtree(gone, ignore_errors=True)
            if not gone.exists():
                break
        return
    shutil.rmtree(folder, ignore_errors=True)
    if lock is not None:
        lock.close()


def _home(studio) -> Path:
    """This server's folder for its copies. A name is never used twice, so one whose lock was free belongs to nobody any more. One that somebody deleted is
    made anew."""
    if studio.share_home is not None:
        folder, lock = studio.share_home
        if not (folder / LOCK if lock is not None else folder).exists():
            if lock is not None:
                lock.close()
            studio.share_home = None
    while studio.share_home is None:
        folder = studio.shares / secrets.token_hex(8)
        folder.mkdir(mode=0o700, parents=True)
        try:
            lock = _lock(folder)
        except FileNotFoundError:
            continue
        except OSError:
            studio.share_home = (folder, None)  # nobody can lock it, so nobody takes it away
            break
        if lock is not None and (folder / LOCK).exists():
            studio.share_home = (folder, lock)
        elif lock is not None:                  # another server tidied it away between the two steps
            lock.close()
    return studio.share_home[0]


def _tidy(studio) -> None:
    """Takes away the folders of servers that were killed. One without a lock file is not known to be a server's, or is being made just now."""
    for folder in list(studio.shares.iterdir()) if studio.shares.is_dir() else ():
        if folder.name.startswith(GONE) and OURS.fullmatch(folder.name[len(GONE):]) and not folder.is_symlink():
            shutil.rmtree(folder, ignore_errors=True)
            continue
        if not OURS.fullmatch(folder.name) or folder.is_symlink() or not (folder / LOCK).is_file():
            continue
        try:
            lock = _lock(folder, make=False)         # no new lock file in a folder that another server deletes just now
        except OSError:
            continue
        if lock is not None:
            _take_away(folder, lock)


class ShareJob(Job):
    """`copy` is the file that the command was told to write, alone in its folder."""

    def __init__(self, command: list[str], studio, copy: Path):
        self.copy, self.studio, self.whole = copy, studio, "--share-whole" in command      # of a whole copy nothing is built as a check
        super().__init__(command, studio.root, studio._name_of)

    def _answer(self, printed: str) -> dict:
        record = json.loads(printed)
        error, made = record["error"], self.copy.is_file()
        def told(ident: str) -> str | None:
            return next((item["message"] for kind in ("warnings", "notes") for item in record.get(kind, ()) if item.get("id") == ident), None)

        skipped, code, not_kept = told(SKIPPED), told(CODE), told(NOT_KEPT)
        done = next((line for line in self.lines if line.startswith("CHECK ")), "")
        failed = error is not None and error.get("id") == FAILED
        check = None if self.whole else {"ok": not failed, "skipped": skipped is not None, "says": self._words(error["message"] if failed else skipped or done)}
        return {"ok": error is None and made, "name": self.copy.name if made else None, "size": self.copy.stat().st_size if made else 0,
                "code": self._words(code) if made and code else None, "not_kept": not_kept and self._words(not_kept),
                "check": check if made and (failed or error is None) else None,
                "error": error and {"id": error.get("id"), "message": self._words(error["message"])}}

    def _words(self, message: str) -> str:
        """What a line of the command says, without its kind and the name of the copy before it."""
        before, found, rest = re.sub("^(ERROR|WARN|NOTE) +", "", message).partition(self.copy.name + ": ")
        return (rest if found else before).replace(str(self.copy.parent) + os.sep, "").replace(str(self.studio.root) + os.sep, "")

    def _end(self, answer: dict, **more) -> None:
        if self.stopped or not answer.get("name"):
            shutil.rmtree(self.copy.parent, ignore_errors=True)
        super()._end(answer, **more)


def request(studio, body: dict, *more: str) -> tuple[Path, str, list[str]]:
    """The document, its name in the project, and the choices in the command's words. `whole` is `--share-whole`: a copy of the person's own, with everything."""
    if studio.build_command is None or studio.shares is None:
        raise ApiError(501, "no_share", "this server cannot make a copy for sharing")
    if studio.unsaved is not None:
        raise ApiError(409, "unsaved", "this text has no place yet: save it first")
    if body.keys() - {"file", "with", "without", "whole", *more}:
        raise ApiError(400, "body", "a copy for sharing takes " + ", ".join(f"`{key}`" for key in ("file", "with", "without", "whole", *more)))
    words = []
    for key in ("with", "without"):
        names = body.get(key, [])
        if not isinstance(names, list) or not all(isinstance(name, str) and name and "\0" not in name for name in names):
            raise ApiError(400, "body", f"`{key}` is a list of names")
        words += [f"--share-{key}={name}" for name in names]
    for key in ("keep", "whole"):
        if not isinstance(body.get(key, False), bool):
            raise ApiError(400, "body", f"`{key}` is true or false")
    if body.get("whole"):
        if body.get("keep"):
            raise ApiError(400, "body", "`keep` goes with a copy for others, not with `whole`")
        words.append("--share-whole")
    for word in (*body.get("with", ()), *body.get("without", ()), body.get("file")):
        try:
            str(word).encode("utf-8")
        except UnicodeEncodeError:
            raise ApiError(400, "body", "a name is not valid text") from None
    source, name = studio.resolve(body.get("file"))
    if not source.is_file():
        raise ApiError(404, "no_file", f"{name} is not a file of this project")
    return source, name, words


def copy_name(studio, source: Path) -> str:
    """What a copy holds is the folder of its document, so it has that folder's name; the whole of an opened archive has the archive's."""
    whole = source.parent == studio.root
    return (studio.archive.archive.stem if studio.archive and whole else source.parent.name or source.stem) + ".mdz"


def plan(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`POST /api/share/plan {file, with?, without?, whole?}`: the rows of `--share-list --json` for these choices, `name` (what the copy will be called) and `folder` (the
    one that it is a copy of, from the project's; "" for the whole). The names of the rows and `source` are those within that folder. Nothing is written."""
    source, name, words = request(studio, body)
    done = subprocess.run(studio.build_command(source, "", words=("--share-list", *words)), cwd=studio.root, stdin=subprocess.DEVNULL, capture_output=True,
                          encoding="utf-8", errors="replace", env={**os.environ, "PDFMD_NO_PROMPT": "1"})
    try:
        answer = json.loads(done.stdout)
        if "rows" not in answer:
            raise ApiError(422, "share", answer["error"]["message"])
    except (KeyError, TypeError, ValueError):
        raise ApiError(500, "share", "pdfmd did not say what a copy would hold") from None
    return 200, {**answer, "source": source.name, "folder": name.rpartition("/")[0], "name": copy_name(studio, source)}


def start(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`POST /api/share {file, with?, without?, whole?, keep?}`: makes the copy as a job (202 with its id). Its answer: `ok`, `name`, `size`, `check: {ok, skipped, says}`,
    `code` (what is said of files that a build runs), `not_kept` (why the choices were not remembered) and `error`. A copy whose check failed has a `name` and can be fetched all the same."""
    source, _, words = request(studio, body, "keep")

    def begin() -> ShareJob:
        clear(studio)
        _tidy(studio)
        folder = _home(studio) / secrets.token_hex(8)
        folder.mkdir(mode=0o700)
        studio.share_folders.append(folder)
        copy = folder / copy_name(studio, source)
        try:
            studio.shared = ShareJob(studio.build_command(source, "", words=(f"--share={copy}", *words, *(["--share-keep"] if body.get("keep") else ()))), studio, copy)
        except BaseException:
            clear(studio)
            raise
        return studio.shared
    return studio.start_job(begin)


def fetch(studio, query: dict, body: dict) -> tuple[int, Download]:
    """`GET /api/share`: the last copy, as a download."""
    job = studio.shared
    if job is None or job.running or not job.answer.get("name"):
        raise ApiError(404, "no_share", "there is no copy for sharing")
    file = job.copy.open("rb")
    size = os.fstat(file.fileno()).st_size
    return 200, Download(file, 0, size, size, False, name=job.copy.name)


def clear(studio) -> None:
    """Takes away what this server made. A folder that Windows holds, because its copy is being fetched, is tried again the next time."""
    studio.shared = None
    for folder in studio.share_folders:
        shutil.rmtree(folder, ignore_errors=True)
    studio.share_folders = [folder for folder in studio.share_folders if folder.exists()]


def end(studio) -> None:
    """The server ends: its copies and its folder go."""
    clear(studio)
    if studio.share_home is not None:
        folder, lock = studio.share_home
        studio.share_home = None
        _take_away(folder, lock)
