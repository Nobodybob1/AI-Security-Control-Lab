# AI Security Control Lab

> Work in progress (Phase 3: Llama Guard input/output guardrails and canary check).

A local lab that measures how much LLM guardrails reduce attack success, and what they cost in false positives and latency. Every LLM request goes through a LiteLLM gateway. A guarded gateway runs Prompt Guard 2 and Llama Guard 3 on the input, and a canary check and Llama Guard 3 on the output. A baseline gateway runs the same models with no guards. A Python test suite sends the same attack and benign prompts through both and generates an evidence report.

## Scope and limits

These limits are deliberate:

- Text only, single-turn chat.
- A small number of model providers.
- No UI, no multi-turn agents, no RAG, no production hardening.
- Results describe this test set only. Guardrails *reduce* risk; they do not *prevent* attacks.

## Quick start

```bash
cp .env.example .env                  # then fill in your keys
docker compose up -d
cp .env.harness.example .env.harness  # then add a virtual key (see the comments in that file)
uv sync                               # Python environment for the harness
uv run python -m harness.smoke        # every model answers through both gateways
```

Liveness check: `curl http://127.0.0.1:4000/health/liveliness`

Full guide (tests, exit checks, trying it by hand, stopping, common problems): [docs/RUNNING.md](docs/RUNNING.md).
