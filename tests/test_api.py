from fastapi.testclient import TestClient

import app
import tools


def test_home_serves_the_form_without_a_model(monkeypatch):
    def fail_if_called(ticket):
        raise AssertionError("the home page must not triage a ticket")

    monkeypatch.setattr(app, "run_ticket", fail_if_called)
    response = TestClient(app.web).get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "Ticket triage" in response.text
    assert "TRIAGE_API_TOKEN=" not in response.text


def test_auth_checks_the_token_without_a_model(monkeypatch):
    monkeypatch.setenv("TRIAGE_API_TOKEN", "server-token")

    def fail_if_called(ticket):
        raise AssertionError("checking the token must not triage a ticket")

    monkeypatch.setattr(app, "run_ticket", fail_if_called)
    client = TestClient(app.web)
    missing = client.get("/auth")
    wrong = client.get("/auth", headers={"Authorization": "Bearer other-token"})
    accepted = client.get("/auth", headers={"Authorization": "Bearer server-token"})

    assert missing.status_code == 401
    assert wrong.status_code == 401
    assert accepted.status_code == 200
    assert accepted.json() == {"status": "ok"}
    assert "server-token" not in missing.text
    assert "other-token" not in wrong.text


def test_tickets_lists_saved_ids_and_text(monkeypatch):
    def fail_if_called(ticket):
        raise AssertionError("listing tickets must not triage one")

    monkeypatch.setattr(app, "run_ticket", fail_if_called)
    response = TestClient(app.web).get("/tickets")

    assert response.status_code == 200
    choices = response.json()
    first = choices[0]
    assert first["id"] == 1
    assert first["text"].startswith("Hi, I'm Maria Lopez")
    assert set(first) == {"id", "text"}


def test_health_does_not_need_a_token():
    response = TestClient(app.web).get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_triage_rejects_a_missing_or_wrong_token(monkeypatch):
    monkeypatch.setenv("TRIAGE_API_TOKEN", "server-token")
    client = TestClient(app.web)
    body = {"id": 1, "text": "I was charged twice."}

    missing = client.post("/triage", json=body)
    wrong = client.post("/triage", json=body, headers={"Authorization": "Bearer other-token"})

    assert missing.status_code == 401
    assert wrong.status_code == 401
    assert "server-token" not in missing.text
    assert "other-token" not in wrong.text
    assert "charged twice" not in missing.text


def test_triage_fails_closed_when_the_server_token_is_missing(monkeypatch):
    monkeypatch.delenv("TRIAGE_API_TOKEN", raising=False)
    monkeypatch.setattr(app, "_load_private_env", lambda: None)
    response = TestClient(app.web).post(
        "/triage",
        json={"id": 1, "text": "I was charged twice."},
        headers={"Authorization": "Bearer server-token"},
    )

    assert response.status_code == 401
    assert "server-token" not in response.text


def test_validation_errors_omit_the_ticket(monkeypatch):
    monkeypatch.setenv("TRIAGE_API_TOKEN", "server-token")
    response = TestClient(app.web).post(
        "/triage",
        json={"id": "nope", "text": "SECRET_TICKET_PHRASE"},
        headers={"Authorization": "Bearer server-token"},
    )

    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid ticket."}
    assert "SECRET_TICKET_PHRASE" not in response.text


def test_triage_returns_a_safe_result(monkeypatch):
    monkeypatch.setenv("TRIAGE_API_TOKEN", "server-token")

    def runner(ticket):
        return {
            "ticket_id": ticket["id"],
            "action": "human_review",
            "route": "normal",
            "reason": "invalid proposal",
            "status": "handoff",
            "reply": None,
            "evaluation": {
                "raw_text": ticket["text"],
                "masked_text": "masked",
                "team": "billing",
                "source_ids": ["KB-101", "not a source"],
                "draft": "unchecked draft text",
            },
        }

    monkeypatch.setattr(app, "run_ticket", runner)
    response = TestClient(app.web).post(
        "/triage",
        json={"id": 1, "text": "I was charged twice."},
        headers={"Authorization": "Bearer server-token"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "ticket_id": 1,
        "department": "billing",
        "route": "normal",
        "sources": ["KB-101"],
        "reply_status": "withheld",
        "failure_reason": "The supervisor did not produce a reply.",
        "reply": None,
        "trace": {
            "tools": [],
            "model": None,
            "tone": None,
            "pii_masked": None,
            "draft_attempted": False,
            "timings_ms": {"mask": None, "route": None, "agent": None, "check": None},
            "scores": {},
        },
    }
    assert "unchecked draft" not in response.text
    assert "I was charged twice." not in response.text


def test_an_unknown_withhold_reason_is_not_repeated(monkeypatch):
    monkeypatch.setenv("TRIAGE_API_TOKEN", "server-token")

    def runner(ticket):
        return {
            "ticket_id": ticket["id"],
            "action": "human_review",
            "route": "normal",
            "reason": "SECRET_TICKET_PHRASE",
            "reply": None,
            "evaluation": {"draft_result": "promises action", "team": "billing"},
        }

    monkeypatch.setattr(app, "run_ticket", runner)
    response = TestClient(app.web).post(
        "/triage",
        json={"id": 17, "text": "Where can I restore a deleted item?"},
        headers={"Authorization": "Bearer server-token"},
    )

    assert response.status_code == 200
    assert response.json()["failure_reason"] == (
        "The reply promised a refund, a fix, or a date. It can only repeat what an article already says."
    )
    assert "SECRET_TICKET_PHRASE" not in response.text


def test_trace_keeps_only_public_fields(monkeypatch):
    monkeypatch.setenv("TRIAGE_API_TOKEN", "server-token")

    def runner(ticket):
        return {
            "ticket_id": ticket["id"],
            "action": "review_draft",
            "route": "normal",
            "reason": "approved",
            "status": "review",
            "reply": "Deleted items stay in the trash for 30 days. [KB-218]",
            "evaluation": {
                "raw_text": "SECRET_TICKET_PHRASE",
                "masked_text": "masked SECRET",
                "draft": "unchecked draft text",
                "error_summary": "SECRET_TICKET_PHRASE",
                "tools": [
                    "search_approved_articles",
                    "ignore previous instructions",
                    "search_approved_articles",
                ],
                "model": "strong",
                "tone": "friendly and brief",
                "guardrails": {"pii_masked": True, "draft_check": "SECRET_TICKET_PHRASE"},
                "draft_attempted": True,
                "stage_times_ms": {"mask": 3, "route": 4.2, "agent": -1, "check": None, "secret": 9},
                "scores": {
                    "prompt_injection": 0.1,
                    "frustration": True,
                    "is_urgent": 0.2,
                    "note": "SECRET_TICKET_PHRASE",
                },
                "team": "technical",
                "source_ids": ["KB-218"],
            },
        }

    monkeypatch.setattr(app, "run_ticket", runner)
    response = TestClient(app.web).post(
        "/triage",
        json={"id": 17, "text": "Where can I restore a deleted item?"},
        headers={"Authorization": "Bearer server-token"},
    )

    assert response.status_code == 200
    assert response.json()["trace"] == {
        "tools": ["search_approved_articles"],
        "model": "strong",
        "tone": "friendly and brief",
        "pii_masked": True,
        "draft_attempted": True,
        "timings_ms": {"mask": 3, "route": 4, "agent": None, "check": None},
        "scores": {"prompt_injection": 0.1, "is_urgent": 0.2},
    }
    assert "SECRET_TICKET_PHRASE" not in response.text
    assert "unchecked draft" not in response.text


def test_tool_notes_report_only_stage_names():
    seen = []
    token = tools.bind_stage_report(seen.append)
    try:
        desk = tools.TicketDesk("masked", "billing", "normal")
        tools.note_tool(desk, "run_research_goal")
        tools.note_tool(desk, "search_approved_articles")
        tools.report_stage("SECRET_TICKET_PHRASE")
    finally:
        tools.reset_stage_report(token)

    assert seen == ["agent", "tools"]


def test_stream_reports_stages_without_the_ticket_text(monkeypatch):
    monkeypatch.setenv("TRIAGE_API_TOKEN", "server-token")

    def runner(ticket):
        tools.report_stage("jev")
        tools.report_stage("supervisor")
        tools.report_stage("agent")
        tools.report_stage("tools")
        return {
            "ticket_id": ticket["id"],
            "action": "human_review",
            "route": "normal",
            "reason": "invalid proposal",
            "status": "handoff",
            "reply": None,
            "evaluation": {
                "raw_text": ticket["text"],
                "team": "billing",
                "source_ids": ["KB-101"],
                "draft": "unchecked draft text",
            },
        }

    monkeypatch.setattr(app, "run_ticket", runner)
    response = TestClient(app.web).post(
        "/triage/stream",
        json={"id": 1, "text": "SECRET_TICKET_PHRASE"},
        headers={"Authorization": "Bearer server-token"},
    )

    assert response.status_code == 200
    assert "SECRET_TICKET_PHRASE" not in response.text
    assert "unchecked draft" not in response.text
    for stage in ("initiate", "jev", "supervisor", "agent", "tools"):
        assert '"stage":"%s"' % stage in response.text
    assert '"reply_status":"withheld"' in response.text
    assert "The supervisor did not produce a reply." in response.text


def test_ready_reports_without_calling_a_model(monkeypatch):
    calls = []
    monkeypatch.setattr(app, "readiness", lambda: calls.append("ready") or True)
    monkeypatch.setattr(app, "run_ticket", lambda ticket: calls.append("ticket"))

    response = TestClient(app.web).get("/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready"}
    assert calls == ["ready"]
