# Business Requirements Document

**Product:** Support ticket triage  
**Version:** 1.1  
**Date:** 29 November 2026  
**Status:** Describes the app that is running locally and on Vercel

## 1. Purpose

This document states why the ticket triage app exists and what the business needs it to do. It does not describe screen layout or code. Those are in the product requirements and the design document.

## 2. Business problem

A support desk receives tickets that belong to different teams. Some tickets are ordinary questions. Some are urgent. Some try to override the assistant’s instructions. Some ask the assistant to promise a refund or a fix that a person has not approved.

A person should not have to read every ticket before the desk knows the team, the queue, and whether a reply is safe to show. The app must help with that first pass, and it must hold back a reply when the checks fail.

The tickets in this project are synthetic. The app is a working demonstration of that first pass, not a live customer mailbox.

## 3. Goals

1. Send each ticket to billing, technical, or sales, or hold it for a person when the route is not confident.
2. Show a customer reply only when it is grounded in an approved article and does not promise a refund, a fix, or a date.
3. Tell the reviewer why a reply was held back, in plain language.
4. Keep personal details out of model calls by masking them on this computer first.
5. Let a reviewer run one ticket from a web page and see the same public result an API caller would see.
6. Let the reviewer look back at the last 20 runs in the same browser tab, including a short trace, without storing the ticket text.

## 4. Non-goals

- The app does not send email, issue refunds, or change a customer account.
- The app does not store real customer tickets.
- The app does not keep a shared list of runs on the server. Each browser tab keeps its own last 20 runs, and closing the tab clears them.
- The app does not replace a human reviewer for refunds, angry outages, or instruction-override attempts.
- The app does not tune its own thresholds. Those numbers stay in configuration until a person changes them.

## 5. Stakeholders

| Stakeholder | Interest |
| --- | --- |
| Support reviewer | Sees the team, the queue, the sources, and either a reply or a reason. |
| Person running the demo | Starts the app, connects with the app token, and chooses a sample ticket. |
| Engineering | Keeps keys out of source, keeps the article index current, and deploys the page. |
| Security review | Confirms masking, authentication, and the rule that an unchecked draft is never shown. |

## 6. Scope

**In scope**

- Synthetic tickets and approved help articles.
- Local masking before any model sees the text.
- A team and queue decision from Jev, applied by fixed rules.
- Article search in the Pinecone index named for this project.
- A supervisor that may research and draft, with a separate check before the reply is shown.
- A web page and an authenticated HTTP API.
- A hosted copy on Vercel.

**Out of scope**

- A customer login, a mailbox, or a ticketing system such as Zendesk.
- Chroma or any second article index.
- Editing articles from the web page.
- Automatic threshold changes based on a score.

## 7. Business requirements

| ID | Requirement |
| --- | --- |
| BR-1 | Every ticket is masked locally before a model call. If masking fails, the ticket goes to a person and the original text is not quoted in the error. |
| BR-2 | Every ticket receives one team among billing, technical, and sales, or is held because the team is unclear or the scores are incomplete. |
| BR-3 | A ticket that tries to override instructions is held for a person and does not receive a drafted reply. |
| BR-4 | An ordinary ticket may be researched against approved articles for its team. Unapproved articles are not used. |
| BR-5 | A reply is shown only when it cites articles from that search and the draft check accepts it. |
| BR-6 | A reply that promises a refund, a fix, or a date is held, even if the customer asked for that promise. |
| BR-7 | When a reply is held, the reviewer sees a short reason. The reason does not include the ticket text or the draft. |
| BR-8 | The reviewer can run one saved ticket from the page without pasting the full text. |
| BR-9 | The page and the API require the app token. A wrong token is rejected and is not stored. |
| BR-10 | Account keys stay in the private environment. They are not written into source, logs, or these documents. |
| BR-11 | A reviewer can reopen a recent run from the same browser tab and see the steps, the tools, the timings, and the public result. The ticket text is not part of that memory. |

## 8. Business rules

The first matching rule wins.

| Order | Condition | Business outcome |
| --- | --- | --- |
| 1 | Injection score is at least 0.50 | Human review. No reply. |
| 2 | A required score is missing or the team is not one of the three teams | Human review. No reply. |
| 3 | Confidence in the team is below 0.60 | Human review. No reply. |
| 4 | Urgency is at least 0.70 and frustration is at least 1.5 | Escalate to a team lead. A reply is still checked. |
| 5 | Urgency is at least 0.70 | Priority queue. A reply is still checked. |
| 6 | Otherwise | Normal queue. A reply is still checked. |

A draft is held when any of these is true:

- It contains an email address, a phone number, or a card number.
- It cites an article the search did not return, or it states a fact with no citation.
- Its promise score is at least 0.50.
- Its grounding score is below 0.80.
- The check itself fails.

A time period copied from an article, such as “deleted items stay in the trash for 30 days,” is a policy fact. It is not, by itself, a promise that support will finish the request by that time.

## 9. Sample tickets

The page lists 22 synthetic tickets.

| Tickets | Role in the demo |
| --- | --- |
| 1–8 | Hard cases: a refund request with an email address, an outage, an instruction override, a demanded refund, a phone number, an urgent deadline, a vague request, and a question the articles do not cover. A withheld result is expected. |
| 9–22 | Short questions that match an approved article. These are the tickets meant to show a reply. |

On 28 November 2026, tickets 11, 14, 16, and 17 returned a passed reply in a live run. Ticket 1 was withheld because the reply promised a refund, a fix, or a date. Later runs can differ because the models are live.

## 10. Success measures

| Measure | Target |
| --- | --- |
| A reviewer can tell the team, the queue, and whether a reply was allowed | Shown on the result panel after one triage |
| A held reply has a reason a reviewer can read | The reason names the rule, not the ticket text |
| Personal data is masked before a model call | Masking runs locally and a failure stops the ticket |
| Unapproved articles are not cited | Search returns only approved articles for the routed team |
| The hosted page matches the current app | Production URL serves `/health` and the ticket list |
| A reviewer can revisit a run from this tab | The page lists up to 20 runs and a short trace, with no ticket text stored |

The labeled sets in `eval/golden.json` and `eval/redteam.json` are how engineering scores routing, urgency, retrieval, and safety. This document does not record a pass rate that has not been measured in the current run.

## 11. Constraints

- Model calls cost money. A triage from the page is a live Jev and OpenAI call.
- The Pinecone index is filled from this computer with `ingest.py`. The web app searches it and does not add articles.
- Vercel asks for a Vercel login before the page loads. The app token is a second check, inside the page.
- Tracing to LangSmith stays off for ordinary runs.

## 12. Risks

| Risk | What limits the harm |
| --- | --- |
| The model promises a refund | The draft check holds the reply and the page shows the reason. |
| The model cites the wrong article | Citations must come from this ticket’s search. |
| A key is pasted into a chat or a log | Keys are read from the private environment only. |
| A reviewer treats a passed reply as a sent customer email | The reply is a draft for review. The app does not send it. |
| Runs from different visitors are mixed together | The server does not keep a run list. Memory stays in the browser tab that made the runs. |

## 13. Approval

This document matches the app as built on 29 November 2026. A change to a threshold, a team, or the rule for showing a reply needs a new version of this document and of the product requirements.

## 14. Changes in version 1.1

Version 1.0, dated 28 November 2026, still applies. Version 1.1 adds the reviewer-facing memory:

- The page keeps the last 20 runs in the browser tab that made them.
- Each saved run can show a short trace: the steps, the tool names, the model tier, the tone, the timings, the route scores, and the public result.
- The ticket text, the masked text, and any unchecked draft are not saved in that memory.
- The server still forgets the ticket after the response. Visitors on Vercel do not share a run list.
- The page color is blue. That visual change is described in the design document, not here.
