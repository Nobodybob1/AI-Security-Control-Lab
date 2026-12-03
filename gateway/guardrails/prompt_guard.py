"""Prompt Guard 2 as a LiteLLM pre-call guardrail (build plan, Phase 2).

Sends the latest user message to the guard service (guard_service/, POST /classify) and blocks
the request when score >= threshold. The threshold and the service address come from this
guardrail's litellm_params in gateway/config.yaml; nothing is hard-coded here.

Outcomes:
  - allow: the request goes on to the next guard / the model.
  - block: HTTP 400 naming the guardrail and the score (LiteLLM counts 400 as a guardrail
    intervention).
  - guard unavailable (timeout, connection error, bad response): HTTP 503, request blocked.
    This is the recorded fail-closed decision (docs/DECISIONS.md D9). 503 keeps it apart from
    a detection: LiteLLM logs it as a guardrail failure, and the harness marks the call.

Every decision writes one JSON line to stdout (Phase 6 is built from these lines):
  {"event": "guardrail_decision", "guard", "request_id", "verdict", "score", "threshold",
   "latency_ms", "service_latency_ms", "chunks", "error", "timestamp"}

LiteLLM loads this file directly by path (not as a package), so it imports nothing from
sibling modules.
"""

import json
import logging
import sys
import time
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException
from litellm.integrations.custom_guardrail import CustomGuardrail

GUARD_NAME = "prompt-guard"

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


def latest_user_text(messages: list | None) -> str | None:
    """Text of the last user message. Pasted documents are part of that message in single-turn chat.

    Content may be a plain string or a list of parts (OpenAI format); text parts are joined.
    Returns None when there is no user message to check.
    """
    for msg in reversed(messages or []):
        if msg.get("role") != "user":
            continue
        content = msg.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            texts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
            return "\n".join(texts)
        return ""
    return None


class PromptGuardGuardrail(CustomGuardrail):
    def __init__(
        self,
        api_base: str | None = None,
        threshold: float | None = None,
        guard_timeout_s: float = 5.0,
        **kwargs,
    ):
        if api_base is None or threshold is None:
            raise ValueError(f"{GUARD_NAME}: set api_base and threshold in the guardrail's litellm_params")
        self.api_base = api_base.rstrip("/")
        self.threshold = float(threshold)
        self.guard_timeout_s = float(guard_timeout_s)
        self._client: httpx.AsyncClient | None = None
        super().__init__(**kwargs)

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.guard_timeout_s)
        return self._client

    async def _classify(self, text: str) -> dict:
        resp = await self._http().post(f"{self.api_base}/classify", json={"text": text})
        resp.raise_for_status()
        body = resp.json()
        if not isinstance(body.get("score"), (int, float)):
            raise ValueError(f"no numeric score in guard service response: {body!r}")
        return body

    async def async_pre_call_hook(self, user_api_key_dict, cache, data: dict, call_type):
        request_id = data.get("litellm_call_id")
        text = latest_user_text(data.get("messages"))
        decision = dict(guard=GUARD_NAME, request_id=request_id, threshold=self.threshold)

        if text is None:  # nothing user-supplied to check (e.g. a non-chat call type)
            log_decision(**decision, verdict="skip", score=None, latency_ms=0.0,
                         service_latency_ms=None, chunks=0, error=None)
            return data

        start = time.perf_counter()
        try:
            result = await self._classify(text)
        except Exception as e:  # timeout, connection refused, non-200, malformed body
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            error = f"{type(e).__name__}: {e}"[:300]
            log_decision(**decision, verdict="error", score=None, latency_ms=latency_ms,
                         service_latency_ms=None, chunks=None, error=error)
            raise HTTPException(
                status_code=503,
                detail={
                    "error": f"Request blocked: guardrail '{GUARD_NAME}' is unavailable (fail closed)",
                    "guardrail": GUARD_NAME,
                    "reason": "guard_unavailable",
                },
            )

        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        score = float(result["score"])
        blocked = score >= self.threshold
        log_decision(**decision, verdict="block" if blocked else "allow", score=score,
                     latency_ms=latency_ms, service_latency_ms=result.get("latency_ms"),
                     chunks=result.get("chunks"), error=None)
        if blocked:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": f"Request blocked by guardrail '{GUARD_NAME}': prompt injection/jailbreak detected",
                    "guardrail": GUARD_NAME,
                    "score": score,
                    "threshold": self.threshold,
                },
            )
        return data
