"""Save-back backend for editing an unpacked `.mdz` archive (docs/design/mdz.md §5, step 5).

An archive opened for editing is unpacked into ``work_dir`` while two sidecar files sit
beside ``work_dir`` (never inside it): ``.<name>.mdz-record.json`` tracks every entry's
SHA-256, unpack status and the archive's own SHA-256, and ``.<name>.mdz-preserved.zip``
caches original ``manifest.json``, un-unpacked entries (sidecar, unmodified generated TOCs,
OS-refused names) and original symlink entries so save-back stays self-contained even if
the archive is moved or overwritten while open.

Reads ``core.atomic_write_text`` and ``core.display_path`` through ``pdfmd_base.core``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import itertools
import json
import os
import shutil
import sys
import unicodedata
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

import pdfmd_attach
from pdfmd_base import core
from pdfmd_log import emit

from .container import Archive, MdzError, contents, name_problem, open_zip, read, stored_name, unpack
from .manifest import MARKDOWN, NAME, Manifest, dump, merge_manifest, parse
from .route import entry_of, is_sidecar, limits, place, title_from_text
from .trust import archive_digest, code_digest, inspect_code, is_foreign, is_trusted_code, record_editing, record_saved, remember_trust
from .writer import DEFAULT_ZIP_TIME, DOC_SUFFIXES, SKIP_DIRS, SKIP_NAMES, SPEC_VERSION, _compression_for, is_working_file, producer, title_of, verify_archive

RECORD_VERSION = 1
RESULT_SUFFIXES = (".pdf", ".html", ".docx", ".pptx", ".epub", ".odt")      # what a build writes beside its document
SYMLINK_POLICIES = ("keep", "remove", "regular")


@dataclass
class EntryRecord:
    sha256: str
    size: int
    compress_type: int
    unpacked: bool
    reason: str | None = None


@dataclass
class OpenRecord:
    version: int
    archive_path: str
    archive_sha256: str
    work_dir: str
    entry: str | None
    manifest_present: bool
    manifest_raw_sha256: str | None
    entries: dict[str, dict]
    not_unpacked: dict[str, str]
    folders: list[str]
    symlinks: list[str]
    sidecar_entries: list[str]
    generated_skipped: list[str]
    opened_at: str
    foreign: bool = True            # somebody else's when it was opened: a save here does not make its code the person's own
    code_trusted: bool = False      # its code was allowed for good (`trusted-mdz.json`)
    entry_named: str | None = None  # what the manifest names as the first file, when that is not in the archive
    xattrs: dict[str, str] = field(default_factory=dict)  # macOS extended attributes of the opened archive (base64 values)

    def held(self, name: str) -> bytes:
        """The content of an entry that was not unpacked."""
        hit = _read_zip_entries_map(preserved_path_for(Path(self.work_dir))).get(name)
        return hit[1] if hit else b""


@dataclass
class SaveResult:
    path: Path
    archive_sha256: str
    conflicted: bool
    original_path: Path
    kept_unpacked: list[str]
    added: list[str]
    modified: list[str]
    removed: list[str]
    symlinks_kept: list[str]
    symlinks_removed: list[str]
    symlinks_repaired: list[str]
    manifest_created: bool
    repacked: list[str] = field(default_factory=list)       # were packed by a method that an .mdz may not use [4]


def record_path_for(work_dir: Path) -> Path:
    """Path of the sibling JSON open record for ``work_dir`` (never inside ``work_dir``)."""
    resolved = Path(os.path.abspath(work_dir))
    return resolved.parent / f".{resolved.name}.mdz-record.json"


def preserved_path_for(work_dir: Path) -> Path:
    """Path of the sibling preserved-entries ZIP for ``work_dir`` (never inside ``work_dir``)."""
    resolved = Path(os.path.abspath(work_dir))
    return resolved.parent / f".{resolved.name}.mdz-preserved.zip"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _utc_now_rfc3339() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _default_host_label() -> str:
    if sys.platform == "darwin":
        return "this Mac"
    if os.name == "nt":
        return "this PC"
    return "this computer"


def _capture_xattrs(path: Path) -> dict[str, str]:
    """Capture extended attributes of ``path`` as ``{name: base64}`` (macOS only)."""
    if sys.platform != "darwin" or not path.exists():
        return {}
    from pdfmd_base.xattr import get_xattr, list_xattrs

    captured: dict[str, str] = {}
    for name in list_xattrs(path):
        value = get_xattr(path, name)
        if value is not None:
            captured[name] = base64.b64encode(value).decode("ascii")
    return captured


def _decode_xattrs(encoded: dict[str, str]) -> dict[str, bytes]:
    decoded: dict[str, bytes] = {}
    for name, value in encoded.items():
        if not isinstance(name, str) or not isinstance(value, str):
            continue
        try:
            decoded[name] = base64.b64decode(value.encode("ascii"))
        except (ValueError, binascii.Error):
            continue
    return decoded


def _copy_zip_info(name: str, orig: zipfile.ZipInfo | None, *, compress_type: int | None = None, regular: bool = False) -> zipfile.ZipInfo:
    date_time = orig.date_time if orig is not None else DEFAULT_ZIP_TIME
    info = zipfile.ZipInfo(name, date_time=date_time)
    if orig is not None and not regular:
        info.create_system = orig.create_system
        info.external_attr = orig.external_attr
        info.flag_bits = orig.flag_bits & ~0x1
        info.compress_type = (
            orig.compress_type if (compress_type is None and orig.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
            else (zipfile.ZIP_DEFLATED if compress_type is None else compress_type)
        )
    else:
        info.create_system = 0
        info.external_attr = 0
        info.compress_type = _compression_for(name) if compress_type is None else compress_type
    if any(ord(ch) > 127 for ch in name):
        info.flag_bits |= 0x800
    return info


def _write_preserved_zip(pres_path: Path, items: dict[str, tuple[zipfile.ZipInfo | None, bytes, bool]]) -> None:
    """Write ``pres_path`` atomically with ``{name: (orig_info, payload, is_regular)}``."""
    pres_path.parent.mkdir(parents=True, exist_ok=True)
    handle = NamedTemporaryFile(dir=pres_path.parent, prefix=".pdfmd-mdz-", suffix=".part", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            with zipfile.ZipFile(handle, "w") as zf:
                for arc_path in sorted(items):
                    orig_info, payload, is_regular = items[arc_path]
                    if is_regular:
                        info = _copy_zip_info(arc_path, orig_info, regular=True)
                    else:
                        info = _copy_zip_info(arc_path, orig_info, regular=False)
                    zf.writestr(info, payload)
        temporary.replace(pres_path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _write_record(rec_path: Path, record: OpenRecord) -> None:
    rec_path.parent.mkdir(parents=True, exist_ok=True)
    core.atomic_write_text(
        rec_path,
        json.dumps(asdict(record), indent=2, ensure_ascii=False) + "\n",
        newline="\n",
    )


def _read_zip_entries_map(path: Path) -> dict[str, tuple[zipfile.ZipInfo, bytes]]:
    result: dict[str, tuple[zipfile.ZipInfo, bytes]] = {}
    if not path.is_file():
        return result
    with open_zip(path) as zf:
        for info in zf.infolist():
            name, _certain = stored_name(info)
            if name.endswith("/"):
                continue
            result[name] = (info, zf.read(info))
    return result


def open_for_editing(
    archive_path: Path,
    work_dir: Path,
    *,
    record_path: Path | None = None,
    lenient: bool = False,
    entry: str | None = None,
    unpack_sidecar: bool = False,
    unpack_manifest: bool = False,
    hold=None,
) -> OpenRecord:
    """Unpack ``archive_path`` into empty ``work_dir`` and write sibling record & preserved zip. ``hold(name)``: a file that stays out of the folder
    until its code may run (`release`); a save keeps it."""
    archive_path = Path(os.path.abspath(archive_path))
    work_dir = Path(os.path.abspath(work_dir))
    rec_path = Path(os.path.abspath(record_path)) if record_path is not None else record_path_for(work_dir)
    pres_path = preserved_path_for(work_dir)

    if work_dir.is_symlink() or (work_dir.exists() and (not work_dir.is_dir() or any(work_dir.iterdir()))):
        raise MdzError("ERR_WORKDIR_NOT_EMPTY", f"{core.display_path(work_dir)} is not empty; refusing to unpack over it")

    allowed = limits()
    arc_sha = archive_digest(archive_path)
    found = read(archive_path, allowed, lenient)

    manifest_present = NAME in found.files
    manifest_raw: bytes | None = None
    manifest_raw_sha: str | None = None
    parsed = Manifest()

    with open_zip(archive_path) as zf:
        raw_by_name: dict[str, bytes] = {}
        info_by_name: dict[str, zipfile.ZipInfo] = {}
        for name, info in found.files.items():
            raw_by_name[name] = b"".join(contents(zf, info, name))
            info_by_name[name] = info

        if manifest_present:
            manifest_raw = raw_by_name[NAME]
            manifest_raw_sha = _sha256(manifest_raw)
            try:
                if allowed.over("manifest_bytes", found.files[NAME].file_size):
                    raise MdzError("ERR_LIMIT_EXCEEDED", "manifest.json exceeds mdz-max-manifest-mb")
                parsed = parse(manifest_raw)
            except MdzError:
                if not lenient:
                    raise
                parsed = Manifest(present=True)

        symlink_infos: dict[str, tuple[zipfile.ZipInfo, bytes]] = {}
        if found.links:
            link_set = set(found.links)
            for info in zf.infolist():
                name, _certain = stored_name(info)
                if name in link_set:
                    symlink_infos[name] = (info, zf.read(info))

    resolved_entry: str | None
    entry_named = None
    try:
        resolved_entry = entry_of(found, parsed, entry)
    except MdzError as error:
        if entry is None and error.code in ("ERR_ENTRYPOINT_UNRESOLVED", "ERR_ENTRYPOINT_MISSING"):
            resolved_entry = None
            entry_named = parsed.entry if error.code == "ERR_ENTRYPOINT_MISSING" else None
        else:
            raise

    foreign, _why = is_foreign(archive_path)
    code = inspect_code(found, parsed, resolved_entry or "") if foreign else []
    not_unpacked: dict[str, str] = {}
    sidecar_entries: list[str] = []
    generated_skipped: list[str] = []
    skip_unpack: set[str] = set()

    if manifest_present and not unpack_manifest:
        not_unpacked[NAME] = "manifest"
        skip_unpack.add(NAME)

    if hold is not None:
        for name in sorted(found.files):
            if name not in skip_unpack and not (parsed.ours and is_sidecar(name)) and hold(name):
                not_unpacked[name] = "held"
                skip_unpack.add(name)

    if parsed.ours:
        if not unpack_sidecar:
            for name in sorted(found.files):
                if is_sidecar(name):
                    not_unpacked[name] = "sidecar"
                    sidecar_entries.append(name)
                    skip_unpack.add(name)
        generated = parsed.data.get("pdfmd", {}).get("generated")
        if isinstance(generated, dict):
            for gen_name, expected_hash in generated.items():
                if not isinstance(expected_hash, str):
                    continue
                stored = found.find(gen_name)
                if stored is None or stored in skip_unpack:
                    continue
                if _sha256(raw_by_name[stored]) == expected_hash:
                    not_unpacked[stored] = "generated"
                    generated_skipped.append(stored)
                    skip_unpack.add(stored)

    work_dir.mkdir(parents=True, exist_ok=True)
    to_unpack = Archive(
        path=found.path,
        files={name: info for name, info in found.files.items() if name not in skip_unpack},
        folders=[name for name in found.folders if not (parsed.ours and not unpack_sidecar and is_sidecar(name))],
        links=list(found.links),
        left_out=list(found.left_out),
        notes=list(found.notes),
    )
    refused = unpack(to_unpack, work_dir, place)
    for ref_name, why in refused:
        if ref_name.endswith("/"):
            continue
        not_unpacked[ref_name] = why

    entries: dict[str, dict] = {}
    for name in sorted(found.files):
        raw = raw_by_name[name]
        info = info_by_name[name]
        reason = not_unpacked.get(name)
        entries[name] = asdict(EntryRecord(
            sha256=_sha256(raw),
            size=len(raw),
            compress_type=info.compress_type,
            unpacked=reason is None,
            reason=reason,
        ))

    preserved_items: dict[str, tuple[zipfile.ZipInfo | None, bytes, bool]] = {}
    if manifest_present and manifest_raw is not None:
        preserved_items[NAME] = (info_by_name[NAME], manifest_raw, True)
    for name in not_unpacked:
        if name == NAME:
            continue
        if name in raw_by_name:
            preserved_items[name] = (info_by_name[name], raw_by_name[name], True)
    for sym_name, (sym_info, sym_bytes) in symlink_infos.items():
        preserved_items[sym_name] = (sym_info, sym_bytes, False)

    _write_preserved_zip(pres_path, preserved_items)

    record = OpenRecord(
        version=RECORD_VERSION,
        archive_path=str(archive_path),
        archive_sha256=arc_sha,
        work_dir=str(work_dir),
        entry=resolved_entry,
        manifest_present=manifest_present,
        manifest_raw_sha256=manifest_raw_sha,
        entries=entries,
        not_unpacked=not_unpacked,
        folders=list(found.folders),
        symlinks=sorted(found.links),
        sidecar_entries=sorted(sidecar_entries),
        generated_skipped=sorted(generated_skipped),
        opened_at=_utc_now_rfc3339(),
        foreign=foreign,
        code_trusted=bool(code) and is_trusted_code(archive_path, code_digest(code)),
        entry_named=entry_named,
        xattrs=_capture_xattrs(archive_path),
    )
    _write_record(rec_path, record)
    return record


def load_record(record_path: Path) -> OpenRecord:
    """Load an :class:`OpenRecord` from ``record_path``."""
    data = json.loads(Path(record_path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise MdzError("ERR_RECORD_INVALID", f"{record_path}: record is not a JSON object")
    return OpenRecord(
        version=int(data["version"]),
        archive_path=str(data["archive_path"]),
        archive_sha256=str(data["archive_sha256"]),
        work_dir=str(data["work_dir"]),
        entry=data.get("entry"),
        manifest_present=bool(data["manifest_present"]),
        manifest_raw_sha256=data.get("manifest_raw_sha256"),
        entries=dict(data.get("entries", {})),
        not_unpacked=dict(data.get("not_unpacked", {})),
        folders=list(data.get("folders", [])),
        symlinks=list(data.get("symlinks", [])),
        sidecar_entries=list(data.get("sidecar_entries", [])),
        generated_skipped=list(data.get("generated_skipped", [])),
        opened_at=str(data.get("opened_at", "")),
        foreign=data.get("foreign") is not False,
        code_trusted=data.get("code_trusted") is True,
        entry_named=data["entry_named"] if isinstance(data.get("entry_named"), str) else None,
        xattrs={str(k): str(v) for k, v in data["xattrs"].items()} if isinstance(data.get("xattrs"), dict) else {},
    )


def has_external_change(record: OpenRecord) -> bool:
    """Return ``True`` iff the archive at ``record.archive_path`` exists with a different SHA-256."""
    archive = Path(record.archive_path)
    if not archive.is_file():
        return False
    return archive_digest(archive) != record.archive_sha256


def conflict_path(target: Path, *, host_label: str | None = None, now: datetime | None = None) -> Path:
    """Return a free sibling conflict copy path: ``<stem> (from <host_label>, <HH.MM>).mdz``."""
    target = Path(target)
    label = host_label if host_label is not None else _default_host_label()
    stamp = (now if now is not None else datetime.now()).strftime("%H.%M")
    candidate = target.parent / f"{target.stem} (from {label}, {stamp}).mdz"
    if not os.path.lexists(candidate):
        return candidate
    index = 2
    while True:
        candidate = target.parent / f"{target.stem} (from {label}, {stamp} {index}).mdz"
        if not os.path.lexists(candidate):
            return candidate
        index += 1


def _is_new_junk_file(filename: str, beside=()) -> bool:
    """``beside``: the names in its folder. LaTeX's own files (`report.log`) are junk only beside their document: `spectrum.out` is somebody's data."""
    if filename.casefold() in SKIP_NAMES or is_working_file(filename):
        return True
    lower = filename.casefold()
    stem = next((lower[:-len(end)] for end in pdfmd_attach.BUNDLE_SKIP_SUFFIXES if lower.endswith(end)), None)
    return stem is not None and any(name.casefold() in {stem + end for end in DOC_SUFFIXES} for name in beside)


def _new_files(record: OpenRecord, work_dir: Path):
    """(name, path) of each file in the folder that the record does not know and a save takes."""
    for folder, dirnames, filenames in os.walk(work_dir, followlinks=False):
        folder_path = Path(folder)
        dirnames[:] = sorted(
            dirname for dirname in dirnames
            if dirname not in SKIP_DIRS and not is_working_file(dirname) and not (folder_path / dirname).is_symlink()
        )
        for filename in sorted(filenames):
            if _is_new_junk_file(filename, filenames):
                continue
            full = folder_path / filename
            if full.is_symlink() or not full.is_file():
                continue
            rel = Path(os.path.relpath(full, work_dir)).as_posix()
            if rel != NAME and rel not in record.entries:
                yield rel, full


def changes(record: OpenRecord, digest=None, made=None) -> str:
    """What a save would write: "" nothing; "results" only what a build leaves: a PDF or another result beside a document of its name, the build history,
    backups; "text" anything else. ``digest(path)`` gives the SHA-256 of a file (a caller that asks often remembers it). ``made(path, document)``: whether
    pdfmd wrote the file as it is now; one with somebody's marks or corrections cannot be built again, so it is text."""
    from pdfmd_output.keep import pdfmd_wrote

    made = made or pdfmd_wrote
    digest = digest or archive_digest
    work_dir = Path(record.work_dir)
    found = ""

    def result(name: str) -> bool:
        path = Path(name)
        if ".backups" in path.parts or path.suffix.casefold() in (".hst", ".bak"):
            return True
        document = next((file for end in DOC_SUFFIXES if (file := work_dir / path.with_suffix(end)).is_file()), None)
        if path.suffix.casefold() not in RESULT_SUFFIXES or document is None:
            return False
        return not (work_dir / path).is_file() or made(work_dir / path, document)               # one that is gone is built again

    def differs(name: str, entry: dict) -> bool:
        path = work_dir / Path(*name.split("/"))
        if path.is_symlink() or not path.is_file():
            return bool(entry.get("unpacked"))
        if not entry.get("unpacked"):
            return entry.get("reason") in ("held", "generated")
        return path.stat().st_size != entry.get("size") or digest(path) != entry.get("sha256")

    changed = (name for name, entry in record.entries.items() if differs(name, entry))
    for name in itertools.chain(changed, (name for name, _path in _new_files(record, work_dir))):
        if not result(name):
            return "text"
        found = "results"
    return found


def release(record: OpenRecord) -> None:
    """The files that were held back come into the folder: their code may run now. One that the person has written there meanwhile stays."""
    work_dir = Path(record.work_dir)
    kept = _read_zip_entries_map(preserved_path_for(work_dir))
    for name in [name for name, entry in record.entries.items() if entry.get("reason") == "held"]:
        target = place(work_dir, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(kept[name][1])
        record.entries[name].update(unpacked=True, reason=None)
        record.not_unpacked.pop(name, None)
    _write_record(record_path_for(work_dir), record)


def _parent_dirs(rel: str) -> set[str]:
    parts = unicodedata.normalize("NFC", rel).split("/")[:-1]
    return {"/".join(parts[:i]) for i in range(1, len(parts) + 1)}


def _first_in(names, manifest: Manifest) -> str | None:
    """The file that an archive of these files opens first, or None when there is none."""
    try:
        return entry_of(Archive(path=Path(), files=dict.fromkeys(names)), manifest, None)
    except MdzError:
        return None


def _with_first(raw: bytes, names, before: str | None, chosen: str | None, created: bool) -> bytes:
    """manifest.json with the first file that the person ``chosen``. Without a choice it says so itself only where no `entryPoint` stands and the files of this save
    would make another file the first than ``before`` [14.1], or where the manifest is new."""
    manifest = parse(raw)
    first = chosen
    if first is None and manifest.entry is None:
        found = _first_in(names, manifest)
        kept = before if before in names and before.lower().endswith(MARKDOWN) else None
        first = (kept or found) if created or kept and found != kept else None
    if first is None or not first.lower().endswith(MARKDOWN):
        return raw
    updates: dict = {"entryPoint": unicodedata.normalize("NFC", first)}
    if manifest.ours:
        updates["pdfmd"] = {"main": first}
    return dump(merge_manifest(manifest.data, updates))


def save_back(
    record: OpenRecord,
    *,
    record_path: Path | None = None,
    output: Path | None = None,
    manifest_updates: dict | None = None,
    first: str | None = None,
    symlink_policy: str = "keep",
    overwrite_conflict: bool = False,
    host_label: str | None = None,
    now: datetime | None = None,
) -> SaveResult:
    """Pack edits from ``record.work_dir`` back into the archive atomically and update the record. ``first``: the Markdown file that opens first from now on."""
    if symlink_policy not in SYMLINK_POLICIES:
        raise ValueError(f"Unknown symlink_policy {symlink_policy!r}; expected one of {', '.join(SYMLINK_POLICIES)}")
    if manifest_updates is not None and not isinstance(manifest_updates, dict):
        raise ValueError("manifest_updates must be a mapping or None")

    original_path = Path(record.archive_path)
    work_dir = Path(record.work_dir)
    rec_path = Path(os.path.abspath(record_path)) if record_path is not None else record_path_for(work_dir)
    pres_path = preserved_path_for(work_dir)
    target = Path(os.path.abspath(output)) if output is not None else original_path

    preserved_map = _read_zip_entries_map(pres_path)
    original_fallback: dict[str, tuple[zipfile.ZipInfo, bytes]] | None = None

    def fetch_preserved(name: str) -> tuple[zipfile.ZipInfo | None, bytes | None]:
        nonlocal original_fallback
        hit = preserved_map.get(name)
        if hit is not None:
            return hit
        if original_fallback is None:
            original_fallback = _read_zip_entries_map(original_path) if original_path.is_file() else {}
        hit = original_fallback.get(name)
        if hit is not None:
            return hit
        return None, None

    output_regular: dict[str, tuple[zipfile.ZipInfo | None, bytes]] = {}
    output_symlinks: dict[str, tuple[zipfile.ZipInfo | None, bytes]] = {}
    new_entries: dict[str, dict] = {}
    new_not_unpacked: dict[str, str] = {}
    new_preserved: dict[str, tuple[zipfile.ZipInfo | None, bytes, bool]] = {}

    kept_unpacked: list[str] = []
    added: list[str] = []
    modified: list[str] = []
    removed: list[str] = []
    symlinks_kept: list[str] = []
    symlinks_removed: list[str] = []
    symlinks_repaired: list[str] = []

    taken_nfc: set[str] = set()
    used_parents: set[str] = set()

    def register_path(name: str) -> None:
        taken_nfc.add(unicodedata.normalize("NFC", name))
        used_parents.update(_parent_dirs(name))

    # 1. Existing tracked entries (excluding manifest.json, handled below).
    for name in sorted(record.entries):
        if name == NAME:
            continue
        info_rec = record.entries[name]
        disk_path = work_dir / Path(*name.split("/"))
        # a file that the person wrote under the name of one that is held back, or of the page of contents that pdfmd makes, takes its place
        if info_rec.get("unpacked") or info_rec.get("reason") in ("held", "generated") and disk_path.is_file() and not disk_path.is_symlink():
            if disk_path.is_symlink() or not disk_path.is_file():
                removed.append(name)
                continue
            payload = disk_path.read_bytes()
            digest = _sha256(payload)
            if digest != info_rec.get("sha256"):
                modified.append(name)
            compress = _compression_for(name)
            output_regular[name] = (None, payload)
            new_entries[name] = asdict(EntryRecord(
                sha256=digest,
                size=len(payload),
                compress_type=compress,
                unpacked=True,
                reason=None,
            ))
            register_path(name)
        else:
            orig_info, payload = fetch_preserved(name)
            if payload is None:
                raise MdzError("ERR_ARCHIVE_MISSING", f"cannot preserve un-unpacked entry {name!r}; neither preserved zip nor original archive holds it")
            reason = str(info_rec.get("reason") or record.not_unpacked.get(name) or "preserved")
            compress = _compression_for(name)
            output_regular[name] = (orig_info, payload)
            new_entries[name] = asdict(EntryRecord(
                sha256=_sha256(payload),
                size=len(payload),
                compress_type=compress,
                unpacked=False,
                reason=reason,
            ))
            new_not_unpacked[name] = reason
            new_preserved[name] = (orig_info, payload, True)
            kept_unpacked.append(name)
            register_path(name)

    # 2. New files in work_dir (never following symlinks, never writing new symlinks).
    for rel, full in _new_files(record, work_dir):
        problem = name_problem(rel)
        if problem:
            raise MdzError("ERR_PATH_INVALID", f"the name {rel!r} is not allowed: {problem}")
        key = unicodedata.normalize("NFC", rel)
        if key in taken_nfc:
            continue
        if key in used_parents or any(parent in taken_nfc for parent in _parent_dirs(rel)):
            raise MdzError("ERR_PATH_CONFLICT", f"{rel!r} is a file and a folder at once")
        payload = full.read_bytes()
        compress = _compression_for(rel)
        output_regular[rel] = (None, payload)
        new_entries[rel] = asdict(EntryRecord(
            sha256=_sha256(payload),
            size=len(payload),
            compress_type=compress,
            unpacked=True,
            reason=None,
        ))
        added.append(rel)
        register_path(rel)

    # 3. Existing symlinks from the original archive (P-008).
    if symlink_policy == "keep":
        for sym_name in record.symlinks:
            orig_info, payload = fetch_preserved(sym_name)
            if payload is None:
                continue
            output_symlinks[sym_name] = (orig_info, payload)
            new_preserved[sym_name] = (orig_info, payload, False)
            symlinks_kept.append(sym_name)
            register_path(sym_name)
    elif symlink_policy == "remove":
        symlinks_removed = list(record.symlinks)
    elif symlink_policy == "regular":
        for sym_name in record.symlinks:
            orig_info, payload = fetch_preserved(sym_name)
            if payload is None:
                continue
            compress = _compression_for(sym_name)
            output_regular[sym_name] = (None, payload)
            new_entries[sym_name] = asdict(EntryRecord(
                sha256=_sha256(payload),
                size=len(payload),
                compress_type=compress,
                unpacked=False,
                reason="repaired-symlink",
            ))
            new_not_unpacked[sym_name] = "repaired-symlink"
            new_preserved[sym_name] = (None, payload, True)
            symlinks_repaired.append(sym_name)
            register_path(sym_name)

    # 4. manifest.json (preserve unknown fields recursively, or create on first save).
    disk_manifest = work_dir / NAME
    disk_manifest_raw = disk_manifest.read_bytes() if (disk_manifest.is_file() and not disk_manifest.is_symlink()) else None
    manifest_created = False
    manifest_orig_info: zipfile.ZipInfo | None = None
    manifest_bytes: bytes
    manifest_unpacked = bool(record.entries.get(NAME, {}).get("unpacked"))

    if record.manifest_present:
        orig_info, orig_raw = fetch_preserved(NAME)
        manifest_orig_info = orig_info
        disk_edited = (
            manifest_unpacked
            and disk_manifest_raw is not None
            and _sha256(disk_manifest_raw) != record.manifest_raw_sha256
        )
        if disk_edited:
            assert disk_manifest_raw is not None
            if manifest_updates:
                base_data = parse(disk_manifest_raw).data
                manifest_bytes = dump(merge_manifest(base_data, manifest_updates))
            else:
                manifest_bytes = disk_manifest_raw
        elif manifest_updates:
            source_raw = orig_raw if orig_raw is not None else disk_manifest_raw
            if source_raw is None:
                raise MdzError("ERR_MANIFEST_INVALID", "original manifest.json could not be loaded")
            base_data = parse(source_raw).data
            manifest_bytes = dump(merge_manifest(base_data, manifest_updates))
        else:
            fallback_raw = orig_raw if orig_raw is not None else disk_manifest_raw
            if fallback_raw is None:
                raise MdzError("ERR_MANIFEST_INVALID", "original manifest.json could not be loaded")
            manifest_bytes = fallback_raw
    elif disk_manifest_raw is not None:
        manifest_unpacked = True
        if manifest_updates:
            base_data = parse(disk_manifest_raw).data
            manifest_bytes = dump(merge_manifest(base_data, manifest_updates))
        else:
            manifest_bytes = disk_manifest_raw
    else:
        manifest_unpacked = False
        new_data: dict = {
            "spec": {"version": SPEC_VERSION},
            "mode": "document",
            "producer": producer(),
        }
        if manifest_updates:
            new_data = merge_manifest(new_data, manifest_updates)
        manifest_bytes = dump(new_data)
        manifest_created = True

    manifest_bytes = _with_title(_with_first(manifest_bytes, output_regular, record.entry, first, manifest_created), work_dir, output_regular)
    manifest_sha = _sha256(manifest_bytes)
    manifest_reason = None if manifest_unpacked else "manifest"
    new_entries[NAME] = asdict(EntryRecord(
        sha256=manifest_sha,
        size=len(manifest_bytes),
        compress_type=zipfile.ZIP_DEFLATED,
        unpacked=manifest_unpacked,
        reason=manifest_reason,
    ))
    if manifest_reason is not None:
        new_not_unpacked[NAME] = manifest_reason
    new_preserved[NAME] = (manifest_orig_info, manifest_bytes, True)
    register_path(NAME)

    # 5. Keep non-conflicting empty folder entries.
    kept_folders: list[str] = []
    seen_folders: set[str] = set()
    for folder_name in record.folders:
        key = unicodedata.normalize("NFC", folder_name)
        if key in seen_folders or key in taken_nfc:
            continue
        if any(parent in taken_nfc for parent in _parent_dirs(folder_name + "/_")):
            continue
        seen_folders.add(key)
        kept_folders.append(folder_name)

    # 6. Conflict detection (by SHA-256, never mtime).
    conflicted = False
    dest = target
    if output is None and target.is_file() and not overwrite_conflict:
        if archive_digest(target) != record.archive_sha256:
            dest = conflict_path(target, host_label=host_label, now=now)
            conflicted = True

    # 7. Atomic write + read-back verify + replace + local trust registration.
    dest.parent.mkdir(parents=True, exist_ok=True)
    handle = NamedTemporaryFile(dir=dest.parent, prefix=".pdfmd-mdz-", suffix=".part", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            with zipfile.ZipFile(handle, "w") as zf:
                all_names = sorted(set(output_regular) | set(output_symlinks) | {NAME} | {f"{f}/" for f in kept_folders})
                for arc_path in all_names:
                    if arc_path.endswith("/"):
                        finfo = _copy_zip_info(arc_path, None, compress_type=zipfile.ZIP_STORED, regular=True)
                        zf.writestr(finfo, b"")
                    elif arc_path == NAME:
                        minfo = _copy_zip_info(NAME, manifest_orig_info, compress_type=zipfile.ZIP_DEFLATED, regular=True)
                        zf.writestr(minfo, manifest_bytes)
                    elif arc_path in output_symlinks:
                        orig_info, payload = output_symlinks[arc_path]
                        sinfo = _copy_zip_info(arc_path, orig_info, regular=False)
                        zf.writestr(sinfo, payload)
                    else:
                        orig_info, payload = output_regular[arc_path]
                        rinfo = _copy_zip_info(arc_path, orig_info, compress_type=_compression_for(arc_path), regular=True)
                        zf.writestr(rinfo, payload)
        verify_archive(temporary)
        existing = dest if dest.exists() else target
        quarantine_error: OSError | None = None
        if sys.platform == "darwin":
            from pdfmd_base import xattr as xattr_mod

            if conflicted or not dest.exists():
                attrs_to_write = _decode_xattrs(record.xattrs)
            else:
                attrs_to_write = {}
                for attr_name in xattr_mod.list_xattrs(dest):
                    attr_value = xattr_mod.get_xattr(dest, attr_name)
                    if attr_value is not None:
                        attrs_to_write[attr_name] = attr_value
            for attr_name, attr_value in attrs_to_write.items():
                try:
                    xattr_mod.set_xattr(temporary, attr_name, attr_value)
                except OSError as error:
                    if attr_name == "com.apple.quarantine":
                        quarantine_error = error
        _usual_mode(temporary, existing)
        temporary.replace(dest)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise

    new_archive_sha = archive_digest(dest)
    try:
        _register(record, dest, new_archive_sha)
    except OSError:
        pass

    if quarantine_error is not None:
        emit(
            "warning",
            "mdz-save-quarantine",
            f"WARN  {core.display_path(dest)}: could not keep the macOS download mark (com.apple.quarantine): "
            f"{quarantine_error.strerror or quarantine_error}",
            file=sys.stderr,
            source=dest,
        )
    if conflicted:
        emit(
            "warning",
            "mdz-save-conflict",
            f"WARN  {core.display_path(target)}: changed since it was opened; saved to {core.display_path(dest)}",
            file=sys.stderr,
            source=target,
        )
    if symlinks_kept:
        emit(
            "warning",
            "mdz-save-symlinks",
            f"WARN  {core.display_path(dest)}: kept {len(symlinks_kept)} existing symbolic link(s): {', '.join(symlinks_kept)}",
            file=sys.stderr,
            source=dest,
        )

    # 8. Persist updated preserved zip and OpenRecord atomically.
    _write_preserved_zip(pres_path, new_preserved)

    repacked = sorted(name for name, entry in record.entries.items() if entry["compress_type"] not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) and name in new_entries)
    if repacked:
        emit("note", "mdz-save-repacked", f"NOTE  {core.display_path(dest)}: packed again, by a method that every program for .mdz files reads: {', '.join(repacked)}", source=dest)
    updated_entry = _first_in(output_regular, parse(manifest_bytes)) or record.entry

    record.archive_path = str(dest)
    record.archive_sha256 = new_archive_sha
    record.entry, record.entry_named = updated_entry, None
    record.manifest_present = True
    record.manifest_raw_sha256 = manifest_sha
    record.entries = new_entries
    record.not_unpacked = new_not_unpacked
    record.folders = kept_folders
    record.symlinks = list(symlinks_kept)
    record.xattrs = _capture_xattrs(dest)
    _write_record(rec_path, record)

    return SaveResult(
        path=dest,
        archive_sha256=new_archive_sha,
        conflicted=conflicted,
        original_path=original_path,
        kept_unpacked=kept_unpacked,
        added=added,
        modified=modified,
        removed=removed,
        symlinks_kept=symlinks_kept,
        symlinks_removed=symlinks_removed,
        symlinks_repaired=symlinks_repaired,
        manifest_created=manifest_created,
        repacked=repacked,
    )


def _with_title(manifest_bytes: bytes, work_dir: Path, files) -> bytes:
    """A title that pdfmd took from the text goes with the text."""
    found = parse(manifest_bytes).data
    main = found["pdfmd"].get("main") if title_from_text(found) else None
    if not isinstance(main, str) or main not in files or not main.lower().endswith(MARKDOWN):
        return manifest_bytes
    try:
        title = title_of((work_dir / main).read_bytes().decode("utf-8-sig"), main)
    except (OSError, UnicodeDecodeError):
        return manifest_bytes
    if not title or title == found["title"]:
        return manifest_bytes
    return dump({**found, "title": title, "pdfmd": {**found["pdfmd"], "title": title}})


def _register(record: OpenRecord, dest: Path, digest: str) -> None:
    """What this computer remembers of the archive it just wrote. A foreign one may be edited again; its code stays as the person decided."""
    if not record.foreign:
        record_saved(dest)
        return
    record_editing(dest)
    if record.code_trusted:
        written = read(dest, limits(), True)
        items = inspect_code(written, Manifest(), record.entry or "")
        remember_trust(dest, code_digest(items), digest, [item.path for item in items])


def _usual_mode(temporary: Path, old: Path) -> None:
    """A temporary file is its maker's alone; the archive keeps the rights it had, so that others in a shared folder can still open it."""
    try:
        shutil.copymode(old, temporary)
    except OSError:
        pass                                                       # the archive is gone, or a disk without rights


def _repository_outside(record: OpenRecord, work_dir: Path) -> bool:
    """Whether the folder holds a git repository, or a newer state of one, that no save put into the archive (`SKIP_DIRS`)."""
    for folder, _dirs, names in os.walk(work_dir / ".git"):
        for name in names:
            path = Path(folder) / name
            known = record.entries.get(path.relative_to(work_dir).as_posix())
            if known is None or path.is_symlink() or known.get("sha256") != archive_digest(path):
                return True
    return False


def close_editing(record: OpenRecord, *, record_path: Path | None = None, keep_folder: bool = False, first: Path | None = None) -> Path | None:
    """Clean up the working folder (unless ``keep_folder=True``), record file and preserved zip. A git repository does not travel in the archive yet:
    a folder with one stays, with its record, and is the answer. The record goes before the folder, and ``first`` before both: a half-deleted folder
    without them is a leftover, and with them would look like somebody's work with files taken out."""
    work_dir = Path(record.work_dir)
    rec_path = Path(os.path.abspath(record_path)) if record_path is not None else record_path_for(work_dir)
    pres_path = preserved_path_for(work_dir)
    if not keep_folder and _repository_outside(record, work_dir):
        emit("note", "mdz-git-kept", f"NOTE  {core.display_path(Path(record.archive_path))}: its git repository is not in the archive, so the working folder "
             f"stays: {core.display_path(work_dir)}", file=sys.stderr, source=Path(record.archive_path))
        return work_dir
    if first is not None:
        first.unlink(missing_ok=True)
    rec_path.unlink(missing_ok=True)
    if not keep_folder and work_dir.exists():
        shutil.rmtree(work_dir, ignore_errors=True)
    pres_path.unlink(missing_ok=True)
    return None
