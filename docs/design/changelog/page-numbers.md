# Page numbers on PDF pages

Commits: `12fe613a` (writer).

In Convert, open PDF, More, Page Numbers. Choose where numbers go,
a prefix, how to count, size and margin. Check the thumbnails or undo
the change. The browser test checks a visible number on white paper
and reads the saved text over a letterhead and watermark.

The PDF table writer draws searchable numbers over the finished pages.
Each output embeds one DejaVu Sans font. A skipped cover is left alone.
The total shows the last printed number when numbering starts above one.
The original streams and font dictionaries can still be shared safely.

The tray tests read back Kazakh text, check all four rotations on an
offset crop, and check that a repeated cover keeps its original stream.
