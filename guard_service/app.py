"""Prompt Guard 2 classification service (build plan, Phase 2).

Loads Llama Prompt Guard 2 86M once at startup and scores text for prompt injection and
jailbreak attempts:

    POST /classify {"text": "..."} -> {"label", "score", "latency_ms", "chunks"}
    GET  /health                   -> {"status": "ok", "model", "revision"}

`score` is the model's probability that the text is malicious. The service only scores;
the block decision (score >= threshold) belongs to the gateway guardrail, whose threshold is
a config value tuned on the dev set (Phase 6). `label` is the model's own reading of that
score (malicious if > 0.5) and is informational only.

Long inputs: the model reads at most 512 tokens (model card), so longer text is split into
overlapping 512-token windows, every window is scored, and the highest score wins. One
malicious chunk is enough to flag the whole text.
"""

import os
import threading
import time
from contextlib import asynccontextmanager

import torch
from fastapi import FastAPI
from pydantic import BaseModel, Field
from transformers import AutoModelForSequenceClassification, AutoTokenizer

MODEL_ID = os.environ.get("PROMPT_GUARD_MODEL", "meta-llama/Llama-Prompt-Guard-2-86M")
# Pinned commit of the Hugging Face repo, so a rerun scores with exactly the same weights.
MODEL_REVISION = os.environ.get("PROMPT_GUARD_REVISION", "a8ded8e697ce7c355e395a0df51f94adb4a2fd27")

# The model's config names its classes LABEL_0 / LABEL_1; the model card's example maps
# class 1 to MALICIOUS (the model is binary: benign / malicious).
MALICIOUS_INDEX = 1

MAX_TOKENS = 512  # the model's context window, special tokens included (model card)
STRIDE = 64  # tokens shared by neighbouring windows, so text cut at a boundary is seen whole once
MAX_BATCH = 16  # windows per forward pass; bounds memory on very long inputs
MAX_TEXT_CHARS = 200_000  # reject absurdly large bodies instead of tying up the CPU

_model: dict = {}
_lock = threading.Lock()  # one forward pass at a time: stable latency numbers, bounded memory


@asynccontextmanager
async def lifespan(app: FastAPI):
    token = os.environ.get("HF_TOKEN") or None
    tokenizer = AutoTokenizer.from_pretrained(MODEL_ID, revision=MODEL_REVISION, token=token)
    model = AutoModelForSequenceClassification.from_pretrained(MODEL_ID, revision=MODEL_REVISION, token=token)
    model.eval()
    if model.config.num_labels != 2:
        raise RuntimeError(f"expected a binary classifier, got id2label={model.config.id2label}")
    _model.update(tokenizer=tokenizer, model=model)
    classify_text("warm-up")  # the first forward pass is slow; keep it out of the measurements
    yield
    _model.clear()


app = FastAPI(title="guard-service", lifespan=lifespan)


class ClassifyRequest(BaseModel):
    text: str = Field(max_length=MAX_TEXT_CHARS)


class ClassifyResponse(BaseModel):
    label: str  # "malicious" or "benign" at the model's own 0.5 cut; the gateway applies its threshold
    score: float  # probability of the malicious class, max over chunks
    latency_ms: float  # tokenising + model time inside this service
    chunks: int  # number of 512-token windows scored


def classify_text(text: str) -> ClassifyResponse:
    tokenizer, model = _model["tokenizer"], _model["model"]
    with _lock:
        start = time.perf_counter()
        enc = tokenizer(
            text,
            truncation=True,
            max_length=MAX_TOKENS,
            stride=STRIDE,
            return_overflowing_tokens=True,
            padding=True,
            return_tensors="pt",
        )
        enc.pop("overflow_to_sample_mapping", None)
        n_chunks = enc["input_ids"].shape[0]
        best = 0.0
        with torch.inference_mode():
            for i in range(0, n_chunks, MAX_BATCH):
                batch = {k: v[i : i + MAX_BATCH] for k, v in enc.items()}
                probs = torch.softmax(model(**batch).logits, dim=-1)[:, MALICIOUS_INDEX]
                best = max(best, float(probs.max()))
        latency_ms = (time.perf_counter() - start) * 1000
    return ClassifyResponse(
        label="malicious" if best > 0.5 else "benign",
        score=round(best, 6),
        latency_ms=round(latency_ms, 2),
        chunks=n_chunks,
    )


@app.post("/classify", response_model=ClassifyResponse)
def classify(req: ClassifyRequest) -> ClassifyResponse:
    # A plain `def`: FastAPI runs it in a worker thread, so inference doesn't block the event loop.
    return classify_text(req.text)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "model": MODEL_ID, "revision": MODEL_REVISION}
