"""Turn Jev's four ticket answers into one route.

The route rules are ordinary comparisons. They do not call a model.
"""

import math

from langchain_core.decisions import ChoiceAnswer, NoulAnswer, ScoreAnswer

import config
from questions import ticket_questions


# Teams Jev is allowed to choose.
_TEAMS = {"billing", "technical", "sales"}

# Tone changes at these frustration scores. The route thresholds live in config.py.
_APOLOGETIC_FRUSTRATION = 1.5
_WARM_FRUSTRATION = 0.7


def _in_range(value, low, high):
    # Booleans are integers in Python, so reject them before the range check.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < low or number > high:
        return None
    return number


def tone_for(frustration):
    """Choose the reply tone from a frustration score between 0 and 2."""
    if frustration is None:
        return None
    if frustration >= _APOLOGETIC_FRUSTRATION:
        return "very apologetic and calm"
    if frustration >= _WARM_FRUSTRATION:
        return "warm and reassuring"
    return "friendly and brief"


def _result(route, reason, team, confidence, frustration, is_urgent, prompt_injection):
    # Human review never starts the OpenAI agent or its tools.
    use_tools = route != "human_review"
    if route == "escalate":
        model = "strong"
    elif route in {"priority", "normal"}:
        model = "small"
    else:
        model = None
    return {
        "route": route,
        "reason": reason,
        "team": team,
        "confidence": confidence,
        "scores": {
            "prompt_injection": prompt_injection,
            "frustration": frustration,
            "is_urgent": is_urgent,
        },
        "model": model,
        "tone": tone_for(frustration),
        "use_tools": use_tools,
    }


def route_scores(team, confidence, frustration, is_urgent, prompt_injection):
    """Apply the route rules in order and return the decision.

    The first matching rule wins. A missing value, a wrong type, or a score
    outside its allowed range sends the ticket to a person.
    """
    injection = _in_range(prompt_injection, 0, 1)
    confidence_value = _in_range(confidence, 0, 1)
    frustration_value = _in_range(frustration, 0, 2)
    urgent = _in_range(is_urgent, 0, 1)
    team_name = team if team in _TEAMS else None

    # A readable injection score is enough to catch a suspicious ticket.
    if injection is not None and injection >= config.INJECTION_THRESHOLD:
        return _result(
            "human_review",
            "suspicious",
            team_name,
            confidence_value,
            frustration_value,
            urgent,
            injection,
        )

    if (
        team_name is None
        or confidence_value is None
        or frustration_value is None
        or urgent is None
        or injection is None
    ):
        return _result(
            "human_review",
            "incomplete",
            team_name,
            confidence_value,
            frustration_value,
            urgent,
            injection,
        )

    if confidence_value < config.CONFIDENCE_FLOOR:
        return _result(
            "human_review",
            "unsure of team",
            team_name,
            confidence_value,
            frustration_value,
            urgent,
            injection,
        )

    if urgent >= config.URGENT_THRESHOLD and frustration_value >= config.ESCALATE_FRUSTRATION:
        return _result(
            "escalate",
            "team lead",
            team_name,
            confidence_value,
            frustration_value,
            urgent,
            injection,
        )

    if urgent >= config.URGENT_THRESHOLD:
        return _result(
            "priority",
            "priority",
            team_name,
            confidence_value,
            frustration_value,
            urgent,
            injection,
        )

    return _result(
        "normal",
        "normal",
        team_name,
        confidence_value,
        frustration_value,
        urgent,
        injection,
    )


def route_response(response):
    """Read one Jev response and route it. Invalid answers go to a person."""
    department = _answer(response, "choices", "department", ChoiceAnswer)
    frustration = _answer(response, "scores", "frustration", ScoreAnswer)
    urgent = _answer(response, "nouls", "is_urgent", NoulAnswer)
    injection = _answer(response, "nouls", "prompt_injection", NoulAnswer)
    return route_scores(
        getattr(department, "choice", None),
        getattr(department, "confidence", None),
        getattr(frustration, "score", None),
        getattr(urgent, "noul", None),
        getattr(injection, "noul", None),
    )


def _answer(response, group_name, answer_id, expected_type):
    group = getattr(response, group_name, None)
    if not isinstance(group, dict):
        return None
    answer = group.get(answer_id)
    if not isinstance(answer, expected_type):
        return None
    return answer


def route_ticket(jev, masked_text):
    """Ask Jev the four ticket questions, then apply the route rules."""
    if not isinstance(masked_text, str) or not masked_text.strip():
        return route_scores(None, None, None, None, None)
    response = jev.invoke(
        {
            "state": masked_text,
            "questions": ticket_questions(),
        }
    )
    return route_response(response)
