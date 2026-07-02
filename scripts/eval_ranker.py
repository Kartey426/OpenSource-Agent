"""
eval_ranker.py — quality-check harness for OllamaClient.rank_issues().

Run from repo root:
    python eval_ranker.py

What it checks:
  1. Tier separation  — do 'good' issues score higher than 'bad' ones on average?
  2. Score spread     — is the model actually discriminating, or hedging around 6-7?
  3. Consistency      — run the same batch N times; how much does ordering swing?
  4. Top-k sanity     — are 'good'-tier issues actually landing in the top half?

This is a diagnostic tool, not a pass/fail CI gate — read the printed report
and decide if the ranker is trustworthy enough, and at what granularity
(e.g. "trust big score gaps, ignore 1-point differences").
"""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).parent))
from ollama_client import OllamaClient
from config import load_config

GOLDEN_SET_PATH = Path(__file__).parent / "golden_set.json"
CONSISTENCY_RUNS = 3          # how many times to re-run the same batch

_cfg = load_config()
BASE_URL = _cfg.ollama_base_url
MODEL    = _cfg.ollama_model


def load_golden_set() -> List[Dict[str, Any]]:
    data = json.loads(GOLDEN_SET_PATH.read_text())
    return data["issues"]


def to_raw_issue(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Convert golden-set entry back into the raw shape rank_issues() expects."""
    return {
        "html_url": entry["html_url"],
        "repository_url": entry["repository_url"],
        "title": entry["title"],
        "body": entry["body"],
        "comments": entry["comments"],
    }


def check_tier_separation(golden: List[Dict[str, Any]], ranked: List[Dict[str, Any]]) -> None:
    score_by_url = {r["url"]: r["score"] for r in ranked}
    by_tier: Dict[str, List[int]] = {"good": [], "mid": [], "bad": []}

    for entry in golden:
        tier = entry["expected_tier"]
        score = score_by_url.get(entry["html_url"])
        if score is None:
            print(f"  [MISSING] {entry['html_url']} not found in model output")
            continue
        by_tier[tier].append(score)

    print("\n--- Tier separation ---")
    for tier in ("good", "mid", "bad"):
        scores = by_tier[tier]
        if scores:
            print(f"  {tier:5s}: n={len(scores):2d}  mean={statistics.mean(scores):.1f}  "
                  f"min={min(scores)}  max={max(scores)}")
        else:
            print(f"  {tier:5s}: (no entries in golden set)")

    if by_tier["good"] and by_tier["bad"]:
        gap = statistics.mean(by_tier["good"]) - statistics.mean(by_tier["bad"])
        verdict = "PASS — clear separation" if gap >= 2 else "WARN — weak separation, model may not be discriminating well"
        print(f"\n  good-vs-bad mean gap: {gap:+.1f}  →  {verdict}")


def check_score_spread(ranked: List[Dict[str, Any]]) -> None:
    scores = [r["score"] for r in ranked]
    spread = max(scores) - min(scores)
    print("\n--- Score spread ---")
    print(f"  scores: {sorted(scores)}")
    print(f"  spread: {spread}  (min={min(scores)}, max={max(scores)}, "
          f"stdev={statistics.pstdev(scores):.2f})")
    if spread <= 2:
        print("  WARN — scores are clustered tightly; model may be hedging, not discriminating")
    else:
        print("  PASS — reasonable spread across the batch")


def check_topk_sanity(golden: List[Dict[str, Any]], ranked: List[Dict[str, Any]], k: int) -> None:
    sorted_urls = [r["url"] for r in ranked]  # already sorted descending by rank_issues()
    top_k_urls = set(sorted_urls[:k])
    good_urls = {e["html_url"] for e in golden if e["expected_tier"] == "good"}

    hits = good_urls & top_k_urls
    print(f"\n--- Top-{k} sanity ---")
    print(f"  {len(hits)}/{len(good_urls)} 'good'-tier issues landed in the top {k}")
    for url in good_urls:
        rank = sorted_urls.index(url) + 1 if url in sorted_urls else None
        print(f"    {url} → rank {rank}")


def check_consistency(client: OllamaClient, raw_issues: List[Dict[str, Any]], runs: int) -> None:
    print(f"\n--- Consistency across {runs} runs (same input) ---")
    orderings: List[List[str]] = []
    for i in range(runs):
        ranked = client.rank_issues(raw_issues)
        if ranked is None:
            print(f"  run {i+1}: FAILED (None returned)")
            continue
        order = [r["url"] for r in ranked]
        orderings.append(order)
        print(f"  run {i+1}: top 3 = {order[:3]}")

    if len(orderings) < 2:
        print("  not enough successful runs to compare")
        return

    # Compare rank position of each url across runs
    first = orderings[0]
    max_shift = 0
    for url in first:
        positions = [o.index(url) for o in orderings if url in o]
        if len(positions) == len(orderings):
            shift = max(positions) - min(positions)
            max_shift = max(max_shift, shift)

    print(f"\n  largest rank swing for any single issue across runs: {max_shift} positions")
    if max_shift >= len(first) // 2:
        print("  WARN — rankings are noisy; only trust large score gaps, not fine-grained order")
    else:
        print("  PASS — reasonably stable ordering")


def main() -> None:
    golden = load_golden_set()
    raw_issues = [to_raw_issue(e) for e in golden]

    client = OllamaClient(base_url=BASE_URL, model=MODEL)
    if not client.is_available():
        print(f"ERROR: Ollama not reachable or model '{MODEL}' not pulled. "
              f"Run: ollama pull {MODEL}")
        sys.exit(1)

    print(f"Running eval against {len(golden)} golden-set issues using model '{MODEL}'...\n")

    ranked = client.rank_issues(raw_issues)
    if ranked is None:
        print("ERROR: rank_issues() returned None — check Ollama logs / timeout.")
        sys.exit(1)

    check_tier_separation(golden, ranked)
    check_score_spread(ranked)
    check_topk_sanity(golden, ranked, k=max(1, len(golden) // 2))
    check_consistency(client, raw_issues, runs=CONSISTENCY_RUNS)

    print("\nDone. This is a diagnostic, not a CI gate — use it to decide how much to trust scores.")


if __name__ == "__main__":
    main()
