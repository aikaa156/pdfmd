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
from .core import PAGE_PICTURES, ApiError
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
    files: tuple[str, ...] = ()

    def member(self, name=None):
        path = self.output
        if self.files:
            if name not in self.files:
                raise ApiError(404, "no_page", "No such page.")
            path = path.with_suffix("") / name
        if not safe_file(path):
            raise ApiError(404, "no_result", "This result is no longer available.")
        return path


def safe_file(path):
    return path.resolve() == path and path.is_file() and path.stat().st_nlink == 1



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
        extension = output.suffix[1:]
        folder = output.with_suffix("")
        if not answer["ok"]:
            return self._failed("build-failed", "The preview could not be made.")
        ident = secrets.token_hex(16)
        info = {"id": ident, "name": output.name, "extension": extension}
        if safe_file(output):
            info["size"] = output.stat().st_size
        elif extension in PAGE_PICTURES and folder.resolve() == folder and folder.is_dir():
            files = sorted(folder.iterdir())
            if not files or any(p.suffix != output.suffix or not safe_file(p) for p in files):
                return self._failed("build-failed", "The page pictures could not be read.")
            self.result.files = tuple(p.name for p in files)
            info.update(files=self.result.files, size=sum(p.stat().st_size for p in files))
        else:
            return self._failed("build-failed", "The preview could not be made.")
        with self.studio.lock:
            if self.stopped or self.studio.closed:
                return self._stopped()
            self.studio.results[ident] = self.result
            while len(self.studio.results) > max(1, self.studio.result_limit):
                remove(self.studio, next(iter(self.studio.results)))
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


def paragraphs(path):
    """A bounded text preview from document parts. No extraction, relationships or active markup."""
    import zipfile
    from xml.etree import ElementTree as xml

    parts = {".docx": "word/document.xml", ".odt": "content.xml"}
    lines = []
    remaining = 4 * 1024 * 1024
    try:
        with zipfile.ZipFile(path) as archive:
            for item in archive.infolist():
                name = item.filename
                if path.suffix == ".epub":
                    if not name.endswith((".xhtml", ".html")) or name.endswith("nav.xhtml"):
                        continue
                elif path.suffix == ".pptx":
                    if not name.startswith("ppt/slides/slide") or not name.endswith(".xml"):
                        continue
                elif name != parts.get(path.suffix):
                    continue
                if item.file_size > remaining:
                    break
                data = archive.read(item)
                remaining -= len(data)
                if b"<!ENTITY" in data or b"\0" in data:
                    continue
                for node in xml.fromstring(data).iter():
                    tag = node.tag.split("}")[-1]
                    if tag not in {"p", "h", "h1", "h2", "h3", "h4"}:
                        continue
                    text = "".join(node.itertext()).strip()
                    if text:
                        lines.append(["h2" if tag == "h" else tag, text])
                    if len(lines) >= 300:
                        return lines
    except (zipfile.BadZipFile, xml.ParseError, RuntimeError, ValueError):
        return []
    return lines


def fetch(studio, query):
    with studio.lock:
        result = find(studio, query)
        if result.files and "file" not in query:
            return 200, {"files": result.files}
        output = result.member(query.get("file"))
        if query.get("text") == "1":
            return 200, {"paragraphs": paragraphs(output)}
        file = output.open("rb")
        size = os.fstat(file.fileno()).st_size
        download = Download(file, 0, size, size, False, name=output.name)
        download.mime = "application/octet-stream"
        return 200, download


def remove(studio, ident):
    result = studio.results.pop(ident)
    shutil.rmtree(result.output.parent, ignore_errors=True)


def discard(studio, query):
    with studio.lock:
        find(studio, query)
        remove(studio, query["id"])
        return 200, {"ok": True}


def publish(temp: Path, output: Path):
    """Create the final name atomically. Neither operation replaces an existing destination."""
    if os.name == "nt":
        temp.rename(output)
    else:
        os.link(temp, output)


def publish_folder(temp, output):
    """A plain POSIX rename could replace an empty folder that just appeared."""
    if os.name == "nt":
        temp.rename(output)
        return
    import ctypes
    import sys
    libc = ctypes.CDLL(None, use_errno=True)
    if sys.platform == "linux" and hasattr(libc, "renameat2"):
        status = libc.renameat2(-100, os.fsencode(temp), -100, os.fsencode(output), 1)  # RENAME_NOREPLACE
    elif sys.platform == "darwin":
        status = libc.renamex_np(os.fsencode(temp), os.fsencode(output), 4)  # RENAME_EXCL
    else:
        raise ApiError(501, "folder", "This system cannot safely publish a folder.")
    if status:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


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
        temp = None
        try:
            if result.files:
                temp = Path(tempfile.mkdtemp(dir=output.parent))
                for name in result.files:
                    shutil.copyfile(result.member(name), temp / name)
            else:
                with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as written:
                    temp = Path(written.name)
                    with result.member().open("rb") as data:
                        shutil.copyfileobj(data, written)
            if check() != output:
                raise ApiError(409, "path", "The destination has changed.")
            try:
                if result.files:
                    output = output.with_suffix("")
                    publish_folder(temp, output)
                    temp = None
                else:
                    publish(temp, output)
                    if os.name == "nt":
                        temp = None  # rename consumed the temporary name
            except FileExistsError:
                raise ApiError(409, "exists", "The file is there already.", exists=body["output"]) from None
        finally:
            if temp is not None:
                if result.files:
                    shutil.rmtree(temp, ignore_errors=True)
                else:
                    temp.unlink(missing_ok=True)
        from . import undo
        answer = {"file": output.relative_to(studio.root).as_posix()}
        undo.remember(studio, output, answer, result.files)
        return 200, answer
