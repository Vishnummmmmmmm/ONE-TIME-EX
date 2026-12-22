<div align="center">

<img src="docs/images/banner.svg" width="100%" alt="TaskMesh. Agents build it. You give the signal. An animated route map shows a job splitting into three functions, one failing and going back, and a person clearing three signals.">

<br><br>

One AI model writes the tests. A different one writes the code.<br>
Neither gets to say it works.

**[Run it](#run-it)** &nbsp;&nbsp;/&nbsp;&nbsp; **[Put it on a server](#put-it-on-a-server)** &nbsp;&nbsp;/&nbsp;&nbsp; **[What it can't do](#what-it-cant-do)**

<br>

## Every job is a train

<img src="docs/images/board.png" width="860" alt="The TaskMesh line board. Four jobs run along seven stops. Two are parked at yellow signals, waiting for a person.">

You write what a function should do. The job rolls through seven stops.<br>
At the three square ones it parks until a person lets it go.

<br>

## The AI got four of these six wrong

<img src="docs/images/approve.png" width="860" alt="The approval screen. A person corrects the AI's tests for a shipping price function before any code is written.">

The spec says 2 kg costs 12. The model wrote 5.<br>
You fix it here, before any code exists, because the builder has to match these answers exactly.

<br>

## Then we try to fool the tests

<img src="docs/images/bug.png" width="860" alt="A price function with a planted bug. All six tests still pass, so the gap is reported.">

Passing code gets small bugs planted in it, and the tests run again.<br>
This bug got past all six, so the reviewer is told exactly where the gap is.

<br>

## It breaks, and carries on

We killed the server while a model was mid-answer.<br>
A minute later the job picked itself up. The client paid once.

We let generated code attack the sandbox.<br>
No files, no network, no keys.

We crashed the credit ledger again and again across 10,000 transfers.<br>
It still balanced.

All of that is in [`tests/`](tests), so you can do it too.

<br>

## Run it

You need Python 3.13, Node.js 25 and [Ollama](https://ollama.com).

</div>

```sh
pip install -r requirements.txt
npm ci --prefix sandbox

ollama pull hf.co/Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF:Q4_K_M
ollama pull hf.co/ibm-granite/granite-3.3-2b-instruct-GGUF:Q4_K_M

python -m taskmesh init      # makes your keys, in .env
python -m taskmesh check     # tests the sandbox and the models
python -m taskmesh serve
```

<div align="center">

Open **http://127.0.0.1:8080/login** and use the `owner` key from `.env`.<br>
Add credits to a client, then start a job.

<br>

## Put it on a server

</div>

```sh
python -m taskmesh init
docker compose up -d --build
```

<div align="center">

The Docker setup hasn't been tested yet. Put HTTPS in front of it, give each client their own key,<br>
and back up the database with `sqlite3 taskmesh.db ".backup copy.db"`.

`/healthz` watches the server, `/readyz` the models, `/metrics` everything else.

<br>

## Pick your models

The two defaults are small enough for a laptop, and free to use commercially (Apache 2.0).<br>
They make mistakes. Bigger ones make fewer.

Change `TASKMESH_BUILDER_MODEL` and `TASKMESH_TESTER_MODEL`, or point it at hosted Hugging Face models.<br>
[`.env.example`](.env.example) shows how. Keep the two from different families, so they don't share blind spots.

<br>

## What it can't do

It writes single Python functions using the standard library. No websites, no databases, no whole apps.

It runs on one machine, because the data lives in SQLite.

The sandbox held against every attack we tried. That isn't proof that it always will.

<br>

[How the design works](DESIGN.md) &nbsp;&nbsp;/&nbsp;&nbsp; [Fonts and libraries](taskmesh/web/static/vendor/README.md)

</div>
