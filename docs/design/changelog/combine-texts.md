# Convert several project texts into one file

Commits: `923bcc0e`, `9cd3990f`.

A report normally sorts its chapters. Convert can ask for the selected .md
files in a specific order instead. The server checks each project path and
refuses duplicates and missing chapters. Ordinary reports keep their order.

Tests on Windows: the ordered option was unknown and the server rejected
the request. Both now pass, including a plain text report with Pandoc.
Edge first found no mode menu and then the wrong All Formats view. It
now verifies dragging, moving with Alt and the arrow keys, the first
chapter's output name, the actual text order and ordinary batch conversion.

One result each remains the default. All in one file is available for two
or more project .md files. The other formats, native hosts and mixed
outside uploads were not tested as combined reports.
