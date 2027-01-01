# Settings and Studio: the shared colour picker

Commit: 100eb548.

Choose colours for the light and dark themes in Settings. The pen and
highlighter beside a PDF in Studio can use a colour outside their row.
Both use the same picker as the reader.

Tests: Edge first found no shared well. It now changes and resets the
heading colour and chooses a custom pen colour in the Studio PDF view.
A source check covers Colophon's scripts, CSS and index. Vendor code
is unchanged.
