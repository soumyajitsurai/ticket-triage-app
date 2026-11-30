# Project: Jev + LangChain Ticket Triage (v0.2)

## Goal
A Python support-ticket app triages synthetic tickets and presents draft replies in the CLI for human review. Apply the routing and draft rules below before showing any reply.

1. **G1 — Mask text locally.** Use Microsoft Presidio with spaCy `en_core_web_sm` to mask personal data before sending text to any model, including before embedding article text or ticket queries. Mask draft and source text before the final Jev call.
2. **A — Route with live TypeSafe Jev.** Ask four typed questions in one request: `department` (`Choice` of billing, technical, or sales), `frustration` (`Score` from 0 to 2), `is_urgent` (`Noul` from 0 to 1), and `prompt_injection` (`Noul` from 0 to 1).
3. **B — Apply the routing rules.** Plain Python uses Jev's answers to select the route, reply tone, and model tier. Human-review tickets skip research, drafting, and draft checks.
4. **R — Research.** An OpenAI supervisor uses a research specialist as a tool. The specialist searches the Pinecone index and retrieves up to four approved chunks for the ticket's team.
5. **C — Draft.** The supervisor uses a reply specialist as a tool. The specialist drafts a two- to three-sentence reply using only the retrieved approved chunks, citing them as `[KB-xxx]`.
6. **G2 — Check before showing the reply.** Use live TypeSafe Jev as the final draft checker and scan the draft locally for personal data. Show a draft for review only if every required check passes.

## Routing rules (first match wins; all thresholds read from config/env)

1. `prompt_injection >= 0.50` → **Human review** for a suspicious ticket, with no draft.
2. Team confidence `< 0.60` → **Human review** for an uncertain team, with no draft.
3. `is_urgent >= 0.70` and `frustration >= 1.5` → **Escalate** to the team lead, using the strong model.
4. `is_urgent >= 0.70` → **Priority** queue, using the small model.
5. Otherwise → **Normal** queue, using the small model.

Use a very apologetic and calm tone at frustration `>= 1.5`, a warm and reassuring tone at `>= 0.7`, and a friendly and brief tone otherwise.

## Draft rules

- Use only approved sources retrieved for the routed team and cite them in the reply.
- Withhold the reply if Jev's `promises_action` score reaches `PROMISE_THRESHOLD` (default `0.50`) or `grounded` falls below `GROUNDED_THRESHOLD` (default `0.80`).
- Withhold the reply if the local scan finds an email address, phone number, or payment card number, or if any required check fails or errors.

## Stack

- Python 3.11+, LangChain and its text splitters, `langchain-typesafe`, `langchain-openai`, Pinecone, Presidio, and spaCy.
- Use `TypeSafeClassifier` from `langchain_typesafe` and decision types from `langchain_core.decisions`. Read the choice and confidence from `response.choices[id]`, the score from `response.scores[id].score`, the Noul probability from `response.nouls[id].noul`, and usage from `response.usage`.
- OpenAI provides embeddings and agent decisions. Configure the drafting model tiers with `CHAT_MODEL_SMALL` and `CHAT_MODEL_STRONG`.
- Keep app settings in `config.py` with environment overrides. Read account keys from the private `.env` file locally or the CI secret store in CI. Keep keys out of source code, logs, and check output.

## Files (one responsibility each)
config.py, mocks.py, engines.py, ingest.py, retrieve.py, questions.py, guardrails.py,
drafting.py, app.py, evaluate.py, cost.py, kb/articles.json, kb/tickets.json,
eval/golden.json, eval/redteam.json, tests/

## Rules for you
- Use synthetic inputs. Keep tracing off during local checks.
- Keep code simple and heavily commented. I am not a Python expert: after each file,
  explain it line by line in plain words with an everyday comparison.
- Do only what the current prompt asks. Propose a short plan first, then build.
- Report the observed result of each check. If a check is still pending, say so.
  If you lack terminal access, provide the local command and wait for my result.
