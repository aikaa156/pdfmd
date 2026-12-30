"""Private Convert results. Only the server chooses a place for them, under its locked folder."""

from __future__ import annotations

import os
import secrets
import shutil
from pathlib import Path

from . import share
from .core import ApiError
from .jobs import Job
from .stream import Download


class Preview(Job):
    def __init__(self, studio, source, output, words):
        self.studio, self.output = studio, output
        super().__init__(studio.build_command(source, "", words=words, output=output), studio.root, studio._name_of)

    def _read_lines(self):
        # Both the progress lines and the full build record may contain private paths.
        with self.process.stderr as lines:
            for _ in lines:
                pass

    def _answer(self, printed):
        answer = super()._answer(printed)
        output = self.output
        if not answer["ok"] or not output.is_file() or output.is_symlink():
            return self._failed("build-failed", "The preview could not be made.")
        ident = secrets.token_hex(16)
        info = {"id": ident, "name": output.name, "extension": output.suffix[1:], "size": output.stat().st_size}
        with self.studio.lock:
            if self.stopped or self.studio.closed:
                return self._stopped()
            self.studio.results[ident] = output
        return {**answer, "result": info}

    def _end(self, answer, **kwargs):
        if not answer.get("ok"):
            shutil.rmtree(self.output.parent, ignore_errors=True)
        super()._end(answer, **kwargs)


def begin(studio, source: Path, row: dict):
    if studio.shares is None or studio.shares.resolve().is_relative_to(studio.root):
        raise ApiError(503, "no_preview", "No private folder is available outside the project.")
    folder = share._home(studio) / secrets.token_hex(16)
    folder.mkdir(mode=0o700)
    try:
        return Preview(studio, source, folder / source.with_suffix("." + row["extension"]).name, tuple(row["pdfmd"]))
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def find(studio, query):
    ident = query.get("id")
    if not isinstance(ident, str) or ident not in studio.results:
        raise ApiError(404, "no_result", "There is no such result.")
    return studio.results[ident]


def fetch(studio, query):
    with studio.lock:
        output = find(studio, query)
        file = output.open("rb")
        size = os.fstat(file.fileno()).st_size
        download = Download(file, 0, size, size, False, name=output.name)
        download.mime = "application/octet-stream"
        return 200, download


def discard(studio, query):
    with studio.lock:
        output = find(studio, query)
        del studio.results[query["id"]]
        shutil.rmtree(output.parent, ignore_errors=True)
        return 200, {"ok": True}
