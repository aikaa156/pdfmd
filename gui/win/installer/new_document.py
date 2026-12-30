"""Make the blank document copied by Explorer with the same pdfmd that goes into Setup."""

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pdfmd  # noqa: F401  (binds pdfmd_base.core)
from pdfmd_config import ISOLATED
from pdfmd_mdz.writer import write_mdz


if __name__ == "__main__":
    ISOLATED.set(True)
    with TemporaryDirectory() as folder:
        source = Path(folder) / "untitled.md"
        source.touch()
        os.utime(source, (0, 0))  # pdfmd uses the neutral ZIP date for dates before 1980
        write_mdz(source, Path(sys.argv[1]), parts=[], metadata_files=[], skip_toc=True)
