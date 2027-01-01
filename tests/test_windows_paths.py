"""pdfmd installed, cached and working in folders with letters that Windows' C functions read in the PC's own code page.

Pandoc hands its filters UTF-8 names, and Lua's `io.open` on Windows takes them for the code page: a person whose user name is Cyrillic has such letters in
the temporary, the cache and the program folder. On Windows the builds here are real. Elsewhere every filter gets a preamble that makes Lua's functions
behave as they do there (`WINDOWS`), so the repair (`pdfmd_lua/files.lua`) runs on any system."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[1]
LUA = ROOT / "lib" / "pdfmd_lua"
OFFICE = ROOT / "lib" / "pdfmd_office" / "office.lua"
# What a filter calls to reach a file by its name.
REACHES = re.compile(r"\b(?:io\.open|io\.lines|os\.rename|os\.remove|dofile)\b")
# Loaded by a filter with `dofile`, in its Lua state: the filter has the repair already.
MODULES = {"chem_client.lua", "csl_spacing.lua", "files.lua", "held_tex.lua", "indent_length.lua", "table_measure.lua", "typst_path.lua"}

WINDOWS = r"""if not PDFMD_TEST_WINDOWS then PDFMD_TEST_WINDOWS = true
  package.config = "\\" .. package.config:sub(2)
  local page, to, from = "%s", pandoc.text.toencoding, pandoc.text.fromencoding
  pandoc.text.toencoding = function(text, name) return to(text, name or page) end
  pandoc.text.fromencoding = function(text, name) return from(text, name or page) end
  local function named(path) local ok, name = pcall(from, path, page); return ok and name or "/no such name" end
  local info = debug.getinfo                       -- the name a script was loaded by is in the code page
  debug.getinfo = function(level, what)
    local found = info(type(level) == "number" and level + 1 or level, what)
    if found and found.source then local ok, name = pcall(to, found.source, page); if ok then found.source = name end end
    return found
  end
  local open, rename, remove, load = io.open, os.rename, os.remove, dofile
  io.open = function(path, mode) return open(named(path), mode) end
  os.rename = function(old, new) return rename(named(old), named(new)) end
  os.remove = function(path) return remove(named(path)) end
  dofile = function(path) return load(named(path)) end
end
"""

DOCUMENT = r"""---
title: Lake
author: [Ada]
pdfmd-options: {raw: all}
---

Water \ce{H2O} at \qty{25}{\celsius}, and $x^2$.

![A picture](рисунок.svg)

::: calc
a = 2
a * 3 = {ans}
:::

| a | b |
|---|---|
| 1 | 2 |

::: {.csv file="данные.csv"}
:::
"""


def with_letters() -> str:
    """A folder's name beyond ASCII that the code page can say: on Windows this PC's own (an English one has no Cyrillic, and Pandoc opens no filter there)."""
    if os.name == "nt":
        import ctypes
        try:
            "Имя".encode(f"cp{ctypes.windll.kernel32.GetACP()}")
        except (UnicodeEncodeError, LookupError):
            return "Zoë"
    return "Имя"


def parts(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist() if name.startswith("word/") and name.endswith(".xml")}


@unittest.skipUnless(shutil.which("pandoc"), "needs Pandoc")
class ForeignLetters(unittest.TestCase):
    def build(self, folder: str, target: str, page: str | None, home: str | None = None, kept: str | None = None) -> Path:
        """`target` built by a pdfmd that is installed under `folder`, with the document under `home`, the cache and the temporary folder under `kept`."""
        base = Path(self.enterContext(TemporaryDirectory(prefix="pdfmd-names-"))).resolve()
        there, project = base / folder, base / (home or folder) / "project"
        shutil.copytree(ROOT / "lib", there / "lib", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copy(ROOT / "pdfmd.py", there)
        if page and os.name != "nt":
            for script in [*(there / "lib" / "pdfmd_lua").glob("*.lua"), there / "lib" / "pdfmd_office" / "office.lua"]:
                script.write_text(WINDOWS % page + script.read_text(encoding="utf-8"), encoding="utf-8")
        project.mkdir(parents=True)
        table = "данные.csv" if page != "CP1252" and os.name != "nt" else "data.csv"      # a file whose own name the code page lacks is refused
        (project / "doc.md").write_text(DOCUMENT.replace("данные.csv", table), encoding="utf-8")
        (project / table).write_text("name,mass\nsalt,3\n", encoding="utf-8")
        (project / "рисунок.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="20" height="10"><rect width="20" height="10"/></svg>', encoding="utf-8")
        temporary, store = base / (kept or folder) / "temp", str(base / (kept or folder) / "store")
        temporary.mkdir(parents=True)
        env = {**os.environ, "TMPDIR": str(temporary), "TMP": str(temporary), "TEMP": str(temporary), "XDG_CACHE_HOME": store,
               "LOCALAPPDATA": store, "PDFMD_CONFIG": "off", "PDFMD_NO_PROMPT": "1", "PYTHONIOENCODING": "utf-8"}
        done = subprocess.run([sys.executable, str(there / "pdfmd.py"), "doc.md", "--to", target], cwd=project, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
        self.said = done.stdout + done.stderr
        self.assertEqual(done.returncode, 0, self.said)
        strange = [str(path.relative_to(base)) for path in base.rglob("*") if re.search("[ÐÑРСÃ][\u0080-\u00bf\u0400-\u045f]", path.name)]
        self.assertEqual(strange, [], "a file under a name that was read in the wrong code page")
        return project / f"doc.{target}"

    def test_letters_of_the_code_page(self):
        plain = parts(self.build("plain", "docx", None, home="Имя"))
        self.assertEqual(parts(self.build(with_letters(), "docx", "CP1251")), plain)
        self.assertNotIn("could not be loaded", self.said)
        document = plain["word/document.xml"].decode("utf-8")
        for piece in ("<pic:pic", "<w:tbl>", "salt", "°C", "6"):              # the picture, the table read from a file, the units, the calculation
            self.assertIn(piece, document)

    def test_only_the_temporary_folder_and_the_cache(self):
        plain = parts(self.build("plain", "docx", None))
        for page in ("CP1251", "CP1252"):                       # letters that the code page has, and has not
            with self.subTest(page=page):
                self.assertEqual(parts(self.build("plain", "docx", page, kept="Имя")), plain)

    def test_letters_outside_the_code_page(self):
        plain = parts(self.build("plain", "docx", None))
        if os.name == "nt":
            self.skipTest("Pandoc opens no filter in a folder outside the code page")
        self.assertEqual(parts(self.build("Имя", "docx", "CP1252", home="plain")), plain)

    def test_other_outputs(self):
        for target in ("html", "txt", "epub"):
            with self.subTest(target=target):
                plain = self.build("plain", target, None, home="Имя")
                there = self.build(with_letters(), target, "CP1251")
                if target != "epub":
                    self.assertEqual(there.read_text(encoding="utf-8"), plain.read_text(encoding="utf-8"))


@unittest.skipUnless(shutil.which("pandoc"), "needs Pandoc")
class Names(unittest.TestCase):
    """The four functions by themselves."""

    def lua(self, page: str, code: str) -> None:
        with TemporaryDirectory(prefix="pdfmd-names-") as folder:
            base = Path(folder).resolve() / "Имя"
            base.mkdir()
            script = Path(folder) / "try.lua"
            script.write_text(("" if os.name == "nt" else WINDOWS % page) + f"dofile([[{LUA / 'files.lua'}]])\nlocal base = [[{base}/]]\n" + code, encoding="utf-8")
            done = subprocess.run(["pandoc", "lua", str(script)], capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertEqual(sorted(path.name for path in base.iterdir()), ["b.txt"])
            self.assertEqual((base / "b.txt").read_text(encoding="utf-8"), "onetwo")

    WORK = r"""
local file = assert(io.open(base .. "a.txt", "w")); file:write("one"); file:close()
file = assert(io.open(base .. "a.txt", "a")); file:write("two"); file:close()
file = assert(io.open(base .. "a.txt")); assert(file:read("a") == "onetwo"); file:close()      -- Windows renames no open file
assert(os.rename(base .. "a.txt", base .. "b.txt"))
assert(io.open(base .. "a.txt") == nil)
file = assert(io.open(base .. "c.lua", "w")); file:write("return 7"); file:close()
assert(dofile(base .. "c.lua") == 7)
assert(os.remove(base .. "c.lua"))
assert(not os.remove(base .. "c.lua"))
assert(not io.open(base .. "none/x.txt", "w"))
"""

    @unittest.skipIf(os.name == "nt", "the code page is the PC's own")
    def test_letters_the_code_page_has(self):
        self.lua("CP1251", self.WORK + r"""
local file = assert(io.open(base .. "ё.txt", "w")); file:close()
assert(os.remove(base .. "ё.txt"))
""")

    def test_letters_the_code_page_lacks(self):
        self.lua("CP1252", self.WORK)

    @unittest.skipIf(os.name == "nt", "the code page is the PC's own")
    def test_a_name_that_cannot_be_said_is_refused_and_named(self):
        self.lua("CP1252", self.WORK + r"""
local file, reason = io.open(base .. "ё.txt", "w")
assert(file == nil and reason:find("ё.txt", 1, true), reason)
""")


class EveryFilter(unittest.TestCase):
    def test_a_filter_that_reaches_files_loads_the_repair_first(self):
        for script in [*sorted(LUA.glob("*.lua")), OFFICE]:
            code = [line for line in re.sub(r"--\[\[.*?\]\]", "", script.read_text(encoding="utf-8"), flags=re.S).splitlines() if line.strip() and not line.lstrip().startswith("--")]
            if script.name in MODULES or not any(REACHES.search(line) for line in code):
                continue
            with self.subTest(filter=script.name):
                self.assertIn('dofile("files.lua")', code[0])


if __name__ == "__main__":
    unittest.main()
