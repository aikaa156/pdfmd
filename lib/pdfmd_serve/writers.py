"""Built-in writers for Convert. Only names from the command's own tables can reach a build."""

from __future__ import annotations

import shutil

from pdfmd_base import bound
from pdfmd_bridge import converters
from pdfmd_engines import LATEX_ENGINES, builtin_engine_order, native

from .core import ApiError, export_formats


def available(studio, name):
    if name == "inkmd":
        return native.inkmd_vendored()
    if name == "md2pdf":
        return native.md2pdf_available()
    if studio.which is not shutil.which or bound() is None:
        return bool(studio.which(name))
    return bool(bound().engine_executable(name))


def catalogue(studio, rows):
    tables = converters.builtins()
    titles = {r["id"][4:]: r["title"] for r in rows if r["id"].startswith("pdf:")}
    titles["pandoc"] = "Pandoc"
    pdf = list(dict.fromkeys((*builtin_engine_order(), *native.NATIVE_ENGINES)))
    known = {}

    def entry(name):
        if name not in known:
            known[name] = {"name": name, "title": titles.get(name, name), "found": available(studio, name)}
        return known[name]

    def names(row):
        words = row["pdfmd"]
        if words[0] != "-t":
            return ()
        if words[1] == "pdf":
            if "-e" in words:
                return ()
            return [n for n in pdf if "-p" not in words or n in LATEX_ENGINES]
        return tables.get(converters.output_name(words[1]), ())

    return [{**row, "programs": [entry(n) for n in names(row)]} for row in rows]


def choose(studio, row, name):
    choices = next(r["programs"] for r in catalogue(studio, export_formats()) if r["id"] == row["id"])
    chosen = next((p for p in choices if p["name"] == name), None)
    if chosen is None:
        raise ApiError(400, "program", "Choose one of the programs listed for this format.")
    if not chosen["found"]:
        raise ApiError(409, "converter-missing", f"{chosen['title']} is not available. Choose another program.")
    target = row["pdfmd"][1]
    extra = ["-e", name] if target == "pdf" else ["--converter", f"{converters.output_name(target)}={name}"]
    return {**row, "pdfmd": [*row["pdfmd"], *extra]}
