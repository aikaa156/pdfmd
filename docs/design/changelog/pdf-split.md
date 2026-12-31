# PDF table: split and long documents

Commits: pending.

Split at top-level bookmarks, after a chosen number of pages or by
consecutive ranges. Pages before the first bookmark form Start. In a
project, chapters go in a fresh folder beside the source. A download
keeps the numbered chapter name.

Tests: the model lacked split, the server refused chapter titles and
the browser lacked Split. Model tests cover gaps, overlap, undo and
selection. Server tests check names, collisions and a changed plan.
