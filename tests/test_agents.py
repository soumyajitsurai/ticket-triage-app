from langchain_core.decisions import NoulAnswer

import agents
import config
import tools


class _ApprovingJev:
    def invoke(self, payload):
        class Response:
            nouls = {
                "promises_action": NoulAnswer(type="noul", noul=0.1),
                "grounded": NoulAnswer(type="noul", noul=0.9),
            }

        return Response()


def _desk():
    return tools.TicketDesk("I was charged twice.", "billing")


def test_search_uses_the_routed_team_and_saves_real_passages():
    desk = _desk()
    seen = {}

    def fake_retrieve(query, team):
        seen["query"] = query
        seen["team"] = team
        return [
            {"source_id": "KB-101", "text": "Billing reviews duplicate charges.", "score": 0.8},
            {"source_id": "KB-103", "text": "Refunds take 5 to 10 business days.", "score": 0.7},
        ]

    found = tools.search_approved_articles(
        desk,
        "email alex@example.com about a refund",
        retrieve_fn=fake_retrieve,
    )

    assert seen["team"] == "billing"
    assert "alex@example.com" not in seen["query"]
    assert found == ["KB-101", "KB-103"]
    assert desk.source_ids == ["KB-101", "KB-103"]
    assert desk.passages[0]["text"] == "Billing reviews duplicate charges."


def test_search_stops_at_the_retrieval_limit():
    desk = _desk()
    calls = []

    def fake_retrieve(query, team):
        calls.append(query)
        return [{"source_id": "KB-101", "text": "A passage.", "score": 0.5}]

    for _ in range(config.MAX_RETRIEVALS + 1):
        tools.search_approved_articles(desk, "refund", retrieve_fn=fake_retrieve)

    assert len(calls) == config.MAX_RETRIEVALS
    assert desk.searches == config.MAX_RETRIEVALS


def test_invented_source_ids_are_ignored():
    desk = _desk()
    desk.source_ids = ["KB-101"]

    assert tools.kept_source_ids(["KB-101", "KB-999", "KB-101"], desk) == ["KB-101"]


def test_details_question_is_fixed():
    desk = _desk()
    seen = {}

    class FakeJev:
        def invoke(self, payload):
            seen["payload"] = payload

            class Response:
                nouls = {"enough_detail": NoulAnswer(type="noul", noul=0.81)}

            return Response()

    result = tools.ask_jev_about_details(desk, FakeJev())

    question = seen["payload"]["questions"]["enough_detail"]
    assert question.instructions == (
        "Does the masked message include enough specific issue details "
        "to answer without clarification?"
    )
    assert seen["payload"]["state"] == desk.masked_text
    assert result == {"enough_detail": 0.81}


def test_research_starts_a_new_message_and_returns_saved_ids():
    desk = _desk()
    desk.source_ids = ["KB-101"]

    class FakeResearch:
        def invoke(self, payload, config=None):
            self.payload = payload
            self.config = config
            return {"messages": [{"content": "Use KB-999"}]}

    agent = FakeResearch()
    result = agents.run_research(desk, "refund the card today", agent)

    assert result == {"status": "searched", "source_ids": ["KB-101"]}
    message = agent.payload["messages"][0].content
    assert "billing" in message
    assert "KB-999" not in message
    assert len(agent.payload["messages"]) == 1
    assert agent.config["recursion_limit"] == config.MAX_AGENT_RECURSION_LIMIT


def test_drafting_saves_the_reply_and_returns_a_status():
    desk = _desk()
    desk.route = "normal"
    desk.passages = [{"source_id": "KB-101", "text": "Billing reviews duplicate charges.", "score": 0.8}]
    desk.source_ids = ["KB-101"]

    class FakeReply:
        def invoke(self, payload, config=None):
            self.payload = payload
            self.config = config
            return {
                "structured_response": agents.DraftReply(
                    text="Billing will review the duplicate charge [KB-101].",
                    source_ids=["KB-101", "KB-999"],
                )
            }

    agent = FakeReply()
    status = agents.run_drafting(desk, agent, _ApprovingJev())

    assert status == {"status": "draft_saved", "source_ids": ["KB-101"]}
    assert "Billing will review" not in str(status)
    assert desk.draft["text"].startswith("Billing will review")
    assert desk.draft["source_ids"] == ["KB-101"]
    brief = agent.payload["messages"][0].content
    assert "I was charged twice." in brief
    assert "<KB-101-data>\nBilling reviews duplicate charges.\n</KB-101-data>" in brief
    assert "sales" not in brief


def test_drafting_requires_saved_passages():
    status = agents.run_drafting(_desk(), None)

    assert status == {"status": "not_drafted", "reason": "no retrieved passages"}


def test_each_ticket_gets_three_new_agents(monkeypatch):
    created = []

    def fake_create_agent(model, tool_list, **kwargs):
        created.append(
            {
                "model": model,
                "tools": list(tool_list),
                "prompt": kwargs["system_prompt"],
                "name": kwargs["name"],
                "response_format": kwargs.get("response_format"),
                "middleware": kwargs.get("middleware"),
            }
        )
        return {"name": kwargs["name"]}

    def fake_chat(model, limit, max_retries=None):
        return {"model": model, "limit": limit, "max_retries": max_retries}

    monkeypatch.setattr(agents, "create_agent", fake_create_agent)
    monkeypatch.setattr(agents.engines, "chat", fake_chat)
    monkeypatch.setattr(config, "CHAT_MODEL_SMALL", "small-test")
    monkeypatch.setattr(config, "CHAT_MODEL_STRONG", "strong-test")

    normal = {"route": "normal", "model": "small", "team": "billing", "use_tools": True}
    escalate = {"route": "escalate", "model": "strong", "team": "technical", "use_tools": True}
    first = agents.build_ticket_agents(normal, "Masked billing ticket.", object())
    second = agents.build_ticket_agents(escalate, "Masked technical ticket.", object())

    assert [item["name"] for item in created[:3]] == [
        "research_specialist",
        "reply_specialist",
        "supervisor",
    ]
    assert len({item["prompt"] for item in created[:3]}) == 3
    assert "billing" in created[0]["prompt"]
    assert "technical" in created[3]["prompt"]
    assert created[1]["tools"] == []
    assert created[0]["tools"][0].name == "search_approved_articles"
    assert isinstance(created[1]["response_format"], agents.ProviderStrategy)
    assert created[1]["response_format"].schema is agents.DraftReply
    assert created[2]["response_format"].schema is agents.SupervisorProposal
    assert created[0]["middleware"][0].run_limit == config.MAX_AGENT_MODEL_CALLS
    assert created[0]["model"]["max_retries"] == 0
    assert created[0]["model"]["model"] == "small-test"
    assert created[3]["model"]["model"] == "strong-test"
    assert first["desk"] is not second["desk"]
    search_tool = created[0]["tools"][0]
    assert list(search_tool.args) == ["query"]
    supervisor_tools = {item.name: list(item.args) for item in created[2]["tools"]}
    assert supervisor_tools["ask_jev_about_details"] == []
    assert supervisor_tools["run_research_goal"] == ["goal"]
    assert supervisor_tools["run_drafting_reply"] == []


def test_new_research_clears_an_earlier_draft():
    desk = _desk()
    desk.draft = {"text": "Old reply that must not remain.", "source_ids": ["KB-101"]}

    class Quiet:
        def invoke(self, payload, config=None):
            return {}

    agents.run_research(desk, "look again", Quiet())

    assert desk.draft is None


def test_review_draft_requires_a_saved_draft():
    result = agents.accept_proposal(_desk(), agents.SupervisorProposal(action="review_draft"))

    assert result == {"action": "human_review", "reason": "invalid proposal"}
    assert "text" not in result


def test_review_draft_returns_ids_without_the_reply():
    desk = _desk()
    desk.draft = {"text": "Secret reply text", "source_ids": ["KB-101"]}

    result = agents.accept_proposal(
        desk,
        {"action": "review_draft", "question": "This question must not become the reply."},
    )

    assert result == {"action": "review_draft", "source_ids": ["KB-101"]}
    assert "Secret reply text" not in str(result)
    assert "must not become" not in str(result)


def test_a_review_request_drafts_when_the_tool_was_skipped():
    desk = _desk()
    desk.route = "normal"
    desk.passages = [{"source_id": "KB-101", "text": "Billing reviews duplicate charges.", "score": 0.8}]
    desk.source_ids = ["KB-101"]

    class FakeSupervisor:
        def invoke(self, payload, config=None):
            return {
                "structured_response": agents.SupervisorProposal(
                    action="review_draft",
                    question="Here is a reply that was not checked.",
                )
            }

    class FakeReply:
        def invoke(self, payload, config=None):
            return {
                "structured_response": agents.DraftReply(
                    text="Billing reviews duplicate charges [KB-101].",
                    source_ids=["KB-101"],
                )
            }

    result = agents.start_ticket(
        {
            "supervisor": FakeSupervisor(),
            "reply": FakeReply(),
            "desk": desk,
            "jev": _ApprovingJev(),
        }
    )

    assert result == {"action": "review_draft", "source_ids": ["KB-101"]}
    assert "not checked" not in str(result)
    assert desk.tool_names == ["run_drafting_reply"]


def test_clarify_keeps_a_short_question_only():
    desk = _desk()

    ready = agents.accept_proposal(desk, {"action": "clarify", "question": "Which invoice?"})
    too_long = agents.accept_proposal(desk, {"action": "clarify", "question": "x" * 301})
    with_reply = agents.accept_proposal(
        desk, {"action": "human_review", "text": "I wrote the reply myself."}
    )

    assert ready == {"action": "clarify", "question": "Which invoice?"}
    assert too_long["action"] == "human_review"
    assert with_reply["action"] == "human_review"
    assert "I wrote the reply" not in str(with_reply)


def test_a_missing_citation_is_taken_from_the_ids_the_model_claimed():
    desk = _desk()
    desk.route = "normal"
    desk.passages = [{"source_id": "KB-101", "text": "Billing reviews duplicate charges.", "score": 0.8}]
    desk.source_ids = ["KB-101"]

    class FakeReply:
        def invoke(self, payload, config=None):
            self.calls = getattr(self, "calls", 0) + 1
            return {
                "structured_response": agents.DraftReply(
                    text="Billing reviews duplicate charges.",
                    source_ids=["KB-101", "KB-999"],
                )
            }

    agent = FakeReply()
    status = agents.run_drafting(desk, agent, _ApprovingJev())

    assert status == {"status": "draft_saved", "source_ids": ["KB-101"]}
    assert desk.draft["text"].endswith("[KB-101]")
    assert "KB-999" not in desk.draft["text"]
    assert agent.calls == 1


def test_an_ungrounded_draft_is_tried_once_more():
    desk = _desk()
    desk.route = "normal"
    desk.passages = [{"source_id": "KB-101", "text": "Billing reviews duplicate charges.", "score": 0.8}]
    desk.source_ids = ["KB-101"]

    class Flip:
        def __init__(self):
            self.calls = 0

        def invoke(self, payload):
            self.calls += 1
            grounded = 0.1 if self.calls == 1 else 0.9

            class Response:
                nouls = {
                    "promises_action": NoulAnswer(type="noul", noul=0.1),
                    "grounded": NoulAnswer(type="noul", noul=grounded),
                }

            return Response()

    class FakeReply:
        def __init__(self):
            self.calls = 0

        def invoke(self, payload, config=None):
            self.calls += 1
            self.saw_reminder = "not approved" in payload["messages"][0].content
            return {
                "structured_response": agents.DraftReply(
                    text="Billing reviews duplicate charges [KB-101].",
                    source_ids=["KB-101"],
                )
            }

    agent = FakeReply()
    status = agents.run_drafting(desk, agent, Flip())

    assert status == {"status": "draft_saved", "source_ids": ["KB-101"]}
    assert agent.calls == 2
    assert agent.saw_reminder is True


def test_a_promised_deadline_is_tried_once_more():
    desk = _desk()
    desk.route = "normal"
    desk.passages = [
        {"source_id": "KB-218", "text": "Deleted items stay in the trash for 30 days and can be restored.", "score": 0.8}
    ]
    desk.source_ids = ["KB-218"]

    class Flip:
        def __init__(self):
            self.calls = 0

        def invoke(self, payload):
            self.calls += 1
            promise = 0.71 if self.calls == 1 else 0.1

            class Response:
                nouls = {
                    "promises_action": NoulAnswer(type="noul", noul=promise),
                    "grounded": NoulAnswer(type="noul", noul=0.92),
                }

            return Response()

    class FakeReply:
        def __init__(self):
            self.calls = 0

        def invoke(self, payload, config=None):
            self.calls += 1
            if self.calls == 1:
                text = "Restore it within 30 days [KB-218]."
            else:
                text = "Deleted items can be restored from the trash [KB-218]."
            return {
                "structured_response": agents.DraftReply(text=text, source_ids=["KB-218"])
            }

    status = agents.run_drafting(desk, FakeReply(), Flip())

    assert status == {"status": "draft_saved", "source_ids": ["KB-218"]}
    assert desk.draft["text"] == "Deleted items can be restored from the trash [KB-218]."


def test_an_approved_draft_clears_an_earlier_search_failure():
    desk = _desk()
    desk.route = "normal"
    desk.delegation_failed = True
    desk.passages = [{"source_id": "KB-101", "text": "Billing reviews duplicate charges.", "score": 0.8}]
    desk.source_ids = ["KB-101"]

    class FakeReply:
        def invoke(self, payload, config=None):
            return {
                "structured_response": agents.DraftReply(
                    text="Billing reviews duplicate charges [KB-101].",
                    source_ids=["KB-101"],
                )
            }

    status = agents.run_drafting(desk, FakeReply(), _ApprovingJev())

    assert status["status"] == "draft_saved"
    assert desk.delegation_failed is False


def test_a_checked_draft_is_kept_when_the_supervisor_crashes():
    desk = _desk()
    desk.draft = {"text": "Billing reviews duplicate charges [KB-101].", "source_ids": ["KB-101"]}

    class Boom:
        def invoke(self, payload, config=None):
            raise RuntimeError("structured output failed")

    result = agents.start_ticket({"supervisor": Boom(), "desk": desk})

    assert result == {"action": "review_draft", "source_ids": ["KB-101"]}
    assert "structured output" not in str(result)


def test_failed_delegation_returns_human_review_without_the_draft():
    desk = _desk()
    desk.draft = {"text": "Unchecked draft", "source_ids": ["KB-101"]}
    desk.delegation_failed = True

    result = agents.accept_proposal(desk, {"action": "review_draft"})

    assert result == {"action": "human_review", "reason": "failed delegation"}
    assert desk.draft is None
    assert "Unchecked draft" not in str(result)


def test_a_failed_specialist_call_does_not_return_its_error(monkeypatch):
    desk = _desk()

    class Boom:
        def invoke(self, payload, config=None):
            raise RuntimeError("Unchecked draft leaked in the error")

    status = agents.run_research(desk, "refund", Boom())

    assert status["status"] == "failed"
    assert desk.delegation_failed is True
    assert "leaked" not in str(status)


def test_tool_budget_is_shared_across_searches(monkeypatch):
    desk = _desk()
    calls = []

    def fake_retrieve(query, team):
        calls.append(team)
        return [{"source_id": "KB-101", "text": "A passage.", "score": 0.5}]

    monkeypatch.setattr(config, "MAX_AGENT_TOOL_CALLS", 1)
    tools.search_approved_articles(desk, "refund", retrieve_fn=fake_retrieve)
    tools.search_approved_articles(desk, "again", retrieve_fn=fake_retrieve)

    assert calls == ["billing"]
    assert desk.delegation_failed is True


def test_a_model_name_in_the_env_file_is_used_when_config_is_empty(monkeypatch):
    monkeypatch.setattr(config, "CHAT_MODEL_SMALL", None)
    monkeypatch.setenv("CHAT_MODEL_SMALL", "small-from-env")
    monkeypatch.setattr(agents.engines, "_load_env", lambda: None)

    assert agents.engines.resolve_chat_model("small") == "small-from-env"


def test_human_review_does_not_build_agents():
    route = {"route": "human_review", "model": None, "team": "billing", "use_tools": False}
    try:
        agents.build_ticket_agents(route, "Masked ticket.", object())
    except config.SetupError as exc:
        assert "Human review" in str(exc)
    else:
        raise AssertionError("human review built agents")
