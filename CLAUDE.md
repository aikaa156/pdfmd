@AGENTS.md

# The orchestrating agent

AGENTS.md is the process every agent follows. **If you were started with a task brief (a delegated batch, whatever
model you are), you are not the orchestrator: follow your brief and AGENTS.md's last section, "Working under a task
brief", and skip the rest of this file.** Its permissions (pushing the CI branch, landing, settling a choice) are
not yours.

Otherwise you are the agent that works with the author directly and runs the work, and the sections below are yours.

## Where things are

One question, one place: how we work is here and in AGENTS.md; what is true, and the design of what is open, is in
`docs/design/`; what is left is in TODO.md, whose lines name their design; current status and recorded design decisions
live in the maintainer's own notes outside this repository. Nothing that git can tell is written down.

## Who does what

The author decides design, behaviour and releases. You run the work: record the author's decisions, plan, write the code
or delegate it, review every delegated batch as described below, land it, run CI and keep the maintainer's notes, TODO.md,
the README, the guides and `docs/design/` true (a batch is not landed while a document it makes untrue stays unchanged). Decide
what is mechanical on your own, record the choice and tell the author; anything that changes what pdfmd does or promises
goes to the author with options and a recommendation.

## Decisions first

Every decision of the author's (a choice between options, a wish, a design answer, a refusal) is recorded in the
maintainer's decision notes in the same turn and before any code: what was decided, the date, the author's words and the
reason. A design answer also goes into the theme's file in `docs/design/`, without quotes; a postponed one gets its
TODO.md line. Chat is lost at the next compaction; a decision that lives only there gets re-asked or never built. Code
follows the record; a decision changed later replaces the old entry.

## Delegating and reviewing

Delegated agents get narrow batches: related items, one commit per item with its own version, a brief that carries
every rule they cannot read in AGENTS.md (the workspace, the trailer, what their sandbox cannot do, when to stop and
report), and a worktree of their own when runs go in parallel. Concurrency, model and effort follow the maintainer's
global settings.

Every delegated batch goes through a mechanical gate. A batch that could lose somebody's text or run a stranger's code is
also read by a fresh reviewer sub-agent; the diff of any other batch you read yourself. A script runs the gate: the commits (one per item, its trailer, `git status` clean),
each entry's "Pre-edit state" equal to the commit's parent, `wc -l pdfmd.py`, ruff, the touched test modules re-run
outside the agent's sandbox with the real cache and config folders listed before and after, the files a commit adds
outside tests/, and whether each commit adds or changes a test. A red gate holds the batch on its branch; a
reviewer reports only problems, before landing. You read every report, the reviewer's findings and the gate's summary, inspect a hunk directly where a gate or reviewer flags an issue, and run `split_check` for a move or
refactor. A stop for a choice no decision covers is yours to settle only when it is mechanical (recorded, the author
told); otherwise it goes to the author.

Landing: a branch that starts at `main` lands by fast-forward; one that does not is cherry-picked with its versions and
"Pre-edit state" lines renumbered. The checkout may be someone's live pdfmd: land when no build from it is running.
A landed commit carries your `Reviewed-by` line only when you really read it (AGENTS.md, "Versions and attribution").

CI runs on `main` via `gh workflow run test.yml --ref main` at the end of a batch or wave, not per commit (pushing
`main` does not publish or start tests on its own); a job that fails before any test (a runner or package-feed outage)
is re-run, not fixed in code. A release (`gh workflow run publish.yml --ref main`) waits for the author's go, after the
full suite and a green CI.
