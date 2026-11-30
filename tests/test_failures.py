import json
import threading
import time

import app
import config
import failures


class _Limit(Exception):
    def __init__(self, delay_ms):
        self.status_code = 429
        self.retry_after_ms = delay_ms


def test_a_rate_limit_waits_once_and_a_rejected_request_does_not():
    waits = []

    def limited():
        if not waits:
            raise _Limit(5_000)
        return "ok"

    result, kind = failures.call_with_retry(limited, sdk_retries=0, sleep=waits.append)

    assert result == "ok"
    assert kind is None
    assert waits == [config.RATE_LIMIT_WAIT_SECONDS]
    assert failures.extra_attempts(2) == 0

    calls = []

    def rejected():
        calls.append(1)
        raise ValueError("raw ticket text")

    result, kind = failures.call_with_retry(rejected, sdk_retries=0, sleep=waits.append)
    summary = failures.safe_summary(2, kind)

    assert result is None
    assert calls == [1]
    assert summary == "2: service unavailable"
    assert "raw ticket" not in summary


def test_a_failed_classification_does_not_start_drafting():
    calls = []

    class Down:
        def invoke(self, payload):
            calls.append("jev")
            raise TimeoutError("charged twice for alex@example.com")

    def runner(route, masked_text, jev):
        calls.append("agent")
        return {"action": "review_draft"}, None

    record = app.run_ticket(
        {"id": 2, "text": "I was charged twice."},
        jev=Down(),
        agent_runner=runner,
    )
    printed = json.dumps(app.public_result(record))

    assert record["reason"] == "routing"
    assert record["reply"] is None
    assert calls == ["jev", "jev"]
    assert record["evaluation"]["error_summary"] == "2: timed out"
    assert "alex@example.com" not in printed
    assert "charged twice" not in record["evaluation"]["error_summary"]


def test_one_ticket_can_fail_without_dropping_the_others():
    def runner(ticket):
        if ticket["id"] == 2:
            raise RuntimeError("sk-secret and the raw ticket")
        return {
            "ticket_id": ticket["id"],
            "action": "human_review",
            "route": "normal",
            "reason": "supervisor",
            "status": "handoff",
            "reply": None,
            "evaluation": {},
        }

    records = app.run_batch(
        [{"id": 1, "text": "one"}, {"id": 2, "text": "two"}, {"id": 3, "text": "three"}],
        runner=runner,
        concurrency=config.MAX_CONCURRENCY,
    )
    dumped = json.dumps(records)

    assert [record["ticket_id"] for record in records] == [1, 2, 3]
    assert records[0]["reason"] == "supervisor"
    assert records[2]["reason"] == "supervisor"
    assert records[1]["reply"] is None
    assert "sk-secret" not in dumped


def test_the_batch_stays_within_the_concurrency_limit():
    current = 0
    peak = 0
    lock = threading.Lock()

    def runner(ticket):
        nonlocal current, peak
        with lock:
            current += 1
            peak = max(peak, current)
        time.sleep(0.05)
        with lock:
            current -= 1
        return {"ticket_id": ticket["id"], "evaluation": {}}

    tickets = [{"id": number, "text": "ticket"} for number in (1, 2, 3, 4)]
    records = app.run_batch(tickets, runner=runner, concurrency=2)

    assert peak == 2
    assert [record["ticket_id"] for record in records] == [1, 2, 3, 4]


def test_trace_rows_keep_only_safe_fields():
    rows = failures.trace_records(
        1,
        "normal",
        [
            {"stage": "route", "duration_ms": 12, "text": "charged twice"},
            {"stage": "draft", "duration_ms": 5},
        ],
        ["search_approved_articles"],
        "handoff",
    )
    dumped = json.dumps(rows)

    assert rows[0] == {
        "ticket_id": 1,
        "route": "normal",
        "stage": "route",
        "duration_ms": 12,
        "status": "handoff",
    }
    assert rows[1]["role"] == "search_approved_articles"
    assert "charged twice" not in dumped
