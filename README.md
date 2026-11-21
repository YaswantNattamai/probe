# Probe: a real-time AI voice interviewer that grills you on your own resume

Upload your resume and Probe interviews you **out loud, in real time** about *your* projects. It asks
about the problem, your design choices, trade-offs and results, follows up when an answer is vague,
challenges claims ("you said it handled 500 users — how did you measure that?"), and can be interrupted
like a real person. Afterwards you get an evidence-backed report: every score quotes what you actually
said, and weak answers are rewritten using only facts you gave.

Around the interviewer: an **AI prep coach** (a tool-using agent) turns your interview date and your own
scores into a day-by-day plan and re-plans after every interview, and **practice rooms** give you and
friends a shared, real-time code editor for mock coding rounds.

<p align="center">
  <img src="docs/img/live-interview.png" width="49%" alt="Live interview room">
  <img src="docs/img/new-interview.png" width="49%" alt="Starting an interview">
</p>

## Highlights

| | |
|---|---|
| **Streaming voice pipeline** | Mic → AudioWorklet (16 kHz PCM) → WebSocket → Silero VAD → end-of-turn detection → streaming Whisper → interviewer engine → LLM streamed **sentence by sentence** → Piper TTS → jitter-buffered playback. **1.56 s voice-to-voice** for the speech pipeline on a laptop GPU; 1.3–1.9 s on CPU in production containers. |
| **Barge-in** | Talk over the interviewer and it stops mid-sentence. The transcript records only what you *heard*. |
| **Hybrid interviewer engine** | A deterministic state machine decides *what kind* of question comes next; the LLM only judges answers and phrases questions. Predictable, testable, and robust to prompt injection. |
| **Measured judge accuracy** | **87%** exact (95.7% actionable) agreement with 46 hand-labelled answers; rubric scores within **±1 in 96%** of cases (MAE 0.42) vs a 37% keyword baseline. Gated in CI. |
| **No invented feedback** | Evidence quotes must be verbatim substrings of the transcript; rewrites use `[placeholders]` for unknown facts, and a checker withholds any rewrite that invents numbers or technologies (0% shown hallucinations). |
| **Practice loop** | CS fundamentals rounds (DBMS, OS, networks, DSA, OOP) from a curated question bank — mix by subject, pick exact topics, or type your own — and re-answering any weak answer from the report with a before/after comparison measured the same way as the original. |
| **Agentic prep coach** | Set an interview date; a tool-using agent (Gemini function calling, hand-written loop) reads your scores and weak answers, builds a day-by-day plan of real interviews and coding rooms, and re-plans after every interview, with changes you approve. Guardrails: typed tools, budgets, a loop breaker, a plan validator it self-corrects against (first drafts valid 20% → 100%), and a rule-based fallback. |
| **Collaborative coding rooms** | Mock coding rounds with friends: a shared Monaco editor kept in sync by a Yjs CRDT over a Redis-backed WebSocket relay, live named cursors, a shared timer, and a sandboxed Run for Python (Pyodide) and JavaScript. Friends join from a link, no account needed. |
| **Load-tested** | ~**50 concurrent voice interviews per process** at p95 < 50 ms server processing; 100-session task-leak test; reconnection, backpressure, rate limits and per-user cost caps. |

<p align="center"><img src="docs/img/report.png" width="70%" alt="Feedback report with evidence quotes"></p>

## Architecture

```mermaid
flowchart LR
  subgraph Browser
    Mic[AudioWorklet<br/>16 kHz PCM16] --> WS
    WS <--> UI[React UI]
    WS --> Play[Jitter-buffered<br/>playback]
  end
  WS[(WebSocket<br/>binary + JSON)] <--> GW
  subgraph API["FastAPI (one process per container)"]
    GW[Gateway<br/>receive / send / timer] --> VAD[Silero VAD +<br/>endpointing]
    VAD --> STT[Streaming<br/>Whisper]
    STT --> ENG[Interviewer engine<br/>state machine]
    ENG -->|assess + phrase| LLM[Gemini]
    ENG --> CH[Sentence<br/>chunker]
    CH --> TTS[Piper TTS]
    TTS --> GW
  end
  ENG <--> R[(Redis<br/>live state, locks,<br/>pub/sub, limits)]
  ENG --> PG[(PostgreSQL<br/>turns, reports)]
  W[ARQ worker<br/>resume parsing,<br/>reports, coach agent] <--> R
  W --> PG
  W -->|function calling| LLM
  subgraph Rooms["Practice rooms"]
    ED[Monaco + Yjs<br/>in each browser] <--> RR[Room relay<br/>/ws/room]
  end
  RR <--> R
```

More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and the wire protocol in [docs/PROTOCOL.md](docs/PROTOCOL.md).

## How an interview works

1. **Resume → profile.** PDF text is extracted column-aware (PyMuPDF), then an LLM structures it into a profile you review and edit.
2. **Plan.** The LLM proposes topics grounded in your resume; code validates them (no hallucinated projects, 2–4 "probe targets" each, time budget).
3. **Each answer.** The LLM classifies it (complete / vague / incorrect / off-topic…) with verbatim evidence. A deterministic **policy** picks FOLLOW_UP, CLARIFY, NEXT_TOPIC or WRAP_UP. The LLM phrases that in the interviewer's persona, and every sentence is guard-checked before it is spoken.
4. **Report.** A background job scores each topic against a fixed rubric (clarity, depth, ownership, impact, structure), computes delivery metrics (pace, fillers, long pauses, talk ratio) and writes "say it better" rewrites.

## Run it locally (no API keys needed)

Requirements: Docker, Python 3.12+, Node 20+.

```bash
cp .env.example .env              # fake AI providers by default; set JWT_SECRET
docker compose up -d              # Postgres (host port 5433) + Redis

cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m alembic upgrade head
python -m uvicorn app.main:app --port 8000          # terminal 1
python -m arq app.jobs.worker.WorkerSettings        # terminal 2

cd ../frontend && npm install && npm run dev        # terminal 3 -> http://localhost:5173
```

- **Real AI:** set `LLM_PROVIDER=gemini`, `GEMINI_API_KEY` and `LLM_MODEL` in `.env`.
- **Real voice:** `pip install -e ".[voice]"` (add `,gpu` for NVIDIA), download a Piper voice
  (`python -m piper.download_voices en_US-lessac-medium --download-dir models/piper`), then set
  `STT_PROVIDER=whisper` and `TTS_PROVIDER=piper`.
- **Monitoring:** `docker compose --profile monitoring up -d`, then Grafana at http://localhost:3000.

## Tests, evaluation, load

```bash
cd backend
pytest -q                                   # 212 tests, fake providers, real Postgres/Redis
PROBE_SPEECH_TESTS=1 pytest tests/test_speech.py   # real Whisper/Silero/Piper
python ../eval/run_eval.py                  # LLM-judge agreement vs labelled answers
python ../eval/run_agent_eval.py            # coach agent vs rule-based baseline, 10 scenarios
python ../loadtest/run.py --sessions 10 50 100 --server-pid <pid>   # see docs/PERFORMANCE.md
```

End-to-end tests run a real uvicorn server inside the test event loop and drive real WebSockets,
including spoken answers (synthetic audio), barge-in, reconnection, connection takeover,
backpressure, LLM/STT/TTS failures and a 100-session task-leak check.

## Deploy

Production images (`deploy/`): one API/worker image (optional CPU speech), an nginx image serving the
app and proxying `/api` and `/ws`, and a compose file for a single host. A step-by-step guide covers AWS
(EC2 + ALB with TLS/WSS, S3, or ECS Fargate + RDS + ElastiCache): [docs/DEPLOY_AWS.md](docs/DEPLOY_AWS.md).

## Documentation

| | |
|---|---|
| [ARCHITECTURE](docs/ARCHITECTURE.md) | components, data flow, where state lives |
| [PROTOCOL](docs/PROTOCOL.md) | WebSocket protocol v1, audio frame format, failure behaviour |
| [DECISIONS](docs/DECISIONS.md) | 40 design decisions with trade-offs, and the bugs that shaped them |
| [PERFORMANCE](docs/PERFORMANCE.md) | speech benchmarks, latency budget, load tests, dashboards |
| [EVAL](docs/EVAL.md) | how the LLM judge and the coach agent are evaluated, results and limitations |
| [DEPLOY_AWS](docs/DEPLOY_AWS.md) | production deployment |
| [DEPENDENCIES](docs/DEPENDENCIES.md) | pinned versions |

## Stack

FastAPI · WebSockets · Pydantic v2 · SQLAlchemy 2 (async) + Alembic · PostgreSQL · Redis · ARQ ·
Google Gemini (`google-genai`) · faster-whisper · Silero VAD (ONNX) · Piper · React + TypeScript + Vite +
Tailwind (own design system, light/dark themes, accessible primitives) · Monaco + Yjs (collaborative editing) · Pyodide · Prometheus + Grafana · Docker · GitHub Actions.

## Known limitations

- On the free Gemini tier, LLM latency varies a lot (0.8 s to 9 s+ to first token at peak) and the rate
  limit is 15 requests/minute. The interviewer falls back to a template question after 4 s rather than
  leaving silence, but a paid or provisioned LLM is needed for consistently fast turns.
- The evaluation set has a single labeller and synthetic answers ([docs/EVAL.md](docs/EVAL.md)).
- Self-hosted Whisper on one GPU serialises transcriptions; large deployments need more GPUs or a
  hosted speech-to-text API (one new provider class).
