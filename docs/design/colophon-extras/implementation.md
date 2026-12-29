# How a reader becomes inactive

The scroll container is the coordinate system for page jumps, the current
page and the set of pages to render. A relatively positioned wrapper around
each vertical spread made the page's offset relative to its own row. Pages
then appeared to start at the same height. A document could request hundreds
of canvases while showing one page. The centring adjustment now sits on the
page itself. The spread stays in normal flow.

On Windows the outgoing window sends a visibility update when hidden. The
incoming window and a newly ready page synchronise to actual visibility.
Hiding cancels pending page renders, releases canvas backing stores and asks
PDF.js to clean page resources. A hidden resize cannot restart rendering.
Showing the tab renders the nearby pages again. The WebView2 low-memory hint
keeps scripts available for saves and close confirmation.

The PDF.js document, text layer, selection, marks, undo stack and file-scoped
server stay with the window. A detached tab can continue using them. No
document content or passwords are serialised to free memory. The shell still
pays for a separate WebView and interpreter per file. A shared backend would
need per-document authorisation, lifetime and failure isolation before it
could replace that boundary.

The shared Studio module gui/web/js/pdfview.js gains a visibility hook. Only
the standalone reader calls it. The stale-render check also applies to Studio.
The centring rule is limited to the vertical standalone reader. No server,
mark format or file-access rules change.

## Regression checks

- Run node tests/reader-browser.cjs with the Python executable as its first
  argument and Playwright available. Before the change the vertical offsets
  assertion failed and a hidden tab retained its canvas. Check the first and
  last pages, resize while hidden, quick returns, dirty state, undo, redo and
  denied sibling requests.
- Run the packaged Windows host with --smoke-reader in a disposable profile.
  The unmodified host failed the canvas check (41). The memory target check
  failed separately (44) before the hint was added. The final run passed
  including detach, cancelled close, Save As and forwarding.
- Run unittest modules test_pdf_reader, test_portable, test_colophon_version,
  test_web and test_serve from tests. The focused run passed 162 checks with
  18 skips. Repeating test_portable and test_pdf_reader with Pandoc absent
  passed seven checks. The broader run overlapped the start of the final
  short-document benchmark. Measurements count only the reader process tree.
