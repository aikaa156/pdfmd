"""The command-line side of `--serve` and `--api`: the project's main document and the files pdfmd discovers beside it, the live
view's filters, the JSON core built for a folder, and the two commands.

Moved out of `pdfmd.py` unchanged (v3.33.7). `core` is the `pdfmd` module (unrelated to this package's own `core.py`),
bound when the module is first loaded (the first binding wins); the pdfmd names the code uses are read as `core.X` when it runs.
The package's own parts (`Core`, `run`), `pdfmd_web`, `pdfmd_lua` and the ranking classes are imported inside the functions, as
they were, so this module stays light.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import time
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from typing import Iterator

from pdfmd_base import core


def _project_markdown(folder: Path, candidate: Path) -> tuple[Path, str, int] | None:
    from .core import ApiError, project_path

    try:
        path, _ = project_path(folder, candidate.name)
        if path.suffix.casefold() not in (".md", ".markdown"):
            return None
        extra_flags = getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with open(path, encoding="utf-8-sig", opener=lambda name, flags: os.open(name, flags | extra_flags)) as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or project_path(folder, candidate.name)[0] != path:
                return None
            if not os.path.samestat(opened, path.stat()):
                return None
            return path, stream.read(), opened.st_mtime_ns
    except (ApiError, OSError, UnicodeError, RuntimeError):
        return None


def serve_main_document(folder: Path) -> tuple[Path | None, str, list[Path]]:
    """The document a bare `pdfmd` builds in ``folder`` and why, for the web UI's project view (the data of `which_command`, not its text)."""
    folder = folder.resolve()
    candidates = sorted(folder.glob("*.md"), key=lambda path: path.name.casefold())
    options, heads, modified, assembled = {}, {}, {}, set()
    head_size = core.load_package("pdfmd_lookup").LOOKUP_HEAD_BYTES
    for candidate in candidates:
        observed = _project_markdown(folder, candidate)
        if observed is None:
            continue
        path, text, mtime = observed
        if path in modified:
            continue
        modified[path] = mtime
        if len(candidates) > 1:
            options[path] = core.frontmatter_pdfmd_options(path, text=text)
            heads[path] = text[:head_size]
            if core.is_assembled_text(text):
                assembled.add(path)
    files = list(modified)
    if not files:
        return None, "there is no Markdown file in the folder", []
    if len(files) == 1:
        return files[0], "the only Markdown file in the folder", []
    from pdfmd_ranking import MISSING, Candidate, Ranking, RankingError, choose
    try:
        layers, own = core.ranking_layers(files, document_options=options, modified=modified)
        ranking = Ranking.from_layers(layers)
    except RankingError as error:
        return None, f"ranking: {error}", []
    ranking.warnings += core.ranking_clashes(layers, own)
    if not core.priority_enabled(folder):
        return None, "bare pdfmd stops with the list of Markdown files here (--no-auto priority)", []
    sources = core.source_markdown(files, is_assembled=lambda path: path in assembled)
    if not sources:
        return None, "there is no source Markdown file in the folder", []
    ranked = []
    for path in sources:
        value, where = core.document_priority(path, head=heads[path])
        ranked.append(Candidate(path, value, where or "priority", modified[path]))
    # Without the outputs pdfmd made from another document that may be proposed here, as bare `pdfmd` does (`source_markdown`). Its
    # `skip_never` would open the files again, so the priorities read above say which documents are left out.
    builds = core.load_package("pdfmd_buildinfo.build")
    allowed = [item.path for item in ranked if item.value is MISSING or ranking.read(item.value).kind != "excluded"]
    kept = builds.without_copies(sources, builds.written_outputs(files), allowed)
    ranked = [item for item in ranked if item.path in kept]
    choice = choose(ranked, ranking, show=core.display_path)
    if choice.winner is None:
        return None, choice.error or "no document is ranked first", choice.tied
    reason = "ranked first by pdfmd's rules" + (f" ({choice.settled_by} settled a tie)" if choice.settled_by else "")
    return choice.winner, reason, []


def _plan(path: Path, whole: bool):
    """What a build of ``path`` puts together, with ``whole`` that of the document it is a part of; None for a file of its own. What pdfmd would say on the way (a broken setting, a second document beside it)
    is for the build to say, not for a question that is asked whenever a file is opened."""
    quiet = StringIO()
    with redirect_stdout(quiet), redirect_stderr(quiet):
        try:
            return core.plan_scaffold(path, [], None, None, whole=whole)
        except (Exception, SystemExit):
            return None


def serve_document_of(path: Path) -> Path | None:
    """The document that ``path`` is a part of, as `--whole` finds it; None for any other file."""
    plan = _plan(path, whole=True)
    return plan.scaffold if plan is not None and plan.scaffold != path else None


def serve_pdf_of(path: Path) -> tuple[Path, list[Path]]:
    """Where a build of ``path`` writes its PDF, and the files that hold its text: a document's parts, or a part (`report.methods.pdf`, beside the
    document) with its document."""
    plan = _plan(path, whole=False)
    return (path.with_suffix(".pdf"), [path]) if plan is None else (plan.scaffold.with_name(plan.output_stem + ".pdf"), plan.files)


def serve_discovered(folder: Path, main: Path | None) -> list[dict]:
    """The files pdfmd would pick up beside ``main`` (metadata, bibliographies, styles), as `[{role, file}]`; a file outside the folder
    (the global metadata) carries `outside` and is written with `~`."""
    found: list[dict] = []
    try:
        directory = main.parent if main is not None else folder
        no_auto = core.effective_no_auto(main, None) if main is not None else None
        metadata = core.find_metadata(directory, [] if core.auto_disabled(no_auto, "metadata") else None,
                                      document=main, document_stem=main.stem if main else None,
                                      discover=not core.discovery_disabled(no_auto, "metadata"), no_auto=no_auto)
    except Exception:
        metadata = None
    for path in ([] if metadata is None or metadata is core.AUTO_METADATA_DISABLED
                 else [metadata] if isinstance(metadata, Path) else list(metadata)):
        try:
            found.append({"role": "metadata", "file": Path(path).resolve().relative_to(folder).as_posix()})
        except ValueError:
            found.append({"role": "metadata", "file": str(path).replace(str(Path.home()), "~", 1), "outside": True})
    for pattern, role in (("*.bib", "bibliography"), ("*.csl", "csl")):
        found += [{"role": role, "file": path.name} for path in sorted(folder.glob(pattern), key=lambda item: item.name.casefold())]
    return found


@contextmanager
def serve_live_filters(source: Path, metadata_files: list[Path]) -> Iterator[list]:
    """The Pandoc arguments the live view of ``source`` gets: core.document_filter_args(), the list every build writes, so the document's own
    syntax (CSV tables, calc, callouts, page breaks, ...) is what it is in a build and a new one needs nothing here. Only one filter is
    the live view's own, and it runs first: pdfmd_lua/sourcepos.lua puts back what the position-marking reader changed in the document."""
    try:
        import pdfmd_lua
    except ImportError:
        core.pdfmd_lua_missing()
        first = None
    else:
        first = pdfmd_lua.path("sourcepos")
    from pdfmd_filters import document_filter_scope
    from pdfmd_filters.properties import arguments as properties_arguments

    no_auto = core.effective_no_auto(source, None)
    with document_filter_scope(), core.csv_table_filter() as csv_filter:
        yield (["--lua-filter", str(first)] if first is not None else []) + core.document_filter_args(
            source, source, metadata_files, no_auto, csv_filter, []) + core.deferred(
                "pdfmd_filters.hidden", "finish_args")() + properties_arguments(source, metadata_files, no_auto) + (
                ["-M", "pdfmd-live-verbose=true"] if core.VERBOSE_OUTPUT else [])


def unsaved_place() -> Path:
    """Where a text waits that nobody has saved yet, one folder for each (unsaved.py)."""
    return core.data_root() / "studio" / "unsaved"


def archive_place() -> Path:
    """Where an opened .mdz is unpacked, one folder for each (pdfmd_mdz/workspace.py)."""
    return core.data_root() / "studio" / "mdz"


def open_archive(path: Path):
    """The working folder of the .mdz ``path``, for this process and what it starts: a new one, or the one that a crash left with unsaved text. An exit
    status when it cannot be opened, which is said then."""
    from pdfmd_mdz import route, workspace
    from pdfmd_mdz.container import MdzError

    path = Path(os.path.abspath(path.expanduser()))
    try:
        opened = workspace.resume(path, archive_place()) or workspace.open_archive(path, archive_place())
    except workspace.InUse:
        print(f"{core.display_path(path)} is open already, in another window or program", file=sys.stderr)
        return 2
    except MdzError as error:
        return route.refusal(path, error)
    except OSError as error:
        print(f"{core.display_path(path)} cannot be opened: {error.strerror or error}", file=sys.stderr)
        return 2
    opened.enter()
    return opened


def serve_core(folder: Path, *, archive=None):
    """The JSON core of `--serve` and `--api` for the project folder ``folder`` (which becomes the working folder: pdfmd's
    discovery reads it)."""
    from pdfmd_serve import Core
    from pdfmd_filters.hidden import preview_heading_ids
    from pdfmd_result.api import build_command
    from .core import MAX_FILE_MB, MAX_FILES, OUTSIDE_FILES, OUTSIDE_MB, OUTSIDE_SECONDS, PICTURE_MB, PICTURE_SECONDS, SETTINGS_SECONDS
    from .history import HISTORY_PAGE
    from .results import RESULTS, RESULTS_WARN_PERCENT
    from .unsaved import is_unsaved
    options = core.config_options()         # read before the folder becomes the working one: the setup's own settings, not a project's

    def limit(name, default, scale=1):
        value = core.option_flag_number(options.get(name))
        value = default if value is None else value
        return int(value * scale) if 0 <= value < float("inf") else None

    folder = folder.expanduser().resolve()
    os.chdir(folder)
    results = limit("serve-results", RESULTS)
    outside_ms = limit("serve-outside-seconds", OUTSIDE_SECONDS, 1000)
    picture_ms = limit("serve-picture-seconds", PICTURE_SECONDS, 1000)          # half a second is a time too, not 0
    keep, read = limit("serve-settings-seconds", SETTINGS_SECONDS), time.monotonic()

    def read_settings():
        """The settings of the folders and of the person are kept for the requests of one burst: another program may change them while the server runs."""
        nonlocal read
        now = time.monotonic()
        if keep is not None and now - read >= keep:
            read = now
            core.folder_walk.cache_clear()
            core.load_config.cache_clear()

    def render_text(document, metadata, text):
        # CommonMark supplies source positions and has no Cite nodes. Show the same plain citations as a source export.
        from pdfmd_excerpts.detach import preview_text
        text = core.csv_source(core.block_comment_source(text, document, metadata), document, metadata)
        return preview_text(document, metadata, text, core.effective_no_auto(document, None))

    def title_options(document, metadata, text):
        if core.auto_disabled(core.effective_no_auto(document, None), "title"):
            return []
        _, shifted = core.promote_bare_title(text, has_external_metadata=bool(metadata))
        return ["--shift-heading-level-by=-1"] if shifted else []

    def linked(path):
        from pdfmd_config.linked import linked_files
        return [file for reader in (path, serve_document_of(path)) if reader for file in linked_files(reader)]

    return Core(folder, pick_main=serve_main_document, discover=serve_discovered, write_bytes=core.atomic_write_bytes,
                display=lambda path: str(path).replace(str(Path.home()), "~", 1), filters=serve_live_filters,
                places=lambda: [core.cache_root(), *([archive.root / "used"] if archive else [])], linked=linked, render_text=render_text,
                metadata_order=core.pandoc_metadata_order, title_options=title_options,
                heading_ids=preview_heading_ids, max_files=limit("serve-max-files", MAX_FILES),
                max_file_bytes=limit("serve-max-file-mb", MAX_FILE_MB, 1024 * 1024),
                max_picture_bytes=limit("serve-picture-mb", PICTURE_MB, 1024 * 1024), picture_seconds=None if picture_ms is None else picture_ms / 1000,
                build_command=build_command, document_of=serve_document_of, pdf_of=serve_pdf_of, pins=core.data_root() / "studio" / "main",
                hints=core.data_root() / "studio" / "hints.json", tabs=core.data_root() / "studio" / "tabs",
                unsaved=unsaved_place() if is_unsaved(unsaved_place(), folder) else None, archive=archive,
                shares=core.data_root() / "studio" / "shared", read_settings=read_settings,
                history_page=limit("serve-history-page", HISTORY_PAGE), result_limit=None if results is None else max(1, results), result_warn=limit("serve-results-warn-percent", RESULTS_WARN_PERCENT) or 0,
                outside_files=limit("serve-outside-files", OUTSIDE_FILES), outside_bytes=limit("serve-outside-mb", OUTSIDE_MB, 1024 * 1024),
                outside_seconds=None if outside_ms is None else outside_ms / 1000)


def page_folder() -> Path:
    """The studio's page: `gui/web` of the checkout that runs, else the package `pdfmd_web`, as which a wheel and the zipapp carry it."""
    library = Path(__file__).resolve().parents[1]
    checkout = library.parent / "gui" / "web"
    if library.name == "lib" and (library.parent / "pdfmd.py").is_file() and (checkout / "index.html").is_file():
        return checkout
    import pdfmd_web
    return Path(pdfmd_web.__file__).resolve().parent


def serve_command(args) -> int:
    """`pdfmd --serve [FOLDER]`: the local server of the web UI. One JSON line on stdout says where it is. `--serve-new`: on a new text that has
    no place yet."""
    from .unsaved import new_folder
    try:
        from pdfmd_serve.shell import place
        at = place()
    except ValueError as error:
        print(f"--serve: {error}", file=sys.stderr)
        return 2
    folder = new_folder(unsaved_place()) if args.serve_new else Path(args.serve or ".").expanduser()
    archive = None
    if folder.suffix.casefold() == ".mdz" and not folder.is_dir():
        archive = open_archive(folder)
        if isinstance(archive, int):
            return archive
        folder = archive.folder
    if not folder.is_dir():
        print(f"--serve takes a folder (the project) or an .mdz: {folder} is not one", file=sys.stderr)
        return 2
    try:
        page = page_folder()
        from pdfmd_serve import run
        from pdfmd_serve.shell import MAX_REQUEST_MB, Unavailable
    except ImportError as error:
        print(f"--serve needs pdfmd's pdfmd_serve and pdfmd_web packages: {error}", file=sys.stderr)
        return 2
    # the largest request body (`serve-max-request-mb` in the config's options: MB; 0 = bodies switched off; negative = no limit), read before serve_core
    # makes the folder the working one
    megabytes = core.option_flag_number(core.config_options().get("serve-max-request-mb"))
    megabytes = MAX_REQUEST_MB if megabytes is None else megabytes
    studio = serve_core(folder, archive=archive)
    try:
        return run(studio, page, at=at,
                   max_body=(0 if megabytes == 0 else max(1, int(megabytes * 1024 * 1024)))
                   if 0 <= megabytes < float("inf") else None)
    except Unavailable as error:
        studio.close()
        print(f"--serve: {error}", file=sys.stderr)
        return 2


def _build_answer(project, raw, profile):
    """The one-shot build of `--api`: it waits and answers with the record. Over HTTP the same request starts a job (core.start_build)."""
    from . import history as serve_history
    from .core import ApiError, parse_body
    from pdfmd_result.api import build, failure

    try:
        source, engine, export = project.build_request(parse_body(raw or b""))
        if "preview" in export:
            return failure("needs_server", "A preview needs a running studio server.")
        keeps, built_version = serve_history.prepare_build(project, source)
        started = time.monotonic()
        answer = build(source, engine, profile, **export)
        if not answer.get("ok"):
            keeps = serve_history.record_failed_build(
                project, source, answer, elapsed=time.monotonic() - started, engine=engine, version_id=built_version, keeps=keeps,
            )
        return {**answer, "keeps": keeps}
    except ApiError as error:
        return failure(error.code, error.message)
    except (OSError, RuntimeError, ValueError) as error:
        return failure("path", str(error))


def _keep_answer(folder: Path, raw) -> tuple[int, dict]:
    """The first save of an unsaved text. Only here, not over HTTP: it writes outside the project."""
    from .core import API_VERSION, ApiError, filesystem_error, parse_body
    from .unsaved import is_unsaved, keep

    try:
        if not is_unsaved(unsaved_place(), folder):
            raise ApiError(409, "saved", "this folder is a project of its own, not an unsaved text")
        status, answer = 200, keep(folder.resolve(), parse_body(raw or b"") or {}, document_of=serve_document_of, write_bytes=core.atomic_write_bytes)
    except (ApiError, OSError) as error:
        error = filesystem_error(error) if isinstance(error, OSError) else error
        status, answer = error.status, {"error": error.message, "code": error.code, **error.extra}
    return status, {**answer, "api": API_VERSION}


def api_command(words: list[str], *, profile=None) -> int:
    """`pdfmd --api METHOD PATH [JSON]`: answer from the working folder, as JSON or the requested source PDF on stdout.
    JSON may be `-` for standard input. Exit 1 when the answer is an error."""
    if len(words) not in (2, 3) or words[0].upper() not in ("GET", "POST", "PUT", "DELETE"):
        print("--api takes METHOD PATH [JSON]: pdfmd --api GET /api/project", file=sys.stderr)
        return 2
    try:
        # some programs, .NET's among them, put a byte order mark before what they send
        body = (sys.stdin.read().lstrip("\ufeff") if words[2] == "-" else words[2]).encode("utf-8") if len(words) == 3 else None
    except OSError as error:
        print(f"--api: {error}", file=sys.stderr)
        return 2
    if words[0].upper() == "GET" and words[1].rstrip("/") == "/api/mdz/left":
        # what a crash left of opened archives: for the window that starts again, so it belongs to no project
        from pdfmd_mdz.workspace import look
        from .core import API_VERSION
        left, in_use = look(archive_place())
        print(json.dumps({"left": [{"archive": str(item.archive), "name": item.name} for item in left], "open": [str(path) for path in in_use], "api": API_VERSION}, ensure_ascii=False, indent=2))
        return 0
    if words[0].upper() == "POST" and words[1].rstrip("/") == "/api/share":
        from .core import API_VERSION
        print(json.dumps({"error": "a copy for sharing is made here by `pdfmd FILE.md --share OUT.mdz`: this request waits for a server that keeps the copy",
                          "code": "needs_server", "api": API_VERSION}))
        return 1
    if words[1].split("?")[0].rstrip("/") == "/api/outside":
        from .core import API_VERSION
        print(json.dumps({"error": "pdfmd converts a file from anywhere by its path here: this request is for a page, which has only a file's bytes",
                          "code": "needs_server", "api": API_VERSION}))
        return 1
    if words[0].upper() == "POST" and words[1].rstrip("/") == "/api/programs":
        from .core import API_VERSION
        print(json.dumps({"error": "a program is installed here by `pdfmd --install NAME`: this request waits for a server that goes on with the download",
                          "code": "needs_server", "api": API_VERSION}))
        return 1
    project = serve_core(Path.cwd())
    if words[0].upper() == "POST" and words[1].rstrip("/") == "/api/build":
        answer = _build_answer(project, body, profile)
        print(json.dumps(answer))
        return 0 if answer["ok"] else 1
    keeps = words[0].upper() == "POST" and words[1].rstrip("/") == "/api/unsaved"
    status, answer = _keep_answer(Path.cwd(), body) if keeps else project.handle(words[0], words[1], body)
    if not isinstance(answer, dict):
        with answer.file:
            answer.write_to(sys.stdout.buffer)
        return 0
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    print(json.dumps(answer, ensure_ascii=False, indent=2))
    return 0 if status < 400 else 1
