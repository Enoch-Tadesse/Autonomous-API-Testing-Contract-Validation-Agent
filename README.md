# Autonomous API Testing & Contract Validation Agent

[![CI](https://github.com/Enoch-Tadesse/Autonomous-API-Testing-Contract-Validation-Agent/actions/workflows/ci.yml/badge.svg)](https://github.com/Enoch-Tadesse/Autonomous-API-Testing-Contract-Validation-Agent/actions/workflows/ci.yml)

Give the agent an OpenAPI spec and the URL of a running API. It plans tests from the spec, runs them, investigates
failures with follow-up tests, and writes a report in which every finding has recorded evidence and a `curl` command
to reproduce it.

It is built with LangGraph, FastAPI, Pydantic, SQLite and Chroma.

## How it works

```mermaid
flowchart LR
    P[Planner] --> E[Executor]
    E --> V[Validator]
    V -->|next test or retry| E
    V -->|failure to investigate| P
    P <-->|question for a person| M[Meta-tool handler]
    V -->|done or out of budget| S[Synthesizer]
    S --> R[Report]
```

- **Planner:** turns the spec into normal, schema, boundary, negative, auth and pagination tests. It adds saved Postman
  requests and compares the spec with prose requirements and Python source code, if you supply them.
- **Executor:** runs one test at a time, with backoff, fallback tools and limits per endpoint.
- **Validator:** checks status, schema, documented bounds and pagination, then decides whether to accept, retry or
  investigate.
- **Synthesizer:** writes the report from stored evidence.

### What the LLM does and doesn't do

The LLM orders the tests, reviews passing responses, repairs rejected tool arguments and writes the summary.
Generated tests and deterministic checks decide what counts as a defect. If the LLM is unavailable, the run continues
without it and logs a warning.

### How sure is a finding?

| Status | Meaning |
|---|---|
| Confirmed | Contradicts something the spec documents, and happened again when retried |
| Suspected | The expectation was inferred, for example because the spec doesn't document an error response |
| Inconclusive | The test couldn't give an answer, for example because of an outage or conflicting sources |

Timeouts, 503 responses and empty responses count as infrastructure problems, not as defects.

## Website

Open `http://localhost:8000` once the server is running (see below). From the landing page you
can take a short tour or go straight to a page. Every run needs your own Gemini API key, which you can add right before
you start.

- **Demo** (`/demo`): hide bugs in a small restaurant API and watch the agent look for them. It isn't told which you chose.
- **Your API** (`/live`): upload or paste an OpenAPI 3 file, enter the address of the running API and choose the endpoints. You
  see the planned tests before anything is sent. Requests that change data are off unless you allow them.

Your Gemini key and API token are kept in memory for that run. They aren't written to the database, the reports or the
browser's storage. Responses from your API are sent to Gemini for review, after known secret formats, email addresses
and phone numbers are removed. The model reviews the first 10 passing responses, to stay within Gemini's free tier.

### Putting it online

On [Render](https://render.com), choose New, then Blueprint, and connect this repository. `render.yaml` sets up
everything on the free plan, which sleeps after 15 minutes without visitors and takes about a minute to wake up.

Anywhere else, run the Docker image behind HTTPS as a single instance, with these variables:

| Variable | Purpose |
|---|---|
| `PUBLIC_SITE=1` | Limits runs to APIs on the public internet, never changes data, and turns off `POST /runs`, resuming and document uploads |
| `PUBLIC_URL` | The site's address, used in the `curl` commands (not needed on Render) |
| `MAX_WEB_RUNS` | How many runs can happen at once (5 by default) |

## Quick start

Needs Python 3.14.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # optional: add a Gemini key
```

The repository includes a small restaurant API with bugs you can switch on. Start it with one bug, and start the agent
in a second terminal:

```bash
SEEDED_BUGS=BUG_RADIUS_MIN uvicorn target_api.main:app --port 9000
uvicorn app.main:app --port 8000
```

Then run the demo in a third:

```bash
python -m scripts.demo --token test_token
```

It prints each decision as it happens, then the report. To test your own API, pass `--target` and `--spec`.

With Docker: `docker build -t api-testing-agent . && docker run -p 8000:8000 --env-file .env api-testing-agent`.
Inside a container, `localhost` is the container itself. On Linux, add `--network host` to test an API on your machine.

## API

| Endpoint | Purpose |
|---|---|
| `POST /runs` | Start a run |
| `GET /runs/{id}` | Status and budget used |
| `GET /runs/{id}/events` | Live decisions (server-sent events) |
| `GET /runs/{id}/trace` | All decisions so far |
| `GET /runs/{id}/state` | Full state, with secrets removed |
| `GET /runs/{id}/report?format=md\|json` | Final report |
| `POST /runs/{id}/resume` | Answer a question from the agent |
| `POST /runs/{id}/documents` | Add a Markdown, text, PDF or DOCX file to the search index |
| `DELETE /runs/{id}` | Cancel a run |
| `POST /web/contract` | Preview the tests for a contract |
| `POST /web/runs/demo`, `POST /web/runs/custom` | Start a website run with the key in `X-Gemini-Key` |
| `GET /web/runs/{id}/events` | Tests, findings and verdict of a website run (server-sent events) |

`POST /runs` accepts:

| Field | Purpose |
|---|---|
| `spec`, `base_url` | The OpenAPI document and the API to test (required) |
| `postman` | A Postman collection whose requests should also be run |
| `docs` | Prose requirements to compare with the spec |
| `source_path` | Python source to compare with the spec, relative to `WORKSPACE_DIR` |
| `config.auth_token` | Token for protected endpoints; without it, those tests are skipped |
| `config.allow_mutating` | Allow POST, PUT, PATCH and DELETE (off by default) |
| `config.interactive` | Pause and ask when the spec and the requirements disagree |
| `config.max_steps`, `max_tool_calls`, `max_wall_clock_s` | Budget |

## Evaluation

The benchmark has 25 scenarios: correct APIs, seeded bugs, conflicting sources, injected failures and tight budgets.

```bash
python -m eval.run_eval --mock            # free, deterministic
python -m eval.run_eval --runs 1          # real LLM, about 40 calls for most scenarios
```

[docs/evaluation-mock.md](docs/evaluation-mock.md) has the latest results with the mock model. They measure planning,
checks and recovery, **not** the quality of an LLM. The target API and its bugs were written for this project, so the
scores don't predict results on other APIs.

## Tests

```bash
python -m pytest                                          # no network or API key needed
RUN_LLM_TESTS=1 python -m pytest tests/e2e -k X01         # one scenario with a real LLM
```

## Limitations

- **The Python tool is not a secure sandbox.** `run_python` limits memory and time, hides environment variables and
  blocks simple network and file access, but determined code can get around that. Run the agent in a container if you
  don't trust the model or the API being tested.
- The server has no authentication. Don't expose it to the internet unless `PUBLIC_SITE=1` is set.
- Only OpenAPI 3 contracts with JSON bodies are supported. API keys sent in the query string aren't, so those tests are
  skipped.
- Mutating tests don't clean up the data they create.
- Requirements in prose are only compared with the spec's numeric limits. Source comparison only covers whether
  parameters of FastAPI-style routes are required.
