# Colophon: Build belongs to the text in front

Commits: `08f0e892`, `dbefa3a5`, `7fe2cb6b`.

The main document used to be built even from a picture or PDF. In the web interface
a viewer now hides Build and the File menu leaves out builds, exports and project
archives. A Build command sent to a viewer cannot start or stop a job. A bibliography
or metadata file still builds the main document.

On Windows the viewer test failed first on a PDF and then passed. The web and
command tests passed with four skips. In Edge a picture
used to leave the result beside it. Viewers now fill the work area, and returning to
the text restores its layout. The browser check passed at widths of 1480 and 650
pixels.

Windows uses the page menu. Studio also tells the Mac menu bar which commands to
hide. A stale shortcut cannot invoke them. The state test first got no list and
now passes, including a return to text. AppKit still needs a check on a Mac.

# Convert: undo the pictures saved with a Word document

Commits: `dd75753b`.

Undo used to leave the pictures behind. A saved preview now records which files
were created exclusively. Undo checks each identity after recycling the output.
A changed picture, an existing file or one reused by another saved preview stays.

The regression first left chart.png behind. It now passes with a stand-in for
the bin. Of 98 Windows checks, eight skipped and two Office checks timed out
(wide table signs and same-format refusal). Both passed on a separate rerun.
The real bin was not used.

# Studio: distinguish Word documents and files for another app

Commits: `b2b8b757`.

The project list used to call both kinds other. Known external files now appear
pale. RTF opens in the Word viewer instead of showing formatting instructions.
The server uses the Office input tables without opening every file in the folder.
Unrecognised suffixes remain eligible for text editing.

The server test first got other for DOCX and Edge showed an ordinary row for
slides. Both checks now pass on Windows. Cloud-only files were not tried.

# Studio: open the text from the PDF it makes

Commits: `44a56909`.

Beside Mark Up a Copy, Open the Text returns to the source identified by the
server. The separate reader keeps its own Save a Copy action. In Edge on
Windows a generated report had no return button before. It now opens the right
tab. The separate native reader was not run.

# Studio: edit a Word file as text

Commits: `f827bb1a`, `31e8ef1b`.

A Word document used to offer only its own app. Edit as Text opens a new Markdown
file beside it with pictures in media. A strip leads back to the original and
offers Undo when the system has a bin. Plain text, a web page and More Formats
are available too. Save as PDF needs LibreOffice.

On Windows in Edge, the button was missing before. Enter now converts a DOCX with a
picture, leaves the original and an existing Markdown file unchanged, opens the next free
name and returns to Word. More Formats opens Convert. The Close button lacked an
accessible name. Its keyboard and accessibility check now finds the label. LibreOffice was
absent. The separate Word page drawing belongs to another task.

On Windows, all nine Convert checks passed with Typst. With Tectonic, the preview
and tab checks timed out waiting for PDFs. The real server build timed out once
and passed on retry. Two other job checks timed out in parallel (refused program
and stopping a build). All 48 job checks ran again alone, with six skips and no
failures. The full release suite was not run.
