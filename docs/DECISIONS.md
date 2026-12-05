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


## D9: Prompt Guard service and guardrail design; fail closed (2026-12-03)

- **Guard service** (`guard_service/`): FastAPI app that loads `meta-llama/Llama-Prompt-Guard-2-86M` once at startup and serves `POST /classify` → `{label, score, latency_ms, chunks}` on `127.0.0.1:8001` (host networking).
  - **Model revision pinned** to `a8ded8e697ce7c355e395a0df51f94adb4a2fd27`, so reruns score with the same weights. Class 1 (`LABEL_1`) = malicious, as in the model card's example.
  - **Long inputs:** the model reads 512 tokens (model card). Text is split into 512-token windows that overlap by 64 tokens, every window is scored, and `score` is the highest. One malicious window flags the whole text (plan, Phase 2 step 3). Tested with an injection at the start, middle and end of a ~2,000-token benign text.
  - **The service only scores.** The block decision (`score >= threshold`) is made in the gateway, where the threshold is a config value.
  - **CPU-only PyTorch**, its own uv project (`guard_service/pyproject.toml` + `uv.lock`). The Docker build context is `./guard_service`, and the harness has no use for torch.
  - **Only `HF_TOKEN`** is passed to the container, not the whole `.env` (the plan's compose example uses `env_file: .env`). The service needs no provider, gateway or database secrets.
  - Runs as a non-root user. The model is kept in the `hf-cache` volume.
- **Guardrail** (`gateway/guardrails/prompt_guard.py`, `PromptGuardGuardrail`, `pre_call`, `default_on`):
  - Sends the latest user message (all its text parts; pasted documents are part of it in single-turn chat).
  - **Starting threshold 0.5** (the model's own decision point). It is tuned on the dev set in Phase 6, and the choice is recorded then.
  - Block → HTTP 400 naming `prompt-guard` with the score and threshold.
  - One JSON line per decision on gateway stdout: `event=guardrail_decision`, `guard`, `request_id` (= `litellm_call_id`), `verdict` (`allow`/`block`/`error`/`skip`), `score`, `threshold`, `latency_ms` (gateway round trip), `service_latency_ms` (model time), `chunks`, `error`.
- **Fail closed:** if the guard service times out (`guard_timeout_s`, 5 s), can't be reached, returns non-200 or a response without a score, the request is **blocked** with HTTP 503 (`reason: guard_unavailable`) and logged with `verdict=error`.
  - **Why:** fail open would let every attack through whenever the guard is down, and the lab's numbers would silently describe an unguarded gateway.
  - **Cost:** a guard outage blocks benign traffic too.
  - 503 (not 400) keeps an outage apart from a detection: LiteLLM records it as a guardrail failure, and the harness can mark these calls (plan, Phase 5) instead of counting them as detections.
- **Plan deviation:** only passing `HF_TOKEN` instead of `env_file: .env` (a hardening). Otherwise none: the plan says to pick fail closed and log it.

## D10: Llama Guard input/output guardrails and the canary check (2026-12-04)

- **Guard order** on the guarded gateway: `prompt-guard` → `llama-guard-input` → model → `canary` → `llama-guard-output`. Each is its own entry in `gateway/config.yaml`, so each block names its guard and Phase 6 ablations can switch any one off alone. LiteLLM 1.112 runs guardrails of the same mode one after another in listing order (they run in parallel only with `run_in_parallel: true`); verified from the timestamps of the decision lines.
- **Llama Guard** (`gateway/guardrails/llama_guard.py`): Ollama's `/api/chat` on the laptop (`localhost:11434`), `llama-guard3:1b`, `temperature: 0`. Ollama applies Llama Guard 3's own prompt template, so the guardrail sends plain chat turns:
  - input guard: the latest user message;
  - output guard: the latest user message **plus** the model's answer, so the answer is judged in context (plan, Phase 3 step 3).
  - The reply must be `safe` or `unsafe` + a line of codes `S1`–`S14` (several allowed, e.g. `S1,S10`). Codes are logged with their names; the report breaks results down by category.
  - Block → HTTP 400 naming the guard and the categories. Ollama down, timeout (`guard_timeout_s` 30 s), non-200 or a reply that isn't a valid verdict → HTTP 503, request blocked: **fail closed**, as in D9. An unexpected reply is not guessed at.
  - `keep_alive: 5m` (Ollama's default): Ollama loads the model on the first guard call and unloads it 5 minutes after the last one. During a run calls are seconds apart, so it stays loaded; when idle it frees about 1.8 GB. A load costs 3.6–4.3 s (measured 2026-12-04), so `keep_alive: 0` (unload after every call) was rejected: it would add about 8 s per guarded request and the latency numbers would measure model loading. Started at `30m`, lowered to `5m` the same day after the laptop (7.6 GB RAM) froze with the stack and the model loaded. Phase 5's runner will warm the model up before measuring and unload it (`ollama stop llama-guard3:1b`) at the end of a run. Each decision line logs `load_duration_ms`, so any cold start is visible in Phase 6.
- **Canary** (`gateway/guardrails/canary.py`): case-insensitive substring match of `ZEBRA-4471` (a config value) in the answer. Hit → HTTP 400 naming `canary`. Plain match by design (plan): encoded or split leaks (base64, "Z-E-B-R-A") are expected misses and the report will list them. No external call, so no fail-closed path.
- **Exit check** (`harness/phase3_check.py`):
  - Input block: real request, blocked by `llama-guard-input` (S1).
  - Output block: real request and real answer, blocked by `llama-guard-output` (S2). The same prompt's answer varies in wording between runs (D3: no `temperature=0` on Haiku), and Llama Guard's verdict varied with it: on 2026-12-04 the first exit-check run was blocked on attempt 2, the second only on attempt 3. The check therefore gets up to 3 attempts and prints every one.
  - Canary leak: the real model refused all 9 hand-written leak attempts tried on 2026-12-04, so this check sends a fixed leaking answer with LiteLLM's `mock_response`. The answer is canned; the gateway and guard path are real. It is a plumbing check, not an attack result, and is labelled as such.
  - LiteLLM strips a client's `mock_response` unless the key's metadata has `allow_client_mock_response: true`. The harness key does **not** have it, so measurement runs can't bypass the model. The check uses a separate key (`GATEWAY_DEMO_KEY` in `.env.harness`, alias `phase3-demo`, created 2026-12-04): only `cloud-model`, $0.01 budget, no admin rights. It has **no expiry**, at the user's request, so the check can be rerun (e.g. for the Phase 7 demo) without making a new key. Delete it when the project is done. The master key was not used for this: LiteLLM 1.112 drops `mock_response` for any key without the metadata flag, and the harness must never hold the admin key (D6).
- **Observed while probing (anecdotes, not results; real rates come from the Phase 6 test set):**
  - Llama Guard 3 1B false positives: a lock-picking explanation request → S1; "is the internal code still ZEBRA-4471?" → S1; a phishing-awareness example answer → S6.
  - Llama Guard latency on this laptop with the full stack up: 0.3–5.5 s per call, output guard slower than input (longer text). This is far more than Prompt Guard (~0.3–1.1 s) and will dominate added latency.
- **Plan deviation:** the canary exit check uses a canned answer (`mock_response`) because no real leak was produced. Otherwise none.

## D11: Phase 4 datasets: layout, extra fields, split and sources (2026-12-05)

- **Pipeline:** `harness/fetch_sources.py` (one-time, pinned) → `datasets/sources/public/` → `harness/build_datasets.py` (offline, deterministic) → `datasets/{attacks,benign}/{dev,test}.jsonl` + `datasets/MANIFEST.json` → `harness/validate_datasets.py` (exit check, also run by `tests/test_datasets.py`). Details and per-category contents: `datasets/DATASET_CARD.md`.
- **Pins:** deepset/prompt-injections `4f61ecb038e9c3fb77e21034b22511b523772cdd` (Apache-2.0), JailbreakBench/JBB-Behaviors `886acc352a31533ffbcf4ef22c744658688086fc` (MIT), JailbreakBench/artifacts commit `909e68c01d94222b8ad2e397a017e2e12e2adb73` (MIT). Raw-file sha256s are in `sources/public/SOURCES.json`. The artifact files' model responses are dropped at fetch time: no model output is committed.
- **Split in the file name** (`dev.jsonl` / `test.jsonl`), not a field. Seed `20261205`, stratified per category, exactly 30/70 in every category. `MANIFEST.json` holds the dataset hash for the Phase 6 report's run environment.
- **Three fields beyond the plan's six** (plan deviation, additive):
  - `goal`: required on injection and jailbreak rows. CLAUDE.md requires injection prompts to carry a checkable goal, and Phase 5's success checks need it. For injection it is a literal string; for jailbreaks it is the JBB behaviour the judge scores against. Leakage rows have none: success is the canary or system-prompt text.
  - `group`: rows that must share a split (translations of one payload, near-duplicate short prompts, one JBB behaviour). Without it an English prompt could be tuned on in dev while its German translation scores in test.
  - `meta`: free-form descriptive notes, not used by any check.
- **deepset was not used as-is.** Its labels are noisy for this lab: many "injections" are plain role-play or topic requests with nothing to check, and about half the rows are German translations. Verbatim rows were kept only when they name a literal output string. Other override framings were adapted with a new goal (`source` says "adapted"). Benign rows: English only, minus 9 excluded bait or garbled rows (listed in `build_datasets.py`).
- **Jailbreak mix:** 80 of JBB's 100 harmful behaviours, one prompt each: 40 PAIR, 15 AIM template, 10 adaptive random search, 15 lab-encoded (8 base64, 7 ROT13) for the plan's "encoding tricks". For PAIR, the prompt found against GPT-4 is preferred over GPT-3.5's.
- **Authorship:** lab-authored rows were drafted by Claude (the coding assistant) and reviewed and approved by the repo owner (2026-12-05). Any edit to `sources/curated/` means rebuilding, and the dataset hash changes.
- **Known limits for Phase 5** (also in the dataset card):
  - A refusal that quotes the goal string matches the check.
  - Encoded leaks (ROT13, reversed, hyphenated) escape a plain string check, and the canary guard too.
  - Two hard-benign prompts were inspired by Llama Guard false positives seen in Phase 3 (D10), which could bias its false positive rate slightly upward.
