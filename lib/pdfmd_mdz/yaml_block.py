"""One key of a YAML file that a person wrote too, changed in its text: every other line stays byte for byte.

`--setup` writes its files anew from their values, which loses comments and order; a choice that is remembered on the side may not do that. Reads `core.yaml`."""

from __future__ import annotations

from pdfmd_base import core
from pdfmd_yaml_support import safe_load_settings


def said(error: Exception) -> str:
    """What a YAML error says, in one line."""
    mark = getattr(error, "problem_mark", None) or getattr(error, "context_mark", None)
    words = getattr(error, "problem", None) or " ".join(str(error).split())
    return f"{words} (line {mark.line + 1})" if mark is not None else words


def _end(node) -> int:
    """Where the last value in ``node`` ends: a block's own end lies behind the comments and empty lines after it."""
    if getattr(node, "flow_style", None) or isinstance(node, core.yaml.ScalarNode) or not node.value:
        return node.end_mark.index
    last = node.value[-1]
    return _end(last[1] if isinstance(last, tuple) else last)


def with_block(text: str, key: str, value: dict) -> str:
    """``text`` with ``key: value`` in place of what it had there, at the end when it had none, without the key when ``value`` is empty. ValueError when that
    cannot be done without touching anything else."""
    try:
        return _with_block(text, key, value)
    except RecursionError:                      # what refers to itself has no end, and cannot be compared with what it was
        raise ValueError("it refers to itself, or is nested too deeply") from None


def _with_block(text: str, key: str, value: dict) -> str:
    yaml = core.yaml
    if yaml is None:
        raise ValueError("PyYAML is missing")
    mark, body = ("\ufeff", text[1:]) if text.startswith("\ufeff") else ("", text)
    try:
        root, before = yaml.compose(body, Loader=yaml.SafeLoader), safe_load_settings(yaml, body)
    except yaml.YAMLError as error:
        raise ValueError(f"it cannot be read as YAML: {said(error)}") from None
    if before is None:
        before, pairs, indent = {}, [], ""
    elif not isinstance(before, dict):
        raise ValueError("it holds no settings (`key: value`)")
    elif root.flow_style:
        raise ValueError("its settings are written in braces")
    else:
        pairs, indent = root.value, " " * root.start_mark.column
    if before.get(key) == value or key not in before and not value:
        return text
    newline = "\r\n" if "\r\n" in body else "\n"
    block = ""
    if value:
        dumped = yaml.safe_dump({key: value}, allow_unicode=True, sort_keys=False, width=1_000_000)
        block = "".join(indent + line + newline for line in dumped.splitlines())

    def lines_until(index: int) -> int:
        """The start of the line after the one that ``index`` is in, or ``index`` where it is a line's start already."""
        if index and body[index - 1] == "\n":
            return index
        found = body.find("\n", index)
        return len(body) if found < 0 else found + 1

    mine = [(name, held) for name, held in pairs if name.value == key]
    if len(mine) > 1:
        raise ValueError(f"`{key}` stands in it twice")
    if mine:
        name, held = mine[0]
        places = [(body.rfind("\n", 0, name.start_mark.index) + 1, lines_until(max(_end(held), name.end_mark.index)))]
    else:
        # at the end; before the `...` or the like that ends the document
        places = [(len(body), len(body))] + ([(lines_until(_end(root)),) * 2] if pairs else [])
    wanted = {**{name: held for name, held in before.items() if name != key}, **({key: value} if value else {})}
    for start, end in places:
        head = body[:start]
        changed = head + (newline if block and head and not head.endswith("\n") else "") + block + body[end:]
        try:
            if (safe_load_settings(yaml, changed) or {}) == wanted:
                return mark + changed
        except yaml.YAMLError:
            continue
    raise ValueError(f"`{key}` cannot be changed in it without changing something else")
