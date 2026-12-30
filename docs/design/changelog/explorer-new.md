# Windows: New Colophon Document in the Explorer

Commits: `b234ce20`, `9d5c2f9f`.

There was no way to make a Colophon document in a folder through New. A zero-byte file
would not open as an archive. Setup now offers New with the existing .mdz tick, where
Colophon has the file type and there is no other ShellNew entry. Unticking it on update or
removing Colophon takes away only the value pointing to its own template.

The packaged pdfmd makes a blank document during the build. Explorer copies it for the
person to name. Inside is one empty untitled.md with the neutral ZIP date. No title or
author is supplied. The copy has no local save record, so the first opening asks for
Enable Editing.

Tests: on Windows the template and registration checks failed before the changes. The
template also carried the build time until the date check caught it. A renamed copy opened
through the workspace. In headless Edge, enabling editing and saving the first line
through Colophon put it in the archive. Five modules ran 126 tests with 121 passes and
five platform skips. Inno Setup compiled with trial files.

Not verified by hand: installation, the menu and rename box, a competing default or
template, update and removal. The installer test on a clean Windows machine now checks the
entry on installation, unticking, restoring and removal.
