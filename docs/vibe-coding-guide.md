# Vibe Coding Guide

**Product:** Support ticket triage  
**Version:** 2.1  
**Date:** 29 November 2026  
**Replaces:** The Chroma and CLI-only steps in the original Jev and OpenAI playbook, for work in this folder

This guide is for building and changing this app with Cursor. Paste a prompt, read the diff, and run the check yourself. The assistant proposes. You decide when a paid model call or a production deploy is allowed.

## 1. What changed since the original playbook

The original playbook is still useful for the routing rules and the draft rules. Do not follow it for storage, the file tree, or the interface.

| Then | Now |
| --- | --- |
| Local Chroma in `chroma_db/` | Pinecone index `knowledge-base`. Do not reinstall Chroma. |
| Search embeddings from OpenAI | Pinecone embeds `chunk_text`. This app sends text. |
| Command line only | `static/index.html` on `GET /`, plus `/triage` and `/triage/stream`. |
| Seven tickets | `kb/tickets.json` has tickets 1–22. |
| A blank withheld reply | The page shows a reason from a fixed list in `app.py`. |
| Green page, no run history | Harbor blue. The last 20 runs stay in this browser tab, with a short trace. |
| Playbook file tree | Use section 4 of this guide. |

The product requirements and the design document in this folder describe the current app. If a chat still talks about Chroma, correct it before any code is written.

## 2. How to start a session

1. Open the folder `/Users/soumyajitsurai/triage-app` in Cursor.
2. Tell the assistant to read `docs/BRD.md`, `docs/PRD.md`, and `docs/design-document.md` before editing.
3. Name the file you want changed, and say what the reviewer should see.
4. Ask for a plan when the change touches routing, the draft check, or authentication.
5. Run the local tests before a deploy.

Paste this at the start of a new chat:

```text
Work in this ticket-triage repo. Read docs/BRD.md, docs/PRD.md, and
docs/design-document.md. Follow docs/vibe-coding-guide.md.
Pinecone is the only article index. Do not add Chroma.
Do not print secrets from .env.
Do not change routing or draft thresholds unless I ask.
Do not show an unchecked draft.
Do not call a paid model or deploy to Vercel unless I ask.
Keep comments plain. I am not a Python expert.
```

## 3. Rules the assistant must keep

- Read keys from `.env` or the host environment. Never write a key into source, a log, a test, or a document.
- `LANGSMITH_PROJECT` stays `jsw-triage-multi`. Do not hardcode `LANGSMITH_TRACING` to true. Production keeps it false.
- Validate settings when a feature runs, not at import. Importing a module must not call the network.
- Mask with Presidio before a model sees ticket text. A masking failure raises without quoting the ticket.
- First-match routing uses the thresholds in `config.py`.
- A reply reaches the page only from `api_result`, after the draft check or the clarify check.
- Withheld reasons come from `_FAILURE_REASONS`. Do not pass through a free-text reason. It might contain the ticket.
- Dataset uploads and child traces do not include ticket text.
- The page trace is the `trace` object from `api_result`. Do not add ticket text, masked text, or an unchecked draft to it or to `triageRuns`.
- Do not commit or push unless asked. `.env`, `.vercel`, and `.env.local` stay untracked.
- Synthetic data only. Do not invent a score or a reply that was not measured.

## 4. Current file map

```text
triage-app/
├── app.py                 HTTP API, CLI, public result, reason sentences
├── agents.py              Supervisor and two specialists
├── tools.py               Desk, search, detail question, stage names
├── routing.py             First-match route
├── questions.py           Jev questions
├── guardrails.py          Mask, cite, promise, grounding
├── engines.py             Jev and OpenAI clients
├── pinecone_store.py      Index read and write
├── ingest.py              Fill the index
├── retrieve.py            Search
├── config.py              Thresholds and settings
├── evaluate.py            Labeled-ticket scores
├── cost.py                Token price
├── langsmith_lab.py       Optional traces
├── static/index.html      The page
├── kb/articles.json
├── kb/tickets.json        The 22 menu tickets
├── eval/golden.json
├── eval/redteam.json
├── tests/
├── docs/                  BRD, PRD, design, this guide
├── .env                   Private. Never commit.
└── .python-version        3.12 for Vercel
```

There is no `drafting.py`, `mocks.py`, or `chroma_db/` in the current app. Do not recreate them because an old prompt mentions them.

## 5. Prompts for common changes

### Add a sample ticket that should show a reply

```text
Add one synthetic ticket to kb/tickets.json.
Give it the next id.
Make it one calm question that an approved article already answers.
Do not include an email, a phone number, a refund demand, or a deadline.
Do not run a paid triage unless I ask.
```

### Explain a withheld result

```text
Ticket <id> came back withheld with this reason: "<sentence>".
Explain which check produced it, using the code and the article.
Do not loosen the check. Do not run a new paid call unless I ask.
```

### Change the sentence on the page

```text
Reword the withheld reason for "<internal code>" in app.py.
Keep it to one or two plain sentences.
Update the test that asserts the old sentence.
Do not include ticket text in the sentence.
```

### Change the page

```text
Update static/index.html only.
Match the Harbor blue palette in docs/design-document.md.
Run memory and Trace share one fold control. Do not add a second one.
Afterward, open http://127.0.0.1:8000/ and check the changed screen
on a wide window and a narrow window.
Do not call /triage.
```

### Deploy

```text
Deploy the current folder to the existing Vercel production project.
Do not print env values.
Then check /health on https://triage-app-fawn-iota.vercel.app.
```

Say this only when you want a production deploy. A request to “update the page” is not a deploy.

## 6. Local checks

Start the app if port 8000 is free:

```bash
source .venv/bin/activate
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

If the port is already in use, the app is already running. Do not start a second one. Restart it only when Python code changed. The HTML file is read from disk on each `GET /`.

Checks that do not spend model money:

```bash
python -m pytest -q
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/tickets
```

Checks that do spend model money, and only when you ask:

```bash
python app.py --ticket-id 11
python evaluate.py
```

A page triage is also a paid call. Connect first. Use tickets 9–22 when you want to see a reply, and tickets 1–8 when you want to see a hold.

## 7. How to read a result

| What you see | What it means |
| --- | --- |
| Blue Connect | The app token matched. |
| Red Connect | The token did not match. Paste the value only, not the name and not the word Bearer. |
| Pale progress icon | That step has not started. |
| Bright blue pulsing icon | That step is current. |
| Filled blue icon | That step finished. |
| Faint icon with no disc | That step did not run. |
| Run memory | This tab’s last 20 runs. Closing the tab clears them. |
| Trace | Steps, tools, timings, scores, and the public result for the selected run. |
| Reply status passed | The draft check accepted the text in the reply field. |
| Reply status clarify | One safe question. |
| Reply status withheld | No customer text. Read the reason. |
| Sources KB-101, KB-109, … | Articles this search returned. A citation outside this list cannot be shown. |

Ticket 1 asks for a refund and includes an email address. KB-101 says not to promise a refund before billing confirms the duplicate. A withheld reason about a promised refund is the rule working.

## 8. Article and index changes

1. Edit `kb/articles.json`. Leave `approved` false on drafts.
2. Run `python ingest.py` yourself. That writes to Pinecone and can cost money.
3. Run `python retrieve.py` with a short query to see ids and scores.
4. Do not expect the web app to add articles. It only searches.

## 9. Deploy checklist

1. Tests pass.
2. You have asked for the deploy in the chat.
3. `.env` is not part of the upload. `.vercelignore` already excludes it.
4. The command is `npx vercel deploy --prod --yes` from this folder.
5. After it finishes, open `https://triage-app-fawn-iota.vercel.app`. Vercel will ask you to sign in, then the app will ask for Connect.

Do not put a new key in the deploy command. Add names in the Vercel project settings.

## 10. What to reject in a generated change

Reject the change if it:

- Adds `chromadb` or writes `chroma_db/`.
- Prints or commits `.env`.
- Lowers `PROMISE_THRESHOLD`, `GROUNDED_THRESHOLD`, `INJECTION_THRESHOLD`, or `CONFIDENCE_FLOOR` without you asking.
- Returns the draft text on a withheld result.
- Puts the ticket text into `failure_reason`, `trace`, or the saved run list.
- Calls Jev or OpenAI from a unit test.
- Deploys because a page or a sentence changed, unless you said to deploy.

## 11. Suggested order for a new feature

1. Say which business rule in the BRD it serves.
2. Ask for the smallest code change.
3. Update or add a unit test that does not call a model.
4. Refresh the local page and exercise the screen.
5. If the feature needs a live ticket, name the ticket id and ask for that one run.
6. Update the PRD or the design document if the reviewer-visible behavior changed.
7. Deploy only after you say so.

## 12. Prompt you can reuse after a withheld surprise

```text
Here is the result panel:
Ticket <id>
Department <team>
Route <route>
Sources <ids>
Reply status withheld
Reason <sentence>

Tell me which function decided that, and whether this ticket is
one of the hard cases (1–8) or one of the reply cases (9–22).
If it is a hard case, do not change the check.
If it is a reply case, show me the smallest code change that still
keeps the draft check, and do not deploy.
```

## 13. Changes in version 2.1

Version 2.0 described the page on 28 November 2026. Version 2.1 matches the page deployed on 29 November 2026.

- The palette is Harbor blue. Do not ask for the old green page.
- Progress icons change color as a step waits, runs, finishes, or is skipped.
- `api_result` adds `trace`. Tests in `tests/test_api.py` cover the allowlist.
- The page stores the last 20 runs in `sessionStorage` under `triageRuns`.
- Run memory and Trace use one fold control. Do not split them into two toggles.
