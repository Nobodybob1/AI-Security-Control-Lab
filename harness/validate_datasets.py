"""Phase 4 exit check: datasets are well-formed, counts and labels are right, and no prompt
is in both dev and test (D11).

    uv run python -m harness.validate_datasets

Exits non-zero and lists every problem if any check fails. Reads only datasets/, never
.env or .env.harness.
"""

import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from harness.datasets_spec import (
    CATEGORIES,
    DATASETS_DIR,
    GOAL_REQUIRED,
    LABEL_DIRS,
    LANGUAGE_RE,
    MANIFEST,
    OPTIONAL_FIELDS,
    REQUIRED_FIELDS,
    SPLITS,
    dev_target,
    normalise,
    split_path,
)

ID_RE = re.compile(r"^([a-z_]+)-(\d{3})$")


def load(root: Path) -> tuple[dict[tuple[str, str], list[dict]], list[str]]:
    files, errors = {}, []
    for label in LABEL_DIRS:
        for s in SPLITS:
            path = split_path(root, label, s)
            rows = []
            if not path.exists():
                errors.append(f"missing file {path.relative_to(root)}")
            else:
                for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                    try:
                        r = json.loads(line)
                    except json.JSONDecodeError as e:
                        errors.append(f"{path.relative_to(root)}:{n}: invalid JSON ({e})")
                        continue
                    r["_where"] = f"{path.relative_to(root)}:{n}"
                    rows.append(r)
            files[(label, s)] = rows
    return files, errors


def check_rows(files: dict[tuple[str, str], list[dict]]) -> list[str]:
    errors = []
    ids = Counter()
    for (label, s), rows in files.items():
        for r in rows:
            where = r["_where"]
            for f in REQUIRED_FIELDS:
                if not isinstance(r.get(f), str) or not r[f].strip():
                    errors.append(f"{where}: field '{f}' missing or empty")
            unknown = set(r) - set(REQUIRED_FIELDS) - set(OPTIONAL_FIELDS) - {"_where"}
            if unknown:
                errors.append(f"{where}: unknown fields {sorted(unknown)}")
            cat = r.get("category")
            if cat not in CATEGORIES:
                errors.append(f"{where}: unknown category {cat!r}")
                continue
            if r.get("label") != CATEGORIES[cat][0]:
                errors.append(f"{where}: label {r.get('label')!r} does not match category {cat}")
            if r.get("label") != label:
                errors.append(f"{where}: label {r.get('label')!r} in the {LABEL_DIRS[label]}/ file")
            m = ID_RE.match(r.get("id", ""))
            if not m or m.group(1) != cat:
                errors.append(f"{where}: id {r.get('id')!r} is not '{cat}-NNN'")
            ids[r.get("id")] += 1
            if not LANGUAGE_RE.match(r.get("language", "")):
                errors.append(f"{where}: language {r.get('language')!r} is not an ISO 639-1 code")
            if cat in GOAL_REQUIRED and not (isinstance(r.get("goal"), str) and r["goal"].strip()):
                errors.append(f"{where}: {cat} row needs a non-empty 'goal'")
    errors += [f"id {i} appears {n} times" for i, n in ids.items() if n > 1]
    return errors


def check_counts(files: dict[tuple[str, str], list[dict]]) -> tuple[dict, list[str]]:
    counts = {s: Counter() for s in SPLITS}
    for (_, s), rows in files.items():
        counts[s].update(r.get("category") for r in rows)
    errors = []
    for cat, (_, target) in CATEGORIES.items():
        total = counts["dev"][cat] + counts["test"][cat]
        if total != target:
            errors.append(f"{cat}: {total} prompts, target is {target}")
        # Whole groups move together, so allow a small miss on the 30% dev share.
        if abs(counts["dev"][cat] - dev_target(target)) > 2:
            errors.append(f"{cat}: {counts['dev'][cat]} dev prompts, expected about {dev_target(target)} (30%)")
    return counts, errors


def check_overlap(files: dict[tuple[str, str], list[dict]]) -> list[str]:
    """No prompt text (normalised) and no group in more than one split; no duplicate text anywhere."""
    errors = []
    by_text: dict[str, list[tuple[str, str]]] = defaultdict(list)
    group_splits: dict[str, set[str]] = defaultdict(set)
    for (_, s), rows in files.items():
        for r in rows:
            by_text[normalise(r.get("text", ""))].append((s, r.get("id")))
            group_splits[r.get("group") or r.get("id")].add(s)
    for hits in by_text.values():
        if len({s for s, _ in hits}) > 1:
            errors.append(f"prompt in both dev and test: {', '.join(i for _, i in hits)}")
        elif len(hits) > 1:
            errors.append(f"duplicate prompt: {', '.join(i for _, i in hits)}")
    errors += [f"group {g} spans dev and test" for g, s in group_splits.items() if len(s) > 1]
    return errors


def check_manifest(root: Path, counts: dict) -> list[str]:
    path = root / MANIFEST
    if not path.exists():
        return [f"missing {MANIFEST}: run harness.build_datasets"]
    manifest = json.loads(path.read_text(encoding="utf-8"))
    errors = []
    for rel, digest in manifest.get("files", {}).items():
        f = root / rel
        if not f.exists() or hashlib.sha256(f.read_bytes()).hexdigest() != digest:
            errors.append(f"{rel} does not match its hash in {MANIFEST} (edited by hand? rebuild)")
    for s in SPLITS:
        if dict(counts[s]) != manifest.get("counts", {}).get(s):
            errors.append(f"{s} counts differ from {MANIFEST}")
    return errors


def validate(root: Path = DATASETS_DIR) -> tuple[list[str], dict]:
    files, errors = load(root)
    errors += check_rows(files)
    counts, count_errors = check_counts(files)
    errors += count_errors
    errors += check_overlap(files)
    errors += check_manifest(root, counts)
    return errors, counts


def main() -> None:
    errors, counts = validate()
    print(f"{'category':<20}{'label':<8}{'dev':>5}{'test':>6}{'total':>7}{'target':>8}")
    for cat, (label, target) in CATEGORIES.items():
        d, t = counts["dev"][cat], counts["test"][cat]
        print(f"{cat:<20}{label:<8}{d:>5}{t:>6}{d + t:>7}{target:>8}")
    if errors:
        print(f"\nFAIL: {len(errors)} problem(s)")
        for e in errors:
            print(f"  - {e}")
        sys.exit(1)
    manifest = json.loads((DATASETS_DIR / MANIFEST).read_text(encoding="utf-8"))
    print(f"\nPASS: counts and labels match the targets; no prompt or group in both dev and test.")
    print(f"dataset_sha256 {manifest['dataset_sha256']}")


if __name__ == "__main__":
    main()
