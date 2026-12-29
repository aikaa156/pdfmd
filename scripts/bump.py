#!/usr/bin/env python3
"""Raise the version numbers for the change that lies in the working tree, and start its changelog entry.

    python3 scripts/bump.py                      say what would be done, change nothing
    python3 scripts/bump.py --write [--entry FILE]

Each number stands in one place: pdfmd's in pdfmd.py (`PDFMD_VERSION`), Colophon's in the page (gui/web/index.html, `colophon-version`), from which
the Mac's build.sh and the Windows project read it. Which of them rises follows from the changed files (AGENTS.md, "Versions and attribution"):

    code of pdfmd                       pdfmd's patch number; Colophon's too when the change touches it
    gui/ only                           a letter under pdfmd's number, and Colophon's patch number
    tests, checks, workflows, scripts   a letter
    documentation only                  nothing, and no entry

`--pdfmd X.Y.Z` and `--colophon X.Y.Z` name a number themselves, for a new minor version (the author's to say).
"""
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
NUMBER = r"[0-9]+\.[0-9]+\.[0-9]+"
PDFMD = ("pdfmd.py", re.compile(rf'^(PDFMD_VERSION = ")({NUMBER})(")', re.MULTILINE))
COLOPHON = ("gui/web/index.html", re.compile(rf'(<meta name="colophon-version" content=")({NUMBER})(">)'))
HEADING = re.compile(rf"^## v({NUMBER})([a-z]*)(?= |$)", re.MULTILINE)
DOCS = ("docs/", "LICENSE", "CITATION.cff")
UNSHIPPED = ("tests/", ".github/", "docker/", "Formula/", "bucket/", "vscode/", "gui/mac/Sources/Checks/", "gui/win/Sources/Checks/", "gui/web/js/selftest.js",
             ".gitignore")


def git(root, *arguments):
    return subprocess.run(["git", *arguments], cwd=root, check=True, capture_output=True, encoding="utf-8").stdout


def changed(root):
    """Every path that differs from the last commit, new files and both names of a moved one included."""
    paths, fields = [], iter(git(root, "status", "--porcelain", "-z", "--untracked-files=all").split("\0"))
    for field in fields:
        if field:
            paths.append(field[3:])
            if "R" in field[:2] or "C" in field[:2]:
                paths.append(next(fields))
    return paths


def kind(path):
    if path.endswith(".md") or path.startswith(DOCS):
        return "docs"
    if path.startswith(UNSHIPPED) or path.startswith("scripts/") and path != "scripts/pdfmd":
        return "unshipped"
    return "colophon" if path.startswith("gui/") else "code"


def read(root, place):
    name, pattern = place
    found = pattern.findall((root / name).read_text(encoding="utf-8"))
    if len(found) != 1:
        raise SystemExit(f"bump: {name} names {len(found)} versions, not one")
    return found[0][1]


def write(root, place, number):
    name, pattern = place
    with open(root / name, encoding="utf-8", newline="") as file:
        text = file.read()
    with open(root / name, "w", encoding="utf-8", newline="") as file:
        file.write(pattern.sub(lambda m: m[1] + number + m[3], text))


def patch(number):
    major, minor, last = number.split(".")
    return f"{major}.{minor}.{int(last) + 1}"


def next_letter(letters):
    """a, b ... z, aa, ab ..."""
    if not letters.strip("z"):
        return "a" * (len(letters) + 1)
    head, last = letters[:-1], letters[-1]
    return next_letter(head) + "a" if last == "z" else head + chr(ord(last) + 1)


def plan(root, pdfmd=None, colophon=None):
    """(pdfmd's number, its letter, Colophon's number or None), or None when the change gets no version."""
    kinds = {kind(path) for path in changed(root)} - {"docs"}
    if not kinds and not (pdfmd or colophon):
        return None
    now = read(root, PDFMD)
    raised = colophon or (patch(read(root, COLOPHON)) if "colophon" in kinds else None)
    if pdfmd or "code" in kinds:
        return pdfmd or patch(now), "", raised
    top = HEADING.search((root / "CHANGELOG.md").read_text(encoding="utf-8"))
    if not top or top[1] != now:
        raise SystemExit(f"bump: the changelog's newest entry is not one of {now}")
    return now, next_letter(top[2]), raised


def start_entry(root, version, colophon, parent, words):
    path = root / "CHANGELOG.md"
    text = path.read_text(encoding="utf-8")
    top = HEADING.search(text)
    if not top:
        raise SystemExit("bump: CHANGELOG.md has no entry to stand above")
    heading = f"## v{version} — {date.today()}" + (f" — Colophon {colophon}" if colophon else "")
    entry = f"{heading}\n\nPre-edit state: commit `{parent}`.\n\n" + (words.strip() + "\n\n" if words.strip() else "")
    path.write_text(text[:top.start()] + entry + text[top.start():], encoding="utf-8")


def main(arguments=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write", action="store_true", help="change the files (without it: only say what would be done)")
    parser.add_argument("--entry", metavar="FILE", help="the words of the changelog entry")
    parser.add_argument("--pdfmd", metavar="X.Y.Z", help="pdfmd's next number, instead of one patch more")
    parser.add_argument("--colophon", metavar="X.Y.Z", help="Colophon's next number, instead of one patch more")
    args = parser.parse_args(arguments)
    for number in (args.pdfmd, args.colophon):
        if number is not None and not re.fullmatch(NUMBER, number):
            parser.error(f"{number} is no version (X.Y.Z)")
    parent = git(root, "rev-parse", "--short=8", "HEAD").strip()
    before = git(root, "show", "HEAD:CHANGELOG.md").count("\n## v")
    if (root / "CHANGELOG.md").read_text(encoding="utf-8").count("\n## v") > before:
        raise SystemExit("bump: the changelog has a new entry already; nothing is changed")
    words = Path(args.entry).read_text(encoding="utf-8") if args.entry else ""
    planned = plan(root, args.pdfmd, args.colophon)
    if planned is None:
        print("documentation only, or no change: no version, no entry")
        return 0
    number, letter, colophon = planned
    if args.write:
        write(root, PDFMD, number)
        if colophon:
            write(root, COLOPHON, colophon)
        start_entry(root, number + letter, colophon, parent, words)
    print(f"v{number}{letter}" + (f" (Colophon {colophon})" if colophon else "") + ("" if args.write else "  (nothing changed: --write does it)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
