"""Keep a front-matter value consisting of one bare address as template data."""
import re

# Markdown reads an entity as the character, without recognising the scheme
# as an autolink. Leave explicit links, prose and indented block scalars alone.
ADDRESS = re.compile(
    r"^(?P<head>[\w.-]+:[ \t]+(?P<quote>['\"]?)https?):"
    r"(?=//[^\s'\"<>]+(?P=quote)[ \t]*(?:#[^\r\n]*)?\r?$)", re.M | re.I)


def plain_addresses(text, front_matter):
    front = front_matter.match(text)
    if not front:
        return text
    start, end = front.span("yaml")
    return text[:start] + ADDRESS.sub(r"\g<head>&#58;", text[start:end]) + text[end:]
