# Windows: keep a conversion with its original

Commits: pending.

The desktop asks for a result by its id and the id of the original upload.
A mismatched pair gives no file. A result with pictures travels as one zip,
as it does for Download. No folder name or path goes to the server.

Tests: two cases in test_outside.py on Windows. Before, the wrong id worked
and only the text of a document with pictures came back.
