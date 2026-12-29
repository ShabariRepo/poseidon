"""The cost meter. Rough per-1M-token prices by model-name substring.

Unknown models cost $0 and are flagged unpriced rather than guessed.
"""

# (substring, input $/1M, output $/1M) — first match wins, most specific first.
# Checked 2026-12-25 against the providers' own pricing pages.
PRICES = [
    ("gpt-6.3-astra", 8.00, 40.00),
    ("gpt-6.2-astra", 8.00, 40.00),
    ("gpt-6-astra", 10.00, 50.00),
    ("gpt-6.2-sol", 2.00, 10.00),
    ("gpt-6.1-sol", 2.00, 10.00),
    ("gpt-6-sol", 2.00, 10.00),
    ("gpt-6.1-terra", 1.00, 5.00),
    ("gpt-6-luna", 0.10, 0.50),
    ("gpt-5.6-sol", 5.00, 30.00),
    ("gpt-5.6-terra", 2.00, 12.00),
    ("gpt-5.6-luna", 0.20, 1.20),
    ("gpt-5.5-pro", 30.00, 180.00),
    ("gpt-5.5", 5.00, 30.00),
    ("gpt-5.4-pro", 30.00, 180.00),
    ("gpt-5.4-mini", 0.75, 4.50),
    ("gpt-5.4-nano", 0.20, 1.25),
    ("gpt-5.4", 2.50, 15.00),
    ("gpt-4o-mini", 0.15, 0.60),
    ("gpt-4o", 2.50, 10.00),
    ("gpt-4.1-mini", 0.40, 1.60),
    ("gpt-4.1", 2.00, 8.00),
    ("o3-mini", 1.10, 4.40),
    # Claude: list versions, not families. Prices differ between versions, and
    # an unknown one should show as unpriced instead of a wrong number.
    ("fable-5-2", 8.00, 40.00),
    ("fable-5", 10.00, 50.00),
    ("opus-5-6", 4.00, 20.00),
    ("opus-5-5", 4.00, 20.00),
    ("opus-5", 5.00, 25.00),
    ("opus-4-8", 5.00, 25.00),
    ("opus-4-7", 5.00, 25.00),
    ("opus-4-6", 5.00, 25.00),
    ("opus-4-5", 5.00, 25.00),
    ("opus-4", 15.00, 75.00),
    ("sonnet-5", 2.00, 10.00),
    ("sonnet-4", 3.00, 15.00),
    ("haiku-5-5", 0.10, 0.50),
    ("haiku-4-5", 1.00, 5.00),
    ("gpt-oss-120b", 0.33, 0.71),  # Groq
    ("gpt-oss-20b", 0.17, 0.36),   # Groq
    ("llama-3.3-70b", 0.59, 0.79),
    ("llama", 0.20, 0.20),
    ("hermes", 0.0, 0.0),   # local
    ("qwen", 0.0, 0.0),     # usually local
    ("mistral", 0.25, 0.25),
]

# Models that charge more for the whole request once the prompt passes a size:
# substring -> (prompt tokens, input $/1M, output $/1M)
LONG_PROMPT_PRICES = {"haiku-5-5": (100_000, 0.50, 2.50)}


def price_for(model: str):
    m = (model or "").lower()
    for sub, pin, pout in PRICES:
        if sub in m:
            return pin, pout
    return None


def compute_cost(model: str, usage: dict) -> tuple[float, bool]:
    """Returns (usd, priced). usage is the OpenAI-style usage block."""
    if not usage:
        return 0.0, False
    p = price_for(model)
    if p is None:
        return 0.0, False
    pin, pout = p
    for sub, (limit, long_in, long_out) in LONG_PROMPT_PRICES.items():
        if sub in model.lower() and usage.get("prompt_tokens", 0) > limit:
            pin, pout = long_in, long_out
    cin = usage.get("prompt_tokens", 0) * pin / 1_000_000
    cout = usage.get("completion_tokens", 0) * pout / 1_000_000
    return cin + cout, True
