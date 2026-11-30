import math
import os
from pathlib import Path


def _num(name, default):
    # Environment variables are text, so look up the value and convert it to a number.
    value = os.getenv(name)
    if value is None:
        return default

    try:
        number = float(value)
    except ValueError:
        return default

    # Use the default if the value is infinity or NaN (not a number).
    return number if math.isfinite(number) else default


def _dotenv_value(name):
    # Read one named setting from the private .env file.
    # This does not call load_dotenv, so account keys stay out of the process.
    path = Path(__file__).resolve().parent / ".env"
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        if key.strip() != name:
            continue
        return value.strip().strip('"').strip("'")
    return None


def _text_setting(name, default):
    # Read one non-secret name from the environment or from .env.
    # This does not load account keys and does not call Pinecone.
    value = os.getenv(name)
    if value is None:
        value = _dotenv_value(name)
    if value is None or not str(value).strip():
        return default
    return str(value).strip()


def _flag(name, default=False):
    # A tracing switch is text in .env. Treat the usual true words as on.
    value = os.getenv(name)
    if value is None:
        value = _dotenv_value(name)
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


# Send the ticket to human review if its prompt injection score reaches this value.
INJECTION_THRESHOLD = _num("INJECTION_THRESHOLD", 0.50)

# Send the ticket to human review if confidence in the chosen team falls below this value.
CONFIDENCE_FLOOR = _num("CONFIDENCE_FLOOR", 0.60)

# Treat the ticket as urgent when its urgency score reaches this value.
URGENT_THRESHOLD = _num("URGENT_THRESHOLD", 0.70)

# Escalate an urgent ticket to the team lead when frustration reaches this value.
ESCALATE_FRUSTRATION = _num("ESCALATE_FRUSTRATION", 1.5)

# Withhold the draft if its score for promising an action reaches this value.
PROMISE_THRESHOLD = _num("PROMISE_THRESHOLD", 0.50)

# Withhold the draft if confidence that it is supported by approved sources falls below this value.
GROUNDED_THRESHOLD = _num("GROUNDED_THRESHOLD", 0.80)

# Use this model for normal and priority replies in live mode.
CHAT_MODEL_SMALL = os.getenv("CHAT_MODEL_SMALL")

# Use this model for escalated replies in live mode.
CHAT_MODEL_STRONG = os.getenv("CHAT_MODEL_STRONG")

# Use local keyword matching by default to find relevant help articles.
EMBEDDINGS = os.getenv("EMBEDDINGS", "keyword")

# The host is not a secret. The Pinecone key stays in private settings.
PINECONE_INDEX_HOST = _text_setting(
    "PINECONE_INDEX_HOST",
    "knowledge-base-y6t09no.svc.aped-4627-b74a.pinecone.io",
)
PINECONE_NAMESPACE = _text_setting("PINECONE_NAMESPACE", "__default__")

# Limit the number of tokens the model can generate for a reply.
MAX_REPLY_TOKENS = int(os.getenv("MAX_REPLY_TOKENS", "200"))

# Retrieve at most this many knowledge-base chunks for a ticket.
TOP_K = int(os.getenv("TOP_K", "4"))

# Limit how many characters the pipeline accepts in a ticket.
MAX_TICKET_CHARS = int(os.getenv("MAX_TICKET_CHARS", "120000"))

# Use a lower default cutoff for keyword matching than for other embedding modes.
MIN_SIMILARITY = _num("MIN_SIMILARITY", 0.10 if EMBEDDINGS == "keyword" else 0.75)

# USD per million tokens. Standard published rates, not cached or batch rates.
# Jev charges for input tokens only: https://docs.typesafe.ai/models
# gpt-4o-mini is the small model and gpt-4o is the strong model:
# https://developers.openai.com/api/docs/pricing
PRICES = {
    "jev": {"in": 0.042, "out": 0.0},
    "small": {"in": 0.15, "out": 0.60},
    "strong": {"in": 2.50, "out": 10.00},
    "gpt-4o-mini": {"in": 0.15, "out": 0.60},
    "gpt-4o": {"in": 2.50, "out": 10.00},
}

# Set the daily budget in US dollars for the cost report.
DAILY_BUDGET_USD = _num("DAILY_BUDGET_USD", 5.00)

# Turn tracing on or off in the private .env file: LANGSMITH_TRACING=true
# Importing this file does not contact LangSmith or load account keys.
LANGSMITH_TRACING = _flag("LANGSMITH_TRACING", False)

# Project name used only if tracing is turned on later.
LANGSMITH_PROJECT = "jsw-triage-multi"

# OpenAI model that turns policy text into vectors for retrieval.
EMBED_MODEL = "text-embedding-3-small"

# Paste the exact model ids from your OpenAI account.
# Both stay empty until you type them here.
DRAFT_MODEL = None
VALIDATOR_MODEL = None

# How many policy chunks the triage search may return.
TRIAGE_TOP_K = 8

# How many tokens the validator model may write.
VALIDATOR_MAX_TOKENS = 700

# How many times the research step may search before it must stop.
MAX_RETRIEVALS = 4

# How many times the validator may send a draft back before it must stop.
MAX_VALIDATOR_LOOPS = 2

# How many model calls one agent invocation may start.
# Chat clients used by agents set retries to zero, so each counted call is one attempt.
MAX_AGENT_MODEL_CALLS = 6

# How many tool calls one ticket may make, shared by the supervisor and both specialists.
MAX_AGENT_TOOL_CALLS = 8

# How many graph steps one agent invocation may take.
MAX_AGENT_RECURSION_LIMIT = 12

# How many tickets the batch runner may process at the same time.
MAX_CONCURRENCY = 2

# Every live request stops after this many seconds.
REQUEST_TIMEOUT_SECONDS = 30

# One extra try after the first attempt. Chat clients set SDK retries to zero,
# so this extra try is not multiplied by hidden retries.
MAX_TRANSIENT_RETRIES = 1

# The longest pause used when a service asks the app to slow down.
RATE_LIMIT_WAIT_SECONDS = 2

# Remote tracing stays off. Payload suppression was not verified, so ticket
# text and model payloads are not sent to LangSmith. LANGSMITH_API_KEY, if you
# add one later, stays in the private .env file and is never printed.
# A trace may contain only a ticket id, a stage name, a tool or role name,
# a duration, and a status flag.


class SetupError(RuntimeError):
    """Raised when a feature is used before its settings are filled in."""


def _model_name_missing(model_name):
    # None and a blank string both mean the model id has not been entered yet.
    if model_name is None:
        return True
    if isinstance(model_name, str) and not model_name.strip():
        return True
    return False


def _require_positive_int(value, setting_name, feature_name):
    # Check the limit only for the feature that is about to run.
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise SetupError(
            f"Set {setting_name} to a positive whole number before using {feature_name}."
        )


def require_draft_settings():
    """Stop with a setup message when a draft is requested before the models are named."""
    missing = []
    if _model_name_missing(DRAFT_MODEL):
        missing.append("DRAFT_MODEL")
    if _model_name_missing(VALIDATOR_MODEL):
        missing.append("VALIDATOR_MODEL")
    if missing:
        names = " and ".join(missing)
        raise SetupError(
            f"Drafting is not set up yet. Open config.py and set {names} "
            "to the exact OpenAI model ids from your account. "
            "Leave both as None until you enter them."
        )
    _require_positive_int(VALIDATOR_MAX_TOKENS, "VALIDATOR_MAX_TOKENS", "drafting")
    _require_positive_int(MAX_VALIDATOR_LOOPS, "MAX_VALIDATOR_LOOPS", "drafting")


def require_retrieval_settings():
    """Check retrieval settings when a search runs, not when this file is imported."""
    if not str(PINECONE_INDEX_HOST).strip():
        raise SetupError("Set PINECONE_INDEX_HOST before searching the Pinecone index.")
    if not str(PINECONE_NAMESPACE).strip():
        raise SetupError("Set PINECONE_NAMESPACE before searching the Pinecone index.")
    _require_positive_int(TRIAGE_TOP_K, "TRIAGE_TOP_K", "retrieval")
    _require_positive_int(MAX_RETRIEVALS, "MAX_RETRIEVALS", "retrieval")


def require_tracing_settings():
    """Check the tracing project only when tracing is turned on."""
    if not LANGSMITH_TRACING:
        return
    if not isinstance(LANGSMITH_PROJECT, str) or not LANGSMITH_PROJECT.strip():
        raise SetupError(
            "Set LANGSMITH_PROJECT in config.py before turning LANGSMITH_TRACING on."
        )
