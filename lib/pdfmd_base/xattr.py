"""macOS extended attribute helpers via libc (Python on macOS lacks `os.*xattr`).

Lazy-imports `ctypes` only when called on Darwin so startup imports stay unchanged.
"""

from __future__ import annotations

import errno
import os
import sys
from pathlib import Path
from typing import Iterable

_LIBC = None


def _libc():
    global _LIBC
    if _LIBC is None:
        import ctypes
        import ctypes.util

        libname = ctypes.util.find_library("c") or "libc.dylib"
        libc = ctypes.CDLL(libname, use_errno=True)
        libc.listxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int]
        libc.listxattr.restype = ctypes.c_ssize_t
        libc.getxattr.argtypes = [
            ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int,
        ]
        libc.getxattr.restype = ctypes.c_ssize_t
        libc.setxattr.argtypes = [
            ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int,
        ]
        libc.setxattr.restype = ctypes.c_int
        _LIBC = libc
    return _LIBC


def list_xattrs(path: Path) -> tuple[str, ...]:
    """Return all extended attribute names on ``path`` (macOS only; ``()`` elsewhere)."""
    if sys.platform != "darwin":
        return ()
    import ctypes

    libc = _libc()
    raw_path = os.fsencode(path)
    prev_size = -1
    while True:
        ctypes.set_errno(0)
        needed = libc.listxattr(raw_path, None, 0, 0)
        if needed <= 0:
            return ()
        buf = ctypes.create_string_buffer(needed)
        ctypes.set_errno(0)
        got = libc.listxattr(raw_path, buf, needed, 0)
        if got >= 0:
            return tuple(os.fsdecode(item) for item in buf.raw[:got].split(b"\x00") if item)
        err = ctypes.get_errno()
        if err == errno.ERANGE and needed != prev_size:
            prev_size = needed
            continue
        if err == errno.ERANGE:
            # Handle a transient race where the buffer size stayed the same between sizing calls once.
            prev_size = -2
            ctypes.set_errno(0)
            got = libc.listxattr(raw_path, buf, needed, 0)
            if got >= 0:
                return tuple(os.fsdecode(item) for item in buf.raw[:got].split(b"\x00") if item)
        return ()


def get_xattr(path: Path, name: str) -> bytes | None:
    """Return the raw bytes of extended attribute ``name`` on ``path``, or ``None`` if absent."""
    if sys.platform != "darwin":
        return None
    import ctypes

    libc = _libc()
    raw_path = os.fsencode(path)
    raw_name = os.fsencode(name)
    prev_size = -1
    while True:
        ctypes.set_errno(0)
        needed = libc.getxattr(raw_path, raw_name, None, 0, 0, 0)
        if needed < 0:
            return None
        if needed == 0:
            return b""
        buf = ctypes.create_string_buffer(needed)
        ctypes.set_errno(0)
        got = libc.getxattr(raw_path, raw_name, buf, needed, 0, 0)
        if got >= 0:
            return buf.raw[:got]
        err = ctypes.get_errno()
        if err == errno.ERANGE and needed != prev_size:
            prev_size = needed
            continue
        return None


def set_xattr(path: Path, name: str, value: bytes) -> None:
    """Write extended attribute ``name`` with raw ``value`` on ``path`` (macOS only)."""
    if sys.platform != "darwin":
        return
    import ctypes

    libc = _libc()
    raw_path = os.fsencode(path)
    raw_name = os.fsencode(name)
    ctypes.set_errno(0)
    rc = libc.setxattr(raw_path, raw_name, value if value else None, len(value), 0, 0)
    if rc != 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err), str(path))


def copy_xattrs(source: Path, target: Path, *, names: Iterable[str] | None = None, strict: bool = False) -> None:
    """Copy extended attributes from ``source`` to ``target`` (macOS only).

    When ``strict`` is ``False`` (default), per-attribute ``OSError`` failures (such as
    system-protected attributes) are ignored so other attributes are still preserved.
    """
    if sys.platform != "darwin" or not source.exists():
        return
    selected = tuple(names) if names is not None else list_xattrs(source)
    for name in selected:
        value = get_xattr(source, name)
        if value is None:
            continue
        try:
            set_xattr(target, name, value)
        except OSError:
            if strict:
                raise
