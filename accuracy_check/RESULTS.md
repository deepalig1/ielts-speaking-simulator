# AI accuracy check — results log

One rater (the author) hand-scored 18 drafted test answers, two per topic card, with `accuracy-scoring.html`. The tool's judgements were then compared with those scores. To avoid tuning the prompt to these exact answers, the answers are split into a tuning half (A01, A04, A05, A08, A09, A12, A13, A16, A17) and a held-out test half (A02, A03, A06, A07, A10, A11, A14, A15, A18). Changes are made by looking at the tuning half, and the test half is reported separately as the fairer estimate.

One correction was made to the hand scores before comparing: Linking variety (D) for A05, A09, A11 and A13 was changed from 1 to 3, after a recount showed six or more linking words in each.

## Version 1 (Milestone 1 prompt, gpt-4o-mini)

Exact agreement with the hand scores:

| Criterion | All 18 | Tuning half | Test half |
|---|---|---|---|
| A. Task coverage | 78% | 78% | 78% |
| B. Development | 28% | 22% | 33% |
| C. Organization | 17% | 11% | 22% |
| D. Linking variety | 78% | 89% | 67% |
| E. Length | 100% | 100% | 100% |

Point-level agreement: covered 88% (kappa 0.51), developed 54% (kappa 0.24). The rule-based fallback alone agreed better on Development (56%) and Organization (56%).

The AI was consistently more generous than the human rater. It marked almost every covered point as developed, quoting only the sentence that named the point ("She taught me cooking.", "It was difficult."). It accepted related facts as covering a point ("It was very crowded" for "what you expected it to be like"; "I learned in two weeks" for "how you learned it"). It called 15 of 18 answers "linked", including strings of short, unconnected sentences.

## Changes for version 2

The prompt now asks for two separate quotes per point: the words that answer the point's exact question, and a different detail, reason or example that develops it. The code checks that both quotes really appear in the answer and that the detail adds new words, so a point is only developed when there is evidence. The prompt gives invented examples of related-but-wrong quotes, defines "listed" concretely, and orders hints by priority (missing point, then undeveloped point, then linking).

Organization is now capped by the rule-based linking measure: the AI can lower the level but cannot rate an answer above what its actual linking supports. Hints now always lead with a skipped card point.

## Version 2 (evidence-based prompt, gpt-4o-mini)

Exact agreement with the hand scores (version 1 in brackets):

| Criterion | All 18 | Tuning half | Test half |
|---|---|---|---|
| A. Task coverage | 78% (78%) | 78% (78%) | 78% (78%) |
| B. Development | 39% (28%) | 22% (22%) | 56% (33%) |
| C. Organization | 56% (17%) | 44% (11%) | 67% (22%) |
| D. Linking variety | 78% (78%) | 89% (89%) | 67% (67%) |
| E. Length | 100% (100%) | 100% (100%) | 100% (100%) |

On the held-out test half, weighted kappa rose from 0.14 to 0.77 for coverage, 0.13 to 0.70 for development and 0.19 to 0.79 for organization, and every criterion is now within one level of the hand score on all nine answers. Across all 18 answers, agreement within one level rose from 72% to 94% for development and from 72% to 100% for organization. Point-level agreement is 86% for covered and 64% for developed (54% in version 1).

The test half improved more than the tuning half, which suggests the changes are general rather than fitted to particular answers. The AI's development errors now go in both directions (lower than the rater on A01 and A11, higher on others) instead of always being generous.

One bug was found while reviewing version 2's evidence: on A09 the model shortened a quote with "..." and paraphrased part of it, the evidence check rejected it, and the tool wrongly said a point was missing. Shortened quotes are now accepted when their real pieces make up at least half the quote and one real piece has four or more words. The figures above include this fix, which was applied to the saved model responses without new calls.

The remaining disagreements mostly reflect a strict rater rather than clear AI errors: the rater gave Organization 2 to most strong answers that the tool rates 3, and marked brief mentions of a point in weak answers (A04, A14, A16) as not covered. Further tuning was stopped here to avoid fitting the tool to one rater's strictness.

## Limits

There is one rater, so the reference scores carry that person's own strictness. The answers were written to hit specific levels, so they are cleaner than real learner answers. The author saw the version 1 errors on all 18 answers before writing version 2, so the test half is not fully blind; the changes were written as general rules rather than fixes for particular answers to limit this.
