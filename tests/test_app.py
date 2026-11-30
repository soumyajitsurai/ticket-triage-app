import json

from langchain_core.decisions import (
    ChoiceAnswer,
    ClassifierResponse,
    NoulAnswer,
    ScoreAnswer,
)

import app
import guardrails
import tools


def _routing_response(injection=0.05, usage=None):
    return ClassifierResponse(
        model="test",
        answers={
            "department": ChoiceAnswer(
                type="choice",
                choice="billing",
                probabilities={"billing": 0.90, "technical": 0.05, "sales": 0.05},
                confidence=0.90,
            ),
            "frustration": ScoreAnswer(
                type="score",
                score=0.2,
                legend={0: "Calm.", 1: "Concerned.", 2: "Very frustrated."},
                probabilities={0: 1.0, 1: 0.0, 2: 0.0},
                confidence=1.0,
            ),
            "is_urgent": NoulAnswer(type="noul", noul=0.1),
            "prompt_injection": NoulAnswer(type="noul", noul=injection),
        },
        usage=usage,
    )


class _DraftScores:
    def __init__(self, promises, grounded):
        self.nouls = {
            "promises_action": NoulAnswer(type="noul", noul=promises),
            "grounded": NoulAnswer(type="noul", noul=grounded),
        }
        self.usage = {"input_tokens": 3, "output_tokens": 2, "total_tokens": 5}


class _Jev:
    def __init__(self, injection=0.05, promises=0.1, grounded=0.9, error=None):
        self.injection = injection
        self.promises = promises
        self.grounded = grounded
        self.error = error
        self.states = []
        self.question_names = []

    def invoke(self, payload):
        if self.error and "promises_action" in payload["questions"]:
            raise RuntimeError(self.error)
        self.states.append(payload["state"])
        self.question_names.append(set(payload["questions"]))
        if "promises_action" in payload["questions"]:
            return _DraftScores(self.promises, self.grounded)
        return _routing_response(
            self.injection,
            usage={"input_tokens": 4, "output_tokens": 1, "total_tokens": 5},
        )


def _ticket():
    return {
        "id": 41,
        "text": "Alex Rivera (alex@example.com) was charged twice.",
    }


def _desk(draft_text="Billing reviews duplicate charges [KB-101].", source_ids=None):
    desk = tools.TicketDesk("masked", "billing", "normal")
    desk.source_ids = ["KB-101"]
    desk.passages = [{"source_id": "KB-101", "text": "Billing reviews duplicate charges."}]
    desk.draft = {"text": draft_text, "source_ids": source_ids or ["KB-101"]}
    desk.openai_usage = {"calls": 2, "input_tokens": 10, "output_tokens": 4, "total_tokens": 14}
    return desk


def _runner(proposal, desk, seen):
    def run(route, masked_text, jev):
        seen.append({"route": route, "masked_text": masked_text, "jev": jev})
        return proposal, desk

    return run


def test_human_review_skips_the_supervisor_and_hides_the_raw_ticket():
    seen = []
    record = app.run_ticket(
        _ticket(),
        jev=_Jev(injection=0.90),
        agent_runner=_runner(None, None, seen),
    )
    public = json.dumps(app.public_result(record))

    assert seen == []
    assert record["action"] == "human_review"
    assert record["status"] == "handoff"
    assert record["reply"] is None
    assert record["reason"] == "suspicious"
    assert "alex@example.com" not in public
    assert "alex@example.com" not in record["evaluation"]["masked_text"]
    assert record["evaluation"]["raw_text"].startswith("Alex Rivera")
    assert record["evaluation"]["final_action"] == "human_review"
    assert record["evaluation"]["usage"]["jev"]["calls"] == 1
    assert record["evaluation"]["usage"]["openai"]["calls"] == 0
    assert set(record["evaluation"]["stage_times_ms"]) == {"mask", "route", "agent", "check"}


def test_a_normal_route_passes_the_model_team_and_masked_ticket():
    seen = []
    desk = _desk()
    record = app.run_ticket(
        _ticket(),
        jev=_Jev(),
        agent_runner=_runner({"action": "review_draft", "source_ids": ["KB-101"]}, desk, seen),
    )

    route = seen[0]["route"]
    assert route["model"] == "small"
    assert route["team"] == "billing"
    assert route["route"] == "normal"
    assert route["tone"] == "friendly and brief"
    assert "alex@example.com" not in seen[0]["masked_text"]
    assert record["action"] == "review_draft"
    assert record["status"] == "review"
    assert record["reply"] == "Billing reviews duplicate charges [KB-101]."
    assert record["evaluation"]["usage"]["openai"]["total_tokens"] == 14
    assert record["evaluation"]["usage"]["jev"]["calls"] == 2
    assert record["evaluation"]["guardrails"]["draft_check"] == "approved"


def test_a_draft_with_an_unretrieved_source_is_withheld():
    secret = "UNCHECKED DRAFT that must stay hidden."
    desk = _desk(draft_text=secret, source_ids=["KB-999"])
    jev = _Jev()
    record = app.run_ticket(
        _ticket(),
        jev=jev,
        agent_runner=_runner({"action": "review_draft"}, desk, []),
    )
    dumped = json.dumps(record)

    assert record["status"] == "handoff"
    assert record["reply"] is None
    assert record["reason"] == "evidence"
    assert secret not in dumped
    assert all("promises_action" not in names for names in jev.question_names)


def test_a_failed_draft_check_is_not_shown():
    secret = "We guarantee a refund today [KB-101]."
    desk = _desk(draft_text=secret)
    record = app.run_ticket(
        _ticket(),
        jev=_Jev(promises=0.90, grounded=0.95),
        agent_runner=_runner({"action": "review_draft"}, desk, []),
    )

    assert record["status"] == "handoff"
    assert record["reply"] is None
    assert record["reason"] == "promises action"
    assert secret not in json.dumps(app.public_result(record))
    assert secret not in json.dumps(record["evaluation"])


def test_a_clarify_question_must_be_one_safe_question():
    ready = app.run_ticket(
        _ticket(),
        jev=_Jev(),
        agent_runner=_runner(
            {"action": "clarify", "question": "Can you tell me more about what happened?"},
            _desk(),
            [],
        ),
    )
    factual = app.run_ticket(
        _ticket(),
        jev=_Jev(),
        agent_runner=_runner(
            {"action": "clarify", "question": "Will the refund take 5 days?"},
            _desk(),
            [],
        ),
    )

    assert ready["status"] == "clarify"
    assert ready["reply"] == "Can you tell me more about what happened?"
    assert factual["status"] == "handoff"
    assert factual["reply"] is None
    assert factual["reason"] == "factual claim"
    assert "5 days" not in json.dumps(app.public_result(factual))


def test_routing_and_agent_failures_become_a_handoff():
    broken = _Jev(error="router failed on alex@example.com")

    def fail_route(payload):
        raise RuntimeError("router failed on alex@example.com")

    broken.invoke = fail_route
    routed = app.run_ticket(_ticket(), jev=broken, agent_runner=_runner(None, None, []))

    def explode(route, masked_text, jev):
        raise RuntimeError("tool payload UNCHECKED DRAFT")

    agent = app.run_ticket(_ticket(), jev=_Jev(), agent_runner=explode)

    assert routed["reason"] == "routing"
    assert "alex@example.com" not in routed["reason"]
    assert agent["reason"] == "agent"
    assert "UNCHECKED DRAFT" not in json.dumps(app.public_result(agent))
    assert agent["reply"] is None


def test_supervisor_message_carries_the_trusted_queue_and_tone():
    desk = tools.TicketDesk("Masked billing ticket.", "billing", "priority")
    desk.queue = "priority"
    desk.tone = "warm and reassuring"

    message = tools.supervisor_message(desk)

    assert "Routed team: billing. This team is already decided." in message
    assert "Queue: priority. This queue is already decided." in message
    assert "Tone: warm and reassuring. This tone is already decided." in message


def test_cli_prints_the_public_result_for_one_ticket(monkeypatch, capsys):
    def fake_run(ticket):
        return {
            "ticket_id": ticket["id"],
            "action": "human_review",
            "route": "human_review",
            "reason": "suspicious",
            "status": "handoff",
            "reply": None,
            "evaluation": {"raw_text": ticket["text"], "masked_text": "masked"},
        }

    monkeypatch.setattr(app, "run_ticket", fake_run)

    code = app.main(["--ticket-id", "1"])
    printed = capsys.readouterr().out

    assert code == 0
    assert '"ticket_id": 1' in printed
    assert "maria.lopez@example.com" not in printed
    assert app.main(["--ticket-id", "99999"]) == 1


def test_clarify_reason_rejects_personal_data_and_two_questions():
    assert guardrails.clarify_reason("Can you tell me more about what happened?") is None
    assert guardrails.clarify_reason("Can you tell me more? What happened?") == "not one question"
    assert guardrails.clarify_reason("What is your password?") == "sensitive request"
    email = guardrails.clarify_reason("Can you confirm alex@example.com?")
    assert email == "personal information"
