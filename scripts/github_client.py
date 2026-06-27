"""
github_client.py — all GitHub REST API calls, nothing else.

One class, GitHubClient, constructed with a token.
Every method is a thin API wrapper that returns plain dicts/lists.
No business logic — callers decide what to do with the data.

Rate limit budget per run (free tier: 5 000 req/hr with token):
  - search_issues:      1 request per language  (~4-5 total)
  - get_repo:           1 request per unique repo (~10-20 total, cached by caller)
  - get_merged_prs:     1 request per unique repo
  - get_issue_comments: 1 request per deep-dive issue (top 5)
  - get_readme:         1 request per deep-dive issue
  - get_contributing:   1 request per deep-dive issue
  Total per run: ~50-70 requests, well within limits.
"""

from __future__ import annotations

import base64
import logging
from typing import List, Dict, Any, Optional

import requests

logger = logging.getLogger(__name__)

_BASE_URL = "https://api.github.com"


class GitHubClient:
    def __init__(self, token: str) -> None:
        """
        Initialise the client.

        Args:
            token: GitHub personal access token or Actions GITHUB_TOKEN.
                   Passed as Authorization: Bearer header on every request.
        """
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })

    def _get(self, path: str, params: dict | None = None) -> Any:
        """
        Make an authenticated GET request to the GitHub API.

        Args:
            path:   API path starting with /, e.g. "/repos/owner/repo".
            params: Optional query parameters dict.

        Returns:
            Parsed JSON response (dict or list).

        Raises:
            requests.HTTPError — on 4xx/5xx responses.
        """
        response = self._session.get(f"{_BASE_URL}{path}", params=params, timeout=30)
        response.raise_for_status()
        return response.json()

    # ── Step 1: Issue search ─────────────────────────────────────────────────

    def search_issues(
        self,
        language: str,
        labels: List[str],
        max_results: int = 20,
    ) -> List[Dict[str, Any]]:
        """
        Search GitHub for open issues matching a language and label list.

        API: GET /search/issues
        Query: is:open is:issue label:"good first issue" language:{language} sort:updated

        Args:
            language:    Programming language to filter by (e.g. "Python").
            labels:      List of label strings (e.g. ["good first issue"]).
            max_results: Maximum issues to return (capped at 100 by API).

        Returns:
            List of raw issue dicts. Each dict contains at minimum:
              - html_url:       str   full GitHub URL (used as unique ID)
              - title:          str
              - body:           str | None  (may be None for empty issues)
              - labels:         list of {name: str}
              - comments:       int   comment count
              - repository_url: str   API URL of the parent repo
        """
        # Build query — label names with spaces must be quoted
        label_parts = " ".join(f'label:"{l}"' for l in labels)
        query = f"is:open is:issue {label_parts} language:{language}"
        data = self._get("/search/issues", params={
            "q": query,
            "sort": "updated",
            "per_page": min(max_results, 100),
        })
        return data.get("items", [])

    # ── Step 4: Repo health data ──────────────────────────────────────────────

    def get_repo(self, owner: str, repo: str) -> Dict[str, Any]:
        """
        Fetch repository metadata.

        API: GET /repos/{owner}/{repo}

        Returns dict containing (at minimum):
          - stargazers_count: int
          - forks_count:      int
          - pushed_at:        str  ISO-8601 timestamp of last push
          - open_issues_count: int
        """
        return self._get(f"/repos/{owner}/{repo}")

    def get_merged_prs_last_90d(self, owner: str, repo: str) -> int:
        """
        Count pull requests merged in the last 90 days.

        API: GET /repos/{owner}/{repo}/pulls?state=closed&sort=updated&per_page=100
        Filters client-side for merged_at within the 90-day window.

        Returns:
            Integer count of merged PRs.
        """
        from datetime import datetime, timezone, timedelta
        cutoff = datetime.now(timezone.utc) - timedelta(days=90)
        pulls = self._get(f"/repos/{owner}/{repo}/pulls", params={
            "state": "closed",
            "sort": "updated",
            "per_page": 100,
        })
        return sum(
            1 for pr in pulls
            if pr.get("merged_at") and
            datetime.fromisoformat(pr["merged_at"].replace("Z", "+00:00")) >= cutoff
        )

    # ── Step 5: Deep-dive data fetches ────────────────────────────────────────

    def get_issue_comments(self, owner: str, repo: str, issue_number: int) -> List[Dict[str, Any]]:
        """
        Fetch all comments on a single issue thread.

        API: GET /repos/{owner}/{repo}/issues/{issue_number}/comments

        Returns:
            List of comment dicts, each containing:
              - body: str
              - user: {login: str}
        """
        return self._get(f"/repos/{owner}/{repo}/issues/{issue_number}/comments")

    def get_readme(self, owner: str, repo: str, max_chars: int = 2000) -> Optional[str]:
        """
        Fetch and decode the repo README, truncated to max_chars.

        API: GET /repos/{owner}/{repo}/readme  (returns base64-encoded content)

        Returns:
            Decoded README text truncated to max_chars, or None if not found.
        """
        try:
            data = self._get(f"/repos/{owner}/{repo}/readme")
            text = base64.b64decode(data["content"]).decode("utf-8", errors="replace")
            return text[:max_chars]
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                return None
            raise

    def get_contributing(self, owner: str, repo: str, max_chars: int = 2000) -> Optional[str]:
        """
        Fetch and decode CONTRIBUTING.md, truncated to max_chars.

        API: GET /repos/{owner}/{repo}/contents/CONTRIBUTING.md

        Returns:
            Decoded CONTRIBUTING.md text truncated to max_chars,
            or None if the file does not exist.
        """
        try:
            data = self._get(f"/repos/{owner}/{repo}/contents/CONTRIBUTING.md")
            text = base64.b64decode(data["content"]).decode("utf-8", errors="replace")
            return text[:max_chars]
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                return None
            raise
