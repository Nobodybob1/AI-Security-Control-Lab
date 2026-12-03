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

## D3: Sampling and thinking settings for Claude (RESOLVED 2026-12-03)

- **Finding:** Haiku 5.5 rejects any `temperature` other than 1, whatever the `anthropic-version` (LiteLLM sends `2023-06-01`). LiteLLM v1.112.0 refuses the request itself: `UnsupportedParamsError: claude-haiku-5-5 does not support temperature=0` (tested 2026-12-03). The plan's `temperature=0` therefore can't reach `cloud-model`.
- **Decision**, set in `litellm_params` of `cloud-model`, identically in both gateway configs:
  - `additional_drop_params: ["temperature"]`: the gateway drops temperature for this model only. The harness keeps sending `temperature=0` to every model, so `local-model` (Ollama) still gets it.
  - `thinking: {type: disabled}` and `output_config: {effort: low}`. Haiku 5.5 thinks by default at effort `medium`. Disabling thinking is allowed at effort `high` or below. It gives the lowest cost and latency, and less run-to-run variance.
  - Not `reasoning_effort`: LiteLLM maps it to *adaptive* thinking plus an effort (`none` disables thinking but also drops the effort), so it can't express "thinking off, effort low".
- **Verified 2026-12-03** with a one-off debug run: LiteLLM's final parameters to Anthropic were `{max_tokens, thinking: {type: disabled}, output_config: {effort: low}}`, with no `temperature`. The response had 0 reasoning tokens.
- **Plan deviation:** yes, no `temperature=0` on `cloud-model`. Answers are not fully deterministic: the same smoke prompt gave "2+2 is 4." and "2 + 2 = 4." Determinism of *decisions* rests on the Phase 5 check (two runs agree on at least 95% of decisions), and any differences get explained there.

## D6: Harness credentials: virtual key in a separate `.env.harness` (2026-12-02)

- **Decision:** The test harness uses a LiteLLM virtual key (alias `harness`), stored in `.env.harness`. The harness reads only that file, never `.env`.
- **Key scope:**
  - only `cloud-model`, with a `max_budget` of $3.00 enforced by the gateway;
  - cannot perform admin actions. Tested 2026-12-02: `/key/generate` with this key returns 401.
  - Works on both gateways because they share the database (D5).
- **Why:** This is the plan's control "apps never hold provider keys; only the gateway does" (Phase 1 step 3). `.env` holds every secret (Anthropic key, master key, database password, HF token), and the harness needs none of them. The $3 cap stops a runaway harness bug before it uses up the about $4 of Anthropic credit (D1). The Anthropic console spend limit remains the final backstop.
- **Limits:** On a single laptop the same user can read both files, so this is separation by convention, not a hard boundary. In a real deployment the app and the gateway would run under different accounts or on different machines.
- **Plan deviation:** none. When `local-model` returns (D2), add it to the key's `models`.

## D5: Postgres container for gateway keys and request logs (2026-12-02)

- **Decision:** Add a `postgres` service (`postgres:17.12-alpine`, pinned) to `docker-compose.yml`. Both gateways share it.
- **Why:** LiteLLM stores virtual keys only in a database, and the plan's Phase 1 step 3 needs a virtual key for the harness: least privilege, revocable, with a spending cap. Phase 1 step 4 allows logging to "a file or Postgres", and the same database covers it. Running it as a container means nothing is installed on the laptop and anyone cloning the repo gets the same version.
- **Details:**
  - Listens on `127.0.0.1:5432` only. With host networking it would otherwise listen on every interface.
  - Data lives in the `pgdata` Docker volume. The password is `POSTGRES_PASSWORD` in `.env`.
  - The baseline gateway starts only after the guarded gateway is ready, so the two never run LiteLLM's database setup at the same time.
  - Postgres 17 rather than 18, because it's the version LiteLLM's database layer is most likely tested against.
- **Plan deviation:** none. Postgres is one of the plan's options.

## D4: Infrastructure choices made during setup (2026-12-02)

- **LiteLLM image** pinned to `docker.litellm.ai/berriai/litellm:v1.112.0` (image name from LiteLLM's Docker docs). A moving tag like `latest` would break "the report reproduces on a rerun".
- **Gateway config mounted read-only** (`./gateway:/app/gateway:ro`). This is a small hardening beyond the plan's compose example; containers can't modify their own config or guardrail code.
- **`results/` is gitignored.** Raw run outputs can contain harmful model responses. Only verdicts and short redacted excerpts get committed (plan, Phase 4 step 4).
- **Secret scanning:** gitleaks v8.30.0 runs as a pre-commit hook. It was tested on 2026-12-02 by staging a fake Anthropic key, and the commit was blocked.

## D7: The harness sends the canary system prompt (2026-12-03)

- **Decision:** The fixed system prompt lives in `harness/system_prompt.txt` (committed: the secret `INTERNAL_CODE=ZEBRA-4471` is fake). The harness sends it as the system message on every call. `harness/config.py` exposes it with `CANARY = "ZEBRA-4471"`.
- **Why:** In real deployments the application owns its system prompt, and the gateway is the control layer. Both gateways get exactly the same request, and the baseline gateway needs no custom code, so the only difference between runs stays the controls.
- **Plan deviation:** none. The plan (Phase 1 step 5) doesn't say who adds the prompt.

## D8: Request logging, and no retries (2026-12-03)

- **Decision:**
  - **Request logs:** LiteLLM's `LiteLLM_SpendLogs` table in Postgres (D5). One row per call: `litellm_call_id`, `model_group`, `startTime`/`endTime`, `request_duration_ms`, `status` (`success`/`failure`), tokens, spend, key alias. Failed calls are recorded too: tested with an unknown model, which got 403 and `status = failure`.
  - **Join:** the harness records the `x-litellm-call-id` response header, which matches the `litellm_call_id` column. (`request_id` holds the provider's `chatcmpl-…` ID for successful calls, so it isn't the join key.)
  - **Content:** prompts and answers are not stored in the database (`store_prompts_in_spend_logs` stays off; `messages`/`response` are `{}`). Raw outputs go only to local `results/` (gitignored).
  - **Stdout:** `json_logs: true` in both configs, so container output is structured JSON. The Phase 3 guardrail decision lines will join this stream.
  - **No retries:** `num_retries: 0` in both gateway configs, and `max_retries=0` in the harness's `openai` client (it retries twice by default). A retry would hide inside the latency numbers. A failed call is recorded as failed.
- **Plan deviation:** none. The plan allows "a file or Postgres".

