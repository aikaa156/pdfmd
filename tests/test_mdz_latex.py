"""End-to-end LaTeX `.sty` smoke tests for `.mdz` writing, isolated builds, and `--share`.

Skips cleanly when Pandoc, ``kpsewhich``, or a LaTeX engine (``pdflatex`` / ``lualatex``)
is absent. Always uses scratch ``TEXMFHOME`` and ``TEXMFVAR`` inside ``TemporaryDirectory``
so the user's real ``~/Library/texmf/`` tree is never touched.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
from pandoc_support import needs_pandoc  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
MARKER = "PDFMD-STY-SMOKE-OK-9471"
PKG_NAME = "pdfmdtestpkg"


def _latex_engine() -> str | None:
    if shutil.which("pdflatex"):
        return "pdflatex"
    if shutil.which("lualatex"):
        return "lualatex"
    return None


def _extract_pdf_text(pdf_path: Path) -> tuple[str | None, str]:
    try:
        import pypdf

        reader = pypdf.PdfReader(str(pdf_path))
        return "\n".join(page.extract_text() or "" for page in reader.pages), "pypdf"
    except Exception:  # noqa: BLE001 -- fall back to pdftotext
        pass
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        done = subprocess.run(
            [pdftotext, str(pdf_path), "-"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if done.returncode == 0:
            return done.stdout, "pdftotext"
    return None, "none"


@needs_pandoc(3, 1, 3)
class MdzLatexSmokeTests(unittest.TestCase):
    def setUp(self):
        if not shutil.which("kpsewhich"):
            self.skipTest("kpsewhich is not installed")
        version = subprocess.run(["kpsewhich", "--version"], capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=60)
        if "miktex" in version.stdout.lower():
            self.skipTest("MiKTeX does not read TEXMFHOME: a folder of one's own is registered with it, which a test does not do")
        self.engine = _latex_engine()
        if self.engine is None:
            self.skipTest("neither pdflatex nor lualatex is installed")

        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        self.home = self.root / "home"
        self.cfg = self.home / "c" / "pdfmd"
        self.cache = self.home / "k"
        self.data = self.home / "d"
        self.texmfvar = self.home / "texmfvar"
        self.personal_texmf = self.root / "personal_texmf"
        self.empty_texmf = self.root / "empty_texmf"
        self.proj = self.root / "proj"
        self.work = self.root / "work"
        for folder in (self.cfg, self.cache, self.data, self.texmfvar, self.empty_texmf, self.proj, self.work):
            folder.mkdir(parents=True, exist_ok=True)

        pkg_dir = self.personal_texmf / "tex" / "latex" / PKG_NAME
        pkg_dir.mkdir(parents=True, exist_ok=True)
        (pkg_dir / f"{PKG_NAME}.sty").write_text(
            f"% License: MIT\n"
            f"\\NeedsTeXFormat{{LaTeX2e}}\n"
            f"\\ProvidesPackage{{{PKG_NAME}}}[2026/12/28 Smoke test package]\n"
            f"\\newcommand{{\\pdfmdtestbanner}}{{{MARKER}}}\n",
            encoding="utf-8",
        )

        self.report = self.proj / "report.md"
        self.report.write_text(
            "---\n"
            "title: MDZ LaTeX Smoke\n"
            "header-includes:\n"
            f"  - \\usepackage{{{PKG_NAME}}}\n"
            "pdfmd-options:\n"
            "  bundle-packages:\n"
            f"    - {PKG_NAME}\n"
            "---\n\n"
            "Smoke banner: \\pdfmdtestbanner\n",
            encoding="utf-8",
        )

    def _env(self, texmfhome: Path) -> dict[str, str]:
        env = {
            **os.environ,
            "XDG_CONFIG_HOME": str(self.home / "c"),
            "XDG_CACHE_HOME": str(self.cache),
            "XDG_DATA_HOME": str(self.data),
            "APPDATA": str(self.home / "c"),
            "LOCALAPPDATA": str(self.data),
            "TMPDIR": str(self.home),
            "TEXMFHOME": str(texmfhome),
            "TEXMFVAR": str(self.texmfvar),
            "PDFMD_NO_PROMPT": "1",
        }
        env.pop("PDFMD_CONFIG", None)
        env.pop("TEXINPUTS", None)
        return env

    def _run(self, *args: str, cwd: Path, texmfhome: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ROOT / "pdfmd.py"), *args],
            cwd=cwd,
            env=self._env(texmfhome),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            timeout=240,
        )

    def test_write_mdz_and_isolated_build_with_negative_control(self):
        archive = self.root / "report.mdz"
        packed = self._run(str(self.report), "-o", str(archive), cwd=self.proj, texmfhome=self.personal_texmf)
        self.assertEqual(packed.returncode, 0, packed.stdout + packed.stderr)
        self.assertTrue(archive.is_file())
        with zipfile.ZipFile(archive, "r") as zf:
            names = set(zf.namelist())
        self.assertIn(f"pdfmd/tex/{PKG_NAME}.sty", names)

        # Build the packed .mdz with an EMPTY TEXMFHOME (no TEXINPUTS)
        out_pdf = self.work / "out.pdf"
        built = self._run(
            str(archive), "-o", str(out_pdf), "--pdf-engine", self.engine,
            cwd=self.work, texmfhome=self.empty_texmf,
        )
        self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
        self.assertTrue(out_pdf.is_file())

        text, extractor = _extract_pdf_text(out_pdf)
        self.assertIsNotNone(text, f"expected pypdf or pdftotext to extract PDF text (got {extractor})")
        self.assertIn(MARKER, text)

        # Negative control: building raw report.md with EMPTY TEXMFHOME must fail
        neg_pdf = self.work / "neg.pdf"
        neg = self._run(
            str(self.report), "-o", str(neg_pdf), "--pdf-engine", self.engine,
            cwd=self.proj, texmfhome=self.empty_texmf,
        )
        self.assertNotEqual(neg.returncode, 0, "expected direct build without TEXMFHOME to fail")

    def test_share_with_real_verify_shared_build(self):
        shared = self.root / "shared.mdz"
        done = self._run(
            str(self.report), "--share", str(shared), "--pdf-engine", self.engine,
            cwd=self.proj, texmfhome=self.personal_texmf,
        )
        combined = done.stdout + done.stderr
        self.assertEqual(done.returncode, 0, combined)
        self.assertNotIn("mdz-share-check-skipped", combined)
        self.assertIn("isolated build matches:", combined)
        self.assertTrue(shared.is_file())
        with zipfile.ZipFile(shared, "r") as zf:
            names = set(zf.namelist())
        self.assertIn(f"pdfmd/tex/{PKG_NAME}.sty", names)


if __name__ == "__main__":
    unittest.main()
