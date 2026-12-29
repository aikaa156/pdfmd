"""Pinned release checksums for offline or rate-limited GitHub API fallback.

Generated and checked by ``python3 scripts/pin_programs.py`` (never type a checksum by hand).
When GitHub's releases API cannot be read (rate limit 403/429, API unreachable) or lists no
SHA-256 for an asset, pdfmd fetches the pinned release's fixed download URL and verifies it
against the SHA-256 recorded here.
"""

from __future__ import annotations

import platform
import re

_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")

PINS: dict[str, dict] = {
    "pandoc": {
        "repository": 'jgm/pandoc',
        "tag": '3.15',
        "version": '3.15',
        "assets": {
            ('darwin', 'aarch64'): ('pandoc-3.15-arm64-macOS.zip', '71b87dae3a842e217588afcc2a263562eed7e97c262b15793721d7a687f17903'),
            ('darwin', 'x86_64'): ('pandoc-3.15-x86_64-macOS.zip', '90e0c66d00fb4dd2333c11d26498f57093548a68e58a1d0f5ffe874dd8624ca8'),
            ('linux', 'x86_64'): ('pandoc-3.15-linux-amd64.tar.gz', 'b1b952cf00581713d9141f571b1855bc40fc766061ea97e51bba6f48efa0ddac'),
            ('linux', 'aarch64'): ('pandoc-3.15-linux-arm64.tar.gz', '715e5137b7594c243c4f5462ebae6d62d9d3f5bfa826f4ae833ade5e40a07052'),
            ('windows', 'x86_64'): ('pandoc-3.15-windows-x86_64.zip', 'e2a4ef90759932b574f4e4afcf624b7f8b9b14cbba8744e86266a9096d351247'),
            ('windows', 'aarch64'): ('pandoc-3.15-windows-x86_64.zip', 'e2a4ef90759932b574f4e4afcf624b7f8b9b14cbba8744e86266a9096d351247'),
        },
    },
    "typst": {
        "repository": 'typst/typst',
        "tag": 'v0.15.1',
        "version": '0.15.1',
        "assets": {
            ('darwin', 'aarch64'): ('typst-aarch64-apple-darwin.tar.xz', '48f62ed034aa3a7978309579ac6ca00045e2ef0da73114e8af27cfd8e74dc05a'),
            ('darwin', 'x86_64'): ('typst-x86_64-apple-darwin.tar.xz', '7f9fdd9584866245de9a79e0add8f9236fae6f40a8a45e2c4771ccc14db4e0fa'),
            ('linux', 'x86_64'): ('typst-x86_64-unknown-linux-musl.tar.xz', 'a6d077d0a95eed5a2eba715b2dae06be954f624ccbf85758a03f389ded33118c'),
            ('linux', 'aarch64'): ('typst-aarch64-unknown-linux-musl.tar.xz', '5aa8d74a3d906e60ea12a66ac2f37f8eef1b14cbad7182a745e393a10c23dcee'),
            ('windows', 'x86_64'): ('typst-x86_64-pc-windows-msvc.zip', '19ce3551153c2fe7ee9fa2f95208310c8f4d3209fedb699e0333faf8913f6736'),
            ('windows', 'aarch64'): ('typst-aarch64-pc-windows-msvc.zip', '4ab28e1b71ec3184d38d580ab797f499b6770d952b6b19167be5cea5c2662e14'),
        },
    },
    "tectonic": {
        "repository": 'tectonic-typesetting/tectonic',
        "tag": 'tectonic@0.17.0',
        "version": '0.17.0',
        "assets": {
            ('darwin', 'aarch64'): ('tectonic-0.17.0-aarch64-apple-darwin.tar.gz', 'a3f1cac7c5678f01661a92212f58480ae3b0634115d880dbc59e2953ded45667'),
            ('darwin', 'x86_64'): ('tectonic-0.17.0-x86_64-apple-darwin.tar.gz', '7c90ef5b6ddb1eb1937e4337add5237b79338e4b9676459fa91187d24d6cdf80'),
            ('linux', 'x86_64'): ('tectonic-0.17.0-x86_64-unknown-linux-musl.tar.gz', '8533d07f9ccbd7a65824b9e0459041bca34af1eb33daba48f59215593753a3b7'),
            ('linux', 'aarch64'): ('tectonic-0.17.0-aarch64-unknown-linux-musl.tar.gz', 'b10954a95404f3ab2328d2fa59a5ebab8e657f893fab096f98be8db7c0c979b8'),
            ('windows', 'x86_64'): ('tectonic-0.17.0-x86_64-pc-windows-msvc.zip', 'f61ce51f0b0ade1015b7de7ef368541c5424e9756ecbd0d7af97d6d48030845f'),
        },
    },
}


def pinned_asset(program: str, system: str | None = None,
                 machine: str | None = None) -> tuple[str, str, str, str] | None:
    """Return ``(version, filename, download_url, sha256)`` for a pinned program on this machine, or None."""
    entry = PINS.get(program)
    if not entry or not entry.get("tag"):
        return None
    system = (system or platform.system()).lower()
    machine = (machine or platform.machine()).lower()
    machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)
    found = entry.get("assets", {}).get((system, machine))
    if not found:
        return None
    name, sha256 = found
    if not isinstance(sha256, str) or not _SHA256_RE.fullmatch(sha256):
        return None
    url = f"https://github.com/{entry['repository']}/releases/download/{entry['tag']}/{name}"
    return entry["version"], name, url, sha256.lower()
