# Reader: arrange the open PDF with chosen pages

Commits: pending.

The reader accepts PDF uploads for its table and returns the results as
private downloads. It still refuses folder listings, another project file,
copying uploads into the folder and writing to a chosen path.

Tests: test_reader_trays.py first got a refusal for the chosen PDF. It checks
the extra page, a turn, the result bytes, denied routes and the unchanged
originals.
