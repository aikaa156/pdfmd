# Reader milestone 3

Merge draft. Fill in the heading, date, Colophon patch and parent at integration.

## v<current-pdfmd><next-letter> - <YYYY-MM-DD> - Colophon <next-patch>

Pre-edit state: commit `<parent>`.

**The PDF reader previews and saves the sheets it sends to the printer.**
Choose A4 or Letter and all pages, the current page, pages with marks or a
range such as `1-3, 5`. My marks starts on. The preview and Save PDF use the
same in-memory PDF, including pending marks without saving the source.
Changing a setting discards the old preview before enabling output again.

- Normal, two or four pages per sheet, Booklet, Cut up and Poster use the
  same pypdf layout code. Booklet adds blank pages after selection. Poster
  keeps the source artwork under the dashed guides, as does Cut up. Poster
  uses a 10 mm overlap in PDF coordinates. Check mechanical margins on paper.
- English, Russian and Kazakh reader controls switch without reloading the PDF.
  The shared reader catalogue includes tooltips and print prompts. Technical
  errors from the host or libraries can still appear in their original language.
- Windows asks the driver for A4/Letter and duplex support. For manual duplex,
  calibrate on one sheet, then return the stack before starting the backs.
  Windows requests one side at a time at 240 dpi. The browser keeps its system
  dialog. Save PDF works without a printer.
- tests/test_pdf_reader.py checks selection, layout and preservation of the
  source. tests/reader-browser.cjs checks the preview, languages, copy count,
  calibration, cancellation and a simulated printer. Run node tests/reader-sides.cjs
  for binding, order and padding. Windows --smoke-reader uses an in-memory sink.
- Pending verification includes physical front/back order, margins, device
  recovery, macOS and the Kazakh wording. Ink saving is deferred until the
  renderer can preserve black text while lightening graphics.
