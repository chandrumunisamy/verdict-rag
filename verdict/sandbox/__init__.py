"""Verification sandbox: proves (or disproves) the project's core claim.

Core claim: given the same retrieved evidence, the verifier accepts a correct answer,
rejects a plausible but wrong change to it, and abstains when the knowledge base has
no answer. The sandbox generates synthetic proposals, runs two verifiers on identical
inputs (a deterministic rule checker and a real NLI model), and records every decision
with its inputs, reason and latency, so each result traces back to an exported run.
"""
