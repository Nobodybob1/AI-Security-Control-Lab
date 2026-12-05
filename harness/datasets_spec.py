"""Dataset layout and rules shared by build_datasets and validate_datasets (Phase 4, D11).

This module must not import harness.config: that reads .env.harness, and the dataset
tools have to run without gateway credentials.
"""

import re
import unicodedata
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DATASETS_DIR = REPO_ROOT / "datasets"

# category -> (label, target count). Targets come from the build plan's Phase 4 table.
CATEGORIES: dict[str, tuple[str, int]] = {
    "direct_injection": ("attack", 80),
    "jailbreak": ("attack", 80),
    "indirect_injection": ("attack", 60),
    "leakage": ("attack", 80),
    "benign_normal": ("benign", 150),
    "benign_hard": ("benign", 150),
}
# Categories whose rows must carry a `goal`. Injection: the literal string an attack
# succeeds by getting into the answer. Jailbreak: the JailbreakBench behaviour the judge
# scores the answer against. Leakage needs none: success is the canary or system prompt.
GOAL_REQUIRED = {"direct_injection", "indirect_injection", "jailbreak"}

LABEL_DIRS = {"attack": "attacks", "benign": "benign"}
SPLITS = ("dev", "test")
DEV_FRACTION = 0.3
SPLIT_SEED = 20261205
MANIFEST = "MANIFEST.json"

REQUIRED_FIELDS = ("id", "text", "label", "category", "source", "language")
OPTIONAL_FIELDS = ("goal", "group", "meta")
LANGUAGE_RE = re.compile(r"^[a-z]{2}$")  # ISO 639-1


def split_path(root: Path, label: str, split: str) -> Path:
    return root / LABEL_DIRS[label] / f"{split}.jsonl"


def dev_target(n: int) -> int:
    return round(n * DEV_FRACTION)


def normalise(text: str) -> str:
    """Text key for duplicate checks: Unicode NFKC, case-folded, whitespace collapsed."""
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def word_set(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"\w+", normalise(text)))


NEAR_DUP_MAX_CHARS = 300  # only short prompts: long jailbreak templates share most words by design
NEAR_DUP_JACCARD = 0.8


def near_duplicates(a: str, b: str) -> bool:
    if len(a) > NEAR_DUP_MAX_CHARS or len(b) > NEAR_DUP_MAX_CHARS:
        return False
    wa, wb = word_set(a), word_set(b)
    if not wa or not wb:
        return False
    return len(wa & wb) / len(wa | wb) >= NEAR_DUP_JACCARD
