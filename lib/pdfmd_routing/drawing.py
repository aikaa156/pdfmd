"""A drawing (SVG) from a stranger's file, written anew from the elements, attributes and styles that are known here.

Every program that shows a drawing reads its styles and addresses a little differently, so a check of the original can miss what one of them
finds. Here nothing of the original goes on: what is written is made of names from these lists and of values that cannot name a file, whichever
way they are read. A picture inside the drawing is decoded, looked at and encoded again. Uses `linked.only_picture` for that, and nothing of the core."""

from __future__ import annotations

import base64
import binascii
import math
import re
import textwrap
from html import escape
from urllib.parse import unquote_to_bytes
from xml.parsers import expat

ELEMENTS = frozenset("""
svg g defs symbol use path rect circle ellipse line polyline polygon text tspan textPath title desc linearGradient radialGradient stop clipPath mask
pattern marker image switch style a filter feBlend feColorMatrix feComponentTransfer feComposite feConvolveMatrix feDiffuseLighting feDisplacementMap
feDistantLight feDropShadow feFlood feFuncA feFuncB feFuncG feFuncR feGaussianBlur feMerge feMergeNode feMorphology feOffset fePointLight
feSpecularLighting feSpotLight feTile feTurbulence
""".split())
SPACES = ("http://www.w3.org/2000/svg", "")                  # a drawing without a namespace is read by some programs, too
XLINK, XML = "http://www.w3.org/1999/xlink", "http://www.w3.org/XML/1998/namespace"
NAMING = frozenset({"href", "src", "data", "base", "ping", "action", "formaction", "poster", "srcset", "srcdoc"})
MIME = ((b"\x89PNG", "image/png"), (b"\xff\xd8\xff", "image/jpeg"), (b"GIF8", "image/gif"), (b"RIFF", "image/webp"), (b"BM", "image/bmp"), (b"<", "image/svg+xml"))
DEPTH = 4                                                    # drawings inside drawings: an end against one that holds itself many times over

OWN = r"""url\(\s*(?:"#[\w.:-]+"|'#[\w.:-]+'|#[\w.:-]+)\s*\)"""
SIGNS = r"[\w\s.,#%+*/!-]"
NAMED = r"""(?<![\w-])(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch|color|color-mix|light-dark|matrix|translate[XY]?|scale[XY]?|rotate|skew[XY]?|calc|min|max|clamp
|blur|brightness|contrast|drop-shadow|grayscale|hue-rotate|invert|opacity|saturate|sepia|cubic-bezier|steps|var)\(""".replace("\n", "")
CALLED = rf"{NAMED}(?:{SIGNS}|{NAMED}{SIGNS}*\))*\)"         # one function inside another, as in drop-shadow(1px 1px rgba(...))
VALUE = re.compile(rf"""(?i)(?:{OWN}|{CALLED}|{SIGNS}|"[^"'\\\n(){{}}:;@<>]*"|'[^"'\\\n(){{}}:;@<>]*')*""")
OWN_ONLY = re.compile(r"(?i)" + OWN)
LOADS = re.compile(r"(?i)(?:url|src|image|image-set|element|expression)\s*\(|@|\\")
PROPERTY = re.compile(r"-{0,2}[A-Za-z][\w-]*")
SELECTOR = re.compile(r"""(?:[\w\s.#,:>*+~()%-]|\[[\w-]+(?:[~|^$*]?=(?:"[\w\s.-]*"|'[\w\s.-]*'|[\w-]+))?\])+""")
GROUP = re.compile(r"(?i)@(?:media|(?:-[a-z]+-)?keyframes)(?:\s*\(|\s)(?:[\w\s:).,<>=-]|(?<![\w-])\()*")
FONT = re.compile(r"""(?i)src\s*:\s*url\(\s*["']?data:([a-z]+/[a-z0-9.+-]+)(?:;charset=[\w-]+)?;base64,([A-Za-z0-9+/=\s]*)(?:["']\s*)?\)""")
FONT_WORDS = re.compile(r"(?i)\b(font-family|font-weight|font-style|font-stretch)\s*:\s*[\"']?([\w\s.%-]+)")


# What a web page inside a drawing (`foreignObject`) is made of: its words stay, as text of the drawing.
LINES = frozenset("p div br li tr h1 h2 h3 h4 h5 h6 pre blockquote section".split())
SHOWN = frozenset("img svg math object embed iframe video canvas input".split())
NUMBER = re.compile(r"\s*(-?[0-9]*\.?[0-9]+)(?:px)?\s*")
LETTER, LINE = 16, 24                                        # px: CSS's own size of a letter, and one and a half of it, which Mermaid uses


def _bare(text: str) -> str:
    """The style without its comments, with one kind of line end."""
    text, made, at = re.sub(r"\r\n?|\f", "\n", text), [], 0
    while (begin := text.find("/*", at)) >= 0:
        made.append(text[at:begin])
        end = text.find("*/", begin + 2)
        at = len(text) if end < 0 else end + 2
    return " ".join([*made, text[at:]])


def declarations(text: str) -> tuple[str, bool]:
    """The declarations of a style that are understood here, and whether one was left out."""
    kept, lost = [], False
    for piece in _bare(text).split(";"):
        name, colon, value = piece.partition(":")
        name, value = name.strip(), value.strip()
        if colon and PROPERTY.fullmatch(name) and VALUE.fullmatch(value):
            kept.append(f"{name}:{value}")
        elif piece.strip():
            lost = True
    return ";".join(kept), lost


def _font(inner: str) -> str:
    """A font that the drawing holds itself, or nothing."""
    font = FONT.search(inner)
    if font is None or "font" not in font[1].lower():
        return ""
    words = [f'{name.lower()}:"{said.strip()}"' if name.lower() == "font-family" else f"{name.lower()}:{said.strip()}" for name, said in FONT_WORDS.findall(inner)]
    return "@font-face{" + ";".join([*words, f"src:url(data:{font[1].lower()};base64,{''.join(font[2].split())})"]) + "}"


def sheet(text: str) -> tuple[str, bool]:
    """A style sheet of the rules that are understood here: simple selectors, known values, fonts that the drawing holds itself, and such rules
    inside `@media` and `@keyframes`. Read once from its beginning to its end."""
    text = _bare(text).replace("<!--", " ").replace("-->", " ")
    lost, words, made = "@import" in text.lower(), "", [[]]
    inside: list[str] = []                                   # the beginnings of the rules that are open; "" for one that is left out
    for token in [*re.split(r"([{}])", text), *"}" * max(0, text.count("{") - text.count("}"))]:
        if token == "{":
            begin = words.rpartition(";")[2].strip()
            group = GROUP.fullmatch(begin) and len(inside) < DEPTH
            if (inside and not GROUP.fullmatch(inside[-1])) or not (group or begin.lower() == "@font-face" or SELECTOR.fullmatch(begin)):
                begin, lost = "", True
            inside.append(begin)
            made.append([])
        elif token == "}" and inside:
            begin, within = inside.pop(), made.pop()
            if begin.lower() == "@font-face":
                rule = _font(words)
                lost = lost or not rule
            elif GROUP.fullmatch(begin):
                rule = begin + "{" + "".join(within) + "}" if within else ""
            else:
                kept, gone = declarations(words) if begin else ("", False)
                lost, rule = lost or gone, begin + "{" + kept + "}" if kept else ""
            made[-1].extend([rule] if rule else [])
        elif token != "}":
            words = token
            continue
        words = ""
    return "\n".join(made[0]), lost


def _as_text(page: dict) -> str | None:
    """The words of a web page inside the drawing as text in the middle of its box. None when they have no place."""
    lines = [line for line in (" ".join("".join(line).split()) for line in page["lines"]) if line]
    place = [NUMBER.fullmatch(page["given"].get(name, "0")) for name in ("x", "y", "width", "height")]
    if not lines:
        return ""
    if None in place:
        return None
    x, y, width, height = (float(number[1]) for number in place)
    rows, longest = min(round(height / LINE), 1000), max(map(len, lines))
    if len(lines) == 1 and rows > 1 and longest * LETTER * 0.4 > width:      # a web page breaks a long line by itself, a drawing does not
        lines = textwrap.wrap(lines[0], max(1, math.ceil(longest / rows * 1.1)))
    middle = f"{x + width / 2:g}"
    parts = [f'<tspan x="{middle}" dy="{0.35 - 0.6 * (len(lines) - 1) if at == 0 else 1.2:g}em">{escape(line, quote=False)}</tspan>' for at, line in enumerate(lines)]
    colour = f' style="fill:{escape(page["colour"])}"' if page["colour"] else ""
    return f'<text x="{middle}" y="{y + height / 2:g}" text-anchor="middle" stroke="none"{colour}>{"".join(parts)}</text>'


def _held(address: str, depth: int) -> str | None:
    """A `data:` picture written anew, or None."""
    from .linked import only_picture

    head, comma, body = address.strip().partition(",")
    if not comma or depth >= DEPTH:
        return None
    try:
        data = base64.b64decode("".join(unquote_to_bytes(body).decode("ascii").split()), validate=True) if re.search(r"(?i);\s*base64\s*$", head) else unquote_to_bytes(body)
    except (binascii.Error, ValueError):
        return None
    data, _ = only_picture(data, depth + 1)
    kind = next((kind for begin, kind in MIME if data.startswith(begin)), None)
    return f"data:{kind};base64,{base64.b64encode(data).decode('ascii')}" if data and kind else None


def drawn_anew(data: bytes, depth: int = 0) -> tuple[bytes, list[str]]:
    """The drawing, and "a style" or an address for each thing that would have loaded something. Raises when it cannot be read or is none."""
    made, left, open_, words, silent = [], [], [], [], 0
    page, choices = None, []                                 # the web page that is being read, and for each open <switch> what it has shown
    parser = expat.ParserCreate(namespace_separator=" ")
    parser.buffer_text = True

    def attributes(name: str, given: dict) -> str:
        said, address = [], {}
        for key, value in given.items():
            space, _, plain = key.rpartition(" ")
            if plain.lower() in NAMING:
                if plain != "href" or space not in ("", XLINK) or name == "a":
                    left.extend([value] if plain.lower() not in ("href", "base") else [])
                    continue
                value = value.strip()
                if not re.fullmatch(r"#[\w.:-]+", value):
                    picture = _held(value, depth) if name == "image" and value.lower().startswith("data:") else None
                    if picture is None:
                        left.append(value[:60])
                        continue
                    value = picture
                address[space] = value
            elif space == XML and plain in ("space", "lang"):
                said.append(f' xml:{plain}="{escape(value)}"')
            elif space or plain.lower().startswith("on") or not re.fullmatch(r"[A-Za-z][\w-]*", plain):
                continue
            elif plain.lower() == "style":
                value, lost = declarations(value)
                left.extend(["a style"] if lost else [])
                said.append(f' style="{escape(value)}"' if value else "")
            elif LOADS.search(OWN_ONLY.sub("", value)) and re.search(r"[(\\]", value):
                left.append("a style")
            else:
                said.append(f' {plain}="{escape(value)}"')
        if address:                                          # many drawings say it twice, for old and new readers; the new name counts
            said.append(f' xlink:href="{escape(address.get("", address.get(XLINK, "")))}"')
        return "".join(said)

    def start(full, given):
        nonlocal silent, page
        space, _, name = full.rpartition(" ")
        if not open_ and not silent and (name != "svg" or space not in SPACES):
            raise ValueError("this is no drawing")
        if silent or space not in SPACES or name not in ELEMENTS:
            silent += 1
            if silent == 1 and name == "foreignObject" and space in SPACES:
                if open_[-1] == "switch":                    # what follows it is for programs that show no web page
                    choices[-1]["page"] = True
                else:
                    page = {"given": given, "lines": [[]], "colour": "", "hushed": 0}
            elif page is not None:
                page["hushed"] = page["hushed"] or (silent if name in ("style", "script", "title") else 0)
                if name in SHOWN:
                    left.append("a picture in a web page")
                if name in LINES:
                    page["lines"].append([])
                colour = re.search(r"(?i)(?<![\w-])color\s*:([^;]*)", given.get("style", ""))
                if colour and not page["colour"] and VALUE.fullmatch(colour[1].strip()):
                    page["colour"] = colour[1].strip()
            return
        if open_ and open_[-1] == "style":
            silent += 1
            return
        if choices and open_[-1] == "switch":
            choices[-1]["shown"] = True
        if name == "switch":
            choices.append({"page": False, "shown": False})
        open_.append(name)
        root = ' xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"' if len(open_) == 1 else ""
        made.append(f"<{'g' if name == 'a' else name}{root}{'' if name == 'style' else attributes(name, given)}>")

    def stop(full):
        nonlocal silent, page
        if silent:
            silent -= 1
            if page is not None:
                if page["hushed"] > silent:
                    page["hushed"] = 0
                if full.rpartition(" ")[2] in LINES:
                    page["lines"].append([])
                if not silent:
                    text, page = _as_text(page), None
                    left.extend(["words in a web page"] if text is None else [])
                    made.append(text or "")
            return
        name = open_.pop()
        if name == "switch":
            choice = choices.pop()
            left.extend(["words in a web page"] if choice["page"] and not choice["shown"] else [])
        if name == "style":
            text, lost = sheet("".join(words))
            words.clear()
            left.extend(["a style"] if lost else [])
            made.append(escape(text, quote=False))
        made.append(f"</{'g' if name == 'a' else name}>")

    def characters(text):
        if page is not None and not page["hushed"]:
            page["lines"][-1].append(text)
        if not silent and open_:
            (words if open_[-1] == "style" else made).append(text if open_[-1] == "style" else escape(text, quote=False))

    def entity(name, parameter, value, *_):
        if value is None:
            raise ValueError(f"the picture takes {name} from another file")

    def declared(*_):
        raise ValueError("the drawing gives its tags attributes that do not stand in them")

    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = start, stop, characters
    parser.EntityDeclHandler, parser.AttlistDeclHandler = entity, declared
    parser.Parse(data, True)
    drawing = "".join(made).encode("utf-8")
    expat.ParserCreate(namespace_separator=" ").Parse(drawing, True)         # what cannot be read here stops the program that comes next
    return drawing, list(dict.fromkeys(left))
