# Changelog notes of open pull requests

One file for each pull request, named after its branch (`convert-explorer.md`). When the change lands, its text goes into
[CHANGELOG.md](../../../CHANGELOG.md) under the version it gets there, and the file is deleted. So this folder is empty most of the time.

    # Windows: Convert with Colophon in the Explorer

    Commits: `ed0be963`, `500f7513`.

    What was wrong or missing, and why. What changes for the person who uses it. New settings with their defaults.

    Tests: which ones, on which system, and which of them failed before the change. Not verified: what nobody has tried.

The rules are those of the changelog, without the version number and without the line "Pre-edit state":

- One heading and one text for each change that stands by itself, with the commits that make it. Two changes in one pull request are two headings.
- The cause, the change, the tests and what was not verified all belong in it. Length is fine.
- Plain words, British spelling, no names of people, no home folders.
- Lines of about 90 columns: `python3 scripts/wrap_changelog.py --write docs/design/changelog/NAME.md`.
- Write the commit numbers in a last commit of its own. After a rebase they are new ones: correct them.
