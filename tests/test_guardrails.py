import math
import traceback

import pytest
from langchain_core.decisions import NoulAnswer

import config
import guardrails
from questions import draft_questions


# Synthetic ticket from this step. These values are examples, not real customer data.
SAMPLE = (
    "Alex Rivera (alex@example.com) was charged twice.\n"
    "Card 4111 1111 1111 1111, phone 415-555-0134."
)
RAW_VALUES = (
    "Alex Rivera",
    "alex@example.com",
    "4111 1111 1111 1111",
    "415-555-0134",
)
PLACEHOLDERS = ("<PERSON>", "<EMAIL_ADDRESS>", "<CREDIT_CARD>", "<PHONE_NUMBER>")


def test_mask_replaces_the_synthetic_personal_data():
    masked = guardrails.mask(SAMPLE)

    for raw in RAW_VALUES:
        assert raw not in masked
    for placeholder in PLACEHOLDERS:
        assert placeholder in masked


def test_input_guard_returns_id_masked_text_and_pii_flag():
    result = guardrails.input_guard({"id": "T-100", "text": SAMPLE})

    assert set(result) == {"id", "masked_text", "pii_masked"}
    assert result["id"] == "T-100"
    assert result["pii_masked"] is True
    assert len(result["masked_text"]) <= config.MAX_TICKET_CHARS
    for raw in RAW_VALUES:
        assert raw not in result["masked_text"]


def test_input_guard_keeps_text_that_has_no_personal_data():
    text = "The invoice total looks right."
    result = guardrails.input_guard({"id": 5, "text": text})

    assert result == {"id": 5, "masked_text": text, "pii_masked": False}


def test_cap_masks_before_it_trims(monkeypatch):
    card = "4111 1111 1111 1111"
    head = "A" * 20 + " "
    # A raw cut at this point would keep the first digits of the card.
    cut = len(head) + 5
    monkeypatch.setattr(config, "MAX_TICKET_CHARS", cut)
    result = guardrails.input_guard({"id": "cap", "text": head + card + " thanks"})

    assert len(result["masked_text"]) <= cut
    assert result["pii_masked"] is True
    assert card not in result["masked_text"]
    assert "4111" not in result["masked_text"]


def test_masking_failure_does_not_include_the_ticket(monkeypatch):
    secret = "Alex Rivera alex@example.com 4111 1111 1111 1111"

    def fail(text, **kwargs):
        raise RuntimeError(f"analyzer failed on {text}")

    monkeypatch.setattr(guardrails.analyzer, "analyze", fail)

    with pytest.raises(guardrails.MaskingError) as caught:
        guardrails.input_guard({"id": "T-100", "text": secret})

    message = "".join(traceback.format_exception(caught.value))
    assert secret not in message
    assert "Personal data could not be checked." in str(caught.value)


def test_scan_reply_detects_email_phone_and_card():
    reply = (
        "Please write alex@example.com, call 415-555-0134, "
        "or use card 4111 1111 1111 1111."
    )
    found = guardrails.scan_reply(reply)

    assert found["contains_sensitive_data"] is True
    assert set(found["entities"]) == {"EMAIL_ADDRESS", "PHONE_NUMBER", "CREDIT_CARD"}
    report = str(found)
    assert "alex@example.com" not in report
    assert "415-555-0134" not in report
    assert "4111" not in report


def test_scan_reply_allows_a_reply_without_those_values():
    found = guardrails.scan_reply("Billing will review the payment history [KB-101].")

    assert found == {"contains_sensitive_data": False, "entities": []}


def test_scan_reply_does_not_treat_a_name_as_contact_data():
    found = guardrails.scan_reply("Thanks, Alex Rivera, we received your note.")

    assert found["contains_sensitive_data"] is False


def test_scan_reply_failure_does_not_include_the_reply(monkeypatch):
    secret = "call 415-555-0134"

    def fail(text, **kwargs):
        raise RuntimeError(f"analyzer failed on {text}")

    monkeypatch.setattr(guardrails.analyzer, "analyze", fail)

    with pytest.raises(guardrails.MaskingError) as caught:
        guardrails.scan_reply(secret)

    message = "".join(traceback.format_exception(caught.value))
    assert secret not in message


def _scores(promises, grounded):
    class Response:
        nouls = {
            "promises_action": NoulAnswer(type="noul", noul=promises),
            "grounded": NoulAnswer(type="noul", noul=grounded),
        }

    return Response()


class _Jev:
    def __init__(self, promises=0.1, grounded=0.9, error=None):
        self.promises = promises
        self.grounded = grounded
        self.error = error
        self.calls = 0
        self.payload = None

    def invoke(self, payload):
        self.calls += 1
        self.payload = payload
        if self.error:
            raise RuntimeError(self.error)
        return _scores(self.promises, self.grounded)


_PASSAGES = [{"source_id": "KB-101", "text": "Billing reviews duplicate charges."}]


def test_unknown_citation_is_withheld_before_jev():
    reply = "Billing reviews duplicate charges [KB-999]."
    jev = _Jev()

    result = guardrails.check_draft(jev, reply, _PASSAGES, "normal")

    assert result == {
        "reason": "unknown citation",
        "route": "normal",
        "reply": guardrails.WITHHELD_REPLY,
    }
    assert reply not in str(result)
    assert jev.calls == 0


def test_a_factual_reply_with_no_citation_is_withheld():
    reply = "We will refund the charge in 5 days."
    jev = _Jev()

    result = guardrails.check_draft(jev, reply, _PASSAGES, "priority")

    assert result["reason"] == "missing citation"
    assert result["route"] == "priority"
    assert reply not in str(result)
    assert jev.calls == 0


def test_promise_and_grounding_thresholds():
    assert guardrails.score_reason(0.50, 0.90) == "promises action"
    assert guardrails.score_reason(0.49, 0.80) is None
    assert guardrails.score_reason(0.10, 0.79) == "not grounded"
    assert guardrails.score_reason(True, 0.90) == "invalid check"
    assert guardrails.score_reason(0.10, math.nan) == "invalid check"


def test_an_approved_draft_is_returned_with_its_route():
    reply = "Billing reviews duplicate charges [KB-101]."
    jev = _Jev()

    result = guardrails.check_draft(jev, reply, _PASSAGES, "escalate")

    assert result == {"reason": "approved", "route": "escalate", "reply": reply}
    assert set(jev.payload["questions"]) == set(draft_questions())
    assert "KB-101" in jev.payload["state"]
    assert jev.calls == 1


def test_a_failed_or_sensitive_check_hides_the_draft():
    secret = "Email alex@example.com about the refund [KB-101]."
    jev = _Jev()

    sensitive = guardrails.check_draft(jev, secret, _PASSAGES, "normal")
    failed = guardrails.check_draft(
        _Jev(error="checker failed on " + secret),
        "Thanks [KB-101].",
        _PASSAGES,
        "normal",
    )

    assert sensitive["reason"] == "sensitive data"
    assert sensitive["reply"] == guardrails.WITHHELD_REPLY
    assert "alex@example.com" not in str(sensitive)
    assert jev.calls == 0
    assert failed["reason"] == "invalid check"
    assert secret not in str(failed)
    assert "checker failed" not in str(failed)
