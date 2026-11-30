# Design Document

**Product:** Support ticket triage  
**Version:** 1.1  
**Date:** 29 November 2026  
**Status:** Describes the implementation in this repository  
**Related:** `docs/BRD.md`, `docs/PRD.md`

## 1. Design summary

One Python process masks the ticket, asks Jev for routing scores, applies the first matching rule, and, when the rule allows tools, runs an OpenAI supervisor. The supervisor can ask whether the ticket has enough detail, search approved articles, and request a draft. Python checks the draft before any caller can see it.

The web page is a static file served by that same process. It does not contain a second backend.

```text
Browser
  │  GET /  GET /tickets  GET /auth
  │  POST /triage/stream   Authorization: Bearer token
  ▼
FastAPI  (app.py)
  │  mask locally
  │  Jev route questions
  │  Python routing rules
  ▼
Supervisor  (agents.py)          only when the route uses tools
  ├─ ask_jev_about_details
  ├─ run_research_goal ──► research specialist ──► Pinecone search
  └─ run_drafting_reply ──► reply specialist
  ▼
Draft check  (guardrails.py, Jev)
  ▼
Public JSON  (no raw text, no unchecked draft, plus a short trace)
```

## 2. Runtime

| Piece | Choice |
| --- | --- |
| Language | Python 3.11 locally. Python 3.12 on Vercel, from `.python-version`. |
| Web | FastAPI and uvicorn. |
| Routing model | TypeSafe Jev through `langchain-typesafe`, model `jev-latest`. |
| Agent models | OpenAI. `gpt-4o-mini` for normal and priority. `gpt-4o` for escalate. |
| Masking | Presidio and spaCy `en_core_web_sm`, on the machine that runs the app. |
| Articles | Pinecone documents index `knowledge-base`. The app sends text. Pinecone embeds `chunk_text` with `llama-text-embed-v2`. |
| Page | One HTML file. No frontend build. |

Importing a module does not open the network. A live client is created only when a request asks for one.

## 3. Modules

| Module | Responsibility |
| --- | --- |
| `config.py` | Thresholds, limits, model name settings, Pinecone host and namespace. No network on import. |
| `guardrails.py` | Masking, reply scan, citation check, promise and grounding thresholds. |
| `questions.py` | The typed Jev questions for routing and for the draft check. |
| `engines.py` | Jev and OpenAI clients. Embeddings remain for draft validation only. Search does not call them. |
| `routing.py` | Turns Jev scores into a route. First match wins. |
| `pinecone_store.py` | Index connection, upsert, and search. |
| `ingest.py` | Reads approved articles and upserts chunks. |
| `retrieve.py` | Search, then the similarity cutoff. |
| `tools.py` | The desk for one ticket, search, the detail question, and stage names. |
| `agents.py` | Supervisor, research specialist, and reply specialist. |
| `app.py` | CLI, HTTP API, public result, and the failure sentences. |
| `evaluate.py` | Scores labeled tickets. |
| `cost.py` | Prices reported token counts. |
| `langsmith_lab.py` | Optional traces and dataset uploads. Ticket text stays off dataset examples. |
| `static/index.html` | The page. |
| `kb/articles.json` | Approved and draft articles. Draft articles are not searchable. |
| `kb/tickets.json` | The 22 tickets on the page. |
| `eval/golden.json`, `eval/redteam.json` | Labeled cases for evaluation. They are not the page menu. |

## 4. Ticket flow

1. `run_ticket` disables automatic tracing for the request.
2. Presidio masks the ticket. A masking failure returns a handoff and does not quote the ticket.
3. Jev is asked four questions in one call: department, frustration, urgency, and prompt injection.
4. `routing.route_scores` applies the thresholds from `config.py`.
5. If `use_tools` is false, or the queue is `human_review`, the function returns. The supervisor is not built.
6. Otherwise the supervisor runs. It may call the three tools in section 6.
7. A `review_draft` action is shown only after `_checked_draft` accepts the saved draft.
8. A `clarify` action is shown only after `clarify_reason` accepts the question.
9. `api_result` copies the public fields, one sentence from a fixed list when the reply is held, and a short trace from `_public_trace`.

Stage events are emitted from a queue so the HTTP stream can say which step has started. The names are `initiate`, `jev`, `supervisor`, `agent`, and `tools`. Unknown names are ignored. A callback error does not change the ticket.

`_public_trace` copies only an allowlist. Tool names must be one of `ask_jev_about_details`, `run_research_goal`, `search_approved_articles`, or `run_drafting_reply`. The model must be `small` or `strong`. The tone must be one of the three phrases from `routing.py`. `pii_masked` must be a boolean. `draft_attempted` is true only when the record says so. Timings are the non-negative whole milliseconds for `mask`, `route`, `agent`, and `check`. Scores are the finite numbers `prompt_injection`, `frustration`, and `is_urgent`. Booleans are rejected as scores. Anything else, including the raw text, the masked text, and an unchecked draft, is dropped.

## 5. Routing design

| Input | Type | Range |
| --- | --- | --- |
| department | Choice | billing, technical, sales |
| frustration | Score | 0 calm, 1 concerned, 2 very frustrated |
| is_urgent | Noul | 0 to 1 |
| prompt_injection | Noul | 0 to 1 |

| First match | Route | Model | Tools |
| --- | --- | --- | --- |
| Injection ≥ 0.50 | human_review, reason suspicious | none | no |
| Missing or invalid score, or unknown team | human_review, reason incomplete | none | no |
| Confidence < 0.60 | human_review, reason unsure of team | none | no |
| Urgency ≥ 0.70 and frustration ≥ 1.5 | escalate | strong | yes |
| Urgency ≥ 0.70 | priority | small | yes |
| Else | normal | small | yes |

Tone follows frustration: very apologetic at 1.5 or above, warm at 0.7 or above, otherwise friendly and brief. The tone is given to the supervisor as a decided fact.

## 6. Supervisor and tools

The supervisor is a LangChain agent with a structured final action: `review_draft`, `clarify`, or `human_review`. It cannot put the customer reply in that action. The reply lives only on the server-side desk after the draft check.

| Tool on the supervisor | What it calls |
| --- | --- |
| `ask_jev_about_details` | One fixed Jev question: does the masked ticket have enough detail? |
| `run_research_goal` | A new research agent. That agent’s only tool is `search_approved_articles`. |
| `run_drafting_reply` | A new reply agent with no tools. It must return text and source ids. |

`search_approved_articles` always filters by the team already on the desk and by approved articles. The model cannot change the team. Up to four chunks are kept. A later search replaces an older draft.

If the supervisor asks for `review_draft` but never calls the drafting tool, and passages are already saved, the app drafts once and then runs the same check. A question attached to `review_draft` is ignored. The shown text is the checked draft, not that question.

If the supervisor errors after a draft has already passed the check, that draft is kept. An unchecked draft is discarded.

The reply specialist is instructed to cite passages as `[KB-101]`, to avoid new facts, and not to promise a refund, a fix, or a completion time. A policy period copied from a passage is allowed. If the first draft misses a citation, is not grounded, or promises an action, the app asks for one more draft.

## 7. Draft check

Local checks run before Jev.

1. The reply must be non-empty text.
2. Presidio scans for an email, a phone number, or a card number.
3. Every `KB-` id in the reply must be in the passages saved for this ticket.
4. A reply that states a fact and cites nothing is held. Facts are detected by a number, a dollar sign, or words such as refund, charge, invoice, price, plan, or days.
5. Jev scores `promises_action` and `grounded` with tracing off.
6. Promise ≥ 0.50 or grounded < 0.80 holds the reply.

The promise question asks whether the reply promises that support will issue a refund, issue a credit, fix something, or finish by a stated time. A retention period copied from an article is not that promise.

The public sentence for a hold comes from `_FAILURE_REASONS` in `app.py`. The internal code is not shown when it is not in that map.

## 8. Article index

| Setting | Value |
| --- | --- |
| Index | `knowledge-base` |
| Host | `<index-host>.svc.<region>.pinecone.io`, stored in private settings |
| Namespace | `__default__` |
| Embedding | `llama-text-embed-v2`, 1024 dimensions, cosine, applied by Pinecone |
| Source file | `kb/articles.json` |
| Approved articles | Billing KB-101–KB-119, technical KB-201–KB-219, sales KB-301–KB-319. KB-120, KB-220, and KB-302 and KB-320 are drafts and are excluded. |

`ingest.py` chunks the approved articles and upserts them. Search converts a Pinecone score to a distance of `1 - score`. The minimum similarity is 0.10 because retrieval is keyword-style against Pinecone’s hosted embedding, not an OpenAI vector from this app.

Chroma is not a dependency. The app must not create a `chroma_db` folder.

## 9. Security design

| Control | Design |
| --- | --- |
| App token | `TRIAGE_API_TOKEN`, compared with `hmac.compare_digest` after a length check. Missing token fails closed. |
| Account keys | `.env` locally, Vercel environment in production. `load_dotenv` does not override variables that are already set. |
| Request body | A validation error returns a fixed message and does not echo the body. |
| Drafts | Withheld drafts are not stored on the desk and are not part of `api_result`. |
| Masking errors | The exception does not include the ticket or the reply. |
| Browser token | `sessionStorage` key `triageApiToken`. The Connect field strips a leading `Bearer `, a leading `TRIAGE_API_TOKEN=`, and surrounding quotes. |
| Run memory | `sessionStorage` key `triageRuns`, capped at 20, newest first. Each record stores the ticket id, step names and arrival times, status, and the public result. It does not store the ticket text. Closing the tab clears it. The server does not keep a copy. |
| Tracing | Forced off around ticket processing. A later explicit trace, when enabled, puts ticket text on the root run only. Child runs stay empty. Dataset uploads omit ticket text. |
| Production tracing | `LANGSMITH_TRACING=false` on Vercel. |

## 10. Interface design

The page uses the Harbor blue palette. Type is Manrope, DM Sans, and a Georgia italic for the second half of the headline.

| Token | Hex | Use |
| --- | --- | --- |
| Paper | `#f4f6f8` | Page background |
| Ink | `#1c3148` | Text and the primary button |
| Muted | `#6b7c8f` | Secondary text |
| Line | `#d7e0e8` | Borders |
| Accent | `#3e6f94` | The wordmark dot, links, and a finished progress disc |
| Pale | `#d5e4f0` | The current progress disc and soft fills |
| Connected | `#2a7ab5` | The Connect dot and the current progress stroke |
| Rejected | `#c44536` | The Connect dot and error text when the token or the reply is rejected |

| Region | Graphic |
| --- | --- |
| Headline | A ticket card, an arrow, and a dark reply card with a check. |
| Progress row | Line icons for the ticket, Jev, the supervisor, the agent, search, and the finished reply. |
| Empty result | A ticket sitting in a tray. |
| Run memory | One card under the form. The left side lists runs. The right side is the trace. |

The graphics are inline SVG. They are decorative and hidden from assistive technology where the nearby text already says the same thing. The progress icons remain inside the named list items, so the step names stay available.

Progress icon color follows the step:

| State | Disc | Stroke |
| --- | --- | --- |
| Waiting | Pale gray `#eef3f7` | Gray `#8fa0b3` |
| Current | Pale blue `#d5e4f0` | Blue `#2a7ab5`, with a small pulse |
| Finished | Accent `#3e6f94` | White |
| Skipped | None | Faint `#c5d0db` |

Connect uses a blue dot for accepted and a red dot for rejected.

The Run memory card has one button. Its label is “Run memory” and “Trace”, and one chevron sits at the end. `aria-expanded` is true while the body is visible. The class `is-collapsed` on the card hides `#memory-panels`. A new triage calls `setMemoryOpen(true)`, so a folded card opens when a run starts. Selecting an older run does not change the live progress row.

The browser records steps as the stream arrives. `output` is added when the result event arrives. It is not a server stage. A failed request is stored with status `failed` and no result body. The trace view prints steps in arrival order, then tools, model, tone, the mask flag, whether a draft was attempted, timings, scores, and the public result. Empty numbers are shown as a dash.

## 11. Deployment design

`.vercelignore` excludes `.venv`, `.env`, `.env.*`, `chroma_db`, caches, and `.git`.

Vercel detects FastAPI, uses Python 3.12, and installs `requirements.txt`. The production alias is `https://<project>.vercel.app`. Deployment protection is Vercel Authentication, so a public visitor sees a Vercel login before the app.

Hosted environment names, values stored only in Vercel:

`TYPESAFE_API_KEY`, `OPENAI_API_KEY`, `TRIAGE_API_TOKEN`, `PINECONE_API_KEY`, `PINECONE_INDEX_HOST`, `PINECONE_NAMESPACE`, `CHAT_MODEL_SMALL`, `CHAT_MODEL_STRONG`, `LANGSMITH_TRACING`.

`LANGSMITH_API_KEY` is not required for the hosted app while tracing is off.

## 12. Failure behavior

| Failure | Caller sees |
| --- | --- |
| Bad or missing token | 401, “Not authenticated.” The page turns the indicator red. |
| Masking failure | Withheld. Reason: the ticket could not be checked for personal information. |
| Routing call failed | Withheld. Reason: routing did not finish. |
| Supervisor did not produce a draft | Withheld. Reason: the supervisor did not produce a reply. |
| Draft promised an action | Withheld. Reason: the reply promised a refund, a fix, or a date. |
| Stream worker crashed | Event `error` with “The ticket was not triaged.” |

## 13. Decisions that differ from the original playbook

| Original playbook | This design |
| --- | --- |
| Local Chroma | Pinecone only. Chroma is uninstalled and must not be reintroduced. |
| OpenAI embeddings for search | Pinecone embeds the article text. This app does not send an OpenAI vector for search. |
| CLI only | FastAPI page, Connect control, progress row, run memory, and public JSON. |
| Seven sample tickets | 22 tickets. Eight are hard cases. Fourteen are written so a reply can pass. |
| A withheld reply with no explanation | `failure_reason` is a fixed sentence. |
| Draft check treats any time period as a promise | A policy period copied from an article is not a promise that support will finish by that time. |

## 14. Test design

`tests/` covers routing, guardrails, agents, the API, and the Pinecone helper with fakes. Those tests do not call Jev or OpenAI.

Live checks are separate: `python app.py --ticket-id <id>`, `python evaluate.py`, and a triage from the page. A live check is reported from the run that just finished. A document must not invent a score that was not measured.

`tests/test_api.py` asserts the public JSON, including an empty `trace` when the record has no extra fields, and asserts that a populated trace drops unknown tool names, a boolean score, a negative timing, the raw ticket, and an unchecked draft.

## 15. Changes in version 1.1

| Area | Version 1.0 | Version 1.1 |
| --- | --- | --- |
| Palette | Paper `#f7f6f1`, ink `#243e36`, green `#6f864e` | Harbor blue, listed in section 10 |
| Connect | Green dot | Blue dot `#2a7ab5`. Rejected stays red. |
| Progress icons | One color, with a pulse on the active step | Waiting, current, finished, and skipped each have their own disc and stroke |
| Public result | No `trace` field | `trace` from `_public_trace` |
| Run history | None | Last 20 runs in `sessionStorage` key `triageRuns` |
| Trace panel | None | One card with the run list and the selected trace |
| Fold control | None | One control folds Run memory and Trace together |

The production alias was updated on 29 November 2026. The URL did not change.
