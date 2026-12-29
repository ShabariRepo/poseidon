"""Prices per model version, and request quirks of the default models."""
import pytest

from poseidon.config import PRESETS
from poseidon.costs import compute_cost, price_for
from poseidon.orchestrator import _chat_body, _turn_cost


@pytest.mark.parametrize("model,price", [
    ("claude-opus-5-6", (4.0, 20.0)),
    ("claude-opus-5", (5.0, 25.0)),
    ("claude-opus-4-1-20250805", (15.0, 75.0)),
    ("claude-sonnet-4-6", (3.0, 15.0)),
    ("claude-sonnet-5-6", (2.0, 10.0)),
    ("claude-opus-9", None),
])
def test_claude_prices(model, price):
    assert price_for(model) == price


def test_hosted_defaults_are_priced():
    for name in ("openai", "groq", "bonito"):
        assert price_for(PRESETS[name]["model"]), name


def test_long_prompt_price():
    assert compute_cost("claude-haiku-5-5", {"prompt_tokens": 100_000}) == (pytest.approx(0.01), True)
    assert compute_cost("claude-haiku-5-5", {"prompt_tokens": 200_000}) == (pytest.approx(0.10), True)


def test_reasoning_off_only_where_openai_requires_it():
    def body(url, model, tools=("t",)):
        return _chat_body({"base_url": url, "model": model}, [], list(tools))
    openai = "https://api.openai.com/v1"
    assert body(openai, "gpt-6-luna")["reasoning_effort"] == "none"
    assert "reasoning_effort" not in body(openai, "gpt-6-luna", ())
    assert "reasoning_effort" not in body(openai, "gpt-4o-mini")
    assert "reasoning_effort" not in body(openai, "gpt-6.1-sol")
    assert "reasoning_effort" not in body("https://api.groq.com/openai/v1", "openai/gpt-oss-120b")


def test_chatgpt_subscription_is_never_billed():
    usage = {"prompt_tokens": 1_000_000}
    assert _turn_cost({"type": "codex", "model": "gpt-5.5"}, usage) == (0.0, False)
    assert _turn_cost({"base_url": "x", "model": "gpt-5.5"}, usage) == (5.0, True)
