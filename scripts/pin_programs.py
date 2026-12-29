#!/usr/bin/env python3
"""Read latest GitHub release SHA-256 digests for Pandoc, Typst and Tectonic into lib/pdfmd_install/pins.py.

Usage:
    python3 scripts/pin_programs.py            # print the generated pins.py to stdout
    python3 scripts/pin_programs.py --check    # report newer releases or missing/changed digests (exit 1 if drifted)
    python3 scripts/pin_programs.py --write    # update lib/pdfmd_install/pins.py
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))

PINS_FILE = ROOT / "lib" / "pdfmd_install" / "pins.py"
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


def _version_from_tag(tag: str) -> str:
    if "@" in tag:
        return tag.rsplit("@", 1)[1].lstrip("v")
    return tag.lstrip("v")


def _match_asset(release: dict, pattern: str, *, exact: bool = False) -> tuple[str, str]:
    for asset in release.get("assets", []):
        if not isinstance(asset, dict):
            continue
        name = str(asset.get("name", ""))
        matched = (name == pattern) if exact else bool(re.fullmatch(pattern, name))
        if not matched:
            continue
        digest = str(asset.get("digest") or "")
        if digest.startswith("sha256:"):
            hex_digest = digest.split(":", 1)[1].lower()
            if SHA256_RE.fullmatch(hex_digest):
                return name, hex_digest
        raise RuntimeError(f"release asset {name!r} has no valid sha256 digest")
    raise RuntimeError(f"no release asset matched {pattern!r}")


def collect_pins(fetch_release=fetch_github_release) -> dict[str, dict]:
    import pdfmd_install

    specs = (
        ("pandoc", pdfmd_install.PANDOC_REPOSITORY, pdfmd_install.pandoc_asset_pattern, False),
        ("typst", pdfmd_install.TYPST_REPOSITORY, pdfmd_install.typst_asset_name, True),
        ("tectonic", pdfmd_install.TECTONIC_REPOSITORY, pdfmd_install.tectonic_asset_pattern, False),
    )
    collected: dict[str, dict] = {}
    for key, repository, matcher, exact in specs:
        release = fetch_release(repository)
        tag = str(release["tag_name"])
        assets: dict[tuple[str, str], tuple[str, str]] = {}
        for system, machine in PLATFORMS:
            pattern = matcher(system, machine)
            if pattern is None:
                continue
            assets[(system, machine)] = _match_asset(release, pattern, exact=exact)
        collected[key] = {
            "repository": repository,
            "tag": tag,
            "version": _version_from_tag(tag),
            "assets": assets,
        }
    return collected


def render_pins_module(data: dict[str, dict]) -> str:
    lines = [
        '"""Pinned release checksums for offline or rate-limited GitHub API fallback.',
        "",
        "Generated and checked by ``python3 scripts/pin_programs.py`` (never type a checksum by hand).",
        "When GitHub's releases API cannot be read (rate limit 403/429, API unreachable) or lists no",
        "SHA-256 for an asset, pdfmd fetches the pinned release's fixed download URL and verifies it",
        "against the SHA-256 recorded here.",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "import platform",
        "import re",
        "",
        '_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")',
        "",
        "PINS: dict[str, dict] = {",
    ]
    for key, entry in data.items():
        lines.append(f'    "{key}": {{')
        lines.append(f'        "repository": {entry["repository"]!r},')
        lines.append(f'        "tag": {entry["tag"]!r},')
        lines.append(f'        "version": {entry["version"]!r},')
        if not entry["assets"]:
            lines.append('        "assets": {},')
        else:
            lines.append('        "assets": {')
            for (system, machine), (name, digest) in entry["assets"].items():
                lines.append(f'            ({system!r}, {machine!r}): ({name!r}, {digest!r}),')
            lines.append("        },")
        lines.append("    },")
    lines += [
        "}",
        "",
        "",
        "def pinned_asset(program: str, system: str | None = None,",
        "                 machine: str | None = None) -> tuple[str, str, str, str] | None:",
        '    """Return ``(version, filename, download_url, sha256)`` for a pinned program on this machine, or None."""',
        "    entry = PINS.get(program)",
        '    if not entry or not entry.get("tag"):',
        "        return None",
        "    system = (system or platform.system()).lower()",
        "    machine = (machine or platform.machine()).lower()",
        '    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)',
        '    found = entry.get("assets", {}).get((system, machine))',
        "    if not found:",
        "        return None",
        "    name, sha256 = found",
        "    if not isinstance(sha256, str) or not _SHA256_RE.fullmatch(sha256):",
        "        return None",
        '    url = f"https://github.com/{entry[\'repository\']}/releases/download/{entry[\'tag\']}/{name}"',
        '    return entry["version"], name, url, sha256.lower()',
        "",
    ]
    return "\n".join(lines)


def compare_pins(current: dict[str, dict], latest: dict[str, dict]) -> list[str]:
    notes: list[str] = []
    for key, fresh in latest.items():
        old = current.get(key) or {}
        old_tag = old.get("tag", "")
        if not old_tag:
            notes.append(f"{key}: not pinned yet (latest is {fresh['tag']})")
        elif old_tag != fresh["tag"]:
            notes.append(f"{key}: newer release available ({old_tag} -> {fresh['tag']})")
        elif old.get("assets") != fresh.get("assets"):
            notes.append(f"{key}: asset checksums differ for {old_tag}")
    return notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Inspect or update pinned program release checksums.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="compare pins.py against GitHub's latest releases")
    mode.add_argument("--write", action="store_true", help="write the latest pins into lib/pdfmd_install/pins.py")
    args = parser.parse_args(argv)

    latest = collect_pins()
    if args.check:
        from pdfmd_install.pins import PINS

        diffs = compare_pins(PINS, latest)
        if not diffs:
            print("lib/pdfmd_install/pins.py is up to date.")
            return 0
        for line in diffs:
            print(line)
        return 1
    rendered = render_pins_module(latest)
    if args.write:
        PINS_FILE.write_bytes(rendered.encode("utf-8"))
        print(f"Wrote {PINS_FILE.relative_to(ROOT)}")
        return 0
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
