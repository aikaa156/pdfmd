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

Commits: `262a46f7`.

POST /api/pdf-trays plans the output without writing anything. A tagged
or signed file needs confirmation of that plan. Changed pages or changed
source bytes invalidate confirmation. Save uses fresh names and returns
Undo receipts where there is a bin. Locked files are refused.

Tests: test_pdf_trays.py. Before, the server knew no such call. Tests try
planning, warnings, a stale confirmation, occupied names, splits, a link to
a removed page and invalid selections. The signature and tag checks use
synthetic markers. Real signed and tagged PDFs need an independent check.

# PDF tools: report a partial save and ship the writer in both packages

Commits: `36e4f275`.

If the disk fills up, the reply still lists the PDFs written and the Undo
receipts. Copied pages count towards the choice of title and author.

Tests: the disk error first hid the outputs, copies did not count and
test_packaging.py found the package missing from the zipapp. All three
checks pass on Windows. Locked and unreadable PDFs are refused.
