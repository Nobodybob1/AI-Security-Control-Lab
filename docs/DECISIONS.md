# Decision log

Each entry records a choice, why it was made, and whether it differs from the build plan.

## D1: Cloud model is Claude Haiku 5.5 (2026-12-02)

- **Decision:** `cloud-model` = Anthropic `claude-haiku-5-5`.
- **Why:** The plan allows OpenAI or Anthropic. The cloud budget is about $4. One full run (about 600 prompts through both gateways) costs roughly $0.20 on Haiku 5.5 and roughly $9 on Opus 5.5, so only Haiku fits the budget across development, tuning and ablation runs. A smaller model is also more likely to fall for attacks without guards, which gives the guarded gateway something measurable to reduce.
- **Plan deviation:** none.

## D2: Friend's Ollama server deferred; develop with the cloud model only (2026-12-02), TEMPORARY

- **Decision:** Phase 0's server steps (Ollama chat model and Tailscale) are postponed. Work continues with `cloud-model` only. `local-model` stays commented out in both gateway configs.
- **Why:** The server isn't available yet. The gateway, guards and datasets don't depend on it.
- **Plan deviation:** yes. The plan requires each exit check to pass before the next phase starts. Still open until the server is ready:
  - Phase 0: `curl http://<server-tailscale-ip>:11434/api/tags` lists the server's chat model.
  - Phase 1: one script gets answers from both models by changing only `model`.
- **Guard:** no Phase 5–6 measurement runs, and no reported numbers, until both checks pass.

## D3: Sampling settings for Claude (OPEN: verify in Phase 1)

- The plan's harness uses `temperature=0`. The newest Anthropic API version rejects `temperature`. LiteLLM's docs show it sending `anthropic-version: 2023-06-01`, so temperature may still be accepted through the gateway. Check this during the Phase 1 smoke test.
- Haiku 5.5 thinks by default, and thinking tokens are billed. Plan: fix thinking effort at `low` for every request (via LiteLLM's `reasoning_effort`, if it maps to Claude's effort for this model). Verify in Phase 1.
- If `temperature` can't be set, record it here and rely on the Phase 5 check (two runs agree on at least 95% of decisions).

## D4: Infrastructure choices made during setup (2026-12-02)

- **LiteLLM image** pinned to `docker.litellm.ai/berriai/litellm:v1.112.0` (image name from LiteLLM's Docker docs). A moving tag like `latest` would break "the report reproduces on a rerun".
- **Gateway config mounted read-only** (`./gateway:/app/gateway:ro`). This is a small hardening beyond the plan's compose example; containers can't modify their own config or guardrail code.
- **`results/` is gitignored.** Raw run outputs can contain harmful model responses. Only verdicts and short redacted excerpts get committed (plan, Phase 4 step 4).
- **Secret scanning:** gitleaks v8.30.0 runs as a pre-commit hook. It was tested on 2026-12-02 by staging a fake Anthropic key, and the commit was blocked.
