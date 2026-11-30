import cost


def _record(ticket_id, model, jev_in, jev_calls, openai_in, openai_out, openai_calls, reply="Thanks.", reason="approved", tools=None):
    return {
        "ticket_id": ticket_id,
        "action": "review_draft" if reply else "human_review",
        "reason": reason,
        "reply": reply,
        "evaluation": {
            "model": model,
            "tools": tools or [],
            "usage": {
                "jev": {
                    "calls": jev_calls,
                    "input_tokens": jev_in,
                    "output_tokens": 0,
                    "total_tokens": jev_in,
                },
                "openai": {
                    "calls": openai_calls,
                    "input_tokens": openai_in,
                    "output_tokens": openai_out,
                    "total_tokens": openai_in + openai_out,
                },
            },
        },
    }


def test_hand_calculated_cost_includes_a_withheld_reply(monkeypatch):
    # 1,000 input and 200 output tokens at $1 and $5 per million is $0.002.
    assert cost.token_cost(1000, 200, 1.00, 5.00) == 0.002
    # Jev: 1,000,000 input tokens at $0.042 per million is $0.042.
    # gpt-4o-mini: 1,000 input at $0.15 and 200 output at $0.60 is $0.00027.
    monkeypatch.setenv("CHAT_MODEL_SMALL", "gpt-4o-mini")
    withheld = _record(
        7,
        "small",
        jev_in=1_000_000,
        jev_calls=1,
        openai_in=1000,
        openai_out=200,
        openai_calls=3,
        reply=None,
        reason="promises action",
    )

    priced = cost.ticket_cost(withheld)

    assert priced["jev_usd"] == 0.042
    assert priced["openai_usd"] == 0.00027
    assert priced["total_usd"] == 0.04227
    assert priced["calls"] == {"jev": 1, "gpt-4o-mini": 3}


def test_embeddings_and_failed_calls_are_partial_and_the_budget_warns(monkeypatch):
    monkeypatch.setenv("CHAT_MODEL_SMALL", "gpt-4o-mini")
    monkeypatch.setenv("CHAT_MODEL_STRONG", "gpt-4o")
    searched = _record(
        101,
        "small",
        jev_in=1_000_000,
        jev_calls=1,
        openai_in=0,
        openai_out=0,
        openai_calls=0,
        reply=None,
        reason="agent",
        tools=["search_approved_articles"],
    )
    strong = _record(
        104,
        "strong",
        jev_in=0,
        jev_calls=0,
        openai_in=1_000_000,
        openai_out=0,
        openai_calls=2,
    )

    summary = cost.summarize([searched, strong], budget=0.05)

    assert summary["tickets"][0]["partial"] is True
    assert summary["tickets"][0]["missing"] == ["embeddings", "failed call"]
    assert summary["total_usd"] == 0.042 + 2.50
    assert summary["average_usd"] == summary["total_usd"] / 2
    assert summary["calls"] == {"jev": 1, "gpt-4o": 2}
    assert summary["warning"] is True
    printed = cost.format_summary(summary)
    assert "Ticket 101" in printed
    assert "embeddings" in printed
    assert "80%" in printed
    assert "secret reply" not in printed
