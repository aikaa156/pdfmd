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

# Convert: the original and its result

Commits: `bebe3f46`, `4c2c3895`.

Before, the Files row only offered Download or an explicit save into the
project. With a Windows file selection it saves each result, shows the last
folder, offers Show in Folder and lets Undo check the whole outside batch.
The saved text opens by its name. Ask Each Time asks once for a batch.
A browser keeps Download. The first 4 KiB of uploaded Markdown supply the
left card, with just the kind for Word while its pages are separate work.

Tests: the Windows WebView2 check first had no destination or file. Then
it showed one result under the source name. It now checks the two cards,
the folder label, the four choices, a name collision and an edit before
Undo. The outside file tests cover the preview and id checks. The actual
bin, Explorer selection, protected drives and folder dialogs need a hand
check. The Mac still asks where to put a download.
