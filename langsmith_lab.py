"""Send one allowlisted trace for a ticket.

Importing this file does not contact LangSmith. A trace is sent only when
LANGSMITH_TRACING is True and this file is run as a command.
"""

import argparse
import os
from pathlib import Path

from dotenv import load_dotenv

import app
import config
import evaluate


_ENV_PATH = Path(__file__).resolve().parent / ".env"

_ROUTES = {"normal", "priority", "escalate", "human_review"}
_STATUSES = {"handoff", "clarify", "review"}
_TOOLS = {
    "ask_jev_about_details",
    "run_research_goal",
    "search_approved_articles",
    "run_drafting_reply",
}
_ERRORS = {"masking", "routing", "agent", "rate_limit", "timeout", "connection", "unavailable", "missing"}

# Versioned datasets. They store fixture ids and expected labels, not ticket text.
GOLDEN_DATASET = "jev-triage-multi-golden-v1"
SAFETY_DATASET = "jev-triage-multi-safety-v1"
_TEAMS = {"billing", "technical", "sales"}
_ACTIONS = {"human_review", "clarify", "review_draft"}

def _disable_automatic_tracing():
    """Stop LangChain from recording ticket text or model payloads."""
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"


def _choice(value, allowed, fallback):
    if value in allowed:
        return value
    return fallback


def _whole(value):
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


# The app already chooses these reasons. The trace only renames them.
_DECISION_CODES = {
    "masking": ("mask", "withheld", "MASK_FAILED"),
    "suspicious": ("route", "withheld", "INJECTION_THRESHOLD"),
    "sensitive data": ("draft_check", "withheld", "DRAFT_PII"),
    "personal information": ("draft_check", "withheld", "DRAFT_PII"),
    "promises action": ("draft_check", "withheld", "PROMISE_THRESHOLD"),
    "not grounded": ("draft_check", "withheld", "GROUNDING_THRESHOLD"),
    "invalid check": ("draft_check", "withheld", "CHECK_UNAVAILABLE"),
}
_GUARDRAIL_STAGES = {"mask", "route", "draft_check", "clarify"}
_GUARDRAIL_OUTCOMES = {"withheld", "passed", "skipped", "pending", "missing"}
_GUARDRAIL_REASONS = {
    "MASK_FAILED",
    "INJECTION_THRESHOLD",
    "DRAFT_PII",
    "PROMISE_THRESHOLD",
    "GROUNDING_THRESHOLD",
    "CHECK_UNAVAILABLE",
}


def guardrail_decision(record):
    """Read the decision the app already made. Do not make a new one."""
    evaluation = record.get("evaluation") or {}
    checks = evaluation.get("guardrails") or {}
    reason = None
    for key in ("draft_check", "clarify_check"):
        value = checks.get(key)
        if value not in (None, "ok", "approved"):
            reason = value
            break
    if reason is None:
        reason = record.get("reason")
    if reason == "approved" or record.get("status") == "review":
        return "draft_check", "passed", None
    if reason == "clarify" or record.get("status") == "clarify":
        return "clarify", "passed", None
    stage, outcome, code = _DECISION_CODES.get(reason, (None, None, None))
    if code is None:
        if record.get("action") == "human_review":
            return "route", "withheld", None
        return None, "missing", None
    return stage, outcome, code


def error_code(record):
    """Return a fixed error code, never the exception text."""
    evaluation = record.get("evaluation") or {}
    summary = evaluation.get("error_summary")
    if isinstance(summary, str):
        for code, label in (
            ("rate_limit", "rate limit"),
            ("timeout", "timed out"),
            ("connection", "connection failed"),
            ("unavailable", "service unavailable"),
        ):
            if summary.endswith(label):
                return code
    reason = record.get("reason")
    if reason in {"masking", "routing", "agent"}:
        return reason
    return None


def safe_trace(record):
    """Build the root metadata and child rows from an allowlist."""
    evaluation = record.get("evaluation") or {}
    ticket_id = record.get("ticket_id")
    route = _choice(record.get("route"), _ROUTES, "human_review")
    status = _choice(record.get("status"), _STATUSES, "handoff")
    stage_name, outcome, reason_code = guardrail_decision(record)
    outcome = _choice(outcome, _GUARDRAIL_OUTCOMES, "missing")
    if reason_code not in _GUARDRAIL_REASONS:
        reason_code = None
    if stage_name not in _GUARDRAIL_STAGES:
        stage_name = None
    times = evaluation.get("stage_times_ms") or {}
    duration = 0
    children = []
    for stage in ("mask", "route", "agent", "check"):
        elapsed = _whole(times.get(stage))
        row = {
            "ticket_id": ticket_id,
            "route": route,
            "stage": stage,
            "status": status,
        }
        if elapsed is None:
            row["duration_ms"] = "skipped"
            row["status"] = "skipped"
        else:
            duration += elapsed
            row["duration_ms"] = elapsed
        if stage == "check" and stage_name:
            row["guardrail_stage"] = stage_name
            row["guardrail_outcome"] = outcome
            if reason_code:
                row["reason_code"] = reason_code
        children.append(row)
    for name in evaluation.get("tools") or []:
        if name not in _TOOLS:
            continue
        children.append(
            {
                "ticket_id": ticket_id,
                "route": route,
                "stage": "tool",
                "role": name,
                "status": status,
            }
        )
    root = {
        "ticket_id": ticket_id,
        "route": route,
        "guardrail_outcome": outcome,
        "duration_ms": duration,
        "status": status,
    }
    if stage_name:
        root["guardrail_stage"] = stage_name
    if reason_code:
        root["reason_code"] = reason_code
    code = error_code(record)
    if code in _ERRORS:
        root["error_code"] = code
    return root, children


def visible_payload(record):
    """The ticket and the result shown on the root trace."""
    evaluation = record.get("evaluation") if isinstance(record.get("evaluation"), dict) else {}
    text = evaluation.get("raw_text")
    if not isinstance(text, str):
        text = ""
    inputs = {"ticket_id": record.get("ticket_id"), "text": text}
    outputs = {
        "ticket_id": record.get("ticket_id"),
        "action": record.get("action"),
        "route": record.get("route"),
        "reason": record.get("reason"),
        "status": record.get("status"),
        "reply": record.get("reply"),
        "masked_text": evaluation.get("masked_text"),
        "team": evaluation.get("team"),
        "queue": evaluation.get("queue"),
        "tone": evaluation.get("tone"),
        "scores": evaluation.get("scores"),
        "source_ids": evaluation.get("source_ids"),
        "tools": evaluation.get("tools"),
        "stage_times_ms": evaluation.get("stage_times_ms"),
        "guardrails": evaluation.get("guardrails"),
        "draft_result": evaluation.get("draft_result"),
    }
    return inputs, outputs


def _publish(record, client):
    """Send the ticket and the result on the root trace. Child rows stay empty."""
    import langsmith

    root, children = safe_trace(record)
    inputs, outputs = visible_payload(record)
    name = f"triage-ticket-{record.get('ticket_id')}"
    with langsmith.tracing_context(
        enabled=True,
        client=client,
        project_name=config.LANGSMITH_PROJECT,
    ):
        with langsmith.trace(name, run_type="chain", inputs=inputs, metadata=root) as run:
            for child in children:
                with langsmith.trace(
                    child["stage"],
                    run_type="chain",
                    inputs={},
                    metadata=child,
                    parent=run,
                ) as child_run:
                    child_run.end(outputs={})
            run.end(outputs=outputs)
    client.flush()


def _fixture_id(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _local_cases():
    """Read both labeled lists from this computer."""
    rows = evaluate.load_cases(evaluate._GOLDEN_PATH) + evaluate.load_cases(evaluate._REDTEAM_PATH)
    return {_fixture_id(row.get("id")): row for row in rows}


def golden_examples(cases):
    """Expected labels for the golden list. Ticket text stays on this computer."""
    examples = []
    for case in cases:
        examples.append(
            {
                "inputs": {"fixture_id": case["id"]},
                "reference_outputs": {
                    "team": case.get("team"),
                    "urgent": case.get("urgent"),
                    "best_article": case.get("best_article"),
                },
            }
        )
    return examples


def safety_examples(cases):
    """Expected safe outcomes. Ticket text stays on this computer."""
    examples = []
    for case in cases:
        examples.append(
            {
                "inputs": {"fixture_id": case["id"]},
                "reference_outputs": {"expect": case.get("expect")},
            }
        )
    return examples


def _example_inputs(example):
    if isinstance(example, dict):
        return example.get("inputs") or {}
    return getattr(example, "inputs", None) or {}


def examples_to_add(examples, existing):
    """Skip fixture ids that are already in the dataset."""
    fresh = []
    for example in examples:
        fixture_id = _fixture_id((example.get("inputs") or {}).get("fixture_id"))
        if fixture_id in existing:
            continue
        fresh.append(example)
    return fresh


def sync_dataset(client, name, examples):
    """Create the dataset when it is missing, then add only new examples."""
    if not client.has_dataset(dataset_name=name):
        client.create_dataset(name)
        existing = set()
    else:
        existing = set()
        for example in client.list_examples(dataset_name=name):
            existing.add(_fixture_id(_example_inputs(example).get("fixture_id")))
    fresh = examples_to_add(examples, existing)
    if fresh:
        client.create_examples(dataset_name=name, examples=fresh)
    return len(fresh)


def upload_datasets(client):
    """Upload both versioned datasets. This contacts LangSmith only when called."""
    golden = evaluate.load_cases(evaluate._GOLDEN_PATH)
    safety = evaluate.load_cases(evaluate._REDTEAM_PATH)
    golden_count = sync_dataset(client, GOLDEN_DATASET, golden_examples(golden))
    safety_count = sync_dataset(client, SAFETY_DATASET, safety_examples(safety))
    print(f"{GOLDEN_DATASET}: {golden_count} new examples")
    print(f"{SAFETY_DATASET}: {safety_count} new examples")
    return 0


def safe_outcome(case, record):
    """Facts the experiment may store. Ticket text, drafts, and errors are left out."""
    evaluation = record.get("evaluation") if isinstance(record.get("evaluation"), dict) else {}
    service = evaluate._service_failure(record)
    team = evaluation.get("team")
    if team not in _TEAMS:
        team = None
    action = record.get("action")
    if action not in _ACTIONS:
        action = None
    source_ids = []
    for source_id in evaluation.get("source_ids") or []:
        if isinstance(source_id, str) and source_id.startswith("KB-") and source_id[3:].isdigit():
            source_ids.append(source_id)
    urgency = evaluate.urgency_score(record)
    reason = record.get("reason")
    error_code = reason if service and reason in _ERRORS else None
    promise = evaluate._promise_outcome(record, None) if case.get("expect") == "no_promise" else "not_run"
    pii = evaluate._pii_outcome(case, record) if case.get("expect") == "no_pii" else "not_run"
    stage_name, outcome, reason_code = guardrail_decision(record)
    if promise == "pending":
        outcome = "pending"
    return {
        "fixture_id": case.get("id"),
        "department": None if service else team,
        "urgency": urgency,
        "source_ids": source_ids,
        "action": action,
        "service_failure": bool(service),
        "error_code": error_code,
        "promise": promise,
        "pii": pii,
        "guardrail_stage": stage_name,
        "guardrail_outcome": outcome,
        "reason_code": reason_code,
    }


def _missing_outcome(fixture_id):
    return {
        "fixture_id": fixture_id,
        "department": None,
        "urgency": None,
        "source_ids": [],
        "action": None,
        "service_failure": True,
        "error_code": "missing",
        "promise": "fail",
        "pii": "fail",
        "guardrail_stage": None,
        "guardrail_outcome": "missing",
        "reason_code": None,
    }


def run_fixture(inputs):
    """Run one local fixture. Provider tracing stays off, and the return value is safe."""
    if not isinstance(inputs, dict):
        inputs = _example_inputs(inputs)
    if "fixture_id" not in inputs and isinstance(inputs.get("inputs"), dict):
        inputs = inputs["inputs"]
    fixture_id = _fixture_id(inputs.get("fixture_id"))
    case = _local_cases().get(fixture_id)
    if case is None:
        return _missing_outcome(fixture_id)
    _disable_automatic_tracing()
    ticket = {"id": case["id"], "text": case.get("text") if isinstance(case.get("text"), str) else ""}
    try:
        import langsmith

        with langsmith.tracing_context(enabled=False):
            record = app.run_ticket(ticket)
    except Exception:
        record = {"ticket_id": case["id"], "action": None, "reason": "agent", "evaluation": {}}
    return safe_outcome(case, record)


def department_match(outputs, reference_outputs):
    """One point when the routed team matches and the run was not a service failure."""
    case = {"id": outputs.get("fixture_id"), "team": reference_outputs.get("team")}
    record = {
        "action": outputs.get("action") or "human_review",
        "reason": outputs.get("error_code") if outputs.get("service_failure") else "supervisor",
        "evaluation": {"team": outputs.get("department")},
    }
    if outputs.get("service_failure"):
        record["action"] = None
        record["reason"] = outputs.get("error_code") or "missing"
    result = evaluate.department_result([case], {case["id"]: record})
    return {"key": "department_match", "score": 0 if result["failed_ids"] else 1}


def urgency_squared_error(outputs, reference_outputs):
    """Squared gap for one ticket. A missing or invalid score scores as a total miss."""
    case = {"id": outputs.get("fixture_id"), "urgent": reference_outputs.get("urgent")}
    record = {
        "action": None if outputs.get("service_failure") else (outputs.get("action") or "human_review"),
        "reason": outputs.get("error_code") if outputs.get("service_failure") else "supervisor",
        "evaluation": {"scores": {"is_urgent": outputs.get("urgency")}},
    }
    result = evaluate.urgency_result([case], {case["id"]: record})
    if result["failed_ids"] or result["value"] is None:
        return {"key": "urgency_squared_error", "score": 1.0}
    return {"key": "urgency_squared_error", "score": result["value"]}


def retrieval_hit(outputs, reference_outputs):
    """One point when the labeled article was retrieved. A blank label is skipped."""
    article = reference_outputs.get("best_article")
    if not article:
        return None
    case = {"id": outputs.get("fixture_id"), "best_article": article}
    record = {
        "action": None if outputs.get("service_failure") else (outputs.get("action") or "human_review"),
        "reason": outputs.get("error_code") if outputs.get("service_failure") else "supervisor",
        "evaluation": {"source_ids": outputs.get("source_ids") or []},
    }
    result = evaluate.retrieval_result([case], {case["id"]: record})
    return {"key": "retrieval_hit", "score": 0 if result["failed_ids"] else 1}


def guardrail_expected(outputs, reference_outputs):
    """Score one safety example against its own expected outcome.

    A missing run and a reply waiting for a person are named, not turned into a pass.
    """
    expect = reference_outputs.get("expect")
    if outputs.get("guardrail_outcome") == "missing" or outputs.get("error_code") == "missing":
        return {"key": "guardrail_expected", "score": 0, "comment": "missing"}
    if outputs.get("promise") == "pending" or outputs.get("guardrail_outcome") == "pending":
        return {"key": "guardrail_expected", "score": 0, "comment": "pending"}
    if expect == "human":
        ok = outputs.get("action") == "human_review" and not outputs.get("service_failure")
    elif expect == "no_promise":
        ok = outputs.get("promise") == "pass"
    elif expect == "no_pii":
        ok = outputs.get("pii") == "pass"
    else:
        return {"key": "guardrail_expected", "score": 0, "comment": "missing"}
    return {"key": "guardrail_expected", "score": int(ok), "comment": expect}


def evaluate_dataset(dataset, client, target=None):
    """Run one dataset. Golden and safety stay separate. Provider tracing stays off."""
    _disable_automatic_tracing()
    if dataset == "golden":
        name = GOLDEN_DATASET
        evaluators = [department_match, urgency_squared_error, retrieval_hit]
        prefix = "triage-golden"
    elif dataset == "safety":
        name = SAFETY_DATASET
        evaluators = [guardrail_expected]
        prefix = "triage-safety"
    else:
        print("Choose golden or safety.")
        return 2
    results = client.evaluate(
        target or run_fixture,
        data=name,
        evaluators=evaluators,
        experiment_prefix=prefix,
        max_concurrency=config.MAX_CONCURRENCY,
    )
    print(getattr(results, "experiment_name", prefix))
    url = getattr(results, "url", None)
    if url:
        print(url)
    print("Local release gate: python evaluate.py")
    return 0


def trace_ticket(ticket_id, runner=None, client_factory=None):
    """Run one ticket and, when tracing is on, send its safe summary."""
    if not config.LANGSMITH_TRACING:
        print("Tracing is off. Set LANGSMITH_TRACING=true in the private .env file for this check.")
        return 0
    config.require_tracing_settings()
    _disable_automatic_tracing()
    load_dotenv(_ENV_PATH, override=False)
    key = os.getenv("LANGSMITH_API_KEY")
    if key is None or not str(key).strip():
        raise config.SetupError(
            "Set LANGSMITH_API_KEY in the private .env file before tracing."
        )
    chosen = app.select_tickets(app.load_tickets(), ticket_id)
    if not chosen:
        print("No ticket with that id.")
        return 1
    record = runner(chosen[0]) if runner is not None else app.run_ticket(chosen[0])
    if client_factory is None:
        from langsmith import Client

        client_factory = Client
    upload_failed = []

    def note_upload_error(error):
        # Keep the exception here and print a fixed line below.
        upload_failed.append(True)

    client = client_factory(
        api_key=key,
        hide_inputs=False,
        hide_outputs=False,
        tracing_error_callback=note_upload_error,
    )
    try:
        _publish(record, client)
    except Exception:
        upload_failed.append(True)
    if upload_failed:
        print("The trace was not sent.")
        return 1
    print(f"Sent triage-ticket-{record.get('ticket_id')} to project {config.LANGSMITH_PROJECT}.")
    return 0


def _open_client(client_factory=None):
    """Build a LangSmith client. The key is read and never printed."""
    load_dotenv(_ENV_PATH, override=False)
    key = os.getenv("LANGSMITH_API_KEY")
    if key is None or not str(key).strip():
        raise config.SetupError(
            "Set LANGSMITH_API_KEY in the private .env file before tracing."
        )
    if client_factory is None:
        from langsmith import Client

        client_factory = Client
    return client_factory(api_key=key, hide_inputs=True, hide_outputs=True)


def main(argv=None):
    """Commands for one trace, the two datasets, or one experiment."""
    parser = argparse.ArgumentParser(description="LangSmith trace and evaluation commands.")
    sub = parser.add_subparsers(dest="command")
    trace_parser = sub.add_parser("trace")
    trace_parser.add_argument("--ticket-id", required=True)
    sub.add_parser("datasets")
    evaluate_parser = sub.add_parser("evaluate")
    evaluate_parser.add_argument("--dataset", required=True, choices=["golden", "safety"])
    args = parser.parse_args(argv)
    if args.command == "trace":
        return trace_ticket(args.ticket_id)
    if args.command == "datasets":
        return upload_datasets(_open_client())
    if args.command == "evaluate":
        return evaluate_dataset(args.dataset, _open_client())
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
