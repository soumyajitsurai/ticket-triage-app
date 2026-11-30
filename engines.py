"""Build the live model clients used by triage.

Importing this file does not read .env and does not contact a model.
A client is built only when one of the functions below is called.
"""

import os
from pathlib import Path

from dotenv import load_dotenv
from langchain_core.decisions import Choice
from langchain_openai import ChatOpenAI, OpenAIEmbeddings
from langchain_typesafe import TypeSafeClassifier

import config


# The private .env file sits next to this file, at the project root.
_ENV_PATH = Path(__file__).resolve().parent / ".env"


def _load_env():
    # Read the key file only when a live client is requested.
    # override=False keeps a key that the environment already has.
    load_dotenv(_ENV_PATH, override=False)


def _require_key(name):
    # Check that a key is present. The message names the variable, never the key.
    value = os.getenv(name)
    if value is None or not str(value).strip():
        raise config.SetupError(
            f"Set {name} in the private .env file at the project root "
            "before using a live client."
        )


def _require_model_name(model, setting_name):
    if config._model_name_missing(model):
        raise config.SetupError(
            f"Set {setting_name} in the private .env file or in config.py "
            "to the exact OpenAI model id before using a live client."
        )


def resolve_chat_model(tier):
    """Return the small or strong model id after the private .env file is read.

    config.py records the names when it is imported. A name typed only in .env
    is invisible until this function reads the file.
    """
    _load_env()
    if tier == "strong":
        current = config.CHAT_MODEL_STRONG
        env_name = "CHAT_MODEL_STRONG"
    else:
        current = config.CHAT_MODEL_SMALL
        env_name = "CHAT_MODEL_SMALL"
    if not config._model_name_missing(current):
        return current
    return os.getenv(env_name)


def jev():
    """Build the TypeSafe Jev classifier. Building it does not send a request."""
    _load_env()
    _require_key("TYPESAFE_API_KEY")
    return TypeSafeClassifier(model="jev-latest", timeout=config.REQUEST_TIMEOUT_SECONDS)


def chat(model, completion_limit, max_retries=None):
    """Build an OpenAI chat model. Building it does not send a request.

    The completion cap uses max_completion_tokens, the limit this ChatOpenAI
    version sends to the API. Pass max_retries=0 when every attempt must be
    one the caller can count.
    """
    _load_env()
    _require_key("OPENAI_API_KEY")
    _require_model_name(model, "the chat model")
    if isinstance(completion_limit, bool) or not isinstance(completion_limit, int) or completion_limit <= 0:
        raise config.SetupError(
            "Set the completion limit to a positive whole number "
            "before creating a live chat client."
        )
    settings = {
        "model": model,
        "temperature": 0,
        "max_completion_tokens": completion_limit,
        "request_timeout": config.REQUEST_TIMEOUT_SECONDS,
    }
    if max_retries is not None:
        settings["max_retries"] = max_retries
    return ChatOpenAI(**settings)


def embeddings():
    """Build the OpenAI embedding model used when drafting needs a search."""
    _load_env()
    _require_key("OPENAI_API_KEY")
    _require_model_name(config.EMBED_MODEL, "EMBED_MODEL")
    return OpenAIEmbeddings(model=config.EMBED_MODEL)


def validate_drafting():
    """Build the draft and validator chat models after the OpenAI key is present.

    The embedding model is built here too. None of these constructors start a request.
    """
    _load_env()
    _require_key("OPENAI_API_KEY")
    config.require_draft_settings()
    draft = chat(config.DRAFT_MODEL, config.MAX_REPLY_TOKENS)
    validator = chat(config.VALIDATOR_MODEL, config.VALIDATOR_MAX_TOKENS)
    vectors = embeddings()
    return {"draft": draft, "validator": validator, "embeddings": vectors}


def _department_question():
    # Billing, sales, and technical are the three optional team labels.
    return Choice(
        instructions="Which team should handle this request?",
        criteria={
            "billing": "Payment, invoice, or subscription issues.",
            "sales": "Pricing or purchasing questions.",
            "technical": "Product bugs or integration failures.",
        },
    )


def jev_self_check():
    """Send one synthetic ticket to Jev and print the department and confidence."""
    if not config.LANGSMITH_TRACING:
        os.environ["LANGSMITH_TRACING"] = "false"
    classifier = jev()
    response = classifier.invoke(
        {
            "state": "I was charged twice for my subscription.",
            "questions": {"department": _department_question()},
        }
    )
    department = response.choices["department"]
    print(department.choice)
    print(department.confidence)


if __name__ == "__main__":
    jev_self_check()
