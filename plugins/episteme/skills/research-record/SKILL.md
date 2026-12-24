---
name: research-record
description: Work through the project's Episteme research record. Say what would count as a result before running anything, record every run and its outcome, and leave verdicts for someone else to review. Use when doing research, experiments or evaluations in a project with an episteme.toml, or when asked to track hypotheses, predictions, experiments or results.
---

# Working through an Episteme record

The `episteme` tools keep a project's reasoning as a record that checks itself: hypotheses, the predictions that follow from them, and the observations that bear on those predictions. A result means something only if what would count as a result was written down first. The record keeps the order in which things were written, so it shows whether that happened.

## At the start of every session

Call `status`. It gives the aims, the hypotheses and how their evidence stands, the predictions that await evidence or a verdict, the verdicts that await review, the problems and what changed lately. Work from there.

If it says there is no project in the folder, ask the person whether to start one. If they agree, run `episteme init` (or `uvx --from "episteme-research[cli]" episteme init`) in the project's root folder.

## The loop

1. **Predict before you run.** `register` a prediction with its `observable`, the `hypothesis_ids` it follows from, and `predicted` in a form that can be checked: `"< 0.03"`, `"between 0.1 and 0.2"`, `"0.15 ± 0.01"`, or `true`. Episteme then says whether an outcome meets it. Do this before you see the result.
2. **Register the analysis** once with `register`, giving its `path` or `command`.
3. **Run it yourself.** Episteme never runs anything.
4. **Record every run** with `record_run`, whether the result is good or bad, with the commit in `git_sha`. When one run measures several things, give `observations`: one for each, with its own `value` and `predictions`.
5. **Give the verdict** with `set` on the prediction, in one call: `status`, `observed`, `observed_uncertainty`, and an `adjudication_rationale` with `text` and `evidence_refs` naming every observation that bears on it, including those that speak against your verdict. If the outcome does not meet the claim, the prediction is `refuted`, or `stressed` if it is in tension rather than wrong. A verdict that the claim contradicts is refused.
6. **Leave the review to someone else.** A verdict you give on evidence that only you recorded awaits review. Never review your own. Tell the person that `episteme review` goes through what is waiting.
7. **Follow a failure through.** After a refutation, revise or retract the hypothesis, or register a `dead_end` that says what was tried and why it failed. Never reword a prediction once it has evidence: register a new one with `supersedes`.

## Worth knowing

- Call `describe` with a resource before writing one, to learn its fields.
- Every write returns `findings`. Treat a WARNING as a question to settle. Only a person can accept a finding as it is, with `episteme accept CODE --reason "..."`.
- A reply with status `conflict` means someone else changed the same thing: read it again before you retry.
- Never edit the files under `project/data` by hand. Every change goes through the tools, so the log stays whole.

## At the end of a session

Tell the person what was predicted, what came out, which verdicts await their review, and which problems are still open.
