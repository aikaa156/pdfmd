# A bare address in a template field stays text

Commit: `4e8593c3`.

The Markdown reader made a link of a bare address even when it was the
whole value of a front matter field. A LaTeX template that supplied its
own URL command then got another one inside it. When bare links are on,
pdfmd now quotes the colon of a top-level HTTP or HTTPS address in the
copy that Pandoc reads. Explicit links and the document body keep their
meaning. The original document stays untouched.

Tests on Windows: the LaTeX and HTML templates first received a nested
URL command and a link respectively. Both now get the address, and body
links still work. Quoted fields, prose and literal blocks were checked
too. The generated TeX was inspected without running a TeX engine.
