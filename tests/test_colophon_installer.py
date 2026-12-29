"""Colophon's installer for Windows (gui/win/installer): what goes in, and that it offers itself without taking a file type over. The installer itself is built and tried
on Windows by .github/workflows/gui-win.yml."""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "gui/win/installer"
SCRIPT = (HERE / "colophon.iss").read_text(encoding="utf-8")
BUILD = (HERE / "build.ps1").read_text(encoding="utf-8")


def section(name: str) -> str:
    return re.search(rf"^\[{name}\]\n(.*?)(?=^\[|\Z)", SCRIPT, re.MULTILINE | re.DOTALL)[1]


class Installer(unittest.TestCase):
    def test_every_part_has_a_checksum_or_microsofts_signature(self):
        parts = json.loads((HERE / "parts.json").read_text(encoding="utf-8"))
        self.assertEqual({name for name in parts if name != "about"}, {"python", "pypdf", "webview2"})
        for name in ("python", "pypdf"):
            self.assertRegex(parts[name]["sha256"], r"\A[0-9a-f]{64}\Z")
            self.assertIn(parts[name]["version"], parts[name]["url"])
        self.assertIn("Get-AuthenticodeSignature", BUILD)
        self.assertEqual(BUILD.count("Invoke-WebRequest"), 2, "a new download needs a checksum or a signature")

    def test_the_programs_that_colophon_offers_are_not_inside(self):
        for name in ("pandoc", "typst", "tectonic"):
            self.assertNotIn(name + ".exe", (SCRIPT + BUILD).casefold())

    def test_the_page_and_the_registry_name_the_same_types(self):
        tasks = dict(re.findall(r'^Name: "([a-z\\]+)"; Description: "([^"]+)"', section("Tasks"), re.MULTILINE))
        rows = re.findall(r'^#expr Task = "([^"]+)", Ext = "([^"]+)", What = "[^"]+", Icon = "([^"]+)", OpenWith$', section("Registry"), re.MULTILINE)
        self.assertEqual(len(rows), section("Registry").count("#expr"))
        used = {task for task, _, _ in rows}
        self.assertEqual(used - set(tasks), set())
        self.assertEqual({task for task in tasks if "\\" in task} - used, set(), "a tick that does nothing")
        for task in used - {"pdf"}:
            with self.subTest(task):
                self.assertIn(task.split("\\")[0], tasks)
                ending = tasks[task].split()[0]
                self.assertIn(ending.lstrip("."), [ext for name, ext, _ in rows if name == task])
        endings = [ext for _, ext, _ in rows]
        self.assertEqual(len(endings), len(set(endings)))
        types = json.loads((ROOT / "gui/web/fileicons.json").read_text(encoding="utf-8"))["types"]
        for _, ext, icon in rows:
            self.assertIn(ext, types[icon]["endings"])
            self.assertEqual((ROOT / f"gui/win/Resources/filetypes/{icon}.ico").read_bytes()[:4], b"\0\0\1\0")
        known = {ending for kind in types.values() for ending in kind["endings"]}
        self.assertEqual(set(endings) - known, set(), "a type that Colophon has no sign for")
        self.assertEqual(known - set(endings), {"bak", "html5"}, "a type that is offered nowhere")

    def test_it_takes_no_type_over(self):
        self.assertNotIn("UserChoice", SCRIPT)
        for line in section("Registry").splitlines():
            if r"Software\Classes\.{#Ext}" in line:
                self.assertIn(r".{#Ext}\OpenWithProgids", line)
        self.assertEqual(re.findall(r"RegWriteStringValue\((.*)\);", SCRIPT), [r"HKCU, 'Software\Classes\.mdz', '', 'Colophon.File.mdz'"])

    def test_it_is_for_one_person_and_asks_for_no_folder(self):
        setup = section("Setup")
        for line in ("PrivilegesRequired=lowest", "DisableDirPage=yes", "DisableFinishedPage=yes", r"DefaultDirName={autopf}\Colophon"):
            self.assertIn("\n" + line + "\n", setup)
        self.assertNotIn("HKLM;", SCRIPT)
        self.assertNotIn("postinstall", section("Run"))

    def test_it_sees_an_open_colophon(self):
        name = re.search(r"^AppMutex=(\w+)$", SCRIPT, re.MULTILINE)[1]
        self.assertIn(f'new Mutex(false, "{name}")', (ROOT / "gui/win/App.xaml.cs").read_text(encoding="utf-8"))

    def test_the_folder_of_the_python_is_the_one_colophon_looks_in(self):
        self.assertIn('Join-Path $stage "python"', BUILD)
        self.assertIn('Path.Combine(folder, "python", "python.exe")', (ROOT / "gui/win/Sources/App/Pdfmd.cs").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
