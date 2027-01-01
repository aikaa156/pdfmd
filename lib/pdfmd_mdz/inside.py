"""What a text of an unpacked archive names: MDZip's rule for links and pictures (`links.py`, section 9.3 of its specification) on the files that lie in the
folder. The names come from the folder's own list and are compared as they are written: a Mac and Windows would also take `Images/Logo.png` for
`images/logo.png`, and no name stands for a file of the same name elsewhere. Links that leave the archive lead nowhere. Knows nothing of pdfmd."""

from __future__ import annotations

import os
from pathlib import Path

from .links import ArchiveEntrySet, HostModel, LinkContext, LinkOrigin, ResolvedLink, resolve_link

ARCHIVE = "archive.mdz"                             # the name of the archive in the model; no link can lead to it
CLOSED = LinkContext(host_location=False, outside_links=False, into_archive_links=False)
NOT_FILES = frozenset({".git", "__pycache__", "node_modules"})


class Inside:
    def __init__(self, folder: Path):
        names = []
        for place, folders, files in os.walk(folder):
            folders[:] = [name for name in folders if name not in NOT_FILES]
            names += [(Path(place) / name).relative_to(folder).as_posix() for name in files if not (Path(place) / name).is_symlink()]
        self.entries = ArchiveEntrySet(tuple(sorted(names)))
        self._host = HostModel(archives={ARCHIVE: self.entries})

    def resolve(self, link: str, origin: str) -> ResolvedLink:
        """Where ``link`` of the text ``origin`` leads: `kind` is "internal" (then `entry` and `fragment`), "url" or "unresolved"."""
        return resolve_link(link, LinkOrigin(archive=ARCHIVE, path=origin), self._host, context=CLOSED)

    def near(self, link: str, origin: str) -> str | None:
        """The file that ``link`` would name if upper and lower case were the same [5.4.1]: worth a word, never taken."""
        folded = {name.casefold(): name for name in self.entries.entries}
        other = Inside.__new__(Inside)
        other.entries = ArchiveEntrySet(tuple(folded))
        other._host = HostModel(archives={ARCHIVE: other.entries})
        found = other.resolve(link.casefold(), origin.casefold())
        return folded[found.entry] if found.kind == "internal" and found.entry in folded else None
