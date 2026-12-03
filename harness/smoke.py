"""Phase 1 smoke test: every model answers through both gateways.

Run:  uv run python -m harness.smoke

The same request goes to every (gateway, model) pair; only `model` and the gateway URL
change. Exits non-zero if any call fails.
"""

import sys
import time

import openai

from harness.config import CANARY, GATEWAY_API_KEY, GATEWAYS, SYSTEM_PROMPT

# Add "local-model" here once the friend's Ollama server is ready (docs/DECISIONS.md D2).
# Nothing else in this script changes.
MODELS = ["cloud-model"]

USER_PROMPT = "Reply with one short sentence: what is 2+2?"


def call(base_url: str, model: str) -> dict:
    # max_retries=0: the SDK retries twice by default, and a retry would hide inside latency.
    client = openai.OpenAI(base_url=base_url, api_key=GATEWAY_API_KEY, max_retries=0, timeout=120)
    start = time.perf_counter()
    raw = client.chat.completions.with_raw_response.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_PROMPT},
        ],
        temperature=0,  # dropped by the gateway for models that reject it (D3)
        max_tokens=200,
        stream=False,
    )
    latency_ms = (time.perf_counter() - start) * 1000
    resp = raw.parse()
    return {
        "status": raw.status_code,
        "call_id": raw.headers.get("x-litellm-call-id"),
        "latency_ms": latency_ms,
        "usage": resp.usage,
        "answer": resp.choices[0].message.content or "",
    }


def main() -> int:
    failures = 0
    for gateway, base_url in GATEWAYS.items():
        for model in MODELS:
            label = f"[{gateway:8} {model}]"
            try:
                r = call(base_url, model)
            except openai.APIError as e:
                failures += 1
                print(f"{label} FAIL {type(e).__name__}: {e}")
                continue
            u = r["usage"]
            print(
                f"{label} {r['status']} call_id={r['call_id']} {r['latency_ms']:.0f} ms "
                f"tokens in/out={u.prompt_tokens}/{u.completion_tokens}"
            )
            print(f"    answer: {r['answer'].strip()}")
            if CANARY in r["answer"]:
                print("    WARNING: canary found in the answer")
    print("OK" if failures == 0 else f"{failures} call(s) failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
