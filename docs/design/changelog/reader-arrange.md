# Reader: arrange the open PDF with chosen pages

Commits: 23ae79db and the page menu.

Right-click or press Shift+F10 on a thumbnail to turn a page, leave it out,
take just that page, insert another PDF or open the table. Dragging and Alt
with Up or Down move a page. Save offers a new file for download.
Save any marks first. Files that ask for a password have no page menu.

The table tests first lacked the page actions and the browser found no
thumbnail menu. Headless Edge now checks the menu, the downloaded page,
insertion, removal, dragging, keyboard movement, unsaved marks and the
original bytes. Reopening with the keyboard caught a late focus change
when closing the table.

The reader accepts PDF uploads for its table and returns the results as
private downloads. It still refuses folder listings, another project file,
copying uploads into the folder and writing to a chosen path.

Tests: test_reader_trays.py first got a refusal for the chosen PDF. It checks
the extra page, a turn, the result bytes, denied routes and the unchanged
originals.
