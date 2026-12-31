# One colour picker

Commits: pending.

The shared picker adapts the maintainer's draft. It offers a grid,
exact RGB or approximate CMYK values, a searchable library and named
saved colours. The library uses the CC0 xkcd survey values. CMYK is
an estimate. Marks are still written in RGB.

Tests: the module and picker were missing. Node checks parsing, search
and colour conversions. Edge checks grid navigation, saving a colour,
the four ink fields and library search.
