"""A file sent in pieces: a picture or a PDF of the project (`/api/raw`) and the source PDF of an excerpt, and a copy
for sharing (`/api/share`); a picture from the web (`/api/picture`), which is in memory."""

from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO
from urllib.parse import quote

# How much of a file is in memory at a time while it is sent. It bounds memory only, and changes nothing in what is sent.
PIECE_BYTES = 64 * 1024


@dataclass
class FilePart:
    """An open file, and which of its bytes are the answer."""
    file: BinaryIO
    start: int
    length: int
    size: int
    partial: bool
    mime = "application/pdf"

    @property
    def headers(self):
        headers = {"Accept-Ranges": "bytes"}
        if self.partial:
            headers["Content-Range"] = f"bytes {self.start}-{self.start + self.length - 1}/{self.size}"
        return headers

    def write_to(self, destination) -> int:
        """Send the bytes and return how many are missing: more than 0 when the file became shorter, or could not be read to its end,
        after its length was announced. An error of ``destination`` is the caller's."""
        remaining = self.length
        try:
            self.file.seek(self.start)
        except OSError:
            return remaining
        while remaining:
            try:
                piece = self.file.read(min(remaining, PIECE_BYTES))
            except OSError:
                break
            if not piece:
                break
            destination.write(piece)
            remaining -= len(piece)
        return remaining


@dataclass
class Download(FilePart):
    """A file for the browser to save. Its name is any name a folder can have: an old program reads the plain one, every other the second."""
    name: str = "download"
    mime = "application/zip"

    @property
    def headers(self):
        plain = "".join(char if " " <= char <= "~" and char not in '"\\%/' else "_" for char in self.name)
        return {"Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(self.name, safe='')}"}
