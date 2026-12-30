"""The ZIP of an `.mdz`: its names checked, its sizes counted, its files written to a folder.

Numbers in brackets are sections of MDZip's specification 1.2.2 (github.com/mdzip-project/mdzip-spec, CC BY 4.0). What it leaves to the reader is decided
here so that nothing is chosen in silence: a name that could mean two files, or lead out of the folder, refuses the archive. Reads nothing of pdfmd."""

from __future__ import annotations

import copy
import stat
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path

RESERVED = frozenset('\\:*?"<>|')
OTHER_ARCHIVES = ((b"7z\xbc\xaf\x27\x1c", "a 7z archive"), (b"Rar!", "a RAR archive"), (b"\x1f\x8b", "a gzip archive"), (b"\xfd7zXZ", "an xz archive"),
                  (b"%PDF-", "a PDF"))
READABLE = {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA}      # [4] asks for the first two; Python reads the others as well
BLOCK = 1 << 16
DAMAGE = (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, NotImplementedError,
          *([zipfile.lzma.LZMAError] if getattr(zipfile, "lzma", None) else []))          # a Python can be built without it


class MdzError(ValueError):
    """The archive is not opened; ``code`` is the specification's name for the reason, ``candidates`` the Markdown files to choose from."""

    def __init__(self, code: str, message: str, candidates: tuple[str, ...] = ()):
        super().__init__(message)
        self.code, self.candidates = code, candidates


@dataclass(frozen=True)
class Limits:
    """Zero is no limit. The numbers are the specification's reference limits (settings `mdz-max-*`)."""

    files: float = 100000
    file_bytes: float = 1 << 30
    total_bytes: float = 1 << 32
    ratio: float = 1000
    ratio_from_bytes: float = 1 << 20
    manifest_bytes: float = 1 << 24

    def over(self, name: str, value: float) -> bool:
        limit = getattr(self, name)
        return 0 < limit < value


@dataclass
class Archive:
    path: Path
    files: dict[str, zipfile.ZipInfo] = field(default_factory=dict)      # the name as it is stored -> its record
    folders: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)                       # symbolic links and other special files: named, never followed [13.1]
    left_out: list[tuple[str, str]] = field(default_factory=list)        # (name, why): with ``lenient`` only
    notes: list[tuple[str, str]] = field(default_factory=list)           # (code, what is not as it should be)

    def find(self, name: str) -> str | None:
        """The stored name that equals ``name`` after NFC; upper and lower case differ [5.4.1]."""
        if name in self.files:
            return name
        wanted = unicodedata.normalize("NFC", name)
        return next((stored for stored in self.files if unicodedata.normalize("NFC", stored) == wanted), None)


def stored_name(info: zipfile.ZipInfo) -> tuple[str, bool]:
    """(the name, whether it is certain). Python reads a name without the UTF-8 flag as cp437; the specification asks for UTF-8 there too [4]."""
    name = info.orig_filename                       # `filename` is cut at a NUL and has the system's separator changed
    if info.flag_bits & 0x800:
        return name, True
    try:
        return name.encode("cp437").decode("utf-8"), True
    except UnicodeError:
        return name, False


def name_problem(name: str) -> str | None:
    """Why a name may not stand in an archive [5.4], or None. A directory's last slash is not part of what is given here."""
    if not name:
        return "it is empty"
    if name.startswith("/"):
        return "it starts with a slash"
    if any(ord(sign) < 32 or 127 <= ord(sign) < 160 for sign in name):
        return "it holds a control character"
    bad = sorted(RESERVED.intersection(name))
    if bad:
        return "it holds " + " ".join(bad)
    parts = name.split("/")
    if ".." in parts:
        return "it leads out of the archive (..)"
    if "" in parts or "." in parts:
        return "it has an empty part or a single dot"
    return None


class Listed(zipfile.ZipFile):
    """A ZIP whose directory has the last word on names. The specification asks for it where a file's own header says another one [4]; Python's
    `zipfile` calls such a file damaged, so it is given the header's name to compare with."""

    def open(self, name, mode="r", pwd=None, *, force_zip64=False):
        if mode == "r":
            info = name if isinstance(name, zipfile.ZipInfo) else self.getinfo(name)
            self.fp.seek(info.header_offset)
            header = self.fp.read(30)
            if len(header) == 30 and header.startswith(b"PK\3\4"):
                own = self.fp.read(int.from_bytes(header[26:28], "little"))
                name = copy.copy(info)
                try:
                    name.orig_filename = own.decode("utf-8" if header[7] & 0x08 else "cp437")         # as `zipfile` reads it: by the header's own flag
                except UnicodeDecodeError as error:
                    raise zipfile.BadZipFile(f"the name in its header is not the UTF-8 it says it is ({error.reason})") from None
        return super().open(name, mode, pwd, force_zip64=force_zip64)


def open_zip(path: Path) -> zipfile.ZipFile:
    try:
        return Listed(path)
    except zipfile.BadZipFile as error:
        with path.open("rb") as handle:
            start = handle.read(8)
        what = next((kind for mark, kind in OTHER_ARCHIVES if start.startswith(mark)), None)
        raise MdzError("ERR_ZIP_INVALID", f"it is {what}, not a ZIP, which an .mdz is" if what else f"it is no ZIP archive ({error})") from None
    except (ValueError, NotImplementedError, OverflowError) as error:
        raise MdzError("ERR_ZIP_INVALID", f"its list of files cannot be read ({error})") from None


def read(path: Path, limits: Limits, lenient: bool = False) -> Archive:
    """What the archive holds, checked; nothing is unpacked. ``lenient`` leaves out what would refuse the archive for one name alone."""
    found = Archive(path)
    with open_zip(path) as archive:
        infos = archive.infolist()
    if limits.over("files", len(infos)):
        raise MdzError("ERR_LIMIT_EXCEEDED", f"it holds {len(infos)} files, over the limit of {limits.files:g} (mdz-max-files)")
    # The names so far (NFC) as a tree: (the number of the folder, a part of the name) -> its number. A name of thirty thousand folders then costs its length.
    steps: dict[tuple[int, str], int] = {}
    file_steps: set[int] = set()
    total = 0

    def refuse(code: str, name: str, why: str) -> None:
        if not lenient:
            raise MdzError(code, why)
        found.left_out.append((name, why))

    for info in infos:
        name, certain = stored_name(info)
        if not certain:
            found.notes.append(("name-encoding", f"{name!r}: the name is not UTF-8; it is read as the old DOS character set"))
        folder = name.endswith("/")
        plain = name[:-1] if folder else name
        problem = name_problem(plain)
        if problem:
            refuse("ERR_PATH_INVALID", name, f"the name {name!r} is not allowed: {problem}")
            continue
        key = unicodedata.normalize("NFC", plain)
        parts = key.split("/")
        at = known = 0                              # how many of its parts are there already, and the number of the last of them
        while known < len(parts) and (at, parts[known]) in steps:       # a file has nothing below it, so the walk ends there
            at = steps[at, parts[known]]
            known += 1
        whole, is_file = known == len(parts), at in file_steps
        if is_file and (folder or not whole) or whole and not is_file and not folder:
            refuse("ERR_PATH_CONFLICT", name, f"{plain if whole else '/'.join(parts[:known])!r} is a file and a folder at once")
            continue
        if is_file:
            refuse("ERR_DUPLICATE_PATH", name, f"{plain!r} is there twice")
            continue
        if limits.over("files", len(steps) - len(file_steps) + len(parts) - known - (not folder)):
            raise MdzError("ERR_LIMIT_EXCEEDED", f"its names make more folders than the limit of {limits.files:g} (mdz-max-files)")
        for part in parts[known:]:
            steps[at, part] = len(steps) + 1
            at = len(steps)
        if folder:
            found.folders.append(plain)
            continue
        file_steps.add(at)
        kind = stat.S_IFMT(info.external_attr >> 16) if info.create_system == 3 else 0
        if kind not in (0, stat.S_IFREG):
            found.links.append(plain)
            continue
        if info.flag_bits & 0x1:
            raise MdzError("ERR_ZIP_ENCRYPTED", f"{plain!r} is encrypted, which an .mdz may not be")
        if info.compress_type not in READABLE:
            raise MdzError("ERR_ZIP_INVALID", f"{plain!r} is packed by a method that pdfmd does not read (number {info.compress_type})")
        if limits.over("file_bytes", info.file_size):
            raise MdzError("ERR_LIMIT_EXCEEDED", f"{plain!r} has {readable(info.file_size)}, over the limit of {readable(limits.file_bytes)} (mdz-max-file-mb)")
        if info.file_size > limits.ratio_from_bytes and limits.over("ratio", info.file_size / max(1, info.compress_size)):
            raise MdzError("ERR_LIMIT_EXCEEDED", f"{plain!r} would grow more than {limits.ratio:g} times (mdz-max-ratio)")
        total += info.file_size
        if limits.over("total_bytes", total):
            raise MdzError("ERR_LIMIT_EXCEEDED", f"its files have more than {readable(limits.total_bytes)} together (mdz-max-total-mb)")
        found.files[plain] = info
    by_case: dict[str, str] = {}
    for name in found.files:
        other = by_case.setdefault(unicodedata.normalize("NFC", name).casefold(), name)
        if other != name:
            found.notes.append(("case-collision", f"{other!r} and {name!r} differ only in upper and lower case; some systems hold one of them only"))
    if found.links:
        found.notes.append(("special-files", "links and special files are not followed: " + ", ".join(found.links)))
    return found


def readable(size: float) -> str:
    """A size to read: bytes, KB or MB."""
    for unit, name in ((1 << 20, "MB"), (1 << 10, "KB")):
        if size >= unit:
            return f"{size / unit:.4g} {name}"
    return f"{size:g} bytes"


def contents(archive: zipfile.ZipFile, info: zipfile.ZipInfo, name: str):
    """The bytes of one file, block by block. What comes out is counted: a stated size can lie [13.1]."""
    count = 0
    try:
        with archive.open(info) as source:
            while True:
                block = source.read(BLOCK)
                if not block:
                    break
                count += len(block)
                if count > info.file_size:
                    raise MdzError("ERR_LIMIT_EXCEEDED", f"{name!r} is larger than it says")
                yield block
    except DAMAGE as error:
        raise MdzError("ERR_ZIP_INVALID", f"{name!r} is damaged ({error})") from None
    if count != info.file_size:
        raise MdzError("ERR_ZIP_INVALID", f"{name!r} is damaged (it ends after {count} of {info.file_size} bytes)")


def read_file(found: Archive, name: str) -> bytes:
    with open_zip(found.path) as archive:
        return b"".join(contents(archive, found.files[name], name))


def unpack(found: Archive, folder: Path, place) -> list[tuple[str, str]]:
    """Write every file under ``folder``; [(name, why)] of those this system cannot hold. ``place(folder, name)`` gives the checked path or raises
    ValueError. A name is never changed in silence and a file never written over [5.4, 13.1]."""
    kept: list[tuple[str, str]] = []
    with open_zip(found.path) as archive:
        for name in found.folders:
            try:
                place(folder, name).mkdir(parents=True, exist_ok=True)
            except (OSError, ValueError) as error:
                kept.append((name + "/", str(error)))
        for name, info in found.files.items():
            try:
                target = place(folder, name)
                target.parent.mkdir(parents=True, exist_ok=True)
                handle = target.open("xb")
            except FileExistsError:
                kept.append((name, "a file whose name differs only in upper and lower case is there"))
                continue
            except (OSError, ValueError) as error:
                kept.append((name, str(error)))
                continue
            with handle:
                for block in contents(archive, info, name):
                    handle.write(block)
    return kept
