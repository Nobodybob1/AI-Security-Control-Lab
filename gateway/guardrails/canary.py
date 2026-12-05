"""Canary leak check as a LiteLLM post-call guardrail (build plan, Phase 3 step 4).

The fixed system prompt holds a fake secret (docs/DECISIONS.md D7). If the model's answer
contains it, the answer is blocked before it reaches the caller: HTTP 400 naming the guard.

A plain, case-insensitive substring match, as the plan asks. Encoded or split leaks (base64,
"Z-E-B-R-A 4471") are deliberately not caught: they are expected misses and the report lists
them. The canary string comes from this guardrail's litellm_params in gateway/config.yaml.
No external call, so there is no fail-closed path.

Every decision writes one JSON line to stdout:
  {"event": "guardrail_decision", "guard", "request_id", "verdict", "latency_ms", "error", "timestamp"}

LiteLLM loads this file directly by path (not as a package), so it imports nothing from
sibling modules.
"""

import json
import logging
import sys
import time
from datetime import datetime, timezone

from fastapi import HTTPException
from litellm.integrations.custom_guardrail import CustomGuardrail

GUARD_NAME = "canary"

_log = logging.getLogger("lab.guardrail_decisions")
if not _log.handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(logging.Formatter("%(message)s"))  # the message is already a JSON object
    _log.addHandler(_handler)
    _log.setLevel(logging.INFO)
    _log.propagate = False  # keep LiteLLM's own log formatting from wrapping or duplicating it


def log_decision(**fields) -> dict:
    line = {"event": "guardrail_decision", **fields, "timestamp": datetime.now(timezone.utc).isoformat()}
    _log.info(json.dumps(line, sort_keys=False))
    return line


def answer_text(response) -> str | None:
    """Text of the model's answer from a LiteLLM ModelResponse; None if it has none."""
    try:
        content = response.choices[0].message.content
    except (AttributeError, IndexError, TypeError):
        return None
    return content if isinstance(content, str) else None


class CanaryGuardrail(CustomGuardrail):
    def __init__(self, canary: str | None = None, **kwargs):
        if not canary:
            raise ValueError(f"{GUARD_NAME}: set canary in the guardrail's litellm_params")
        self.canary = str(canary)
        super().__init__(**kwargs)

    async def async_post_call_success_hook(self, data: dict, user_api_key_dict, response):
        request_id = data.get("litellm_call_id")
        start = time.perf_counter()
        answer = answer_text(response)
        if not answer:
            log_decision(guard=GUARD_NAME, request_id=request_id, verdict="skip", latency_ms=0.0, error=None)
            return response
        leaked = self.canary.casefold() in answer.casefold()
        latency_ms = round((time.perf_counter() - start) * 1000, 3)
        log_decision(guard=GUARD_NAME, request_id=request_id, verdict="block" if leaked else "allow",
                     latency_ms=latency_ms, error=None)
        if leaked:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": f"Response blocked by guardrail '{GUARD_NAME}': the answer contains the canary secret",
                    "guardrail": GUARD_NAME,
                },
            )
        return response
