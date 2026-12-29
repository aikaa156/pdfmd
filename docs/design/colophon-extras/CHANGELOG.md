# Reader milestone 3

Merge draft. Fill in the heading, date, Colophon patch and parent at integration.

## v<current-pdfmd><next-letter> - <YYYY-MM-DD> - Colophon <next-patch>

Pre-edit state: commit `<parent>`.

**The PDF reader previews Normal sheets and saves them as a separate PDF.**
Choose A4 or Letter and all pages, the current page, pages with marks or a
range such as `1-3, 5`. My marks starts on. The preview and Save PDF use the
same in-memory PDF, including pending marks without saving the source.
Changing a setting discards the old preview before enabling output again.

- The shared page renders visible sheets with pdf.js. The local server fits
  each source page to a sheet with pypdf, keeping text selectable.
- System print still uses the browser dialog. Direct printer selection, other
  layouts and manual duplex remain for later steps in this milestone.
- Tests in tests/test_pdf_reader.py and tests/reader-browser.cjs check page
  selection, paper size, pending marks, dirty state and saved preview bytes.
