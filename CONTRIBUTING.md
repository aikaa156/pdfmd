# Contributing to pdfmd and Colophon

Thank you for looking into this. Bug fixes, security fixes, better documentation and new features are all welcome, in the
core, in Colophon and in kits. You may also fork the project and take it your own way.

## Before you build something

- **A small fix** needs no question: send the pull request.
- **Something larger:** look into [TODO.md](TODO.md) first, and into the theme's file in
  [docs/design/](docs/design/INDEX.md), which each line of TODO.md names. If what you want to see released stands there, open an
  issue and say that you would like to take it. We may have a design or half-finished work that is not in the repository
  yet, and this way the two do not clash.
- **Something that stands nowhere:** open an issue as well, with what you want to do with it. Items marked *decide* or *later* are
  not agreed yet.

## Kit or core?

A kit adds a document type, a style or a template without a change to pdfmd ([docs/reference.md](docs/reference.md), "Kits").
Kits cannot do nearly everything yet, and a place to share them is planned. So changes to the core are welcome too, most of all those that let
kits do more, and also features that you believe belong in the core. Say in the pull request why.

## Tests come first

pdfmd is broad: a small change in one place can break something far away. So work test-first:

1. Write a test that shows the fault or describes the new behaviour, and see it fail.
2. Make the change, and see the test pass.
3. Run the tests of the area, and try the neighbouring cases: other output formats, empty and broken input, the setting off.

If you work with an AI agent, have it do the same, for example with the `test-driven-development` skill of superpowers or
anything like it. It also has to read [AGENTS.md](AGENTS.md), which has the rules for the code.

    git clone https://github.com/aliperdehan/pdfmd && cd pdfmd
    python3 pdfmd.py --version                                  # the checkout runs as it is
    python3 scripts/test_parallel.py test_tables test_kits      # the modules you name; without names all of them

Tests skip what needs a program you do not have (Pandoc, a PDF engine, git). Colophon has its own guides:
[the page](gui/web/README.md), [the Mac app](gui/mac/README.md) (with how to install it before a release) and
[the Windows app](gui/win/README.md).

## The pull request

- One subject for each pull request, against `main`.
- Say what changes for the person who uses it, what you tested and on which system, and what you did **not** test. The last one helps most.
- Leave the version numbers and `CHANGELOG.md` alone: they are raised when the change lands.
- No personal data, home folders or private documents in files, tests or commit messages. The repository is public.
- A person reads each pull request before it is merged. We may add a commit of our own to it.

## Say which AI helped

AI help is fine. Name it in each commit it worked on, with the model. The line that your tool adds by itself is enough when it
names the model:

    Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>

If your tool adds none, write the tool, the model and the provider's address:

    Co-authored-by: Antigravity (Gemini Neon) <noreply@google.com>

A local model counts as well. Give its size and its quantisation, as they say a lot about the result:

    Co-authored-by: Qwen4-35B-A3B (local, UD-IQ2_XXS) <noreply@localhost>

You answer for what you send, whoever wrote it. No other sign-off is needed.

## Security problems

Please do not open a public issue for a weakness that others could use. Report it privately: on GitHub under
[Security, Report a vulnerability](https://github.com/aliperdehan/pdfmd/security/advisories/new).

## Licence

What you send in is licensed as pdfmd is: [MIT](LICENSE-MIT) or [Apache 2.0](LICENSE-APACHE), as the user chooses.
