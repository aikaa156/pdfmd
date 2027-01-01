"""Change single values in a YAML settings file and leave the rest of its text, the comments above all, as it stands.

`edited(yaml, text, new)` gives the text that loads as `new`, or None when it cannot be reached by changing single entries of
block mappings without touching a comment. The caller then writes the file anew (and keeps the old one as `.bak`). The result is
always loaded again and compared, so a layout that is not understood here ends as None and never as a wrong file.
"""

from __future__ import annotations


def edited(yaml, text: str, new: dict) -> str | None:
    """``text`` with the fewest entries changed, so that it loads as ``new``."""
    try:
        for _ in range(1000):                          # one entry at a time: every change moves the ones below it
            old = yaml.safe_load(text)
            change = _first_change(old if isinstance(old, dict) else {}, new)
            if change is None:
                return text
            text = _apply(yaml, text, *change)
            if text is None:
                return None
    except yaml.YAMLError:
        pass
    return None


def _bare(value) -> bool:
    return value is None or value == {}


def _first_change(old: dict, new: dict, path: tuple = ()):
    """(path, value) of the first entry that differs; value None: take it out. An empty section counts as none."""
    for key, value in new.items():
        before = old.get(key)
        if isinstance(value, dict) and value and (isinstance(before, dict) or before is None):
            found = _first_change(before or {}, value, (*path, key))
            if found:
                return found
        elif key not in old or before != value or type(before) is not type(value):
            return (*path, key), value
    for key, before in old.items():
        if key not in new and not _bare(before):
            return (*path, key), None
    return None


def _apply(yaml, text: str, path: tuple, value) -> str | None:
    root = yaml.compose(text, Loader=yaml.SafeLoader)
    if root is not None and (not isinstance(root, yaml.MappingNode) or root.flow_style):
        return None
    node, depth, parent = root, 0, None                # down to the last section of the path that is there
    while node is not None and depth < len(path):
        entry = _entry(yaml, node, path[depth])
        if entry is None:
            break
        parent, (key_node, child) = node, entry
        if depth == len(path) - 1:
            return _replace(yaml, text, key_node, child, path[-1], value)
        if isinstance(child, yaml.MappingNode) and not child.flow_style:
            node, depth = child, depth + 1
            continue
        if isinstance(child, yaml.ScalarNode) and child.tag.endswith(":null") and not child.value:
            line = _line_end(text, key_node.end_mark.index)          # `options:` with nothing, or comments, under it
            indent = " " * (key_node.start_mark.column + 2)
            return _insert(text, line, _dump(yaml, path[depth + 1:], value, indent))
        return None                                    # a flow mapping, or a value of its own
    del parent
    if value is None:
        return None
    if node is None:                                   # an empty file, or one of comments
        return _insert(text, len(text), _dump(yaml, path, value, ""))
    last_key, last = node.value[-1]
    indent = " " * node.value[0][0].start_mark.column
    return _insert(text, _line_end(text, _tail(yaml, last, last_key)), _dump(yaml, path[depth:], value, indent))


def _entry(yaml, node, key):
    found = None
    for key_node, child in node.value:
        if isinstance(key_node, yaml.ScalarNode) and key_node.value == str(key):
            found = key_node, child                    # of a key given twice the last one counts
    return found


def _tail(yaml, node, key_node) -> int:
    """Where the text of ``node`` ends: a block collection's own mark is the start of what comes next, comments included."""
    if isinstance(node, yaml.ScalarNode):
        return node.end_mark.index if node.value or node.style else key_node.end_mark.index
    if node.flow_style or not node.value:
        return node.end_mark.index
    last = node.value[-1]
    return _tail(yaml, last[1], last[0]) if isinstance(node, yaml.MappingNode) else _tail(yaml, last, last)


def _line_end(text: str, index: int) -> int:
    end = text.find("\n", index)
    return len(text) if end < 0 else end


def _insert(text: str, index: int, lines: str) -> str:
    before, after = text[:index], text[index:]
    if not before or before.endswith("\n"):
        return before + lines + "\n" + after.removeprefix("\n")
    return before + "\n" + lines + (after or "\n")


def _dump(yaml, path: tuple, value, indent: str) -> str:
    for key in reversed(path):
        value = {key: value}
    written = yaml.safe_dump(value, sort_keys=False, allow_unicode=True, default_flow_style=False, width=10 ** 6)
    return "\n".join(indent + line for line in written.rstrip("\n").split("\n"))


def _replace(yaml, text: str, key_node, child, key, value) -> str | None:
    if isinstance(child, yaml.ScalarNode) and child.style in ("|", ">"):
        return None
    start = text.rfind("\n", 0, key_node.start_mark.index) + 1
    if text[start:key_node.start_mark.index].strip():
        return None                                    # `- key: value`, or a key that does not start its line
    stop = _tail(yaml, child, key_node)
    if not isinstance(child, yaml.ScalarNode) and "#" in text[key_node.end_mark.index:stop]:
        return None                                    # perhaps a comment between the items
    end = _line_end(text, stop)
    comment = text[stop:end].strip().lstrip(":").strip()
    if comment and not comment.startswith("#"):
        return None
    indent = text[start:key_node.start_mark.index]
    if value is None:
        return text[:start] + (f"{indent}{comment}\n" if comment else "") + text[end + 1:]
    lines = _dump(yaml, (key,), value, indent)
    if comment:
        first, *rest = lines.split("\n")
        lines = "\n".join([f"{first}  {comment}", *rest])
    return text[:start] + lines + text[end:]
