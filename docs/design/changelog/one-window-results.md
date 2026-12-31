# Windows: keep a conversion with its original

Commits: `69fde2f3`.

The desktop asks for a result by its id and the id of the original upload.
A mismatched pair gives no file. A result with pictures travels as one zip,
as it does for Download. No folder name or path goes to the server.

Tests: two cases in test_outside.py on Windows. Before, the wrong id worked
and only the text of a document with pictures came back.

# Windows: save under the next free name

Commits: `21d50db5`.

An exclusive write keeps existing files. An unavailable folder falls back
to Downloads. Undo checks times and contents against a private receipt.

Tests: Windows self-test with a missing directory, a Cyrillic name, a
collision, a same-size edit and a path in place of a name.

# Windows: choose where to save outside files

Commits: `d978a487`.

Save To remembers Beside the Original (the default), Downloads, another
folder or Ask Each Time. The private window settings keep the folder.
The page knows only labels and opaque ids.

Tests: Windows self-test reads the default and remembers a folder and Ask.
