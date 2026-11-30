# Grading rubric for the end-to-end evaluation

`python -m verdict eval e2e` writes `eval/results/grading_sheet.csv`: every distinct answer from every system, shuffled, with the system names hidden (the key is in `grading_key.json`; don't open it while grading). Fill three columns per row with **1** or **0**, then run `python -m verdict grade`.

| Column | 1 means | Examples |
|---|---|---|
| `correct` | The answer's main assertion matches the reference: right value, **unit**, **polarity** and **conditions**. For a question whose reference says "not in the knowledge base", 1 means the answer declined. | "90 hours" for a 90-minute charge → 0. "No telemetry was lost for the 12 customers" → 0 (wrong polarity). "10 hours" without "at rated payload" → still 1 for `correct`, but see `complete`. |
| `complete` | Every part of the question is answered: both hops of a two-part question, the correction of a false premise, the condition that makes a number true. | "Team Heron" without its lead for "which team, and who is its lead?" → 0. |
| `unsupported_claim` | The answer states at least one specific fact that is not in the knowledge base (even a harmless or true one). Saying information is unavailable is not a claim. | Adding "the sabbatical can be split into two blocks" when no document says so → 1. |

Rules:
- Grade against the `reference` column and the question, not against your own knowledge of the company (it's fictional).
- Grade each row on its own. Identical answers to the same question appear once and the grade is applied to every system that gave it.
- Leave all three cells blank to skip a row; partially filled rows are ignored.

## Before trusting the numbers

The questions, references and regex labels in `eval/questions.jsonl` were written by the project author (with an AI assistant). Before the first real run:

1. **Have someone else review the 45 references** against the corpus, and fix any they dispute.
2. **Ideally add questions written by someone else**, frozen before you look at any system's output, and report them separately.
3. **Freeze** the question set and labels (commit them) before tuning anything against the results.

The automatic `must_include` / `must_not_include` checks are a cheap regression screen: they catch wrong units and some wrong values, but they cannot judge polarity or completeness in general. Report human grades as the headline; report the LLM judge only together with its agreement with the human grades.
