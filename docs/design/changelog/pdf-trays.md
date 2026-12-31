# PDF tools: write the pages of a tray

Commits: `12747fa3`.

A new PDF starts with just the pages kept from each source. Pages from the
same file are appended together to preserve links and then put in order.
Copies rotate separately. The result carries the title and author of the
largest contribution, attachments, labels and bookmarks in page order.
Forms with a common field name have separate values.

Tests: test_pdf_trays.py on Windows, with pypdf. Before, there was no tray
writer. The checks inspect every saved stream for text from a removed page,
follow a link across another file, and check labels, bookmarks, metadata,
two attachments of one name and two forms.

# PDF tools: check the trays before saving

Commits: pending.

POST /api/pdf-trays plans the output without writing anything. A tagged
or signed file needs confirmation of that plan. Changed pages or changed
source bytes invalidate confirmation. Save uses fresh names and returns
Undo receipts where there is a bin. Locked files are refused.

Tests: test_pdf_trays.py. Before, the server knew no such call. Tests try
planning, warnings, a stale confirmation, occupied names, splits, a link to
a removed page and invalid selections. The signature and tag checks use
synthetic markers. Real signed and tagged PDFs need an independent check.
