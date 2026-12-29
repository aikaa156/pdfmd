# Colophon for Windows (trial)

A thin native Windows shell for the web UI in `../web/`, served by `pdfmd --serve`: .NET Framework 4.8, WPF and
WebView2. It is not a port of the Mac app in `../mac/`; pdfmd's logic stays in pdfmd.

WPF is the frame because it needs no Windows App SDK and no extra installer: a `dotnet publish` folder plus the
WebView2 runtime that Windows 11 already has is enough. WinUI 3 would add the Windows App SDK runtime and a
packaging step for no gain in a window that is mostly a WebView2.

## Portable ZIP

After a clean reader build, run this from the repository root with a new ZIP name.

    python gui/portable/package.py WORK/stage Colophon-Portable.zip

Use the reader build's staging directory for WORK/stage. The script compiles the
launcher with the Windows Framework compiler. Extract the whole archive to a writable
directory. Run Colophon.exe or drop a PDF onto it. The Data directory beside it holds
the reader profile and temporary files. Saved edits still go to the chosen document.

## Opening PDFs

Use Open PDF or pass a PDF path to `colophon-win.exe`. Reader settings controls whether
the next document joins the active group. Ctrl+O opens a file, Ctrl+Tab switches tabs
and Ctrl+W closes one. Move tab to a new window keeps the live document with its edits.
Select a drawing tool to show its colours. Click the selected colour or right-click the
tool to adjust colour and opacity. On a narrow bar use the arrow beside the tools.
Press the same tool again or Escape to return to Select. The menu at the right has
the page layout, rotation, full screen, tab preference and detach command.

Ctrl+S saves the current PDF. Ctrl+Shift+S writes a separate file and continues editing
that file in the same tab. Choose a different filename from every open PDF. Save As
writes in the chosen folder first and replaces an existing destination only once the
whole document is ready. A regular browser offers a downloaded copy instead.

Each tab has a WebView and server. Run `--smoke-reader` in an isolated test profile.

The installer offers Open with for this user. Windows keeps the existing default.
Use `installer/build.ps1 -ReaderOnly` for the same app with embedded Python and pypdf
and without bundled Pandoc and Typst. Choose the full build for offline conversions.

## Where things are

`App.xaml` and the project file stay at the top, where the SDK looks for them; the code is in `Sources/`, in folders after the
Mac app's:

- `App/`: the command line, the settings, the folders for data, the key that opens a folder, and where pdfmd is found.
- `Window/`: the window, its place on the screen and its light and dark colours. `MainWindow` is one class in three files: the window
  itself, `.Page` (what it exchanges with the page), and `.Closing` (saving and asking before a folder or the window goes).
- `Server/`: `pdfmd --serve`, and the job object that ends it and its builds with the window.
- `Page/`: the page's kept settings, the addresses it may open, and the files it may give to their own app.
- `Checks/`: `--selftest`, `--smoke` and `--smoke-mdz`.

## Build and run

    dotnet build gui/win/ColophonWin.csproj
    gui/win/bin/Debug/net48/colophon-win.exe [FILE|FOLDER]

Build with the .NET 10 SDK. NuGet restores the 4.8 reference assemblies. Run with .NET Framework 4.8 or later and WebView2. `pdfmd` must be on `PATH` (`pip install -e .` in the pdfmd clone);
`COLOPHON_PDFMD` may name its executable instead. An installed Colophon has its own pdfmd beside it ("Installer") and takes that
before the one on `PATH`. Startup data (WebView2 profile, window rectangle, settings) lives
in `%LOCALAPPDATA%\Colophon`; `COLOPHON_DATA_DIR` moves it.

The window is the page and nothing else: no toolbar, no bottom pane. The page's top row, with the tabs, is the title bar, as on the
Mac (`MainWindow.Bar.cs`). The page draws it and is told how much room the window's three buttons take (`appFrame`); the corner
with the buttons, and a thin strip along the top edge that resizes, are cut out of the page's window, so that there the window's own bar
under it shows and gets the mouse, and the maximise button stays one that Windows 11 knows. A press in an empty place of the row comes as `{type: "bar"}`
and Windows then moves the window. The page also says in which colours it draws the row (`{type: "frame"}`), for the corner. While there
is no such page (no folder yet, an error, a page that crashed) the window shows a plain bar with its title. Only the top of
Windows' frame is replaced (`WindowFrame.cs`); the other three edges, dragging, snapping and the window's menu are Windows' own.

A thin bar under the page appears only when the page cannot speak (no folder yet, the server did not start, the server
stopped, a job warning) and then carries an Open Folder button.

Opening a folder: File, Open Folder… in the page, or the key in `OpenFolderKey` (Ctrl+O by default). The shell starts
`pdfmd --serve FOLDER` and loads the URL the server prints; the server chooses a free localhost port and its own token. A
file argument opens that folder on that file. The child runs in a job object that kills it when the shell closes, including
when the shell is killed or crashes; the bar says when a server has stopped.

File, Open… in the page (Ctrl+Shift+O) opens any file that the window can show. **An `.mdz`** (`colophon-win.exe FILE.mdz`, Open…, or dropped onto the window; `MainWindow.Archive.cs`) is served by
`pdfmd --serve FILE.mdz`, from pdfmd 3.36.20 on. The window goes by the file's name and never shows the folder that pdfmd unpacked it into. Leaving it asks Save, Don't Save or Cancel by the
file's name. Windows ends the server by force, so the window tells pdfmd before that whether the folder can go; what it could not say leaves the text with pdfmd. The open files are
remembered (`open-archives.json`), and the next start asks pdfmd what a crash left of them and opens it. A save has no time limit, but after `SaveTimeoutSeconds` a second Close
offers to close anyway. A copy for sharing goes where the dialog says. A file of the archive for another app gets the archive's download mark first, so that Word opens it as
protected; one that can hold macros is only shown in Explorer, one that cannot be marked not even there, and while the archive is open to read only no other program gets one.

Building is the page's and the server's, as in a browser: Build, Stop, the log, the PDF and Export As go through `POST /api/build`.
The window only hears that a build runs (`building` in the page's state) and asks before it closes, or opens another folder, over
one; the build then ends with its server. The shell takes no key but the one that opens a folder (and F3, Find Next, where the page leaves it alone): Ctrl+B is Bold and Ctrl+R is
Reload in the page, and they reach it.

A file that is no text (a Word file, an archive) has a button in the page that gives it to its own app (`OwnApp.cs`). The window takes only
files inside the project, links followed, and opens only the kinds in its list: documents, pictures, sound, film and fonts. Anything
else is selected in Explorer. For a document without an app Windows asks which one to use. Close Window in the page's File menu, and Close Tab on the last tab,
close the window as its own button does.

Light and dark follow Windows and update live; the window's size and position are remembered between runs. Closing with
unsaved changes asks first, using the page's own answer when it can answer, otherwise the last state it reported.

The page's own settings (layout, side panel, the rows of its settings tab) are kept between runs in
`%LOCALAPPDATA%\Colophon\page-settings.json`. The page keeps them in browser storage, which belongs to one address and so to the
server's port, a different one at every start; the window copies every change of a key that starts with `app.` into that file
and gives the first page of each server exactly that copy, so what was changed or taken back stays so.

Settings are read from `%LOCALAPPDATA%\Colophon\settings.json` (defaults in brackets): `ServerStartTimeoutSeconds` [20],
`SaveTimeoutSeconds` [15], `ReopenTries` [5] and `ReopenDelaySeconds` [2; how often, and how far apart, pdfmd is asked again at the start about an `.mdz` that an old server still holds], `PageAnswerSeconds` [5; how long a window that closes, or opens another folder, waits
for the page to say whether something is unsaved; after that it asks whether to go on without an answer], `ServerErrorCharacters` [20000; how much of the server's stderr
is kept], `KeepPageSettings` [true; false leaves the page with its defaults at every start], `PageSettingsMaxCharacters`
[200000; the most that is kept, a change past it is not kept], `PageSettingsSaveDelayMilliseconds` [500; the wait after the
last change before the file is written, and it is always written when the window closes], and `OpenFolderKey` ["Ctrl+O"; Ctrl or Alt, optional Shift, then a letter, a digit or F1 to F24; one that cannot be
read falls back to Ctrl+O]. The keys the page itself uses (Ctrl+S, Ctrl+Enter, Ctrl+R, and so on) are written in `gui/web/commands.json` and
are not settings yet; that is the next piece of work for the page, shared with the Mac app. These settings are the shell's own
file, not yet rows of the shared settings table.

## Package

    powershell -ExecutionPolicy Bypass -File gui\win\publish.ps1

runs `dotnet publish` for x64 into `gui\win\publish\` (about 3 MiB). The host uses the installed .NET Framework and WebView2. This folder has no pdfmd in it.
The executable is `colophon-win.exe`. `-Output FOLDER` publishes elsewhere. The script empties its output folder first, but
only the default one or one it made before (it leaves a `.colophon-publish` marker); a different folder that holds
files is refused. It stops with an error when `dotnet` is missing, when `dotnet publish` fails or when no
`colophon-win.exe` came out.

## Installer

    powershell -ExecutionPolicy Bypass -File gui\win\installer\build.ps1 -Work FOLDER

makes `FOLDER\out\ColophonSetup-VERSION.exe` with Inno Setup 7 (`-Iscc` names its `ISCC.exe`, `-Python` a Python with pip;
`dotnet` and `git` must be on `PATH`). It carries the window and its support libraries, pdfmd and pypdf with a Python of their own, Pandoc and
Typst. The build reports the size of the staged files and the compressed installer. `-Quick` compresses less, for a trial.

- **What goes in** is written in `installer/parts.json`: version, address and SHA-256. An archive that is not in `FOLDER\archives` yet
  is fetched; one whose SHA-256 differs stops the build. pdfmd is packed from the last commit, not from the checkout.
- **For whom:** the person who runs it, without an administrator, in `%LOCALAPPDATA%\Programs\Colophon`.
- **Pandoc and Typst are tick boxes**, both on. Without one, pdfmd looks for the PC's own, as it does everywhere.
- **The Python is closed**: its `._pth` file names the only folders it reads, so no other Python on the PC changes it, and it
  changes none. `PATH` is set for Colophon's own pdfmd alone; the `pdfmd` command is not added to the PC.
- **An update** removes the old `python`, `tools` and `licences` folders first. Uninstalling leaves `%LOCALAPPDATA%\Colophon`.
- **Licences** are in the `licences` folder, with a page that says what is whose. Pandoc is under the GPL: put its source archive
  (`source` in `parts.json`) beside the installer on the release page, each time, in the version that is inside.

It is not signed, so Windows SmartScreen warns when it is started.

## Tests

    colophon-win.exe --selftest

runs the checks that need no window: the command line, pdfmd's location and child environment,
window placement, settings, key bindings, the files that may open in their own app and the child job.

`--smoke-mdz` opens, edits, saves and closes an `.mdz` in windows outside the screen: a stranger's file, Cancel, Don't Save, a crash and the next start, a save that never ends, a save
beside another program's file, a folder chosen while an archive still starts, an archive whose folder is gone, a file that is no archive. It needs pdfmd but no Pandoc, and pdfmd's data lies in its scratch folder too. By hand: the three dialogs (Open…, the question at closing, the copy for sharing), dropping
an `.mdz` onto the text and onto the preview, Open with in Explorer, and signing out of Windows with unsaved text.

`--smoke` runs a real page through `pdfmd --serve`, saves an edit, builds through the page's own Build and checks the page's PDF and Log tabs, the engine passed to pdfmd, a failed build, Stop, and closing over a build;
it uses a scratch project and never a real document. `--smoke-crash` simulates a crash for the job-object check
(`COLOPHON_CRASH_PIDFILE` names the file that receives the server's process id). The close prompt and the visual
result on screen are not verified by hand.

## CI

`.github/workflows/gui-win.yml` (by hand, and on a pull request that changes `gui/win/`) runs on `windows-latest`: it
builds the project, runs `--selftest`, runs `tests/test_colophon_win_publish.py` and does one real `publish.ps1`. It does
not run `--smoke` (that needs pdfmd and a PDF engine on the runner) and cannot check anything that needs a person at the
screen.

## What it has

The shell, its `pdfmd --serve` page, the page-driven build, light and dark, window placement, the close prompt and the
package script. Nothing in it has been verified by hand on screen yet.
