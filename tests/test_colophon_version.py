"""Colophon has one version on every platform: it stands in the page, and the Mac's build and the Windows project read it there."""
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "gui" / "web" / "index.html"
CSPROJ = ROOT / "gui" / "win" / "ColophonWin.csproj"
WORKFLOW = ROOT / ".github" / "workflows" / "gui-win.yml"
PAGE_LINE = re.compile(r'<meta name="colophon-version" content="([0-9]+\.[0-9]+\.[0-9]+)">')


def version():
    found = PAGE_LINE.search(PAGE.read_text(encoding="utf-8"))
    return found.group(1) if found else None


class OneVersion(unittest.TestCase):
    def test_the_page_names_one_version_of_the_colophon_family(self):
        found = PAGE_LINE.findall(PAGE.read_text(encoding="utf-8"))
        self.assertEqual(len(found), 1, "gui/web/index.html has one line with colophon-version")
        self.assertTrue(found[0].startswith("0.7."), found)

    def test_nothing_else_carries_the_number(self):
        for name in ("gui/mac/Sources/Settings/Settings.swift", "gui/mac/build.sh", "gui/mac/Resources/Info.plist", "gui/mac/Preview/Info.plist",
                     "gui/win/ColophonWin.csproj", "gui/win/installer/colophon.iss"):
            with self.subTest(name):
                self.assertNotIn(version(), (ROOT / name).read_text(encoding="utf-8"))

    @unittest.skipUnless(shutil.which("sed"), "needs sed")
    def test_the_mac_build_finds_it(self):
        line = re.search(r"^VERSION=\$\((sed .*) \.\./web/index\.html\)", (ROOT / "gui/mac/build.sh").read_text(encoding="utf-8"), re.MULTILINE)
        self.assertIsNotNone(line, "build.sh reads the version from the page")
        done = subprocess.run([*shlex.split(line[1]), str(PAGE)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(done.stdout.strip(), version(), done.stderr)

    def test_the_project_reads_that_line_from_that_file(self):
        project = CSPROJ.read_text(encoding="utf-8")
        self.assertIn(r"..\web\index.html", project)
        pattern = re.search(r"Regex\]::Match\(.*?, '(.+?)'\)\.Groups\[1\]\.Value", project)
        self.assertIsNotNone(pattern, "the project does not match a version out of the file")
        # the project's own pattern, run on the page, must find its version
        found = re.search(pattern.group(1), PAGE.read_text(encoding="utf-8"))
        self.assertIsNotNone(found, "the project's pattern finds nothing in the page")
        self.assertEqual(found.group(1), version())

    def test_the_project_has_no_version_of_its_own(self):
        project = CSPROJ.read_text(encoding="utf-8")
        for number in re.findall(r"<(?:Version|AssemblyVersion|FileVersion|InformationalVersion)>\s*([0-9][^<$]*)<", project):
            self.fail("a fixed version %r in the project: it must come from the page" % number)

    def test_the_windows_workflow_runs_when_the_version_file_changes(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("gui/web/index.html", workflow)
        self.assertIn("test_colophon_version.py", workflow)

    @unittest.skipUnless(shutil.which("dotnet"), "needs the .NET SDK to evaluate the project")
    def test_msbuild_evaluates_the_project_to_that_version(self):
        env = dict(os.environ, DOTNET_NOLOGO="1", DOTNET_CLI_TELEMETRY_OPTOUT="1")
        result = subprocess.run(
            ["dotnet", "msbuild", str(CSPROJ), "-getProperty:Version", "-nologo"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), version())


if __name__ == "__main__":
    unittest.main()
