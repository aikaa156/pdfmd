# PDF tools: write the pages of a tray

Commits: pending.

A new PDF starts with just the pages kept from each source. Pages from the
same file are appended together to preserve links and then put in order.
Copies rotate separately. The result carries the title and author of the
largest contribution, attachments, labels and bookmarks in page order.
Forms with a common field name have separate values.

Tests: test_pdf_trays.py on Windows, with pypdf. Before, there was no tray
writer. The checks inspect every saved stream for text from a removed page,
follow a link across another file, and check labels, bookmarks, metadata,
two attachments of one name and two forms.
