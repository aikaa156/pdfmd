# Reader: one options box for each drawing tool

Commit: 165aef8c.

The 128-pixel box opens with the tool. The sliders button opens it out
to 272 pixels, with a live preview and exact controls. A second press
on the chosen colour or a right click on the tool opens it out too.
Each quick size remembers its edits. Transparency is the inverse of
the opacity kept in settings and the PDF. The font can be typed.

Tests: the small box was missing. Edge checks both widths, remembering
sizes, transparency, resetting only the current tool, the bundled font,
the eraser and the saved PDF. The old toolbar tests now exercise the
same settings through the new box.
