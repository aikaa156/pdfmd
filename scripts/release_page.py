#!/usr/bin/env python3
"""The page of a release under GitHub's Releases: what to download, how to start it, and the SHA-256 of each file.

    python3 scripts/release_page.py VERSION FILE...    prints the page (Markdown)
    python3 scripts/release_page.py --how VERSION      prints how `gh release create` is to make it

publish.yml runs both after the upload to PyPI. A candidate (4.0.0rc1) is marked as one and never becomes "latest". 4.0.0 stays a draft: that
Release gets the project's DOI, so the author publishes it by hand (docs/design/install.md, "Zenodo DOI at 4.0")."""

import argparse
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOME = "https://github.com/aliperdehan/pdfmd"
SETUP = re.compile(r"ColophonSetup-([0-9][0-9.]*)\.exe")


def how(version: str) -> str:
    if version == "4.0.0":
        return "--draft"
    return "--latest" if re.fullmatch(r"[0-9]+(\.[0-9]+)*", version) else "--prerelease"


def page(version: str, files: list) -> str:
    setup = next((path for path in files if SETUP.fullmatch(path.name)), None)
    if setup is None:
        raise SystemExit("release_page: no ColophonSetup-VERSION.exe among the files")
    sums = "\n".join(f"| `{path.name}` | `{hashlib.sha256(path.read_bytes()).hexdigest()}` |" for path in files)
    return f"""Colophon {SETUP.fullmatch(setup.name)[1]} is a window for writing Markdown and making PDF, Word and other files from it. \
pdfmd {version}, the program that makes them, is inside.

## Windows

For 64-bit Windows 10 (1809 or later) and Windows 11. It needs no administrator and no Python.

1. Download `{setup.name}` below and start it.
2. It is not signed yet, so Windows may say that it protected your PC. If you downloaded the file from this page, choose **More info**, then **Run anyway**.
3. Colophon opens by itself and offers the other programs it can use, such as Pandoc. You choose which ones.

To update, start the newer installer. To remove it, use Windows Settings, Apps.

## pdfmd without the window

`pip install pdfmd-cli`, or [another way]({HOME}#quick-start) for your system.

## What is new

[The changelog]({HOME}/blob/v{version}/CHANGELOG.md) lists every change.

## Checksums

| File | SHA-256 |
|---|---|
{sums}
"""


def main(arguments=None) -> int:
    parser = argparse.ArgumentParser(description="The page of a release under GitHub's Releases.")
    parser.add_argument("--how", action="store_true", help="print the word for `gh release create` instead")
    parser.add_argument("version")
    parser.add_argument("files", nargs="*", type=Path)
    args = parser.parse_args(arguments)
    sys.stdout.write(how(args.version) + "\n" if args.how else page(args.version, args.files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
