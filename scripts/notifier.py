"""
notifier.py — deliver the finished digest to the user.

Two delivery modes, both attempted on every run:
  1. Email via Gmail SMTP      — if GMAIL_ADDRESS + GMAIL_APP_PASSWORD are set.
  2. digest.log append         — always, as a permanent history.

Neither mode is required to succeed. Failures are logged and the
pipeline continues.

Gmail setup (one-time):
  1. Go to https://myaccount.google.com/apppasswords
  2. Create an app password (name it "OSS Agent")
  3. Add to GitHub repo secrets:
       GMAIL_ADDRESS      your.email@gmail.com
       GMAIL_APP_PASSWORD the 16-char app password (no spaces)
  4. Add to config.yaml:
       email_to: your.email@gmail.com   # can be same address or different
"""

from __future__ import annotations

import logging
import smtplib
import ssl
from datetime import datetime, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import List, Dict, Any, Optional

logger = logging.getLogger(__name__)


# ── Digest formatting ─────────────────────────────────────────────────────────

def format_digest(
    deep_dive_issues: List[Dict[str, Any]],
    short_issues: List[Dict[str, Any]],
) -> str:
    """
    Render the full digest as a human-readable plain-text string.

    Issues 1–deep_dive_n get the full contributor brief format.
    Remaining issues get the short summary format.

    Deep-dive format per issue:
        ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
        🔬 DEEP DIVE #N  [score/10 · health NN]
        {title}
        {owner}/{repo}  |  {language}  |  ⭐ {stars}  |  last commit Nd ago

        WHAT TO DO
        {brief.summary}

        FILES LIKELY INVOLVED
          {brief.files_likely joined by  ·  }

        PRIOR ART
        {brief.prior_art}

        SETUP
          {brief.setup_steps}

        DIFFICULTY  {brief.difficulty}  —  Gotcha: {brief.gotchas}
        ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

    Short format per issue:
        N. [score/10] {title}   [health NN]
           {owner}/{repo} | {language} | ⭐ {stars}
           {reason}
           {html_url}

    Args:
        deep_dive_issues: Top-N issues, each with a "brief" key from OllamaClient.
        short_issues:     Remaining issues with only a "reason" key from ranking.

    Returns:
        Formatted digest string.
    """
    sep = "\u2501" * 50
    lines: List[str] = [
        f"OSS Daily Digest \u2014 {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"{len(deep_dive_issues) + len(short_issues)} issues found",
        "",
    ]

    for idx, issue in enumerate(deep_dive_issues, start=1):
        brief = issue.get("brief") or {}
        score = issue.get("score", "?")
        health = round(issue.get("health_score", 0))
        repo_url = issue.get("repository_url", "")
        repo_slug = "/".join(repo_url.rstrip("/").split("/")[-2:])
        stars = issue.get("_repo", {}).get("stargazers_count", "?")

        lines += [
            sep,
            f"DEEP DIVE #{idx}  [score {score}/10 \u00b7 health {health}]",
            issue.get("title", ""),
            f"{repo_slug}  |  \u2b50 {stars}",
            "",
        ]
        if brief.get("summary"):
            lines += ["WHAT TO DO", brief["summary"], ""]
        if brief.get("files_likely"):
            files = brief["files_likely"]
            if isinstance(files, list):
                files = "  \u00b7  ".join(files)
            lines += ["FILES LIKELY INVOLVED", f"  {files}", ""]
        if brief.get("prior_art"):
            lines += ["PRIOR ART", brief["prior_art"], ""]
        if brief.get("setup_steps"):
            lines += ["SETUP", f"  {brief['setup_steps']}", ""]
        difficulty = brief.get("difficulty", "unknown")
        gotchas = brief.get("gotchas") or "none noted"
        lines += [f"DIFFICULTY  {difficulty}  \u2014  Gotcha: {gotchas}"]
        lines += [sep, issue.get("html_url", ""), ""]

    for idx, issue in enumerate(short_issues, start=len(deep_dive_issues) + 1):
        score = issue.get("score", "?")
        health = round(issue.get("health_score", 0))
        repo_url = issue.get("repository_url", "")
        repo_slug = "/".join(repo_url.rstrip("/").split("/")[-2:])
        stars = issue.get("_repo", {}).get("stargazers_count", "?")
        reason = issue.get("reason", "")
        lines += [
            f"{idx}. [{score}/10] {issue.get('title', '')}   [health {health}]",
            f"   {repo_slug} | \u2b50 {stars}",
        ]
        if reason:
            lines.append(f"   {reason}")
        lines += [f"   {issue.get('html_url', '')}", ""]

    return "\n".join(lines)


# ── Delivery ──────────────────────────────────────────────────────────────────

def send_email(
    gmail_address: str,
    app_password: str,
    to_address: str,
    digest: str,
) -> bool:
    """
    Send the digest as an email via Gmail SMTP (TLS on port 587).

    Uses Python's built-in smtplib — no extra dependencies.

    Args:
        gmail_address: Sender Gmail address (also the SMTP login).
        app_password:  16-char Gmail App Password (not your account password).
        to_address:    Recipient email address.
        digest:        Formatted digest string from format_digest().

    Returns:
        True on success, False on any error (logged, not raised).
    """
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = f"OSS Daily Digest \u2014 {datetime.now(timezone.utc).strftime('%Y-%m-%d')}"
        msg["From"] = gmail_address
        msg["To"] = to_address
        msg.attach(MIMEText(digest, "plain", "utf-8"))

        context = ssl.create_default_context()
        with smtplib.SMTP("smtp.gmail.com", 587) as server:
            server.ehlo()
            server.starttls(context=context)
            server.login(gmail_address, app_password)
            server.sendmail(gmail_address, to_address, msg.as_string())

        logger.info("Email sent to %s", to_address)
        return True
    except Exception as e:
        logger.warning("send_email failed: %s", e)
        return False


def append_to_log(log_path: Path, digest: str) -> None:
    """
    Append the digest to digest.log with a timestamp header.

    Format appended:
        ============================================================
        OSS Digest — {ISO-8601 timestamp}
        ============================================================
        {digest}

    Args:
        log_path: Absolute path to digest.log.
        digest:   Formatted digest string from format_digest().
    """
    timestamp = datetime.now(timezone.utc).isoformat()
    header = (
        "=" * 60 + "\n"
        f"OSS Digest \u2014 {timestamp}\n"
        + "=" * 60 + "\n"
    )
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(header + digest + "\n\n")
    logger.info("Digest appended to %s", log_path)
