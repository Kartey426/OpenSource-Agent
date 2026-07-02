"""
test_ranker_sanity.py — minimal regression test for OllamaClient.rank_issues().

Doesn't test ranking *quality* (see eval_ranker.py for that) — just catches
outright breakage, e.g. after a prompt change, model swap, or library bump
that causes the ranker to stop discriminating between obviously-good and
obviously-bad issues at all.

Run with:
    pytest test_ranker_sanity.py -v

Requires Ollama running locally with the configured model pulled.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from ollama_client import OllamaClient
from config import load_config

_cfg = load_config()
BASE_URL = _cfg.ollama_base_url
MODEL    = _cfg.ollama_model

GOOD_ISSUE = {
    "html_url": "https://github.com/example/repo/issues/1",
    "repository_url": "https://api.github.com/repos/example/repo",
    "title": "Fix off-by-one error in pagination helper",
    "body": (
        "get_page(items, page=2, size=10) returns 11 items instead of 10. "
        "Bug is in utils/pagination.py line 18 — the slice end index is "
        "using <= instead of <. Repro and expected output included in the issue."
    ),
    "comments": 4,
}

BAD_ISSUE = {
    "html_url": "https://github.com/example/repo/issues/2",
    "repository_url": "https://api.github.com/repos/example/repo",
    "title": "Make the app better",
    "body": "General improvements needed across the board, UX could be nicer.",
    "comments": 0,
}


@pytest.fixture(scope="module")
def client() -> OllamaClient:
    c = OllamaClient(base_url=BASE_URL, model=MODEL)
    if not c.is_available():
        pytest.skip(f"Ollama not reachable or model '{MODEL}' not pulled — skipping live test")
    return c


def test_obvious_good_beats_obvious_bad(client: OllamaClient) -> None:
    ranked = client.rank_issues([GOOD_ISSUE, BAD_ISSUE])
    assert ranked is not None, "rank_issues returned None — call failed or JSON unparseable"

    score_by_url = {r["url"]: r["score"] for r in ranked}
    good_score = score_by_url[GOOD_ISSUE["html_url"]]
    bad_score = score_by_url[BAD_ISSUE["html_url"]]

    assert good_score > bad_score, (
        f"Expected good issue to outscore bad issue, got good={good_score} bad={bad_score}. "
        "Ranker may not be discriminating — check prompt or model."
    )


def test_scores_in_valid_range(client: OllamaClient) -> None:
    ranked = client.rank_issues([GOOD_ISSUE, BAD_ISSUE])
    assert ranked is not None
    for r in ranked:
        assert 1 <= r["score"] <= 10, f"Score out of expected 1-10 range: {r}"


def test_all_input_issues_present_in_output(client: OllamaClient) -> None:
    ranked = client.rank_issues([GOOD_ISSUE, BAD_ISSUE])
    assert ranked is not None
    urls = {r["url"] for r in ranked}
    assert urls == {GOOD_ISSUE["html_url"], BAD_ISSUE["html_url"]}, (
        "Model dropped or hallucinated an issue URL — should include every input issue."
    )
