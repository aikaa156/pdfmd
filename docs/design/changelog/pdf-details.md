# PDF table: Page Labels and Hidden Details

Commit: 704188cd.

Choose how many opening pages to label i, ii and so on. The rest start
at 1 with an optional prefix. The reader shows the labels beside the
thumbnails. Hidden Details shows the source document information and
can leave it out of a new PDF. Comments, text and attachments remain.

Tests: the server refused output options, the model lacked labels and
the reader showed physical page numbers. Read the saved labels and
metadata back with pypdf. Edge checks the thumbnail list, the dialogs,
Cancel, Apply and Undo.
