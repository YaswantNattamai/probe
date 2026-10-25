# Probe

A real-time AI voice mock interviewer that interviews you about **your own resume**, follows up on vague answers, and produces an evidence-backed feedback report.

> Work in progress. See `PLAN.md` for the roadmap and `docs/` for design documentation.

## Run locally (fake AI providers, no API keys needed)

```bash
cp .env.example .env            # then set JWT_SECRET
docker compose up -d            # Postgres (host port 5433) + Redis
cd backend
python -m venv .venv && .venv/Scripts/activate   # Windows; use bin/activate on Linux/macOS
pip install -e ".[dev]"
pytest -q
uvicorn app.main:app --reload   # http://localhost:8000/docs
```
