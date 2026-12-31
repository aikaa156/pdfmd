# Colophon: opening one file and dropping files

Commits: `859ca9c1`, `27cef59b`.

Opening a single file starts with just that file and a Folder button.
The folder keeps its own tabs and sidebar preference. A missing file no longer
silently opens another document instead.

The Edge check on Windows first saw the sidebar open. It now passes for opening
a file, revealing its neighbours, reloading, a missing file and opening the folder.

# Colophon: drop a file in the window

Commits: `dab0b259`, `bde7daff`, `27cef59b`.

A drop on the editor used to put words into the current text. Studio now catches
files before the editor. A Windows window receives the system's file objects
for one document or a selection. Several files go to Convert, which still has
its own targets for folders and missing pictures. Open With follows the same
choice. A reader opens a separate Studio for non-PDF files.

The Windows selection test failed first on mixed files. All 45 shell checks
then passed. Edge ran the Windows injection script with a recording boundary
for WebView2 and checked that the text did not change.

In a browser there is no path to open. For one text, Word document or PDF,
Open a Copy asks before writing to the current folder. Cancel writes nothing.
The server receives only a leaf name and bytes, and creates the next free file
exclusively. The browser and server checks failed first and then passed, including
a name collision, cancellation, a refused folder and the outside size limit.

# Colophon on Windows: Convert alone

Commits: `27cef59b`, `ce2dc529`.

Convert can start on its own with Choose Files and an empty drop area. A single
file has folder wording. It cannot pin, share or pack the folder, or build a
different document. The drag hint leaves the top row visible. Edge checks those
states and the transition from an empty Convert tab to the first file.

On Windows all 28 off-screen WebView2 checks for Explorer and unsaved texts
passed, including the empty tab before the first selection arrives. One browser
download timed out in a parallel run and passed in isolation with the same limit.
All ten Convert checks passed together on the final run.

Not verified here: dragging from Explorer by hand, double-click associations
on an installed system, the system dialogues and macOS. Convert still reports
unsupported formats, including PDFs in a batch. Save To and PDF tools come later.
