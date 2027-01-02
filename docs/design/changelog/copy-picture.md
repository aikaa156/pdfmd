# Live view offers to bring an outside picture into the project

Commits: `5c451ca7`, `b5474f9a`.

A local picture outside the project could disappear without explanation.
For an outside Markdown picture the live view names its folder and
offers Copy It In. Choose the matching picture in the system panel. Only
that file is sent, never a path for the server to read. The first bytes
decide its type. A new name keeps an existing file safe. Undo restores
the old addresses and leaves the copy on disk. One copy covers repeated
pictures with the same address. The live view checks their source positions.
A reference-style picture gets a direct address so other uses of its
definition, such as a regular link, keep their destination.

Tests on Windows: Edge first found no button. It now checks the keyboard,
a false PNG, a working copy and Undo. The vault test caught the missing
relative address. Nine server checks pass. A repeated address first hid
the button and a shared reference was left behind. Edge now checks both,
spaces, titles, ordinary links, inline code and Ctrl+Z. Native pickers
on Mac and Windows have not been tried.
