"""An ordered report takes explicit project files only, never a folder or a client option."""
from .core import ApiError


def selected(studio, body, names):
    invalid = ApiError(400, "chapters", "Choose two or more different Markdown files from the project.")
    if (not isinstance(names, list) or len(names) < 2 or names[0] != body.get("file") or "format" not in body
            or "outside" in body or "keep" in body or body.get("replace")):
        raise invalid
    paths = []
    for name in names:
        if not isinstance(name, str):
            raise invalid
        path, _ = studio.resolve(name)
        if path.suffix.lower() != ".md" or not path.is_file() or path in paths:
            raise invalid
        paths.append(path)
    return paths[1:]
