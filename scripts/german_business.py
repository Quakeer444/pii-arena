"""Offline, pinned conversion of German Business PII 500 for local PII Arena runs."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

GROUPS = {"PERSON": "PERSON", "EMAIL": "CONTACT", "PHONE": "CONTACT"}
DATASET = {
    "id": "german-business-pii-500",
    "source": "https://huggingface.co/datasets/Dasta-GmbH/german-business-pii-500",
    "license": "cc-by-4.0",
    "raw": {
        "revision": "dd0c8cdf0d3e83dfcd65e48828d11e3f1a6cfd38",
        "paths": ["cases.jsonl"],
        "sha256": "b817cc507e7103cbd61606558c6abdfe35e00011cbf75b67fd1149cc414a4d79",
    },
    "bench_sha256": "8412aa5871d901b5f991a4a021e67c681a8d3d79279d6a609b1658e0fa240900",
    "rows": 500, "characters": 79427, "original_annotations": 900, "negative_rows": 100,
    # The scorer only accepts ru, en and multi. This local cut is entirely German.
    "lang": "multi", "languages": {"de": 500}, "kind": "pii", "synthetic": True,
    "groups": ["PERSON", "CONTACT"],
}


def convert(row: dict) -> tuple:
    text = row["text"]
    spans = []
    for annotation in row["expected"]:
        start, end, kind = (annotation[key] for key in ("start", "end", "kind"))
        if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
                or kind not in GROUPS or text[start:end] != annotation["value"]):
            raise ValueError("Invalid annotation in German Business PII 500")
        spans.append({"start": start, "end": end, "type": kind})
    return row["id"], row["group"], text, json.dumps(spans, ensure_ascii=False)


def stage(source: Path, directory: Path) -> None:
    """Stage inside a temporary workspace. The caller verifies the CSV before promotion."""
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != DATASET["raw"]["sha256"]:
        raise ValueError("Expected the pinned German Business PII 500 cases.jsonl")
    target = directory / "BENCH" / DATASET["id"]
    target.mkdir(parents=True)
    with (target / "bench.csv").open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["id", "domain", "text", "entities"])
        for line in data.splitlines():
            writer.writerow(convert(json.loads(line)))
    meta = DATASET | {"groups": GROUPS, "mode": "link", "labels": {"en": ["person", "email", "phone"]}}
    (target / "meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
