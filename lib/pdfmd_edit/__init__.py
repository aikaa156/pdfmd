"""`pdfmd --edit FILE`: a small full-screen editor, alpha (v3.25.15).

A nano-like editor for the Markdown file, with the build one key away: Ctrl-B saves and builds, and the last lines of
what pdfmd said stay at the bottom. It is rough on purpose: the point is a base to grow (shortcuts for pdfmd's own
features, a live preview, one place for options) into the interface of a later release. It needs prompt_toolkit
(`pdfmd --install tui`); without it `pdfmd --edit` says so and exits.

Keys (F1 shows them): Ctrl-S save, Ctrl-B build, Ctrl-P open the result, Ctrl-W find, F3 find next, Ctrl-G go to line,
Ctrl-K cut line, Ctrl-U paste, Ctrl-Z undo, Ctrl-Y redo, Ctrl-X exit.
"""

from __future__ import annotations

import difflib
import errno
import hashlib
import os
import re
import threading
from pathlib import Path
from typing import Callable
from pdfmd_base import atomic_write_bytes
from pdfmd_log import emit

HELP = """\
  Ctrl-S  save                    Ctrl-W  find        F3      find next
  Ctrl-B  save and build          Ctrl-G  go to line
  Ctrl-P  open the built file     Ctrl-K  cut line    Ctrl-U  paste
  Ctrl-X  exit                    Ctrl-Z  undo        Ctrl-Y  redo
  F1      this help               Esc     leave a prompt or this help
"""

BuildResult = tuple[bool, str, "Path | None"]


def available() -> bool:
    try:
        import prompt_toolkit  # noqa: F401
    except ImportError:
        return False
    return True


def split_line_ends(text: str) -> tuple[list[str], list[str], str, bool]:
    """Split ``text`` into (lines without endings, per-line endings, majority ending, mixed).

    Untouched lines can later keep their original endings while edited or inserted lines use
    the more frequent kind (``\\r\\n`` only when CRLF strictly outnumbers LF).
    """
    lines: list[str] = []
    eols: list[str] = []
    crlf = lf = 0
    *ended, last = text.split("\n")          # not splitlines(): a form feed or a lone CR is inside a line, as in the editor
    for line in ended:
        if line.endswith("\r"):
            lines.append(line[:-1])
            eols.append("\r\n")
            crlf += 1
        else:
            lines.append(line)
            eols.append("\n")
            lf += 1
    if last:
        lines.append(last)
        eols.append("")
    default_eol = "\r\n" if crlf > lf else "\n"
    return lines, eols, default_eol, bool(crlf and lf)


def join_line_ends(text: str, orig_lines: list[str], orig_eols: list[str], default_eol: str) -> str:
    """Reapply per-line endings from ``orig_lines``/``orig_eols`` to untouched lines in ``text``."""
    if not text:
        return ""
    if len({end for end in orig_eols if end}) < 2:           # one kind only: nothing to compare
        return text.replace("\r\n", "\n").replace("\n", default_eol)
    trailing = text.endswith("\n")
    new_lines = text.replace("\r\n", "\n").split("\n")
    if trailing:
        new_lines.pop()
    # Only what lies between the first and the last change is compared, and with difflib's shortcut for lines that are
    # everywhere (blank ones): without it a document of 20,000 lines took half a minute at every save.
    shorter, head = min(len(orig_lines), len(new_lines)), 0
    while head < shorter and orig_lines[head] == new_lines[head]:
        head += 1
    tail = 0
    while tail < shorter - head and orig_lines[-1 - tail] == new_lines[-1 - tail]:
        tail += 1
    old_end, new_end = len(orig_lines) - tail, len(new_lines) - tail
    matcher = difflib.SequenceMatcher(None, orig_lines[head:old_end], new_lines[head:new_end])
    changes = [("equal", 0, head, 0, head),
               *((tag, i1 + head, i2 + head, j1 + head, j2 + head) for tag, i1, i2, j1, j2 in matcher.get_opcodes()),
               ("equal", old_end, len(orig_lines), new_end, len(new_lines))]
    out: list[str] = []
    last_index = len(new_lines) - 1
    for tag, i1, i2, j1, j2 in changes:
        if tag == "equal":
            for offset in range(j2 - j1):
                line = new_lines[j1 + offset]
                eol = orig_eols[i1 + offset]
                if j1 + offset == last_index:
                    out.append(line + ((eol or default_eol) if trailing else ""))
                else:
                    out.append(line + (eol or default_eol))
        elif tag in ("replace", "insert"):
            for idx in range(j1, j2):
                line = new_lines[idx]
                out.append(line + ("" if idx == last_index and not trailing else default_eol))
    return "".join(out)


def _check_writable(path: Path) -> Path:
    """Resolve symlinks and refuse to replace an existing read-only file."""
    target = Path(os.path.realpath(path)) if path.is_symlink() else path
    if target.exists() and (not os.access(target, os.W_OK) or not (target.stat().st_mode & 0o222)):
        raise PermissionError(errno.EACCES, "File is read-only", str(path))
    return target


def save_text(path: Path, text: str, *, newline: str | None = "\n", bom: bool = False) -> None:
    """Write `text` to `path` atomically (preserving symlinks, mode, line endings and BOM)."""
    target = _check_writable(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if newline is None:
        body = text
    elif newline != "\n":
        body = text.replace("\r\n", "\n").replace("\n", newline)
    else:
        body = text
    data = (b"\xef\xbb\xbf" if bom else b"") + body.encode("utf-8")
    atomic_write_bytes(path, data)


def find_from(text: str, needle: str, start: int) -> int | None:
    """The position of the next `needle` at or after `start`, wrapping round; None when there is none (case is
    ignored unless the needle has a capital)."""
    if not needle:
        return None
    flags = 0 if needle != needle.lower() else re.IGNORECASE
    pattern = re.compile(re.escape(needle), flags)
    found = pattern.search(text, start) or pattern.search(text, 0)
    return found.start() if found else None


def run(path: Path, build: Callable[[Path], BuildResult] | None = None,
        opener: Callable[[Path], None] | None = None, input=None, output=None,
        own_change: Callable[[bytes, bytes], bool] | None = None) -> int:
    """Edit `path` (a new file when it does not exist yet). `build(path)` returns (ok, what pdfmd said, the file it
    made); `opener(file)` opens a file; `own_change(before, now)` says whether the file on disk differs only by what a build
    writes into it (its stamp). `input`/`output` let a test drive it. Returns an exit status."""
    from prompt_toolkit.application import Application
    from prompt_toolkit.filters import Condition
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import ConditionalContainer, Dimension, HSplit, Layout, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.styles import Style
    from prompt_toolkit.widgets import TextArea

    try:
        raw = path.read_bytes() if path.exists() else None
        if raw is None:
            original, has_bom, orig_lines, orig_eols, default_eol, mixed, disk_hash = "", False, [], [], "\n", False, None
        else:
            has_bom = raw.startswith(b"\xef\xbb\xbf")
            decoded = (raw[3:] if has_bom else raw).decode("utf-8")
            orig_lines, orig_eols, default_eol, mixed = split_line_ends(decoded)
            original = decoded.replace("\r\n", "\n")
            disk_hash = hashlib.sha256(raw).hexdigest()
    except (OSError, UnicodeDecodeError) as error:
        emit("error", "edit-read", f"ERROR  cannot read {path}: {error}")
        return 1

    lexer = None
    try:
        from prompt_toolkit.lexers import PygmentsLexer
        from pygments.lexers.markup import MarkdownLexer
        lexer = PygmentsLexer(MarkdownLexer)
    except ImportError:
        pass

    no_force = object()
    state = {"mode": "edit", "saved": original, "disk_hash": disk_hash, "disk_raw": raw, "force_hash": no_force,
             "orig_lines": orig_lines, "orig_eols": orig_eols,
             "message": "Mixed line endings (untouched lines keep theirs)" if mixed else "",
             "build": [], "output": None, "building": False,
             "clip": "", "find": "", "quit_asked": False}
    build_worker = None
    editor = TextArea(text=original, scrollbar=True, line_numbers=True, wrap_lines=True, lexer=lexer,
                      focus_on_click=True)
    prompt_area = TextArea(height=1, multiline=False, prompt="", wrap_lines=False)

    def dirty() -> bool:
        return editor.text != state["saved"]

    def header():
        marks = " [modified]" if dirty() else ""
        position = editor.document.cursor_position_row + 1, editor.document.cursor_position_col + 1
        return [("class:title", f" pdfmd edit  {path.name}{marks}"),
                ("class:title2", f"   line {position[0]}, col {position[1]}")]

    def footer():
        lines = []
        if state["mode"] == "help":
            return [("class:help", HELP)]
        if state["build"]:
            tail = state["build"][-3:]
            lines.append(("class:build", "\n".join(" " + line for line in tail) + "\n"))
        if state["building"]:
            lines.append(("class:warn", " building ...\n"))
        elif state["message"]:
            lines.append(("class:warn", f" {state['message']}\n"))
        lines.append(("class:keys", " ^S save  ^B build  ^P open  ^W find  ^G line  ^K cut  ^U paste  ^X exit  F1 help"))
        return lines

    prompts = {"find": "Find: ", "goto": "Go to line: "}
    asking = Condition(lambda: state["mode"] in prompts)
    helping = Condition(lambda: state["mode"] == "help")
    editing = Condition(lambda: state["mode"] == "edit")
    layout = Layout(HSplit([
        Window(FormattedTextControl(header), height=1, style="class:bar"),
        editor,
        ConditionalContainer(HSplit([Window(FormattedTextControl(lambda: [("class:prompt", prompts.get(state["mode"], ""))]),
                                             height=1, dont_extend_height=True), prompt_area]), filter=asking),
        Window(FormattedTextControl(footer), height=Dimension(min=1, max=7), style="class:foot"),
    ]), focused_element=editor)

    keys = KeyBindings()

    def write_out() -> bool:
        try:
            current_raw = path.read_bytes() if path.exists() else None
        except OSError as error:
            state["message"] = f"Cannot save: {error}"
            return False
        current_hash = hashlib.sha256(current_raw).hexdigest() if current_raw is not None else None
        stamped = (own_change is not None and current_raw is not None and state["disk_raw"] is not None
                   and own_change(state["disk_raw"], current_raw))
        if current_hash != state["disk_hash"] and state["force_hash"] != current_hash and not stamped:
            state["force_hash"] = current_hash
            state["message"] = f"{path.name} changed on disk since it was opened: ^S again overwrites it."
            return False
        joined = join_line_ends(editor.text, state["orig_lines"], state["orig_eols"], default_eol)
        try:
            save_text(path, joined, newline=None, bom=has_bom)
        except OSError as error:
            state["message"] = f"Cannot save: {error}"
            return False
        except UnicodeEncodeError as error:                          # half a character that a paste brought in
            line = error.object.count("\n", 0, error.start) + 1
            state["message"] = f"Cannot save: line {line} holds a character that is no text; delete it."
            return False
        written = (b"\xef\xbb\xbf" if has_bom else b"") + joined.encode("utf-8")
        new_lines, new_eols, _, _ = split_line_ends(joined)
        state["saved"] = editor.text
        state["orig_lines"] = new_lines
        state["orig_eols"] = new_eols
        state["disk_hash"] = hashlib.sha256(written).hexdigest()
        state["disk_raw"] = written
        state["force_hash"] = no_force
        state["message"] = f"Saved {path.name}"
        state["quit_asked"] = False
        return True

    @keys.add("c-s", filter=editing)
    def _save(event):
        write_out()

    @keys.add("c-x", filter=editing, eager=True)
    def _exit(event):
        if dirty() and not state["quit_asked"]:
            state["quit_asked"] = True
            state["message"] = "Unsaved changes: ^S saves, ^X again quits without saving."
            return
        event.app.exit(result=0)

    @keys.add("c-k", filter=editing)
    def _cut(event):
        buffer = editor.buffer
        row = buffer.document.cursor_position_row
        lines = buffer.text.split("\n")
        state["clip"] = lines[row] + "\n"
        del lines[row]
        buffer.text = "\n".join(lines)
        buffer.cursor_position = len("\n".join(lines[:row])) + (1 if row else 0) if lines else 0

    @keys.add("c-u", filter=editing)
    def _paste(event):
        if state["clip"]:
            buffer = editor.buffer
            row = buffer.document.cursor_position_row
            lines = buffer.text.split("\n")
            lines[row:row] = state["clip"].rstrip("\n").split("\n")
            buffer.text = "\n".join(lines)
            buffer.cursor_position = len("\n".join(lines[:row])) + (1 if row else 0)

    @keys.add("c-z", filter=editing)
    def _undo(event):
        editor.buffer.undo()

    @keys.add("c-y", filter=editing)
    def _redo(event):
        editor.buffer.redo()

    def ask(kind: str, event) -> None:
        state["mode"] = kind
        prompt_area.text = state["find"] if kind == "find" else ""
        event.app.layout.focus(prompt_area)

    @keys.add("c-w", filter=editing)
    def _find(event):
        ask("find", event)

    @keys.add("c-g", filter=editing)
    def _goto(event):
        ask("goto", event)

    @keys.add("f3", filter=editing)
    def _again(event):
        jump(state["find"], event)

    def jump(needle: str, event) -> None:
        buffer = editor.buffer
        position = find_from(buffer.text, needle, buffer.cursor_position + 1)
        if position is None:
            state["message"] = f"Not found: {needle}" if needle else "Nothing to find yet (^W)"
        else:
            buffer.cursor_position = position
            state["message"] = ""

    @keys.add("enter", filter=asking)
    def _accept(event):
        kind, answer = state["mode"], prompt_area.text.strip()
        state["mode"] = "edit"
        event.app.layout.focus(editor)
        if kind == "find":
            state["find"] = answer
            jump(answer, event)
        elif kind == "goto":
            if answer.isdigit() and int(answer) >= 1:
                buffer = editor.buffer
                lines = buffer.text.split("\n")
                row = min(int(answer), len(lines)) - 1
                buffer.cursor_position = len("\n".join(lines[:row])) + (1 if row else 0)
                state["message"] = ""
            else:
                state["message"] = "A line number, please."

    @keys.add("escape", filter=asking | helping)
    def _leave(event):
        state["mode"] = "edit"
        event.app.layout.focus(editor)

    @keys.add("f1", filter=editing)
    def _help(event):
        state["mode"] = "help"

    @keys.add("<any>", filter=helping, eager=True)
    def _any(event):
        state["mode"] = "edit"

    @keys.add("c-b", filter=editing)
    @keys.add("f5", filter=editing)
    def _build(event):
        nonlocal build_worker
        if state["building"]:
            return
        if build is None:
            state["message"] = "Nothing to build with."
            return
        if dirty() and not write_out():
            return
        state["building"], state["build"], state["message"] = True, [], ""
        app = event.app

        def work():
            try:
                ok, said, made = build(path)
            except Exception as error:  # noqa: BLE001 -- arbitrary caller build callback in a UI worker thread; letting an error escape would leave state["building"] stuck True and corrupt the full-screen terminal
                ok, said, made = False, f"The build failed: {error}", None
            lines = [line for line in said.splitlines() if line.strip()] or ["(no output)"]
            state["build"] = lines
            state["output"] = made if ok else None
            state["building"] = False
            state["message"] = "Built " + (made.name if made else path.name) if ok else "The build failed (see above)"
            app.invalidate()

        build_worker = threading.Thread(target=work, daemon=True)
        build_worker.start()

    @keys.add("c-p", filter=editing)
    def _open(event):
        target = state["output"]
        if target is None:
            state["message"] = "Nothing built yet (^B)"
        elif opener is not None:
            opener(target)
            state["message"] = f"Opened {target.name}"

    app = Application(layout=layout, key_bindings=keys, full_screen=True, mouse_support=True, input=input, output=output,
                      style=Style.from_dict({"bar": "reverse", "title": "bold reverse", "title2": "reverse",
                                             "foot": "", "keys": "reverse", "help": "", "build": "#888888",
                                             "warn": "#ffaf5f", "prompt": "bold"}))
    try:
        return int(app.run() or 0)
    finally:
        # Ctrl-B accepted this build; leaving the UI must not abandon it.
        if build_worker is not None:
            build_worker.join()
