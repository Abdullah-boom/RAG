PY := .venv/bin/python
UV := $(HOME)/.local/bin/uv

.PHONY: setup lock index chat test api widget widget-dev phoenix check-token eval-rag eval flags review

setup:            ## create/refresh .venv (Python 3.12) to match uv.lock exactly
	$(UV) sync --frozen

lock:             ## re-resolve uv.lock after editing pyproject.toml (ARGS="--upgrade-package X" to bump one)
	$(UV) lock $(ARGS)

index:            ## rebuild the menu/FAQ search index from MongoDB
	$(PY) -m app.ingestion.sync

chat:             ## terminal chat
	$(PY) chat.py --branch gulberg --debug

test:
	$(PY) -m pytest -q tests

api:              ## website API (+ built widget at /widget/) on http://localhost:8000
	.venv/bin/uvicorn app.api:app --reload --port 8000

widget:           ## build the embeddable widget into widget/dist
	cd widget && npm ci && npm run build

widget-dev:       ## widget dev server on http://localhost:5173 (run `make api` too)
	cd widget && npm run dev

phoenix:          ## trace viewer on http://localhost:6006 (set TRACING_ENDPOINT in .env); installs on first use
	@command -v phoenix >/dev/null || $(UV) tool install --python 3.12 arize-phoenix --with cryptography==48.0.1
	PHOENIX_HOST=127.0.0.1 phoenix serve

check-token:      ## check a real app login token: make check-token TOKEN=eyJ...
	$(PY) scripts/check_token.py "$(TOKEN)"

eval-rag:         ## RAG + tool evaluation, no LLM (seconds-minutes): run on every change
	$(PY) -m eval.run_eval rag

flags:            ## review flagged chats (logs/flags.jsonl): frustration, hand-offs, abuse, bot failures
	$(PY) -m app.agent.flags $(ARGS)   # ARGS=--customers: per customer, with pattern tags

review:           ## mistakes to review, worst first (thumbs down, bot failures, corrections...); ARGS=insights|trend
	$(PY) -m app.learning $(or $(ARGS),queue)

eval:             ## end-to-end golden set through the agent; resumable, paced to Groq limits
	$(PY) -m eval.run_eval e2e --resume $(ARGS)
