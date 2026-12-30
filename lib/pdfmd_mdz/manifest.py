"""`manifest.json` of an `.mdz`, and which file opens first.

The fields that decide something (`spec`, `spec.version`, `mode`, `entryPoint`) are never passed over: a wrong one is an error with the specification's name.
The descriptive ones are left out when they are wrong, with a note [6.4]. Unknown fields are kept as they are."""

from __future__ import annotations

import copy
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from .container import Archive, MdzError, name_problem

NAME = "manifest.json"
MAJOR = 1                                           # the version of the specification that is read
_PRERELEASE = r"(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
SEMVER = re.compile(rf"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-{_PRERELEASE}(\.{_PRERELEASE})*)?(\+[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?")
RFC3339 = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})[Tt]([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.[0-9]+)?(?:[Zz]|[+-]([0-9]{2}):([0-9]{2}))")
MARKDOWN = (".md", ".markdown")
SUPPORT = ("readme", "agents", "license", "changelog", "contributing")      # the specification's closed list [5.5]
TEXTS = ("title", "language", "description", "version", "license")


def is_rfc3339(value: str) -> bool:
    """Whether ``value`` is an RFC 3339 ``date-time`` string (calendar-checked)."""
    match = RFC3339.fullmatch(value)
    if not match:
        return False
    year, month, day, hour, minute, second = (int(group) for group in match.groups()[:6])
    try:
        date(year, month, day)
    except ValueError:
        return False
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 60):
        return False
    if match.group(7) is not None:
        return 0 <= int(match.group(7)) <= 23 and 0 <= int(match.group(8)) <= 59
    return True


@dataclass
class Manifest:
    data: dict = field(default_factory=dict)
    present: bool = False
    mode: str = "document"
    entry: str | None = None
    notes: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ours(self) -> bool:
        """Written by pdfmd, whose own field says how the text is read."""
        return isinstance(self.data.get("pdfmd"), dict)

    def text(self, name: str) -> str | None:
        value = self.data.get(name)
        return value if isinstance(value, str) and value.strip() else None


def wrong(message: str, code: str = "ERR_MANIFEST_INVALID") -> MdzError:
    return MdzError(code, message)


def parse(raw: bytes) -> Manifest:
    """The manifest, its deciding fields checked."""
    found = Manifest(present=True)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise wrong("manifest.json is not UTF-8 text") from None
    if text.startswith("\ufeff"):
        text = text[1:]
        found.notes.append(("manifest-bom", "manifest.json begins with a byte order mark"))

    def members(pairs):
        for name in sorted(name for name, times in Counter(name for name, _ in pairs).items() if times > 1):
            found.notes.append(("manifest-duplicate", f"manifest.json has {name!r} twice; the last one counts"))
        return dict(pairs)

    def constant(name):
        raise ValueError(f"{name} is no JSON")

    try:
        data = json.loads(text, object_pairs_hook=members, parse_constant=constant)
    except (ValueError, RecursionError) as error:
        raise wrong(f"manifest.json is not valid JSON ({error})") from None
    if not isinstance(data, dict):
        raise wrong("manifest.json is not a JSON object")
    found.data = data
    if "spec" in data and not isinstance(data["spec"], dict):
        raise wrong("`spec` in manifest.json is not an object")
    if "version" in data.get("spec", {}):
        version = data["spec"]["version"]
        if not isinstance(version, str) or not SEMVER.fullmatch(version):
            raise wrong(f"`spec.version` in manifest.json is no version number: {version!r}")
        try:
            major = int(version.split(".", 1)[0])
        except ValueError:                          # Python reads no number of thousands of digits
            raise wrong("`spec.version` in manifest.json is no version number: it is too long") from None
        if major > MAJOR:
            raise wrong(f"it is made for version {version} of the MDZip specification; pdfmd reads {MAJOR}.x", "ERR_VERSION_UNSUPPORTED")
        if major < MAJOR:
            found.notes.append(("spec-old", f"it is made for version {version} of the MDZip specification, a draft"))
    if "mode" in data:
        if not isinstance(data["mode"], str):
            raise wrong("`mode` in manifest.json is not a text")
        if data["mode"] not in ("document", "project"):
            raise wrong(f"`mode` in manifest.json is {data['mode']!r}; pdfmd knows document and project", "ERR_MODE_UNSUPPORTED")
        found.mode = data["mode"]
    if "entryPoint" in data:
        entry = data["entryPoint"]
        if not isinstance(entry, str):
            raise wrong(f"`entryPoint` in manifest.json is not a text: {entry!r}", "ERR_ENTRYPOINT_INVALID")
        plain = entry[2:] if entry.startswith("./") else entry
        problem = name_problem(plain) or ("" if plain.lower().endswith(MARKDOWN) else "it names no Markdown file")
        if problem:
            raise wrong(f"`entryPoint` in manifest.json, {entry!r}, cannot be the first file: {problem}", "ERR_ENTRYPOINT_INVALID")
        found.entry = plain
    for name in TEXTS:
        if name in data and found.text(name) is None:
            found.notes.append(("manifest-field", f"`{name}` in manifest.json is not a text; left out"))
    if "cover" in data:
        cover = data["cover"]
        if not isinstance(cover, str) or not cover.strip():
            found.notes.append(("manifest-field", "`cover` in manifest.json is not a text; left out"))
        elif name_problem(cover[2:] if cover.startswith("./") else cover):
            found.notes.append(("manifest-field", f"`cover` in manifest.json ({cover!r}) is not a valid archive path; left out"))
    for name in ("created", "modified"):
        if name in data:
            value = data[name]
            when = value.get("when") if isinstance(value, dict) else value
            if not (isinstance(when, str) and is_rfc3339(when)):
                found.notes.append(("manifest-field", f"`{name}` in manifest.json is not a valid RFC 3339 timestamp; left out"))
    if "author" in data and not isinstance(data["author"], dict):
        found.notes.append(("manifest-field", "`author` in manifest.json is not an object; left out"))
    if "keywords" in data and not (isinstance(data["keywords"], list) and all(isinstance(word, str) for word in data["keywords"])):
        found.notes.append(("manifest-field", "`keywords` in manifest.json is not a list of texts; left out"))
    return found


def markdown_files(found: Archive) -> tuple[str, ...]:
    return tuple(name for name in found.files if name.lower().endswith(MARKDOWN))


def first_file(found: Archive, manifest: Manifest) -> str:
    """The file that opens first, by the specification's four rules [5.5]; never pdfmd's own ranking, never a guess."""
    texts = markdown_files(found)
    if manifest.entry is not None:
        entry = found.find(manifest.entry)
        if entry is None:
            near = next((name for name in texts if name.casefold() == manifest.entry.casefold()), None)
            raise MdzError("ERR_ENTRYPOINT_MISSING", f"manifest.json names {manifest.entry} as the first file, which is not there"
                           + (f" ({near} is)" if near else ""), texts)
        return entry
    if "index.md" in found.files:
        return "index.md"
    top = [name for name in texts if "/" not in name]
    own = [name for name in top if name.rsplit(".", 1)[0].lower() not in SUPPORT]
    if len(own) == 1:
        return own[0]
    if not own and len(top) == 1:
        return top[0]
    raise MdzError("ERR_ENTRYPOINT_UNRESOLVED", "it holds no Markdown file" if not texts else "it does not say which of its files is the first", texts)


def merge_manifest(existing: dict, updates: dict) -> dict:
    """Recursively update ``existing`` with ``updates`` while preserving unknown fields at every depth."""
    merged = copy.deepcopy(existing)
    for key, value in updates.items():
        if isinstance(merged.get(key), dict) and isinstance(value, dict):
            merged[key] = merge_manifest(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def dump(data: dict) -> bytes:
    """Serialize ``data`` as canonical UTF-8 JSON for ``manifest.json``, rejecting NaN/Infinity."""
    if not isinstance(data, dict):
        raise wrong("manifest.json must be a JSON object")
    try:
        text = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    except (ValueError, TypeError, RecursionError) as error:
        raise wrong(f"manifest.json cannot be serialized ({error})") from None
    return text.encode("utf-8")
