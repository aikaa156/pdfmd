"""Pure change-summary helper for document history: compares two versions of a Markdown text and names what changed
(first, same, title, added heading, deleted heading, or the heading over the largest change).

Headings inside YAML/TOML front matter, fenced code blocks and HTML comments are ignored; Setext headings are
recognised. Section-level comparison keeps work O(N) on large documents."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

_ATX_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_SETEXT_RE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_FENCE_OPEN_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_FENCE_CLOSE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")
_LIST_RE = re.compile(r"^ {0,3}(?:[-+*]|\d{1,9}[.)])(?:[ \t]+|$)")
_THEMATIC_RE = re.compile(r"^ {0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$")
_ATTRIBUTES_RE = re.compile(r"[ \t]*\{[^{}]*\}$")            # `## Methods {#methods .unnumbered}`
_YAML_TITLE_RE = re.compile(r"^title[ \t]*:[ \t]*(.*)$")
_TOML_TITLE_RE = re.compile(r"^title[ \t]*=[ \t]*(.*)$")
_YAML_KEY_RE = re.compile(r"^[ \t]*[^\s:#][^:#]*:(?:[ \t]|$)")


@dataclass(frozen=True)
class Heading:
    line: int
    level: int
    title: str


@dataclass(frozen=True)
class Structure:
    lines: list[str]
    front_end: int
    front_title: str | None
    headings: list[Heading]


def normalize_text(text: str) -> str:
    """Strip a leading UTF-8 BOM and normalize line endings to LF."""
    if text.startswith("\ufeff"):
        text = text[1:]
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _scan_front_matter(lines: list[str]) -> tuple[int, str | None]:
    """Return (first line index after front matter, extracted title or None)."""
    total = len(lines)
    start = 0
    while start < total and not lines[start].strip(" \t\u00a0"):
        start += 1
    if start >= total:
        return 0, None
    opener = lines[start].lstrip("\u00a0").rstrip(" \t")
    if opener not in ("---", "+++"):
        return 0, None
    is_yaml = opener == "---"
    if start + 1 >= total:
        return 0, None
    first_body = lines[start + 1].rstrip(" \t")
    # `---` followed by a blank line is a thematic break, not YAML front matter.
    if is_yaml and not first_body:
        return 0, None
    closers = ("---", "...") if is_yaml else ("+++",)
    end = None
    for index in range(start + 1, total):
        if lines[index].rstrip(" \t") in closers:
            end = index
            break
    if end is None:
        return 0, None
    body = lines[start + 1:end]
    if is_yaml and body:
        first_non_comment = next(
            (line for line in body if line.strip() and not line.lstrip(" \t").startswith("#")),
            "",
        )
        if first_non_comment and not _YAML_KEY_RE.match(first_non_comment):
            return 0, None
    title = _extract_front_title(body, is_yaml)
    return end + 1, title


def _extract_front_title(body: list[str], is_yaml: bool) -> str | None:
    pattern = _YAML_TITLE_RE if is_yaml else _TOML_TITLE_RE
    for index, line in enumerate(body):
        match = pattern.match(line)
        if not match:
            continue
        raw = match.group(1).strip()
        if is_yaml and (not raw or raw in ("|", ">", "|-", ">-", "|+", ">+")):
            parts = []
            for follow in body[index + 1:]:
                if follow and follow[0] in (" ", "\t"):
                    parts.append(follow.strip())
                elif not follow.strip():
                    continue
                else:
                    break
            return " ".join(parts).strip() or None
        return _unquote(raw) or None
    return None


def _strip_comments_on_line(line: str, in_comment: bool) -> tuple[str, bool, bool]:
    """Return (visible text outside HTML comments, new in_comment, whether a comment touched the line). In one pass: a
    line may hold a hundred thousand openings without an end."""
    visible, at, touched = [], 0, in_comment
    while True:
        if in_comment:
            close = line.find("-->", at)
            if close == -1:
                break
            at, in_comment = close + 3, False
        opened = line.find("<!--", at)
        if opened == -1:
            visible.append(line[at:])
            break
        visible.append(line[at:opened])
        at, in_comment, touched = opened + 4, True, True
    return "".join(visible), in_comment, touched


def scan_structure(text: str) -> Structure:
    """Scan a Markdown text once for front matter, title and headings (ATX and Setext)."""
    normalized = normalize_text(text)
    lines = normalized.split("\n")
    front_end, front_title = _scan_front_matter(lines)
    headings: list[Heading] = []
    fence_char: str | None = None
    fence_len = 0
    in_comment = False
    para_start: int | None = None
    para_lines: list[str] = []

    for index in range(front_end, len(lines)):
        raw = lines[index]
        if fence_char is not None:
            close = _FENCE_CLOSE_RE.match(raw)
            if close and close.group(1)[0] == fence_char and len(close.group(1)) >= fence_len:
                fence_char = None
                fence_len = 0
            continue

        visible, in_comment, touched_comment = _strip_comments_on_line(raw, in_comment)
        if not visible.strip():
            para_start = None
            para_lines = []
            continue

        opener = _FENCE_OPEN_RE.match(visible)
        if opener:
            marker, info = opener.group(1), opener.group(2)
            if marker[0] == "~" or "`" not in info:
                fence_char = marker[0]
                fence_len = len(marker)
                para_start = None
                para_lines = []
                continue

        atx = _ATX_RE.match(visible)
        if atx:
            title = _ATTRIBUTES_RE.sub("", (atx.group(2) or "").strip())
            if title:
                headings.append(Heading(index, len(atx.group(1)), title))
            para_start = None
            para_lines = []
            continue

        if para_lines:
            setext = _SETEXT_RE.match(visible)
            if setext:
                level = 1 if setext.group(1)[0] == "=" else 2
                title = _ATTRIBUTES_RE.sub("", " ".join(part.strip() for part in para_lines).strip())
                if title and para_start is not None:
                    headings.append(Heading(para_start, level, title))
                para_start = None
                para_lines = []
                continue

        if (touched_comment or visible.startswith(("    ", "\t"))
                or visible.lstrip(" ").startswith(">") and len(visible) - len(visible.lstrip(" ")) <= 3
                or _LIST_RE.match(visible)
                or _THEMATIC_RE.match(visible)):
            para_start = None
            para_lines = []
            continue

        if para_start is None:
            para_start = index
        para_lines.append(visible)

    return Structure(lines=lines, front_end=front_end, front_title=front_title, headings=headings)


def _slice_change_size(before: list[str], after: list[str]) -> int:
    """Fast character-volume estimate of the difference between two line slices."""
    if before == after:
        return 0
    start = 0
    end_b, end_a = len(before), len(after)
    limit = min(end_b, end_a)
    while start < limit and before[start] == after[start]:
        start += 1
    while end_b > start and end_a > start and before[end_b - 1] == after[end_a - 1]:
        end_b -= 1
        end_a -= 1
    return (sum(len(line) + 1 for line in before[start:end_b])
            + sum(len(line) + 1 for line in after[start:end_a]))


def _sections(structure: Structure) -> list[tuple[str | None, int, int]]:
    """Partition `structure.lines` into `(label, start, end)` slices."""
    total = len(structure.lines)
    items: list[tuple[str | None, int, int]] = []
    if structure.front_end > 0:
        items.append(("__front__", 0, structure.front_end))
    headings = structure.headings
    if not headings:
        items.append((None, structure.front_end, total))
        return items
    if headings[0].line > structure.front_end:
        items.append((None, structure.front_end, headings[0].line))
    for index, heading in enumerate(headings):
        stop = headings[index + 1].line if index + 1 < len(headings) else total
        items.append((heading.title, heading.line, stop))
    return items


def _is_top_h1_rename(prev: Structure, curr: Structure) -> bool:
    """True when the only heading change is renaming a lone top H1 and the rest of the text is unchanged."""
    if len(prev.headings) != len(curr.headings) or not prev.headings:
        return False
    p0, c0 = prev.headings[0], curr.headings[0]
    if p0.level != 1 or c0.level != 1 or p0.title == c0.title:
        return False
    if [h.title for h in prev.headings[1:]] != [h.title for h in curr.headings[1:]]:
        return False
    if sum(1 for h in prev.headings if h.level == 1) != 1 or sum(1 for h in curr.headings if h.level == 1) != 1:
        return False
    # Check that lines before the H1 and after the H1 (allowing for 1-line ATX or 2-line Setext) match.
    if prev.lines[:p0.line] != curr.lines[:c0.line]:
        return False
    p_after = p0.line + (2 if p0.line + 1 < len(prev.lines) and _SETEXT_RE.match(prev.lines[p0.line + 1]) else 1)
    c_after = c0.line + (2 if c0.line + 1 < len(curr.lines) and _SETEXT_RE.match(curr.lines[c0.line + 1]) else 1)
    return prev.lines[p_after:] == curr.lines[c_after:]


def summarize_change(
    previous: str | None,
    current: str,
    *,
    prev_structure: Structure | None = None,
    curr_structure: Structure | None = None,
) -> dict[str, str | None]:
    """Compare `current` against `previous` and return `{"what": ..., "heading": ...}`."""
    if previous is None:
        return {"what": "first", "heading": None}
    prev_norm = normalize_text(previous)
    curr_norm = normalize_text(current)
    if prev_norm == curr_norm:
        return {"what": "same", "heading": None}

    prev_s = prev_structure if prev_structure is not None else scan_structure(prev_norm)
    curr_s = curr_structure if curr_structure is not None else scan_structure(curr_norm)

    if (prev_s.front_title != curr_s.front_title
            and (prev_s.front_title is not None or curr_s.front_title is not None)
            and prev_s.lines[prev_s.front_end:] == curr_s.lines[curr_s.front_end:]):
        return {"what": "title", "heading": None}

    if _is_top_h1_rename(prev_s, curr_s):
        return {"what": "title", "heading": None}

    prev_titles = [h.title for h in prev_s.headings]
    curr_titles = [h.title for h in curr_s.headings]
    prev_counts = Counter(prev_titles)
    curr_counts = Counter(curr_titles)

    # First added heading in document order
    seen_curr: Counter[str] = Counter()
    for title in curr_titles:
        seen_curr[title] += 1
        if seen_curr[title] > prev_counts[title]:
            return {"what": "added", "heading": title}

    # First deleted heading in document order
    seen_prev: Counter[str] = Counter()
    for title in prev_titles:
        seen_prev[title] += 1
        if seen_prev[title] > curr_counts[title]:
            return {"what": "deleted", "heading": title}

    # Same heading multiset: find the section with the largest change.
    best_label: str | None = None
    best_size = -1
    if prev_titles == curr_titles:
        prev_sections = {label: (s, e) for label, s, e in _sections(prev_s)}
        curr_sections = {label: (s, e) for label, s, e in _sections(curr_s)}
        # Handle duplicate heading titles cleanly by walking sections in lockstep when aligned.
        p_secs = _sections(prev_s)
        c_secs = _sections(curr_s)
        if len(p_secs) == len(c_secs) and all(p[0] == c[0] for p, c in zip(p_secs, c_secs)):
            for (label, ps, pe), (_, cs, ce) in zip(p_secs, c_secs):
                size = _slice_change_size(prev_s.lines[ps:pe], curr_s.lines[cs:ce])
                if size > best_size:
                    best_size = size
                    best_label = label
        else:
            for label, cs, ce in c_secs:
                ps, pe = prev_sections.get(label, (0, 0))
                size = _slice_change_size(prev_s.lines[ps:pe], curr_s.lines[cs:ce])
                if size > best_size:
                    best_size = size
                    best_label = label
            for label, ps, pe in p_secs:
                if label not in curr_sections:
                    size = _slice_change_size(prev_s.lines[ps:pe], [])
                    if size > best_size:
                        best_size = size
                        best_label = label
    else:
        # Headings were reordered: locate the largest changed region in `curr_s`.
        start = 0
        end_p, end_c = len(prev_s.lines), len(curr_s.lines)
        limit = min(end_p, end_c)
        while start < limit and prev_s.lines[start] == curr_s.lines[start]:
            start += 1
        while end_p > start and end_c > start and prev_s.lines[end_p - 1] == curr_s.lines[end_c - 1]:
            end_p -= 1
            end_c -= 1
        for label, cs, ce in _sections(curr_s):
            overlap_start = max(cs, start)
            overlap_end = min(ce, end_c)
            if overlap_end > overlap_start:
                size = sum(len(line) + 1 for line in curr_s.lines[overlap_start:overlap_end])
                if size > best_size:
                    best_size = size
                    best_label = label

    if best_label == "__front__":
        if prev_s.front_title != curr_s.front_title:
            return {"what": "title", "heading": None}
        return {"what": "changed", "heading": None}
    return {"what": "changed", "heading": best_label}
