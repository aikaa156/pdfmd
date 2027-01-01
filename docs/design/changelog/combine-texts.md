# Convert several project texts into one file

Commit: pending.

A report normally sorts its chapters. Convert can ask for the selected .md
files in a specific order instead. The server checks each project path and
refuses duplicates and missing chapters. Ordinary reports keep their order.

Tests on Windows: the ordered option was unknown and the server rejected
the request. Both now pass, including a plain text report with Pandoc.
