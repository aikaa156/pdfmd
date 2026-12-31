# Convert: arrange PDF pages

Commits: `2e973f47`.

The table keeps a list of pages for each new PDF. Turn, Take Out, New PDF,
moving pages, splitting and merging change the lists in memory. Undo restores
the last arrangement. Only changed trays go to Save.

Tests: tests/trays.cjs on Windows. Before, no table held a selection. The
checks cover ranges and single pages, movement between and within trays,
undo, saved state and the effect of joining a split file again.

# PDF tools: a drop in a browser

Commits: pending.

PDF uploads for the table are private. A batch with any of these uploads
produces downloads, with no file written to the project. Ordinary outside
conversion still refuses PDFs.

Tests: test_outside.py first got a refusal for a table upload. It now reads
a turned page from the download and checks that the project is empty.
