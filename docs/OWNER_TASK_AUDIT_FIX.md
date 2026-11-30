# Owner task: close the hole in the number audit

**Who:** you, by hand, without an AI writing the fix. The external review (GPT Astra 6.2) recommended this specifically: tracing and repairing this bug yourself is the strongest thing you can say about this project in an interview. Everything else from that review was handled separately; this one was deliberately left untouched.

**Time:** 4–7 hours, including tests.

## The bug in one sentence

The audit checks that a number *appears somewhere in the evidence*, but not that the evidence *says that number about that thing*, and part of the "evidence" it checks against was written by the model.

## Failure 1: a fabricated number authenticates itself

1. The 2025 travel policy says the ordinary hotel cap is **$240** (`data/corpus/handbook/travel-policy-2025.md`, Hotels section).
2. Suppose the drafter claims "The hotel cap is $999 per night", and the verifier (an LLM) rules it `supported` and returns a quote copied from the source, but with **$240 changed to $999**.
3. `quote_support()` in `verdict/grounding.py` accepts quotes of 4+ words if at least 60% of their word trigrams appear in the source. Changing one number leaves most trigrams intact (the review counted 14 of 17), so the quote passes.
4. `_check_numbers()` in `verdict/trial.py` builds its evidence list starting with `r.quote`, the verifier's own text. So "999" is "found in the evidence" because the model wrote it there.

Result: a wrong number passes both safeguards.

## Failure 2: the right number about the wrong thing

The 2025 policy says domestic per diem is **$90** and international is **$120**, in the same passage. A claim "The domestic per diem is $120" passes the number audit if the verifier approves it, because 120 appears in the cited passage. The audit never checks what the number is attached to.

## What "fixed" means (acceptance criteria)

1. **Model-written text is never evidence.** Numbers in a claim are checked against source text only. The verifier's quote may *point to* a span, but the span you verify against must be read from the source document.
2. **A quote must resolve to an actual source span.** If the verifier's quote can't be matched to a real span, the claim isn't supported. A near-match whose numbers differ from the source span must fail.
3. **A number must belong to what the claim says it describes.** "Domestic … $120" must fail when the source pairs $120 with "international". You choose the approach: for example, require the number and the claim's qualifier (domestic / international, hotel cap / per diem) to occur in the same verified source sentence, or extract (subject, value, unit) triples and compare them.
4. **Units must match.** "90 hours" must fail against "90 minutes".
5. **Arithmetic keeps working, honestly.** "32 days off (22 + 10)" should still pass as *partially supported (computed)*, but only if both operands come from verified source spans.
6. **No new false rejections.** Correct claims, including paraphrased ones ("ninety dollars a day" for "$90 per day"), must still pass.

## How to approach it

1. **Write the failing tests first**, in `tests/test_trial.py` or a new test file, using `ScriptedLLM` and `FakeIndex` like the existing tests:
   - the $999 hotel-cap quote (expect: claim rejected);
   - "domestic per diem is $120" (expect: rejected);
   - "a full charge takes 90 hours" against a source that says 90 minutes (expect: rejected);
   - a correct claim with a slightly re-punctuated quote (expect: still supported);
   - the 22 + 10 = 32 computed claim (expect: partially supported).
   Run them and watch them fail for the right reason.
2. Read `quote_support()` and `_check_numbers()` / `explain_number()` until you can explain each line.
3. Fix it, keeping the judge deterministic (plain code, no LLM).
4. Run `python -m pytest` (everything must pass) and `ruff check verdict tests`.
5. Write down the before/after for each regression case. That is your interview story.

## How to talk about it afterwards

"An external review found that my number audit could be fooled: the verifier's own quote counted as evidence, and a number was accepted if it appeared anywhere in the passage, regardless of what it described. I reproduced both failures as tests, then changed the audit so that [your approach]. Here are the false acceptances and false rejections before and after."
