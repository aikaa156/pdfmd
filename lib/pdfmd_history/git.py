"""What a document's history needs from git, when it is in a repository (the repository may be a folder or three above
the document): its commits, a file as it was at one, and where it stands now. Every function says "no" quietly --
None or an empty list -- when git is missing, the file is not tracked, or anything else goes wrong.

Git is started only when a repository marker (`.git` or `GIT_DIR`) exists, never in a held `.mdz`, never on macOS
when `/usr/bin/git` is an uninstalled Apple Command Line Tools stub, always with `--no-pager`, `stdin=DEVNULL`,
prompting disabled and a configurable timeout (`history-git-timeout`)."""

from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

# Default of the setting `history-git-timeout` (seconds): 0 disables git in history; negative means no limit.
GIT_TIMEOUT = 20

_NO_PROMPT_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_PAGER": "cat",
    "GIT_ASKPASS": "",
    "SSH_ASKPASS": "",
    "GCM_INTERACTIVE": "never",
}


# A repository's own settings may name a program (a signature checker for `log`, a file monitor). Reading a history starts none of them.
_NO_PROGRAMS = ("-c", "log.showSignature=false", "-c", "core.fsmonitor=false")
_TOOLS_THERE: set[str] = set()


@dataclass(frozen=True)
class Commit:
    full: str
    short: str
    when: float                  # seconds since the epoch
    author: str
    subject: str


def _held(folder: Path) -> bool:
    """A repository that came in somebody else's .mdz, unless they trust it as a whole: its settings name programs that git starts by itself."""
    if not (os.environ.get("PDFMD_MDZ_HELD") or os.environ.get("PDFMD_MDZ_FOREIGN")):
        return False
    from pdfmd_mdz import asks_no_git

    return asks_no_git(folder)


def _has_repository_marker(folder: Path) -> bool:
    """Fast filesystem check: True only when `.git` exists in `folder` or an ancestor, or `GIT_DIR` is set."""
    if os.environ.get("GIT_DIR"):
        return True
    try:
        current = folder.resolve()
    except OSError:
        current = folder
    for candidate in (current, *current.parents):
        try:
            if os.path.lexists(candidate / ".git"):
                return True
        except OSError:
            continue
    return False


def _git_timeout(timeout: int | float | None) -> tuple[bool, float | None]:
    """Return `(allowed, timeout_seconds)` from `timeout` or the `history-git-timeout` setting."""
    value = timeout
    if value is None:
        from pdfmd_base import bound, core

        if bound() is not None:
            raw = core.config_options().get("history-git-timeout")
            parsed = core.option_flag_number(raw)
            value = GIT_TIMEOUT if parsed is None else parsed
        else:
            value = GIT_TIMEOUT
    if value == 0:
        return False, None
    if value < 0 or value == float("inf"):
        return True, None
    return True, float(value)


def _find_git() -> str | None:
    from pdfmd_base import bound, core
    from pdfmd_engines.tools import is_macos_clt_stub, macos_clt_installed, which

    executable = core.which("git") if bound() is not None else which("git")
    if executable is not None and executable not in _TOOLS_THERE and is_macos_clt_stub(executable):
        if not macos_clt_installed():
            return None
        _TOOLS_THERE.add(executable)                 # only the yes is kept: the tools may be installed while a server runs
    return executable


def _call(folder: Path, timeout: int | float | None) -> tuple[list[str], dict, float | None] | None:
    """How git is started for `folder`: the command's beginning, the environment and the seconds one answer may take; None when it is not to be started."""
    if _held(folder) or not _has_repository_marker(folder):
        return None
    allowed, limit = _git_timeout(timeout)
    executable = _find_git() if allowed else None
    if executable is None:
        return None
    return [executable, "--no-pager", *_NO_PROGRAMS, "-C", str(folder)], {**os.environ, **_NO_PROMPT_ENV}, limit


def _git(folder: Path, *arguments: str, timeout: int | float | None = None, text: bool = True) -> subprocess.CompletedProcess | None:
    call = _call(folder, timeout)
    if call is None:
        return None
    command, env, limit = call
    kwargs: dict = {"text": True, "encoding": "utf-8", "errors": "replace"} if text else {}
    try:
        return subprocess.run([*command, *arguments], capture_output=True, stdin=subprocess.DEVNULL, env=env, timeout=limit, **kwargs)
    except (OSError, subprocess.TimeoutExpired):
        return None


def in_repository(folder: Path) -> bool:
    """Whether `folder` sits inside a git work tree (never starts git when no `.git` marker exists or held)."""
    if _held(folder) or not _has_repository_marker(folder):
        return False
    done = _git(folder, "rev-parse", "--is-inside-work-tree")
    if done is not None:
        return done.returncode == 0 and done.stdout.strip() == "true"
    # Git is missing or disabled, so check for a plausible .git marker without spawning a stub.
    try:
        current = folder.resolve()
    except OSError:
        current = folder
    for candidate in (current, *current.parents):
        marker = candidate / ".git"
        try:
            if marker.is_dir() and (marker / "HEAD").is_file():
                return True
            if marker.is_file():
                head = marker.read_bytes()[:64]
                if head.startswith(b"gitdir:"):
                    return True
        except OSError:
            continue
    return False


def tracked_name(path: Path) -> str | None:
    """The path of `path` as git knows it (relative to the repository), or None when it is not in a repository or git
    does not track it."""
    done = _git(path.parent, "ls-files", "-z", "--full-name", "--error-unmatch", "--", path.name)
    if done is None or done.returncode != 0 or not done.stdout:
        return None
    return done.stdout.split("\0", 1)[0]


@dataclass(frozen=True)
class Published:
    top: Path                                # the repository's folder
    files: tuple[str, ...]                   # what git tracks below the folder and does not keep out of its archives, by the names from there
    changed: tuple[str, ...]                 # those that are not as the last commit has them
    untracked: tuple[str, ...]               # files that git neither tracks nor ignores


def published(folder: Path) -> Published | None:
    """What a repository gives to others of ``folder``, as `git archive` and a download from GitHub have it: the tracked files without those marked `export-ignore`.
    None when git is not there to be asked or tracks nothing of it."""
    def names(*arguments: str) -> tuple[str, ...]:
        done = _git(folder, *arguments)
        return tuple(name for name in done.stdout.split("\0") if name) if done is not None and done.returncode == 0 else ()

    top, files = _git(folder, "rev-parse", "--show-toplevel"), names("ls-files", "-z")
    if top is None or top.returncode != 0 or not files:
        return None
    root, real = Path(top.stdout.rstrip("\n")), folder.resolve()
    folders = sorted({parent.as_posix() for name in files for parent in Path(name).parents if parent.name})
    kept_out: set[str] = set()
    settings = [place / ".gitattributes" for place in (real, *(above for above in real.parents if above.is_relative_to(root.resolve())), *(real / name for name in folders))]
    if any(b"export-ignore" in path.read_bytes() for path in settings if path.is_file()):
        asked = [*files, *folders]
        for start in range(0, len(asked), 200):
            said = names("check-attr", "-z", "export-ignore", "--", *asked[start:start + 200])
            kept_out |= {name for name, value in zip(said[::3], said[2::3]) if value == "set"}
    return Published(root, tuple(name for name in files if not kept_out.intersection({name, *(parent.as_posix() for parent in Path(name).parents)})),
                     names("diff", "--no-ext-diff", "--name-only", "--relative", "-z", "HEAD", "--", "."), names("ls-files", "-o", "--exclude-standard", "-z"))


def log(path: Path, limit: int = 0) -> list[Commit]:
    """The commits that changed `path`, newest first (`limit` 0: all)."""
    if tracked_name(path) is None:
        return []
    command = ["log", "--follow", "--format=%H%x1f%h%x1f%ct%x1f%an%x1f%s"]
    if limit:
        command.append(f"-n{limit}")
    done = _git(path.parent, *command, "--", path.name)
    if done is None or done.returncode != 0:
        return []
    commits = []
    for line in done.stdout.splitlines():
        fields = line.split("\x1f")
        if len(fields) == 5:
            try:
                commits.append(Commit(fields[0], fields[1], float(fields[2]), fields[3], fields[4]))
            except ValueError:
                pass
    return commits


def _names(path: Path) -> tuple[dict[str, str], str | None]:
    """The name `path` had at every commit of its history, and its oldest one, in one walk."""
    name = tracked_name(path)
    names: dict[str, str] = {}
    if name is None:
        return names, None
    # The same followed history as the listing: the name changes only after the rename commit itself, where the new one already exists.
    history = _git(path.parent, "log", "--follow", "--format=%H", "--name-status", "-z", "--", path.name)
    if history is not None and history.returncode == 0:
        fields = iter(history.stdout.split("\0"))
        for item in fields:
            if item and all(c in "0123456789abcdef" for c in item):
                names[item] = name
            elif item.startswith("\nR"):
                old = next(fields, "")
                new = next(fields, "")
                if new == name:
                    name = old
            elif item.startswith("\n"):
                next(fields, None)
    return names, name


def _name_at_revision(path: Path, revision: str) -> str | None:
    names, oldest = _names(path)
    return next((name for full, name in names.items() if full.startswith(revision.lower())), oldest)


class Contents:
    """What `path` held at many commits, from one `git cat-file --batch`: a page of the history would start git hundreds of times else. Every answer has
    the time limit of one git call. Used as a context manager; git starts with the first question."""

    def __init__(self) -> None:
        self._process: subprocess.Popen | None = None
        self._path: Path | None = None
        self._names: dict[str, str] | None = None
        self._begun = False
        self._limit: float | None = None

    def __enter__(self) -> "Contents":
        return self

    def __exit__(self, *error) -> None:
        self._end()

    def _end(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        process.kill()
        for pipe in (process.stdin, process.stdout):
            try:
                pipe.close()
            except OSError:
                pass
        process.wait()

    def _begin(self, path: Path) -> None:
        self._begun = True
        call = _call(path.parent, None)
        if call is None:
            return
        command, env, self._limit = call
        try:
            self._process = subprocess.Popen([*command, "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, env=env)
        except OSError:
            self._process = None

    def read(self, path: Path, commit: str, name: str | None = None) -> bytes | None:
        """The bytes of `path` at `commit` (its full hash), or None. `name`: what it is called there, when that is known (a version of `branch.py`)."""
        if path != self._path:
            self._end()
            self._path, self._names, self._begun = path, None, False
        if name is None:
            if self._names is None:
                self._names = _names(path)[0]
            name = self._names.get(commit)
        if name is None or "\n" in name:                     # one question is one line
            return show_bytes(path, commit)
        if not self._begun:
            self._begin(path)
        process = self._process
        if process is None:
            return None
        clock = threading.Timer(self._limit, process.kill) if self._limit is not None else None
        if clock is not None:
            clock.daemon = True
            clock.start()
        try:
            process.stdin.write(f"{commit}:{name}\n".encode("utf-8", "surrogateescape"))
            process.stdin.flush()
            head = process.stdout.readline().rsplit(b" ", 2)
            if len(head) != 3 or head[1] != b"blob" and not head[2].strip().isdigit():
                if head and head[-1].strip() in (b"missing", b"ambiguous"):
                    return None                              # git goes on with the next question
                raise OSError("no answer")
            size = int(head[2])
            data = process.stdout.read(size + 1)
            if len(data) != size + 1:
                raise OSError("cut off")
            return data[:-1] if head[1] == b"blob" else None
        except (OSError, ValueError):
            self._end()                                      # stopped, or out of step: nothing more is asked in this run
            return None
        finally:
            if clock is not None:
                clock.cancel()


def show_bytes(path: Path, revision: str) -> bytes | None:
    """The raw bytes of `path` at `revision`, or None."""
    name = _name_at_revision(path, revision)
    if name is None:
        return None
    done = _git(path.parent, "show", f"{revision}:{name}", text=False)
    return done.stdout if done is not None and done.returncode == 0 else None


def show(path: Path, revision: str) -> str | None:
    """The text of `path` at `revision`."""
    raw = show_bytes(path, revision)
    if raw is None:
        return None
    return raw.decode("utf-8", errors="replace")


def find_commit(path: Path, prefix: str) -> Commit | None:
    """The commit of `path`'s history that `prefix` (4 or more hex digits) names, or None (also when it names several)."""
    found = [commit for commit in log(path) if commit.full.startswith(prefix.lower())]
    return found[0] if len(found) == 1 else None


def state(path: Path) -> tuple[str, bool] | None:
    """(the short hash of HEAD, whether `path` differs from it) for a tracked file, else None."""
    if tracked_name(path) is None:
        return None
    head = _git(path.parent, "rev-parse", "--short", "HEAD")
    if head is None or head.returncode != 0 or not head.stdout.strip():
        return None
    changed = _git(path.parent, "status", "--porcelain", "--", path.name)
    return head.stdout.strip(), bool(changed is not None and changed.stdout.strip())
