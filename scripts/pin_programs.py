#!/usr/bin/env python3
"""Read latest GitHub release SHA-256 digests and byte sizes for Pandoc, Git (MinGit), Typst and Tectonic
into lib/pdfmd_install/programs.json without touching any other fields of a row. What a program takes on the
disk is read from the table of contents of its ZIP archives; a .tar archive has none, so its size stays null.

Usage:
    python3 scripts/pin_programs.py            # print the updated programs.json to stdout
    python3 scripts/pin_programs.py --check    # report newer releases or missing/changed digests/sizes (exit 1 if drifted)
    python3 scripts/pin_programs.py --write    # update lib/pdfmd_install/programs.json
"""

from __future__ import annotations

import argparse
import copy
import io
import json
import os
import re
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))

PROGRAMS_FILE = ROOT / "lib" / "pdfmd_install" / "programs.json"
SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")

PLATFORMS = (
    ("darwin", "aarch64"),
    ("darwin", "x86_64"),
    ("linux", "x86_64"),
    ("linux", "aarch64"),
    ("windows", "x86_64"),
    ("windows", "aarch64"),
)


def fetch_github_release(repository: str) -> dict:
    headers = {"Accept": "application/vnd.github+json"}
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"https://api.github.com/repos/{repository}/releases/latest", headers=headers)
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def _version_from_tag(tag: str, program_id: str = "") -> str:
    clean = tag.rsplit("@", 1)[1] if "@" in tag else tag
    clean = clean.lstrip("v")
    if program_id == "git":
        match = re.fullmatch(r"([0-9]+(?:\.[0-9]+)+)\.windows\.([0-9]+)", clean)
        if match:
            base, build = match.group(1), int(match.group(2))
            return base if build == 1 else f"{base}.{build}"
    return clean


def _match_asset(release: dict, pattern: str, *, exact: bool = False) -> dict:
    for asset in release.get("assets", []):
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name", ""))
        matched = (name == pattern) if exact else bool(re.fullmatch(pattern, name))
        if not matched:
            continue
        digest = str(asset.get("digest") or "")
        size = asset.get("size")
        if not isinstance(size, int) or size <= 0:
            raise RuntimeError(f"release asset {name!r} has no positive byte size")
        if digest.startswith("sha256:"):
            hex_digest = digest.split(":", 1)[1].lower()
            if SHA256_RE.fullmatch(hex_digest):
                return {"file": name, "sha256": hex_digest, "size": size}
        raise RuntimeError(f"release asset {name!r} has no valid sha256 digest")
    raise RuntimeError(f"no release asset matched {pattern!r}")


def collect_pins(fetch_release=fetch_github_release) -> dict[str, dict]:
    import pdfmd_install

    specs = (
        ("pandoc", pdfmd_install.PANDOC_REPOSITORY, pdfmd_install.pandoc_asset_pattern, False),
        ("git", pdfmd_install.GIT_REPOSITORY, pdfmd_install.git_asset_pattern, False),
        ("typst", pdfmd_install.TYPST_REPOSITORY, pdfmd_install.typst_asset_name, True),
        ("tectonic", pdfmd_install.TECTONIC_REPOSITORY, pdfmd_install.tectonic_asset_pattern, False),
        ("qpdf", pdfmd_install.QPDF_REPOSITORY, pdfmd_install.qpdf_asset_pattern, False),
    )
    collected: dict[str, dict] = {}
    for key, repository, matcher, exact in specs:
        release = fetch_release(repository)
        tag = str(release["tag_name"])
        assets: dict[str, dict] = {}
        for system, machine in PLATFORMS:
            pattern = matcher(system, machine)
            if pattern is None:
                continue
            assets[f"{system}/{machine}"] = _match_asset(release, pattern, exact=exact)
        collected[key] = {
            "repository": repository,
            "tag": tag,
            "version": _version_from_tag(tag, key),
            "assets": assets,
        }
    return collected


class RemoteFile(io.RawIOBase):
    """A file on a server that is read in pieces: enough for zipfile, which begins at the end, where a ZIP has its table of contents."""

    def __init__(self, url: str, size: int):
        self.url, self.size, self.place = url, size, 0

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.place

    def seek(self, offset: int, whence: int = 0) -> int:
        self.place = (0, self.place, self.size)[whence] + offset
        return self.place

    def readinto(self, buffer) -> int:
        count = min(len(buffer), self.size - self.place)
        if count <= 0:
            return 0
        request = urllib.request.Request(self.url, headers={"Range": f"bytes={self.place}-{self.place + count - 1}"})
        with urllib.request.urlopen(request, timeout=60) as response:
            if response.status != 206:
                raise RuntimeError(f"{self.url}: the server does not send a part of a file")
            data = response.read(count)
        buffer[:len(data)] = data
        self.place += len(data)
        return len(data)


def disk_bytes(program: str, archive) -> int:
    """What pdfmd keeps of this ZIP archive: the whole folder of git, the one executable of every other program."""
    with zipfile.ZipFile(archive) as bundle:
        files = [info for info in bundle.infolist() if not info.is_dir()]
    kept = files if program in ("git", "qpdf") else [i for i in files if i.filename.rsplit("/", 1)[-1] in (program, program + ".exe")]
    if not kept:
        raise RuntimeError(f"no {program} in the archive")
    return sum(info.file_size for info in kept)


def collect_disk_sizes(latest: dict[str, dict], open_archive=None) -> dict[str, dict[str, int]]:
    """{program: {"windows/x86_64": bytes}} of the ZIP archives; their table of contents alone is fetched."""
    open_archive = open_archive or (lambda url, size: io.BufferedReader(RemoteFile(url, size), 1 << 16))
    found: dict[str, dict[str, int]] = {}
    for program, pin in latest.items():
        base = f"https://github.com/{pin['repository']}/releases/download/{pin['tag']}/"
        found[program] = {place: disk_bytes(program, open_archive(base + asset["file"], asset["size"]))
                          for place, asset in pin["assets"].items() if asset["file"].endswith(".zip")}
    return found


def _update_document(doc: dict, latest: dict[str, dict], disks: dict[str, dict[str, int]] | None = None) -> dict:
    updated = copy.deepcopy(doc)
    os_map = {"darwin": "mac", "windows": "windows", "linux": "linux"}
    for row in updated.get("programs", []):
        key = row.get("id")
        if key not in latest:
            continue
        pin = latest[key]
        row["pin"] = copy.deepcopy(pin)
        sizes = row.get("sizes")
        if isinstance(sizes, dict):
            per_os: dict[str, list[int]] = {}
            for platform_key, info in pin["assets"].items():
                os_key = os_map.get(platform_key.split("/", 1)[0])
                if os_key and isinstance(info.get("size"), int) and info["size"] > 0:
                    per_os.setdefault(os_key, []).append(info["size"])
            for os_key, values in per_os.items():
                if isinstance(sizes.get(os_key), dict):
                    sizes[os_key]["download"] = max(values)
                    if disks is not None:
                        measured = [size for place, size in disks.get(key, {}).items() if os_map.get(place.split("/", 1)[0]) == os_key]
                        sizes[os_key]["disk"] = max(measured, default=None)
    return updated


def _format_row(row: dict) -> list[str]:
    lines = ["    {"]
    keys = list(row.keys())
    for index, key in enumerate(keys):
        value = row[key]
        comma = "," if index < len(keys) - 1 else ""
        if key == "sizes" and isinstance(value, dict):
            lines.append('      "sizes": {')
            os_keys = list(value.keys())
            for oidx, os_name in enumerate(os_keys):
                ocomma = "," if oidx < len(os_keys) - 1 else ""
                lines.append(f'        {json.dumps(os_name)}: {json.dumps(value[os_name])}{ocomma}')
            lines.append(f"      }}{comma}")
        elif key == "pin" and isinstance(value, dict):
            lines.append('      "pin": {')
            lines.append(f'        "repository": {json.dumps(value["repository"])},')
            lines.append(f'        "tag": {json.dumps(value["tag"])},')
            lines.append(f'        "version": {json.dumps(value["version"])},')
            assets = value.get("assets") or {}
            if not assets:
                lines.append('        "assets": {}')
            else:
                lines.append('        "assets": {')
                order = [f"{s}/{m}" for s, m in PLATFORMS if f"{s}/{m}" in assets]
                order += [k for k in assets if k not in order]
                for aidx, plat in enumerate(order):
                    acomma = "," if aidx < len(order) - 1 else ""
                    lines.append(f'          {json.dumps(plat)}: {json.dumps(assets[plat])}{acomma}')
                lines.append("        }")
            lines.append(f"      }}{comma}")
        else:
            lines.append(f"      {json.dumps(key)}: {json.dumps(value)}{comma}")
    lines.append("    }")
    return lines


def render_programs_json(doc: dict, latest: dict[str, dict], disks: dict[str, dict[str, int]] | None = None) -> str:
    updated = _update_document(doc, latest, disks)
    lines = [
        "{",
        f'  "version": {json.dumps(updated.get("version", 1))},',
        '  "programs": [',
    ]
    rows = updated.get("programs", [])
    for index, row in enumerate(rows):
        row_lines = _format_row(row)
        if index < len(rows) - 1:
            row_lines[-1] += ","
        lines.extend(row_lines)
    lines.extend(["  ]", "}", ""])
    return "\n".join(lines)


def compare_pins(current_doc: dict, latest: dict[str, dict]) -> list[str]:
    notes: list[str] = []
    by_id = {row["id"]: row for row in current_doc.get("programs", []) if isinstance(row, dict) and "id" in row}
    for key, fresh in latest.items():
        old = (by_id.get(key) or {}).get("pin") or {}
        old_tag = old.get("tag", "")
        if not old_tag:
            notes.append(f"{key}: not pinned yet (latest is {fresh['tag']})")
        elif old_tag != fresh["tag"]:
            notes.append(f"{key}: newer release available ({old_tag} -> {fresh['tag']})")
        elif old.get("assets") != fresh.get("assets"):
            notes.append(f"{key}: asset checksums or sizes differ for {old_tag}")
    return notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect or update pinned program releases in lib/pdfmd_install/programs.json.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="compare programs.json against GitHub's latest releases")
    mode.add_argument("--write", action="store_true", help="write the latest pins and sizes into lib/pdfmd_install/programs.json")
    args = parser.parse_args(argv)

    current_doc = json.loads(PROGRAMS_FILE.read_text(encoding="utf-8"))
    latest = collect_pins()
    if args.check:
        diffs = compare_pins(current_doc, latest)
        if not diffs:
            print("lib/pdfmd_install/programs.json is up to date.")
            return 0
        for line in diffs:
            print(line)
        return 1
    rendered = render_programs_json(current_doc, latest, collect_disk_sizes(latest))
    if args.write:
        PROGRAMS_FILE.write_bytes(rendered.encode("utf-8"))
        print(f"Wrote {PROGRAMS_FILE.relative_to(ROOT)}")
        return 0
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
