# Convert names archives left out of a mixed selection

Commits: `af6dfe11`, `d1173eeb`.

An archive chosen with a Markdown document disappeared silently. The status now names the
archives left out and the other files stay selected. In headless Edge on Windows the
outside-file test first saw only the number of files, then saw both names, including a
Cyrillic name. The system picker was driven by the test, not checked by hand.

# Windows: files from the Explorer beside a protected archive

Commits: `989542a7`, `d1173eeb`.

The pipe accepted files for a read-only archive whose server refused the uploads. Colophon
now asks the archive server whether editing is allowed. When it is protected or the answer
is unavailable, the selection goes to another editable Studio or a fresh untitled window.
The archive stays protected.

Tests: both destinations failed before the change. All 32 archive checks and 27 unsaved
text checks passed on Windows. One further run alongside a browser check failed on the
new window. The test now allows the usual time for Studio to start and reports each
stage separately. All 32 passed on the repeat. They also cover delivery to an editable archive and closing
the first window. Not verified by hand: Explorer itself and which window comes to the
front.
