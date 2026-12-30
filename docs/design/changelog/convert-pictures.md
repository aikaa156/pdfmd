# Windows: pictures beside Markdown files sent from the Explorer

Commits: `a0c2c91f`, `1f369916`, `933b3352`.

Convert received the text alone, so even a picture beside it had to be dropped by hand.
For Markdown, the Windows app now asks for picture names with `pictures=1` on the upload.
Pandoc reads the supplied text in its sandbox. The server returns the names in `wanted`
without looking on the person's disk.

Windows sends each available picture beside or below the selected document with its
relative name and the document's id. It refuses junctions and symbolic links and checks
where the opened file lies. No folder is searched. A missing picture can still be supplied
on the page. Without Pandoc the list of names is empty. Other uploads are unchanged.

Tests: on Windows the API test first got no names, and the window test saw no pictures.
Both passed after the change, including a Cyrillic name with a space, a subfolder and a
document with no pictures in the same selection. The 43 Windows self-tests and 26
off-screen window checks passed. Six Python modules ran 89 tests with three skips and no
failures. Both .NET tests passed separately with the built program. The Python symbolic
link test could not create links. The Windows tests used real junctions.

Not verified by hand: the installed Explorer menu, large selections, network drives or the Mac.
