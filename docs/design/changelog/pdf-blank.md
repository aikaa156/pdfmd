# PDF table: Blank Page

Commit: 660e0e05.

Blank Page adds a sheet after the last chosen page of each selected tray.
It uses the visible dimensions and rotation of that page. The sheet can
be turned, moved, copied or taken back with Undo.

Tests: the model first lacked blank and the server refused a blank page.
Edge checks insertion and Undo. The writer tests cover a bookmark across
a blank and a blank-only result without the source streams, metadata or
attachments. A tray that includes original pages still keeps attachments.
