"""The lines of a document's own `pdfmd-options` that embedding takes out, because the files they name are in the source then: `preamble:`, `lua-filter:`,
`yaml:` or `metadata:`, flat or grouped under `metadata:`, and `embed:`, the instruction itself. The manifest keeps them as `own_options`, and --restore puts
them back (`put_back`), or a restored document would build without the files that come back beside it.

A line is kept, and put back, only when every file it names is there under the name it is called by and as what it is called (`checked`). --restore asks that
again of the files it writes: a manifest may come from somebody else, and a Lua filter is code. pdfmd reads nothing here."""

from __future__ import annotations

import posixpath

_PLUS = ("", "+", "+=")
_FLAT = {"yaml": "metadata", "metadata": "metadata", **{"preamble" + plus: "preamble" for plus in _PLUS}, **{"lua-filter" + plus: "lua" for plus in _PLUS}}
_GROUPED = {**_FLAT, **{"lua" + plus: "lua" for plus in _PLUS}}


def _names(value) -> list[str] | None:
    """The files a value names; none for a value that switches something, None for one that is neither."""
    if value is None or isinstance(value, bool):
        return []
    if isinstance(value, str):
        return [value]
    return value if isinstance(value, list) and all(isinstance(item, str) for item in value) else None


def checked(options, document: str, files: dict[str, set[str]]) -> dict:
    """The lines of ``options`` that may stand in the document again. ``document`` is its own path, ``files`` the paths of the files that
    are there, by kind; both as the manifest writes them, relative to its folder."""
    folder = posixpath.dirname(document)

    def held(value, kind: str) -> bool:
        names = _names(value)
        return names is not None and all(
            name and "\\" not in name and posixpath.normpath(posixpath.join(folder, name)) in files.get(kind, ()) for name in names)

    if not isinstance(options, dict):
        return {}
    kept = {key: value for key, value in options.items() if key in _FLAT and held(value, _FLAT[key])}
    if "embed" in options and _names(options["embed"]) is not None:
        kept["embed"] = options["embed"]
    grouped = options.get("metadata")
    if isinstance(grouped, dict):
        inside = {key: value for key, value in grouped.items() if key in _GROUPED and held(value, _GROUPED[key])}
        if inside:
            kept["metadata"] = inside
    return kept


def put_back(options: dict, own: dict) -> dict:
    """``options`` with the lines of ``own`` that it does not have."""
    merged = {**own, **options}
    if isinstance(own.get("metadata"), dict) and isinstance(options.get("metadata"), dict):
        merged["metadata"] = {**own["metadata"], **options["metadata"]}
    return merged


def missing(own: dict, options) -> dict:
    """What of ``own`` the assembled text's ``options`` no longer say."""
    if not isinstance(options, dict):
        return own
    left = {key: value for key, value in own.items() if key not in options}
    if isinstance(own.get("metadata"), dict) and isinstance(options.get("metadata"), dict):
        inside = {key: value for key, value in own["metadata"].items() if key not in options["metadata"]}
        if inside:
            left["metadata"] = inside
    return left
