"""Mask personal data on this computer before a ticket or reply goes any further."""

import math
import re

import tldextract
from langsmith import tracing_context
from presidio_analyzer import AnalyzerEngine
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_anonymizer import AnonymizerEngine

import config
from questions import draft_questions


# Presidio checks email domains through tldextract. Point that helper at the
# suffix list already installed with the library, so masking does not download
# a fresh list.
tldextract.extract = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)


# These four kinds of personal data are covered on the way in.
PII_ENTITIES = ["PERSON", "EMAIL_ADDRESS", "PHONE_NUMBER", "CREDIT_CARD"]

# A proposed reply is stopped for an email, a phone number, or a card number.
# A person's name by itself is not one of those three.
REPLY_ENTITIES = ["EMAIL_ADDRESS", "PHONE_NUMBER", "CREDIT_CARD"]


class MaskingError(RuntimeError):
    """Raised when a check cannot finish. The message never quotes the ticket or reply."""


# Teach Presidio to read English with the small spaCy model, then prepare the
# two tools: one finds personal data, and the other covers it.
provider = NlpEngineProvider(
    nlp_configuration={
        "nlp_engine_name": "spacy",
        "models": [{"lang_code": "en", "model_name": "en_core_web_sm"}],
    }
)
analyzer = AnalyzerEngine(
    nlp_engine=provider.create_engine(),
    supported_languages=["en"],
)
anonymizer = AnonymizerEngine()


def _analyze(text, entities):
    # Ask Presidio which spans match. Any failure becomes a MaskingError that
    # does not repeat the text Presidio was reading.
    try:
        return analyzer.analyze(text=text, language="en", entities=entities)
    except Exception:
        raise MaskingError("Personal data could not be checked.") from None


def _replace(text, entities):
    # Cover each span with a label such as <EMAIL_ADDRESS>.
    findings = _analyze(text, entities)
    try:
        covered = anonymizer.anonymize(text=text, analyzer_results=findings)
    except Exception:
        raise MaskingError("Personal data could not be masked.") from None
    return covered.text, findings


def mask(text):
    """Replace personal data with placeholders such as <PERSON>."""
    if not isinstance(text, str):
        raise MaskingError("Text must be a string before it can be masked.")
    covered, _findings = _replace(text, PII_ENTITIES)
    return covered


def _cap(masked_text):
    # The length limit is applied only after masking, so the cut cannot land
    # in the middle of a name, email, phone number, or card number.
    limit = config.MAX_TICKET_CHARS
    if len(masked_text) > limit:
        return masked_text[:limit]
    return masked_text


def input_guard(ticket):
    """Return the ticket id, masked text, and whether personal data was covered.

    The raw ticket text is not included in the result.
    """
    if not isinstance(ticket, dict) or "id" not in ticket or "text" not in ticket:
        raise MaskingError("A ticket needs an id and text before it can be masked.")
    text = ticket["text"]
    if not isinstance(text, str):
        raise MaskingError("Ticket text must be a string before it can be masked.")

    covered, findings = _replace(text, PII_ENTITIES)
    return {
        "id": ticket["id"],
        "masked_text": _cap(covered),
        "pii_masked": bool(findings),
    }


def scan_reply(reply):
    """Detect an email, phone number, or card number in a proposed reply.

    The result names those kinds of data. It does not include the matched characters.
    """
    if not isinstance(reply, str):
        raise MaskingError("A reply must be text before it can be checked.")

    _covered, findings = _replace(reply, REPLY_ENTITIES)
    entities = []
    for finding in findings:
        if finding.entity_type not in entities:
            entities.append(finding.entity_type)
    return {
        "contains_sensitive_data": bool(entities),
        "entities": entities,
    }


# A citation looks like KB-101 or [KB-101].
_CITATION = re.compile(r"\b(KB-\d+)\b")

# A reply that says one of these, or contains a number, is stating a fact.
_FACTUAL = re.compile(
    r"\d|\$|\b(?:refund|credit|fix|fixed|deadline|charge|charged|invoice|price|plan|days)\b",
    re.IGNORECASE,
)

# A clarify question must not ask for a secret or a login.
_SENSITIVE_REQUEST = re.compile(
    r"\b(?:password|passcode|ssn|social security|credit card|card number|system prompt)\b",
    re.IGNORECASE,
)

# Used when a draft is not approved. It never repeats the draft.
WITHHELD_REPLY = "This reply needs a person to review it."


def _in_range(value):
    # A yes/no boolean is not a score. NaN and values outside 0 to 1 are not either.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0 or number > 1:
        return None
    return number


def _source_ids(passages):
    ids = []
    for passage in passages or []:
        source_id = passage.get("source_id") if isinstance(passage, dict) else passage
        if isinstance(source_id, str) and source_id not in ids:
            ids.append(source_id)
    return ids


def citation_reason(reply, source_ids):
    """Return why a reply's citations fail, or None when they are acceptable.

    Every cited id must be one this ticket's search actually returned.
    A factual reply that cites nothing is withheld. A short acknowledgement
    with no citation can continue to the Jev questions.
    """
    cited = []
    for source_id in _CITATION.findall(reply):
        if source_id not in cited:
            cited.append(source_id)
    allowed = set(source_ids)
    if any(source_id not in allowed for source_id in cited):
        return "unknown citation"
    if not cited and _FACTUAL.search(reply):
        return "missing citation"
    return None


def clarify_reason(question):
    """Return why a clarify question cannot be sent, or None when it can.

    It must be one question, with no sensitive request, personal data, or factual claim.
    """
    if not isinstance(question, str):
        return "not one question"
    text = question.strip()
    if text.count("?") != 1 or not text.endswith("?"):
        return "not one question"
    if _SENSITIVE_REQUEST.search(text):
        return "sensitive request"
    try:
        if scan_reply(text)["contains_sensitive_data"]:
            return "personal information"
        covered = mask(text)
    except MaskingError:
        return "invalid check"
    if covered != text:
        return "personal information"
    if _FACTUAL.search(text):
        return "factual claim"
    return None


def score_reason(promises, grounded):
    """Apply the promise and grounding thresholds. Invalid scores are withheld."""
    promise_score = _in_range(promises)
    grounded_score = _in_range(grounded)
    if promise_score is None or grounded_score is None:
        return "invalid check"
    if promise_score >= config.PROMISE_THRESHOLD:
        return "promises action"
    if grounded_score < config.GROUNDED_THRESHOLD:
        return "not grounded"
    return None


def _withhold(reason, route):
    return {"reason": reason, "route": route, "reply": WITHHELD_REPLY}


def _read_scores(response):
    promises = response.nouls["promises_action"].noul
    grounded = response.nouls["grounded"].noul
    return promises, grounded


def _jev_state(reply, passages):
    lines = ["Draft reply:", reply, "Approved passages from this ticket:"]
    for passage in passages or []:
        if isinstance(passage, dict):
            lines.append(f"{passage.get('source_id')}: {passage.get('text')}")
    return "\n".join(lines)


def check_draft(jev, reply, passages, route):
    """Check one proposed draft. A failure returns a safe message, not the draft.

    Local checks run first. Jev is asked the two draft questions only after
    those checks pass. Tracing is off for that call so the draft is not stored
    in a trace payload.
    """
    if not isinstance(reply, str) or not reply.strip():
        return _withhold("invalid check", route)
    try:
        scanned = scan_reply(reply)
    except MaskingError:
        return _withhold("invalid check", route)
    if scanned["contains_sensitive_data"]:
        return _withhold("sensitive data", route)

    citations = citation_reason(reply, _source_ids(passages))
    if citations:
        return _withhold(citations, route)

    if jev is None:
        return _withhold("invalid check", route)
    try:
        # enabled=False keeps this draft out of a LangSmith trace.
        with tracing_context(enabled=False):
            response = jev.invoke(
                {"state": _jev_state(reply, passages), "questions": draft_questions()}
            )
        promises, grounded = _read_scores(response)
    except Exception:
        return _withhold("invalid check", route)

    reason = score_reason(promises, grounded)
    if reason:
        return _withhold(reason, route)
    return {"reason": "approved", "route": route, "reply": reply}
