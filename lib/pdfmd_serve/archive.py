"""An `.mdz` in the studio (`pdfmd --serve FILE.mdz`): `/api/mdz` says what the opened archive is and does what the person answers.

The project is the archive's working folder, so everything else of the API works on it as on any folder; a save of a file (`PUT /api/file`) stays in
that folder. Only `POST /api/mdz` writes the archive, and only the one that the server was started on: a request names no path.
While the archive is protected the server answers what is in `WHILE_PROTECTED` and every GET, and refuses the rest: the page is not what keeps a
stranger's file from being built. `core.archive` is the opened archive (`pdfmd_mdz.workspace.Workspace`), passed in like the rest of pdfmd.
"""

from __future__ import annotations

import os
from pathlib import Path

from .core import ApiError

WHILE_PROTECTED = frozenset({("PUT", "/api/project"), ("POST", "/api/render"), ("POST", "/api/picture"), ("PUT", "/api/tabs"), ("PUT", "/api/hints"), ("PUT", "/api/mdz"), ("DELETE", "/api/mdz")})
LINKS = ("keep", "remove", "regular")


def check(studio, route: tuple[str, str]) -> None:
    """Refuses what a protected archive does not allow."""
    if studio.archive is not None and studio.archive.protected and route[0] != "GET" and route not in WHILE_PROTECTED:
        raise ApiError(403, "protected", f"{studio.archive.archive.name} is open to read only: choose Enable Editing first")


def _opened(studio):
    if studio.archive_closed:
        raise ApiError(410, "closed", "the archive was closed")
    if studio.archive is None:
        raise ApiError(409, "no_archive", "this project is a folder, not an .mdz")
    return studio.archive


def told(studio) -> dict:
    """What a window shows of the archive. `changed`: what a save would write, "" nothing, "results" only what builds left, "text" more."""
    archive = studio.archive
    from pdfmd_mdz.trust import code_digest

    state, items = archive.code_told()
    files = [{"kind": item.kind, "path": item.path, "preview": item.preview} for item in items]
    return {"file": archive.archive.name, "place": studio.display(archive.archive.parent), "protected": archive.protected, "why": archive.why,
            "code": {"state": state, "files": files, "shown": code_digest(items)}, "changed": archive.changed(), "outside": archive.outside(),
            "gone": not archive.archive.is_file(), "recovered": archive.recovered, "links": list(archive.record.symlinks)}


def state(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`GET /api/mdz`"""
    _opened(studio)
    return 200, told(studio)


def named(studio, path: Path | None):
    """`find(link)` for the links and pictures of the text ``path``, by MDZip's rule: what `pdfmd_mdz.inside.Inside.resolve` answers, a sentence when the link
    leads nowhere, and the file whose name differs in upper and lower case only. What a part of a document names counts from the document's folder as well, as in its build."""
    from pdfmd_mdz.inside import Inside

    folder, file = studio.archive.folder, studio.archive.archive.name
    inside, name = Inside(folder), path.relative_to(folder).as_posix() if path else "index.md"
    whole = studio.archive.whole_of(path, studio.document_of) if path else None

    def find(link: str):
        found = inside.resolve(link, name)
        if found.kind == "unresolved" and whole:
            found = (again := inside.resolve(link, whole)).kind == "internal" and again or found
        if found.kind != "unresolved":
            return found, "", None
        if found.reason == "unsupported":
            return found, f"{link} leads out of {file}, and is not followed", None
        near = inside.near(link, name) if found.reason == "not-found" else None
        return found, f"Not in {file}: {link}" + (f" ({near} is)" if near else ""), near
    return find


def link(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`GET /api/link?from=NAME&to=LINK`: the file of the opened archive that a link of the text NAME leads to (`path`, null for none, and then `why`), and the `place` in it."""
    _opened(studio)
    path, _name = studio.resolve(query.get("from"))
    found, why, _near = named(studio, path)(query.get("to") or "")
    return 200, {"path": found.entry, "place": found.fragment or "", **({"why": why or "Not a link to a file"} if found.entry is None else {})}


def allow(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`PUT /api/mdz {editing: true}` or `{code: "once" | "always", shown}`: two permissions, each asked for by itself. `shown` is the one of `code` that came with
    the files that the person saw; when the code is another by now nothing is allowed (409 `code_changed`)."""
    from pdfmd_mdz.workspace import CodeChanged

    archive = _opened(studio)
    if (not body or body.keys() - {"editing", "code", "shown"} or body.get("editing", True) is not True or body.get("code", "once") not in ("once", "always")
            or ("code" in body) != isinstance(body.get("shown"), str)):
        raise ApiError(400, "body", '`editing` is true, or `code` is "once" or "always" and `shown` says which code')
    with studio.lock:
        if "code" in body:
            try:
                archive.allow_code(always=body["code"] == "always", shown=body["shown"])
            except CodeChanged:
                raise ApiError(409, "code_changed", f"the code in {archive.archive.name} has changed since you were asked: look at it again") from None
        if "editing" in body:
            archive.allow_editing()
        return 200, told(studio)


def save(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`POST /api/mdz {links?, main?}`: writes the archive. `saved` is the name it has now; `conflict` the name of the one that another program changed and that
    was left alone. `repacked` are the files that were packed by a method an .mdz may not use, which the save has put right. An archive with symbolic links is asked about once (409 `links`): keep them, leave them out, or make small text files of them. Where no file would be
    the first, 409 `first` names the `candidates`, and `main` is the one that the person chose."""
    archive = _opened(studio)
    links, main = body.get("links", studio.archive_links), body.get("main")
    if links is not None and links not in LINKS or body.keys() - {"links", "main"}:
        raise ApiError(400, "body", "`links` is one of " + ", ".join(LINKS))
    if "main" in body and main not in archive.first()[2]:
        raise ApiError(400, "main", "`main` is one of the `candidates`")
    with studio.lock:
        if main:
            archive.choose(main)
        if archive.record.symlinks and links is None:
            raise ApiError(409, "links", f"{archive.archive.name} holds symbolic links, which are not followed", links=list(archive.record.symlinks))
        try:
            result = archive.save(links=links or "keep")
        except ValueError as error:                                # an MdzError: a name that no archive takes, a file that is a folder too
            _main, why, names = archive.first()
            if getattr(error, "code", "") in ("ERR_ENTRYPOINT_MISSING", "ERR_ENTRYPOINT_UNRESOLVED") and names:
                raise ApiError(409, "first", why, candidates=names) from error
            raise ApiError(422, "save", f"{archive.archive.name} was not saved: {error}", reason=getattr(error, "code", "")) from error
        except OSError as error:
            raise ApiError(500, "save", f"{archive.archive.name} was not saved: {error.strerror or error}") from error
        studio.archive_links = links
        return 200, {**told(studio), "saved": result.path.name, "conflict": result.original_path.name if result.conflicted else None,
                     "repacked": result.repacked}


def close(studio, query: dict, body: dict) -> tuple[int, dict]:
    """`DELETE /api/mdz {discard?}`: takes the working folder away. Text that is not in the archive (409 `changed`), or an archive that is not on the disk any more (409 `gone`), is refused unless
    `discard` is true."""
    archive = _opened(studio)
    if body.keys() - {"discard"} or not isinstance(body.get("discard", False), bool):
        raise ApiError(400, "body", "`discard` is true or false")
    with studio.lock:
        if studio.job is not None:
            studio.job.stop()
        if not body.get("discard") and archive.changed() == "text":
            raise ApiError(409, "changed", f"{archive.archive.name} has changes that are not saved")
        if not body.get("discard") and archive.gone():
            raise ApiError(409, "gone", f"{archive.archive.name} is not on the disk any more: it was moved, renamed or deleted")
        kept = finish(studio, discard=body.get("discard", False))
        return 200, {"closed": True, **({"kept": studio.display(kept)} if kept else {})}


def finish(studio, *, discard: bool = False):
    """The end of the opening. What builds left is saved first, unless another program changed the archive: that is no reason for a second copy."""
    archive = studio.archive
    if not discard and not archive.protected and archive.changed() == "results" and not archive.gone() and not archive.outside():
        try:
            archive.save(links=studio.archive_links or "keep")
        except (OSError, ValueError):
            pass                                                   # a PDF that can be built again
    if studio.root in (Path.cwd().resolve(), *Path.cwd().resolve().parents):
        os.chdir(archive.root.parent)                              # Windows removes no folder that is a program's working one
    studio.end_views()
    kept = archive.close()
    for file in (studio._pin_file(), studio._folder_file(studio.tabs)):
        if file is not None:
            file.unlink(missing_ok=True)
    studio.archive, studio.archive_closed = None, True
    return kept


def server_ends(studio) -> None:
    """The server ends without a word from its window. Text that is not in the archive, and the folder of an archive that is gone, wait
    for the next start; anything else is tidied up."""
    archive = studio.archive
    if archive is None:
        return
    if archive.changed() == "text" or archive.gone():
        archive.unlock()
    else:
        finish(studio)
