"""Model prices and the cost of one turn's token usage."""
from datetime import UTC, datetime, timedelta

from .warn import warn_once

COLD_GAP = timedelta(minutes=5)
PREMIUM_PREFIXES = ("claude-opus-", "claude-fable-")


def _gemini_prices(input_price, output_price, read_price):
    """Written tokens bill at the input price passed in."""
    return {
        "input": input_price, "output": output_price, "read": read_price, "write_5m": input_price, "write_1h": input_price
    }


def _gemini_4_prices(input_price, output_price, read_price):
    """From 2027-01-12 cacheable input is written by default at 1.25x input. Antigravity
    records no writes, so all input bills at that rate, which is an upper bound."""
    return dict(
        _gemini_prices(input_price, output_price, read_price),
        later=dict(_gemini_prices(1.25 * input_price, output_price, read_price), since=datetime(2027, 1, 12, tzinfo=UTC)),
    )


# USD per million tokens, per exact model id, from
# platform.claude.com/docs/en/about-claude/pricing and, for Gemini,
# aistudio.google.com/docs/pricing and /docs/caching (confirmed 2026-12-23).
# `long_prompt` replaces the prices of a request whose prompt is over `over` tokens.
# `later` replaces the prices of a request made at or after `since`.
PRICES = {
    "claude-fable-5": {"input": 10.00, "output": 50.00, "read": 1.00, "write_5m": 12.50, "write_1h": 20.00},
    "claude-fable-5-1": {"input": 10.00, "output": 50.00, "read": 0.25, "write_5m": 12.50, "write_1h": 20.00},
    "claude-fable-5-2": {"input": 8.00, "output": 40.00, "read": 0.20, "write_5m": 10.00, "write_1h": 16.00},
    "claude-sonnet-4-6": {"input": 3.00, "output": 15.00, "read": 0.30, "write_5m": 3.75, "write_1h": 6.00},
    "claude-opus-4-6": {"input": 5.00, "output": 25.00, "read": 0.50, "write_5m": 6.25, "write_1h": 10.00},
    "claude-sonnet-5": {"input": 2.00, "output": 10.00, "read": 0.20, "write_5m": 2.50, "write_1h": 4.00},
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "read": 0.10, "write_5m": 2.50, "write_1h": 4.00},
    "claude-opus-5": {"input": 5.00, "output": 25.00, "read": 0.50, "write_5m": 6.25, "write_1h": 10.00},
    "claude-opus-5-5": {"input": 4.00, "output": 20.00, "read": 0.20, "write_5m": 5.00, "write_1h": 8.00},
    "claude-sonnet-5-6": {"input": 2.00, "output": 10.00, "read": 0.10, "write_5m": 2.50, "write_1h": 4.00},
    "claude-opus-5-6": {"input": 4.00, "output": 20.00, "read": 0.20, "write_5m": 5.00, "write_1h": 8.00},
    "claude-haiku-4-5-20251001": {"input": 1.00, "output": 5.00, "read": 0.10, "write_5m": 1.25, "write_1h": 2.00},
    "claude-haiku-5-5": {
        "input": 0.10,
        "output": 0.50,
        "read": 0.01,
        "write_5m": 0.125,
        "write_1h": 0.20,
        "long_prompt": {"over": 100_000, "input": 0.50, "output": 2.50, "read": 0.05, "write_5m": 0.625, "write_1h": 1.00},
    },
    "gemini-4-carbon": _gemini_4_prices(4.00, 20.00, 0.20),
    "gemini-4-neon": _gemini_4_prices(3.00, 15.00, 0.15),
    "gemini-4-hydrogen": _gemini_4_prices(1.50, 7.50, 0.075),
    "gemini-3.8-flash": dict(
        _gemini_prices(0.75, 3.75, 0.075),
        later=dict(_gemini_prices(1.50, 7.50, 0.15), since=datetime(2027, 1, 1, tzinfo=UTC)),
    ),
}

def total_input_tokens(usage):
    return (
        usage["input_tokens"]
        + usage["cache_read_input_tokens"]
        + usage["ephemeral_5m_input_tokens"]
        + usage["ephemeral_1h_input_tokens"]
    )


def is_cold(usage):
    """A turn is cold when it reads under half of its total input tokens from cache."""
    total = total_input_tokens(usage)
    return total > 0 and usage["cache_read_input_tokens"] < total / 2


def is_premium(model):
    return model.startswith(PREMIUM_PREFIXES)


def short_model_name(model):
    """Drop the 'claude-' prefix and any trailing snapshot date, for table width."""
    name = model.removeprefix("claude-")
    prefix, sep, suffix = name.rpartition("-")
    return prefix if sep and suffix.isdigit() and len(suffix) == 8 else name


def _request_prices(model, usage, when):
    """The prices one request bills at, or None if model isn't priced."""
    prices = PRICES.get(model)
    if prices is None:
        return None
    later = prices.get("later")
    if later and when is not None and when >= later["since"]:
        return later
    long_prompt = prices.get("long_prompt")
    if long_prompt and total_input_tokens(usage) > long_prompt["over"]:
        return long_prompt
    return prices


def _price_breakdown(model, usage, when):
    """Return (read_cost, write_cost, input_cost, output_cost) in USD, or None if unpriced."""
    if model == "<synthetic>":
        return None
    prices = _request_prices(model, usage, when)
    if prices is None:
        warn_once(f"no pricing for model {model!r}; its cost is omitted")
        return None
    return (
        usage["cache_read_input_tokens"] * prices["read"] / 1_000_000,
        (
            usage["ephemeral_5m_input_tokens"] * prices["write_5m"]
            + usage["ephemeral_1h_input_tokens"] * prices["write_1h"]
        )
        / 1_000_000,
        usage["input_tokens"] * prices["input"] / 1_000_000,
        usage["output_tokens"] * prices["output"] / 1_000_000,
    )


def turn_cost(model, usage, when=None):
    """USD cost of one turn's usage at time `when`, or None if model isn't priced."""
    parts = cost_parts({"model": model, "usage": usage, "time": when}, None)
    return None if parts is None else sum(parts.values())


def new_cost_parts():
    return {"re-reads": 0.0, "growth": 0.0, "cold idle": 0.0, "cold bust": 0.0, "output": 0.0}


def cost_parts(turn, gap):
    """Partition one turn's usd into re-reads, growth, cold idle, cold bust, output.

    The parts sum to the turn's cost; None if its model isn't priced. Warm turns carry
    their write+input cost as growth; cold turns carry it as cold idle (gap over
    five minutes) or cold bust (gap five minutes or under, including no prior
    turn).
    """
    parts = new_cost_parts()
    usage = turn["usage"]
    breakdown = _price_breakdown(turn["model"], usage, turn.get("time"))
    if breakdown is None:
        return None
    read_cost, write_cost, input_cost, output_cost = breakdown
    parts["re-reads"] = read_cost
    parts["output"] = output_cost
    if is_cold(usage):
        if gap is not None and gap > COLD_GAP:
            parts["cold idle"] = write_cost + input_cost
        else:
            parts["cold bust"] = write_cost + input_cost
    else:
        parts["growth"] = write_cost + input_cost
    return parts
