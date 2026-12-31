# Convert: arrange PDF pages

Commits: pending.

The table keeps a list of pages for each new PDF. Turn, Take Out, New PDF,
moving pages, splitting and merging change the lists in memory. Undo restores
the last arrangement. Only changed trays go to Save.

Tests: tests/trays.cjs on Windows. Before, no table held a selection. The
checks cover ranges and single pages, movement between and within trays,
undo, saved state and the effect of joining a split file again.
