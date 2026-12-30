# Windows: Convert with Colophon after closing the first window

Commits: `bf23261c`.

The listener stayed with the first window after it closed. It refused every later file
from the Explorer, so each opened a window of its own. Another Studio in the same process
now takes the files, including those still waiting to go to the page. A PDF reader is
never chosen as the replacement.

Tests: on Windows, --smoke-unsaved sent two commands through the pipe after closing the
first of two windows. Both were refused before the change. Afterwards both files appeared
in the same surviving tab and all 26 checks passed. Four checks on discarding a text and
recovering after a crash also failed in the first run and passed on the repeat.

Not verified by hand: the installed Explorer menu, a recovered archive and the appearance
of the windows.
