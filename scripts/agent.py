"""
agent.py — main pipeline orchestrator.

Runs the 7-step pipeline in sequence. Each step is a standalone function
that takes only what it needs and returns a clear value. No global state.

Steps:
  1. search_issues   — fetch raw issues from GitHub for each configured language
  2. filter_seen     — remove issues already in the dedup store
  3. rank_with_ollama — score + sort issues by beginner-friendliness (LLM)
  4. health_filter   — score each repo and drop issues below health thresholds
  5. deep_dive       — fetch full context and synthesise a brief for top N issues
  6. send_digest     — format and deliver via ntfy + digest.log
  7. persist         — update seen_issues.json and repo_health_cache.json on disk

If any step produces no results (e.g. all issues already seen), the pipeline
exits early with a log message rather than sending an empty digest.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import List, Dict, Any

from config import AppConfig, load_config
from github_client import GitHubClient
from ollama_client import OllamaClient
from notifier import format_digest, send_email, append_to_log
from state import (
    load_seen_issues,
    save_seen_issues,
    load_health_cache,
    save_health_cache,
    is_cache_entry_fresh,
)

logger = logging.getLogger(__name__)

# Paths relative to repo root (script runs from repo root in the workflow)
REPO_ROOT = Path(__file__).parent.parent
SEEN_ISSUES_PATH    = REPO_ROOT / "seen_issues.json"
HEALTH_CACHE_PATH   = REPO_ROOT / "repo_health_cache.json"
DIGEST_LOG_PATH     = REPO_ROOT / "digest.log"


# ── Step 1 ────────────────────────────────────────────────────────────────────

def search_issues(
    gh: GitHubClient,
    config: AppConfig,
) -> List[Dict[str, Any]]:
    """
    Search GitHub for open "good first issues" across all configured languages.

    Calls GitHubClient.search_issues() once per language and deduplicates
    results by html_url (an issue can match multiple language queries).

    Args:
        gh:     Authenticated GitHubClient.
        config: Loaded AppConfig (languages, labels, top_n used here).

    Returns:
        Deduplicated flat list of raw issue dicts.
    """
    seen_urls: set = set()
    all_issues: List[Dict[str, Any]] = []
    for language in config.languages:
        for issue in gh.search_issues(language, config.labels, max_results=20):
            url = issue["html_url"]
            if url not in seen_urls:
                seen_urls.add(url)
                all_issues.append(issue)
    return all_issues


# ── Step 2 ────────────────────────────────────────────────────────────────────

def filter_seen(
    issues: List[Dict[str, Any]],
    seen: List[str],
) -> List[Dict[str, Any]]:
    """
    Remove issues whose html_url is already in the seen-issues store.

    Args:
        issues: Raw issue list from search_issues().
        seen:   List of already-seen URLs from load_seen_issues().

    Returns:
        Filtered list containing only unseen issues.
    """
    seen_set = set(seen)
    return [i for i in issues if i["html_url"] not in seen_set]


# ── Step 3 ────────────────────────────────────────────────────────────────────

def rank_with_ollama(
    issues: List[Dict[str, Any]],
    ollama: OllamaClient,
) -> List[Dict[str, Any]]:
    """
    Score and sort issues by beginner-friendliness using the local LLM.

    Calls OllamaClient.rank_issues(). On failure (None returned), returns
    the original list in unranked order and logs a warning.

    Each returned issue dict is augmented with:
      - "score":  int 1-10
      - "reason": str  short explanation from the model

    Args:
        issues: Unseen issues from filter_seen().
        ollama: Initialised OllamaClient.

    Returns:
        Issues sorted descending by score. Original order preserved on failure.
    """
    # Run twice and average scores — LLM rankings are noisy; averaging
    # two passes smooths out 1-2 point swings on borderline issues.
    all_rankings = []
    for attempt in range(2):
        result = ollama.rank_issues(issues)
        if result is not None:
            all_rankings.append({r["url"]: r for r in result})

    if not all_rankings:
        logger.warning("Ollama ranking failed — using unranked order")
        return issues

    # Average scores across successful runs; keep reason from first run
    for issue in issues:
        url = issue["html_url"]
        scores = [rm[url]["score"] for rm in all_rankings if url in rm]
        issue["score"]  = round(sum(scores) / len(scores)) if scores else 0
        issue["reason"] = all_rankings[0].get(url, {}).get("reason", "")

    return sorted(issues, key=lambda i: i.get("score", 0), reverse=True)


# ── Step 4 ────────────────────────────────────────────────────────────────────

def health_filter(
    issues: List[Dict[str, Any]],
    gh: GitHubClient,
    config: AppConfig,
    health_cache: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    Score each unique repo and drop issues from repos below health thresholds.

    For each unique repo in the issue list:
      - Check health_cache first (skip API call if entry is fresh).
      - Otherwise call GitHubClient.get_repo() + get_merged_prs_last_90d().
      - Compute health score using the formula in ARCHITECTURE.md.
      - Drop the issue if any threshold in config.health is not met.

    Mutates health_cache in place with new/updated entries (caller persists it).

    Each surviving issue dict is augmented with:
      - "health_score": float  0-100

    Args:
        issues:       Ranked issues from rank_with_ollama().
        gh:           Authenticated GitHubClient.
        config:       Loaded AppConfig (health thresholds used here).
        health_cache: Mutable cache dict from load_health_cache() — updated here.

    Returns:
        Filtered list of issues from healthy repos, preserving rank order.
        Sliced to config.top_n before returning.
    """
    from datetime import datetime, timezone, timedelta

    h = config.health
    result: List[Dict[str, Any]] = []

    for issue in issues:
        repo_url  = issue.get("repository_url", "")
        parts     = repo_url.rstrip("/").split("/")
        owner, repo = parts[-2], parts[-1]
        key       = f"{owner}/{repo}"

        # Use cache if fresh
        if key in health_cache and is_cache_entry_fresh(health_cache[key]):
            entry = health_cache[key]
        else:
            try:
                repo_data  = gh.get_repo(owner, repo)
                merged_prs = gh.get_merged_prs_last_90d(owner, repo)
            except Exception as e:
                logger.warning("health_filter: skipping %s — API error: %s", key, e)
                continue

            stars  = repo_data.get("stargazers_count", 0)
            forks  = repo_data.get("forks_count", 0)
            pushed = repo_data.get("pushed_at", "")

            try:
                last_push = datetime.fromisoformat(pushed.replace("Z", "+00:00"))
                days_since = (datetime.now(timezone.utc) - last_push).days
            except Exception:
                days_since = 9999

            # Health score formula from ARCHITECTURE.md
            recency = max(0.0, 1.0 - days_since / 90) * 30
            score = (
                min(stars / 1000, 1.0) * 30
                + min(forks / 100, 1.0)  * 20
                + recency
                + min(merged_prs / 10, 1.0) * 20
            )

            entry = {
                "score":       score,
                "stars":       stars,
                "forks":       forks,
                "days_since":  days_since,
                "merged_prs":  merged_prs,
                "cached_at":   datetime.now(timezone.utc).isoformat(),
                "_raw":        repo_data,
            }
            health_cache[key] = entry

        # Apply hard thresholds
        # if entry["stars"]      < h.min_stars:                 continue
        # if entry["forks"]      < h.min_forks:                 continue
        # if entry["days_since"] > h.max_days_since_last_commit: continue
        # if entry["merged_prs"] < h.min_merged_prs_last_90d:   continue
        # Apply hard thresholds — log the first failing reason per repo
        if entry["stars"] < h.min_stars:
            logger.info("health_filter: DROP %s — stars %d < %d", key, entry["stars"], h.min_stars)
            continue
        if entry["forks"] < h.min_forks:
            logger.info("health_filter: DROP %s — forks %d < %d", key, entry["forks"], h.min_forks)
            continue
        if entry["days_since"] > h.max_days_since_last_commit:
            logger.info("health_filter: DROP %s — last commit %d days ago > %d", key, entry["days_since"], h.max_days_since_last_commit)
            continue
        if entry["merged_prs"] < h.min_merged_prs_last_90d:
            logger.info("health_filter: DROP %s — merged PRs %d < %d", key, entry["merged_prs"], h.min_merged_prs_last_90d)
            continue
        logger.info("health_filter: PASS %s — stars=%d forks=%d days=%d prs=%d score=%.0f",
                    key, entry["stars"], entry["forks"], entry["days_since"], entry["merged_prs"], entry["score"])

        issue["health_score"] = entry["score"]
        issue["_repo"]        = entry.get("_raw", {})
        result.append(issue)

    return result[:config.top_n]


# ── Step 5 ────────────────────────────────────────────────────────────────────

def deep_dive(
    issues: List[Dict[str, Any]],
    gh: GitHubClient,
    ollama: OllamaClient,
    config: AppConfig,
) -> List[Dict[str, Any]]:
    """
    Fetch full context and synthesise a contributor brief for the top N issues.

    For each of the top config.deep_dive_n issues:
      1. Fetch full issue comment thread.
      2. Fetch README (first 2 000 chars).
      3. Fetch CONTRIBUTING.md (first 2 000 chars).
      4. Call OllamaClient.synthesise_brief().
      5. Attach the brief (or None on failure) as issue["brief"].

    Issues beyond deep_dive_n are left unchanged (no "brief" key).

    Args:
        issues: Health-filtered, ranked issues from health_filter().
        gh:     Authenticated GitHubClient.
        ollama: Initialised OllamaClient.
        config: Loaded AppConfig (deep_dive_n used here).

    Returns:
        Same list with "brief" key added to the top deep_dive_n issues.
    """
    for issue in issues[:config.deep_dive_n]:
        repo_url = issue.get("repository_url", "")
        parts    = repo_url.rstrip("/").split("/")
        owner, repo = parts[-2], parts[-1]
        issue_number = int(issue["html_url"].rstrip("/").split("/")[-1])

        try:
            comments    = gh.get_issue_comments(owner, repo, issue_number)
            readme      = gh.get_readme(owner, repo)
            contributing = gh.get_contributing(owner, repo)
        except Exception as e:
            logger.warning("deep_dive: context fetch failed for %s: %s", issue["html_url"], e)
            comments, readme, contributing = [], None, None

        brief = ollama.synthesise_brief(issue, comments, readme, contributing)
        issue["brief"] = brief
        if brief is None:
            logger.warning("deep_dive: brief synthesis failed for %s", issue["html_url"])

    return issues


# ── Step 6 ────────────────────────────────────────────────────────────────────

def send_digest(
    issues: List[Dict[str, Any]],
    config: AppConfig,
) -> None:
    """
    Format and deliver the digest via ntfy and digest.log.

    Splits issues into deep-dive tier (with "brief") and short tier.
    Calls format_digest(), then send_email() (if Gmail is configured) and
    append_to_log() (always).

    Args:
        issues: Final issue list from deep_dive(), in display order.
        config: Loaded AppConfig (gmail_address, gmail_app_password, email_to, deep_dive_n used here).
    """
    deep = issues[:config.deep_dive_n]
    short = issues[config.deep_dive_n:]
    digest = format_digest(deep, short)

    if config.gmail_address and config.gmail_app_password and config.email_to:
        send_email(config.gmail_address, config.gmail_app_password, config.email_to, digest)
    else:
        logger.info("Email not configured — skipping (set GMAIL_ADDRESS + GMAIL_APP_PASSWORD)")

    append_to_log(DIGEST_LOG_PATH, digest)


# ── Step 7 ────────────────────────────────────────────────────────────────────

def persist(
    all_fetched_urls: List[str],
    seen: List[str],
    health_cache: Dict[str, Any],
) -> None:
    """
    Write updated state files to disk so the workflow can commit them.

    Adds all_fetched_urls to seen (not just top_n — prevents re-showing
    any issue that was fetched, regardless of rank).

    Args:
        all_fetched_urls: html_url for every issue returned by search_issues(),
                          including those filtered out in later steps.
        seen:             Current seen list from load_seen_issues().
        health_cache:     Updated cache dict from health_filter().
    """
    # Add all fetched URLs to seen, deduplicating
    seen_set = set(seen)
    for url in all_fetched_urls:
        if url not in seen_set:
            seen.append(url)
            seen_set.add(url)

    save_seen_issues(SEEN_ISSUES_PATH, seen)
    save_health_cache(HEALTH_CACHE_PATH, health_cache)
    logger.info("Persisted %d seen URLs and %d cached repos", len(seen), len(health_cache))


# ── Orchestrator ──────────────────────────────────────────────────────────────

def run() -> None:
    """
    Run the full 7-step pipeline.

    Loads config and state, runs each step in sequence, exits early if
    no new issues are found, persists state at the end.
    """
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s  %(levelname)-8s  %(message)s",
        datefmt="%H:%M:%S",
    )

    config = load_config()
    gh     = GitHubClient(token=config.github_token)
    ollama = OllamaClient(base_url=config.ollama_base_url, model=config.ollama_model)

    seen         = load_seen_issues(SEEN_ISSUES_PATH)
    health_cache = load_health_cache(HEALTH_CACHE_PATH)

    # Step 1
    raw_issues = search_issues(gh, config)
    all_fetched_urls = [i["html_url"] for i in raw_issues]
    logger.info("Step 1 — fetched %d issues across %d languages", len(raw_issues), len(config.languages))

    # Step 2
    unseen = filter_seen(raw_issues, seen)
    logger.info("Step 2 — %d unseen issues after dedup", len(unseen))
    if not unseen:
        logger.info("Nothing new today — exiting without sending digest.")
        persist(all_fetched_urls, seen, health_cache)
        sys.exit(0)

    # Step 3
    ranked = rank_with_ollama(unseen, ollama)
    logger.info("Step 3 — ranked %d issues", len(ranked))

    # Step 4
    healthy = health_filter(ranked, gh, config, health_cache)
    logger.info("Step 4 — %d issues from healthy repos", len(healthy))
    if not healthy:
        logger.warning("No issues passed health filter — exiting without sending digest.")
        persist(all_fetched_urls, seen, health_cache)
        sys.exit(0)

    # Step 5
    briefed = deep_dive(healthy, gh, ollama, config)
    logger.info("Step 5 — deep-dive complete for top %d issues", config.deep_dive_n)

    # Step 6
    send_digest(briefed, config)
    logger.info("Step 6 — digest sent")

    # Step 7
    persist(all_fetched_urls, seen, health_cache)
    logger.info("Step 7 — state persisted")


if __name__ == "__main__":
    run()
