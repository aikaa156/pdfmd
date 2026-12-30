"""A drawing (SVG) from a stranger's file, written anew from the elements, attributes and styles that are known here.

Every program that shows a drawing reads its styles and addresses a little differently, so a check of the original can miss what one of them
finds. Here nothing of the original goes on: what is written is made of names from these lists and of values that cannot name a file, whichever
way they are read. A picture inside the drawing is decoded, looked at and encoded again. Uses `linked.only_picture` for that, and nothing of the core."""

from __future__ import annotations

import base64
import binascii
import re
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
CALLED = r"(?:rgba?|hsla?|matrix|translate[XY]?|scale[XY]?|rotate|skew[XY]?|calc|blur|brightness|contrast|grayscale|invert|opacity|saturate|sepia|var)\([\w\s.,%#+*/-]*\)"
VALUE = re.compile(rf"""(?i)(?:{OWN}|{CALLED}|{SIGNS}|"[\w\s.,#%+*/!-]*"|'[\w\s.,#%+*/!-]*')*""")
OWN_ONLY = re.compile(r"(?i)" + OWN)
LOADS = re.compile(r"(?i)(?:url|src|image|image-set|element|expression)\s*\(|@|\\")
PROPERTY = re.compile(r"-{0,2}[A-Za-z][\w-]*")
SELECTOR = re.compile(r"""(?:[\w\s.#,:>*+~()-]|\[[\w-]+(?:[~|^$*]?=(?:"[\w\s.-]*"|'[\w\s.-]*'|[\w-]+))?\])+""")
OTHER_RULES = re.compile(r"@(?!font-face\b)[\w-]+[^{};]*(?:;|\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}|$)", re.I)
RULE = re.compile(r"([^{};]*)\{([^{}]*)\}")
FONT = re.compile(r"""(?i)src\s*:\s*url\(\s*["']?data:([a-z]+/[a-z0-9.+-]+)(?:;charset=[\w-]+)?;base64,([A-Za-z0-9+/=\s]*)["']?\s*\)""")
FONT_WORDS = re.compile(r"(?i)\b(font-family|font-weight|font-style|font-stretch)\s*:\s*[\"']?([\w\s.%-]+)")


def declarations(text: str) -> tuple[str, bool]:
    """The declarations of a style that name nothing outside, and whether one that may was left out."""
    kept, lost = [], False
    for piece in text.split(";"):
        name, colon, value = piece.partition(":")
        name, value = name.strip(), value.strip()
        if colon and PROPERTY.fullmatch(name) and VALUE.fullmatch(value):
            kept.append(f"{name}:{value}")
        elif LOADS.search(OWN_ONLY.sub("", piece)):
            lost = True
    return ";".join(kept), lost


def sheet(text: str) -> tuple[str, bool]:
    """A style sheet of the rules that are understood here: simple selectors, known values, and fonts that the drawing holds itself."""
    text = re.sub(r"/\*.*?(?:\*/|$)", " ", re.sub(r"\r\n?|\f", "\n", text), flags=re.S).replace("<!--", " ").replace("-->", " ")
    lost = any(LOADS.search(rule[1:]) for rule in OTHER_RULES.findall(text)) or bool(re.search(r"(?i)@import", text))
    made = []
    for selector, inner in RULE.findall(OTHER_RULES.sub(" ", text)):
        selector = selector.strip()
        if selector.lower() == "@font-face":
            font = FONT.search(inner)
            if font is None or "font" not in font[1].lower():
                lost = True
                continue
            words = [f'{name.lower()}:"{said.strip()}"' if name.lower() == "font-family" else f"{name.lower()}:{said.strip()}" for name, said in FONT_WORDS.findall(inner)]
            made.append("@font-face{" + ";".join([*words, f"src:url(data:{font[1].lower()};base64,{''.join(font[2].split())})"]) + "}")
        elif SELECTOR.fullmatch(selector):
            kept, gone = declarations(inner)
            lost = lost or gone
            if kept:
                made.append(selector + "{" + kept + "}")
        else:
            lost = lost or LOADS.search(OWN_ONLY.sub("", inner)) is not None
    return "\n".join(made), lost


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
    parser = expat.ParserCreate(namespace_separator=" ")
    parser.buffer_text = True

    def attributes(name: str, given: dict) -> str:
        said = []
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
                said.append(f' xlink:href="{escape(value)}"')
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
        return "".join(said)

    def start(full, given):
        nonlocal silent
        space, _, name = full.rpartition(" ")
        if not open_ and not silent and (name != "svg" or space not in SPACES):
            raise ValueError("this is no drawing")
        if silent or space not in SPACES or name not in ELEMENTS:
            if not silent and name == "foreignObject":
                left.append("a part that is a web page")
            silent += 1
            return
        if open_ and open_[-1] == "style":
            silent += 1
            return
        open_.append(name)
        root = ' xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"' if len(open_) == 1 else ""
        made.append(f"<{'g' if name == 'a' else name}{root}{'' if name == 'style' else attributes(name, given)}>")

    def stop(_):
        nonlocal silent
        if silent:
            silent -= 1
            return
        name = open_.pop()
        if name == "style":
            text, lost = sheet("".join(words))
            words.clear()
            left.extend(["a style"] if lost else [])
            made.append(escape(text, quote=False))
        made.append(f"</{'g' if name == 'a' else name}>")

    def characters(text):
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
    return "".join(made).encode("utf-8"), list(dict.fromkeys(left))
