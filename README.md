# TaskMesh

TaskMesh turns written specifications into tested Python functions. AI agents do the work, mechanical checks decide
whether it passes, and a person approves every important step. Many jobs run at the same time, each as its own graph (DAG).

```
write tests ─ APPROVE TESTS ─ build ─ check ─ REVIEW CODE ─ package ─ RELEASE
                                ▲        │
                                └────────┘  failed checks go back, 3 tries, then a person
```

Steps in capitals are human decisions. A function that uses another one waits until that one has passed its checks.

## What keeps it honest

| Risk | What TaskMesh does |
| --- | --- |
| The builder checks its own work | Tests come from a different model family, written from the specification only, and a person approves them. |
| The builder hard-codes the answers | Every third test is hidden from it. |
| Weak tests let bad code through | Small bugs are planted in passing code. The reviewer sees how many the tests caught and which they missed. |
| Generated code attacks the server | It runs as WebAssembly in a separate process with no network, no file writes, no child processes and no secrets. |
| A crash loses work or charges twice | Each result and its cost are saved in one transaction. Unfinished steps are repeated. |
| Agents burn credits in a loop | A step more than 20% over budget stops and waits for a person. A job can never spend more than it holds. |
| Credits go missing | Double-entry ledger; `GET /api/ledger/audit` rebuilds every balance from the history. |

## Run it locally

You need Python 3.13, Node.js 25 or newer, and [Ollama](https://ollama.com).

```
pip install -r requirements.txt
npm ci --prefix sandbox
ollama pull hf.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF:Q4_K_M
ollama pull hf.co/ibm-granite/granite-3.3-2b-instruct-GGUF:Q4_K_M
python -m taskmesh init
python -m taskmesh check
python -m taskmesh serve
```

Open http://127.0.0.1:8080/login and sign in with the `owner` key from `.env`. Add credits to a client under
**Credits**, then submit a job for that client under **New job**.

## Run it on a server

```
python -m taskmesh init      # or copy .env.example to .env and set your own keys
docker compose up -d --build
```

Before opening it to the internet:

1. Put HTTPS in front of port 8080. Compose only publishes it on 127.0.0.1.
2. Give each client its own key in `TASKMESH_API_KEYS` (`name:client:key`).
3. Back up the `taskmesh-data` volume. Use `sqlite3 taskmesh.db ".backup copy.db"`; do not copy the live file.
4. Monitor `/healthz` (server and workers), `/readyz` (models) and `/metrics` (needs an admin key).

## The website

The same server serves the public site and the dashboard. Pages are plain templates in `taskmesh/web/templates`; there
is no build step. The design rules are in [DESIGN.md](DESIGN.md).

- Public: home, how it works, checks, security, examples, pricing, docs, why, contact, privacy, sign in
- Dashboard (`/app`): line board, approvals, jobs, job, new job, credits, activity, messages

Messages from the contact page are stored in the database and shown to admins under **Messages**. They are not emailed.

## Models

| Role | Default | Licence |
| --- | --- | --- |
| Builder | Qwen2.5-Coder-1.5B-Instruct | Apache 2.0 |
| Tester | Granite 3.3 2B Instruct | Apache 2.0 |

These are small enough for a laptop. They manage short, well-specified functions, and the tester often gets expected
values wrong, so read the tests before approving them. With 16 GB or more of free memory, set
`TASKMESH_BUILDER_MODEL=hf.co/bartowski/Qwen2.5-Coder-7B-Instruct-GGUF:Q4_K_M`, or use hosted Hugging Face models
(see `.env.example`). Keep the two roles on different model families.

## Limits

- It builds pure Python functions that use the standard library. It does not build web pages, databases or whole apps.
- SQLite means one server. Several workers are fine; several machines need a move to PostgreSQL.
- The sandbox greatly reduces risk but is not a proof of safety. Keep the container limits in `docker-compose.yml`.

## Tests

```
pip install -r requirements-dev.txt
python -m pytest
```
