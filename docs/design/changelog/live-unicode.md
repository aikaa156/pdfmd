# Live view can check paths in a Cyrillic temporary folder on Windows

Commits: `063e5334`, `5207f60f`.

Lua read the helper filename in the Windows code page and passed it to
Pandoc as UTF-8. The helper could not start. Even with the right name,
Python could decode the path on the pipe in the wrong code page. The live
view now uses Pandoc's environment and reads the pipe as UTF-8. The same
rules still decide which files a filter can read.

Tests on Windows: a real Pandoc filter in a project and temporary folder
with Cyrillic names first refused both paths. It now accepts the project
file and refuses the neighbour. The wider run also caught refusals of
local table and archive files, a wrong diagram cache folder and a nested
LaTeX include that went unchecked when Lua could not open its parent.
The same helper now checks and reads the include before Pandoc sees it.
Other operating systems were not tried.
