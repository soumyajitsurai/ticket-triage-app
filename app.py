"""Run one support ticket from masking through a safe result.

Importing this file does not call a model. A live client is built only when
run_ticket is asked to route a ticket and no client was passed in.
"""

import argparse
import hmac
import json
import math
import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from dotenv import load_dotenv
from fastapi import Depends, FastAPI
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, field_validator
from starlette.responses import FileResponse, JSONResponse, StreamingResponse

import agents
import config
import cost
import engines
import failures
import guardrails
import routing
import tools


_TICKETS_PATH = Path(__file__).resolve().parent / "kb" / "tickets.json"
_PAGE_PATH = Path(__file__).resolve().parent / "static" / "index.html"

# Keys that are safe to print. Raw text, masked text, and drafts stay off this list.
_PUBLIC_KEYS = ("ticket_id", "action", "route", "reason", "status", "reply")


def _blank_usage():
    return {"calls": 0, "input_tokens": 0, "output_tokens": 0, "total_tokens": 0}


def _ms(started):
    return int((time.perf_counter() - started) * 1000)


def _disable_automatic_tracing():
    # LangChain must not record ticket text or model payloads on its own.
    # Remote tracing stays off because payload suppression was not verified.
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"


def _ticket_id(ticket):
    if isinstance(ticket, dict) and "id" in ticket:
        return ticket["id"]
    return None


class _CountingJev:
    """Count Jev calls and tokens. The request payload is not stored."""

    def __init__(self, jev):
        self._jev = jev
        self.usage = _blank_usage()

    def invoke(self, payload):
        response = self._jev.invoke(payload)
        self.usage["calls"] += 1
        usage = getattr(response, "usage", None)
        if usage:
            try:
                incoming, outgoing, total = agents._usage_parts(usage)
            except (TypeError, ValueError):
                incoming, outgoing, total = 0, 0, 0
            self.usage["input_tokens"] += incoming
            self.usage["output_tokens"] += outgoing
            self.usage["total_tokens"] += total
        return response


def _run_supervisor(route, masked_text, jev):
    """Start the supervisor. The route selects the model, team, queue, and tone."""
    built = agents.build_ticket_agents(route, masked_text, jev)
    proposal = agents.start_ticket(built)
    return proposal, built["desk"]


def _checked_draft(jev, desk, route_name):
    """Return a reply only after its sources and the draft check both pass."""
    if desk is None or not isinstance(getattr(desk, "draft", None), dict):
        return None, "evidence"
    text = desk.draft.get("text")
    source_ids = desk.draft.get("source_ids") or []
    retrieved = set(desk.source_ids)
    if not isinstance(text, str) or not text.strip():
        desk.draft = None
        return None, "evidence"
    if not source_ids or any(source_id not in retrieved for source_id in source_ids):
        desk.draft = None
        return None, "evidence"
    decision = guardrails.check_draft(jev, text, desk.passages, route_name)
    if decision["reason"] != "approved":
        desk.draft = None
        return None, decision["reason"]
    return decision["reply"], "approved"


def run_ticket(ticket, jev=None, agent_runner=None):
    """Mask, route, and maybe run the supervisor for one ticket.

    The returned record keeps the raw text, masked text, timings, guardrail
    results, and token counts in memory. public_result drops those fields.
    """
    _disable_automatic_tracing()
    # None means the stage did not run. A later trace records that as skipped.
    times = {"mask": None, "route": None, "agent": None, "check": None}
    guardrail_results = {"pii_masked": None, "draft_check": None, "clarify_check": None}
    ticket_id = _ticket_id(ticket)
    raw_text = ticket.get("text") if isinstance(ticket, dict) else ""
    if not isinstance(raw_text, str):
        raw_text = ""
    masked_text = ""
    usage = {"jev": _blank_usage(), "openai": _blank_usage()}
    # Scores and retrieval stay in memory so the evaluation can score the run.
    observed = {
        "scores": None,
        "source_ids": [],
        "tools": [],
        "draft_attempted": False,
        "draft_result": None,
        "model": None,
        "error_summary": None,
    }

    def finish(action, route_name, reason, status, reply, team=None, queue=None, tone=None):
        return {
            "ticket_id": ticket_id,
            "action": action,
            "route": route_name,
            "reason": reason,
            "status": status,
            "reply": reply,
            "evaluation": {
                "raw_text": raw_text,
                "masked_text": masked_text,
                "stage_times_ms": dict(times),
                "final_action": action,
                "guardrails": dict(guardrail_results),
                "usage": {"jev": dict(usage["jev"]), "openai": dict(usage["openai"])},
                "team": team,
                "queue": queue,
                "tone": tone,
                "scores": observed["scores"],
                "source_ids": list(observed["source_ids"]),
                "tools": list(observed["tools"]),
                "draft_attempted": observed["draft_attempted"],
                "draft_result": observed["draft_result"],
                "model": observed["model"],
                "error_summary": observed["error_summary"],
            },
        }

    def handoff(route_name, reason, team=None, queue=None, tone=None):
        return finish("human_review", route_name, reason, "handoff", None, team, queue, tone)

    started = time.perf_counter()
    try:
        guarded = guardrails.input_guard(ticket)
    except guardrails.MaskingError:
        times["mask"] = _ms(started)
        return handoff("human_review", "masking")
    times["mask"] = _ms(started)
    masked_text = guarded["masked_text"]
    guardrail_results["pii_masked"] = guarded["pii_masked"]

    # A live Jev client is created only after masking, and only if the caller
    # did not pass one in.
    if jev is None:
        jev = engines.jev()
    counted = _CountingJev(jev)

    started = time.perf_counter()
    tools.report_stage("jev")

    def ask_route():
        return routing.route_ticket(counted, masked_text)

    # SDK retries are zero, so one transient failure may be tried once more.
    route, failure = failures.call_with_retry(ask_route, sdk_retries=0, sleep=time.sleep)
    times["route"] = _ms(started)
    usage["jev"] = counted.usage
    if failure:
        observed["error_summary"] = failures.safe_summary(ticket_id, failure)
        return handoff("human_review", "routing")
    usage["jev"] = counted.usage

    team = route.get("team")
    queue = route.get("route")
    tone = route.get("tone")
    observed["scores"] = route.get("scores")
    observed["model"] = route.get("model")
    if route.get("use_tools") is not True or queue == "human_review":
        return handoff(queue or "human_review", route.get("reason") or "human review", team, queue, tone)

    if agent_runner is None:
        agent_runner = _run_supervisor
    tools.report_stage("supervisor")
    started = time.perf_counter()

    def ask_agent():
        return agent_runner(route, masked_text, counted)

    served, failure = failures.call_with_retry(ask_agent, sdk_retries=0, sleep=time.sleep)
    times["agent"] = _ms(started)
    if failure:
        observed["error_summary"] = failures.safe_summary(ticket_id, failure)
        return handoff(queue, "agent", team, queue, tone)
    proposal, desk = served
    if desk is not None:
        usage["openai"] = getattr(desk, "openai_usage", _blank_usage())
        observed["source_ids"] = list(getattr(desk, "source_ids", []))
        observed["tools"] = list(getattr(desk, "tool_names", []))
        observed["draft_attempted"] = bool(getattr(desk, "draft_attempted", False))
        observed["draft_result"] = getattr(desk, "draft_result", None)

    if not isinstance(proposal, dict):
        return handoff(queue, "agent", team, queue, tone)

    action = proposal.get("action")
    if action == "clarify":
        started = time.perf_counter()
        reason = guardrails.clarify_reason(proposal.get("question"))
        times["check"] = _ms(started)
        guardrail_results["clarify_check"] = reason or "ok"
        if reason:
            return handoff(queue, reason, team, queue, tone)
        return finish(
            "clarify",
            queue,
            "clarify",
            "clarify",
            proposal["question"].strip(),
            team,
            queue,
            tone,
        )

    if action == "review_draft":
        started = time.perf_counter()
        shown, check_reason = _checked_draft(counted, desk, queue)
        times["check"] = _ms(started)
        guardrail_results["draft_check"] = check_reason
        observed["draft_attempted"] = True
        observed["draft_result"] = check_reason
        usage["jev"] = counted.usage
        if shown is None:
            return handoff(queue, check_reason or "evidence", team, queue, tone)
        return finish("review_draft", queue, "approved", "review", shown, team, queue, tone)

    return handoff(queue, proposal.get("reason") or "supervisor", team, queue, tone)


def public_result(record):
    """Return the fields that are safe to print.

    Raw tickets, masked text, tool payloads, and unchecked drafts are left out.
    """
    return {key: record.get(key) for key in _PUBLIC_KEYS}


def load_tickets(path=_TICKETS_PATH):
    """Read the ticket file. This does not call a model."""
    with open(path, encoding="utf-8") as handle:
        tickets = json.load(handle)
    if not isinstance(tickets, list):
        raise ValueError("The ticket file must contain a list.")
    return tickets


def ticket_choices(path=_TICKETS_PATH):
    """Id and text for the form. Other fields, if any, stay out."""
    choices = []
    for ticket in load_tickets(path):
        if not isinstance(ticket, dict):
            continue
        ticket_id = ticket.get("id")
        text = ticket.get("text")
        if isinstance(ticket_id, bool) or not isinstance(ticket_id, int) or ticket_id <= 0:
            continue
        if not isinstance(text, str) or not text.strip():
            continue
        choices.append({"id": ticket_id, "text": text})
    return choices


def select_tickets(tickets, ticket_id):
    """Keep every ticket, or the one id requested on the command line."""
    if ticket_id is None:
        return list(tickets)
    wanted = str(ticket_id)
    return [ticket for ticket in tickets if str(ticket.get("id")) == wanted]


def _handoff_for_failure(ticket):
    """A safe handoff used when a ticket raises outside the normal route."""
    return {
        "ticket_id": _ticket_id(ticket) if isinstance(ticket, dict) else None,
        "action": "human_review",
        "route": "human_review",
        "reason": "agent",
        "status": "handoff",
        "reply": None,
        "evaluation": {
            "error_summary": failures.safe_summary(
                _ticket_id(ticket) if isinstance(ticket, dict) else None,
                "unavailable",
            )
        },
    }


def run_batch(tickets, runner=None, concurrency=None):
    """Run many tickets. One failure does not drop the other results.

    At most MAX_CONCURRENCY tickets run at the same time.
    """
    if runner is None:
        runner = run_ticket
    workers = config.MAX_CONCURRENCY if concurrency is None else concurrency
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        workers = 1
    workers = min(workers, max(len(tickets), 1))

    def one(ticket):
        try:
            return runner(ticket)
        except Exception:
            return _handoff_for_failure(ticket)

    if workers == 1 or len(tickets) <= 1:
        return [one(ticket) for ticket in tickets]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one, tickets))


_ENV_PATH = Path(__file__).resolve().parent / ".env"
_bearer = HTTPBearer(auto_error=False)
_TEAMS = {"billing", "technical", "sales"}
_ROUTES = {"normal", "priority", "escalate", "human_review"}


class TicketRequest(BaseModel):
    """One ticket. Extra fields are ignored, and errors do not repeat the text."""

    model_config = ConfigDict(extra="ignore")
    id: int
    text: str

    @field_validator("id")
    @classmethod
    def _id_is_a_ticket(cls, value):
        if isinstance(value, bool) or value <= 0:
            raise ValueError("invalid id")
        return value

    @field_validator("text")
    @classmethod
    def _text_is_present(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("invalid text")
        if len(value) > config.MAX_TICKET_CHARS:
            raise ValueError("invalid text")
        return value


def _load_private_env():
    load_dotenv(_ENV_PATH, override=False)


def _server_token():
    """Read the app token when a request arrives. A missing token fails closed."""
    _load_private_env()
    value = os.getenv("TRIAGE_API_TOKEN")
    if value is None or not str(value).strip():
        return None
    return str(value)


def _token_matches(provided, expected):
    if not isinstance(provided, str) or not isinstance(expected, str):
        return False
    left = provided.encode("utf-8")
    right = expected.encode("utf-8")
    if len(left) != len(right):
        return False
    return hmac.compare_digest(left, right)


def _authorized(credentials):
    expected = _server_token()
    if expected is None or credentials is None:
        return False
    provided = getattr(credentials, "credentials", None)
    return _token_matches(provided, expected)


# Only these labels may be shown. Anything else, including ticket text, becomes a generic line.
_FAILURE_REASONS = {
    "promises action": "The reply promised a refund, a fix, or a date. It can only repeat what an article already says.",
    "not grounded": "The reply stated something the retrieved articles do not say.",
    "missing citation": "The reply stated a fact without naming the article it came from.",
    "unknown citation": "The reply named an article that this search did not find.",
    "sensitive data": "The reply included an email address, a phone number, or a card number.",
    "invalid check": "The reply could not be checked, so it was held back.",
    "evidence": "No reply was saved after the article search.",
    "not one question": "The follow-up was not a single question.",
    "sensitive request": "The follow-up asked for a password or another secret.",
    "personal information": "The follow-up included personal information.",
    "factual claim": "The follow-up stated a fact instead of asking one question.",
    "suspicious": "The ticket tried to change the instructions.",
    "incomplete": "The ticket could not be routed because a score was missing.",
    "unsure of team": "The right team was not clear enough to answer.",
    "masking": "The ticket could not be checked for personal information.",
    "routing": "Routing did not finish.",
    "agent": "The supervisor did not finish.",
    "failed delegation": "A step failed before a reply could be saved.",
    "delegation failed": "A step failed before a reply could be saved.",
    "invalid proposal": "The supervisor did not produce a reply.",
    "supervisor": "The supervisor handed this ticket to a person.",
    "human review": "This ticket was handed to a person.",
    "no retrieved passages": "No matching article was found.",
    "tool limit": "The ticket used too many steps to finish a reply.",
    "no structured draft": "No reply was written.",
}


# Names the page may show in a trace. Anything else is dropped.
_TRACE_TOOLS = (
    "ask_jev_about_details",
    "run_research_goal",
    "search_approved_articles",
    "run_drafting_reply",
)
_TRACE_MODELS = {"small", "strong"}
_TRACE_TONES = {
    "very apologetic and calm",
    "warm and reassuring",
    "friendly and brief",
}
_TRACE_SCORES = ("prompt_injection", "frustration", "is_urgent")
_TRACE_TIMES = ("mask", "route", "agent", "check")


def _trace_number(value):
    """A real number. True and False are rejected because they are integers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


def _trace_ms(value):
    """A timing in whole milliseconds, or nothing when the stage did not run."""
    number = _trace_number(value)
    if number is None or number < 0:
        return None
    return int(number)


def _public_trace(record):
    """The short trace for the page.

    Tool names, the model tier, tone, timings, and route scores are copied
    from a fixed list. Ticket text, masked text, and unchecked drafts are not.
    """
    evaluation = record.get("evaluation") if isinstance(record.get("evaluation"), dict) else {}
    guardrails_result = evaluation.get("guardrails") if isinstance(evaluation.get("guardrails"), dict) else {}
    tools_seen = []
    names = evaluation.get("tools")
    if isinstance(names, list):
        for name in names:
            if name in _TRACE_TOOLS and name not in tools_seen:
                tools_seen.append(name)
    model = evaluation.get("model")
    if model not in _TRACE_MODELS:
        model = None
    tone = evaluation.get("tone")
    if tone not in _TRACE_TONES:
        tone = None
    masked = guardrails_result.get("pii_masked")
    if not isinstance(masked, bool):
        masked = None
    times = evaluation.get("stage_times_ms")
    if not isinstance(times, dict):
        times = {}
    scores_in = evaluation.get("scores")
    if not isinstance(scores_in, dict):
        scores_in = {}
    scores = {}
    for name in _TRACE_SCORES:
        number = _trace_number(scores_in.get(name))
        if number is not None:
            scores[name] = number
    return {
        "tools": tools_seen,
        "model": model,
        "tone": tone,
        "pii_masked": masked,
        "draft_attempted": evaluation.get("draft_attempted") is True,
        "timings_ms": {name: _trace_ms(times.get(name)) for name in _TRACE_TIMES},
        "scores": scores,
    }


def _failure_reason(record):
    """A plain sentence for a withheld reply. Unknown text is not repeated."""
    evaluation = record.get("evaluation") if isinstance(record.get("evaluation"), dict) else {}
    guardrails_result = evaluation.get("guardrails") if isinstance(evaluation.get("guardrails"), dict) else {}
    candidates = (
        evaluation.get("draft_result"),
        guardrails_result.get("draft_check"),
        guardrails_result.get("clarify_check"),
        record.get("reason"),
    )
    for candidate in candidates:
        if candidate in _FAILURE_REASONS:
            return _FAILURE_REASONS[candidate]
    return "No reply was approved."


def api_result(record):
    """The fields a caller may see. Raw text and unchecked drafts stay out."""
    evaluation = record.get("evaluation") if isinstance(record.get("evaluation"), dict) else {}
    team = evaluation.get("team")
    if team not in _TEAMS:
        team = None
    route_name = record.get("route")
    if route_name not in _ROUTES:
        route_name = None
    sources = []
    for source_id in evaluation.get("source_ids") or []:
        if isinstance(source_id, str) and source_id.startswith("KB-") and source_id[3:].isdigit():
            if source_id not in sources:
                sources.append(source_id)
    reply = record.get("reply")
    action = record.get("action")
    if action == "review_draft" and isinstance(reply, str) and reply.strip():
        reply_status = "passed"
        shown = reply
    elif action == "clarify" and isinstance(reply, str) and reply.strip():
        reply_status = "clarify"
        shown = reply
    else:
        reply_status = "withheld"
        shown = None
    return {
        "ticket_id": record.get("ticket_id"),
        "department": team,
        "route": route_name,
        "sources": sources,
        "reply_status": reply_status,
        "failure_reason": _failure_reason(record) if reply_status == "withheld" else None,
        "reply": shown,
        "trace": _public_trace(record),
    }


def _settings_ready():
    small = engines.resolve_chat_model("small")
    strong = engines.resolve_chat_model("strong")
    if config._model_name_missing(small) or config._model_name_missing(strong):
        return False
    for name in ("TYPESAFE_API_KEY", "OPENAI_API_KEY"):
        value = os.getenv(name)
        if value is None or not str(value).strip():
            return False
    config.require_retrieval_settings()
    return True


def _index_ready():
    """Count the saved Pinecone rows. This does not embed a query or add rows."""
    from pinecone_store import record_count

    return record_count() > 0


def _masking_ready():
    guardrails.mask("Ready check.")
    return True


def readiness():
    """Return whether settings, masking, and the index are available."""
    _disable_automatic_tracing()
    try:
        return _settings_ready() and _masking_ready() and _index_ready()
    except Exception:
        return False


# Created at import. Building it does not call a model or open the index.
web = FastAPI(title="Ticket triage")
app = web


@web.exception_handler(RequestValidationError)
async def _invalid_ticket(request, exc):
    # The message names the problem and leaves out the submitted ticket.
    return JSONResponse(status_code=422, content={"detail": "Invalid ticket."})


@web.get("/")
def home():
    """The ticket form. This does not call a model or open the index."""
    return FileResponse(_PAGE_PATH)


@web.get("/tickets")
def tickets():
    """The synthetic tickets for the form. This does not call a model."""
    return ticket_choices()


@web.get("/health")
def health():
    """The process is up. This does not call a model or open the index."""
    return {"status": "ok"}


@web.get("/ready")
def ready():
    """Settings, masking, and a populated index. This does not classify or draft."""
    if readiness():
        return {"status": "ready"}
    return JSONResponse(status_code=503, content={"status": "unavailable"})


def _sse(event, payload):
    """One progress event. The payload is a stage name or the public result."""
    return f"event: {event}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"


def _stream_ticket(ticket_id, text):
    """Run one ticket and yield each stage as it starts."""
    yield _sse("stage", {"stage": "initiate"})
    events = queue.Queue()
    holder = {}

    def work():
        token = tools.bind_stage_report(events.put)
        try:
            holder["record"] = run_ticket({"id": ticket_id, "text": text})
        except Exception:
            holder["failed"] = True
        finally:
            tools.reset_stage_report(token)
            events.put(None)

    threading.Thread(target=work, daemon=True).start()
    while True:
        stage = events.get()
        if stage is None:
            break
        yield _sse("stage", {"stage": stage})
    if holder.get("failed") or "record" not in holder:
        yield _sse("error", {"detail": "The ticket was not triaged."})
        return
    yield _sse("result", api_result(holder["record"]))


@web.get("/auth")
def auth_check(credentials: HTTPAuthorizationCredentials | None = Depends(_bearer)):
    """Check the app token. This does not call a model or open the index."""
    if not _authorized(credentials):
        return JSONResponse(status_code=401, content={"detail": "Not authenticated."})
    return {"status": "ok"}


@web.post("/triage")
def triage(
    ticket: TicketRequest,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
):
    """Run one ticket. Tracing stays off, and the body is not written to a log."""
    _disable_automatic_tracing()
    if not _authorized(credentials):
        return JSONResponse(status_code=401, content={"detail": "Not authenticated."})
    record = run_ticket({"id": ticket.id, "text": ticket.text})
    return api_result(record)


@web.post("/triage/stream")
def triage_stream(
    ticket: TicketRequest,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
):
    """Same ticket run as /triage, with a stage event before the public result."""
    _disable_automatic_tracing()
    if not _authorized(credentials):
        return JSONResponse(status_code=401, content={"detail": "Not authenticated."})
    return StreamingResponse(
        _stream_ticket(ticket.id, ticket.text),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def main(argv=None):
    """Print a public result for each selected ticket."""
    parser = argparse.ArgumentParser(description="Triage tickets from kb/tickets.json.")
    parser.add_argument("--ticket-id", default=None, help="Run one ticket id. Omit to run every ticket.")
    parser.add_argument("--tickets", default=str(_TICKETS_PATH), help="Path to the ticket JSON file.")
    args = parser.parse_args(argv)
    chosen = select_tickets(load_tickets(args.tickets), args.ticket_id)
    if args.ticket_id is not None and not chosen:
        print("No ticket with that id.")
        return 1
    records = run_batch(chosen)
    for record in records:
        print(json.dumps(public_result(record), indent=2))
        summary = (record.get("evaluation") or {}).get("error_summary")
        if summary:
            print(summary)
    print(cost.format_summary(cost.summarize(records)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
