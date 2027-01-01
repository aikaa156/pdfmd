# PDF table: Attachments

Commit: 39912588.

Attachments offers downloads of embedded files and adds chosen files to
new PDFs. New attachments follow the first page of each affected tray.
Their names appear above the pages. Blank sheets and copies do not pick up
these additions. Existing source attachments still follow the source PDF.

Tests: the server first refused attachments and the table had no attach
operation. Node checks splits and Undo. Python reads the bytes back and
rejects malformed data and paths. Headless Edge adds a file, undoes and
downloads an existing attachment with its directory removed.

Attachment data is held in memory. The server request limit also applies
to the base64 representation. Large attachments need more work.
