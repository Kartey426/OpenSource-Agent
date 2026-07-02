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

# Maximum issues per ranking batch.
# mistral:7b uses ~3.8 GB of the 4 GB VRAM, leaving ~200 MB for the KV cache.
# At num_ctx=2048 each token costs ~0.5 MB of KV cache, so the usable context
# is very small. Batches of 5 issues at 150 chars each fit comfortably.
# Switch to phi3 (2.3 GB weights) in config.yaml to free ~1.5 GB and allow
# larger batches or higher num_ctx.
_RANK_BATCH_SIZE = 5

# Context window. Must stay at 2048 for mistral:7b on a 4 GB card.
# The KV cache for 2048 tokens needs ~200-300 MB — about all that is free
# after the model weights load. 4096 causes an OOM stall that looks like a
# read timeout. If you switch to phi3, you can raise this to 4096 safely.
_NUM_CTX = 2048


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

        Issues are split into batches of _RANK_BATCH_SIZE before being sent
        to the model. This prevents VRAM exhaustion on 4 GB cards (mistral:7b
        fills ~3.8 GB of weights; a 60-issue prompt at num_ctx=8192 would stall
        indefinitely). Each batch is scored independently and results are merged
        and re-sorted at the end.

        Scoring criteria (1-10):
          - Clarity of the problem description
          - Genuinely beginner-friendly (no deep domain knowledge required)
          - Educational / interesting value

        Args:
            issues: List of raw issue dicts from GitHubClient.search_issues().

        Returns:
            List of dicts [{url: str, score: int, reason: str}] sorted
            descending by score, or None if every batch fails (caller falls
            back to unranked order).
        """
        compact = [
            {
                "url": i["html_url"],
                "repo": (
                    i.get("repository_url", "").split("/")[-2]
                    + "/"
                    + i.get("repository_url", "").split("/")[-1]
                ),
                "title": i["title"],
                # 150 chars — title carries most of the signal for ranking;
                # body is a tiebreaker. Keeping it short is critical at num_ctx=2048.
                "body": (i.get("body") or "")[:150],
                "comments": i.get("comments", 0),
            }
            for i in issues
        ]

        # Split into batches so each prompt fits in num_ctx=4096 tokens.
        batches = [
            compact[i : i + _RANK_BATCH_SIZE]
            for i in range(0, len(compact), _RANK_BATCH_SIZE)
        ]

        all_results: List[Dict[str, Any]] = []
        failed_batches = 0

        for batch_idx, batch in enumerate(batches):
            logger.debug(
                "rank_issues: scoring batch %d/%d (%d issues)",
                batch_idx + 1,
                len(batches),
                len(batch),
            )
            result = self._rank_batch(batch)
            if result is None:
                logger.warning(
                    "rank_issues: batch %d/%d failed — issues will appear unranked",
                    batch_idx + 1,
                    len(batches),
                )
                failed_batches += 1
                # Emit placeholder scores so these issues still appear in output
                # rather than being silently dropped.
                for entry in batch:
                    all_results.append(
                        {"url": entry["url"], "score": 5, "reason": "ranking unavailable"}
                    )
            else:
                all_results.extend(result)

        if failed_batches == len(batches):
            # Every batch failed — signal to caller to use unranked order.
            return None

        return sorted(all_results, key=lambda x: x["score"], reverse=True)

    def _rank_batch(
        self, batch: List[Dict[str, Any]]
    ) -> Optional[List[Dict[str, Any]]]:
        """
        Score a single batch of issues (<=_RANK_BATCH_SIZE).

        Prompt is written defensively for phi3 which sometimes:
          - merges url+title into "url_title"
          - wraps the array in {"issues": [...]}
          - truncates JSON mid-output

        We recover from all three in the parser below.

        Args:
            batch: Compact issue dicts (url, repo, title, body, comments).

        Returns:
            List of {url, score, reason} sorted descending, or None on failure.
        """
        # title->url map so we can recover if the model garbles the url key
        url_by_title = {i["title"]: i["url"] for i in batch}

        prompt = (
            "Score each GitHub issue for beginner-friendliness.\n\n"
            "High score (8-10): clear description, small scope, maintainer engaged.\n"
            "Low score (1-4): vague, requires full codebase knowledge, no response.\n\n"
            "INPUT ISSUES:\n"
            f"{json.dumps(batch, indent=2)}\n\n"
            "OUTPUT RULES:\n"
            "1. Return a JSON array and nothing else. No prose. No markdown. No code fences.\n"
            "2. The array must start with [ and end with ].\n"
            "3. Each element must have EXACTLY these three keys:\n"
            "   \"url\"    -- copy the url field from the input exactly, unchanged\n"
            "   \"score\"  -- integer 1 to 10\n"
            "   \"reason\" -- one sentence\n"
            "4. Do not rename, merge, or add any keys.\n"
            "5. Every issue in the input must appear in the output.\n\n"
            "EXAMPLE OUTPUT FORMAT:\n"
            '[{"url": "https://github.com/org/repo/issues/1", "score": 8, "reason": "Clear fix with file named."}, '
            '{"url": "https://github.com/org/repo/issues/2", "score": 3, "reason": "Too vague, no maintainer reply."}]'
        )

        raw = self._generate(prompt)
        if raw is None:
            return None

        try:
            parsed = self._extract_json(raw)

            # phi3 sometimes wraps the array: {"issues": [...]} or {"results": [...]}
            if isinstance(parsed, dict):
                for v in parsed.values():
                    if isinstance(v, list):
                        parsed = v
                        break

            if not isinstance(parsed, list):
                raise ValueError("Expected a JSON array")

            results = []
            for entry in parsed:
                if not isinstance(entry, dict):
                    continue

                # Recover url: prefer "url" key, fall back to title match
                url = entry.get("url")
                if not url:
                    title = entry.get("title") or entry.get("url_title", "")
                    url = url_by_title.get(title)
                if not url:
                    logger.debug("_rank_batch: could not recover url for entry: %s", entry)
                    continue

                # Coerce score to int 1-10
                try:
                    score = max(1, min(10, int(entry.get("score", 5))))
                except (TypeError, ValueError):
                    score = 5

                results.append({
                    "url": url,
                    "score": score,
                    "reason": entry.get("reason", ""),
                })

            if not results:
                raise ValueError("No valid entries recovered from model response")

            return sorted(results, key=lambda x: x["score"], reverse=True)

        except Exception as e:
            logger.warning("_rank_batch: failed to parse model response: %s", e)
            logger.warning("_rank_batch: raw response was: %s", raw)  # TODO: revert to debug once issue identified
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

        Context is deliberately trimmed relative to the original version:
          - Comments: 20 → 8  (most signal is in the first few exchanges)
          - Body:     1000 → 600 chars
          - README:   2000 → 1000 chars
          - CONTRIBUTING: 2000 → 1000 chars
        This keeps the prompt within num_ctx=4096 on a 4 GB VRAM card.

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
        # Cap at 5 comments and tighten all char limits to stay within num_ctx=2048.
        # Priority order if context is tight: title > body > comments > readme > contributing.
        comment_text = "\n".join(
            f"@{c.get('user', {}).get('login', '?')}: {c.get('body', '')}"
            for c in comments[:5]
        ) or "No comments yet."

        sections = [
            f"ISSUE TITLE: {issue.get('title', '')}",
            f"ISSUE URL: {issue.get('html_url', '')}",
            f"\nISSUE BODY:\n{(issue.get('body') or 'No description.')[:400]}",
            f"\nCOMMENT THREAD:\n{comment_text[:600]}",
        ]
        if readme:
            sections.append(f"\nREADME (first 400 chars):\n{readme[:400]}")
        if contributing:
            sections.append(f"\nCONTRIBUTING.md (first 400 chars):\n{contributing[:400]}")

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
        num_ctx is set to _NUM_CTX (4096) — the natural ceiling for mistral:7b
        on a 4 GB VRAM card. Requesting 8192 causes silent OOM stalls that
        manifest as read timeouts from the client's perspective.
        Timeout raised to 180s to handle occasional GPU scheduling delays.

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
                    "options": {
                        "num_ctx": _NUM_CTX,
                    },
                },
                timeout=180,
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

        Handles several phi3 output defects before handing off to json.loads:

        1. Markdown fences  -- ```json ... ``` stripped
        2. Control chars    -- raw newlines/tabs inside string values replaced
                               with their escape sequences (causes "Invalid
                               control character" errors)
        3. Truncated arrays -- phi3 sometimes stops mid-output; we close any
                               open array/object so json.loads can parse what
                               was generated rather than failing entirely

        Raises:
            json.JSONDecodeError -- if no valid JSON can be recovered.
        """
        # 1. Strip markdown code fences
        text = re.sub(r"```(?:json)?\s*", "", text).strip()

        # 2. Find the first [ or { to isolate the JSON payload
        match = re.search(r"([\[\{])", text)
        if not match:
            raise json.JSONDecodeError("No JSON found in model output", text, 0)
        text = text[match.start():]

        # 3. Replace literal control characters inside the JSON with safe escapes.
        #    We only want to fix chars inside string values, but a simple
        #    pass over the raw bytes is safe here: \n/\t/\r that are already
        #    escaped (i.e. appear as two chars \ + n) are untouched.
        cleaned = []
        in_string = False
        escape_next = False
        for ch in text:
            if escape_next:
                cleaned.append(ch)
                escape_next = False
                continue
            if ch == "\\":
                escape_next = True
                cleaned.append(ch)
                continue
            if ch == '"':
                in_string = not in_string
                cleaned.append(ch)
                continue
            if in_string and ch in ("\n", "\r", "\t"):
                # Replace bare control char with its JSON escape sequence
                cleaned.append(repr(ch)[1:-1])  # "\n" -> "\\n" etc.
                continue
            cleaned.append(ch)
        text = "".join(cleaned)

        # 4. Try parsing as-is first
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass

        # 5. Truncation recovery: trim to the last complete element and close
        #    the array/object.  Works by walking backwards from the end to find
        #    the last } or ] that closes a top-level element.
        #    e.g.  [{"url":...},{"url":...   ->  [{"url":...}]
        opener = text[0]
        closer = "]" if opener == "[" else "}"

        # Find the last occurrence of the matching closer for a top-level element
        last_close = text.rfind("}")  if opener == "[" else text.rfind("}")
        if last_close == -1:
            raise json.JSONDecodeError("Cannot recover truncated JSON", text, 0)

        candidate = text[: last_close + 1]
        if opener == "[" and not candidate.startswith("["):
            candidate = "[" + candidate
        if not candidate.endswith(closer):
            candidate = candidate + closer

        return json.loads(candidate)