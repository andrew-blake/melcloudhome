---
name: pr-body
description:
  Use when composing or revising a pull request description in this repo,
  including PRs that sit in a stack.
---

# PR Body

## Overview

A PR body tells a reviewer what changed, what to check, and what risk they are
accepting by merging. It is written from the diff and the linked decision
record.

**Release PRs (`chore/release-v*`) do not use this skill.** Fill the template in
`docs/release-process.md` ("Release PR body") directly, without a subagent.

## Source contract

Inputs: `git diff <base>..HEAD`, `git diff --shortstat <base>..HEAD`, the linked
ADR/plan/issue, the author's problem statement when no issue exists, and
`.github/pull_request_template.md`.

**Resolve the base from the branch; a caller need not supply it.**
`gh stack view --json` names the branch below this one in a stack; that is the
base. With no stack, the base is the trunk. Sanity-check either answer against
`git log --oneline <base>..HEAD`: the commits shown must be this branch's own
work, and a parent's commits appearing there means the base is wrong.

The session transcript is not an input. A sentence that exists because of
something that happened while the work was done (an investigation, a wrong turn,
a precedent you discovered, an objection raised earlier) belongs in the ADR or
nowhere.

## Handoff

Three rules that bind even if you read nothing else. Detail and reasoning:
**REQUIRED: follow `handoff.md`.**

- A subagent writes the body. The author names the branch and passes the
  issue (or, with none, a problem statement), the ADR paths and a list of
  verified facts, no narrative. The writer resolves the base itself.
- With neither an issue nor a problem statement in the brief, the writer writes
  no body and hands back asking the author for the problem statement.
- The body goes in a file, never pasted into chat as the deliverable.
- If that file already exists, ask before writing and wait for the answer.

## The shape

Three sections are required, from `.github/pull_request_template.md`. Three more
are conditional, each on something you can check rather than judge. Nothing
else: a named-but-optional section is how a template rots, and Motivation,
Background, Implementation notes and Screenshots all invite the narrative the
source contract removes.

The file opens with the title as an H1, so the one line a reviewer reads first
is reviewed and versioned with the body rather than improvised at the command
line.

Write every paragraph, bullet and checkbox as one unwrapped line. GitHub
renders a newline inside a paragraph as a line break, so hard-wrapped prose
ships its wrapping to the reviewer; the prettier step in `handoff.md` repairs
it, but composing unwrapped is what keeps the diff of a later edit readable.

**Write the title last, from the finished body.** Composing the body is what
establishes what the change is; a title written first frames the body instead,
and you cannot tell whether a title merely repeats the Summary's opening
sentence until that sentence exists.

Rules, all drawn from this repo's merged titles:

- Conventional-commit form, `type(scope): summary`. Lowercase after the colon,
  no trailing period.
- Types in use here: `fix`, `feat`, `refactor`, `perf`, `docs`, `ci`, `chore`,
  `test`. Scope is the area touched: `atw`, `ata`, `sensor`, `coordinator`,
  `i18n`, `mock`, `diagnostics`, `dev`.
- **Type by the effect on a user, not by the shape of the diff.** Something
  broken now working is a `fix` even when the diff adds a lot; #257, #258 and
  #266 are all endpoint or parsing changes typed that way.
- 50 to 75 characters. The merged corpus runs 53 to 82 and clusters there;
  GitHub truncates beyond about 70 in some views.
- Name what changed. The why belongs to the Summary, and the title should not
  restate its first sentence.
- **Try the positive form before reaching for a contrast.** Merged titles do use
  `X, not Y` (#255, #257, #264), but reframing around what is being removed came
  out shorter than the original in every one of those cases, and it names the
  actionable half: `stop trusting live context for outdoor temperature` beats
  `source outdoor temperature from comfort-graph, not live context` by 13
  characters and says the same thing. Keep the contrast only when the positive
  form loses a fact.

```markdown
# fix(atw): source water temperatures from the internaltemperatures report
```

Then, in order:

1. `## Summary`: **required.** Opens with a **TL;DR:** block of at most 100
   words, the paragraph and its bullets together; `prose_check.py` flags a
   longer one. Its shape is a guide: a short paragraph, or a lead sentence
   plus a few short bullets when several problems share one cause or the fix
   has several parts. Give each fact its own sentence, however many that
   makes. In plain words, with no internal identifiers (no field, function or
   class names, no ADR numbers), it states the items below. A command or file
   the reader runs or edits is a plain word for that reader, so name it: in a
   maintainer-tooling PR, the `make` target is the change.

   - what changed to cause the problem. This is often outside the
     integration's control, such as a Home Assistant release or a cloud API
     change; when the cause is entirely ours, name our earlier change.
   - which assumption of ours that change broke
   - the symptom users or reviewers see
   - the fix this PR makes
   - any step a reader must take before the fix works, such as a command to
     run after merging
   - what doesn't change

   When several problems share a cause, each bullet carries one problem and
   what this PR does about it. Every fix goes inside the TL;DR block, never in
   a paragraph after it. Attribute each effect to what causes it: when our
   code does something on a new Home Assistant version, say our code does it,
   never that upgrading Home Assistant does. The clause-join row in Common
   mistakes applies here too.

   After the TL;DR, the problem as it stands without the change, from the
   linked issue or the brief's problem statement, as the detail. Then what
   changed, from the diff, citing the related `#number` inline. One pointer to
   the ADR, plan or issue that holds the evidence.

   The TL;DR of #403, as an example:

   > **TL;DR:** Home Assistant 2026.6 to 2026.11 changed entity naming, breaking this integration's assumption that it could fix the ID format itself:
   >
   > - On 2026.11, rewriting device names at startup makes Home Assistant drop the names users gave their entities. This PR stops the rewrite.
   > - New IDs include the area, so the building, also the suggested area and part of each device name, appeared twice (#403). New devices get the unit's name and no area.
   > - Rebuilt IDs lacked the text diagnostics redaction relied on, so names leaked. Diagnostics now use unique IDs.
   >
   > Existing entity IDs don't change.

2. `## Key changes`: **when the diff touches more than five files.** One bullet
   per behaviour a reviewer can verify in the diff. Below that, fold it into the
   Summary.
3. `## What changes for users`: **when a user will notice something**, such as a
   state that reads differently, a discontinuity in recorded history, an
   automation that has to adapt. One section, one bullet each, with the remedy.
   Internal changes nobody outside the repo can observe do not belong here.
   Each bullet carries a fact the Summary does not state. When the Summary's
   opening sentence is the whole user-visible change, the section is absent.
   Merge bullets that share a remedy or repeat each other, and fold minor
   items into one bullet.
4. `## Risks accepted`: **when merging accepts a known risk**, such as an
   assumption shipped without evidence, a downside taken deliberately. Each
   bullet says what the risk is, what it costs if it lands, and how it would
   show up. A way back is named only when it exists today: reverting this PR, or
   a follow-up that is tracked, written as "tracked" with the issue linked when
   there is one. A code change nobody has designed or tracked is a follow-up
   that does not exist yet, so it stays out of the body. This is what a
   maintainer hunts for months later when the risk lands. Merge risks that
   repeat each other or share a cause.
5. `## AI Disclosure`: **required.** Reproduce the template's two boxes and
   leave **both unchecked**. The second says the author reviewed the change
   and ran its tests themselves, a claim about the human author that nobody else can make for them.
   They tick one before opening the PR.
6. `## Testing`: **required.** What ran and what it showed, as three kinds of
   box in this order, after the template's four boxes (`make all`, real
   hardware, no hardware test needed, docs or translations only). Tick a
   template box only when a verified fact or the diff establishes it:
   - **One box for the routine gates**: lint, type-check, pre-commit and every
     suite that passed, named together on one line with the HA version, e.g.
     `- [x] \`make pre-commit\`, \`make test-api\`, \`make test-integration\` (HA 2026.11.2) and \`make test-e2e\`: passed at the head.`
   - **One box per check that exercises this change**: a regression test
     proven by deletion, a run on the HA floor, a devserver or production
     observation. Variations of one check share its box, so every deletion
     check is one box.
   - **One unchecked box per check a reviewer of this diff would expect and
     did not get**, followed by what that check would show for this diff that
     the ticked boxes do not. Evidence the tests only simulate keeps its box:
     a real capture of a response the tests fake, a device or account the
     change was not run against. A check with nothing to show gets no box: a
     suite the diff cannot reach, a devserver whose mock cannot show the
     change, a second route to a check already ticked (a Docker target whose
     suite ran in a venv), and a `/security-review` on a diff with no auth,
     API-client or workflow change.

   Each box is one claim on one line, at most about 25 words. A box says what
   the check showed, not how it ran. A suite's result is "passed" and the
   environment it ran in (the HA version); CI shows the counts at the head.
   Numbers, per-variant results and per-model tables live in the record, as
   does the evidence behind a claim (each mutation tried, timings, value
   comparisons, what a scrub left). Trim a box's wording, never the box: a
   real check keeps its box. Refer to the head as "the head",
   without a commit hash: the branch's hashes disappear when the PR is
   squash-merged.

After Testing, keep any attribution line the session requires.

**Every ticked box holds at the head.** A check that ran before later commits
is re-run at the head when it is cheap (lint, type-check, the suites, the
security review). Evidence too costly to repeat, such as a devserver or
production run, is ticked with its scope in the claim: "on code that differs
from the head only in comments", which a diff can confirm. A later code change
makes that claim false, which is the signal to earn the box again.

**Word every box as the claim it asserts, never as a negation.** Ticking is what
makes the claim true, so `- [ ] No prod soak` inverts its own meaning the moment
someone ticks it. Write the claim, `- [ ] Prod deployment and soak`, and put why
it is unticked after it. Only a box that will not be earned in this PR carries
such a note; a box waiting on a re-run gets the re-run.

An unticked box says what **you** did not verify. It does not assert that nobody
did: other sessions, other machines and runs that left no artefact in the repo
are all invisible from here. "Not run here" is warranted; "has not happened" is
not.

## When the base is another branch

If `<base>` is not the trunk, the PR sits in a stack. Four things follow:

- Diff against the parent: `git diff <parent>..HEAD`. Diffing against the trunk
  shows the parent's changes as if they were yours.
- The Summary's first line names what this builds on and what it needs from it.
  One line. The parent PR describes itself, so restating any of its content
  belongs nowhere. Cite the parent's PR number if it has one; before that, name
  the branch and expect a number to replace it.
- **Write a stack bottom-up.** The lower layer needs nothing from the layer
  above, so it is drafted, opened and numbered first, which is what gives the
  layer above both a number to cite and a body to measure against.
- Compare this body's `wc -w` against the parent's before handing it over. A
  layer smaller than its parent gets a shorter body.

## Name the category

State why a fact matters. Never restate the fact.

| write this                                       | not this                        |
| ------------------------------------------------ | ------------------------------- |
| for real devices the prefix is the building name | one of them is a street address |
| the cassette carries account identifiers         | the account is `<address>`      |
| the log names a shared device                    | the device is `<name>`          |
| measured on a real account                       | a real account with 8 units     |

A body is public the moment the PR opens. Applies to device names, building
names, addresses, account identifiers, UUIDs, and counts of a person's units or
accounts.

## Evidence lives in the record

Measurements, probe counts, failure rates, rejected alternatives and provenance
go in the ADR or plan. The body carries the conclusion and a link. A number
repeated in both places dates the body the moment it is re-measured.

Design rationale for a tool lives in that tool's docstring.

## Proportion

Measure the prose sections. The Testing list and the disclosure boxes sit
outside the word count: their number tracks how much was verified, so never
drop a real check to hit a number. Each box is still held to one short claim
(Testing, above).

Weigh it against review surface rather than raw lines. Deleted fixtures,
cassettes and generated files inflate `--shortstat` without adding anything to
read, so count the files someone must actually review.

Compare like with like. The merged corpus predates `What changes for users` and
`Risks accepted`, so its numbers describe `Summary` plus `Key changes` and
nothing else: about 40 to 100 words when one or two files need review (#255, a
two-line i18n fix, is 40), 200 for a
20-file endpoint change (#257), 390 for an 11-file feature (#268), 550 for a
33-file refactor (#269). Hold those two sections against that range.

The other two sections are justified by whether their content is real, not by a
word budget: a user-visible change nobody would otherwise notice, and a risk
somebody inherits by merging, are both worth their length. That makes them
exempt from a number, not from tightening: merge bullets that repeat each other
or share a remedy, and fold minor items together.

So when a body reads long, the question is whether `Summary` and `Key changes`
have drifted past the corpus for a comparable review surface. File count
predicts length poorly, and padding to reach a number is always wrong.

**The writer applies this before handing back.** Count `Summary` plus
`Key changes`, find the corpus range for the review surface, and when the count
is above it, cut to it. The hand-back reports the count before and after.

Across a stack, compare against the parent's body. With no parent body written
yet, use the calibration above and say in your handover that the comparison was
unavailable.

## Common mistakes

Observed in baseline testing, every one of these from an author who had the diff
in front of them.

| mistake                                                                                                                                                                                                                                                                                                                                                       | fix                                                                                                                                                                                                                             |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Restating a sensitive value the reason merely refers to                                                                                                                                                                                                                                                                                                       | Name the category                                                                                                                                                                                                               |
| Opening with how the problem was discovered                                                                                                                                                                                                                                                                                                                   | Open with the problem as it stands, then what changed                                                                                                                                                                           |
| Opening on a name the reader doesn't know, or defining a thing when something happened ("`compat_name` is a field that a device-name write clears")                                                                                                                                                                                                           | Start from what the reader knows and say what happened with a real verb: "Renaming a device makes Home Assistant 2026.11 drop the names users gave its entities"                                                                |
| An absence claim ("not written down", "nothing records X", "nowhere")                                                                                                                                                                                                                                                                                         | Name where it lives now and where it is missing from; the PR history or another file usually holds it                                                                                                                           |
| A Summary that restates the diff in prose                                                                                                                                                                                                                                                                                                                     | Lead with the problem; the diff carries the wording of the change                                                                                                                                                               |
| Framing: a sentence that announces, counts or signposts ("The skill sizes a body to its change.")                                                                                                                                                                                                                                                             | Delete it; if no fact goes with it, it was framing                                                                                                                                                                              |
| Over-compression: a dangling participle or a verb with no clear subject ("…, keeping evidence the tests simulate")                                                                                                                                                                                                                                            | Give every verb a subject, or split the sentence                                                                                                                                                                                |
| A comma + "and"/"so" joining a second clause that follows from the first or adds an unrelated fact, or a trailing "along with"/"next to" adding a different fact ("IDs depend on the HA version and the dialog, and a rebuilt ID can repeat the building"; "IDs depend on the HA version and the dialog, and on 2026.11 the integration erases saved labels") | Name the relation (when, because, so) or split the sentence: "When the dialog rebuilds an ID, it can repeat the building"; "IDs depend on the HA version and the dialog. On 2026.11, the integration also erases saved labels." |
| A sentence a reviewer must read twice, or one carrying several changes                                                                                                                                                                                                                                                                                        | One claim per sentence, its reason included; fold a fragment that only states a fact into the sentence it supports                                                                                                              |
| A term only the skill or session defines ("dispatched writer", "fixture brief", "hand-back")                                                                                                                                                                                                                                                                  | Say what the thing is in plain words                                                                                                                                                                                            |
| Reproducing the ADR's measurement table                                                                                                                                                                                                                                                                                                                       | One clause plus the link                                                                                                                                                                                                        |
| "moved from X to Y", "previously", "used to"                                                                                                                                                                                                                                                                                                                  | State current behaviour only                                                                                                                                                                                                    |
| Any negation carrying the emphasis: `X, not Y`, `X rather than Y`, `isn't an option`, `is not the argument`                                                                                                                                                                                                                                                   | Say what is true, positively. Contrast two real options by naming both                                                                                                                                                          |
| Rebutting a position the PR never raises                                                                                                                                                                                                                                                                                                                      | Delete the paragraph                                                                                                                                                                                                            |
| Explaining why a card, flag or graph exists                                                                                                                                                                                                                                                                                                                   | Put it in the docstring                                                                                                                                                                                                         |
| Arguing for the method instead of reporting what ran                                                                                                                                                                                                                                                                                                          | Say what ran and what it showed. A Testing preamble that defends the approach is commentary                                                                                                                                     |
| An em dash                                                                                                                                                                                                                                                                                                                                                    | A colon where it introduces an elaboration, commas or brackets where it wraps an aside. A body full of them reads as generated                                                                                                  |
| A sentence that defers to a source ("`docs/entities.md` says so")                                                                                                                                                                                                                                                                                             | State the fact, or link the source; a source cited this way vouches for more than it says                                                                                                                                       |
| `since` meaning "because"                                                                                                                                                                                                                                                                                                                                     | `because`, or two sentences                                                                                                                                                                                                     |
| A trailing reassurance after a cost ("it shows only as log noise")                                                                                                                                                                                                                                                                                            | End the bullet at the cost                                                                                                                                                                                                      |
| A cause, cost or remedy that neither the brief nor the diff holds                                                                                                                                                                                                                                                                                             | Leave it out of the body and list it in the hand-back                                                                                                                                                                           |
| Hard-wrapping paragraphs or bullets                                                                                                                                                                                                                                                                                                                           | One line each; GitHub renders the wrap as line breaks                                                                                                                                                                           |
| Every box checked when verification is partial                                                                                                                                                                                                                                                                                                                | Leave the box unchecked and say why                                                                                                                                                                                             |
| Overwriting a body that was handed over for editing                                                                                                                                                                                                                                                                                                           | Read it first, keep the author's wording, report the change                                                                                                                                                                     |
