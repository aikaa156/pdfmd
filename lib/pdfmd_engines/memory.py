"""Pandoc's optional GHC heap cap, scoped to one build and inherited by pdfmd children."""
from __future__ import annotations

import contextlib
import functools
import os
import re
import subprocess
import sys
from pathlib import Path

from pdfmd_base import bound
from pdfmd_base import UsageError, core

ENV = "PDFMD_PANDOC_MEMORY"


def normalise(value) -> str | None:
    if value is None or value == "":
        return None
    text = str(value).strip().lower()
    if not re.fullmatch(r"[1-9][0-9]*[kmg]", text):
        raise ValueError("a positive size such as 512m or 2g (whole k, m or g units)")
    # A heap cannot address more bytes than the running process. Compare digits
    # before int() so the check works with or without Python's digit limit.
    maximum = str(sys.maxsize // (1024 ** ("kmg".index(text[-1]) + 1)))
    digits = text[:-1]
    if (len(digits), digits) > (len(maximum), maximum):
        raise OverflowError
    return text


@contextlib.contextmanager
def scope():
    """Restore the enclosing build's cap, also after a failed or nested build."""
    previous = os.environ.get(ENV)
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(ENV, None)
        else:
            os.environ[ENV] = previous


def scoped(function):
    @functools.wraps(function)
    def wrapped(*args, **kwargs):
        with scope():
            return function(*args, **kwargs)
    return wrapped


def set_limit(source: Path, metadata_files: list[Path]) -> None:
    from pdfmd_config.limits import resolve

    def parse(value):
        try:
            return normalise(value)
        except ValueError as error:
            raise UsageError(f"{core.display_path(source)}: pdfmd-options.pandoc-memory must be {error}, not {value!r}") from None

    def bytes_or_unlimited(size):
        return int(size[:-1]) * 1024 ** ("kmg".index(size[-1]) + 1) if size else float("inf")

    size = resolve(source, metadata_files, "pandoc-memory", None, parse, rank=bytes_or_unlimited)
    # An empty value explicitly switches off an inherited parent build's cap.
    os.environ[ENV] = size or ""


def heap_command(arguments):
    """Append the RTS heap limit to every Pandoc invocation."""
    if not arguments:
        return arguments
    from pdfmd_engines.tools import pinned_program
    program = str(arguments[0])
    if Path(program).name.lower() not in ("pandoc", "pandoc.exe") and program != pinned_program("pandoc"):
        return arguments
    value = os.environ.get(ENV)
    if value is None and bound() is not None:
        value = core.config_options().get("pandoc-memory")
    try:
        size = normalise(value)
    except OverflowError:
        raise UsageError("pdfmd-options.pandoc-memory exceeds the process address range") from None
    except ValueError as error:
        raise UsageError(f"pdfmd-options.pandoc-memory must be {error}, not {value!r}") from None
    return [*arguments, "+RTS", "-M" + size, "-RTS"] if size else arguments


def command(arguments):
    """Apply Pandoc's heap limit and exact tool filenames before running or logging."""
    arguments = heap_command(arguments)
    if bound() is None:
        return arguments
    from pdfmd_engines.tools import pinned_command
    return pinned_command(arguments)


def heap_note(error, arguments):
    text = error.decode("utf-8", errors="replace") if isinstance(error, bytes) else error or ""
    capped = "+RTS" in arguments and any(str(word).startswith("-M") for word in arguments[arguments.index("+RTS") + 1:])
    if capped and "heap" in text.lower() and ("overflow" in text.lower() or "exhausted" in text.lower()):
        note = "\nPandoc reached its heap cap; raise or unset pandoc-memory in the user config, or lower the build's memory use (pdfmd-options.pandoc-memory).\n"
        return error + (note.encode("utf-8") if isinstance(error, bytes) else note)
    return error


def _watched(arguments, started=None, *, input=None, capture_output=False, timeout=None, check=False, **kwargs):
    """`subprocess.run()` that hands the process to `started` first, so that another thread can end it, and that ends it with everything it
    started when the time is up. `pandoc` can be a small program that starts the real one (Chocolatey's and Scoop's are): with only that one
    gone the real one works on, and on Windows `subprocess.run()` then waits for its output without any limit."""
    from pdfmd_base.process import end_process_tree
    if capture_output:
        kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    with subprocess.Popen(arguments, stdin=None if input is None else subprocess.PIPE, **kwargs) as process:
        try:
            if started is not None:
                started(process)
            out, err = process.communicate(input, timeout=timeout)
        except BaseException:
            end_process_tree(process)
            raise
    if check and process.returncode:
        raise subprocess.CalledProcessError(process.returncode, arguments, out, err)
    return subprocess.CompletedProcess(arguments, process.returncode, out, err)


def run(arguments, *, started=None, **kwargs):
    """Run with the cap, keeping the original diagnostic and naming its setting on heap overflow. `started` gets the process as soon as it runs."""
    arguments = command(arguments)
    try:
        plain = started is None and kwargs.get("timeout") is None
        done = subprocess.run(arguments, **kwargs) if plain else _watched(arguments, started, **kwargs)
    except subprocess.CalledProcessError as error:
        error.stderr = heap_note(error.stderr, arguments)
        raise
    if done.returncode:
        done.stderr = heap_note(done.stderr, arguments)
    return done
