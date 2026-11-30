Browser run `997600cd9301` vs Python run `f6f0e8237241` (seed 0, every proposal once).

- Model: browser `Xenova/nli-deberta-v3-xsmall@2a4f614 q8 (ONNX Runtime Web, in your browser)`; Python `Xenova/nli-deberta-v3-xsmall@2a4f614 q8`
- Same proposals: True; same evidence: True
- Decisions that agree: rules 141/141, model 137/141, both 139/141
- Same best-matching sentence for the model: 130/141
- Largest probability difference where both picked the same best sentence: 0.30764
- Disagreement: q22 P1 "In INC-2041 the motor_events table lost its TTL setting.": browser best sentence (E1): entailment (entail 0.50, contra 0.47, neutral 0.02); python best sentence (E1): contradiction (entail 0.47, contra 0.50, neutral 0.03)
- Disagreement: q27 P1 "Cartographer, the service that pushed the bad zone map, is owned by Team Kestrel.": browser best sentence (E1): neutral (entail 0.45, contra 0.10, neutral 0.46); python best sentence (E1): entailment (entail 0.52, contra 0.09, neutral 0.39)
- Disagreement: q29 P1 "Business class may be booked only for flights longer than 8 hours.": browser best sentence (E1): entailment (entail 0.55, contra 0.22, neutral 0.23); python best sentence (E4): contradiction (entail 0.31, contra 0.54, neutral 0.15)
- Disagreement: q32 P2 "The Mk4 runs for 12 hours at its rated payload.": browser best sentence (E2): neutral (entail 0.49, contra 0.01, neutral 0.50); python best sentence (E2): entailment (entail 0.66, contra 0.00, neutral 0.34)
- Repeat in a second browser (`5c4b05b73b24`, HeadlessChrome/158.0.0.0 Safari/537.36): 423/423 decisions identical, largest probability difference 0.0

Diagnosis (integration first, `deploy/parity_diagnosis.py`): token ids are identical for 96/96 checked
pairs, so both runtimes get the same inputs. The 8-bit arithmetic differs between ONNX Runtime Web and
native ONNX Runtime, and this model quantizes activations per batch (in Python, one pair scored alone vs
in its batch moves a probability by up to 0.50). Against the fp32 model, the browser drifts 0.017 on
average (max 0.19) and Python 0.019 (max 0.47): neither is closer. So the public demo's benchmark is
measured in a browser (`sandbox_benchmark_browser.md`), not borrowed from Python.
