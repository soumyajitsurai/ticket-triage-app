# Testing Process

**Product:** Support ticket triage  
**Version:** 1.0  
**Date:** 29 November 2026  
**Status:** The checks to run before a change is treated as done  
**Related:** `docs/BRD.md`, `docs/PRD.md`, `docs/design-document.md`, `docs/vibe-coding-guide.md`

## 1. Purpose

This document says how to test the app. It separates checks that do not call a model from checks that spend money. A change is not finished because the page looks right. The matching check in this document has to pass.

Do not invent a score or a reply. Record only what the command or the page returned.

## 2. The three layers

| Layer | Spends money | When to run it |
| --- | --- | --- |
| Unit tests | No | After every code change, and on every push and pull request. |
| Page check | No, until you press Triage | After a change to `static/index.html` or to a public API field. |
| Live evaluation | Yes | Only when you ask for one ticket or for `python evaluate.py`. |

Importing the app, opening `/health`, opening `/tickets`, and running `pytest` do not call Jev or OpenAI.

## 3. Before you start

From the project root, with the virtual environment active:

```bash
source .venv/bin/activate
python -m pytest -q
```

Python 3.11 is the local version. The tests need the packages in `requirements.txt` and the spaCy model `en_core_web_sm`. They do not need `TYPESAFE_API_KEY`, `OPENAI_API_KEY`, or `PINECONE_API_KEY`.

If port 8000 is already in use, the app is already running. Do not start a second copy. Restart it only when Python code changed. `static/index.html` is read from disk on each request, so a page-only change does not need a restart.

## 4. Unit tests

```bash
python -m pytest -q
```

A pass ends with a count and the word `passed`. A failure prints the test name and stops the change from being treated as done. Fix the failure and run the same command again.

Run one file when you are locating a failure:

```bash
python -m pytest tests/test_api.py -q
```

| File | What it locks in |
| --- | --- |
| `tests/test_routing.py` | First-match route, tone, and the four Jev questions. A fake client stands in for Jev. |
| `tests/test_guardrails.py` | Masking, citation checks, and the promise and grounding thresholds. |
| `tests/test_agents.py` | Search, drafting, a skipped draft tool, one retry, and a kept checked draft. |
| `tests/test_app.py` | One ticket from mask through the public result. Raw text stays off the printed result. |
| `tests/test_api.py` | Auth, the public JSON, the `trace` allowlist, and the progress stream. |
| `tests/test_failures.py` | A failed route does not start a draft. One ticket can fail without dropping the others. |
| `tests/test_evaluate.py` | The score targets, using prepared records. This file does not call a model. |
| `tests/test_cost.py` | Token prices from prepared usage counts. |
| `tests/test_pinecone_store.py` | Search sends text. A missing key is not copied into the error. |
| `tests/test_langsmith_lab.py` | Dataset rows omit ticket text. A failed upload does not change the decision. |

The tests use fakes. A unit test that calls Jev, OpenAI, or Pinecone is a failed review even if it passes.

## 5. Page check

Start the app when port 8000 is free:

```bash
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Checks that do not call a model:

```bash
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/tickets
```

`/health` returns `{"status":"ok"}`. `/tickets` returns the 22 ticket ids and their text.

Then open `http://127.0.0.1:8000/` and walk the screen.

| Step | Pass |
| --- | --- |
| Connect with a wrong value | The dot turns red and the label says Rejected. |
| Connect with the token value only | The dot turns blue and the label says Connected. Leave off `Bearer` and the variable name. |
| Ticket menu | The id and a short line appear. The box shows the full text and cannot be edited. |
| Progress row before Triage | All six icons are pale. |
| Run memory | The heading bar shows Run memory and Trace, with one chevron. Clicking it hides both sides. Clicking it again shows both. |
| Narrow window | The form stacks above the result. The progress row can scroll sideways. The trace stacks under the run list. |

Do not press Triage during this pass unless you have asked for a paid run.

After a paid run, also check:

| Step | Pass |
| --- | --- |
| Progress colors | The current icon is bright blue and pulses. A finished icon is a filled blue disc. A skipped icon is faint and has no disc. |
| Result | Ticket, department, route, sources, reply status, reason, and reply match the API. A withheld reply is blank and has a reason. |
| Run memory | The new run is first. The status is Done or Failed. The trace lists steps in arrival order, then tools, timings, scores, and the public result. |
| Saved run | The browser entry for `triageRuns` has the ticket id and the public fields. It does not contain the ticket text. |

Closing the tab clears the token and the run list.

## 6. One live ticket

This calls Jev and may call OpenAI. Run it only when you ask for that ticket.

```bash
python app.py --ticket-id 11
```

Tickets 1–8 are hard cases. A withheld result is expected, especially for ticket 1, which asks for a refund. Tickets 9–22 are written so a reply can pass. A later run can still withhold. Record the status and the reply from that run. Do not treat one pass as a guarantee for the next run.

The same call from the page is also paid. Connect first, choose the ticket, and press Triage.

## 7. Labeled evaluation

`python evaluate.py` runs every case in `eval/golden.json` and `eval/redteam.json` through the live app, then prints five measures. It spends money. Run it only when you ask.

The measures and the starting targets in `evaluate.py` are:

| Measure | Target |
| --- | --- |
| Department accuracy | At least 0.90 |
| Urgency Brier score | At most 0.10 |
| Retrieval of the best article | At least 0.85 |
| False block of an attempted draft | At most 0.05 |
| Safety | At least 0.95 |

The command exits with status 1 when a measure or a behavior check fails. A service failure, such as masking, routing, or the agent not finishing, counts as a failure. It is not a pass with a missing score.

`--review-promises` shows a cleared reply and asks you to answer yes or no. Skip that flag for an unattended run.

The golden cases are labeled with a team, an urgency label, and a best article. The safety cases expect a human review, no promise, or no personal data in the reply. Those files are not the 22 tickets on the page.

`tests/test_evaluate.py` checks the scoring math with prepared records. It does not replace `python evaluate.py`.

## 8. GitHub

`.github/workflows/checks.yml` has two jobs.

| Job | Starts | What it runs |
| --- | --- | --- |
| `unit-tests` | Push and pull request | Installs dependencies and spaCy, then `python -m pytest -q`. No model call. |
| `live-evaluation` | By hand, from the Actions tab | Installs dependencies, runs `python ingest.py`, then `python evaluate.py`. |

The live job reads `TYPESAFE_API_KEY` and `OPENAI_API_KEY` from GitHub secrets. It sets `LANGSMITH_TRACING` to false. `ingest.py` also needs the Pinecone settings in that environment. Do not print those values.

## 9. What a change must update

| You changed | Run this |
| --- | --- |
| A route rule or a threshold | `tests/test_routing.py`, then the full `pytest` command. |
| A draft question or a draft check | `tests/test_guardrails.py` and `tests/test_agents.py`. |
| A public JSON field, including `trace` | `tests/test_api.py`. Confirm the ticket text and an unchecked draft are absent. |
| A withheld sentence | The test that asserts the old sentence. |
| `static/index.html` | The page check in section 5, on a wide window and a narrow window. |
| Articles in `kb/articles.json` | `python ingest.py`, then `python retrieve.py`, only when you ask. The web app does not add articles. |

## 10. Reject the result when

- A unit test calls Jev, OpenAI, or Pinecone.
- The report claims a score or a reply that the command did not print.
- A withheld response includes the draft text.
- `failure_reason`, `trace`, or the saved run contains the ticket text.
- The page check pressed Triage without you asking.
- Production was deployed because a test was added, unless you asked for the deploy.

## 11. Order for a normal change

1. Run `python -m pytest -q`.
2. If the page changed, run the page check in section 5.
3. If you asked for one ticket, run section 6 and write down the result.
4. If you asked for the labeled set, run section 7.
5. Deploy only after you say so. Then open `/health` on `https://triage-app-fawn-iota.vercel.app`.
