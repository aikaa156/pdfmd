# Reader milestone 2

Merge draft. Fill the lettered pdfmd heading, date, Colophon patch and parent at
integration. Only the GUI ships changes. The shared viewer is in gui/web/js/pdfview.js.

## v<current-pdfmd><next-letter> — <YYYY-MM-DD> — Colophon <next-patch>

Pre-edit state: commit `<parent>`.

**The standalone PDF reader asks for a password and explains failed opens.**
It retries in pdf.js and selects a rejected password for correction. Protected
documents open for reading only. The reader offers recovery advice for an empty
file, a web page, a missing end or other damage after pdf.js tries to open it.

- Closing the last tab on Windows leaves a window for dropping or choosing a PDF.
  ReaderRecentFiles defaults to 3. Set it to 0 to hide recent documents. The list
  lives in the process and excludes files missing when the window opens.
- Look follows the system by default. Light and Dark override it. Language chooses
  the system or English for existing translated labels. New copy is in English.
- Below 1000 pixels, zoom moves to the menu. Below 760, the page count uses a slash.
  Find floats over the pages. The page list marks the current page.
- Browser checks cover a Cyrillic password ending in a space, failed and partial
  opens, themes, menu zoom, search, paging and annotations. The Windows reader
  smoke check covers closing the last tab and opening a recent file.
- Still to check by hand on Windows: an Explorer drop and Show in Folder. The
  macOS host and the full release suite were not tested.

## Integration notes

The studio keeps its existing fallback on password prompts. The standalone
reader passes a callback to the shared viewer. The password stays in the input
and pdf.js only. No server change is needed. The empty view starts a fresh
file-scoped server in a dedicated empty directory. Recent choices use indices
into a native list. The host accepts dropped paths only from WebView2 file objects.

The print window is milestone 3. Shared processes and the pending colour picker
remain separate work. Keep the existing custom colours, opacity and fonts.
