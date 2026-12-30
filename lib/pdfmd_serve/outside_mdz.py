"""Convert an outside archive as a single foreign text. Never open a project or unpack its tree."""

from __future__ import annotations

import secrets
import shutil
import unicodedata
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZIP_STORED

from pdfmd_mdz import container, route
from pdfmd_routing.outside import MARKDOWN

from . import share
from .core import ApiError
from .outside import Outside, _room, _wanted


def take_archive(studio, name: str, data: bytes) -> tuple[int, dict]:
    with studio.lock:
        if studio.closed:
            raise ApiError(503, "closing", "the server is ending")
        _room(studio, len(data))
        home = share._home(studio).resolve()
    ident = secrets.token_hex(16)
    folder = home / ident
    try:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "input.mdz"
            path.write_bytes(data)
            with container.open_zip(path) as archive:
                # The specification names two ways to pack. Older Pythons unpack the others whole before anyone can count.
                if any(info.compress_type not in (ZIP_STORED, ZIP_DEFLATED) for info in archive.infolist()):
                    raise container.MdzError("ERR_ZIP_INVALID", "It is packed in a way that MDZip does not name.")
            found, manifest = route.opened(path, SimpleNamespace(mdz_lenient=False, entry=None))
            entry = route.entry_of(found, manifest, None)
            if PurePosixPath(entry).suffix.lower() not in MARKDOWN or route.is_sidecar(entry):
                raise ApiError(400, "mdz", "The main document must be Markdown.")
            main = found.files[entry].file_size
            with studio.lock:
                _room(studio, main)
            text = container.read_file(found, entry)
            names = [] if studio.outside_seconds == 0 else _wanted(text, studio.outside_seconds)
            stored = {unicodedata.normalize("NFC", key): key for key in found.files}
            pictures = {}
            for relative in names:
                key = stored.get(unicodedata.normalize("NFC", str(PurePosixPath(entry).parent / relative)))
                if key and not route.is_sidecar(key):
                    pictures[relative] = key
            sizes = {relative: found.files[key].file_size for relative, key in pictures.items()}
            used = {entry, "manifest.json", *pictures.values()}
            omitted = [key for key in found.files if key not in used] + found.links
            item = Outside(folder / (Path(name).stem + ".md"), main, sizes, name, omitted)
            with studio.lock:
                _room(studio, main + sum(sizes.values()), 1 + len(sizes))
            # Unpacked without the lock, so that a large picture keeps nobody waiting. Then the room is looked at again: another upload may have taken it.
            folder.mkdir(mode=0o700)
            try:
                item.path.write_bytes(text)
                with container.open_zip(path) as archive:
                    for relative, key in pictures.items():
                        target = folder.joinpath(*relative.split("/"))
                        try:
                            target.parent.mkdir(parents=True, exist_ok=True)
                            handle = target.open("xb")
                        except (FileExistsError, NotADirectoryError):       # a.png and A.png are one file on this disk: the first stays, the other is named
                            del sizes[relative]
                            omitted.append(key)
                            continue
                        with handle:
                            handle.writelines(container.contents(archive, found.files[key], key))
                with studio.lock:
                    if studio.closed:
                        raise ApiError(503, "closing", "the server is ending")
                    _room(studio, main + sum(sizes.values()), 1 + len(sizes))
                    studio.outside[ident] = item
            except BaseException:
                shutil.rmtree(folder, ignore_errors=True)
                raise
            return 201, item.told(ident)
    except container.MdzError as error:
        said = str(error).encode("utf-8", "replace").decode("utf-8")             # half a character in a manifest cannot be sent
        raise ApiError(413 if error.code == "ERR_LIMIT_EXCEEDED" else 400, "mdz", said) from None
    except (OSError, ValueError, RecursionError):
        raise ApiError(400, "mdz", "The archive could not be read for conversion.") from None
