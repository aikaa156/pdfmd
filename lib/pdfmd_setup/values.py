"""`pdfmd --setup KEY=VALUE ...`: change settings from the command line, without a screen.

A name is the one the config file uses, with or without `options.` before it (`pdf-engine`, `stamp.mode`, `papersize`). A value goes
through the checks of the screens (`registry.parse_text`, the choices of a row); nothing is stored unless every one of them passes.
`KEY=` (or `KEY=-`, as on the numbered screen) takes the value out, so that pdfmd's own default holds again.
"""

from __future__ import annotations

import difflib
import shlex

from pdfmd_base import core, spelling

from . import inventory, registry
from .registry import Setting

EMPTY_MEANS_NONE = ("options.markup", "options.pagebreak")     # an empty list is stored there: it switches every family off


def normal(name: str) -> str:
    return spelling.british(name.strip().casefold().replace("_", "-")).removeprefix("pdfmd-options.").removeprefix("options.")


def short(setting: Setting) -> str:
    """The name as it is typed: `options.pdf-engine` is `pdf-engine`."""
    return setting.key.removeprefix("options.")


def sample(setting: Setting) -> str | None:
    """A value the row takes, as it is typed (TEXT where any text will do); None for a row that stores nothing."""
    if setting.kind == "action":
        return None
    if setting.kind == "text":
        return registry.CHECK_SAMPLES[setting.check]
    allowed = [value for value, _ in setting.choices if value]
    if setting.kind == "multi":
        return ",".join(allowed[:2])
    return next((value for value in allowed if value != setting.default), allowed[0])


def one_line(setting: Setting) -> str | None:
    """The command that sets the row without a screen: `pdfmd --setup pdf-engine=xelatex`."""
    value = sample(setting)
    if value is None:
        return None
    where = "FOLDER " if setting.key in ("inherit", "options.auto.on") else ""
    return f"pdfmd --setup {where}{shlex.quote(f'{short(setting)}={value}')}"


def names(settings: list[Setting]) -> dict[str, Setting]:
    """Every spelling of every row: its own, and the other names a document may use for the same option."""
    rows = {setting.key: setting for setting in settings}
    found = {normal(key): rows[row] for key, row in inventory.OPTIONS.items() if isinstance(row, str) and row in rows}
    found.update((normal(setting.key), setting) for setting in settings)
    return found


def is_setting(word: str, settings: list[Setting]) -> bool:
    """Whether ``word`` is KEY=VALUE for a setting there is."""
    name, equals, _ = word.partition("=")
    return bool(equals) and normal(name) in names(settings)


def unknown(name: str, known: dict[str, Setting]) -> str:
    wanted = normal(name)
    left_out = inventory.OPTIONS.get(name.strip()) or inventory.OPTIONS.get(wanted)
    if isinstance(left_out, inventory.Omitted):
        return f"{name} is not a default that --setup keeps. {inventory.REASONS[left_out.reason].rstrip('.')}" + (
            f" ({left_out.note})." if left_out.note else ".")
    flag = inventory.FLAGS.get(wanted.lstrip("-").replace("-", "_"))
    near = [flag.removeprefix("options.")] if isinstance(flag, str) and normal(flag) in known else []
    near += [short(known[match]) for match in difflib.get_close_matches(wanted, list(known), n=3, cutoff=0.7)]
    near += [short(setting) for key, setting in known.items() if key.endswith("." + wanted)]
    near = list(dict.fromkeys(near))[:3]
    return f"there is no setting {name!r}" + (f" (did you mean {' or '.join(near)}?)" if near else
                                              "; `pdfmd --setup` lists them all, `pdfmd --doc generated/settings` with their names")


def _choice(setting: Setting, text: str) -> str:
    allowed = [value for value, _ in setting.choices]
    word = spelling.british(text.casefold())
    if allowed == ["on", "off"] and core.option_flag(word) is not None:
        return "on" if core.option_flag(word) else "off"
    for value in allowed:
        if value.casefold() == word:
            return value
    near = difflib.get_close_matches(word, allowed, n=1)
    raise ValueError(f"{short(setting)} takes {', '.join(value for value in allowed if value)}, not {text!r}"
                     + (f" (did you mean {near[0]}?)" if near else ""))


def value_of(setting: Setting, text: str):
    """The value to store for what was typed; None: back to the default. ValueError says what is wrong."""
    text = text.strip()
    if text in ("", "-"):
        return None
    if setting.kind == "choice":
        return registry.to_stored(setting, _choice(setting, text))
    if setting.kind == "multi":
        if text.casefold() in ("all", "none"):
            chosen = {value for value, _ in setting.choices} if text.casefold() == "all" else set()
        else:
            chosen = {_choice(setting, part) for part in text.replace(",", " ").split()}
        picked = [value for value, _ in setting.choices if value in chosen]
        return picked if picked or setting.key in EMPTY_MEANS_NONE else None
    try:
        return registry.parse_text(setting, text)
    except ValueError as error:
        raise ValueError(f"{short(setting)}={text}: {error}") from error


def assign(stores: dict, settings: list[Setting], words: list[str], folder: bool = False,
           everywhere: list[Setting] | None = None) -> list[str]:
    """Put every KEY=VALUE of ``words`` into ``stores`` and give the line that says so for each. ValueError, with one line for each
    word that is wrong, and nothing stored. ``everywhere`` are the rows of the other kind of setup (the global one for a folder's, a
    folder's for the global one), to say where a name that is not here belongs."""
    known, beyond = names(settings), names(everywhere or [])
    wrong, todo = [], []
    for word in words:
        name, equals, text = word.partition("=")
        if not equals:
            wrong.append(f"{word!r} is not KEY=VALUE, such as pdf-engine=xelatex")
            continue
        setting = known.get(normal(name))
        if setting is None:
            other = beyond.get(normal(name))
            wrong.append(unknown(name, known) if other is None else
                         f"{short(other)} is read from the global setup alone: pdfmd --setup {short(other)}=..." if folder else
                         f"{short(other)} is for a folder's own setup: pdfmd --setup FOLDER {short(other)}=...")
            continue
        if setting.kind == "action":
            wrong.append(f"{short(setting)} does something and keeps no value: pdfmd --{short(setting)}")
            continue
        try:
            todo.append((setting, value_of(setting, text)))
        except ValueError as error:
            wrong.append(str(error))
    if wrong:
        raise ValueError("\n".join(wrong))
    lines = []
    for setting, value in todo:
        before = registry.read(stores, setting)
        registry.write(stores, setting, value)
        if value is None:
            what = "what is set above this folder" if folder else f"the default ({setting.unset or setting.default or 'none'})"
            lines.append(f"{short(setting)}: " + (f"back to {what}" if before is not None else "was not set"))
        elif value == before and type(value) is type(before):
            lines.append(f"{short(setting)}: {registry.shown(setting, value)}, as before")
        else:
            was = f"  (was {registry.shown(setting, before)})" if before is not None else ""
            lines.append(f"{short(setting)}: {registry.shown(setting, value)}{was}")
    return lines
