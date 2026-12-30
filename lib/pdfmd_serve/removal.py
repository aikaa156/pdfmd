"""A file of the project goes to the bin, an empty one just goes, and both can come back.

What is in a file is asked about first: without `sure`, the hash of the bytes that the person was asked about, nothing is touched. The file is kept in
the server's private folder before it goes (a hard link where the disk has them, else a copy), so bringing it back does not need the bin, which no
program may read on a Mac. What comes back never takes the place of another file. Where there is no bin, the file stays."""

from __future__ import annotations

import os
import secrets
import shutil

from .core import ApiError
from .results import digest as _digest
from .undo import has_bin, recycle


def digest(path) -> str:
    found = _digest(path)
    return found if isinstance(found, str) else found.hex()


def _look(studio, given):
    path, name = studio.resolve(given)
    if os.path.normcase(os.path.abspath(studio.root / given)) != os.path.normcase(path):
        raise ApiError(409, "link", f"{given} is a link: delete it, or what it leads to, outside of the studio")
    if not path.is_file():
        raise ApiError(404, "no_file", f"{name} is not a file of this project")
    if studio.closed:
        raise ApiError(503, "closing", "the server is ending")
    if studio.job is not None and studio.job.running:
        raise ApiError(409, "build_running", "Wait for the build to finish.")
    return path, name


def _same(path, sure):
    size = path.stat().st_size
    found = digest(path)
    if size and found != sure:
        raise ApiError(409, "sure", f"{path.name} is not empty: ask first", hash=found, size=size)
    return found, not size


def _keep(path, kept):
    kept.parent.mkdir(mode=0o700)
    try:
        if not path.stat().st_mode & 0o200:
            raise OSError("a link to a read-only file could not be taken away again on Windows")
        os.link(path, kept)
    except (OSError, NotImplementedError):          # another disk, or one without hard links
        shutil.copyfile(path, kept)                 # not its flags: a locked copy would stay here for good
        had = path.stat()
        kept.chmod(had.st_mode & 0o777 | 0o600)
        os.utime(kept, ns=(had.st_atime_ns, had.st_mtime_ns))


def remove(studio, body):
    """`DELETE /api/file {path, sure?}`."""
    from .share import _home
    sure = body.get("sure")
    if not body.keys() <= {"path", "sure"} or not (sure is None or isinstance(sure, str)):
        raise ApiError(400, "body", "Name the file as `path`, and as `sure` the hash that was asked about.")
    if studio.shares is None:
        raise ApiError(409, "no_studio", "Only the studio deletes files: it can bring them back while it runs.")
    if studio.shares.resolve().is_relative_to(studio.root):
        raise ApiError(409, "own_folder", "This folder holds pdfmd's own data, so files are not deleted from here.")
    with studio.lock:
        path, name = _look(studio, body.get("path"))
        if path.stat().st_size and not has_bin():
            raise ApiError(409, "no_bin", f"There is no bin here, so {name} stays where it is.")
        found, empty = _same(path, sure)
        main = (studio.opened_main, studio.opened_why) if studio.opened_main == name else None
        ident = secrets.token_hex(16)
        kept = _home(studio).resolve() / ident / "file"
    try:
        _keep(path, kept)                           # without the lock: a large file on another disk takes its time
        if digest(kept) != found:
            raise ApiError(409, "changed", f"{name} was changed meanwhile")
        with studio.lock:
            _look(studio, name)
            _same(path, found)
            if empty:
                path.unlink()
            else:
                recycle(path)
                if os.path.lexists(path):
                    raise ApiError(409, "no_bin", f"{name} could not be moved to a bin, so it stays where it is")
            studio.removed[ident] = (name, kept, main)
    except BaseException:
        if not os.path.lexists(path) and kept.is_file():        # it has gone all the same: then it can come back
            studio.removed[ident] = (name, kept, main)
        else:
            shutil.rmtree(kept.parent, ignore_errors=True)
        raise
    return 200, {"path": name, "bin": not empty, "back": ident}


def put_back(studio, body):
    """`POST /api/file/back {id}`."""
    ident = body.get("id")
    if body.keys() != {"id"} or not isinstance(ident, str):
        raise ApiError(400, "body", "Name what was deleted by its `id`.")
    with studio.lock:
        if ident not in studio.removed:
            raise ApiError(404, "no_removed", "It was not deleted in this session, or is back already.")
        name, kept, main = studio.removed[ident]
        path, _ = studio.resolve(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            target = path.open("xb")
        except FileExistsError:
            raise ApiError(409, "exists", f"{name} is there already: the deleted one does not replace it") from None
        try:
            with target, kept.open("rb") as source:
                shutil.copyfileobj(source, target)
            shutil.copystat(kept, path)
        except BaseException:
            path.unlink(missing_ok=True)            # half a file; the kept one is still here
            raise
        if main is not None:                        # it was the main document, and is again
            studio.opened_main, studio.opened_why = main
        del studio.removed[ident]
        shutil.rmtree(kept.parent, ignore_errors=True)
    return 200, {"path": name}
