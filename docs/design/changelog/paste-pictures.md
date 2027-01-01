# Paste a picture into a Markdown text

Commits: `7bc9daf3`, `37ddba0d`.

Studio can keep a clipboard picture beside a saved Markdown text. The
pictureFolder and pictureName settings default to images and
{document}-{number}. Each paste makes a new file. Obsidian vaults use
their attachment folder and a dated wiki link.

Tests on Windows: the paste endpoint was missing, then the tests caught a
clash with the route for viewing pictures and a name already used with
another ending. Eight server checks passed, including a protected archive, a vault setting
pointing outside the project and the base folder for an included chapter.
In Edge a simulated image paste inserted one link. Undo and Redo changed
the text. If the selection or text changes during the write the picture
stays on disk and a message names it. Undo also keeps the picture file.
The physical clipboard and native Mac host were not tried.
