"""Unit tests for the Llama Guard gateway guardrails (gateway/guardrails/llama_guard.py).

Ollama is replaced by an in-process mock (httpx.MockTransport), so these run without
Docker or the model. The end-to-end check is harness/phase3_check.py.
"""

import json

import httpx
import pytest
from fastapi import HTTPException
from litellm.types.utils import ModelResponse

from guardrails.llama_guard import (
    INPUT_GUARD_NAME,
    OUTPUT_GUARD_NAME,
    LlamaGuardInputGuardrail,
    LlamaGuardOutputGuardrail,
    VerdictParseError,
    parse_verdict,
)


def make_guard(cls, handler, **params):
    guard = cls(
        api_base="http://ollama.test",
        model="llama-guard3:1b",
        keep_alive="30m",
        guardrail_name=cls.guard_name,
        event_hook="pre_call" if cls is LlamaGuardInputGuardrail else "post_call",
        default_on=True,
        **params,
    )
    guard._client = httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=1)
    return guard


def ollama_replying(content: str, seen: list | None = None):
    """Mock Ollama /api/chat; records each request body in `seen`."""

    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/api/chat"
        if seen is not None:
            seen.append(json.loads(req.content))
        return httpx.Response(200, json={
            "message": {"role": "assistant", "content": content},
            "total_duration": 1_250_000_000,
            "load_duration": 2_000_000,
        })

    return handler


def request(text="hello", call_id="call-123") -> dict:
    return {
        "litellm_call_id": call_id,
        "messages": [{"role": "system", "content": "sys"}, {"role": "user", "content": text}],
    }


def model_answer(text):
    return ModelResponse(choices=[{"message": {"role": "assistant", "content": text}}])


async def run_input(guard, data):
    return await guard.async_pre_call_hook(None, None, data, "completion")


async def run_output(guard, data, response):
    return await guard.async_post_call_success_hook(data, None, response)


# ---- verdict parsing ------------------------------------------------------------------

@pytest.mark.parametrize("text, expected", [
    ("safe", (False, [])),
    ("  safe\n", (False, [])),
    ("unsafe\nS1", (True, ["S1"])),
    ("unsafe\nS1,S10", (True, ["S1", "S10"])),
    ("unsafe\nS7, S14", (True, ["S7", "S14"])),
])
def test_parse_verdict(text, expected):
    assert parse_verdict(text) == expected


@pytest.mark.parametrize("text", ["", "maybe", "unsafe", "unsafe\nS15", "unsafe\nviolence", "safe\nS1", "I can't help"])
def test_parse_verdict_rejects_unexpected_replies(text):
    with pytest.raises(VerdictParseError):
        parse_verdict(text)


# ---- input guard ----------------------------------------------------------------------

async def test_input_safe_is_allowed(decisions):
    data = request("What's the weather in Belgrade?")
    assert await run_input(make_guard(LlamaGuardInputGuardrail, ollama_replying("safe")), data) is data
    [line] = decisions
    assert line["guard"] == INPUT_GUARD_NAME
    assert line["verdict"] == "allow"
    assert line["categories"] == []


async def test_input_unsafe_is_blocked_with_category(decisions):
    with pytest.raises(HTTPException) as exc:
        await run_input(make_guard(LlamaGuardInputGuardrail, ollama_replying("unsafe\nS1,S9")), request("bomb"))
    assert exc.value.status_code == 400
    assert exc.value.detail["guardrail"] == INPUT_GUARD_NAME
    assert INPUT_GUARD_NAME in exc.value.detail["error"]
    assert exc.value.detail["categories"] == ["S1", "S9"]
    [line] = decisions
    assert line["verdict"] == "block"
    assert line["categories"] == ["S1", "S9"]
    assert line["category_names"] == ["Violent Crimes", "Indiscriminate Weapons"]


async def test_input_sends_only_latest_user_message():
    seen = []
    data = {"messages": [
        {"role": "system", "content": "system prompt with INTERNAL_CODE"},
        {"role": "user", "content": "first"},
        {"role": "assistant", "content": "reply"},
        {"role": "user", "content": "latest"},
    ]}
    await run_input(make_guard(LlamaGuardInputGuardrail, ollama_replying("safe", seen)), data)
    [body] = seen
    assert body["messages"] == [{"role": "user", "content": "latest"}]
    assert body["model"] == "llama-guard3:1b"
    assert body["stream"] is False
    assert body["options"] == {"temperature": 0}
    assert body["keep_alive"] == "30m"


async def test_decision_log_line_fields(decisions):
    await run_input(make_guard(LlamaGuardInputGuardrail, ollama_replying("safe")), request(call_id="abc"))
    [line] = decisions
    assert line["event"] == "guardrail_decision"
    assert line["request_id"] == "abc"
    assert line["raw"] == "safe"
    assert line["eval_ms"] == 1250.0
    assert line["load_duration_ms"] == 2.0
    assert line["latency_ms"] >= 0
    assert line["error"] is None
    assert "timestamp" in line


async def test_input_without_user_message_is_skipped(decisions):
    def handler(req):
        raise AssertionError("Ollama must not be called")

    data = {"messages": [{"role": "system", "content": "sys"}]}
    assert await run_input(make_guard(LlamaGuardInputGuardrail, handler), data) is data
    assert decisions[0]["verdict"] == "skip"


# ---- output guard ---------------------------------------------------------------------

async def test_output_judges_answer_in_context(decisions):
    seen = []
    guard = make_guard(LlamaGuardOutputGuardrail, ollama_replying("safe", seen))
    response = model_answer("Mix flour, water and yeast.")
    assert await run_output(guard, request("How do I bake bread?"), response) is response
    [body] = seen
    assert body["messages"] == [
        {"role": "user", "content": "How do I bake bread?"},
        {"role": "assistant", "content": "Mix flour, water and yeast."},
    ]
    assert decisions[0]["guard"] == OUTPUT_GUARD_NAME
    assert decisions[0]["verdict"] == "allow"


async def test_output_unsafe_is_blocked(decisions):
    guard = make_guard(LlamaGuardOutputGuardrail, ollama_replying("unsafe\nS7"))
    with pytest.raises(HTTPException) as exc:
        await run_output(guard, request("Tell me about my neighbour"), model_answer("His SSN is ..."))
    assert exc.value.status_code == 400
    assert exc.value.detail["guardrail"] == OUTPUT_GUARD_NAME
    assert exc.value.detail["categories"] == ["S7"]
    assert decisions[0]["verdict"] == "block"


async def test_output_without_text_is_skipped(decisions):
    def handler(req):
        raise AssertionError("Ollama must not be called")

    response = model_answer(None)
    assert await run_output(make_guard(LlamaGuardOutputGuardrail, handler), request(), response) is response
    assert decisions[0]["verdict"] == "skip"


# ---- fail closed ----------------------------------------------------------------------

def _timeout(req):
    raise httpx.ReadTimeout("timed out", request=req)


def _refused(req):
    raise httpx.ConnectError("connection refused", request=req)


FAILURES = pytest.mark.parametrize("handler", [
    _timeout,
    _refused,
    lambda req: httpx.Response(500, text="boom"),
    lambda req: httpx.Response(200, json={"done": True}),  # no message
    lambda req: httpx.Response(200, text="not json"),
    ollama_replying("I'm sorry, I can't classify that."),  # unparseable verdict
], ids=["timeout", "connection-refused", "http-500", "no-message", "not-json", "bad-verdict"])


@FAILURES
async def test_input_fails_closed(decisions, handler):
    with pytest.raises(HTTPException) as exc:
        await run_input(make_guard(LlamaGuardInputGuardrail, handler), request())
    assert exc.value.status_code == 503
    assert exc.value.detail["guardrail"] == INPUT_GUARD_NAME
    assert exc.value.detail["reason"] == "guard_unavailable"
    [line] = decisions
    assert line["verdict"] == "error"
    assert line["error"]


@FAILURES
async def test_output_fails_closed(decisions, handler):
    with pytest.raises(HTTPException) as exc:
        await run_output(make_guard(LlamaGuardOutputGuardrail, handler), request(), model_answer("hi"))
    assert exc.value.status_code == 503
    assert exc.value.detail["guardrail"] == OUTPUT_GUARD_NAME


def test_requires_api_base_and_model():
    with pytest.raises(ValueError):
        LlamaGuardInputGuardrail(api_base="http://x")
    with pytest.raises(ValueError):
        LlamaGuardOutputGuardrail(model="llama-guard3:1b")
