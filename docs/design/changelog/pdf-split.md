# PDF table: split and long documents

Commits: 1ada8774 and the table changes.

Split previews replace one another. One Undo restores the unsplit trays.
Long trays show the first three pages, a fold and the last page. Click
the fold or press Enter to expand it. Thumbnails near the viewport render
on demand. In PDF settings, pdfFoldAfter defaults to 12 and zero disables
folding. The reader uses the default.

In Edge the test opens a folded 36-page PDF, changes the interval, rejects
a gap, previews ranges, undoes a chapter split and saves seven downloads.
Large scanned PDFs and installed Windows saves still need a trial. Undo
removes unchanged project outputs and leaves the folder in place.

Split at top-level bookmarks, after a chosen number of pages or by
consecutive ranges. Pages before the first bookmark form Start. In a
project, chapters go in a fresh folder beside the source. A download
keeps the numbered chapter name.

Tests: the model lacked split, the server refused chapter titles and
the browser lacked Split. Model tests cover gaps, overlap, undo and
selection. Server tests check names, collisions and a changed plan.
