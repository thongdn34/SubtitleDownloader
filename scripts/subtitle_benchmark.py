"""Measure top-one and top-three matching on a shared, offline fixture benchmark."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
CASES = json.loads(
    (ROOT / "tests" / "fixtures" / "subtitle-matching-benchmark.json").read_text(encoding="utf-8")
)


def replay_desktop(client, example):
    requests = []

    def upstream(_method, _url, *, params, **_kwargs):
        requests.append(params)
        if "moviehash" in params:
            rows = example.get("hashRows", [])
        elif example["requests"] and params == example["requests"][-1]:
            rows = example.get("titleRows", [])
        else:
            rows = []
        return Mock(status_code=200, json=lambda: {
            "data": [{"attributes": attrs} for attrs in rows], "total_pages": 1,
        })

    with patch("requests.request", side_effect=upstream):
        response = client.post(
            "/api/search",
            headers={"Origin": "http://localhost", "X-Subframe": "1"},
            json={"key": "benchmark-key", **example["input"]},
        )
    data = response.json or {}
    files = data.get("files", [])
    return {
        "status": response.status_code, "requests": requests, "order": [f["id"] for f in files],
        "reasons": {str(f["id"]): f.get("matchReasons", []) for f in files},
        "needsTitle": data.get("needsTitle", False),
    }


def report(edition, results):
    scored = [(example["relevant"], result) for example, result in zip(CASES, results, strict=True)
              if "relevant" in example]
    for limit in (1, 3):
        hits = sum(bool(set(relevant).intersection(result["order"][:limit])) for relevant, result in scored)
        print(f"{edition} Top-{limit}: {hits}/{len(scored)} ({hits / len(scored):.1%})")
    prompts = [result["needsTitle"] for example, result in zip(CASES, results, strict=True)
               if example.get("needsTitle")]
    print(f"{edition} ambiguous-title prompts: {sum(prompts)}/{len(prompts)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=ROOT, help="source checkout to measure")
    args = parser.parse_args()
    checkout = args.checkout.resolve(strict=True)
    sys.path.insert(0, str(checkout))
    from app import app

    desktop = [replay_desktop(app.test_client(), example) for example in CASES]
    hosted = json.loads(subprocess.check_output([
        "node", str(ROOT / "scripts" / "subtitle_benchmark.mjs"), str(checkout),
    ], encoding="utf-8"))
    for edition, results in (("Desktop", desktop), ("Hosted", hosted)):
        report(edition, results)
    differences = sum(
        (local["order"], local["reasons"], local["needsTitle"]) !=
        (cloud["order"], cloud["reasons"], cloud["needsTitle"])
        for local, cloud in zip(desktop, hosted, strict=True)
    )
    print(f"Desktop and hosted result differences: {differences}/{len(CASES)}")


if __name__ == "__main__":
    main()
