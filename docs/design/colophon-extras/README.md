# Windows reader memory

Temporary review notes for the first reader change. The merge team can fold
[the design](implementation.md) into the standalone reader section of
[Colophon](../colophon.md). [Measurements](measurements.md) give the procedure
and its limits. [Changelog draft](CHANGELOG.md) is provided for editing on merge.

This work covers vertical page positioning and inactive tabs. It keeps one
restricted server and WebView per PDF. The reader states, themes, menus and
print panel are separate work.
