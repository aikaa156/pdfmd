"""Moved out of pdfmd.py in phase 2 of the split. pdfmd's own helpers, settings and
state are read as `core.X` when the code runs (`core` is pdfmd: lib/pdfmd_base), never imported.

The commands around the editor (the editor itself is the package's `__init__`): `pdfmd --edit` (`edit_command`; a PDF that
carries its source is `edit_pdf_command`, with `editor_command`, `tree_stamp`, `put_outside_blocks`, `source_carried`,
`source_lost` and `deliver_edited_pdf`) and `pdfmd --init-vscode` (`init_vscode_command`, `VSCODE_TASKS`); and three helpers
of the build's stamp and history that sat beside them in pdfmd.py, `gather_stamp_texts`, `stamp_scope_matches` and
`part_digests`, which pdfmd.py and lib/pdfmd_report call through stand-ins. A rebuild or a watch runs pdfmd.py itself,
`core.__file__`."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path, PurePosixPath

from pdfmd_base import core
from pdfmd_log import emit


VSCODE_TASKS = """{
  // Written by `pdfmd --init-vscode`. Run with Terminal > Run Build Task (Cmd/Ctrl+Shift+B).
  "version": "2.0.0",
  "tasks": [
    {
      "label": "pdfmd: build",
      "type": "shell",
      "command": "pdfmd",
      "args": ["${file}"],
      "group": {"kind": "build", "isDefault": true},
      "presentation": {"reveal": "silent", "panel": "shared"},
      "problemMatcher": []
    },
    {
      "label": "pdfmd: build and open",
      "type": "shell",
      "command": "pdfmd",
      "args": ["${file}", "--open"],
      "group": "build",
      "presentation": {"reveal": "silent", "panel": "shared"},
      "problemMatcher": []
    },
    {
      "label": "pdfmd: watch",
      "type": "shell",
      "command": "pdfmd",
      "args": ["-w", "${file}"],
      "isBackground": true,
      "group": "build",
      "problemMatcher": []
    },
    {
      "label": "pdfmd: check",
      "type": "shell",
      "command": "pdfmd",
      "args": ["--check", "${file}"],
      "presentation": {"reveal": "never", "panel": "shared"},
      "problemMatcher": {
        "owner": "pdfmd-check",
        "fileLocation": ["relative", "${workspaceFolder}"],
        "pattern": {"regexp": "^(.+?):(\\\\d+): (error|warning): (.*)$", "file": 1, "line": 2, "severity": 3, "message": 4}
      }
    },
    {
      "label": "pdfmd: extract tables",
      "type": "shell",
      "command": "pdfmd",
      "args": ["--extract-tables", "${file}"],
      "problemMatcher": []
    },
    {
      "label": "pdfmd: fix tables",
      "type": "shell",
      "command": "pdfmd",
      "args": ["--fix-tables", "${file}"],
      "problemMatcher": []
    }
  ]
}
"""


def init_vscode_command(args) -> int:
    """`pdfmd --init-vscode`: a .vscode/tasks.json with pdfmd tasks, in the current folder; never overwrites one."""
    target = Path.cwd() / ".vscode" / "tasks.json"
    if os.path.lexists(target):
        emit("note", "edit-tasks-exist", f"NOTE  {core.display_path(target)} exists; nothing was written. The tasks to add:\n{VSCODE_TASKS}")
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    core.atomic_write_text(target, VSCODE_TASKS)
    print(f"WROTE  {core.display_path(target)}: tasks pdfmd: build, build and open, watch, extract tables, fix tables "
          "(Terminal > Run Build Task). For commands, history and more, install the extension from the repository's vscode/ folder.")
    return 0


def editor_command(args) -> list[str] | None:
    """The external editor of `--editor CMD` (or `options.editor`), as a command; None for the built-in one."""
    value = args.editor if args.editor is not None else core.config_options().get("editor")
    if value is None or not str(value).strip():
        return None
    try:
        return core.split_command(str(value))
    except ValueError as error:
        raise SystemExit(f"--editor {value!r}: {error}")


def tree_stamp(folder: Path, ignore: set[Path]) -> dict[str, float]:
    """The modification times of the files under ``folder`` (what a watch compares), leaving ``ignore`` out."""
    stamp: dict[str, float] = {}
    for item in folder.rglob("*"):
        try:
            # a hidden file or folder (.backups, .cache) is what a build writes beside the source, not an edit
            if item.is_file() and item not in ignore and not any(part.startswith(".") for part in item.relative_to(folder).parts):
                stamp[str(item)] = item.stat().st_mtime_ns
        except (OSError, ValueError):
            pass
    return stamp


_BUILD_AUX_SUFFIXES = (".aux", ".log", ".out", ".toc", ".bbl", ".blg", ".fls", ".fdb_latexmk", ".synctex.gz")


def _is_readonly(path: Path) -> bool:
    """Whether ``path`` (following symlinks) exists and is not writable."""
    target = Path(os.path.realpath(path)) if path.is_symlink() else path
    return target.exists() and (not os.access(target, os.W_OK) or not (target.stat().st_mode & 0o222))


def without_stamps(data: bytes) -> bytes:
    """A document without what a build with `stamp:` writes into it (pdfmd's own lines of BUILD NOTES, the line ends and blank
    lines that go with them): two versions that differ in nothing else are one text to the person who edits it."""
    try:
        text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    except UnicodeDecodeError:
        return data
    text = core.notes_to_entries(text)[0]
    for match in reversed(core.build_notes_blocks(text)):
        body = "".join(line + "\n" for line in match.group("body").split("\n") if line.strip())
        text = text[:match.start("body")] + body + text[match.end("body"):]
    embedded = core.EMBED_BLOCK_RE.search(text)
    cut = embedded.start() if embedded else len(text)                # a new block is put at the end, before embedded files
    return (text[:cut].rstrip("\n") + "\n\n" + text[cut:].rstrip("\n")).encode("utf-8")


def only_stamped(before: bytes, now: bytes) -> bool:
    """Whether a build's stamp is all that tells ``now`` from ``before`` (the built-in editor's question before it saves)."""
    return before == now or without_stamps(before) == without_stamps(now)


def source_snapshot(folder: Path, ignore: set[Path], baseline: set[str] | None = None,
                    documents: set[Path] | None = None) -> dict[str, str]:
    """SHA-256 of every file under ``folder``, hidden ones too, without ``ignore``, backups and, of what is not in
    ``baseline``, the housekeeping of builds and editors; of ``documents``, without a build's own stamp."""
    found: dict[str, str] = {}
    if not folder.is_dir():
        return found
    for item in sorted(folder.rglob("*")):
        try:
            if not item.is_file() or item in ignore:
                continue
            rel = item.relative_to(folder)
            parts = rel.parts
            if any(part == ".backups" or part.startswith(".pdfmd-") for part in parts):
                continue
            key = rel.as_posix()
            if baseline is not None and key not in baseline:       # new: what a build or an editor leaves is no edit
                hidden = next((part for part in parts if part.startswith(".")), ".pdfmd")
                if hidden != ".pdfmd" or item.name.startswith(".") or item.name.lower().endswith(_BUILD_AUX_SUFFIXES):
                    continue
            data = item.read_bytes()
            found[key] = hashlib.sha256(without_stamps(data) if documents and item in documents else data).hexdigest()
        except (OSError, ValueError):
            pass
    return found


def _keep_edited_source(folder: Path, pdf: Path, exclude: set[Path]) -> Path | None:
    """Copy edited source beside ``pdf`` as ``NAME.edited/`` (or ``NAME.edited-2/`` ...), never overwriting.
    Returns the kept folder, or None when the folder beside ``pdf`` cannot be written."""
    parent = pdf.parent
    stem = pdf.stem
    exclude_resolved = {item.resolve() for item in exclude}

    def skip(directory: str, names: list[str]) -> list[str]:
        base = Path(directory)
        return [name for name in names if (base / name).resolve() in exclude_resolved or name == ".backups"]

    for index in range(1, 10000):
        candidate = parent / (f"{stem}.edited" if index == 1 else f"{stem}.edited-{index}")
        if os.path.lexists(candidate):
            continue
        try:
            candidate.mkdir(exist_ok=False)
        except FileExistsError:
            continue
        except OSError:
            return None
        try:
            shutil.copytree(folder, candidate, dirs_exist_ok=True, symlinks=True, ignore=skip)
            return candidate
        except OSError:
            shutil.rmtree(candidate, ignore_errors=True)
            return None
    return None


def deliver_edited_pdf(built: Path, pdf: Path) -> Path:
    """Put the rebuilt PDF in place of ``pdf``, keeping the old one in `.backups/` beside it; both the backup and the
    replacement are written atomically, so a failure leaves the old PDF as it was. The backup has the old one's Skim notes.
    Returns the backup."""
    from pdfmd_base.xattr import set_xattr

    keep = core.load_package("pdfmd_output.keep")
    if _is_readonly(pdf):
        raise PermissionError(errno.EACCES, "File is read-only", str(pdf))
    folder = pdf.parent / ".backups"
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = folder / f"{pdf.stem}.{stamp}{pdf.suffix}"
    counter = 1
    while os.path.lexists(backup):
        backup = folder / f"{pdf.stem}.{stamp}-{counter}{pdf.suffix}"
        counter += 1
    core.atomic_write_bytes(backup, pdf.read_bytes())
    try:
        for name, value in keep.skim_attributes(pdf).items():
            set_xattr(backup, name, value)
    except BaseException:                                            # without the notes it is no copy of the old PDF
        backup.unlink(missing_ok=True)
        raise
    try:
        keep.copy_times_and_mode(pdf, backup)
    except OSError:
        pass
    core.atomic_write_bytes(pdf, built.read_bytes())
    return backup


def edit_pdf_command(args, pdf: Path, passed: list[str]) -> int:
    """`pdfmd --edit FILE.pdf` (v3.28.23): a PDF that carries its source, edited and rebuilt in place. The source is
    restored into a temporary folder; the built-in editor (Ctrl-B builds there) or the `--editor CMD` you name (the
    folder is watched, and rebuilt on every save) works on it; when you leave, the PDF is replaced by the rebuilt one
    (the old one goes to `.backups/`), carrying the source again. The options of the original build are the ones the
    document and its metadata files record; the command-line ones are the ones you give now. A document is edited as the one
    file its source is (v3.28.40: the metadata, preamble, text files, bibliography and style inside it); a -r book as its chapters."""
    if core.pypdf is None:
        emit("error", "edit-pypdf", "ERROR  --edit on a PDF needs pypdf (pip install pypdf).", file=sys.stderr)
        return 1
    pdf = pdf.resolve()
    try:
        attachments = core.read_pdf_attachments(pdf)
    except Exception as error:  # noqa: BLE001 -- third-party pypdf raises arbitrary errors (PyPdfError, KeyError, AttributeError, TypeError, NotImplementedError, ValueError, zlib.error, OSError...) on damaged or encrypted PDFs
        emit("error", "edit-pdf-read", f"ERROR  {core.display_path(pdf)}: not readable as a PDF ({error})", file=sys.stderr)
        return 1
    if core.ATTACH_MANIFEST not in attachments:
        emit("error", "edit-source-missing", f"ERROR  {core.display_path(pdf)} carries no pdfmd source, so there is nothing to edit "
              "(pdfmd --check-source says which PDFs do; build with --attach-source)", file=sys.stderr)
        return 1
    if _is_readonly(pdf):
        emit("error", "edit-pdf-readonly",
             f"ERROR  {core.display_path(pdf)} is read-only; make it writable (or restore it with `pdfmd --restore {pdf.name}`) before editing.",
             file=sys.stderr)
        return 1
    external = editor_command(args)
    if external is None:
        try:
            import pdfmd_edit
        except ImportError:
            emit("error", "edit-pdf-package", "ERROR  --edit needs the pdfmd_edit package (a full install of pdfmd-cli).", file=sys.stderr)
            return 1
        if not pdfmd_edit.available():
            emit("error", "edit-editor-missing", "ERROR  --edit needs prompt_toolkit (pdfmd --install tui), or name an editor: --editor \"code --wait\"",
                  file=sys.stderr)
            return 1
    work = Path(tempfile.mkdtemp(prefix="pdfmd-edit-"))
    folder = work / "source"
    restored = False
    delivered = False
    original_snapshot: dict[str, str] = {}
    baseline_paths: set[str] = set()
    made: Path | None = None
    document: Path | None = None
    chapters: list[Path] = []
    outside: dict[Path, bytes] = {}          # what the blocks of files above the document's folder were last written as
    late = lambda: False                     # noqa: E731 -- whether a text was saved after the last build had read it
    left: list[str] = []                     # such files that were edited themselves and whose block could not follow
    try:
        manifest = core.deferred("pdfmd_restore", "read_source_manifest")(pdf, attachments)
        if manifest is None:
            return 1
        single = manifest.get("mode") != "report"
        # one document: the source as the ONE file it is (metadata, preamble, text files, bibliography and style inside it);
        # a report is its chapters, edited as files (v3.28.40)
        if core.restore_from_pdf(pdf, folder, single=single) != 0:
            return 1
        if single:
            source_key = manifest.get("source")
            raw_source = attachments.get(source_key if isinstance(source_key, str) else core.ATTACH_SOURCE, b"")
            source_text = raw_source.decode("utf-8", errors="replace") if isinstance(raw_source, bytes) else ""
            unknown = [block["name"] for block in core.parse_embedded_blocks(source_text)
                       if block["type"] == "lua-filter" and block["sha256"] not in core.trusted_hashes()]
            if unknown and "--trust-embedded" not in passed:
                emit("note", "edit-filter", f"NOTE  the source embeds the Lua filter {', '.join(unknown)}, which this machine's pdfmd has not "
                      "written: a build skips it unless you add --trust-embedded (read it first)")
        with core.restore_chain(manifest):
            main_where = core.restore_target_name(str(manifest.get("name") or ""))
            chapter_where = [core.restore_target_name(str(chunk.get("path") or "")) for chunk in manifest.get("chunks") or []]
        if manifest.get("mode") == "report":
            # a -r report is its chapters, in the order it was built: edit and rebuild them all as a report
            # (v3.28.31; before, the first chunk was built alone and replaced the whole book)
            for where in chapter_where:
                if where is not None and (folder / where).is_file():
                    chapters.append(folder / where)
            if not chapters:
                emit("error", "edit-chapters", "ERROR  the restored folder has none of the report's chapters.", file=sys.stderr)
                return 1
            document = chapters[0]
            made = work / pdf.name
        else:
            document = folder / (main_where or PurePosixPath(""))
            if not document.is_file():
                found = sorted(folder.rglob("*.md"))
                if not found:
                    emit("error", "edit-empty-folder", "ERROR  the restored folder has no Markdown file to edit.", file=sys.stderr)
                    return 1
                document = found[0]
            made = document.with_suffix(".pdf")
        edited = chapters or [document]
        state = {"built": None, "ok": False, "texts": {}}
        if single:
            put_outside_blocks(document, folder, manifest, outside, left)     # part of what is opened, not an edit
        original_snapshot = source_snapshot(folder, {made}, documents=set(edited))
        baseline_paths = set(original_snapshot)
        restored = True

        def digest() -> str:
            snap = source_snapshot(folder, {made}, baseline_paths, set(edited))
            return hashlib.sha256(json.dumps(sorted(snap.items())).encode("utf-8")).hexdigest()

        def texts() -> dict[Path, bytes]:
            found = {}
            for item in edited:
                try:
                    found[item] = without_stamps(item.read_bytes())
                except OSError:                                      # gone for the moment in which an editor replaces it
                    pass
            return found

        original = digest()
        late = lambda: bool(state["texts"]) and texts() != state["texts"]  # noqa: E731

        def build(path: Path):
            state["built"], state["ok"] = None, False                # a build that is interrupted has built nothing
            if single:
                put_outside_blocks(document, folder, manifest, outside, left)
            # what is built is what was there BEFORE the build: a save made while it runs is not in the PDF
            before, state["texts"] = digest(), texts()
            command = ([sys.executable, str(Path(core.__file__).resolve()), *passed, "-r", *map(str, chapters),
                        "--attach-source", "--rewrite", "-o", str(made)] if chapters else
                       [sys.executable, str(Path(core.__file__).resolve()), *passed, "--attach-source", "--rewrite", str(path)])
            done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  cwd=path.parent)
            state["built"], state["ok"] = before, done.returncode == 0 and made.exists()
            return state["ok"], (done.stdout + done.stderr).strip(), made if state["ok"] else None

        if external is None:
            import pdfmd_edit
            if len(chapters) > 1:
                emit("note", "edit-report", f"NOTE  a report of {len(chapters)} chapters: the built-in editor opens the first, "
                      f"{chapters[0].name}; --editor CMD opens them all ({', '.join(item.name for item in chapters[1:])})")
            pdfmd_edit.run(document, build=build, opener=core.open_file, own_change=only_stamped)
        else:
            print(f"EDIT      {shlex.join(external)} {' '.join(item.name for item in edited)}   (the folder is watched: "
                  "every save rebuilds; Ctrl+C, or quitting the editor, finishes)")
            process = subprocess.Popen([*external, *map(str, edited)])
            started = time.monotonic()
            seen, again = tree_stamp(folder, {made}), False
            try:
                while True:
                    time.sleep(core.WATCH_INTERVAL)
                    if process.poll() is not None and time.monotonic() - started > 3:
                        break                                    # the editor ended (one that hands over at once keeps us here)
                    if tree_stamp(folder, {made}) != seen:
                        ok, said, _ = build(document)
                        after = tree_stamp(folder, {made})
                        # what the build itself wrote is not a new edit; a text saved while it ran is, once (never a loop:
                        # whatever is still not built when the editor ends is built then)
                        again = not again and texts() != state["texts"]
                        if not again:
                            seen = after
                        print(f"{'BUILT' if ok else 'FAILED':<9} {made.name}" + ("" if ok else "\n" + said[-600:]))
            except KeyboardInterrupt:
                print()
        if digest() == original:
            print("No change: the PDF is as it was.")
            return 0
        if state["built"] != digest():
            ok, said, _ = build(document)                         # edited after the last build
            if ok and texts() != state["texts"]:                  # and again while this one ran (an editor that is still open)
                ok, said, _ = build(document)
            if not ok:
                emit("error", "edit-rebuild", f"ERROR  the last version does not build; {core.display_path(pdf)} is as it was.\n{said[-800:]}",
                      file=sys.stderr)
                return 1
        elif not state["ok"]:
            emit("error", "edit-build", f"ERROR  the last build failed; {core.display_path(pdf)} is as it was.", file=sys.stderr)
            return 1
        lost = source_lost(attachments, made)
        if lost is not None and not lost.startswith("lost:"):
            emit("error", "edit-source-loss", f"ERROR  {lost}; {core.display_path(pdf)} is as it was.", file=sys.stderr)
            return 1
        if lost:
            emit("warning", "edit-attachment-loss", f"WARN  the rebuilt PDF no longer carries {lost[5:].strip()} (nothing in the text points at "
                  f"{'it' if ',' not in lost else 'them'} now?)", file=sys.stderr)
        if sys.stdin.isatty() and sys.stdout.isatty() and not os.environ.get("PDFMD_NO_PROMPT"):
            try:
                answer = input(f"Replace {pdf.name} with the rebuilt one (the old one goes to .backups/)? [Y/n] ").strip().lower()
            except (EOFError, KeyboardInterrupt):
                answer = "n"
            if answer in ("n", "no"):
                kept, index = pdf.with_name(f"{pdf.stem}.edited{pdf.suffix}"), 1
                while os.path.lexists(kept):                         # the one an earlier "n" left stays
                    index += 1
                    kept = pdf.with_name(f"{pdf.stem}.edited-{index}{pdf.suffix}")
                try:
                    core.atomic_write_bytes(kept, made.read_bytes())
                except OSError as error:
                    emit("error", "edit-deliver-failed",
                         f"ERROR  could not write {core.display_path(kept)} ({error}); {core.display_path(pdf)} is as it was.",
                         file=sys.stderr)
                    return 1
                delivered = True
                print(f"SAVED     {kept.name}  ({pdf.name} was not changed)")
                return 0
        try:
            backup = deliver_edited_pdf(made, pdf)
        except OSError as error:
            emit("error", "edit-deliver-failed",
                 f"ERROR  could not replace {core.display_path(pdf)} ({error}); {core.display_path(pdf)} is as it was.",
                 file=sys.stderr)
            return 1
        delivered = True
        print(f"REPLACED  {pdf.name}  (rebuilt with its source; the old one: {core.display_path(backup)})")
        return 0
    finally:
        ignore = {made} if made is not None else set()
        if left:
            emit("warning", "edit-sibling-kept", f"WARN  {', '.join(dict.fromkeys(left))}: you changed the file, and pdfmd could not put that into "
                 "its block in the document; the edited source is kept.", file=sys.stderr)
        if restored and (left or delivered and late() or not delivered and source_snapshot(folder, ignore, baseline_paths, set(chapters or [document])) != original_snapshot):
            kept_dir = _keep_edited_source(folder, pdf, ignore)
            rel_doc = document.relative_to(folder) if document is not None and document.is_relative_to(folder) else None
            if kept_dir is not None:
                hint = (f"pdfmd -r {core.display_path(kept_dir)}" if chapters
                        else f"pdfmd {core.display_path(kept_dir / rel_doc)}" if rel_doc is not None
                        else f"pdfmd {core.display_path(kept_dir)}")
                emit("note", "edit-kept",
                     f"KEPT      edited source in {core.display_path(kept_dir)} (continue editing there and rebuild with `{hint}`)",
                     file=sys.stderr)
                shutil.rmtree(work, ignore_errors=True)
            else:
                hint = (f"pdfmd -r {core.display_path(folder)}" if chapters
                        else f"pdfmd {core.display_path(document)}" if document is not None
                        else f"pdfmd {core.display_path(folder)}")
                emit("note", "edit-kept",
                     f"KEPT      edited source in {core.display_path(folder)} "
                     f"(could not move beside {core.display_path(pdf)}; copy it out or rebuild with `{hint}`)",
                     file=sys.stderr)
        else:
            shutil.rmtree(work, ignore_errors=True)


def update_file_block(document: Path, path: str, data: bytes) -> bool:
    """Give the `type: file` block of ``path`` in ``document`` the content ``data``; False when that one block is not there to change."""
    try:
        text = document.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    found = [match for match in core.EMBED_BLOCK_RE.finditer(text)
             if any(block["type"] == "file" and block["path"] == path and not block["also"] for block in core.parse_embedded_blocks(match.group()))]
    if len(found) != 1:
        return False
    new = core.render_embedded_file(PurePosixPath(path).name, path, data).strip("\n")
    written = [block for block in core.parse_embedded_blocks(new) if block["path"] == path and block["bytes"] == data]
    if len(written) != 1:
        return False                                                 # a text that a block cannot hold as it is
    core.atomic_write_bytes(document, (text[:found[0].start()] + new + text[found[0].end():]).encode("utf-8"))
    return True


def put_outside_blocks(document: Path, folder: Path, manifest: dict, known: dict[Path, bytes] | None = None,
                       left: list[str] | None = None) -> list[str]:
    """For --edit of a single file: write the text files the source holds for folders above the document's
    (`../schemes/x.tex`) where the document reads them, in the edit's own folder, from what the file says now. A build reads
    them from there (a TeX search does not look above the working folder), so an edit of the block is the edit of the file.
    ``known`` remembers what was written: a file that says something else since was edited itself, and then the block follows
    it, or, when it cannot (the block was edited too), both stay as they are and the file's name goes into ``left``."""
    try:
        text = document.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    written: list[str] = []
    with core.restore_chain(manifest):
        for block in core.parse_embedded_blocks(core.strip_location_markers(text)):
            if block["type"] != "file":
                continue
            data = block["bytes"] if block.get("bytes") is not None else block["source"].encode("utf-8")
            for place in [block["path"] or block["name"], *block.get("also", [])]:
                where = core.restore_target_name(place) if core.outside_folder(place) else None
                if where is None:
                    continue
                try:
                    target = core.deferred("pdfmd_assemble.paths", "confined_destination")(folder, str(where))
                except (OSError, RuntimeError, ValueError):
                    continue
                now = target.read_bytes() if target.is_file() else None
                last = known.get(target) if known is not None else None
                if now is not None and last is not None and now not in (last, data):
                    if data == last and update_file_block(document, place, now):
                        known[target] = now
                    elif left is not None:
                        left.append(place)
                    continue
                if known is not None:
                    known[target] = data
                if now != data:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    core.atomic_write_bytes(target, data)
                    written.append(place)
    return written


def _manifest_dict(attachments: dict[str, bytes]) -> dict | None:
    """Decode the manifest attachment as a JSON object, or None when damaged or wrong-typed."""
    raw = attachments.get(core.ATTACH_MANIFEST)
    if not isinstance(raw, bytes):
        return None
    try:
        loaded = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    return loaded if isinstance(loaded, dict) else None


def source_carried(attachments: dict[str, bytes]) -> set[str]:
    """What a PDF's attached source carries, by name: its files (attachments and the text files held as blocks of its text)
    and the embedded data blocks (bibliography, style, filters, history)."""
    manifest = _manifest_dict(attachments) or {}
    names = {name[len(core.EXTRA_PREFIX):] for name in attachments
             if isinstance(name, str) and name.startswith(core.EXTRA_PREFIX)}
    extras = manifest.get("extras")
    if isinstance(extras, list):
        names |= {item["path"] for item in extras
                  if isinstance(item, dict) and item.get("inline") and isinstance(item.get("path"), str)}
    source_key = manifest.get("source")
    raw = attachments.get(source_key if isinstance(source_key, str) else core.ATTACH_SOURCE, b"")
    text = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else ""
    names |= {block["path"] or block["name"] for block in core.parse_embedded_blocks(text)
              if block["type"] != "file" and isinstance(block["path"] or block["name"], str)}
    return {name.replace("__up__", "..") for name in names}


def source_lost(before: dict[str, bytes], rebuilt: Path) -> str | None:
    """None when the rebuilt PDF carries its source and everything the old one carried; "lost: a, b" for what it no
    longer carries; else the reason it carries no source."""
    try:
        after = core.read_pdf_attachments(rebuilt)
    except Exception as error:  # noqa: BLE001 -- third-party pypdf raises arbitrary errors (PyPdfError, KeyError, AttributeError, TypeError, NotImplementedError, ValueError, zlib.error, OSError...) on damaged or encrypted PDFs
        return f"the rebuilt PDF cannot be read ({error})"
    if core.ATTACH_MANIFEST not in after or core.ATTACH_SOURCE not in after:
        return "the rebuilt PDF does not carry its source"
    if _manifest_dict(after) is None:
        return "the rebuilt PDF has an unreadable source manifest"
    lost = sorted(source_carried(before) - source_carried(after))
    return f"lost: {', '.join(lost[:6])}{' and %d more' % (len(lost) - 6) if len(lost) > 6 else ''}" if lost else None


def edit_command(args) -> int:
    """`pdfmd --edit [FILE]`: the small full-screen editor (pdfmd_edit), building with the options given beside it.
    With a PDF that carries its source, or with `--editor CMD`, see edit_pdf_command / the watch below."""
    given = {str(item) for item in args.path or []}
    passed = [item for item in sys.argv[1:] if item != "--edit" and item not in given]
    if args.editor is not None:
        passed = [item for index, item in enumerate(passed) if item != "--editor" and item != args.editor
                  and not item.startswith("--editor=")]
    if len(args.path or []) == 1 and args.path[0].suffix.lower() == ".pdf":
        return edit_pdf_command(args, args.path[0], passed)
    external = editor_command(args)
    try:
        import pdfmd_edit
    except ImportError:
        emit("error", "edit-package", "ERROR  --edit needs the pdfmd_edit package (a full install of pdfmd-cli).", file=sys.stderr)
        return 1
    if external is None and not pdfmd_edit.available():
        emit("error", "edit-tui", "ERROR  --edit needs prompt_toolkit: run `pdfmd --install tui`.", file=sys.stderr)
        return 1
    if len(args.path or []) > 1:
        emit("error", "edit-file-count", "ERROR  --edit opens one file.", file=sys.stderr)
        return 1
    target = (args.path or [Path.cwd()])[0]
    try:
        document = core.find_markdown(target)
    except FileNotFoundError as error:
        if target.suffix.lower() in (".md", ".markdown") and not target.is_dir():
            document = target.resolve()                 # a new file, made when it is first saved
        else:
            emit("error", "edit-target", f"ERROR  {error}", file=sys.stderr)
            return 1

    def build(path: Path):
        done = subprocess.run([sys.executable, str(Path(core.__file__).resolve()), *passed, "--rewrite", str(path)],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=path.parent)
        made = path.with_suffix(".pdf")
        return done.returncode == 0, (done.stdout + done.stderr).strip(), made if done.returncode == 0 and made.exists() else None

    if external is not None:
        # an editor of your own on a Markdown file: pdfmd -w beside it (rebuild on every save) until it is closed
        process = subprocess.Popen([*external, str(document)])
        watcher = subprocess.Popen([sys.executable, str(Path(core.__file__).resolve()), *passed, "--watch", str(document)],
                                   cwd=document.parent)
        try:
            while True:
                time.sleep(core.WATCH_INTERVAL)
                if process.poll() is not None and watcher.poll() is None:
                    time.sleep(3)
                    if process.poll() is not None:
                        break
                if watcher.poll() is not None:
                    break
        except KeyboardInterrupt:
            pass
        finally:
            watcher.terminate()
        return 0
    return pdfmd_edit.run(document, build=build, opener=core.open_file, own_change=only_stamped)


def gather_stamp_texts(md_path: Path, preamble_files: list[Path]) -> list[str]:
    """Raw LaTeX text stamp_summary checks for \\usepackage{...}: a
    document's discovered preambles plus its own header-includes block.
    """
    texts = [preamble.read_text(encoding="utf-8-sig") for preamble in preamble_files]
    texts.append(core.document_header_includes(md_path.read_text(encoding="utf-8-sig")) or "")
    return texts


def stamp_scope_matches(options: dict, report_output: Path | None) -> bool:
    """Whether options['scope'] allows stamping in this context -- shared by
    the pre-compile PDF-metadata path and the post-compile .md-stamp path,
    so both always agree on when to fire (see DEFAULT_STAMP_OPTIONS).
    """
    wanted_scope = "report" if report_output is not None else "standalone"
    return options["scope"] in ("always", wanted_scope)


def part_digests(parts: list[Path], root: Path | None) -> list[tuple[str, str]]:
    """(name, digest) of each part of a document in parts: its path under the parts folder without `.md`, spaces as `_`
    (a .hst word has none), and the first 8 characters of the hash of its text -- what the history compares."""
    found: list[tuple[str, str]] = []
    for part in parts:
        try:
            label = str(part.relative_to(root)) if root else part.name
        except ValueError:
            label = part.name
        try:
            digest = core.sha256_text(core.normalized_source(part.read_text(encoding="utf-8-sig")))[:8]
        except (OSError, UnicodeDecodeError):
            digest = ""
        found.append((re.sub(r"\s+", "_", label.removesuffix(".md")), digest))
    return found
