"""Undo recognises only complete exports of this server. Never accept a path from the page."""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
from functools import partial

from .core import ApiError, PAGE_PICTURES
from .jobs import Job
from .results import digest, safe_file


def fingerprint(path, files):
    stat = path.stat()
    if path.resolve() != path or not stat.st_ino:
        raise ValueError("link or unknown identity")
    identity = (stat.st_dev, stat.st_ino, stat.st_ctime_ns)
    if files:
        if {p.name for p in path.iterdir()} != set(files):
            raise ValueError("folder contents changed")
        return identity, tuple(fingerprint(path / name, ()) for name in files)
    if not safe_file(path):
        raise ValueError("not a regular file")
    return identity, stat.st_size, digest(path)


def remember(studio, path, answer, files=(), copied=None):
    # A second document can use the same picture. Neither undo may remove it.
    if copied:
        for _, _, _, pictures in studio.receipts.values():
            for shared in pictures.keys() & copied.keys():
                del pictures[shared]
    if not has_bin():
        return                          # nothing could be taken back, so no Undo is offered
    try:
        stamp = fingerprint(path, files)
        pictures = {p: fingerprint(p, ()) for p, new in (copied or {}).items() if new}
    except (OSError, ValueError, RuntimeError):
        return  # no reliable identity: the export still succeeded
    ident = secrets.token_hex(16)
    studio.receipts[ident] = (path, files, stamp, pictures)
    answer["undo"] = ident


def export_job(studio, output, replace):
    if replace:
        # Even the same bytes written again no longer belong to an earlier run.
        for ident, (path, files, _, _) in list(studio.receipts.items()):
            if path == output or files and path == output.with_suffix(""):
                studio.receipts[ident] = (path, files, None, {})
        return Job
    return partial(Export, studio, output)


class Export(Job):
    def __init__(self, studio, output, *args, **kwargs):
        self.studio, self.output = studio, output
        self.new_folder = output.suffix[1:] in PAGE_PICTURES and not os.path.lexists(output.with_suffix(""))
        super().__init__(*args, **kwargs)

    def _answer(self, printed):
        answer = super()._answer(printed)
        if not answer["ok"]:
            return answer
        made = [self.studio.root / name for name in answer["outputs"]]
        folder = self.output.with_suffix("")
        with self.studio.lock:
            if self.stopped or self.studio.closed:
                return answer
            if self.output in made:
                remember(self.studio, self.output, answer)
            elif self.new_folder and made and all(p.parent == folder and p.suffix == self.output.suffix for p in made):
                remember(self.studio, folder, answer, tuple(p.name for p in made))
        return answer


TRASH = "/usr/bin/trash"                # macOS 14 and later


def has_bin() -> bool:
    return os.name == "nt" or sys.platform == "darwin" and os.access(TRASH, os.X_OK)


def recycle(path):
    if os.name == "nt":
        from .windows_bin import move
        return move(path)
    if not has_bin():
        return False
    done = subprocess.run([TRASH, str(path)], stdin=subprocess.DEVNULL, capture_output=True)      # an absolute name: never an option
    return done.returncode == 0 and not os.path.lexists(path)


def take_back(studio, body):
    ids = body.get("ids")
    if body.keys() != {"ids"} or not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
        raise ApiError(400, "body", "Undo takes a list of ids.")
    with studio.lock:
        if any(i not in studio.receipts for i in ids):
            raise ApiError(404, "no_export", "No such export in this session.")
        if studio.job is not None and studio.job.running:
            raise ApiError(409, "build_running", "Wait for the build to finish.")
        moved, left = [], []
        for ident in dict.fromkeys(ids):
            path, files, stamp, pictures = studio.receipts[ident]
            if take_one(studio, path, files, stamp, moved, left):
                del studio.receipts[ident]
                for picture, saved in pictures.items():
                    take_one(studio, picture, (), saved, moved, left)
        return 200, {"moved": moved, "left": left}


def take_one(studio, path, files, stamp, moved, left):
    name = path.relative_to(studio.root).as_posix()
    why = "changed"
    try:
        if stamp is not None and fingerprint(path, files) == stamp:
            why = "no_bin"
            if recycle(path):
                moved.append(name)
                return True
    except FileNotFoundError:
        why = "missing"
    except (ValueError, OSError, RuntimeError):
        pass
    left.append({"file": name, "why": why})
    return False
