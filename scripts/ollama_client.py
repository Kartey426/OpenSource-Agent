"""
ollama_client.py — all Ollama inference calls, nothing else.

Two prompts are used across the pipeline:
  - rank_prompt:      compact JSON array in, scored JSON array out   (Step 3)
  - deep_dive_prompt: issue context in, contributor brief JSON out   (Step 5)

The client talks to the local Ollama HTTP API (default: http://localhost:11434).
If a call fails or returns malformed JSON, methods return None and the caller
decides whether to fall back to unranked order / skip the brief.
"""

from __future__ import annotations

import json
import logging
import re
from typing import List, Dict, Any, Optional

import requests

logger = logging.getLogger(__name__)


class OllamaClient:
    def __init__(self, base_url: str, model: str) -> None:
        """
        Initialise the client.

        Args:
            base_url: Ollama API base URL, e.g. "http://localhost:11434".
            model:    Model name as it appears in `ollama list`,
                      e.g. "mistral:7b-q4_0".
        """
        self.base_url = base_url.rstrip("/")
        self.model = model

    def is_available(self) -> bool:
        """
        Check that Ollama is running and the configured model is loaded.

        GET {base_url}/api/tags — returns list of pulled models.

        Returns:
            True if Ollama responds and the model is in the list, False otherwise.
        """
        try:
            response = requests.get(f"{self.base_url}/api/tags", timeout=5)
            response.raise_for_status()
            models = response.json().get("models", [])
            # Each entry is {"name": "mistral:7b-q4_0", ...}
            available = [m["name"] for m in models]
            return self.model in available
        except Exception:
            return False

    # ── Step 3: Ranking ───────────────────────────────────────────────────────

    def rank_issues(
        self, issues: List[Dict[str, Any]]
    ) -> Optional[List[Dict[str, Any]]]:
        """
        Score and rank a list of issues by beginner-friendliness.

        Sends a single prompt containing a compact JSON array of issues
        (html_url, title, first 400 chars of body) and asks the model to
        return a JSON array of {url, score, reason} sorted descending by score.

        Scoring criteria (1-10):
          - Clarity of the problem description
          - Genuinely beginner-friendly (no deep domain knowledge required)
          - Educational / interesting value

        Args:
            issues: List of raw issue dicts from GitHubClient.search_issues().

        Returns:
            List of dicts [{url: str, score: int, reason: str}] sorted
            descending by score, or None if the model call fails or
            returns malformed JSON (caller falls back to unranked order).
        """
        compact = [
            {
                "url": i["html_url"],
                "repo": i.get("repository_url", "").split("/")[-2] + "/" + i.get("repository_url", "").split("/")[-1],
                "title": i["title"],
                "body": (i.get("body") or "")[:400],
                "comments": i.get("comments", 0),
            }
            for i in issues
        ]

        prompt = (
            "You are an expert open source mentor helping a developer pick their first contribution.\n\n"
            "Score each GitHub issue from 1-10. High scores (8-10) go to issues that:\n"
            "  - Have a clear, specific description of what needs to change\n"
            "  - Require no deep knowledge of the codebase internals\n"
            "  - Have a well-defined scope (not open-ended or architectural)\n"
            "  - Show signs of maintainer engagement (comments, guidance)\n\n"
            "Low scores (1-4) go to issues that:\n"
            "  - Are vague ('improve performance', 'refactor X') with no specifics\n"
            "  - Require understanding the full codebase\n"
            "  - Are stale with no maintainer response\n"
            "  - Are actually feature requests disguised as issues\n\n"
            "Issues (JSON array):\n"
            f"{json.dumps(compact, indent=2)}\n\n"
            "Return ONLY a valid JSON array — no prose, no markdown fences. Each element:\n"
            '{"url": "<url>", "score": <1-10>, "reason": "<one concrete sentence: what makes this good or bad for a beginner>"}\n'
            "Sort descending by score. Include every issue — do not skip any."
        )

        raw = self._generate(prompt)
        if raw is None:
            return None

        try:
            parsed = self._extract_json(raw)
            if not isinstance(parsed, list):
                raise ValueError("Expected a JSON array")
            # Validate each entry has required keys
            for entry in parsed:
                if not all(k in entry for k in ("url", "score", "reason")):
                    raise ValueError(f"Missing keys in entry: {entry}")
            return sorted(parsed, key=lambda x: x["score"], reverse=True)
        except Exception as e:
            logger.warning("rank_issues: failed to parse model response: %s", e)
            logger.debug("Raw response was: %s", raw)
            return None

    # ── Step 5: Deep-dive synthesis ───────────────────────────────────────────

    def synthesise_brief(
        self,
        issue: Dict[str, Any],
        comments: List[Dict[str, Any]],
        readme: Optional[str],
        contributing: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        """
        Synthesise a contributor brief for a single issue.

        Builds a prompt from the full issue thread, linked PR context,
        README snippet, and CONTRIBUTING snippet, then asks the model to
        return a structured JSON brief.

        Prompt asks for:
          1. What exactly needs to be done (plain terms)
          2. Files / areas of the codebase likely involved
          3. Prior discussion or attempted approaches
          4. Local setup steps from README / CONTRIBUTING
          5. Estimated difficulty and gotchas

        Args:
            issue:       Full issue dict (title, body, html_url, labels).
            comments:    List of issue comment dicts from GitHubClient.
            readme:      Decoded README text (truncated), or None.
            contributing: Decoded CONTRIBUTING.md text (truncated), or None.

        Returns:
            Dict with keys:
              {summary, files_likely, prior_art, setup_steps, difficulty, gotchas}
            or None if the model call fails or returns malformed JSON.
        """
        comment_text = "\n".join(
            f"@{c.get('user', {}).get('login', '?')}: {c.get('body', '')}"
            for c in comments[:20]  # cap at 20 comments to stay within context window
        ) or "No comments yet."

        sections = [
            f"ISSUE TITLE: {issue.get('title', '')}",
            f"ISSUE URL: {issue.get('html_url', '')}",
            f"\nISSUE BODY:\n{(issue.get('body') or 'No description.')[:1000]}",
            f"\nCOMMENT THREAD:\n{comment_text[:2000]}",
        ]
        if readme:
            sections.append(f"\nREADME (first 2000 chars):\n{readme}")
        if contributing:
            sections.append(f"\nCONTRIBUTING.md (first 2000 chars):\n{contributing}")

        context = "\n".join(sections)

        prompt = (
            "You are an expert open source mentor. Write a practical contributor brief for a developer "
            "making their first contribution to this project.\n\n"
            "Rules:\n"
            "  - Be specific and concrete. Name actual files, functions, or modules where possible.\n"
            "  - Scan the comment thread for any #<number> PR references — those are prior attempts.\n"
            "  - If setup steps are not in the README/CONTRIBUTING, write null for setup_steps.\n"
            "  - difficulty must be exactly one of: trivial, easy, medium, hard\n"
            "  - files_likely must be a JSON array of strings (can be empty array if unknown)\n"
            "  - All other fields are strings. Use null (not the string 'None') when info is absent.\n\n"
            f"{context}\n\n"
            "Return ONLY a valid JSON object — no prose, no markdown fences:\n"
            '{\n'
            '  "summary":      "<2-3 sentences: exactly what needs to change and why>",\n'
            '  "files_likely": ["<path/to/file.py>", "<path/to/other.py>"],\n'
            '  "prior_art":    "<prior PRs or discussion found in comments, or null>",\n'
            '  "setup_steps":  "<concrete commands to run locally, or null>",\n'
            '  "difficulty":   "<trivial|easy|medium|hard>",\n'
            '  "gotchas":      "<specific traps a beginner would hit, or null>"\n'
            '}'
        )

        raw = self._generate(prompt)
        if raw is None:
            return None

        try:
            parsed = self._extract_json(raw)
            if not isinstance(parsed, dict):
                raise ValueError("Expected a JSON object")
            required = ("summary", "files_likely", "prior_art", "setup_steps", "difficulty", "gotchas")
            for key in required:
                if key not in parsed:
                    raise ValueError(f"Missing key: {key}")
            return parsed
        except Exception as e:
            logger.warning("synthesise_brief: failed to parse model response: %s", e)
            logger.debug("Raw response was: %s", raw)
            return None

    # ── Private helpers ───────────────────────────────────────────────────────

    def _generate(self, prompt: str) -> Optional[str]:
        """
        Send a prompt to Ollama and return the raw text response.

        Uses POST /api/generate with stream=False.
        Times out after 120 seconds (CPU inference on a 7B model can be slow).

        Returns:
            Response text string, or None on any error.
        """
        try:
            response = requests.post(
                f"{self.base_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                },
                timeout=300,
            )
            response.raise_for_status()
            return response.json().get("response", "")
        except Exception as e:
            logger.warning("_generate: Ollama request failed: %s", e)
            return None

    @staticmethod
    def _extract_json(text: str) -> Any:
        """
        Extract and parse the first JSON object or array from a text string.

        Models sometimes wrap their JSON in markdown code fences or add
        surrounding prose. This strips all of that before parsing.

        Raises:
            json.JSONDecodeError — if no valid JSON is found.
        """
        # Strip markdown code fences (```json ... ``` or ``` ... ```)
        text = re.sub(r"```(?:json)?\s*", "", text).strip()

        # Find the first { or [ and the matching closing brace
        match = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", text)
        if not match:
            raise json.JSONDecodeError("No JSON found in model output", text, 0)

        return json.loads(match.group(1))
