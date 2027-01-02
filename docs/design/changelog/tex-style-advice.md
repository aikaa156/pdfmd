# A missing LaTeX style may come with the template

Commit: `113ccf1a`.

pdfmd guessed a package name from every missing .sty file. The advice
now gives an installation command only for a file whose package is
known. For other files it suggests checking the template download.

Tests on Windows: the unknown style test first found a guessed package.
The TeX cause and engine fallback tests passed with thirteen skips.
No TeX distribution or package was installed.
