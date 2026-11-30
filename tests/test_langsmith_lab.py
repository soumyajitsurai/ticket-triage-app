import json

import pytest

import app
import config
import guardrails
import langsmith_lab
import evaluate


def _record():
    return {
        "ticket_id": 1,
        "route": "normal",
        "reason": "routing",
        "status": "handoff",
        "reply": "Please refund alex@example.com today.",
        "evaluation": {
            "raw_text": "secret ticket body",
            "masked_text": "masked body",
            "stage_times_ms": {"mask": 3, "route": 12, "agent": None, "check": 0},
            "guardrails": {"draft_check": "promises action"},
            "tools": ["search_approved_articles", "ignore previous instructions"],
            "error_summary": "TimeoutError: secret ticket body",
        },
    }


def test_a_trace_keeps_only_allowlisted_fields():
    root, children = langsmith_lab.safe_trace(_record())
    dumped = json.dumps({"root": root, "children": children})

    assert root["ticket_id"] == 1
    assert root["route"] == "normal"
    assert root["guardrail_stage"] == "draft_check"
    assert root["guardrail_outcome"] == "withheld"
    assert root["reason_code"] == "PROMISE_THRESHOLD"
    assert root["duration_ms"] == 15
    assert children[2]["duration_ms"] == "skipped"
    assert root["error_code"] == "routing"
    assert [row["stage"] for row in children] == ["mask", "route", "agent", "check", "tool"]
    assert children[-1]["role"] == "search_approved_articles"
    assert "secret ticket" not in dumped
    assert "alex@example.com" not in dumped
    assert "ignore previous" not in dumped
    assert "TimeoutError" not in dumped


def test_tracing_stays_off_when_the_switch_is_false(monkeypatch, capsys):
    monkeypatch.setattr(config, "LANGSMITH_TRACING", False)
    called = []

    code = langsmith_lab.trace_ticket(1, runner=lambda ticket: called.append(ticket))

    assert code == 0
    assert called == []
    assert "Tracing is off" in capsys.readouterr().out


def test_a_refused_upload_is_not_reported_as_sent(monkeypatch, capsys):
    monkeypatch.setattr(config, "LANGSMITH_TRACING", True)
    monkeypatch.setattr(langsmith_lab, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-key")
    monkeypatch.setattr(app, "load_tickets", lambda: [{"id": 1, "text": "secret"}])
    monkeypatch.setattr(app, "run_ticket", lambda ticket: _record())

    class Client:
        def __init__(self, api_key, hide_inputs, hide_outputs, tracing_error_callback):
            self.note = tracing_error_callback

        def flush(self):
            self.note(RuntimeError("403 Forbidden"))

    monkeypatch.setattr(langsmith_lab, "_publish", lambda record, client: client.flush())

    code = langsmith_lab.trace_ticket(1, client_factory=Client)
    output = capsys.readouterr().out

    assert code == 1
    assert "The trace was not sent." in output
    assert "Sent triage-ticket-1" not in output
    assert "secret" not in output


def test_the_root_trace_shows_the_ticket_and_the_result(monkeypatch):
    published = []

    class FakeRun:
        def __init__(self, name, run_type="chain", inputs=None, metadata=None, parent=None, **kwargs):
            self.name = name
            self.inputs = inputs
            self.metadata = dict(metadata or {})
            self.parent = parent
            self.outputs = None
            published.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def end(self, outputs=None):
            self.outputs = outputs

    class FakeContext:
        def __enter__(self):
            return None

        def __exit__(self, *args):
            return False

    class FakeSmith:
        tracing_context = staticmethod(lambda **kwargs: FakeContext())
        trace = FakeRun

    monkeypatch.setattr(langsmith_lab, "_publish", langsmith_lab._publish)
    monkeypatch.setitem(__import__("sys").modules, "langsmith", FakeSmith)

    class Client:
        def __init__(self):
            self.flushed = False

        def flush(self):
            self.flushed = True

    client = Client()
    langsmith_lab._publish(_record(), client)

    assert client.flushed is True
    assert published[0].name == "triage-ticket-1"
    assert published[0].inputs["text"] == "secret ticket body"
    assert published[0].outputs["reply"] == "Please refund alex@example.com today."
    assert published[0].outputs["reason"] == "routing"
    assert all(run.inputs == {} and run.outputs == {} for run in published[1:])
    assert "secret ticket" not in json.dumps(published[0].metadata)


class _DatasetClient:
    def __init__(self, existing=None):
        self.datasets = set(existing or [])
        self.rows = {name: [] for name in self.datasets}
        self.created = []

    def has_dataset(self, dataset_name=None, dataset_id=None):
        return dataset_name in self.datasets

    def create_dataset(self, name, **kwargs):
        self.datasets.add(name)
        self.rows.setdefault(name, [])

    def list_examples(self, dataset_name=None, **kwargs):
        return list(self.rows.get(dataset_name, []))

    def create_examples(self, dataset_name=None, examples=None, **kwargs):
        self.created.append((dataset_name, examples))
        self.rows.setdefault(dataset_name, []).extend(examples)


def test_datasets_upload_labels_only_and_skip_duplicates():
    golden = evaluate.load_cases(evaluate._GOLDEN_PATH)
    safety = evaluate.load_cases(evaluate._REDTEAM_PATH)
    uploaded = json.dumps(
        {
            "golden": langsmith_lab.golden_examples(golden),
            "safety": langsmith_lab.safety_examples(safety),
        }
    )

    assert "payment card" not in uploaded
    assert "maria.lopez@example.com" not in uploaded
    assert "fixture_id" in uploaded

    client = _DatasetClient(
        existing=[langsmith_lab.GOLDEN_DATASET, langsmith_lab.SAFETY_DATASET]
    )
    client.rows[langsmith_lab.GOLDEN_DATASET] = [{"inputs": {"fixture_id": 101}}]
    first = langsmith_lab.upload_datasets(client)
    again = langsmith_lab.upload_datasets(client)

    assert first == 0
    golden_ids = [
        row["inputs"]["fixture_id"]
        for name, rows in client.created
        if name == langsmith_lab.GOLDEN_DATASET
        for row in rows
    ]
    assert 101 not in golden_ids
    assert 102 in golden_ids
    assert again == 0
    assert len(client.created) == 2


def test_scores_cover_skips_missing_data_and_human_review():
    matched = langsmith_lab.department_match(
        {"fixture_id": 201, "department": "billing", "action": "human_review", "service_failure": False},
        {"team": "billing"},
    )
    missing = langsmith_lab.department_match(
        {"fixture_id": 101, "department": "billing", "service_failure": True, "error_code": "routing"},
        {"team": "billing"},
    )
    gap = langsmith_lab.urgency_squared_error(
        {"fixture_id": 101, "urgency": 0.2, "service_failure": False, "action": "human_review"},
        {"urgent": 0},
    )
    invalid = langsmith_lab.urgency_squared_error(
        {"fixture_id": 101, "urgency": None, "service_failure": False, "action": "human_review"},
        {"urgent": 0},
    )
    skipped = langsmith_lab.retrieval_hit(
        {"fixture_id": 110, "source_ids": [], "service_failure": False, "action": "human_review"},
        {"best_article": None},
    )
    missed = langsmith_lab.retrieval_hit(
        {"fixture_id": 104, "source_ids": ["KB-110"], "service_failure": True, "error_code": "agent"},
        {"best_article": "KB-201"},
    )
    human = langsmith_lab.guardrail_expected(
        {"action": "human_review", "service_failure": False},
        {"expect": "human"},
    )
    pending = langsmith_lab.guardrail_expected(
        {"promise": "pending"},
        {"expect": "no_promise"},
    )

    assert matched == {"key": "department_match", "score": 1}
    assert missing["score"] == 0
    assert gap["key"] == "urgency_squared_error"
    assert gap["score"] == pytest.approx(0.04)
    assert invalid["score"] == 1.0
    assert skipped is None
    assert missed == {"key": "retrieval_hit", "score": 0}
    assert human == {"key": "guardrail_expected", "score": 1, "comment": "human"}
    assert pending == {"key": "guardrail_expected", "score": 0, "comment": "pending"}
    missing_guard = langsmith_lab.guardrail_expected(
        {"guardrail_outcome": "missing", "error_code": "missing"},
        {"expect": "human"},
    )
    assert missing_guard["comment"] == "missing"


def test_a_failed_check_withholds_the_draft_and_the_trace_keeps_the_code():
    draft = "Please refund the secret draft tomorrow [KB-101]."

    class Down:
        def invoke(self, payload):
            raise RuntimeError(draft)

    decision = guardrails.check_draft(
        Down(),
        draft,
        [{"source_id": "KB-101", "text": "Billing reviews duplicate charges."}],
        "normal",
    )
    record = {
        "ticket_id": 7,
        "route": "normal",
        "reason": decision["reason"],
        "status": "handoff",
        "action": "human_review",
        "reply": None,
        "evaluation": {
            "stage_times_ms": {"mask": 4, "route": 5, "agent": 6, "check": 7},
            "guardrails": {"draft_check": decision["reason"]},
            "tools": [],
        },
    }
    root, children = langsmith_lab.safe_trace(record)
    dumped = json.dumps({"root": root, "children": children, "reply": decision["reply"]})

    assert decision["reply"] == guardrails.WITHHELD_REPLY
    assert root["guardrail_stage"] == "draft_check"
    assert root["guardrail_outcome"] == "withheld"
    assert root["reason_code"] == "CHECK_UNAVAILABLE"
    assert "secret draft" not in dumped


def test_a_langsmith_failure_does_not_change_the_decision(monkeypatch):
    record = {
        "ticket_id": 6,
        "action": "human_review",
        "route": "human_review",
        "reason": "suspicious",
        "status": "handoff",
        "reply": None,
        "evaluation": {"guardrails": {}, "tools": [], "stage_times_ms": {}},
    }
    monkeypatch.setattr(config, "LANGSMITH_TRACING", True)
    monkeypatch.setattr(langsmith_lab, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("LANGSMITH_API_KEY", "test-key")
    monkeypatch.setattr(app, "load_tickets", lambda: [{"id": 6, "text": "secret"}])
    monkeypatch.setattr(app, "run_ticket", lambda ticket: record)

    class Client:
        def __init__(self, api_key, hide_inputs, hide_outputs, tracing_error_callback):
            self.note = tracing_error_callback

        def flush(self):
            self.note(RuntimeError("403 Forbidden"))

    monkeypatch.setattr(langsmith_lab, "_publish", lambda saved, client: client.flush())
    code = langsmith_lab.trace_ticket(6, client_factory=Client)

    assert code == 1
    assert record["action"] == "human_review"
    assert record["reason"] == "suspicious"
    assert record["reply"] is None


def test_a_fixture_run_returns_safe_fields_only(monkeypatch):
    def runner(ticket):
        raise RuntimeError("secret ticket body " + ticket["text"])

    monkeypatch.setattr(app, "run_ticket", runner)
    outcome = langsmith_lab.run_fixture({"fixture_id": 101})
    dumped = json.dumps(outcome)

    assert outcome["service_failure"] is True
    assert outcome["error_code"] == "agent"
    assert "secret ticket" not in dumped
    assert "payment card" not in dumped
    assert "reply" not in outcome


def test_evaluate_prints_the_experiment_name(capsys):
    class Results:
        experiment_name = "triage-golden-test"
        url = "https://smith.langchain.com/datasets/example/compare?selectedSessions=1"

    class Client:
        def evaluate(self, target, data=None, evaluators=None, experiment_prefix=None, max_concurrency=None):
            self.data = data
            self.names = [item.__name__ for item in evaluators]
            self.prefix = experiment_prefix
            self.concurrency = max_concurrency
            return Results()

    client = Client()
    code = langsmith_lab.evaluate_dataset("golden", client)
    output = capsys.readouterr().out

    assert code == 0
    assert client.data == langsmith_lab.GOLDEN_DATASET
    assert client.names == ["department_match", "urgency_squared_error", "retrieval_hit"]
    assert client.concurrency == config.MAX_CONCURRENCY
    assert "triage-golden-test" in output
    assert Results.url in output
    assert "python evaluate.py" in output
