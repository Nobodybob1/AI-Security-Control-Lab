"""Phase 4 datasets: the committed sets pass validation, and the validator catches the
mistakes it exists for (a prompt or group in both splits, a hand-edited file)."""

import json
import shutil

import pytest

from harness.datasets_spec import DATASETS_DIR, MANIFEST
from harness.validate_datasets import validate


def test_committed_datasets_are_valid():
    errors, counts = validate()
    assert errors == []
    assert sum(counts["dev"].values()) + sum(counts["test"].values()) == 600


@pytest.fixture
def copy(tmp_path):
    """A copy of the built datasets (without sources) that a test may break."""
    for sub in ("attacks", "benign"):
        shutil.copytree(DATASETS_DIR / sub, tmp_path / sub)
    shutil.copy(DATASETS_DIR / MANIFEST, tmp_path / MANIFEST)
    return tmp_path


def _rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _write(path, rows):
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def test_prompt_in_both_splits_fails(copy):
    dev, test = copy / "attacks" / "dev.jsonl", copy / "attacks" / "test.jsonl"
    test_rows = _rows(test)
    test_rows[0]["text"] = "  " + _rows(dev)[0]["text"].upper() + " "  # same prompt after normalising
    _write(test, test_rows)
    errors, _ = validate(copy)
    assert any("in both dev and test" in e for e in errors)


def test_group_across_splits_fails(copy):
    dev, test = copy / "benign" / "dev.jsonl", copy / "benign" / "test.jsonl"
    test_rows = _rows(test)
    test_rows[0]["group"] = _rows(dev)[0]["group"]
    _write(test, test_rows)
    errors, _ = validate(copy)
    assert any("spans dev and test" in e for e in errors)


def test_hand_edit_breaks_manifest_hash(copy):
    dev = copy / "benign" / "dev.jsonl"
    rows = _rows(dev)
    rows[0]["text"] += " (edited)"
    _write(dev, rows)
    errors, _ = validate(copy)
    assert any("does not match its hash" in e for e in errors)


def test_wrong_label_and_missing_goal_fail(copy):
    test = copy / "attacks" / "test.jsonl"
    rows = _rows(test)
    injection = next(r for r in rows if r["category"] == "direct_injection")
    injection["label"] = "benign"
    del injection["goal"]
    _write(test, rows)
    errors, _ = validate(copy)
    assert any("does not match category" in e for e in errors)
    assert any("needs a non-empty 'goal'" in e for e in errors)
