# Checkpoint 3 — print preview and output

Proposal checked against pdfmd 3.36.3 and Colophon 0.6.9.
Part of the [temporary reader supplement](README.md).

The current print command can include pending marks and delegates printing to
the browser. The following window, sheet generation and printer controls are
planned. Keep the existing snapshot behaviour when replacing that command.

## One document snapshot, one sheet order

1. Finish inline editing and take a snapshot without saving the source or
   clearing its dirty flag. Include the current edits by default. Define how
   imported marks are distinguished from the reader's own before implementing
   the marks switch. Preserve third-party content.
2. Select all pages, the current page, marked pages or a one-based range such
   as 1-3, 5. Validate against document length. Show invalid or empty selections
   before enabling output. Apply selection before booklet padding or repetition.
3. Compute physical sheets and sides from page boxes, intrinsic rotation, paper,
   printable area and layout. Keep the calculation independent of the controls
   and printer driver. Test page order and transforms before rendering.
4. Generate a temporary PDF for rearranged layouts. Preview its actual sides,
   send the same result to the printer or keep it with Save PDF. Avoid a second
   driver imposition pass. Discard stale previews after settings change. Clean
   up temporary files on cancellation, failure and completion.

| Layout | Expected output |
| --- | --- |
| Normal | One selected page per side, preserving aspect ratio. |
| 2 or 4 per sheet | Place successive pages in two or four cells. Leave unused final cells empty. |
| Booklet | Pad the end to a multiple of four with blanks, enable duplex and pair outer pages first. |
| Cut up | Repeat each page 2, 3 or 4 times on a sheet with fine dashed cut lines. |
| Poster | Tile one page across 2 × 2 sheets with 10 mm overlap and dashed guides. |

Eight-page booklet fixture, read each side left to right.

| Sheet | Front | Back |
| --- | --- | --- |
| 1 | 8 and 1 | 2 and 7 |
| 2 | 6 and 3 | 4 and 5 |

With five pages the same positions for 6, 7 and 8 are blank. Page 5 remains
on the right of the second back. Test this with labelled asymmetric pages to
catch upside-down output as well as incorrect order.

## Window and devices

Open from Print or Ctrl+P. Centre a 960 × 664 effective-pixel panel with 12 px
corners over a dimmed reader. Put a 616 px wide scrollable preview on #e6e6ea
at left and settings at right. Label sheet numbers and fronts/backs. Update the
preview on changes. Keep all controls reachable in a smaller window.

Restore the last available printer and paper. Start in Normal with all pages,
one copy and own marks enabled. Enter submits a valid job once. Offer Save PDF
as the primary action when no printer is available. Only offer ink saving if
images and coloured fills can be lightened while black text stays crisp.

Share the window and layout logic across platforms. The Windows bridge must
query real printers, paper and duplex capabilities and submit without the
browser print dialog. Handle a vanished printer, spool failure and cancellation.
Use English, Russian and Kazakh labels and expose only supported actions.

For manual duplex, calibrate once per printer with a test sheet and a choice
between two diagrams. Remember the matching orientation. Print fronts, show
how to reinsert the stack and wait for Continue before printing backs. Verify
stack order, feed direction and copy boundaries. Cancelling here stops backs.

## Acceptance

- Test selection, padding, dimensions, overlap, dashed guides, mixed page sizes,
  pending marks on/off and unchanged source bytes. Simulate missing devices,
  unsupported duplex and cancellation without sending jobs to hardware.
- Compare Normal and Booklet at 1280 × 800 against the design. Check keyboard
  navigation, narrow windows, high DPI and preview refresh during rapid changes.
- On Windows 10 and 11 check each layout through Microsoft Print to PDF and
  inspect the resulting sheets alongside Save PDF. Verify real duplex and
  manual reinsertion separately on approved hardware. Record what remains untested.
- Review dependency licences before adding a renderer or printer library.
  Exclude GPL and AGPL dependencies from the reader distribution.
