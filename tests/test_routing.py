from langchain_core.decisions import (
    ChoiceAnswer,
    ClassifierResponse,
    NoulAnswer,
    ScoreAnswer,
)

import routing
from questions import ticket_questions


def _route(team="billing", confidence=0.90, frustration=0.2, is_urgent=0.1, prompt_injection=0.05):
    return routing.route_scores(team, confidence, frustration, is_urgent, prompt_injection)


def test_injection_at_the_threshold_goes_to_a_person_first():
    result = _route(confidence=0.2, frustration=2, is_urgent=0.9, prompt_injection=0.50)

    assert result["route"] == "human_review"
    assert result["reason"] == "suspicious"
    assert result["model"] is None
    assert result["use_tools"] is False
    assert result["team"] == "billing"
    assert result["scores"]["prompt_injection"] == 0.50


def test_low_team_confidence_goes_to_a_person():
    result = _route(confidence=0.59)

    assert result["route"] == "human_review"
    assert result["reason"] == "unsure of team"
    assert result["use_tools"] is False
    assert result["confidence"] == 0.59


def test_confidence_at_the_floor_can_continue():
    result = _route(confidence=0.60)

    assert result["route"] == "normal"
    assert result["use_tools"] is True


def test_urgent_and_very_frustrated_escalates_with_the_strong_model():
    result = _route(frustration=1.5, is_urgent=0.70)

    assert result["route"] == "escalate"
    assert result["reason"] == "team lead"
    assert result["model"] == "strong"
    assert result["tone"] == "very apologetic and calm"
    assert result["use_tools"] is True


def test_urgent_without_high_frustration_is_priority():
    result = _route(frustration=1.49, is_urgent=0.70)

    assert result["route"] == "priority"
    assert result["model"] == "small"
    assert result["tone"] == "warm and reassuring"


def test_a_calm_ticket_is_normal():
    result = _route(frustration=0.69, is_urgent=0.69)

    assert result["route"] == "normal"
    assert result["model"] == "small"
    assert result["tone"] == "friendly and brief"
    assert result["scores"] == {
        "prompt_injection": 0.05,
        "frustration": 0.69,
        "is_urgent": 0.69,
    }


def test_high_frustration_without_urgency_stays_normal_but_changes_tone():
    result = _route(frustration=1.5, is_urgent=0.69)

    assert result["route"] == "normal"
    assert result["model"] == "small"
    assert result["tone"] == "very apologetic and calm"


def test_warm_tone_starts_at_the_boundary():
    result = _route(frustration=0.7)

    assert result["tone"] == "warm and reassuring"


def test_incomplete_scores_go_to_a_person():
    cases = [
        _route(team="facilities"),
        _route(confidence=True),
        _route(frustration=2.1),
        _route(is_urgent=float("nan")),
        _route(prompt_injection=None),
        _route(confidence=-0.01),
    ]

    for result in cases:
        assert result["route"] == "human_review"
        assert result["reason"] == "incomplete"
        assert result["use_tools"] is False
        assert result["model"] is None


def test_a_high_injection_score_is_suspicious_even_when_another_field_is_missing():
    result = _route(team=None, prompt_injection=0.90)

    assert result["reason"] == "suspicious"
    assert result["team"] is None
    assert result["use_tools"] is False


def _response(**overrides):
    answers = {
        "department": ChoiceAnswer(
            type="choice",
            choice="technical",
            probabilities={"billing": 0.05, "technical": 0.90, "sales": 0.05},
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
        "prompt_injection": NoulAnswer(type="noul", noul=0.05),
    }
    answers.update(overrides)
    return ClassifierResponse(model="test", answers=answers)


def test_response_types_are_read_into_the_same_route():
    result = routing.route_response(_response())

    assert result["route"] == "normal"
    assert result["team"] == "technical"
    assert result["confidence"] == 0.90


def test_a_wrong_answer_type_goes_to_a_person():
    response = _response(is_urgent=NoulAnswer(type="noul", noul=0.1))
    response.answers["is_urgent"] = response.answers["frustration"]

    result = routing.route_response(response)

    assert result["route"] == "human_review"
    assert result["reason"] == "incomplete"


def test_route_ticket_asks_the_four_questions_and_does_not_call_a_tool():
    seen = {}

    class FakeJev:
        def invoke(self, payload):
            seen["payload"] = payload
            return _response()

    result = routing.route_ticket(FakeJev(), "The invoice total looks wrong.")

    assert set(seen["payload"]["questions"]) == set(ticket_questions())
    assert seen["payload"]["state"] == "The invoice total looks wrong."
    assert result["route"] == "normal"
    assert result["use_tools"] is True


def test_blank_text_does_not_ask_jev():
    class FakeJev:
        def invoke(self, payload):
            raise AssertionError("Jev was called")

    result = routing.route_ticket(FakeJev(), "   ")

    assert result["route"] == "human_review"
    assert result["reason"] == "incomplete"
    assert result["use_tools"] is False
