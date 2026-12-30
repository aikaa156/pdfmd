# Convert the main text of an MDZip document from outside the project

Commits: `b1bfe8fd`, `7d0190d4`.

Choose Files and a drop now take an .mdz. A refusal names the archive, including in a
mixed selection. The server uses the MDZip reader and its limits to choose the main
Markdown text. It checks the size of the upload and the space needed by the text and its
pictures. Only pictures named beside or below that text inside the archive can come with
it. Pictures dropped separately cannot be added.

The text goes through the same conversion as outside Markdown, with archive code and
settings held back. Convert names the other files left out and offers a separate download.
The original stays as it was. Open the project in Colophon to use its own settings.

Tests: the API first refused every archive with 415 and the browser showed no card for a
dropped archive. On Windows, eight modules then ran 208 tests with no failures and seven
platform or link skips. Checks included the manifest entry, picture and upload limits,
missing pictures, corrupt or ambiguous input, a Cyrillic archive name, the downloaded HTML
and the unchanged original. A separate check with mdz-max-files set to one refused a
two-file archive.

Not verified by hand: the native picker, very large archives or other operating systems.
The browser checks ran in headless Edge.
