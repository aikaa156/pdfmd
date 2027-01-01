# Paste a picture into a Markdown text

Commit: pending.

Studio can keep a clipboard picture beside a saved Markdown text. The
pictureFolder and pictureName settings default to images and
{document}-{number}. Each paste makes a new file. Obsidian vaults use
their attachment folder and a dated wiki link.

Tests on Windows: the paste endpoint was missing, then the tests caught a
clash with the route for viewing pictures and a name already used with
another ending. Six server checks passed, including a protected archive.
