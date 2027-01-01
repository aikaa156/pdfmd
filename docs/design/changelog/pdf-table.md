# Convert: arrange PDF pages

Commits: `2e973f47`.

The table keeps a list of pages for each new PDF. Turn, Take Out, New PDF,
moving pages, splitting and merging change the lists in memory. Undo restores
the last arrangement. Only changed trays go to Save.

Tests: tests/trays.cjs on Windows. Before, no table held a selection. The
checks cover ranges and single pages, movement between and within trays,
undo, saved state and the effect of joining a split file again.

# PDF tools: a drop in a browser

Commits: `7622ea2f`.

PDF uploads for the table are private. A batch with any of these uploads
produces downloads, with no file written to the project. Ordinary outside
conversion still refuses PDFs.

Tests: test_outside.py first got a refusal for a table upload. It now reads
a turned page from the download and checks that the project is empty.

# Convert: the PDF table

Commits: `df63f5e1`, `ce396bae`.

PDF joins Files, All Formats and Map. The table shows page thumbnails and
keeps the originals unchanged. Pick a range with Shift and add pages with
Ctrl or Command. Alt and the arrow keys move selected pages. Each join or
split is a button. Only changed trays count towards Save.

Tests: Edge on Windows. First the PDF button was absent. The browser check
now loads three PDFs, selects and moves pages, turns one, uses Undo and the
split and merge buttons, downloads the result and saves a project PDF under
a free name. The browser keeps private results as downloads.

# Windows: keep the PDF result beside the input

Commits: `b1aaee08`, `6d1be1c0`.

The table uses the window's existing Save To choice. A PDF chosen in the
window has an upload id and a name. Only the window knows where it lies.
Undo and Show in Folder use the private receipts from the same window.

Tests: the Windows smoke check with COLOPHON_SMOKE_PDF set to a one-page
unsigned sample first saw no trays. It now gets two, joins them and finds
the result beside both unchanged files. The browser tests check a download
and a project file. A real Explorer drag and the system bin need a hand check.
