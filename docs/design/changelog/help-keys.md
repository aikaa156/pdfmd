# Studio shows its keyboard shortcuts in Help

Commit: `851d2c5a`.

Help had no list of the keys in use. Keyboard Shortcuts now reads the menu
table and the current assignments each time it opens. It leaves out cleared
shortcuts and keys kept by the browser. Settings appears in File where
there is no application menu.

Tests on Windows: the menu test first found no command, then caught the
wrong heading for Settings. The demo test caught the old command table.
The web and command tests passed with four skips. In Edge, Enter opened
the list, End scrolled it and Escape returned focus to Help. Mac key
labels ran in Node. The native Mac menu has not been tried.
