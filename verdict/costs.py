"""Dollar cost of LLM usage, from per-model token counts.

Prices are USD per million tokens (input, output), first-party Claude API list prices.
Update them if they change; a model missing from the table makes the cost unknown
rather than silently zero.
"""

from __future__ import annotations

PRICES_PER_MTOK: dict[str, tuple[float, float]] = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),  # prompts up to 100K tokens
}


def cost_usd(by_model: dict[str, list[int]]) -> float | None:
    """Total cost for ``{model: [input_tokens, output_tokens]}``; None if any model is unpriced."""
    total = 0.0
    for model, (inp, out) in by_model.items():
        if model not in PRICES_PER_MTOK:
            return None
        price_in, price_out = PRICES_PER_MTOK[model]
        total += inp / 1e6 * price_in + out / 1e6 * price_out
    return round(total, 5)
