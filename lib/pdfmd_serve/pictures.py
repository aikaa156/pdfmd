"""Write a clipboard picture beside a saved text. The editor inserts the returned link."""
import json
import os
import re
from datetime import datetime
from urllib.parse import quote

from pdfmd_routing.outside import MARKDOWN

from .attach import _free
from .core import ApiError, PROJECT_PRIVATE_DIRS, writing


def extension(data):
    if isinstance(data, (bytes, bytearray)):
        if data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"):
            return ".png"
        if data.startswith(b"\xff\xd8\xff"):
            return ".jpg"
        if data.startswith((b"GIF87a", b"GIF89a")):
            return ".gif"
        if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
            return ".webp"
    raise ApiError(400, "picture", "Paste a PNG, JPEG, GIF or WebP picture.")


def check(part):
    if (not part or part.startswith(".") or part.endswith((" ", ".")) or part.casefold() in PROJECT_PRIVATE_DIRS
            or re.search(r'[\x00-\x1f<>:"/\\|?*]', part) or re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", part)):
        raise ApiError(400, "picture_path", "Choose a simple name and a folder inside the project.")


def destination(studio, note, query):
    here = note.parent
    for parent in note.parents:
        config = parent / ".obsidian"
        if config.is_dir():
            settings = config / "app.json"
            if settings.resolve() != settings or config.resolve() != config:
                raise ApiError(403, "outside", "Use an Obsidian settings folder inside the project.")
            try:
                options = json.loads(settings.read_text(encoding="utf-8-sig")) if settings.exists() else {}
                folder = options.get("attachmentFolderPath", "") if isinstance(options, dict) else None
                if not isinstance(folder, str):
                    raise ValueError
            except ValueError:
                raise ApiError(400, "vault", "Check the attachment folder in Obsidian settings.") from None
            relative = folder.startswith("./")
            return (here if relative else parent), (folder[2:] if relative else "" if folder == "/" else folder), "Pasted image {time}", True
        if parent == studio.root:
            break
    # Insert Image and the builder resolve links in included chapters from the main document.
    home, _ = studio.resolve(str(studio.document_of(note) or note))
    return home.parent, query.get("folder", "images"), query.get("pattern", "{document}-{number}"), False


def paste(studio, query, data):
    suffix = extension(data)
    note, _ = studio.resolve(query.get("path"))
    if not note.is_file():
        raise ApiError(404, "no_file", "Save the text before pasting a picture.")
    if studio.unsaved is not None or note.suffix.lower() not in MARKDOWN:
        raise ApiError(400, "document", "Save a Markdown document before pasting a picture.")
    base, folder, pattern, vault = destination(studio, note, query)
    directory = base
    if folder not in ("", "."):
        for part in folder.split("/"):
            check(part)
            directory /= part
    if directory.resolve() != directory:
        raise ApiError(403, "outside", "Choose a picture folder without symbolic links.")
    # A picked file supplies a suggested name only. Its bytes come from the picker.
    if "copy" in query:
        check(query["copy"])
        pattern = "{name}"
    check(pattern)
    pattern = pattern.replace("{time}", datetime.now().strftime("%Y%m%d%H%M%S"))
    with writing(folder):
        # A bare vault embed searches beside the text and in the vault root first.
        reserved = set()
        if vault:
            for location in {note.parent, base}:
                reserved.update(item.stem.casefold() for item in location.iterdir())
        while True:
            source = os.path.splitext(query.get("copy", "picture"))[0] + suffix
            path = _free(directory, pattern, note.stem, source, reserved)
            check(path.stem)
            directory.mkdir(parents=True, exist_ok=True)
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
            link = f"![[{path.name}]]" if vault else f"![]({quote(path.relative_to(base).as_posix())})"
            result = {"path": path.relative_to(studio.root).as_posix(), "text": link}
            if "copy" in query:
                result["link"] = quote(os.path.relpath(path, note.parent if vault else base).replace(os.sep, "/"))
            return 201, result
