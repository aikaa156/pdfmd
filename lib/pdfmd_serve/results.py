"""Private Convert results. Only the server chooses a place for them, under its locked folder."""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import share
from .core import ApiError
from .jobs import Job
from .stream import Download


def digest(path):
    with path.open("rb") as file:
        value = hashlib.sha256()
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            value.update(chunk)
        return value.digest()


@dataclass
class Result:
    output: Path
    source: Path
    format: str
    original: bytes


class Preview(Job):
    def __init__(self, studio, source, output, row):
        self.studio, self.output = studio, output
        self.result = Result(output, source, row["id"], digest(source))
        super().__init__(studio.build_command(source, "", words=tuple(row["pdfmd"]), output=output), studio.root, studio._name_of)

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
            self.studio.results[ident] = self.result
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
        return Preview(studio, source, folder / source.with_suffix("." + row["extension"]).name, row)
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
        output = find(studio, query).output
        file = output.open("rb")
        size = os.fstat(file.fileno()).st_size
        download = Download(file, 0, size, size, False, name=output.name)
        download.mime = "application/octet-stream"
        return 200, download


def discard(studio, query):
    with studio.lock:
        output = find(studio, query).output
        del studio.results[query["id"]]
        shutil.rmtree(output.parent, ignore_errors=True)
        return 200, {"ok": True}


def publish(temp: Path, output: Path):
    """Create the final name atomically. Neither operation replaces an existing destination."""
    if os.name == "nt":
        temp.rename(output)
    else:
        os.link(temp, output)


def save(studio, body):
    with studio.lock:
        result = find(studio, body)
        if body.keys() != {"id", "output"}:
            raise ApiError(400, "body", "Save takes an id and an output name.")
        source = result.source
        request = {"file": source.relative_to(studio.root).as_posix(), "format": result.format, "output": body["output"]}

        def check():
            if not source.is_file() or source.resolve() != source or digest(source) != result.original:
                raise ApiError(409, "source_changed", "The source has changed. Make the preview again.")
            target = studio.build_request(request)[2]["output"]
            if (studio.root / body["output"]).is_symlink():
                raise ApiError(409, "exists", "The file is there already.", exists=body["output"])
            return target

        output = check()
        written = tempfile.NamedTemporaryFile(dir=output.parent, delete=False)
        temp = Path(written.name)
        try:
            with written, result.output.open("rb") as data:
                shutil.copyfileobj(data, written)
            if check() != output:
                raise ApiError(409, "path", "The destination has changed.")
            try:
                publish(temp, output)
                if os.name == "nt":
                    temp = None  # rename consumed the temporary name
            except FileExistsError:
                raise ApiError(409, "exists", "The file is there already.", exists=body["output"]) from None
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        return 200, {"file": body["output"]}
