# Support ticket triage

This app masks a ticket, asks Jev which team and queue it belongs to, and lets an OpenAI agent draft a reply only when the route allows it. A reply is shown only after the local checks pass.

Use Python 3.11.

## Setup

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m spacy download en_core_web_sm
```

## config.py

Thresholds, prices, and limits live in `config.py`. Importing that file does not call Jev, OpenAI, or LangSmith.

`LANGSMITH_TRACING` is read from the private `.env` file. Leave it `false` for ordinary runs. `LANGSMITH_PROJECT` stays `jsw-triage-multi`.

Do not put account keys in `config.py`.

The chat model names used by this project are `gpt-4o-mini` for the small model and `gpt-4o` for the strong model. Put those names in `.env`.

## Private .env

Create `.env` in the project root. It is listed in `.gitignore`. Use your own key values. The file needs these names:

```dotenv
TYPESAFE_API_KEY=
OPENAI_API_KEY=
CHAT_MODEL_SMALL=gpt-4o-mini
CHAT_MODEL_STRONG=gpt-4o
LANGSMITH_API_KEY=
LANGSMITH_TRACING=false
LANGSMITH_PROJECT=jsw-triage-multi
TRIAGE_API_TOKEN=
PINECONE_API_KEY=
```

## Command order

Run these from the project root, with the virtual environment active.

```bash
python ingest.py
python retrieve.py
python app.py --ticket-id 1
python evaluate.py
```

`ingest.py` indexes the approved articles. `retrieve.py` searches that index. `app.py` triages one ticket, or every ticket in `kb/tickets.json` when `--ticket-id` is omitted. `evaluate.py` scores the labeled tickets and returns a non-zero exit code when a target fails.

Local tests do not need keys:

```bash
python -m pytest -q
```

LangSmith is optional. With `LANGSMITH_TRACING=true` in `.env`:

```bash
python langsmith_lab.py trace --ticket-id 1
python langsmith_lab.py datasets
python langsmith_lab.py evaluate --dataset golden
python langsmith_lab.py evaluate --dataset safety
```

## Reading a Jev route

Jev's decision is a small dictionary. `route` is the queue. `use_tools` is false when the ticket must go to a person, and the OpenAI agent is not started. `model` is `small` or `strong` when an agent is allowed. The numbers below show the shape of that dictionary. They are not a measured ticket.

```json
{
  "route": "normal",
  "reason": "ordinary",
  "team": "billing",
  "confidence": 0.91,
  "scores": {
    "prompt_injection": 0.04,
    "frustration": 0.4,
    "is_urgent": 0.12
  },
  "model": "small",
  "tone": "friendly and brief",
  "use_tools": true
}
```

## Reading the OpenAI agent's run

`python app.py --ticket-id 1` prints only the public result. This is one real run. The route was normal, the supervisor proposal was invalid, and no reply was shown:

```json
{
  "ticket_id": 1,
  "action": "human_review",
  "route": "normal",
  "reason": "invalid proposal",
  "status": "handoff",
  "reply": null
}
```

`reply` is the customer text only when the draft checks pass. `null` means the ticket was handed to a person.

## Ticket form

Start the app, then open `/` in a browser:

```bash
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

Click **Connect** and paste the value of `TRIAGE_API_TOKEN` from `.env`. Leave out the name and the word Bearer. A blue dot means the token was accepted. A red dot means it was not. The value stays in the browser tab. It is not saved in the page. Choose a ticket from the list. The box shows that ticket’s text. One submit is a live Jev and OpenAI call. The row above the form lights each step as it starts: initiate, Jev, supervisor, agent, tools, then output. A waiting icon is pale, the current icon is bright blue, a finished icon is filled blue, and a step that does not run stays faint. Below the form, Run memory and Trace share one control. This tab keeps the last 20 runs. Closing the tab clears them. The saved run stores the ticket id and the public result, not the ticket text. `/docs` still accepts the same token.

## Vercel

The hosted app uses Python 3.12, listed in `.python-version`. Search uses the Pinecone index `knowledge-base` in AWS `us-east-1`. That index embeds `chunk_text` with `llama-text-embed-v2`. The app sends article text and does not send an OpenAI vector.

Put these names in the private `.env` file and in the Vercel project settings. Copy the API key from the index **Connect** button. Do not put the key in source.

```dotenv
PINECONE_INDEX_HOST=knowledge-base-y6t09no.svc.aped-4627-b74a.pinecone.io
PINECONE_NAMESPACE=__default__
PINECONE_API_KEY=
```

Fill the index from this computer with `python ingest.py`, then check it with `python retrieve.py`. The web function searches that index and does not add rows.

On Vercel, also set `TYPESAFE_API_KEY`, `OPENAI_API_KEY`, `TRIAGE_API_TOKEN`, `CHAT_MODEL_SMALL`, and `CHAT_MODEL_STRONG`. After deploy, open `/health`, then `/ready`. The form is at `/`. Paste `TRIAGE_API_TOKEN` there, or authorize one synthetic ticket in `/docs`.

## GitHub

Pushes and pull requests run the local unit tests. They do not call Jev or OpenAI.

The live evaluation is a separate job. Start it by hand from the Actions tab. It reads `TYPESAFE_API_KEY` and `OPENAI_API_KEY` from GitHub Secrets, installs dependencies and spaCy, runs `python ingest.py`, then runs `python evaluate.py`. The job fails when `evaluate.py` fails.
