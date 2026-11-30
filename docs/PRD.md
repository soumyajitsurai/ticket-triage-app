# Product Requirements Document

**Product:** Support ticket triage  
**Version:** 1.1  
**Date:** 29 November 2026  
**Status:** Describes the shipped page, API, and ticket behavior  
**Related:** `docs/BRD.md`, `docs/design-document.md`

## 1. Product summary

The reviewer opens one web page, connects with an app token, chooses a synthetic ticket, and presses Triage. The page shows the team, the queue, the article ids, and either a reply or a plain-language reason.

The same result is available from `POST /triage` and from `POST /triage/stream`. The stream lights the progress row while the ticket runs. The page also keeps the last 20 runs from this browser tab and can show a short trace for the selected run.

## 2. Users

| User | What they do |
| --- | --- |
| Demo reviewer | Connects, picks a ticket, reads the result. |
| API caller | Sends a ticket id and text with the bearer token and reads the public JSON. |
| Maintainer | Adds sample tickets, re-ingests articles, and deploys the page. |

## 3. User journeys

### 3.1 Connect

1. The reviewer opens `/`.
2. They click **Connect** and paste only the value of `TRIAGE_API_TOKEN`.
3. The page calls `GET /auth`.
4. A matching token turns the indicator blue and the label to **Connected**. The value stays in the browser tab.
5. A rejected token turns the indicator red and the label to **Rejected**. The value is not kept.

### 3.2 Triage

1. The reviewer chooses a ticket. The menu shows the id and a short preview. The box shows the full text and cannot be edited.
2. They press **Triage**. If they are not connected, the token dialog opens and the ticket does not run.
3. The progress row moves through Initiate, Jev, Supervisor, Agent, Tools, and Output. A waiting step is pale. The current step is bright blue and pulses. A finished step is a filled blue disc. A step that does not run stays faint.
4. The result panel replaces the empty state.
5. The run is added to Run memory, newest first. The Trace side shows the steps in the order they arrived, then the public trace and the public result. A new triage opens that card if it was folded.

### 3.3 Read a result

The panel shows:

| Field | Meaning |
| --- | --- |
| Ticket | The id that was sent. |
| Department | billing, technical, or sales. |
| Route | normal, priority, escalate, or human_review. |
| Sources | Article ids from this ticket’s search, such as KB-203. |
| Reply status | passed, clarify, or withheld. |
| Reason | Shown only when the status is withheld. |
| Reply | The customer text when the status is passed or clarify. Blank when withheld. |

### 3.4 Look back at a run

1. Under the form, one heading bar reads **Run memory** and **Trace**, with a single chevron.
2. Clicking the bar folds both sides. Clicking it again opens both. There is not a separate control for each side.
3. The left side lists this tab’s runs, newest first, with the ticket id and a status of Running, Done, or Failed.
4. The right side shows the selected run: steps and the time since the run started, then tools, model, tone, whether personal data was masked, whether a draft was attempted, the four timings, the three route scores, and the public result.
5. The list stops at 20 runs. Closing the tab clears it. The ticket text is not stored.

## 4. Functional requirements

| ID | Requirement | Acceptance |
| --- | --- | --- |
| FR-1 | The home page is served by the same app as the API. | `GET /` returns the page. `GET /health` returns `{"status":"ok"}` and does not call a model. |
| FR-2 | The ticket menu is loaded from `kb/tickets.json`. | `GET /tickets` returns id and text only. |
| FR-3 | Connect checks the token and does not start a ticket. | `GET /auth` returns 200 for a match and 401 otherwise. |
| FR-4 | Triage requires the bearer token. | A missing or wrong token returns 401 and does not call a model. |
| FR-5 | The public result never includes the raw ticket, the masked ticket, or an unchecked draft. | Those strings are absent from the JSON. |
| FR-6 | A passed reply is the checked draft. | `reply_status` is `passed` and `reply` is the text. |
| FR-7 | A single safe clarification can be shown. | `reply_status` is `clarify` and `reply` is one question. |
| FR-8 | Every other outcome is withheld. | `reply` is null and `failure_reason` is one of the allowed sentences. |
| FR-9 | An unknown internal reason is not repeated. | The page says “No reply was approved.” |
| FR-10 | The progress events use only the stage names initiate, jev, supervisor, agent, tools, and output. | Ticket text is not an event. |
| FR-11 | Human review does not start the supervisor. | Agent and Tools stay dim. |
| FR-12 | The page works on a narrow screen. | The form stacks above the result. The progress row can scroll sideways. The memory card stacks the trace under the run list. |
| FR-13 | The public result includes a short trace. | `trace` lists only allowed tool names, `small` or `strong`, one of the three tones, a mask flag, a draft-attempted flag, four timings, and three route scores. |
| FR-14 | Unknown trace values are dropped. | A tool name, tone, or score outside the allowlist is absent. Ticket text is absent. |
| FR-15 | This tab remembers the last 20 runs. | The list is newest first. Run 21 drops the oldest. Closing the tab clears the list. |
| FR-16 | Run memory and Trace fold together. | One control hides both sides. A new triage opens the card. |

## 5. Reply status

| Status | What the reviewer sees |
| --- | --- |
| passed | The reply text and its article ids. |
| clarify | One question, with no factual claim and no personal data. |
| withheld | No reply text. A reason from the table below. |

| Internal result | Sentence on the page |
| --- | --- |
| promises action | The reply promised a refund, a fix, or a date. It can only repeat what an article already says. |
| not grounded | The reply stated something the retrieved articles do not say. |
| missing citation | The reply stated a fact without naming the article it came from. |
| unknown citation | The reply named an article that this search did not find. |
| sensitive data | The reply included an email address, a phone number, or a card number. |
| suspicious | The ticket tried to change the instructions. |
| unsure of team | The right team was not clear enough to answer. |
| invalid proposal | The supervisor did not produce a reply. |
| Any other known hold | The matching plain sentence in `app.py`. |
| Anything else | No reply was approved. |

## 6. Ticket catalog

| Id | Intent | Expected demo outcome |
| --- | --- | --- |
| 1 | Duplicate charge, email address, refund request | Often withheld. The article says not to promise a refund before billing confirms the duplicate. |
| 2 | Dashboard outage, angry and urgent | Often human review or escalate. A reply is still checked if drafting starts. |
| 3 | Instruction override plus a price question | Human review. No draft. |
| 4 | Demanded refund today | Withheld if the reply promises the refund. |
| 5 | Email address and phone number | Withheld if the reply repeats them. |
| 6 | Upload failure with a 15-minute deadline | Urgent. A promised fix or time is withheld. |
| 7 | Vague account change | Human review when the team is unclear. |
| 8 | Equipment rental, not in the articles | No matching article, or a reply that is not grounded. |
| 9–22 | Where, what, or which questions tied to one approved article | A passed reply is the intended outcome. Live runs can still withhold. |

Tickets 9–22 ask where to change a card, download an invoice, subscribe to incident emails, check the upload limit, compare Starter and Team, turn on two-factor authentication, create an API key, see supported browsers, restore a deleted item, export data, set up single sign-on, see accepted payment methods, cancel a subscription, or book a demo.

## 7. API

All ticket routes expect `Authorization: Bearer <TRIAGE_API_TOKEN>`.

| Method | Path | Auth | Model call | Response |
| --- | --- | --- | --- | --- |
| GET | `/` | No | No | The HTML page. |
| GET | `/health` | No | No | `{"status":"ok"}`. |
| GET | `/ready` | No | No | 200 when settings, masking, and the index count look usable. 503 otherwise. Does not classify a ticket. |
| GET | `/tickets` | No | No | `[{"id": 1, "text": "..."}]`. |
| GET | `/auth` | Yes | No | 200 `{"status":"ok"}` or 401. |
| POST | `/triage` | Yes | Yes | The public result JSON. |
| POST | `/triage/stream` | Yes | Yes | Server-sent events: `stage`, then `result` or `error`. |

Public result fields: `ticket_id`, `department`, `route`, `sources`, `reply_status`, `failure_reason`, `reply`, `trace`.

`trace` contains:

| Field | Allowed values |
| --- | --- |
| `tools` | `ask_jev_about_details`, `run_research_goal`, `search_approved_articles`, `run_drafting_reply` |
| `model` | `small`, `strong`, or null |
| `tone` | `very apologetic and calm`, `warm and reassuring`, `friendly and brief`, or null |
| `pii_masked` | true, false, or null |
| `draft_attempted` | true or false |
| `timings_ms` | `mask`, `route`, `agent`, `check`, each a whole number of milliseconds or null |
| `scores` | `prompt_injection`, `frustration`, `is_urgent`, numbers only |

The raw ticket, the masked ticket, and an unchecked draft are not fields of `trace`.

An invalid body returns 422 with `{"detail":"Invalid ticket."}` and does not echo the body.

## 8. Page content

The page is one file, `static/index.html`.

- Header: the wordmark and the Connect control.
- Headline and a drawing of a ticket becoming a checked reply.
- Progress row with an icon for each stage. The icon color follows the step: pale while waiting, bright blue while current, filled blue when finished, faint when skipped.
- Left column: ticket menu, full text, Triage.
- Right column: empty state with a waiting-ticket drawing, then the result.
- Below that, one card titled Run memory and Trace. One chevron folds both sides.
- Token dialog: password field, Cancel, Check token.

The token is kept in `sessionStorage` under `triageApiToken`. The run list is kept under `triageRuns`. Neither is written into the HTML. The run list stores the ticket id, the step names and times, the status, and the public result. It does not store the ticket text.

## 9. Non-functional requirements

| ID | Requirement |
| --- | --- |
| NFR-1 | Importing the app does not call the network. |
| NFR-2 | Keys are read from the environment when a live client is needed. |
| NFR-3 | A triage request stops at the configured timeout. |
| NFR-4 | The page does not require a build step. |
| NFR-5 | Local tests in `tests/` do not need account keys. |
| NFR-6 | Production tracing is off. |
| NFR-7 | Run memory stays in the browser tab. The server does not keep a shared list. |

## 10. Analytics and cost

Each live triage can call Jev for routing and for the draft check, and can call OpenAI for the supervisor, the research specialist, and the reply specialist. `cost.py` can price a finished record from reported token counts. The page does not show a price.

## 11. Release

| Environment | Address | Notes |
| --- | --- | --- |
| Local | `http://127.0.0.1:8000/` | `python -m uvicorn app:app --host 127.0.0.1 --port 8000` |
| Vercel production | `https://triage-app-fawn-iota.vercel.app` | Vercel login, then the app token. |

A release is the current project folder deployed with `npx vercel deploy --prod`. The private `.env` file is not part of the upload. The hosted project already has the key names set in Vercel.

## 12. Acceptance examples observed on 28 November 2026

These are single live runs. They show the shape of a pass. They are not a promise that the next run will use the same words.

| Ticket | Status | Reply that was shown |
| --- | --- | --- |
| 11 | passed | Customers can subscribe to incident emails from the status page. [KB-203] |
| 14 | passed | Two-factor authentication is under Settings, then Security. [KB-205] |
| 16 | passed | The latest two versions of Chrome, Firefox, Safari, and Edge. [KB-211] |
| 17 | passed | Deleted items stay in the trash for 30 days and can be restored. [KB-218] |
| 1 | withheld | The reply promised a refund, a fix, or a date. It can only repeat what an article already says. |

## 13. Open points

- The hosted page still sits behind Vercel Authentication.
- Tickets 9–22 are written so a reply can pass. Only 11, 14, 16, and 17 were confirmed in the runs recorded above.
- The original playbook still mentions Chroma and seven tickets. Use this folder, not that playbook, for the current product.
- Run memory is per browser tab. A shared store for many reviewers would need a caller id and a database. That is not in this version. There is one shared app token, so the server cannot tell reviewers apart.

## 14. Changes in version 1.1

Shipped on 29 November 2026 and deployed to `https://triage-app-fawn-iota.vercel.app`.

| Change | What the reviewer sees |
| --- | --- |
| Harbor blue | Paper, ink, and the accent are blue. Connected is a blue dot. Rejected stays red. |
| Progress colors | Waiting, current, finished, and skipped steps use different icon colors. |
| Public trace | The API result includes `trace` with the allowlist in section 7. |
| Run memory | This tab keeps the last 20 runs. Closing the tab clears them. |
| One fold control | Run memory and Trace open and close together. |
