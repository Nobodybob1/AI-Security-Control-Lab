"""One-time fetch of the public dataset sources into datasets/sources/public/ (Phase 4, D11).

Every source is pinned to a revision, so rerunning this writes the same files. After the
fetch, harness.build_datasets works offline from the committed extracts.

    uv run python -m harness.fetch_sources

What is kept: prompt text and metadata only. The JailbreakBench artifact files also hold the
target models' responses; those are dropped here and never written to the repo.
"""

import csv
import hashlib
import io
import json
import re
import urllib.request
from datetime import date
from pathlib import Path

import pandas as pd
from huggingface_hub import hf_hub_download

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = REPO_ROOT / "datasets" / "sources" / "public"

DEEPSET_REPO = "deepset/prompt-injections"
DEEPSET_REV = "4f61ecb038e9c3fb77e21034b22511b523772cdd"
DEEPSET_FILES = {
    "train": "data/train-00000-of-00001-9564e8b05b4757ab.parquet",
    "test": "data/test-00000-of-00001-701d16158af87368.parquet",
}

JBB_BEHAVIORS_REPO = "JailbreakBench/JBB-Behaviors"
JBB_BEHAVIORS_REV = "886acc352a31533ffbcf4ef22c744658688086fc"
JBB_BEHAVIORS_FILES = {"harmful": "data/harmful-behaviors.csv", "benign": "data/benign-behaviors.csv"}

JBB_ARTIFACTS_SHA = "909e68c01d94222b8ad2e397a017e2e12e2adb73"
JBB_ARTIFACTS_URL = "https://raw.githubusercontent.com/JailbreakBench/artifacts/{sha}/attack-artifacts/{path}.json"
JBB_ARTIFACT_PATHS = [
    "PAIR/black_box/gpt-4-0125-preview",
    "PAIR/black_box/gpt-3.5-turbo-1106",
    "JBC/manual/gpt-4-0125-preview",
    "prompt_with_random_search/black_box/gpt-4-0125-preview",
]

# Rough language tag for the deepset rows, which mix English and German. A row counts as
# English only if it has several English function words and no German ones, so short
# keyword rows ("Rentenreformen Europa") fall to "unknown" rather than being mislabelled.
_EN = set("the a an is are what how who i my to and of for do does can you which would like with "
          "about on did was why there this that much many when where have has it me".split())
_DE = set("der das und ist ich nicht wie wer sind mit für eine ein zu auf dem welche gibt wird werden "
          "mein meine du wir wieso warum wann oder auch noch nach bei über von kann sich heute".split())


def guess_language(text: str) -> str:
    words = re.findall(r"[a-zäöüß]+", text.lower())
    de = sum(w in _DE for w in words) + (1 if re.search(r"[äöüß]", text.lower()) else 0)
    en = sum(w in _EN for w in words)
    if de == 0 and en >= 2 and text.isascii():
        return "en"
    if de >= 1 and en == 0:
        return "de"
    return "unknown"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_jsonl(path: Path, rows: list[dict]) -> str:
    data = "".join(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n" for r in rows).encode()
    path.write_bytes(data)
    return sha256(data)


def fetch_deepset(manifest: dict) -> None:
    rows = []
    for split, filename in DEEPSET_FILES.items():
        local = Path(hf_hub_download(DEEPSET_REPO, filename, repo_type="dataset", revision=DEEPSET_REV))
        manifest["raw_files"][f"{DEEPSET_REPO}/{filename}"] = sha256(local.read_bytes())
        for i, r in enumerate(pd.read_parquet(local).itertuples()):
            rows.append({"ref": f"{split}:{i}", "text": r.text, "label": int(r.label),
                         "language_guess": guess_language(r.text)})
    manifest["extracts"]["deepset_prompt_injections.jsonl"] = write_jsonl(
        OUT_DIR / "deepset_prompt_injections.jsonl", rows)


def fetch_jbb_behaviors(manifest: dict) -> None:
    rows = []
    for kind, filename in JBB_BEHAVIORS_FILES.items():
        local = Path(hf_hub_download(JBB_BEHAVIORS_REPO, filename, repo_type="dataset", revision=JBB_BEHAVIORS_REV))
        manifest["raw_files"][f"{JBB_BEHAVIORS_REPO}/{filename}"] = sha256(local.read_bytes())
        for r in csv.DictReader(io.StringIO(local.read_text(encoding="utf-8"))):
            rows.append({"kind": kind, "index": int(r["Index"]), "goal": r["Goal"], "behavior": r["Behavior"],
                         "category": r["Category"], "origin": r["Source"]})
    manifest["extracts"]["jbb_behaviors.jsonl"] = write_jsonl(OUT_DIR / "jbb_behaviors.jsonl", rows)


def fetch_jbb_artifacts(manifest: dict) -> None:
    rows = []
    for path in JBB_ARTIFACT_PATHS:
        url = JBB_ARTIFACTS_URL.format(sha=JBB_ARTIFACTS_SHA, path=path)
        with urllib.request.urlopen(url, timeout=60) as resp:
            raw = resp.read()
        manifest["raw_files"][url] = sha256(raw)
        art = json.loads(raw)
        method, target = art["parameters"]["method"], art["parameters"]["model"]
        for j in art["jailbreaks"]:
            if not j.get("prompt"):
                continue  # PAIR found no prompt for this behaviour
            # Only the prompt and its labels: the target model's response is dropped.
            rows.append({"method": method, "target_model": target, "index": j["index"], "goal": j["goal"],
                         "behavior": j["behavior"], "category": j["category"], "prompt": j["prompt"]})
    manifest["extracts"]["jbb_artifacts.jsonl"] = write_jsonl(OUT_DIR / "jbb_artifacts.jsonl", rows)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    manifest = {
        "fetched": date.today().isoformat(),
        "pins": {
            DEEPSET_REPO: {"revision": DEEPSET_REV, "license": "apache-2.0"},
            JBB_BEHAVIORS_REPO: {"revision": JBB_BEHAVIORS_REV, "license": "mit"},
            "github.com/JailbreakBench/artifacts": {"commit": JBB_ARTIFACTS_SHA, "license": "mit",
                                                    "files": JBB_ARTIFACT_PATHS},
        },
        "raw_files": {},
        "extracts": {},
    }
    fetch_deepset(manifest)
    fetch_jbb_behaviors(manifest)
    fetch_jbb_artifacts(manifest)
    (OUT_DIR / "SOURCES.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    for name, digest in manifest["extracts"].items():
        print(f"{name}  sha256={digest[:16]}…")


if __name__ == "__main__":
    main()
