# Colophon reader and longer-term work

Checked against pdfmd 3.36.3 and Colophon 0.6.9.

Temporary supplement to [Colophon](../colophon.md). The first two reader checkpoints
are implemented. [Printing](printing.md) is next. Later sections describe proposals
for review. They do not change the project backlog or release policy.

## Where the reader lives

Follow a PDF argument through CommandLineTarget.cs and the Windows host into
gui/web/js/app.js. Opening a file should go straight to its pages without restoring
a project or giving the reader access to neighbouring files. Keep generated output
read-only and offer Mark Up a Copy. The existing project and Studio views stay available.

| Responsibility | Current implementation |
| --- | --- |
| Window and document lifetime | gui/win, WPF on .NET Framework 4.8 with WebView2. The host groups documents, remembers the new-tab preference and can move a tab to a new window. Keep the server, dirty state and history with the document. |
| Shared controls | gui/web/js/reader.js and gui/web/css/app.css. Keep platform operations behind host capabilities so the page can run in a browser. The native Mac viewer has its own implementation. |
| Reading | pdfview.js and pdffind.js use PDF.js for page views, selection, search and navigation. Keep rendering bounded to nearby pages. |
| Editing | marks.js handles mark geometry and reader-notes.js handles inline editing. lib/pdfmd_serve/marks.py and reader_text.py write PDF annotations. |
| Save As | MainWindow.SaveAs.cs owns the destination picker and file replacement. Pass document bytes in chunks. A browser offers a downloaded copy. |
| Portable distribution | gui/portable packages the Windows host, private interpreter, pdfmd and reader dependencies. Test the extracted package separately from a checkout. |

## Checkpoint 1 — reading and drawing

At 1280 × 800 effective pixels, use a 40 px tab row (#e9e9ec), 34 px active tab,
28 px inactive tabs and 46 px toolbar (#fbfbfc). Use a 1 px divider (#d9d9de),
#e3e3e7 behind the paper and #0a64d8 for selection. Use system typography
(13/18 and 12/16, Segoe UI Variable or Segoe UI on Windows). Keep shared icons
16 px in 32 px buttons. Native window controls occupy 46 × 40 each.

Keep contents, tools, undo/redo and the active tool options together. Centre the
page and zoom controls 48 px right of the midpoint at full width. Keep find,
print, save and more actions reachable. As space runs out, collapse zoom buttons
and move tool options to a menu. Switching tools must leave the page steady.

- Offer outline and thumbnails, page entry and total, jump history, search results
  and next/previous matches. Exercise a document without bookmarks.
- Keep vertical, horizontal and paged navigation independent of single pages,
  spreads and a separate cover. Rotation is a view change. Preserve the reading
  anchor when resizing or changing layout. Use the same viewport transform for
  links, text, search, hit testing and strokes.
- Offer automatic, width, whole page and actual size plus manual zoom. For a
  viewport W × H and page w × h at 100%, start upright pages at width
  min(w, max(0.75W, min(800, W − 48))). Landscape scale is
  min(1, (W − 96)/w, (H − 40)/h). Leave 20 px above the first page. Check
  per-file manual zoom restoration separately from automatic fitting.
- Keep Select, highlighter, pen, text, eraser, undo and redo in order. Escape or
  a second click on the active tool returns to Select outside an editor or menu.
  Highlight selected text and allow freehand strokes elsewhere. Preserve the
  four quick colours per tool alongside custom colours and opacity. Default
  highlighting uses 50% multiply. Pen presets are 1.4, 2.6 and 4.4 points.
  Keep the chosen style visible and remembered.

## Checkpoint 2 — notes and safe saving

Click to type, drag to move, resize with either width handle, double-click to
edit and Delete to remove. Keep multiline text, undo, font, colour and the
10–36 point size menu (initially 14). Save Highlight, Ink and FreeText as
editable annotations. Embed DejaVu Sans with Unicode mapping for Russian and
Kazakh, including ә ғ қ ң ө ұ ү һ і. A custom face can use a raster appearance
with embedded fallback. Another editor may substitute the face. Reuse identical
compressed font streams. Different encoders can still produce duplicate fonts.

Show a dirty dot until hover and offer Save, Don't Save and Cancel on close.
Ctrl+S saves the current file. Ctrl+Shift+S on Windows writes a temporary copy,
commits it and continues in the destination tab with a new restricted server.
A second Save must affect only the new file. Exercise cancellation, conflicts,
read-only destinations and interrupted writes without discarding pending edits.
Incremental updates can retain erased content. Erasure provides no redaction.

## Reader acceptance still to complete

Start changes with a failing regression test, verify the failure, then run the
focused test and neighbouring suites. Use tests/reader-browser.cjs, the web and
serve tests, Windows self-tests and --smoke-reader. Automated picker responses
do not cover real dialogs. Use disposable documents and isolated settings.

1. Exercise direct launch and Explorer Open With, three files, tab detachment,
   both new-file preferences, switching and closing dirty documents. Check
   fullscreen exit, keyboard focus, accessible names and shortcuts. Let the
   user choose file associations.
2. Save, close, reopen, edit an old note, move a mark and delete an old stroke.
   Save again and inspect appearance and text in independent viewers including
   Edge and Acrobat where available. Compare the original bytes after Save As.
3. Check mixed sizes, intrinsic rotation, odd spreads, long files, broken and
   protected PDFs. Check pen, touch, mouse, dark mode and 900 px width at
   100%, 125%, 150% and 200%. Compare the five reading, drawing and saving
   states and two print states at equal scale. Keep captures outside the tree.
4. Verify English, Russian and Kazakh, system language and explicit override.
   Arrange native review of Kazakh labels. Check browser fallbacks and native
   hosts separately before claiming parity. Record skipped checks.

## Later proposals

### Reader options

Keep the tools in a replaceable component. An optional side-mounted pen palette
needs a separate design review. Evaluate eraser cursor and size with stylus
testing. Read-aloud and translation are deferred.

### Small offline base and optional tools

Keep the portable path for evaluation. The Windows host still needs WebView2
and Framework 4.8. Check both before install. The compiled host still runs
pdfmd through Python. Include a private interpreter, pypdf, PDF.js, editor
assets and inkmd. Opening a PDF needs no Pandoc. The full Studio live preview
still needs Pandoc. Prototype a clearly labelled basic preview using the
existing lightweight renderer, package its assets and check block positions,
scroll sync, HTML safety, images, tables, mathematics and citations. Report a
failed Pandoc run instead of silently changing renderers.

Offer detected tools first. Show download and installed sizes before selecting
Pandoc, Typst, TeX, LibreOffice, Calibre or OCR. Resolve route dependencies,
including Pandoc for the normal Typst route. Discover batchocr independently
with its language packs, Tesseract and Poppler where needed. Use a separate
managed environment for Python extras. Keep the embedded runtime immutable.
Verify licences, versions and checksums, stage upgrades and test interruption,
rollback, repair and removal without touching externally managed tools.
Exercise a clean offline machine without system Python or document tools.

### Markdown after reader acceptance

Preserve the existing split Studio, its five arrangements, splitter, Live/PDF/Log
views and source mapping. Add inline Markdown editing with formatting revealed
at the caret. Offer a persistent double-click choice between inline and split
editing. Both views share one source buffer, undo history, selection, scroll
anchor, shortcuts, typography and dirty state. Switching views must never
rewrite Markdown. Round-trip front matter, links, tables, fenced code, math,
extensions and unknown syntax. Test preview synchronisation and recovery.

## Folding these notes into the main design

Move accepted reader behaviour and remaining decisions into colophon.md and
component choices into [installation](../install.md). Reconcile open items with
the project backlog, document build steps, dependencies, licences and known
limitations, then remove this supplement once its contents are accounted for.
Keep test fixtures, binaries and machine-specific records out of this folder.
