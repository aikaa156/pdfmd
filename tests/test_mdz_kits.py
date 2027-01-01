"""A kit that goes along in a copy for sharing (`lib/pdfmd_mdz/kits.py`, docs/design/mdz.md, "A kit goes along")."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import isolation_support  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pdfmd  # noqa: E402,F401
from pdfmd_mdz import FOREIGN, HELD, container, kits, manifest, share, trust, workspace, writer  # noqa: E402

FILTER = "function Str(el) if el.text == 'plain' then return pandoc.Str('%s') end end\n"
GIT = shutil.which("git")


class KitBase(unittest.TestCase):
    """Two people: the sender, whose kit is one folder of a repository, and a reader, whose kits are in ``self.theirs``."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        self.repository = self.root / "sender" / "dev" / "repository"
        self.kit = self.repository / "template"
        self.theirs = self.root / "reader" / "kits"
        self.theirs.mkdir(parents=True)
        for name, text in {"LICENSE": "Free.\n", "NOTICE.md": "logo.png is not free.\n", "LICENSES/CC.txt": "CC\n", "private.txt": "no part of the kit\n"}.items():
            self.write(self.repository / name, text)
        self.make_kit(self.kit, "demo", "1.0", "SENT")
        self.report = self.write(self.root / "sender" / "work" / "course" / "report" / "report.md", "---\npdfmd-options: {kit: demo}\n---\n\nplain words\n")
        self.person("sender", self.kit)

    def write(self, path: Path, text: str) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def make_kit(self, folder: Path, name: str, version: str, word: str) -> Path:
        self.write(folder / f"{name}.kit", f"kit-format: 1\nname: {name}\nversion: {version}\nlua: [{name}.lua]\ndefaults: metadata.yaml\nlatex: ['\\input{{extra}}']\n")
        self.write(folder / f"{name}.lua", FILTER % word)
        self.write(folder / "metadata.yaml", "lang: de\nheader-note: notes.txt\n")
        for other in ("notes.txt", "logo.png", "extra.tex", "CLAUDE.md", ".hidden", "start.cmd"):
            self.write(folder / other, other + "\n")
        return folder

    def commit(self, *more: str) -> None:
        run = ["git", "-c", "user.name=A", "-c", "user.email=a@example.org", "-c", "commit.gpgsign=false", "-C", str(self.repository)]
        for words in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "all"]):
            subprocess.run([*run, *words], check=True, capture_output=True)

    def person(self, name: str, *places: Path, **options) -> dict:
        """This process as that person's, with these folders in `kits:`."""
        home = self.root / name
        self.write(home / "cfg" / "pdfmd" / "config.yaml", json.dumps({"kits": [str(place) for place in places], "options": options}))
        env = {key: value for key, value in os.environ.items() if key not in (HELD, FOREIGN, kits.UNPACKED, "PDFMD_CONFIG", "PDFMD_KITS_DIR", "TEXINPUTS")}
        env.update({"HOME": str(home), "USERPROFILE": str(home), "PDFMD_NO_PROMPT": "1", "PDFMD_CONFIG": str(home / "cfg" / "pdfmd" / "config.yaml"),
                    "XDG_CONFIG_HOME": str(home / "cfg"), "APPDATA": str(home / "cfg"), "XDG_CACHE_HOME": str(home / "cache"),
                    "XDG_DATA_HOME": str(home / "data"), "LOCALAPPDATA": str(home / "data")})
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(self.forget)
        self.addCleanup(patcher.stop)
        self.forget()
        return env

    def forget(self) -> None:
        pdfmd.ACTIVE_KITS.clear()
        pdfmd.load_config.cache_clear()
        pdfmd.folder_walk.cache_clear()

    def plan(self, **more) -> share.SharePlan:
        self.forget()
        return share.plan_share(self.report, **more)

    def row(self, plan: share.SharePlan, name: str = "kit:demo") -> share.ShareRow:
        return next(row for row in plan.rows if row.name == name)

    def copy(self, **more) -> Path:
        out = self.root / "post" / "report.mdz"
        out.parent.mkdir(exist_ok=True)
        share.write_shared_mdz(self.report, out, plan=self.plan(output=out, **more), check_build=False)
        # what came by post is not in the reader's list of files that were saved there
        return out

    def names(self, archive: Path) -> dict[str, bytes]:
        with zipfile.ZipFile(archive) as packed:
            return {info.filename: packed.read(info) for info in packed.infolist()}

    def cli(self, *words) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), *map(str, words)], cwd=self.root, env=dict(os.environ), capture_output=True, text=True,
                              encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)


@unittest.skipUnless(GIT, "needs git")
class WhatGoesIn(KitBase):
    def test_the_tracked_files_of_the_kit_and_the_licences_above_it(self):
        self.commit()
        files = self.names(self.copy())
        self.assertEqual({name for name in files if name.startswith("pdfmd/")},
                         {*(f"pdfmd/kits/demo/{name}" for name in ("demo.kit", "demo.lua", "metadata.yaml", "notes.txt", "logo.png", "extra.tex")),
                          *(f"pdfmd/licences/demo/{name}" for name in ("LICENSE", "NOTICE.md", "LICENSES/CC.txt"))})
        said = json.loads(files["manifest.json"])["pdfmd"]
        self.assertEqual((said["kits"], said["packedKits"]), (["demo"], {"demo": {"folder": "demo", "version": "1.0"}}))
        self.assertFalse([name for name, raw in files.items() if str(self.root).encode() in raw])

    def test_an_ordinary_save_only_names_the_kit(self):
        self.commit()
        out = self.root / "own.mdz"
        for written in (lambda: writer.write_mdz(self.report, out), lambda: share.write_shared_mdz(self.report, out, plan=self.plan(output=out, whole=True), check_build=False)):
            written()
            files = self.names(out)
            self.assertFalse([name for name in files if name.startswith(("pdfmd/kits/", "pdfmd/licences/"))])
            self.assertEqual(json.loads(files["manifest.json"])["pdfmd"]["kits"], ["demo"])

    def test_the_row_says_what_goes_in_and_can_be_switched_off(self):
        self.commit()
        plan = self.plan()
        row = self.row(plan)
        self.assertEqual((row.kind, row.default, row.choice, row.licence), ("kit", "in", "in", "with LICENSE, LICENSES/CC.txt, NOTICE.md"))
        self.assertGreater(row.size_bytes, 0)
        self.assertEqual(plan.warnings, [])
        self.assertIn("the filters of the kit demo", plan.code)
        out = self.plan(share_without=["kit:demo"])
        self.assertEqual((self.row(out).choice, out.kits, out.deltas), ("out", [], {"kits": {"demo": "out"}}))
        self.assertIn("the kit demo is used by the build but excluded", out.warnings[0])
        self.assertEqual(self.row(self.plan(keep_deltas={"kits": {"demo": "out"}})).choice, "out")
        self.assertEqual(self.row(self.plan(keep_deltas={"kits": {"demo": "out"}}, share_with=["kit:demo"])).choice, "in")

    def test_what_is_not_as_it_was_published_is_said(self):
        self.commit()
        self.write(self.kit / "demo.lua", FILTER % "CHANGED")
        self.write(self.kit / "draft.txt", "new\n")
        plan = self.plan()
        self.assertNotIn("draft.txt", self.row(plan).files)
        self.assertEqual(plan.warnings, ["The kit demo has changes that are not committed, and goes in with them: demo.lua",
                                         "The kit demo has files that git does not track, and they stay out: draft.txt"])
        self.assertIn(b"CHANGED", self.names(self.copy())["pdfmd/kits/demo/demo.lua"])

    def test_what_the_repository_keeps_out_of_its_archives_stays_at_home(self):
        self.write(self.repository / ".gitattributes", "template/logo.png export-ignore\ntemplate/drafts export-ignore\n")
        self.write(self.kit / "drafts" / "a" / "b.txt", "b\n")
        self.commit()
        files = self.row(self.plan()).files
        self.assertIn("notes.txt", files)
        self.assertFalse({"logo.png", "drafts/a/b.txt"} & set(files))

    def test_a_file_with_the_home_folder_written_out_is_named(self):
        self.write(self.kit / "notes.txt", f"see {self.root / 'sender'}/secret\n")
        self.commit()
        self.assertEqual(self.plan().warnings, ["The kit demo has your home folder written in notes.txt"])

    def test_a_link_out_of_the_kit_stays_out(self):
        try:
            (self.kit / "outside.txt").symlink_to(self.repository / "private.txt")
        except OSError:
            self.skipTest("no symbolic links here")
        self.commit()
        plan = self.plan()
        self.assertNotIn("outside.txt", self.row(plan).files)
        self.assertIn("outside.txt is a link to a file outside the kit", plan.warnings[0])


class WithoutARepository(KitBase):
    def test_only_what_the_kit_names_goes_in(self):
        plan = self.plan()
        self.assertEqual(set(self.row(plan).files), {"demo.kit", "demo.lua", "metadata.yaml", "notes.txt"})
        self.assertIn("lies in no repository", plan.warnings[0])

    def test_an_installed_kit_goes_in_whole_with_its_licence(self):
        from pdfmd_kits import install

        said: list[str] = []
        install.install(install.parse_source(str(self.repository)), self.theirs, depth=3, max_bytes=1 << 20, max_files=100, download=None, say=said.append)
        self.assertTrue((self.theirs / "demo" / "NOTICE.md").is_file())
        self.person("sender", self.theirs)
        plan = self.plan()
        self.assertEqual(plan.warnings, [])
        self.assertLessEqual({"demo.kit", "logo.png", "extra.tex", "LICENSE", "NOTICE.md", "LICENSES/CC.txt"}, set(self.row(plan).files))
        self.assertFalse([name for name in self.row(plan).files if "pdfmd-install" in name])
        os.utime(self.write(self.theirs / "demo" / "notes.txt", "mine\n"), (4e9, 4e9))
        self.assertEqual(self.plan().warnings, ["The kit demo was changed after it was installed, and goes in as it is now: notes.txt"])


class ForTheReader(KitBase):
    def setUp(self):
        super().setUp()
        for other in ("extra.tex", "logo.png"):                     # so that a kit in no repository goes in with all that a build asks for
            self.write(self.kit / "metadata.yaml", "lang: de\nneeds: [notes.txt, extra.tex, logo.png]\n")
        self.write(self.kit / "NOTICE.md", "logo.png is not free.\n")
        self.archive = self.copy()

    def opened(self) -> tuple[container.Archive, manifest.Manifest]:
        found = container.read(self.archive, container.Limits())
        return found, manifest.parse(container.read_file(found, manifest.NAME))

    def code(self) -> list[str]:
        return [item.path for item in trust.inspect_code(*self.opened(), "report.md")]

    def page(self, *words) -> tuple[str, str]:
        out = self.root / "page.html"
        out.unlink(missing_ok=True)
        done = self.cli(self.archive, "-o", out, "--no-auto", "css", *words)
        self.assertTrue(out.is_file(), done.stderr)
        return out.read_text(encoding="utf-8"), done.stdout + done.stderr

    PANDOC = unittest.skipUnless(shutil.which("pandoc"), "needs Pandoc")

    def test_the_filters_of_a_packed_kit_are_listed_in_the_question(self):
        self.person("reader")
        self.assertEqual(self.code(), ["pdfmd/kits/demo/demo.lua", "pdfmd/kits/demo/demo.kit"])          # its LaTeX waits with its filter

    def test_a_kit_that_the_reader_has_is_not_asked_about(self):
        self.make_kit(self.theirs / "demo", "demo", "2.0", "OWN")
        self.person("reader", self.theirs)
        self.assertEqual(self.code(), [])
        self.assertEqual([item.path for item in trust.inspect_code(*self.opened(), "report.md", everything=True)], ["pdfmd/kits/demo/demo.lua", "pdfmd/kits/demo/demo.kit"])
        self.person("reader", self.theirs, **{"mdz-kits": "packed"})
        self.assertEqual(self.code(), ["pdfmd/kits/demo/demo.lua", "pdfmd/kits/demo/demo.kit"])          # its LaTeX waits with its filter

    @PANDOC
    def test_the_senders_own_defaults_stay_below_those_of_the_kit(self):
        """A setting of the kit wins over the global metadata of the person who sends, and so it has to for the reader."""
        style = ('<style xmlns="http://purl.org/net/xbiblio/csl" class="in-text" version="1.0"><info><title>{0}</title><id>{0}</id><updated>2026-01-01T00:00:00Z</updated></info>'
                 '<citation><layout><text value="{0}"/></layout></citation><bibliography><layout><text value="{0}"/></layout></bibliography></style>')
        home = self.root / "sender"
        self.write(self.kit / "metadata.yaml", "lang: de\ncsl: kit.csl\nneeds: [notes.txt, extra.tex, logo.png]\n")
        self.write(self.kit / "kit.csl", style.format("KITSTYLE"))
        self.write(home / "cfg" / "pdfmd" / "metadata.yaml", f"lang: fr\nkeywords: [mine]\ncsl: {(home / 'mine.csl').as_posix()}\n")
        self.write(home / "mine.csl", style.format("MYSTYLE"))
        self.write(self.report, "---\npdfmd-options: {kit: demo}\nreferences:\n- {id: a, title: T}\n---\n\nplain words [@a]\n")
        self.person("sender", self.kit)
        self.archive = self.copy()
        files = self.names(self.archive)
        self.assertIn("pdfmd/kits/demo/kit.csl", files)
        self.assertNotIn("csl", json.loads(files["manifest.json"]).get("pandoc", {}))
        self.assertFalse([name for name in files if name.endswith("mine.csl")])
        self.person("reader")
        page, said = self.page()
        self.assertIn("KITSTYLE", page, said)
        self.assertIn('lang="de"', page)
        self.assertIn("mine", page)                                 # what the kit says nothing about comes from the sender's

    @PANDOC
    def test_without_the_kit_the_packed_one_is_used_and_its_filter_waits_for_the_reader(self):
        self.person("reader")
        page, said = self.page()
        self.assertIn("plain words", page)
        self.assertIn('lang="de"', page)                            # its settings count, which are no code
        self.assertIn("It belongs to the kit demo, so tables and other parts may look different without it", " ".join(said.split()))
        page, said = self.page("--trust-embedded")
        self.assertIn("SENT words", page)

    @PANDOC
    def test_the_readers_own_kit_comes_first_and_the_run_says_that_it_is_another(self):
        self.make_kit(self.theirs / "demo", "demo", "2.0", "OWN")
        self.person("reader", self.theirs)
        page, said = self.page()
        self.assertIn("OWN words", page)
        self.assertIn("your own kit demo is used (version 2.0, and the .mdz brought 1.0)", " ".join(said.split()))
        page, said = self.page("--mdz-kits", "packed")
        self.assertIn("plain words", page)
        self.assertNotIn("your own kit", said)
        self.assertIn("SENT words", self.page("--mdz-kits", "packed", "--trust-embedded")[0])

    @PANDOC
    def test_the_same_kit_is_used_without_a_word(self):
        shutil.copytree(self.kit, self.theirs / "demo")
        self.person("reader", self.theirs)
        page, said = self.page()
        self.assertIn("SENT words", page)
        self.assertNotIn("your own kit", said)
        self.write(self.theirs / "demo" / "notes.txt", "other\n")
        self.assertIn("another state of the same version", " ".join(self.page()[1].split()))

    @PANDOC
    def test_a_kit_that_the_document_names_by_its_path(self):
        self.person("sender")
        self.write(self.report, "---\npdfmd-options: {kit: ../../../dev/repository/template}\n---\n\nplain words\n")
        self.archive = self.copy()
        shutil.move(self.root / "sender" / "dev", self.root / "elsewhere")
        self.person("reader")
        self.assertIn("SENT words", self.page("--trust-embedded")[0])

    @PANDOC
    def test_the_check_of_the_copy_tries_what_travels(self):
        """Also on the computer where the kit is installed in a folder that the check leaves in sight."""
        with mock.patch.dict(os.environ, {"PDFMD_MDZ_CHECKED": json.dumps({"ran": []})}):
            self.assertEqual(kits.own_ones(self.opened()[0]), {})

    def test_a_kit_with_a_strange_name_or_place_is_no_kit(self):
        odd = self.root / "odd.mdz"
        with zipfile.ZipFile(odd, "w") as packed:
            packed.writestr("a.md", "a\n")
            packed.writestr("pdfmd/kits/x/deep/er/x.kit", "name: x\n")
            packed.writestr("pdfmd/kits/y/y.kit", "name: \"y\\e[2J\"\n")
            packed.writestr("pdfmd/kits/z/z.kit", "- a list\n")
            packed.writestr("pdfmd/kits/loose.kit", "name: loose\n")
        found = container.read(odd, container.Limits())
        self.assertIsNone(kits.unpack_kits(found, self.root / "scratch"))
        self.assertEqual(kits.own_ones(found), {})

    def test_colophons_folder_holds_the_kit_and_asks_once(self):
        self.person("reader")
        place = self.root / "studio"
        made = workspace.open_archive(self.archive, place)
        self.assertEqual((made.code_state(), [item.path for item in made.code()]), ("held", ["pdfmd/kits/demo/demo.lua", "pdfmd/kits/demo/demo.kit"]))
        made.enter()
        found = pdfmd.find_kit("demo", made.folder)
        self.assertEqual((found.source, found.path), ("the .mdz", made.root / "kits" / "demo" / "demo.kit"))
        made.allow_editing()
        made.allow_code(always=True, shown=trust.code_digest(made.waiting()))
        self.write(made.folder / "report.md", self.report.read_text(encoding="utf-8") + "\nmore\n")
        made.save()
        made.close()
        self.assertIn("pdfmd/kits/demo/demo.lua", self.names(self.archive))
        again = workspace.open_archive(self.archive, place)
        self.addCleanup(again.unlock)
        self.assertEqual(again.code_state(), "always")

    def test_a_remembered_yes_does_not_cover_a_kit_that_was_not_asked_about(self):
        shutil.copytree(self.kit, self.theirs / "demo")
        self.write(self.report.parent / "report.lua", FILTER % "ALSO")
        self.archive = self.copy()
        self.person("reader", self.theirs)
        place = self.root / "studio"
        made = workspace.open_archive(self.archive, place)
        self.assertEqual([item.path for item in made.waiting()], ["report.lua"])
        made.allow_code(always=True, shown=trust.code_digest(made.waiting()))
        made.close()
        again = workspace.open_archive(self.archive, place)
        self.assertEqual(again.code_state(), "always")
        again.close()
        self.person("reader")                                       # the kit is not installed any more, so the packed one would run
        last = workspace.open_archive(self.archive, place)
        self.addCleanup(last.unlock)
        self.assertEqual((last.code_state(), [item.path for item in last.waiting()]), ("held", ["pdfmd/kits/demo/demo.lua", "report.lua", "pdfmd/kits/demo/demo.kit"]))

    def test_a_copy_of_an_opened_archive_keeps_the_kit(self):
        self.person("reader")
        made = workspace.open_archive(self.archive, self.root / "studio")
        self.addCleanup(made.unlock)
        made.enter()
        self.forget()
        out = self.root / "again.mdz"
        for written in (lambda: writer.write_mdz(made.folder / "report.md", out),
                        lambda: share.write_shared_mdz(made.folder / "report.md", out, plan=share.plan_share(made.folder / "report.md", output=out, whole=True), check_build=False)):
            written()
            files = self.names(out)
            for name, raw in self.names(self.archive).items():
                if name.startswith(("pdfmd/kits/", "pdfmd/licences/")):
                    self.assertEqual(files.get(name), raw, name)


if __name__ == "__main__":
    unittest.main()
