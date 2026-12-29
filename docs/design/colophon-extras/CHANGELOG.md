# Suggested entry for the merge

Replace the fields below at merge time. This GUI change takes the next
letter on the current pdfmd version and the next Colophon patch. The
pre-edit commit is the parent on the receiving branch.

## v{PDFMD}{LETTER} — {YYYY-MM-DD} — Colophon {COLOPHON_PATCH}

Pre-edit state: commit `{PARENT}`.

**Colophon draws nearby PDF pages and releases hidden tab canvases.** In a vertical
view the top of every page could be measured from its own row. Distant pages then
looked close enough to draw. The viewer now measures from the scrolling area. A
500-page text PDF used 3,657 MiB of private commit before and 410 MiB after at the
one-tab sample. The old build hit the memory stop there. The new one opened twenty
copies at 2,485 MiB. Twenty short documents used 2,460 MiB before and 2,276 MiB after.

Windows requests less memory from hidden WebViews and restores the normal target
on return. The reader keeps pending marks, undo and the restricted server with the
tab. A late rendering task cannot replace a newer one after a quick switch.

Browser and Windows checks covered vertical jumps, tab switches, detach, undo,
redo, Save As and file isolation. The focused Python run passed 162 checks with
18 skipped. Seven checks also passed without Pandoc. No full release run, Mac
test or physical memory peak measurement was made.
