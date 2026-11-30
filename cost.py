"""Estimate ticket cost from reported token usage.

Importing this file does not call a model. Embedding requests and failed calls
that did not return usage are named, and the total is marked partial.
"""

import os

import config


_MILLION = 1_000_000
_SERVICE_FAILURES = {"masking", "routing", "agent"}


def token_cost(input_tokens, output_tokens, rate_in, rate_out):
    """USD for one model's reported tokens. Rates are USD per million tokens."""
    incoming = 0 if input_tokens is None else input_tokens
    outgoing = 0 if output_tokens is None else output_tokens
    return (incoming * rate_in + outgoing * rate_out) / _MILLION


def _usage(record, name):
    evaluation = record.get("evaluation") if isinstance(record, dict) else None
    usage = evaluation.get("usage") if isinstance(evaluation, dict) else None
    bucket = usage.get(name) if isinstance(usage, dict) else None
    if not isinstance(bucket, dict):
        return {"calls": 0, "input_tokens": 0, "output_tokens": 0}
    return bucket


def _model_name(tier):
    if tier == "strong":
        name = os.getenv("CHAT_MODEL_STRONG") or config.CHAT_MODEL_STRONG
        return name if isinstance(name, str) and name.strip() else "strong"
    if tier == "small":
        name = os.getenv("CHAT_MODEL_SMALL") or config.CHAT_MODEL_SMALL
        return name if isinstance(name, str) and name.strip() else "small"
    return None


def _rates_for(tier):
    if tier in config.PRICES:
        return config.PRICES[tier]
    name = _model_name(tier)
    if name in config.PRICES:
        return config.PRICES[name]
    return None


def _unmetered(bucket):
    calls = bucket.get("calls") or 0
    incoming = bucket.get("input_tokens") or 0
    outgoing = bucket.get("output_tokens") or 0
    return calls > 0 and incoming == 0 and outgoing == 0


def ticket_cost(record):
    """Price one ticket, including a withheld reply when its usage was reported."""
    evaluation = record.get("evaluation") if isinstance(record, dict) else {}
    if not isinstance(evaluation, dict):
        evaluation = {}
    jev = _usage(record, "jev")
    openai = _usage(record, "openai")
    tier = evaluation.get("model")
    jev_rates = config.PRICES["jev"]
    openai_rates = _rates_for(tier)
    jev_usd = token_cost(
        jev.get("input_tokens"),
        jev.get("output_tokens"),
        jev_rates["in"],
        jev_rates["out"],
    )
    if openai_rates is None:
        openai_usd = 0.0
    else:
        openai_usd = token_cost(
            openai.get("input_tokens"),
            openai.get("output_tokens"),
            openai_rates["in"],
            openai_rates["out"],
        )
    missing = []
    tools = evaluation.get("tools") or []
    if "search_approved_articles" in tools:
        missing.append("embeddings")
    if record.get("reason") in _SERVICE_FAILURES:
        missing.append("failed call")
    if _unmetered(jev):
        missing.append("jev")
    if _unmetered(openai):
        missing.append("openai")
    calls = {}
    jev_calls = jev.get("calls") or 0
    if jev_calls:
        calls["jev"] = jev_calls
    openai_calls = openai.get("calls") or 0
    model_name = _model_name(tier)
    if openai_calls and model_name:
        calls[model_name] = openai_calls
    return {
        "ticket_id": record.get("ticket_id"),
        "jev_usd": jev_usd,
        "openai_usd": openai_usd,
        "total_usd": jev_usd + openai_usd,
        "partial": bool(missing),
        "missing": missing,
        "calls": calls,
    }


def summarize(records, budget=None):
    """Total and average cost for one run, plus calls per model."""
    priced = [ticket_cost(record) for record in records]
    total = sum(item["total_usd"] for item in priced)
    count = len(priced)
    calls = {}
    missing = []
    for item in priced:
        for name, number in item["calls"].items():
            calls[name] = calls.get(name, 0) + number
        for gap in item["missing"]:
            if gap not in missing:
                missing.append(gap)
    reference = config.DAILY_BUDGET_USD if budget is None else budget
    return {
        "tickets": priced,
        "count": count,
        "total_usd": total,
        "average_usd": total / count if count else 0.0,
        "calls": calls,
        "missing": missing,
        "partial": any(item["partial"] for item in priced),
        "budget_usd": reference,
        "warning": total > reference * 0.80,
    }


def format_summary(summary):
    """Text for the command line. It has costs and model names, not ticket text."""
    lines = []
    for item in summary["tickets"]:
        label = "partial" if item["partial"] else "metered"
        gaps = ""
        if item["missing"]:
            gaps = " (" + ", ".join(item["missing"]) + " not metered)"
        lines.append(
            f"Ticket {item['ticket_id']}: ${item['total_usd']:.6f} {label}{gaps}"
        )
    call_parts = [f"{name} {number}" for name, number in summary["calls"].items()]
    calls = ", ".join(call_parts) if call_parts else "none"
    lines.append(f"Total: ${summary['total_usd']:.6f}")
    lines.append(f"Average: ${summary['average_usd']:.6f}")
    lines.append(f"Calls: {calls}")
    if summary["warning"]:
        lines.append(
            f"Warning: measured cost ${summary['total_usd']:.6f} exceeds 80% of "
            f"the ${summary['budget_usd']:.2f} reference budget."
        )
    return "\n".join(lines)
