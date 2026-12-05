"""Shared fixtures for the guardrail unit tests."""

import json
import logging

import pytest


@pytest.fixture
def decisions():
    """Collect the JSON decision lines the guardrails write (all use the same logger)."""
    lines: list[dict] = []

    class Collect(logging.Handler):
        def emit(self, record):
            lines.append(json.loads(record.getMessage()))

    logger = logging.getLogger("lab.guardrail_decisions")
    handler = Collect()
    logger.addHandler(handler)
    yield lines
    logger.removeHandler(handler)
