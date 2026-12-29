"""Quarto HTML dispatch does not depend on a standalone Pandoc executable."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401
from env_support import hidden_tools  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipIf(os.name == "nt", "the stand-in uses a POSIX launcher")
class QuartoWithoutPandoc(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.folder = Path(self.scratch.name)
        self.bin = self.folder / "bin"
        self.bin.mkdir()
        self.env = {**os.environ, **hidden_tools(self.bin), "PATH": str(self.bin),
                    "XDG_CONFIG_HOME": str(self.folder / "config"), "XDG_CACHE_HOME": str(self.folder / "cache"),
                    "XDG_DATA_HOME": str(self.folder / "data"), "PDFMD_CONFIG": "", "PDFMD_NO_PROMPT": "1"}
        self.env["LOCALAPPDATA"] = self.env["XDG_CACHE_HOME"]
        (self.folder / "analysis.qmd").write_text("---\ntitle: Analysis\n---\n\nHello.\n", encoding="utf-8")

    def run_pdfmd(self, *arguments):
        return subprocess.run([sys.executable, str(ROOT / "scripts" / "pdfmd"), *arguments, "--no-stamp", "--no-backup"],
                              cwd=self.folder, env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8")

    def test_explicit_and_implied_html_render_with_quarto_alone(self):
        tool = self.bin / "quarto"
        tool.write_text(f"#!{sys.executable}\n" +
                        "import sys\nfrom pathlib import Path\n"
                        "assert sys.argv[1:3] == ['render', 'analysis.qmd']\n"
                        "assert sys.argv[sys.argv.index('--to')+1] == 'html'\n"
                        "Path(sys.argv[sys.argv.index('-o')+1]).write_text('<p>Quarto result</p>')\n", encoding="utf-8")
        tool.chmod(0o755)
        for arguments in (("--to", "html", "-o", "explicit.html"), ("-o", "implied.html")):
            with self.subTest(arguments=arguments):
                done = self.run_pdfmd("analysis.qmd", *arguments)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual((self.folder / arguments[-1]).read_text(encoding="utf-8"), "<p>Quarto result</p>")
                self.assertIn("quarto", done.stdout)

    def test_hidden_content_filters_reach_quartos_pandoc(self):
        tool = self.bin / "quarto"
        tool.write_text(f"#!{sys.executable}\n" +
                        "import sys\nfrom pathlib import Path\n"
                        "filters = [sys.argv[i+1] for i, word in enumerate(sys.argv) if word == '--lua-filter']\n"
                        "assert Path(filters[0]).name == 'hidden_mark.lua'\n"
                        "assert Path(filters[-1]).name == 'hidden.lua'\n"
                        "Path(sys.argv[sys.argv.index('-o')+1]).write_text('<p>Visible</p>')\n", encoding="utf-8")
        tool.chmod(0o755)
        done = self.run_pdfmd("analysis.qmd", "--to", "html")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_quarto_receives_the_prepared_heading_and_its_writer_token(self):
        source = self.folder / "analysis.qmd"
        text = ("---\ntitle: Analysis\n---\n\n"
                "## Public [Secret]{.hide} {#public-secret}\n\n"
                "## Other [Secret]{.hide} {.plain pdfmd-authored-heading-id=1}\n")
        source.write_text(text, encoding="utf-8")
        tool = self.bin / "quarto"
        tool.write_text(f"#!{sys.executable}\n" +
                        "import sys\nfrom pathlib import Path\n"
                        "body = Path(sys.argv[2]).read_text(encoding='utf-8')\n"
                        "token = next(arg.split('=')[1] for arg in sys.argv if arg.startswith('pdfmd-authored-heading-token='))\n"
                        "assert token != '1' and '{#public-secret pdfmd-authored-heading-id=' + token + '}' in body\n"
                        "assert 'pdfmd-authored-heading-id=1}' not in body\n"
                        "Path(sys.argv[sys.argv.index('-o')+1]).write_text('<p>Visible</p>', encoding='utf-8')\n",
                        encoding="utf-8")
        tool.chmod(0o755)
        done = self.run_pdfmd(source.name, "-o", "out.html")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(source.read_text(encoding="utf-8"), text)

    def test_quarto_build_records_respect_front_matter_and_the_cli(self):
        self.env["PDFMD_BUILD_LOG"] = ""
        tool = self.bin / "quarto"
        tool.write_text(f"#!{sys.executable}\n" +
                        "import sys\nfrom pathlib import Path\n"
                        "if '--version' in sys.argv:\n    print('1.0')\n    sys.exit(0)\n"
                        "Path(sys.argv[sys.argv.index('-o')+1]).write_text('<p>Quarto result</p>', encoding='utf-8')\n",
                        encoding="utf-8")
        tool.chmod(0o755)
        (self.folder / "analysis.qmd").write_text(
            "---\ntitle: Analysis\npdfmd-options: {build-log: off}\n---\n\nHello.\n", encoding="utf-8")
        records = self.folder / "cache" / "pdfmd" / "builds"
        done = self.run_pdfmd("analysis.qmd", "--to", "html")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue((self.folder / "analysis.html").is_file())
        self.assertEqual(list(records.rglob("*.log")), [])
        done = self.run_pdfmd("analysis.qmd", "--to", "html", "--build-log", "on")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(len(list(records.rglob("*.log"))), 1)

    def test_missing_quarto_names_quarto(self):
        done = self.run_pdfmd("analysis.qmd", "--to", "html")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("Quarto was not found", done.stdout + done.stderr)
        self.assertNotIn("Pandoc was not found", done.stdout + done.stderr)

    def test_a_failed_quarto_render_records_the_engine_that_ran(self):
        tool = self.bin / "quarto"
        tool.write_text(f"#!{sys.executable}\n" +
                        "import sys\n"
                        "if '--version' in sys.argv:\n    print('1.0')\n    sys.exit(0)\n"
                        "print('Synthetic render error', file=sys.stderr)\n"
                        "sys.exit(2)\n", encoding="utf-8")
        tool.chmod(0o755)
        done = self.run_pdfmd("analysis.qmd", "--to", "html", "--build-log", "failed")
        self.assertNotEqual(done.returncode, 0, done.stdout + done.stderr)
        record, = (self.folder / "cache" / "pdfmd" / "builds").rglob("*-failed.log")
        text = record.read_text(encoding="utf-8")
        self.assertIn("engines:   quarto: 1.0", text)
        self.assertIn("Synthetic render error", text)

    def test_non_quarto_html_still_requires_pandoc(self):
        (self.folder / "document.md").write_text("Hello.\n", encoding="utf-8")
        done = self.run_pdfmd("document.md", "--to", "html")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("Pandoc was not found", done.stdout + done.stderr)

    def test_pdf_records_the_actual_tex_banner_and_a_retained_log(self):
        tool = self.bin / "quarto"
        tool.write_text(f"#!{sys.executable}\n" +
                        "import sys\nfrom pathlib import Path\n"
                        "if '--version' in sys.argv:\n    print('1.0')\n    sys.exit(0)\n"
                        "print('  This is pdfTeX, Version 1 (TeX Live 2026)')\n"
                        "Path('analysis.log').write_text('Package: sample 2026/01/01 v1.2 Sample\\n')\n"
                        "Path('analysis.pdf').write_bytes(b'%PDF-sample')\n", encoding="utf-8")
        tool.chmod(0o755)
        done = self.run_pdfmd("analysis.qmd", "--build-log", "on")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        record, = (self.folder / "cache" / "pdfmd" / "builds").rglob("*.log")
        text = record.read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^CMD  .*\bquarto['\"]? render")
        self.assertIn("TeX Live year: 2026", text)
        self.assertIn("LaTeX package: sample 2026/01/01 v1.2", text)


# Like Quarto: the intermediates take the input's name (`my-doc.tex` for `my doc.qmd`), are written over and then deleted.
QUARTO = """
import os, re, sys, time
from pathlib import Path
from urllib.parse import quote
if '--version' in sys.argv:
    print('1.0'); sys.exit(0)
mode = os.environ.get('QUARTO_MODE', '')
source, output = Path(sys.argv[2]), Path(sys.argv[sys.argv.index('-o') + 1])
text = source.read_text()
tex = re.sub('[ ()&]', '-', source.stem)
made = [Path(tex + end) for end in ('.tex', '.log', '.aux')]
folder = Path(source.stem + '_files')
if output.suffix == '.pdf':
    for path in made:
        path.write_text('quarto ' + text)
    folder.mkdir(exist_ok=True)
if mode == 'wait':
    Path(os.environ['QUARTO_PID']).write_text(str(os.getpid()))
    time.sleep(60)
if mode == 'fail':
    print('no such filter', file=sys.stderr); sys.exit(1)
if output.suffix == '.pdf':
    data = b'%PDF-1.4 quarto'
    for path in made[0 if 'keep-tex: true' not in text else 1:]:
        path.unlink()
    folder.rmdir()
else:
    (folder / 'libs').mkdir(parents=True, exist_ok=True)
    (folder / 'libs' / 'a.css').write_text('p {}')
    data = f'<link href="{quote(folder.name)}/libs/a.css">'.encode()
if mode == 'project':
    Path('_out').mkdir(exist_ok=True)
    output.unlink(missing_ok=True)
    output = Path('_out') / output.name
if mode != 'nothing':
    output.write_bytes(data)
    print(f'\\nOutput created: {output}\\n', file=sys.stderr)
"""


@unittest.skipIf(os.name == "nt", "the stand-in uses a POSIX launcher")
class FilesBesideTheDocument(unittest.TestCase):
    def setUp(self):
        QuartoWithoutPandoc.setUp(self)
        tool = self.bin / "quarto"
        tool.write_text(f"#!{sys.executable}\n{QUARTO}", encoding="utf-8")
        tool.chmod(0o755)
        self.src = self.folder / "src"
        self.src.mkdir()
        self.write("---\ntitle: T\n---\n\nHello.\n")

    def write(self, text):
        (self.src / "my doc.qmd").write_text(text, encoding="utf-8")

    def build(self, *arguments, mode=""):
        done = subprocess.run([sys.executable, str(ROOT / "scripts" / "pdfmd"), "my doc.qmd", *arguments, "--no-stamp", "--no-backup"],
                              cwd=self.src, env={**self.env, "QUARTO_MODE": mode}, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8")
        done.said = done.stdout + done.stderr
        return done

    def names(self):
        return sorted(path.name for path in self.src.iterdir() if path.name != ".backups")      # the stand-in's PDFs are no real ones: copies are kept

    def test_a_persons_files_with_the_names_of_intermediates_survive(self):
        for name in ("my-doc.tex", "my-doc.log", "my doc.typ"):
            with self.subTest(name=name):
                own = self.src / name
                own.write_text("mine", encoding="utf-8")
                for arguments in ((), ("-o", "other.pdf"), ("-o", "../out/x.pdf")):
                    done = self.build(*arguments)
                    self.assertEqual(done.returncode, 0, done.said)
                    self.assertEqual(own.read_text(encoding="utf-8"), "mine")
                self.assertEqual(self.names(), sorted(["my doc.pdf", "my doc.qmd", "other.pdf", name]))
                own.unlink()

    def test_a_tex_file_the_document_asks_for_is_quartos_own(self):
        self.write("---\nkeep-tex: true\n---\n\nOne.\n")
        self.assertEqual(self.build().returncode, 0)
        self.write("---\nkeep-tex: true\n---\n\nTwo.\n")
        (self.src / "my-doc.log").write_text("mine", encoding="utf-8")
        self.assertEqual(self.build().returncode, 0)
        self.assertIn("Two.", (self.src / "my-doc.tex").read_text(encoding="utf-8"))
        self.assertEqual((self.src / "my-doc.log").read_text(encoding="utf-8"), "mine")
        self.assertEqual(self.names(), ["my doc.pdf", "my doc.qmd", "my-doc.log", "my-doc.tex"])

    def test_html_elsewhere_brings_its_folder(self):
        for own in (False, True):
            with self.subTest(own=own):
                if own:
                    (self.src / "my doc.html").write_text("mine", encoding="utf-8")
                before = self.names()
                for _ in range(2):
                    done = self.build("--to", "html", "-o", "../out/page.html")
                    self.assertEqual(done.returncode, 0, done.said)
                self.assertEqual((self.folder / "out" / "page.html").read_text(encoding="utf-8"), '<link href="my%20doc_files/libs/a.css">')
                self.assertTrue((self.folder / "out" / "my doc_files" / "libs" / "a.css").is_file())
                if own:
                    self.assertEqual(self.names(), before)
                    self.assertEqual((self.src / "my doc.html").read_text(encoding="utf-8"), "mine")

    def test_the_result_in_a_projects_output_folder_is_found(self):
        out = self.folder / "out"
        out.mkdir()
        for own in (False, True):
            with self.subTest(own=own):
                if own:
                    (self.src / "my-doc.tex").write_text("mine", encoding="utf-8")
                (out / "x.pdf").write_bytes(b"%PDF-old")
                done = self.build("-o", "../out/x.pdf", mode="project")
                self.assertEqual(done.returncode, 0, done.said)
                self.assertEqual((out / "x.pdf").read_bytes(), b"%PDF-1.4 quarto")
                self.assertFalse([name for name in (*self.names(), *os.listdir(self.src / "_out")) if name.startswith("pdfmd-render-")])

    def test_a_run_without_a_result_is_no_success(self):
        done = self.build("-o", "../out/x.pdf", mode="nothing")
        self.assertNotEqual(done.returncode, 0, done.said)
        self.assertIn("there is no x.pdf where it was asked for", done.said)

    def test_a_failed_run_leaves_nothing(self):
        (self.src / "my-doc.tex").write_text("mine", encoding="utf-8")
        done = self.build(mode="fail")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("no such filter", done.said)
        self.assertEqual(self.names(), ["my doc.qmd", "my-doc.tex"])

    def test_an_interrupted_run_ends_quarto_and_leaves_nothing(self):
        (self.src / "my-doc.tex").write_text("mine", encoding="utf-8")
        # Tests that run under `nohup` or in the background ignore these signals, and a child would inherit that.
        for number, usual in ((signal.SIGINT, signal.default_int_handler), (signal.SIGTERM, signal.SIG_DFL), (signal.SIGHUP, signal.SIG_DFL)):
            self.addCleanup(signal.signal, number, signal.signal(number, usual))
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=number.name):
                noted = self.folder / f"pid-{number.name}"
                process = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "pdfmd"), "my doc.qmd", "--no-stamp", "--no-backup"], cwd=self.src,
                                           env={**self.env, "QUARTO_MODE": "wait", "QUARTO_PID": str(noted)}, stdin=subprocess.DEVNULL,
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                try:
                    end = time.monotonic() + 40
                    while not (noted.is_file() and noted.read_text(encoding="utf-8")) and process.poll() is None and time.monotonic() < end:
                        time.sleep(0.05)
                    process.send_signal(number)
                    said = process.communicate(timeout=30)[0].decode("utf-8", "replace")
                finally:
                    process.kill()
                self.assertNotEqual(process.returncode, 0, said)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(noted.read_text(encoding="utf-8")), 0)
                self.assertEqual(self.names(), ["my doc.qmd", "my-doc.tex"], said)
                self.assertEqual((self.src / "my-doc.tex").read_text(encoding="utf-8"), "mine")

