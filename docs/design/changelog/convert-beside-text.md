# Convert: making the same result again

Commits: pending.

A private preview can replace an earlier result only with its server receipt
for the same source, format and output. The server checks the file identity
and contents again after copying the preview. A changed file keeps its name.
Folders of page pictures always use a fresh name.

Tests: test_serve_jobs.py on Windows. Before, the save refused the new field.
The checks cover an unknown or old receipt, another path, an unchanged file
and an edit made outside Colophon.
