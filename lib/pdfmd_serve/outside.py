"""Files from anywhere for Convert: the page has a file's bytes and its name, never its place, so the server keeps a copy.

Each file lies alone, under its own name, in a folder with a random name in this server's private home (the one of the results), and
is known by that name. Pictures of a Markdown file may come after it, by the names that the text calls them. A build of such a file
counts as one of a stranger's: `pdfmd_routing.outside` reads a Markdown text, `PDFMD_MDZ_HELD` holds back every file of code.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from . import share
from .core import ApiError

LEFT_OUT = ".left-out.json"         # beside the result; no file that comes in begins with a dot
DEVICES = re.compile(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?")
RUN = re.compile(r"[A-Za-z0-9-]{1,64}")
NAME_BYTES = 200                    # a file system takes 255 for one name, and a temporary one beside it is longer


@dataclass
class Outside:
    path: Path
    size: int
    pictures: dict[str, int] = field(default_factory=dict)
    archive: str = ""
    omitted: list[str] = field(default_factory=list)

    def told(self, ident: str) -> dict:
        return {"id": ident, "name": self.archive or self.path.name, "size": self.size, "pictures": [{"name": name, "size": size} for name, size in self.pictures.items()]}


def _kinds():
    from pdfmd_routing.office import PANDOC_OFFICE_EXTENSIONS
    from pdfmd_routing.outside import MARKDOWN, PICTURES

    return MARKDOWN, PANDOC_OFFICE_EXTENSIONS, PICTURES


def _name(given: object) -> str:
    """A name that every system can have, below the folder it is meant for."""
    from pdfmd_mdz.container import name_problem

    if not isinstance(given, str) or not given:
        raise ApiError(400, "name", "Name the file: ?name=report.docx")
    name = unicodedata.normalize("NFC", given)
    try:
        long = any(len(part.encode("utf-8")) > NAME_BYTES for part in name.split("/"))
    except UnicodeEncodeError:
        raise ApiError(400, "name", "This file name cannot be used: it holds half a character.") from None
    problem = name_problem(name) or next((why for part in name.split("/") for why, bad in (
        ("a part begins with a dot", part.startswith(".")), ("a part ends with a dot or a space", part[-1:] in (".", " ")),
        ("Windows keeps that name for a device", DEVICES.fullmatch(part))) if bad), "it is too long" if long else None)
    if problem:
        raise ApiError(400, "name", f"This file name cannot be used: {problem}.")
    return name


class _Sources(HTMLParser):
    """The pictures that a piece of raw HTML names."""

    def __init__(self, text: str):
        super().__init__(convert_charrefs=True)
        self.found: list[str] = []
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            self.found += [value for name, value in attrs if name == "src" and value]


def _wanted(data: bytes, seconds: float | None = None) -> list[str]:
    """Ask for image names only. The server never looks beside the original file."""
    from subprocess import TimeoutExpired
    from urllib.parse import unquote

    from pdfmd_base import pandoc_run
    from pdfmd_routing.outside import PICTURES, _walk

    try:
        done = pandoc_run(["pandoc", "--sandbox", "-f", "markdown", "-t", "json"],
                          input=data.decode("utf-8-sig"), encoding="utf-8", capture_output=True, timeout=seconds)
        if done.returncode:
            return []
        names = {}
        for node in _walk(json.loads(done.stdout)["blocks"]):
            if node["t"] == "Image":
                targets = [node["c"][2][0]]
            elif node["t"] in ("RawInline", "RawBlock") and node["c"][0].startswith("html"):
                targets = _Sources(node["c"][1]).found
            else:
                continue
            for target in targets:
                target = unquote(re.split(r"[?#]", target, maxsplit=1)[0])
                try:
                    name = _name("/".join(part for part in target.split("/") if part != "."))
                except ApiError:
                    continue
                if Path(name).suffix.lower() in PICTURES:
                    names[name] = None
        return list(names)
    except (OSError, TimeoutExpired, ValueError, RecursionError):
        return []          # the document is still usable and the page can take missing pictures


def find(studio, query) -> Outside:
    ident = query.get("id") if isinstance(query, dict) else query
    if not isinstance(ident, str) or ident not in studio.outside:
        raise ApiError(404, "no_outside", "This file is no longer here. Choose it again.")
    return studio.outside[ident]


def _room(studio, more: int, count: int = 1) -> None:
    held = [size for item in studio.outside.values() for size in (item.size, *item.pictures.values())]
    if studio.outside_files is not None and len(held) + count > studio.outside_files:
        raise ApiError(413, "too_many", f"Convert holds {len(held)} files from outside the project, the most it takes (the setting serve-outside-files).")
    if studio.outside_bytes is not None and sum(held) + more > studio.outside_bytes:
        raise ApiError(413, "too_large", f"The files from outside the project would take more than {studio.outside_bytes / 1048576:g} MB "
                                         "(the setting serve-outside-mb).")


def _open_copy(studio, name: str, data: bytes) -> tuple[int, dict]:
    from itertools import count

    source = Path(name)
    for number in count(1):
        leaf = name if number == 1 else f"{source.stem}-{number}{source.suffix}"
        path = studio.root / leaf
        if path.is_symlink() or path.is_dir():
            continue
        try:
            stream = path.open("xb")
        except FileExistsError:
            continue
        try:
            with stream:
                stream.write(data)
        except OSError:
            path.unlink(missing_ok=True)
            raise
        return 201, {"path": leaf}


def take(studio, query: dict, body) -> tuple[int, dict]:
    """`POST /api/outside?name=NAME`, the file's bytes as the body: 201 and its id. With `id` a picture for that Markdown file, its name as the text calls it."""
    data = bytes(body or b"")
    if studio.build_command is None or studio.shares is None or studio.shares.resolve().is_relative_to(studio.root):
        raise ApiError(503, "no_preview", "No private folder is available outside the project.")
    if studio.outside_files == 0 or studio.outside_bytes == 0:
        raise ApiError(403, "outside_off", "Files from outside the project are switched off (the settings serve-outside-files and serve-outside-mb).")
    markdown, office, pictures = _kinds()
    name = _name(query.get("name"))
    suffix = Path(name).suffix.lower()
    if query.get("copy") == "1":
        # A browser has bytes, never the original location. Only an explicit
        # Open a Copy may put a document in the current folder.
        if studio.archive or studio.unsaved or "/" in name or set(query) != {"copy", "name"}:
            raise ApiError(400, "name", "Choose one document and an ordinary folder.")
        if suffix not in markdown and suffix not in office and suffix not in {".pdf", ".txt", ".qmd", ".rst", ".typ", ".tex", ".org"}:
            raise ApiError(415, "kind", "Choose a text, a Word file or a PDF.")
        with studio.lock:
            if studio.closed:
                raise ApiError(503, "closing", "the server is ending")
            _room(studio, len(data))
            return _open_copy(studio, name, data)
    if suffix == ".mdz" and "/" not in name and "id" not in query:
        from .outside_mdz import take_archive
        return take_archive(studio, name, data)
    with studio.lock:
        if studio.closed:
            raise ApiError(503, "closing", "the server is ending")
        if "id" in query:
            item = find(studio, query)
            if item.archive or item.path.suffix.lower() not in markdown:
                raise ApiError(400, "picture", f"{item.archive or item.path.name} holds its pictures itself.")
            if suffix not in pictures:
                raise ApiError(415, "kind", f"{name} is no picture that Convert knows.")
            if any(other.startswith(name + "/") or name.startswith(other + "/") for other in item.pictures):
                raise ApiError(400, "name", f"{name} cannot be both a picture and a folder with one.")
            before = item.pictures.pop(name, None)          # the same picture again takes the place of the first
            try:
                _room(studio, len(data))
                path = item.path.parent.joinpath(*name.split("/"))
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            except BaseException:
                if before is not None:
                    item.pictures[name] = before
                raise
            item.pictures[name] = len(data)
            return 201, item.told(query["id"])
        if "/" in name:
            raise ApiError(400, "name", "This file name cannot be used: it names a folder.")
        if suffix not in markdown | office and not (suffix == ".pdf" and query.get("tray") == "1"):
            raise ApiError(415, "kind", f"Convert cannot read {name} yet: it takes Markdown, MDZip, Word, OpenDocument and Rich Text files.")
        _room(studio, len(data))
        ident = secrets.token_hex(16)
        folder = share._home(studio).resolve() / ident
        folder.mkdir(mode=0o700)
        try:
            (folder / name).write_bytes(data)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        studio.outside[ident] = Outside(folder / name, len(data))
        answer = studio.outside[ident].told(ident)
    if suffix in markdown and query.get("pictures") == "1":
        answer["wanted"] = [] if studio.outside_seconds == 0 else _wanted(data, studio.outside_seconds)
    return 201, answer


def listed(studio, query: dict, body: dict):
    """`GET /api/outside`: the files that Convert holds, for a page that was loaded again."""
    with studio.lock:
        if "tray" in query:
            from .stream import Download
            item = find(studio, query["tray"])
            if item.path.suffix.lower() != ".pdf":
                raise ApiError(404, "no_pdf", "No such PDF on the table.")
            return 200, Download(item.path.open("rb"), 0, item.size, item.size, False, name=item.path.name)
        if "sample" in query:
            item = find(studio, query["sample"])
            if item.path.suffix.lower() in _kinds()[0]:
                with item.path.open("rb") as source:
                    return 200, {"text": source.read(4096).decode("utf-8-sig", errors="replace")}
            return 200, {"text": ""}
        return 200, {"files": [item.told(ident) for ident, item in studio.outside.items() if item.path.suffix.lower() != ".pdf"]}


def drop(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`DELETE /api/outside?id=ID`: the person took it off the list. Results that were made of it stay."""
    with studio.lock:
        item = find(studio, query)
        if studio.job is not None and studio.job.running and getattr(studio.job, "source", None) == item.path:
            raise ApiError(409, "build_running", "This file is being converted: wait for it or stop it.", job=studio.job.id)
        del studio.outside[query["id"]]
        shutil.rmtree(item.path.parent, ignore_errors=True)
        return 200, {"ok": True}


def request(studio, body: dict) -> tuple[Path, dict]:
    """The file and the format of `POST /api/build {outside, format, keep: false, program?, linked?, run?}`."""
    run = body.get("run", "")
    if not isinstance(run, str) or "run" in body and not RUN.fullmatch(run):
        raise ApiError(400, "run", "A run is named by 1 to 64 letters, digits and hyphens.")
    if body.keys() - {"outside", "format", "keep", "linked", "program", "run"} or body.get("keep") is not False:
        raise ApiError(400, "body", "A file from outside the project is built with `outside`, `format`, keep: false and an optional `program`, `linked` or `run`.")
    source = find(studio, body["outside"]).path
    if source.suffix.lower() == ".pdf":
        raise ApiError(400, "tray", "A PDF on the table is not a document to convert.")
    if not source.is_file():
        raise ApiError(404, "no_outside", "This file is no longer here. Choose it again.")
    row = studio.export_row(body, source)
    if source.suffix.lower() in _kinds()[0] and row["id"] in ("md", "mdz"):
        raise ApiError(400, "format", f"{source.name} is Markdown already.")
    if row["pdfmd"][:1] == ["-t"] and row["pdfmd"][1] in ("html", "html4", "html5") and "--self-contained" not in row["pdfmd"]:
        row = {**row, "pdfmd": [*row["pdfmd"], "--self-contained"]}         # one file to download, its pictures in it
    return source, row


def environment(source: Path, folder: Path, exact: bool = False) -> dict[str, str]:
    """What tells pdfmd that the file is a stranger's: where to write what it left out, and whose code stays where it is. `exact`: its pictures came in an archive, by their names."""
    return {"PDFMD_OUTSIDE": str(folder / LEFT_OUT), "PDFMD_MDZ_HELD": str(source.parent), "PDFMD_MDZ_FOREIGN": str(source.parent),
            **({"PDFMD_OUTSIDE_EXACT": "1"} if exact else {})}


def left_out(folder: Path) -> dict:
    """What a build left out of a Markdown file, by kind (`pdfmd_routing.outside.LEFT`); empty when nothing was."""
    try:
        found = json.loads((folder / LEFT_OUT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}
