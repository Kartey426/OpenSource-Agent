"""
test_github_client.py — manual smoke test for GitHubClient.

Runs each method against the real GitHub API and prints results.
Uses a well-known stable repo (python/cpython) so results are predictable.

Usage (from repo root):
    $env:GITHUB_TOKEN = "ghp_your_token_here"
    python scripts/test_github_client.py

Or if GITHUB_TOKEN is already set in your environment:
    python scripts/test_github_client.py
"""

from __future__ import annotations

import os
import sys
import json

# Allow running from repo root or scripts/ directory
sys.path.insert(0, os.path.dirname(__file__))

from github_client import GitHubClient

# ── Config ────────────────────────────────────────────────────────────────────

# Stable, well-known repo used for testing repo/PR/readme endpoints
TEST_OWNER = "psf"
TEST_REPO  = "requests"          # small-ish, has CONTRIBUTING.md, active PRs

# A known open issue number in that repo (update if it gets closed)
# Just grab any open issue number from https://github.com/psf/requests/issues
TEST_ISSUE_NUMBER = 6774


def _ok(label: str) -> None:
    print(f"  [PASS] {label}")

def _fail(label: str, error: Exception) -> None:
    print(f"  [FAIL] {label}: {error}")


def _sep(title: str) -> None:
    print(f"\n{'─' * 50}")
    print(f"  {title}")
    print(f"{'─' * 50}")


# ── Tests ─────────────────────────────────────────────────────────────────────

def test_search_issues(gh: GitHubClient) -> None:
    _sep("Step 1 — search_issues()")
    try:
        issues = gh.search_issues(
            language="Python",
            labels=["good first issue"],
            max_results=5,
        )
        assert isinstance(issues, list), "Expected a list"
        assert len(issues) > 0, "Expected at least one result"
        first = issues[0]
        assert "html_url" in first, "Missing html_url"
        assert "title" in first,    "Missing title"
        print(f"  Found {len(issues)} issues")
        print(f"  First: {first['title'][:70]}")
        print(f"  URL:   {first['html_url']}")
        _ok("search_issues")
    except Exception as e:
        _fail("search_issues", e)


def test_get_repo(gh: GitHubClient) -> None:
    _sep("Step 4a — get_repo()")
    try:
        repo = gh.get_repo(TEST_OWNER, TEST_REPO)
        assert "stargazers_count" in repo, "Missing stargazers_count"
        assert "forks_count" in repo,      "Missing forks_count"
        assert "pushed_at" in repo,        "Missing pushed_at"
        print(f"  Stars:       {repo['stargazers_count']}")
        print(f"  Forks:       {repo['forks_count']}")
        print(f"  Last push:   {repo['pushed_at']}")
        print(f"  Open issues: {repo['open_issues_count']}")
        _ok("get_repo")
    except Exception as e:
        _fail("get_repo", e)


def test_get_merged_prs(gh: GitHubClient) -> None:
    _sep("Step 4b — get_merged_prs_last_90d()")
    try:
        count = gh.get_merged_prs_last_90d(TEST_OWNER, TEST_REPO)
        assert isinstance(count, int), "Expected an int"
        assert count >= 0,             "Expected non-negative count"
        print(f"  Merged PRs in last 90 days: {count}")
        _ok("get_merged_prs_last_90d")
    except Exception as e:
        _fail("get_merged_prs_last_90d", e)


def test_get_issue_comments(gh: GitHubClient) -> None:
    _sep("Step 5a — get_issue_comments()")
    try:
        comments = gh.get_issue_comments(TEST_OWNER, TEST_REPO, TEST_ISSUE_NUMBER)
        assert isinstance(comments, list), "Expected a list"
        print(f"  Comments on issue #{TEST_ISSUE_NUMBER}: {len(comments)}")
        if comments:
            print(f"  First comment by: {comments[0].get('user', {}).get('login', '?')}")
            print(f"  Preview: {comments[0].get('body', '')[:80]}")
        _ok("get_issue_comments")
    except Exception as e:
        _fail("get_issue_comments", e)


def test_get_readme(gh: GitHubClient) -> None:
    _sep("Step 5b — get_readme()")
    try:
        readme = gh.get_readme(TEST_OWNER, TEST_REPO, max_chars=300)
        assert readme is not None,       "Expected README text, got None"
        assert isinstance(readme, str),  "Expected a string"
        assert len(readme) > 0,          "Expected non-empty README"
        print(f"  README length (truncated): {len(readme)} chars")
        print(f"  Preview: {readme[:100].strip()}")
        _ok("get_readme")
    except Exception as e:
        _fail("get_readme", e)


def test_get_contributing(gh: GitHubClient) -> None:
    _sep("Step 5c — get_contributing()")
    try:
        contrib = gh.get_contributing(TEST_OWNER, TEST_REPO, max_chars=300)
        # None is valid if the repo has no CONTRIBUTING.md
        if contrib is None:
            print("  No CONTRIBUTING.md found (None returned — this is valid)")
        else:
            assert isinstance(contrib, str), "Expected a string or None"
            print(f"  CONTRIBUTING.md length (truncated): {len(contrib)} chars")
            print(f"  Preview: {contrib[:100].strip()}")
        _ok("get_contributing")
    except Exception as e:
        _fail("get_contributing", e)


def test_get_readme_missing(gh: GitHubClient) -> None:
    """Verify 404 is handled gracefully for a repo without a README."""
    _sep("Edge case — get_readme() on nonexistent repo returns None")
    try:
        result = gh.get_readme("github", "this-repo-does-not-exist-xyz-abc-123")
        # Should return None (404 handled), not raise
        assert result is None, f"Expected None, got: {result!r}"
        _ok("get_readme 404 → None")
    except Exception as e:
        _fail("get_readme 404 handling", e)


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> None:
    token = os.getenv("GITHUB_TOKEN")
    if not token:
        print("ERROR: GITHUB_TOKEN environment variable is not set.")
        print("  Set it with:  $env:GITHUB_TOKEN = 'ghp_...'")
        sys.exit(1)

    print(f"Using token: {token[:8]}{'*' * (len(token) - 8)}")
    gh = GitHubClient(token=token)

    test_search_issues(gh)
    test_get_repo(gh)
    test_get_merged_prs(gh)
    test_get_issue_comments(gh)
    test_get_readme(gh)
    test_get_contributing(gh)
    test_get_readme_missing(gh)

    print(f"\n{'═' * 50}")
    print("  Done.")
    print(f"{'═' * 50}\n")


if __name__ == "__main__":
    main()
