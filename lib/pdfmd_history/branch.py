"""The versions that Colophon keeps by itself in the git repository a document lies in: commits of a branch of their own, `pdfmd/history`.

The person's branch, index, files and hooks are not touched. A version is one `git fast-import`, which writes the files as they are (no filter of
the repository runs, no line end changes) and moves this one branch, and only forwards: when another window kept a version meanwhile, git refuses and
the version is made again on top of that one. A commit here is never amended, squashed or deleted by pdfmd.

Everything says "no" quietly (None): no git, no repository, a held `.mdz`, a file git is told to ignore, a branch that somebody has checked out. The caller
then keeps a plain copy in `.backups/`. Uses only `git.py` of this package and `pdfmd_images`, `pdfmd_tex` for the names of pictures."""

from __future__ import annotations

import functools
import hashlib
import os
import re
import subprocess
import sys
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

from . import git

BRANCH = "refs/heads/pdfmd/history"
OTHER = "refs/heads/pdfmd-history"               # where a branch `pdfmd` exists, git allows none below that name
MADE_IN = "Made-In:"                             # the line of a commit's message with `_mark()`
WHO = "pdfmd <pdfmd@localhost>"                  # a commit made by itself does not carry the person's name
PICTURES = frozenset(".png .jpg .jpeg .gif .svg .svgz .webp .avif .bmp .tif .tiff .heic .pdf .eps .ps .emf .wmf".split())
# No hook of the repository runs, and nothing is fetched for a clone that left objects out.
_QUIET = ("-c", "core.hooksPath=/dev/null", "-c", "log.follow=false", "-c", "i18n.commitEncoding=UTF-8", "-c", "i18n.logOutputEncoding=UTF-8")
_ENV = {"GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0"}
_HTML_PICTURE = re.compile(r"""<(?:img|source|image)\b[^>]*?\b(?:src|href)\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
_SHORT = re.compile(r"git~[0-9]+", re.IGNORECASE)          # Windows' short name of `.git`, which git takes nowhere
_EMBED = re.compile(r"!\[\[([^\]|#]+)")
_TYPST = re.compile(r"""\bimage\(\s*"((?:[^"\\]|\\.)*)\"""")
_CLOUDS = re.compile(r"(?:onedrive|dropbox|google ?drive|icloud ?drive|yandex\.?disk|box sync|nextcloud|pcloud|my drive)(?:[^a-z].*)?", re.IGNORECASE)


@dataclass(frozen=True)
class Spot:
    """The repository a document lies in, as its versions need it."""

    folder: Path                     # where git is started
    top: Path                        # the repository's own folder
    ref: str                         # the branch of the versions, whether it is there or not
    tip: str | None                  # its newest commit
    free: bool                       # whether a version may be added: not while the branch is checked out somewhere

    @property
    def branch(self) -> str:
        return self.ref[len("refs/heads/"):]


@dataclass(frozen=True)
class Kept:
    commit: str                      # the newest version of the document, the one just made or the one that holds the same text
    made: bool                       # whether the document's text was new
    begun: bool                      # whether the branch began with it
    too_big: tuple[Path, ...] = ()   # pictures left out for their size
    left: tuple[Path, ...] = ()      # texts that git does not take: ignored, or outside the repository


def _run(folder: Path, *arguments: str, data: bytes | None = None) -> subprocess.CompletedProcess | None:
    call = git._call(folder, None)
    if call is None:
        return None
    command, env, limit = call
    given = {"stdin": subprocess.DEVNULL} if data is None else {"input": data}
    try:
        return subprocess.run([*command, *_QUIET, *arguments], capture_output=True, env={**env, **_ENV}, timeout=limit, **given)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _said(done: subprocess.CompletedProcess | None) -> bytes | None:
    return done.stdout if done is not None and done.returncode == 0 else None


def look(folder: Path) -> Spot | None:
    """Where the versions of a document in `folder` go, or None when it is in no repository that git opens."""
    folder = folder.resolve()
    said = _said(_run(folder, "rev-parse", "--show-toplevel"))
    if said is None or not said.strip():
        return None
    top = Path(os.fsdecode(said.rstrip(b"\r\n")))
    # `refs/heads/pdfmd` as a pattern names that branch and all below it
    found = _said(_run(folder, "for-each-ref", "--format=%(refname)%00%(objectname)%00%(worktreepath)%00%(symref)%00%(committeremail)", BRANCH.rsplit("/", 1)[0], OTHER))
    if found is None:
        return None
    refs = {}
    for line in found.split(b"\n"):
        parts = line.split(b"\0")
        if len(parts) == 5:                      # a branch whose newest commit is somebody else's is theirs: nothing is added to it
            refs[os.fsdecode(parts[0])] = (parts[1].decode("ascii"), not parts[2] and not parts[3] and parts[4] == WHO.split()[1].encode("ascii"))
    # once begun under the other name it stays there, also when the branch `pdfmd` is gone
    ref = OTHER if BRANCH not in refs and (refs.get(OTHER, (None, False))[1] or BRANCH.rsplit("/", 1)[0] in refs) else BRANCH
    tip, free = refs.get(ref, (None, True))
    if tip is None:                              # a branch without a commit is in no list of branches, but somebody may stand on it
        said = _said(_run(folder, "worktree", "list", "--porcelain"))
        free = said is not None and b"branch " + ref.encode("ascii") not in said.splitlines()
    return Spot(folder, top.resolve(), ref, tip, free)


def programs(spot: Spot) -> bool:
    """Whether a configuration names a program that git starts at an event (`hook.NAME.command`, newer than the folder of hooks that is off here)."""
    done = _run(spot.folder, "config", "--name-only", "--get-regexp", r"^hook\.")
    return done is None or done.returncode != 1


def _mark(spot: Spot) -> str:
    """This working folder's own mark: the branch is one for all the worktrees of a repository. It gives no name away."""
    return hashlib.sha256(os.fsencode(str(spot.top))).hexdigest()[:12]


@functools.lru_cache(maxsize=256)
def _names(folder: str, changed: int) -> dict[str, str]:
    """The names in a folder by their form without capitals; `changed` is its time, so that a new name is seen."""
    return {unicodedata.normalize("NFC", name).casefold(): name for name in os.listdir(folder)}


def _as_on_disk(top: Path, inside: Path) -> Path:
    """`inside` as the disk spells it: a Mac opens `KAP/a.md` for `Kap/a.md`, and git holds them for two."""
    at = top
    for part in inside.parts:
        try:
            if not (at / part).exists():
                return inside
            there = _names(str(at), at.stat().st_mtime_ns)
        except OSError:
            return inside
        spelled = there.get(unicodedata.normalize("NFC", part).casefold(), part)
        at /= spelled
    return at.relative_to(top)


def name_in(spot: Spot, path: Path) -> str | None:
    """The name of `path` in the repository, or None when it lies outside it (also through a link) or in git's own folder."""
    try:
        inside = path.resolve().relative_to(spot.top)
        name = (_as_on_disk(spot.top, inside) if sys.platform in ("darwin", "win32") else inside).as_posix()
    except (OSError, ValueError, RuntimeError):
        return None
    if sys.platform == "darwin":
        name = unicodedata.normalize("NFC", name)            # as git itself writes names there
    if name == "." or "\n" in name or any(part.casefold().rstrip(". ") == ".git" or _SHORT.fullmatch(part) for part in name.split("/")):
        return None
    return name


def log(document: Path, limit: int = 0, spot: Spot | None = None, *, here: bool = False) -> list[git.Commit]:
    """The kept versions of `document`, newest first (`limit` 0: all): the commits of the branch that changed it. `here`: only those made
    from this working folder; another worktree of the repository holds another text under the same name."""
    spot = spot or look(document.parent)
    name = name_in(spot, document) if spot is not None and spot.tip else None
    if name is None:
        return []
    count = [f"-n{limit}"] if limit else []
    count += ["--basic-regexp", f"--grep=^{MADE_IN} {_mark(spot)}$"] if here else []
    said = _said(_run(spot.folder, "log", *count, "--format=%H%x1f%h%x1f%ct%x1f%an%x1f%s", spot.tip, "--", f":(top,literal){name}"))
    commits = []
    for line in (said or b"").decode("utf-8", "replace").splitlines():
        fields = line.split("\x1f")
        if len(fields) == 5 and fields[2].lstrip("-").isdigit():
            commits.append(git.Commit(fields[0], fields[1], float(fields[2]), fields[3], fields[4]))
    return commits


def show_bytes(document: Path, commit: str) -> bytes | None:
    """What `document` held in the kept version `commit`."""
    spot = look(document.parent)
    name = name_in(spot, document) if spot is not None else None
    return None if name is None else _said(_run(spot.folder, "cat-file", "blob", f"{commit}:{name}"))


def pictures(document: Path, text: str) -> list[Path]:
    """The picture files that `text` names, as far as they lie where it says: beside the document or on the way it writes."""
    from pdfmd_images.scan import find_references

    names: list[str] = []
    kind = document.suffix.lower()
    if kind in (".tex", ".ltx"):
        from pdfmd_tex.missing_images import image_names

        names += image_names(text)
    elif kind == ".typ":
        names += [re.sub(r"\\(.)", r"\1", found) for found in _TYPST.findall(text)]
    else:
        names += [reference.path for reference in find_references(text) if not reference.remote]
        names += _EMBED.findall(text)
        names += [one or two for one, two in _HTML_PICTURE.findall(text)]
    files: dict[Path, None] = {}
    for name in names:
        name = name.strip()
        if not name or "\0" in name or re.match(r"[A-Za-z][A-Za-z0-9+.-]+:", name):       # an address; a letter and a colon is a drive
            continue
        for spelled in dict.fromkeys((name, unquote(name), unquote(re.split(r"[?#]", name)[0]))):
            path = document.parent / spelled
            tried = [path] if path.suffix else [path.with_name(path.name + end) for end in sorted(PICTURES)] if path.name else []
            there = [file for file in tried if file.suffix.lower() in PICTURES and _is_file(file)]
            files.update(dict.fromkeys(there))
            if there:
                break
    return list(files)


def _is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except (OSError, ValueError):
        return False


def _ignored(spot: Spot, names: list[str]) -> set[str] | None:
    """Those of `names` that git is told to leave alone; a file it already tracks is not one of them."""
    done = _run(spot.folder, "-C", str(spot.top), "check-ignore", "-z", "--stdin", data=b"".join(os.fsencode(name) + b"\0" for name in names))
    if done is None or done.returncode not in (0, 1):
        return None
    return {os.fsdecode(name) for name in done.stdout.split(b"\0") if name}


def _there(spot: Spot, names: list[str]) -> dict[str, str] | None:
    """The object each of `names` is in the newest version."""
    if spot.tip is None:
        return {}
    said = _said(_run(spot.folder, "cat-file", "--batch-check", data=b"".join(os.fsencode(f"{spot.tip}:{name}") + b"\n" for name in names)))
    lines = said.split(b"\n")[:-1] if said is not None else []
    if len(lines) != len(names):
        return None
    return {name: line.split()[0].decode("ascii") for name, line in zip(names, lines) if len(line.split()) == 3 and line.split()[1] == b"blob"}


def _object(data: bytes, like: str | None) -> str:
    """The name git gives to these bytes in a repository with commits like `like` (64 digits: SHA-256)."""
    head = b"blob %d\0" % len(data)
    return (hashlib.sha256 if like is not None and len(like) == 64 else hashlib.sha1)(head + data).hexdigest()


# (file, its time, its size) -> its object, for the pictures: they are read once, not with every version
_SEEN: dict[tuple, str] = {}


def _quoted(name: str) -> bytes:
    raw = os.fsencode(name)
    return b'"' + b"".join(b"\\%03o" % byte if byte < 32 or byte > 126 or byte in b'"\\' else bytes((byte,)) for byte in raw) + b'"'


def _stream(spot: Spot, files: dict[str, bytes], subject: str, when: datetime) -> bytes:
    message = " ".join(subject.split()).encode("utf-8", "replace") + f"\n\n{MADE_IN} {_mark(spot)}\n".encode("ascii")
    stamp = when.astimezone()
    parts = [f"commit {spot.ref}\nmark :1\ncommitter {WHO} {max(0, int(stamp.timestamp()))} {stamp:%z}\n".encode("ascii"),
             b"data %d\n" % len(message), message, b"\n"]
    if spot.tip is not None:
        parts.append(f"from {spot.tip}\n".encode("ascii"))
    for name, data in files.items():
        parts += [b"M 100644 inline ", _quoted(name), b"\ndata %d\n" % len(data), data, b"\n"]
    # `done`, with --done: a stream that was cut off makes no version
    return b"".join([*parts, b"\nget-mark :1\ndone\n"])


def _import(spot: Spot, stream: bytes) -> str | None:
    """Writes one commit; its name, or None. A name's capitals count, also where git was told that this disk does not tell them apart:
    the version would else go into the entry of the old spelling, where nobody looks for it."""
    call = git._call(spot.folder, None)
    if call is None:
        return None
    command, env, limit = call
    try:
        process = subprocess.Popen([*command, *_QUIET, "-c", "core.ignorecase=false", "fast-import", "--quiet", "--done", "--date-format=raw"],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={**env, **_ENV})
    except OSError:
        return None
    try:
        said = process.communicate(stream, timeout=limit)[0]
    except (OSError, subprocess.TimeoutExpired):
        process.kill()
        process.communicate()
        return None
    commit = said.decode("ascii", "replace").strip()
    if process.returncode == 0 and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit):
        return commit
    # git leaves a report of its own failure in the repository, by the number of this very process
    where = _said(_run(spot.folder, "rev-parse", "--git-path", f"fast_import_crash_{process.pid}"))
    if where is not None and where.strip():
        try:
            (spot.folder / os.fsdecode(where.rstrip(b"\r\n"))).unlink()
        except OSError:
            pass
    return None


def keep(document: Path, texts: dict[Path, bytes], extra: list[Path], subject: str, when: datetime, *, largest: float = -1) -> Kept | None:
    """Makes a version of `document` with `texts` (it is one of them: path -> bytes), the settings files in `extra`, and the pictures the texts name.

    `largest`: pictures of more bytes stay out (negative: none does). None: nothing was kept, and a copy has to do it."""
    spot = look(document.parent)
    if spot is None or programs(spot):
        return None
    while spot.free:
        found = _keep(spot, document, texts, extra, subject, when, largest)
        if found is not None:
            return found
        again = look(document.parent)
        if again is None or again.tip == spot.tip:           # nobody was quicker: it does not go
            return None
        spot = again
    return None


def _keep(spot: Spot, document: Path, texts: dict[Path, bytes], extra: list[Path], subject: str, when: datetime, largest: float) -> Kept | None:
    own = name_in(spot, document)
    if own is None:
        return None
    given = {path: name_in(spot, path) for path in texts}
    named: dict[str, Path] = {}
    for path in extra:
        name = name_in(spot, path)
        if name is not None and _is_file(path):
            named.setdefault(name, path)
    seen: dict[str, Path] = {}
    for path, name in given.items():
        for picture in pictures(path, texts[path].decode("utf-8-sig", "replace")) if name is not None else []:
            picture_name = name_in(spot, picture)
            if picture_name is not None:
                seen.setdefault(picture_name, picture)
    names = list(dict.fromkeys([*(name for name in given.values() if name is not None), *named, *seen]))
    ignored = _ignored(spot, names)
    if ignored is None or own in ignored:
        return None
    there = _there(spot, names)
    if there is None:
        return None
    files: dict[str, bytes] = {}
    for path, name in given.items():
        if name is not None and name not in ignored and there.get(name) != _object(texts[path], spot.tip):
            files[name] = texts[path]
    too_big = []
    for name, path in {**seen, **named}.items():
        if name in ignored or name in files or name in given.values():
            continue
        try:
            stat = path.stat()
            if name not in named and 0 <= largest < stat.st_size:
                too_big.append(path)
                continue
            key = (str(path), stat.st_mtime_ns, stat.st_size, len(spot.tip or ""))
            if name in there and _SEEN.get(key) == there[name]:
                continue
            data = path.read_bytes()
        except OSError:
            continue                                          # a picture that cannot be read does not cost the text its version
        _SEEN[key] = _object(data, spot.tip)
        if there.get(name) != _SEEN[key]:
            files[name] = data
    left = tuple(path for path, name in given.items() if name is None or name in ignored)
    commit = None
    if files:
        commit = _import(spot, _stream(spot, files, subject, when))
        if commit is None:
            return None
        held = _there(replace(spot, tip=commit), [own])
        if held is None or held.get(own) != _object(texts[document], commit):        # never say "kept" of a text that is not there
            return None
    if own not in files:
        newest = log(document, 1, spot)
        if not newest:
            return None
        return Kept(newest[0].full, False, False, tuple(too_big), left)
    return Kept(commit, True, spot.tip is None, tuple(too_big), left)


# ---------- a repository for a folder that has none ----------

def in_cloud(folder: Path) -> bool:
    """Whether another program carries `folder` to a cloud: it would carry git's own files too, halfway through a write, and spoil them."""
    folder = folder.resolve()
    homes = [os.environ.get(name) for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")]
    if any(home and (Path(home) == folder or Path(home) in folder.parents) for home in homes):
        return True
    if any(part in ("CloudStorage", "Mobile Documents") or _CLOUDS.fullmatch(part) for part in folder.parts):
        return True
    if sys.platform != "darwin":
        return False
    # Desktop and Documents in iCloud keep their old place; only a mark on the folder tells
    try:
        said = subprocess.run(["/usr/bin/xattr", str(folder), *map(str, folder.parents)], capture_output=True, stdin=subprocess.DEVNULL, timeout=git.GIT_TIMEOUT).stdout
    except (OSError, subprocess.TimeoutExpired):
        return True
    marked = {line.rsplit(b": ", 1)[0] for line in said.splitlines() if line.endswith(b": com.apple.file-provider-domain-id")}
    return any(not any(line.startswith(place + b": com.apple.fileprovider.detached") for line in said.splitlines()) for place in marked)


def why_not_begin(folder: Path) -> str | None:
    """None when a repository can be started in `folder`; else a word for the reason: held, there, no_git, place, cloud."""
    folder = folder.resolve()
    if git._held(folder):
        return "held"
    if git._has_repository_marker(folder):
        return "there"
    if not git._git_timeout(None)[0] or git._find_git() is None:
        return "no_git"
    if os.path.ismount(folder) or folder == Path(folder.anchor) or folder == Path.home().resolve() or folder in Path.home().resolve().parents:
        return "place"
    return "cloud" if in_cloud(folder) else None


def begin(folder: Path) -> bool:
    """`git init` in `folder`, after the person asked for it. No file is added to it and no commit is made on their own branch."""
    if why_not_begin(folder) is not None:
        return False
    allowed, limit = git._git_timeout(None)
    try:
        done = subprocess.run([git._find_git(), "-C", str(folder.resolve()), "init", "--quiet"], capture_output=True, stdin=subprocess.DEVNULL,
                              env={**os.environ, **git._NO_PROMPT_ENV}, timeout=limit)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return allowed and done.returncode == 0 and git.in_repository(folder)
