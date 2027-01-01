# One colour picker

Commits: 64d5a0c0 and the reader integration.

The reader has an editable row for each tool. The previous custom colour
moves into the row and the old key stays until the new value reads back.
The row stays available in compact windows. The last colour cannot be
removed. Regression tests cover migration, invalid codes, adding and
removing colours, the compact row and the dark reader's numeric fields.

The shared picker adapts the maintainer's draft. It offers a grid,
exact RGB or approximate CMYK values, a searchable library and named
saved colours. The library uses the CC0 xkcd survey values. CMYK is
an estimate. Marks are still written in RGB.

Tests: the module and picker were missing. Node checks parsing, search
and colour conversions. Edge checks grid navigation, saving a colour,
the four ink fields and library search.
