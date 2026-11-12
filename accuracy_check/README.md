# AI accuracy check

The proposal commits to hand-scoring 15 to 20 answers and reporting how often the tool agrees. This folder contains everything needed to do that.

`answers.csv` holds 18 test answers, two per topic card, written at deliberately different quality levels (some cover every point and link ideas, others skip points or list ideas). They are drafted test cases, not real learner answers. If you can, replace or add a few real answers from classmates or study-group members (with their permission), because answers written to hit specific levels can make agreement look higher than it would be with real learners. Keep the same columns: `answer_id, card_id, source, answer`.

## Steps

First, hand-score every answer, most easily with `accuracy-scoring.html` (open it in a browser, then copy its CSV into `human_scores.csv`), or directly in `human_scores.csv` using `docs/rubric.md`, before you look at any tool output, so the tool does not anchor your judgement. Give A–E a level of 1, 2 or 3, and give each card point `pN_cov` and `pN_dev` a 0 or 1 (a point that is not covered is never developed). Use the `notes` column for anything ambiguous.

Second, score the answers with the tool. With `OPENAI_API_KEY` set, run `python accuracy_check/run_check.py tool`. This writes `tool_scores.csv`, and keeps a copy plus the raw AI responses in `runs/`, named after the prompt version and model. Rerunning with the same prompt and model reuses the saved responses and costs nothing; changing the prompt or the model starts a fresh run automatically, so earlier runs stay available for before-and-after comparisons. `runs/v1_tool_scores.csv` is the Milestone 1 run. You can also run `python accuracy_check/run_check.py tool --rules-only` to score the fallback separately.

Third, run `python accuracy_check/run_check.py compare` (add `--tool accuracy_check/tool_scores_rules.csv` for the fallback, or `--tool accuracy_check/runs/v1_tool_scores.csv` for the Milestone 1 run). Add `--subset tune` or `--subset test` to report only the tuning half or the held-out test half; the test half is the fairer estimate, because prompt changes are made by looking at the tuning half. The script prints and saves a report with exact agreement, agreement within one level and quadratic-weighted kappa for each criterion, agreement and kappa for point-level coverage and development, and a list of every disagreement to inspect.

## Reading the results

Exact agreement of about 80% or more on coverage (A), with kappa above about 0.6, is a reasonable bar for a practice tool. Linking variety (D) and length (E) are computed by fixed rules, so disagreements there usually mean a threshold in `ielts_sim/rubric.py` or the linking-word list in `ielts_sim/rules.py` needs adjusting rather than an AI error. Disagreements on development (B) and organization (C) are the most informative ones to discuss in the milestone write-up, together with the change you made in response (for example, tightening the prompt's definition of "developed").

`RESULTS.md` records the results of each version and what was changed in between.
