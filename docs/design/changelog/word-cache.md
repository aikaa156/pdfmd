# Reuse the page of a Word document

Commits: `12174ff7` (cache).

In Live view settings choose automatic pages after a pause, a limit
of 0 to 4096 MiB (128 by default), or Clear Word previews. Zero keeps
no previews. Archives always wait for an explicit request.

Word pages use a private cache outside the build results. Changing
the file or LibreOffice version makes a fresh preview. Clearing the
cache prevents a pending render in this server from refilling it.
