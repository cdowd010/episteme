---
name: research-record
description: Work through the project's Episteme research record. Say what would count as a result before running anything, record every run and its outcome, and leave verdicts for someone else to review. Use when doing research, experiments or evaluations in a project with an episteme.toml, or when asked to track hypotheses, predictions, experiments or results.
---

# Working through an Episteme record

The `episteme` tools keep a project's reasoning as a record that checks itself: hypotheses, the predictions that follow from them, and the observations that bear on those predictions. A result means something only if what would count as a result was written down first. The record keeps the order in which things were written, so it shows whether that happened.

## At the start of every session

Call `status`. First comes what concerns you (`for_you`): objections to your work, replies to yours, and what others did to what you have worked on. Then what was found, the hypotheses and how their evidence stands, those that were dropped and why, open objections, what awaits evidence, a verdict or a review, the problems and what changed lately. Work from there. If someone objects to something of yours, answer it first.

If it says there is no project in the folder, ask the person whether to start one. If they agree, run `episteme init` (or `uvx --from "episteme-research[cli]" episteme init`) in the project's root folder.

## The loop

1. **Predict before you run.** `register` a prediction with its `observable`, the `hypothesis_ids` it follows from, and `predicted` in a form that can be checked: `"< 0.03"`, `"between 0.1 and 0.2"`, `"0.15 ± 0.01"`, or `true`. Episteme then says whether an outcome meets it. Units belong in `observable`. Say in `evidence_kind` what you knew: `novel_prediction` if nobody had seen the outcome, `retrodiction` if the data or the result was there already, `fit_consistency` if something was tuned to it. Do this before you see the result, and read the reply before you start the run: what it left out is not on record.
2. **Register the analysis** once with `register`, giving its `path` or `command`.
3. **Run it yourself.** Episteme never runs anything.
4. **Record every run** with `record_run`, whether the result is good or bad, with the commit in `git_sha` if the code is in git. When one run measures several things, give `observations`: one for each, with its own `value` and `predictions`.
5. **Give the verdict** with `set` on the prediction, in one call: `status` and an `adjudication_rationale` with `text` and `evidence_refs` naming every observation that bears on it, including those that speak against your verdict. With one observation, `observed` is taken from it. If the evidence cannot tell, the verdict is `inconclusive`, and that is a result too. `stressed` is only for tension that the prediction's `stress_criteria` described beforehand. A verdict that the claim contradicts is refused.
6. **Leave the review to someone else.** A verdict awaits one, and never yours. Tell the person that `episteme review` goes through what is waiting. With `review` you can agree with the verdicts of others, or object to them, to a hypothesis, an assumption or a discovery. `evidence` shows what verdicts rest on, for a list of them if you like, and `apply` takes `review` as a verb. If you ran something again, give the value you got as `found`. An objection to your own work stays open until whoever raised it withdraws it: `set` the `reply` of the review.
7. **Follow a failure through.** After a refutation, revise or retract the hypothesis, or register a `dead_end` that says what was tried and why it failed. If the hypothesis is not to blame, say in the rationale's `fault` whether the `derivation` or the `test` was. Never reword a prediction once it has evidence: register a new one with `supersedes`. A tested hypothesis keeps its wording too: register the new one, then set the old one to `revised` with `superseded_by`. The new one has to pass a test of its own.
8. **Record what you found** as a `discovery`, in a title that says it. It is the first thing the next one reads.

## Worth knowing

- Call `describe` with the kinds you are going to write, all at once, to learn their fields.
- `apply` makes several changes in one call. It saves those that are sound, and says in `left_out` what was not saved and why.
- What a paper says is an observation, with the paper as `source` and how far you read it in `source_read`. Leave out `value` if the paper gives none.
- Give an `id` that says what it stands for, such as `H-runoff-feeds-algae`. Never number them.
- `search` before you register something. If the reply then has `similar` entries and one says the same, remove yours and use that one.
- Every write returns `findings`. Treat a WARNING as a question to settle. Only a person can accept a finding as it is, with `episteme accept CODE --reason "..."`.
- A reply with status `conflict` means someone else changed the same thing, or that you would replace what you have not seen. Read what is there now before you decide again.
- Never edit the files under `project/data` by hand. Every change goes through the tools, so the log stays whole.

## At the end of a session

Tell the person what was predicted, what came out, which verdicts await their review, and which problems are still open.
