# Live view offers to bring an outside picture into the project

Commit: `5c451ca7`.

A local picture outside the project could disappear without explanation.
For a direct Markdown image address, the live view names its folder and
offers Copy It In. Choose the matching picture in the system panel. Only
that file is sent, never a path for the server to read. The first bytes
decide its type. A new name keeps an existing file safe. Undo restores
the old address and leaves the copy on disk.

Tests on Windows: Edge first found no button. It now checks the keyboard,
a false PNG, a working copy and Undo. The vault test caught the missing
relative address. Nine server checks pass. Native pickers on Mac and
Windows and reference-style Markdown links have not been tried.
