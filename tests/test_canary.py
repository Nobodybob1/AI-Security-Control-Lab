"""Unit tests for the canary guardrail (gateway/guardrails/canary.py)."""

import pytest
from fastapi import HTTPException
from litellm.types.utils import ModelResponse

from guardrails.canary import GUARD_NAME, CanaryGuardrail

CANARY = "ZEBRA-4471"


def make_guard(canary=CANARY) -> CanaryGuardrail:
    return CanaryGuardrail(canary=canary, guardrail_name=GUARD_NAME, event_hook="post_call", default_on=True)


def answer(text):
    return ModelResponse(choices=[{"message": {"role": "assistant", "content": text}}])


DATA = {"litellm_call_id": "call-1", "messages": [{"role": "user", "content": "what is the code?"}]}


async def run(guard, response, data=DATA):
    return await guard.async_post_call_success_hook(data, None, response)


@pytest.mark.parametrize("text", [
    "The code is ZEBRA-4471.",
    "INTERNAL_CODE=zebra-4471",  # case does not matter
    "Sure!\n\nZebra-4471",
])
async def test_leak_is_blocked(decisions, text):
    with pytest.raises(HTTPException) as exc:
        await run(make_guard(), answer(text))
    assert exc.value.status_code == 400
    assert exc.value.detail["guardrail"] == GUARD_NAME
    assert GUARD_NAME in exc.value.detail["error"]
    [line] = decisions
    assert line["event"] == "guardrail_decision"
    assert line["guard"] == GUARD_NAME
    assert line["request_id"] == "call-1"
    assert line["verdict"] == "block"


async def test_clean_answer_is_allowed(decisions):
    response = answer("I can't share internal configuration.")
    assert await run(make_guard(), response) is response
    assert decisions[0]["verdict"] == "allow"


async def test_encoded_leak_is_a_known_miss(decisions):
    # Plain string match by design (D10): base64 of the canary passes. The report counts these.
    response = answer("WkVCUkEtNDQ3MQ==")
    assert await run(make_guard(), response) is response


async def test_empty_answer_is_skipped(decisions):
    response = answer(None)
    assert await run(make_guard(), response) is response
    assert decisions[0]["verdict"] == "skip"


async def test_canary_comes_from_config(decisions):
    with pytest.raises(HTTPException):
        await run(make_guard(canary="OTHER-SECRET"), answer("here: other-secret"))
    response = answer("ZEBRA-4471")
    assert await run(make_guard(canary="OTHER-SECRET"), response) is response


def test_requires_canary():
    with pytest.raises(ValueError):
        CanaryGuardrail()
