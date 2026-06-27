"""
state.py — read/write persistent state files committed to the repo.

Manages two files:
  seen_issues.json      — flat list of issue URLs already shown to the user.
                          Prevents the same issue appearing in multiple digests.
  repo_health_cache.json — dict mapping "{owner}/{repo}" to a cached health
                           score dict. Avoids re-fetching repo metadata every run.

Both files are read at pipeline start and written at pipeline end.
The workflow commits them back to the repo after agent.py exits.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Any, List


# ── Seen-issues store ─────────────────────────────────────────────────────────

def load_seen_issues(path: Path) -> List[str]:
    """
    Load the dedup store from disk.

    Args:
        path: Absolute path to seen_issues.json.

    Returns:
        List of issue HTML URLs (strings) previously shown to the user.
        Returns an empty list if the file is missing or empty.
    """
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8") as f:
        try:
            data = json.load(f)
            if not isinstance(data, list):
                raise ValueError(f"Expected a list in {path}, got {type(data)}")
            return data
        except json.JSONDecodeError:
            return []


def save_seen_issues(path: Path, seen: List[str]) -> None:
    """
    Write the updated dedup store back to disk.

    Writes the full list (not just new additions) so the file is always
    the authoritative source. Caller is responsible for appending new URLs
    before calling this.

    Args:
        path: Absolute path to seen_issues.json.
        seen: Complete list of seen issue URLs.
    """
    with open(path, "w", encoding="utf-8") as f:
        json.dump(seen, f, indent=2)


# ── Repo health cache ─────────────────────────────────────────────────────────

def load_health_cache(path: Path) -> Dict[str, Any]:
    """
    Load the repo health cache from disk.

    Args:
        path: Absolute path to repo_health_cache.json.

    Returns:
        Dict mapping "{owner}/{repo}" to a health result dict:
          {score: float, signals: {...}, cached_at: str ISO-8601}
        Returns an empty dict if the file is missing or empty.
    """
    if not path.exists():
        return {}
    with open(path, "r", encoding="utf-8") as f:
        try:
            data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError(f"Expected a dict in {path}, got {type(data)}")
            return data
        except json.JSONDecodeError:
            return {}


def save_health_cache(path: Path, cache: Dict[str, Any]) -> None:
    """
    Write the updated health cache back to disk.

    Args:
        path:  Absolute path to repo_health_cache.json.
        cache: Complete cache dict (all repos, including unchanged entries).
    """
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2)


def is_cache_entry_fresh(entry: Dict[str, Any], max_age_days: int = 1) -> bool:
    """
    Return True if a health cache entry was written within max_age_days.

    Entries older than max_age_days are treated as stale and re-fetched.

    Args:
        entry:        A single cache entry dict containing "cached_at" (ISO-8601).
        max_age_days: Maximum age in days before the entry is considered stale.
    """
    from datetime import datetime, timedelta, timezone

    cached_at_str = entry.get("cached_at")
    if not cached_at_str:
        return False
    try:
        cached_at = datetime.fromisoformat(cached_at_str)
        # Normalise to UTC-aware for safe comparison
        if cached_at.tzinfo is None:
            cached_at = cached_at.replace(tzinfo=timezone.utc)
    except ValueError:
        return False
    return datetime.now(timezone.utc) - cached_at < timedelta(days=max_age_days)
