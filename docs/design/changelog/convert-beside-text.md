# Convert: making the same result again

Commits: `073304da`.

A private preview can replace an earlier result only with its server receipt
for the same source, format and output. The server checks the file identity
and contents again after copying the preview. A changed file keeps its name.
Folders of page pictures always use a fresh name.

Tests: test_serve_jobs.py on Windows. Before, the save refused the new field.
The checks cover an unknown or old receipt, another path, an unchanged file
and an edit made outside Colophon.

# Colophon: Convert beside Live and PDF

Commits: `0b22864f`, `7b2ede70`.

A Markdown document now offers Convert beside Live and PDF. Its formats and
More come from the existing Convert tab. PDF uses Build. The last result
belongs to the open text. A change fades it and offers Make It Again.

Tests: Edge on Windows. Before, no such tab was visible. The check converts a
text with two occupied names, remakes it, preserves an outside edit, tries a
narrow window and counts the PDFs after a build.

The saved name opens the result. Undo uses the existing bin checks.
The Word thumbnail is an approximation from the source. Not tried on the
Mac or with an installed desktop application.
