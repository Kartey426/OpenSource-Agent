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
  Total per run: ~40-50 requests, well within limits.
"""

from __future__ import annotations

import base64
import logging
import time
from datetime import datetime, timezone, timedelta
from typing import List, Dict, Any, Optional

import requests

logger = logging.getLogger(__name__)

_BASE_URL = "https://api.github.com"


class GitHubClient:
    # Max attempts for secondary-rate-limit backoff (1 initial + N retries).
    _MAX_RATE_LIMIT_RETRIES = 4
    # Minimum gap enforced between any two outgoing requests.
    _MIN_REQUEST_INTERVAL_S = 2.0

    def __init__(self, token: str) -> None:
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "oss-agent (+https://github.com/settings/tokens)",
        })
        self._last_request_ts: float = 0.0

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < self._MIN_REQUEST_INTERVAL_S:
            time.sleep(self._MIN_REQUEST_INTERVAL_S - elapsed)

    def _get(self, path: str, params: dict | None = None, _attempt: int = 0) -> Any:
        self._throttle()
        response = self._session.get(f"{_BASE_URL}{path}", params=params, timeout=30)
        self._last_request_ts = time.monotonic()

        if not response.ok:
            body_snippet = response.text[:500]
            remaining = response.headers.get("X-RateLimit-Remaining")
            reset = response.headers.get("X-RateLimit-Reset")
            retry_after = response.headers.get("Retry-After")

            logger.error(
                "GitHub API error %s for %s\n  body=%s\n  "
                "rate-limit-remaining=%s reset=%s retry-after=%s",
                response.status_code, response.url, body_snippet,
                remaining, reset, retry_after,
            )

            if response.status_code == 403 and "secondary rate limit" in body_snippet.lower():
                if _attempt >= self._MAX_RATE_LIMIT_RETRIES:
                    logger.error(
                        "Secondary rate limit persisted after %d retries, giving up on %s",
                        _attempt, response.url,
                    )
                else:
                    wait_s = int(retry_after) if retry_after else 60 * (2 ** _attempt)
                    logger.warning(
                        "Secondary rate limit hit (attempt %d/%d), waiting %ss before retry",
                        _attempt + 1, self._MAX_RATE_LIMIT_RETRIES, wait_s,
                    )
                    time.sleep(wait_s)
                    return self._get(path, params=params, _attempt=_attempt + 1)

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

        Single request per language directly against /search/issues.
        star: and pushed: qualifiers in /search/issues filter on the
        containing repo's properties, so no separate repo-search step
        is needed.

        Args:
            language:    Programming language to filter by (e.g. "Python").
            labels:      List of label strings (e.g. ["good first issue"]).
            max_results: Maximum issues to return (capped at 100 by API).

        Returns:
            List of raw issue dicts. Each dict contains at minimum:
              - html_url:       str
              - title:          str
              - body:           str | None
              - labels:         list of {name: str}
              - comments:       int
              - repository_url: str
        """
        cutoff_90d = (datetime.now(timezone.utc) - timedelta(days=90)).strftime("%Y-%m-%d")

        label_values = [f'"{l}"' if " " in l else l for l in labels]
        label_parts = f"label:{','.join(label_values)}" if label_values else ""

        # stars:>100 and pushed:>DATE filter on the *repo* when used inside
        # /search/issues — no separate repo lookup needed.
        # comments:>0   — maintainer or community has acknowledged the issue.
        # no:assignee   — skip issues already claimed by someone.
        # -label:*      — exclude closed-out or stale labels.
        query = (
            f"is:open is:issue {label_parts} "
            f"language:{language} "
            f"stars:>100 "
            f"pushed:>{cutoff_90d} "
            f"comments:>0 "
            f"no:assignee "
            f"-label:invalid -label:wontfix -label:duplicate -label:stale"
        )

        logger.debug("search_issues query: %s", query)
        data = self._get("/search/issues", params={
            "q": query,
            "sort": "updated",
            "per_page": min(max_results, 100),
        })
        items = data.get("items", [])

        # Skip issues with non-Latin titles (e.g. Chinese, Japanese, Arabic).
        def _is_latin(text: str) -> bool:
            if not text:
                return True

            def _counts_as_non_latin(c: str) -> bool:
                cp = ord(c)
                if cp <= 0x024F:
                    return False
                # General Punctuation (smart quotes, em-dashes, ellipsis etc.)
                if 0x2000 <= cp <= 0x206F:
                    return False
                return True

            non_latin = sum(1 for c in text if _counts_as_non_latin(c))
            return non_latin / len(text) < 0.2

        return [i for i in items if _is_latin(i.get("title", ""))]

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

    def get_pr_merge_time_days(self, owner: str, repo: str) -> Optional[float]:
        """
        Compute the median time (in days) from PR open to merge for the last
        20 merged PRs. Used as a proxy for maintainer responsiveness.

        A median merge time of <7 days = highly responsive maintainer.
        >30 days = slow; PRs from new contributors may sit for weeks.

        API: GET /repos/{owner}/{repo}/pulls?state=closed&sort=updated&per_page=20

        Returns:
            Median merge time in days as a float, or None if no merged PRs found.
        """
        pulls = self._get(f"/repos/{owner}/{repo}/pulls", params={
            "state": "closed",
            "sort": "updated",
            "per_page": 20,
        })
        durations = []
        for pr in pulls:
            if not pr.get("merged_at"):
                continue
            try:
                opened = datetime.fromisoformat(pr["created_at"].replace("Z", "+00:00"))
                merged = datetime.fromisoformat(pr["merged_at"].replace("Z", "+00:00"))
                durations.append((merged - opened).total_seconds() / 86400)
            except Exception:
                continue

        if not durations:
            return None
        durations.sort()
        mid = len(durations) // 2
        return (durations[mid] + durations[~mid]) / 2  # median

    # ── Step 5: Deep-dive data fetches ────────────────────────────────────────

    def get_issue_comments(self, owner: str, repo: str, issue_number: int) -> List[Dict[str, Any]]:
        """
        Fetch all comments on a single issue thread.

        API: GET /repos/{owner}/{repo}/issues/{issue_number}/comments
        """
        return self._get(f"/repos/{owner}/{repo}/issues/{issue_number}/comments")

    def get_readme(self, owner: str, repo: str, max_chars: int = 2000) -> Optional[str]:
        """
        Fetch and decode the repo README, truncated to max_chars.

        API: GET /repos/{owner}/{repo}/readme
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
        """
        try:
            data = self._get(f"/repos/{owner}/{repo}/contents/CONTRIBUTING.md")
            text = base64.b64decode(data["content"]).decode("utf-8", errors="replace")
            return text[:max_chars]
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code == 404:
                return None
            raise