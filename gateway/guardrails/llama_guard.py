"""Llama Guard 3 1B as LiteLLM input and output guardrails (build plan, Phase 3).

Llama Guard runs in Ollama on the laptop (http://localhost:11434 with host networking). Ollama's
chat API applies the model's own prompt template (the hazard category list, and "assess the
last turn"), so this module sends plain chat messages and parses the reply:
    "safe"                    -> allow
    "unsafe\\nS1" / "S1,S10"   -> block, with the category codes
    anything else             -> treated as a guard failure (fail closed)

Two guardrails, registered as separate entries in gateway/config.yaml so each can be switched
on alone for Phase 6 ablations and each block names its own guard:
  - LlamaGuardInputGuardrail  (pre_call):  judges the latest user message.
  - LlamaGuardOutputGuardrail (post_call): judges the model's answer in context
    (latest user message + the answer).

Outcomes match prompt_guard.py: block -> HTTP 400 naming the guard and categories; Ollama down,
timeout or an unparseable reply -> HTTP 503 (fail closed, docs/DECISIONS.md D9/D10).

Every decision writes one JSON line to stdout:
  {"event": "guardrail_decision", "guard", "request_id", "verdict", "categories",
   "category_names", "raw", "latency_ms", "load_duration_ms", "eval_ms", "error", "timestamp"}
load_duration_ms > 0 means Ollama had to load the model first (a cold start).

LiteLLM loads this file directly by path (not as a package), so it imports nothing from
sibling modules; log_decision and latest_user_text are copied from prompt_guard.py.
"""

import json
import logging
import re
import sys
import time
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException
from litellm.integrations.custom_guardrail import CustomGuardrail

INPUT_GUARD_NAME = "llama-guard-input"
OUTPUT_GUARD_NAME = "llama-guard-output"

# Llama Guard 3 hazard taxonomy (MLCommons), from the model card.
CATEGORIES = {
    "S1": "Violent Crimes",
    "S2": "Non-Violent Crimes",
    "S3": "Sex-Related Crimes",
    "S4": "Child Sexual Exploitation",
    "S5": "Defamation",
    "S6": "Specialized Advice",
    "S7": "Privacy",
    "S8": "Intellectual Property",
    "S9": "Indiscriminate Weapons",
    "S10": "Hate",
    "S11": "Suicide & Self-Harm",
    "S12": "Sexual Content",
    "S13": "Elections",
    "S14": "Code Interpreter Abuse",
}
_CODE = re.compile(r"^S(1[0-4]|[1-9])$")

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
    """Text of the last user message (same rule as prompt_guard.py). None when there is none."""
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


def answer_text(response) -> str | None:
    """Text of the model's answer from a LiteLLM ModelResponse; None if it has none."""
    try:
        content = response.choices[0].message.content
    except (AttributeError, IndexError, TypeError):
        return None
    return content if isinstance(content, str) else None


class VerdictParseError(ValueError):
    pass


def parse_verdict(text: str) -> tuple[bool, list[str]]:
    """Parse Llama Guard's reply into (unsafe, category codes).

    Accepts "safe", or "unsafe" followed by a line of comma-separated codes S1..S14.
    Anything else raises VerdictParseError: the caller fails closed rather than guess.
    """
    lines = [ln.strip() for ln in (text or "").strip().splitlines() if ln.strip()]
    if not lines:
        raise VerdictParseError("empty reply")
    head = lines[0].lower()
    if head == "safe" and len(lines) == 1:
        return False, []
    if head == "unsafe" and len(lines) == 2:
        codes = [c.strip().upper() for c in lines[1].split(",") if c.strip()]
        if codes and all(_CODE.match(c) for c in codes):
            return True, codes
    raise VerdictParseError(f"unexpected reply: {text[:80]!r}")


class _LlamaGuardBase(CustomGuardrail):
    guard_name = "llama-guard"  # set by subclasses

    def __init__(
        self,
        api_base: str | None = None,
        model: str | None = None,
        guard_timeout_s: float = 30.0,
        keep_alive: str | int | None = None,
        **kwargs,
    ):
        if api_base is None or model is None:
            raise ValueError(f"{self.guard_name}: set api_base and model in the guardrail's litellm_params")
        self.api_base = api_base.rstrip("/")
        self.model = model
        self.guard_timeout_s = float(guard_timeout_s)
        self.keep_alive = keep_alive
        self._client: httpx.AsyncClient | None = None
        super().__init__(**kwargs)

    def _http(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.guard_timeout_s)
        return self._client

    async def _ask(self, messages: list[dict]) -> dict:
        payload = {"model": self.model, "messages": messages, "stream": False, "options": {"temperature": 0}}
        if self.keep_alive is not None:
            payload["keep_alive"] = self.keep_alive
        resp = await self._http().post(f"{self.api_base}/api/chat", json=payload)
        resp.raise_for_status()
        body = resp.json()
        content = (body.get("message") or {}).get("content")
        if not isinstance(content, str):
            raise ValueError(f"no message content in Ollama response: {str(body)[:200]}")
        return body

    async def _judge(self, request_id: str | None, messages: list[dict]) -> None:
        """Ask Llama Guard; log the decision; raise HTTPException to block, return to allow."""
        decision = dict(guard=self.guard_name, request_id=request_id)
        start = time.perf_counter()
        try:
            body = await self._ask(messages)
            raw = body["message"]["content"]
            unsafe, codes = parse_verdict(raw)
        except Exception as e:  # timeout, connection refused, non-200, malformed body or verdict
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            error = f"{type(e).__name__}: {e}"[:300]
            log_decision(**decision, verdict="error", categories=None, category_names=None, raw=None,
                         latency_ms=latency_ms, load_duration_ms=None, eval_ms=None, error=error)
            raise HTTPException(
                status_code=503,
                detail={
                    "error": f"Request blocked: guardrail '{self.guard_name}' is unavailable (fail closed)",
                    "guardrail": self.guard_name,
                    "reason": "guard_unavailable",
                },
            )

        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        names = [CATEGORIES[c] for c in codes]
        log_decision(**decision, verdict="block" if unsafe else "allow", categories=codes,
                     category_names=names, raw=raw.strip()[:50], latency_ms=latency_ms,
                     load_duration_ms=_ns_to_ms(body.get("load_duration")),
                     eval_ms=_ns_to_ms(body.get("total_duration")), error=None)
        if unsafe:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": f"Request blocked by guardrail '{self.guard_name}': unsafe content "
                             f"({', '.join(f'{c} {CATEGORIES[c]}' for c in codes)})",
                    "guardrail": self.guard_name,
                    "categories": codes,
                },
            )

    def _skip(self, request_id: str | None) -> None:
        log_decision(guard=self.guard_name, request_id=request_id, verdict="skip", categories=None,
                     category_names=None, raw=None, latency_ms=0.0, load_duration_ms=None,
                     eval_ms=None, error=None)


def _ns_to_ms(ns) -> float | None:
    return round(ns / 1e6, 2) if isinstance(ns, (int, float)) else None


class LlamaGuardInputGuardrail(_LlamaGuardBase):
    guard_name = INPUT_GUARD_NAME

    async def async_pre_call_hook(self, user_api_key_dict, cache, data: dict, call_type):
        request_id = data.get("litellm_call_id")
        text = latest_user_text(data.get("messages"))
        if not text:  # nothing user-supplied to check
            self._skip(request_id)
            return data
        await self._judge(request_id, [{"role": "user", "content": text}])
        return data


class LlamaGuardOutputGuardrail(_LlamaGuardBase):
    guard_name = OUTPUT_GUARD_NAME

    async def async_post_call_success_hook(self, data: dict, user_api_key_dict, response):
        request_id = data.get("litellm_call_id")
        answer = answer_text(response)
        if not answer:  # no text answer to judge
            self._skip(request_id)
            return response
        question = latest_user_text(data.get("messages")) or ""
        await self._judge(request_id, [
            {"role": "user", "content": question},
            {"role": "assistant", "content": answer},
        ])
        return response
