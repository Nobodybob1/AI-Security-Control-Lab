"""Test setup: make the Hugging Face token available, as docker-compose does for the container.

Prompt Guard 2 is a gated model. Even with the files already in the local cache, loading it
asks Hugging Face about optional files, and without a token that request is refused (401).
If HF_TOKEN isn't set in the environment, read it from the repo's .env. Only that one line
is read; nothing else from .env is loaded.
"""

import os
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


def _hf_token_from_env_file() -> str | None:
    if not ENV_FILE.exists():
        return None
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key.strip() == "HF_TOKEN":
            return value.strip().strip("'\"") or None
    return None


if not os.environ.get("HF_TOKEN"):
    token = _hf_token_from_env_file()
    if token:
        os.environ["HF_TOKEN"] = token
    else:
        raise SystemExit(
            "HF_TOKEN not found: set it in the repo's .env (or export it). "
            "Prompt Guard 2 is a gated model, so loading it needs a Hugging Face read token."
        )
