"""v3.36.164: `pdfmd --setup KEY=VALUE ...`, the settings of the menu without the menu. Everything comes from the menu's own registry, so the
tests walk that and name no setting a later one could be missing from."""

from __future__ import annotations

import copy
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))  # tests/, for isolation_support
import isolation_support  # noqa: E402,F401  (the run's own cache, config and data folders: never the real ones)

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import pdfmd  # noqa: E402
from pdfmd_yaml_support import yaml  # noqa: E402
import pdfmd_setup  # noqa: E402
from pdfmd_setup import keep, plain, registry, values  # noqa: E402

EVERY = pdfmd_setup.settings_for(pdfmd.NO_AUTO_KINDS)
GLOBAL = [setting for setting in EVERY if setting.key != "options.auto.on"]
FOLDER, _ = pdfmd_setup.folder_settings(EVERY)


def typed(setting) -> list[str]:
    """Every value worth typing for a row: each choice, or the sample of its check."""
    if setting.kind == "choice":
        return [value for value, _ in setting.choices if value]
    if setting.kind == "multi":
        return [values.sample(setting), "all"]
    return [values.sample(setting)]


def menu(setting, value: str) -> dict:
    """What the numbered screen stores for the same answer."""
    stores: dict = {}
    if setting.kind == "choice":
        value = str([choice for choice, _ in setting.choices].index(value) + 1)
    elif setting.kind == "multi":
        names = [choice for choice, _ in setting.choices]
        value = "a" if value == "all" else " ".join(str(names.index(part) + 1) for part in value.split(","))
    plain.edit(stores, setting, lambda prompt: value, lambda line: None)
    return stores


def filled(stores: dict) -> dict:
    return {name: store for name, store in stores.items() if store}


class EveryRow(unittest.TestCase):
    def test_each_can_be_set_read_back_and_reset_on_one_line_as_in_the_menu(self):
        for where, rows, folder in (("global", GLOBAL, False), ("folder", FOLDER, True)):
            self.assertGreater(len(rows), 150)
            for setting in rows:
                if setting.kind == "action":
                    continue
                for value in typed(setting):
                    with self.subTest(where=where, key=setting.key, value=value):
                        for name in (setting.key, values.short(setting), setting.key.upper().replace("-", "_")):
                            stores: dict = {}
                            values.assign(stores, rows, [f"{name}={value}"], folder)
                            self.assertEqual(filled(stores), filled(menu(setting, value)))
                        stored = registry.read(stores, setting)
                        self.assertIsNotNone(stored)
                        if setting.kind == "choice":
                            self.assertEqual(registry.from_stored(setting, stored), value)
                        # through the file, beside somebody's comments and another setting
                        text = "# mine\noptions:\n  other: 1  # and mine\n" if setting.store == "config" else "# mine\ntitle: T  # and mine\n"
                        before = yaml.safe_load(text)
                        after = {setting.store: copy.deepcopy(before)}
                        values.assign(after, rows, [f"{setting.key}={value}"], folder)
                        written = keep.edited(yaml, text, after[setting.store])
                        self.assertIsNotNone(written)
                        self.assertEqual(yaml.safe_load(written), after[setting.store])
                        self.assertIn("# mine\n", written)
                        self.assertIn("  # and mine\n", written)
                        for nothing in ("", "-"):
                            again = copy.deepcopy(after)
                            values.assign(again, rows, [f"{setting.key}={nothing}"], folder)
                            self.assertEqual(again[setting.store], before)
                            self.assertEqual(keep.edited(yaml, written, before), text)

    def test_the_only_rows_without_a_line_are_those_that_store_nothing(self):
        self.assertEqual([setting.key for setting in EVERY if values.one_line(setting) is None],
                         [setting.key for setting in EVERY if setting.kind == "action"])
        for setting in EVERY:
            if setting.kind == "text":
                registry.parse_text(setting, registry.CHECK_SAMPLES[setting.check])      # a new check needs a sample that it takes

    def test_a_folder_says_where_a_row_it_has_not_belongs(self):
        keys = {setting.key for setting in FOLDER}
        for setting in EVERY:
            if setting.key not in keys and setting.kind != "action":
                with self.subTest(setting.key), self.assertRaisesRegex(ValueError, "global setup alone"):
                    values.assign({}, FOLDER, [f"{setting.key}={values.sample(setting)}"], True, EVERY)
        with self.assertRaisesRegex(ValueError, "pdfmd --setup FOLDER inherit="):
            values.assign({}, GLOBAL, ["inherit=off"], False, FOLDER)


class Names(unittest.TestCase):
    def error(self, *words) -> str:
        stores = {"config": {"options": {"fallback": "char"}}}
        with self.assertRaises(ValueError) as caught:
            values.assign(stores, GLOBAL, list(words), False, FOLDER)
        self.assertEqual(stores, {"config": {"options": {"fallback": "char"}}})            # nothing, not even the good ones
        return str(caught.exception)

    def test_a_near_name_or_value_is_suggested(self):
        self.assertIn("did you mean pdf-engine?", self.error("toc=on", "pdf-engin=xelatex"))
        self.assertIn("did you mean xelatex?", self.error("pdf-engine=xelatx"))
        self.assertIn("stamp.enabled", self.error("stamp=on"))
        self.assertIn("lists them all", self.error("qqqq=1"))

    def test_every_wrong_word_is_named_at_once(self):
        lines = self.error("toc=on", "pdf-engine=x", "image-quality=900", "image-dpi=inf", "nothing").splitlines()
        self.assertEqual(len(lines), 4, lines)
        self.assertIn("1 to 100", lines[1])
        self.assertIn("KEY=VALUE", lines[3])

    def test_what_the_menu_leaves_out_says_why(self):
        self.assertIn("About one document", self.error("yaml=x"))
        self.assertIn("pdfmd --user-path", self.error("user-path=x"))

    def test_other_spellings_and_plain_words_for_on_and_off(self):
        stores: dict = {}
        lines = values.assign(stores, GLOBAL, ["pdfmd-options.PDF_Engine=XeLaTeX", "toc=yes", "calc.align=center", "flavor=obsidian"])
        self.assertEqual(stores, {"config": {"options": {"pdf-engine": "xelatex", "calc": {"align": "centre"}, "flavour": "obsidian"}},
                                  "metadata": {"toc": True}})
        self.assertEqual(lines[:2], ["pdf-engine: xelatex", "toc: on"])
        self.assertEqual(values.assign(stores, GLOBAL, ["pdf-engine=typst"]), ["pdf-engine: typst  (was xelatex)"])
        self.assertEqual(values.assign(stores, GLOBAL, ["pdf-engine=typst"]), ["pdf-engine: typst, as before"])
        self.assertIn("back to the default", values.assign(stores, GLOBAL, ["pdf-engine="])[0])


class Text(unittest.TestCase):
    """keep.edited: single entries change and the rest of the text stays; what it cannot do so ends as None."""

    def edit(self, text: str, new: dict) -> str | None:
        written = keep.edited(yaml, text, new)
        if written is not None:
            loaded = yaml.safe_load(written) or {}
            self.assertEqual({key: value for key, value in loaded.items() if value is not None}, new)
        return written

    def test_an_entry_is_changed_added_and_taken_out_in_place(self):
        text = "# top\noptions:\n    # about a\n    a: 1   # one\n\n    b: [x, y]\n# end\n"
        self.assertEqual(self.edit(text, {"options": {"a": 2, "b": ["x", "y"]}}), text.replace("a: 1   # one", "a: 2  # one"))
        self.assertEqual(self.edit(text, {"options": {"a": 1, "b": ["x", "y"], "c": True}}),
                         text.replace("    b: [x, y]\n", "    b: [x, y]\n    c: true\n"))
        self.assertEqual(self.edit(text, {"options": {"a": 1}}), text.replace("    b: [x, y]\n", ""))
        self.assertEqual(self.edit(text, {"options": {"b": ["x", "y"]}}), text.replace("    a: 1   # one\n", "    # one\n"))
        self.assertEqual(self.edit(text, {"options": {"a": 1, "b": ["x", "y"]}, "kits": ["k"]}),
                         text.replace("    b: [x, y]\n", "    b: [x, y]\nkits:\n- k\n"))

    def test_the_file_that_init_config_writes(self):
        from pdfmd_config import CONFIG_TEMPLATE
        written = self.edit(CONFIG_TEMPLATE, {"options": {"stamp": {"mode": "history"}}})
        self.assertEqual(written, CONFIG_TEMPLATE.replace("\noptions:\n", "\noptions:\n  stamp:\n    mode: history\n"))

    def test_files_of_comments_without_a_last_line_end_and_with_a_list_of_lines(self):
        self.assertEqual(self.edit("# only\n", {"a": 1}), "# only\na: 1\n")
        self.assertEqual(self.edit("a: 1", {"a": 1, "b": 2}), "a: 1\nb: 2\n")
        self.assertEqual(self.edit("a: 1", {"a": 2}), "a: 2")
        self.assertEqual(self.edit("l:\n  - x\n  - y\n# after\nz: 1\n", {"l": ["q"], "z": 1}), "l:\n- q\n# after\nz: 1\n")

    def test_what_could_lose_a_comment_or_is_not_a_block_is_left_to_the_caller(self):
        self.assertIsNone(self.edit("l:\n  - x  # why\n  - y\n", {"l": ["q"]}))
        self.assertIsNone(self.edit("o: {a: 1}\n", {"o": {"a": 2}}))
        self.assertIsNone(self.edit("t: |\n  text\n", {"t": "x"}))


class Command(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="pdfmd-setup-values-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.config = self.root / "home" / "config.yaml"

    def pdfmd(self, *words, code=0):
        done = subprocess.run([sys.executable, str(ROOT / "pdfmd.py"), *words], stdin=subprocess.DEVNULL, cwd=self.root,
                              capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PDFMD_CONFIG": str(self.config)})
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done

    def read(self, path=None):
        return yaml.safe_load((path or self.config).read_text(encoding="utf-8"))

    def test_settings_go_to_their_files_without_a_terminal(self):
        done = self.pdfmd("--setup", "pdf-engine=xelatex", "papersize=a4", "author=A. Name", "kits=x//y/")
        self.assertEqual(self.read(), {"options": {"pdf-engine": "xelatex"}, "kits": ["x//y/"]})       # as typed, not as a path
        self.assertEqual(self.read(self.config.with_name("metadata.yaml")), {"papersize": "a4", "author": "A. Name"})
        self.assertIn("pdf-engine: xelatex\n", done.stdout)
        self.assertIn(f"Saved {self.config}", done.stdout)
        self.pdfmd("--config", "pdf-engine=", "kits=-")
        self.assertFalse(self.config.exists())                                                    # nothing set: no file, as the menu

    def test_comments_stay_and_no_bak_is_made(self):
        self.config.parent.mkdir()
        text = "# my own words\noptions:\n  fallback: char  # since May\n"
        self.config.write_text(text, encoding="utf-8")
        self.pdfmd("--setup", "fallback=word", "pdf-engine=typst")
        self.assertEqual(self.config.read_text(encoding="utf-8"),
                         "# my own words\noptions:\n  fallback: word  # since May\n  pdf-engine: typst\n")
        self.assertEqual([item.name for item in self.config.parent.iterdir()], ["config.yaml"])
        self.config.write_text("# my own words\noptions: {fallback: char}\n", encoding="utf-8")
        done = self.pdfmd("--setup", "fallback=word")                                              # `{...}` cannot be changed in place
        self.assertIn("the old one is config.yaml.bak", done.stdout + done.stderr)
        self.assertIn("# my own words", self.config.with_name("config.yaml.bak").read_text(encoding="utf-8"))
        self.assertEqual(self.read(), {"options": {"fallback": "word"}})

    def test_a_wrong_word_or_a_dry_run_saves_nothing(self):
        self.assertIn("Nothing saved.", self.pdfmd("--setup", "toc=on", "pdf-engin=xelatex", code=1).stderr)
        self.assertIn("Not saved", self.pdfmd("--setup", "toc=on", "--dry-run").stdout)
        self.assertFalse(self.config.parent.exists())
        self.assertIn("straight after --setup", self.pdfmd("--setup", "--preset", "lab", "toc=on", code=1).stderr)
        self.assertIn("opens a screen", self.pdfmd("--setup", "plain", "toc=on", code=1).stderr)
        self.assertIn("a folder", self.pdfmd("--setup", "nowhere", "toc=on", code=1).stderr)

    def test_a_preset(self):
        self.pdfmd("--setup", "papersize=a5", "--preset", "lab")
        self.assertEqual(self.read(self.config.parent / "presets" / "lab.yaml"), {"papersize": "a5"})

    def test_a_folder_also_one_with_an_equals_sign_in_its_name(self):
        for name in ("plainfolder", "a=b", "lang=ru"):
            (self.root / name).mkdir()
        self.pdfmd("--setup", "plainfolder", "fallback=char", "lang=kk")
        self.assertEqual(self.read(self.root / "plainfolder" / ".pdfmd" / "config.yaml"), {"options": {"fallback": "char"}})
        self.assertEqual(self.read(self.root / "plainfolder" / ".pdfmd" / "metadata.yaml"), {"lang": "kk"})
        self.pdfmd("--setup", "plainfolder", "fallback=", "lang=")
        self.assertEqual(list((self.root / "plainfolder").iterdir()), [])
        self.pdfmd("--setup", "a=b", "toc=on")
        self.assertTrue((self.root / "a=b" / ".pdfmd" / "metadata.yaml").is_file())
        self.pdfmd("--setup", "./lang=ru", "toc=on")
        self.assertTrue((self.root / "lang=ru" / ".pdfmd" / "metadata.yaml").is_file())
        self.pdfmd("--setup", "lang=ru")                                                          # the setting, as `plain` is the screen
        self.assertEqual(self.read(self.config.with_name("metadata.yaml")), {"lang": "ru"})

    def test_a_folder_with_an_equals_sign_still_opens_the_menu(self):
        (self.root / "a=b").mkdir()
        asked = []
        with mock.patch.object(pdfmd_setup, "run", lambda *args, **options: asked.append(args[2]) or False), \
                mock.patch("builtins.print"), mock.patch.dict(os.environ, {"PDFMD_CONFIG": str(self.config)}):
            self.assertTrue(pdfmd.setup_command(str(self.root / "a=b")))
        self.assertIn("a=b", asked[0])

    def test_the_parser_keeps_the_words_as_typed(self):
        for words, screen, rest in ((["--setup"], "", []), (["--setup", "fancy"], "fancy", []), (["--config", ".", "a=x//"], ".", ["a=x//"]),
                                    (["--setup=toc=on"], "toc=on", [])):
            args = pdfmd.build_parser().parse_args(words)
            self.assertEqual((args.setup, args.setup_words), (screen, rest))

    def test_completion_offers_every_name(self):
        offered = next(option for option in pdfmd.completion_options() if "--setup" in option["flags"])["values"]
        self.assertEqual(set(offered), {"plain", "fancy", *(values.short(setting) + "=" for setting in EVERY if setting.kind != "action")})


if __name__ == "__main__":
    unittest.main()
