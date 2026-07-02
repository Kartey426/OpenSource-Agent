# Usage Guide

Everything you need to know to run, tune, and test the OSS Issue Agent day-to-day.

---

## Running the agent

```powershell
# From repo root
.\Run-Agent.ps1
```

This activates the venv, starts Ollama if it's not running, and executes the full pipeline.

What happens:
1. GitHub is searched for fresh "good first issues" in your configured languages
2. Issues you've already seen are filtered out (`seen_issues.json`)
3. Remaining issues are **ranked twice** by the LLM and scores averaged for stability
4. Each repo is health-checked — issues from inactive/tiny projects are dropped
5. Full contributor briefs are synthesised for the top 5 issues
6. Digest is emailed to you + appended to `digest.log`
7. `seen_issues.json` and `repo_health_cache.json` are updated on disk

---

## Reading the digest

### Deep-dive issues (top 5)

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
DEEP DIVE #1  [score 9/10 · health 82]
Fix off-by-one in pagination helper
org/repo  |  ⭐ 4200

WHAT TO DO
get_page() returns 11 items instead of 10 on page 2. Fix the slice
end index in utils/pagination.py line 18 — <= should be <.

FILES LIKELY INVOLVED
  utils/pagination.py  ·  tests/test_pagination.py

PRIOR ART
No prior PRs. Maintainer confirmed the fix location in a comment.

SETUP
  pip install -e ".[dev]"  &&  pytest tests/

DIFFICULTY  easy  —  Gotcha: mock the HTTP layer in tests, don't call live API.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
https://github.com/org/repo/issues/42
```

### Short-summary issues (6–10)

```
6. [7/10] Add --verbose flag description to CLI help   [health 91]
   org/repo | ⭐ 8100
   Well-scoped, no domain knowledge needed, exact file identified.
   https://github.com/org/repo/issues/99
```

**Score** = LLM beginner-friendliness rating (1–10), averaged over 2 passes.  
**Health** = repo health score (0–100) based on stars, forks, recency, merge rate.

---

## Configuring what you get

Edit `config.yaml`:

```yaml
languages:
  - Python
  - TypeScript
  - Go
  - Rust            # add/remove languages freely

labels:
  - "good first issue"   # can add more labels e.g. "help wanted"

top_n: 10           # total issues in the digest
deep_dive_n: 5      # how many get the full brief (must be ≤ top_n)

ollama_model: mistral:7b
ollama_base_url: http://localhost:11434

email_to: your.email@gmail.com

health:
  min_stars: 100                  # raise to 500 for larger/more active projects only
  min_forks: 10
  max_days_since_last_commit: 90  # lower to 30 for very active repos only
  min_merged_prs_last_90d: 3
```

---

## Adjusting the health filter

The health filter is the most impactful tuning lever. If you're getting too few results, loosen it. If results are low quality, tighten it.

| Want | Change |
|---|---|
| More results | Lower `min_stars`, `min_forks`, `min_merged_prs_last_90d` |
| Higher quality repos only | Raise `min_stars` to 500+, lower `max_days_since_last_commit` to 30 |
| Include newer/smaller projects | Lower `min_stars` to 50, `min_forks` to 5 |

---

## Swapping the Ollama model

Edit `ollama_model` in `config.yaml`, then pull the model if not already present:

```powershell
ollama pull phi3          # 2.3 GB — fastest, fits comfortably in 4 GB VRAM
ollama pull mistral:7b    # ~4 GB — good default, what we use
```

After swapping, run the sanity test to verify the new model discriminates correctly:

```powershell
.\.venv\Scripts\Activate.ps1
pytest scripts/test_ranker_sanity.py -v
```

---

## Testing components individually

### GitHub API (search, health, deep-dive)

```powershell
.\.venv\Scripts\Activate.ps1
python scripts/test_github_client.py
```

Tests every method against the real GitHub API using `psf/requests` as a stable test repo.
Requires `GITHUB_TOKEN` to be set.

### Ranker sanity (LLM discrimination)

```powershell
pytest scripts/test_ranker_sanity.py -v
```

Checks that an obviously good issue (clear, specific, maintainer-engaged) scores higher than
an obviously bad one (vague, no repro). Requires Ollama running.

Skips automatically if Ollama isn't available — safe to run without it.

### Ranker quality evaluation

```powershell
python scripts/eval_ranker.py
```

Runs the ranker against `scripts/golden_set.json` and reports:
- **Tier separation** — do "good" issues actually score higher than "bad" ones?
- **Score spread** — is the model discriminating or hedging around 6-7?
- **Top-k sanity** — do "good" issues land in the top half?
- **Consistency** — how much does rank order swing across 3 runs?

**Fill `scripts/golden_set.json` with real issues from your `digest.log`** before running this.
The placeholder examples in the file are just to show the format.

---

## State files

| File | What it is | Reset it when |
|---|---|---|
| `seen_issues.json` | URLs of every issue you've been shown | You want to re-see all past issues |
| `repo_health_cache.json` | Cached repo health scores (1 day TTL) | Repos seem stale or wrongly excluded |
| `digest.log` | Full append-only history of every digest | Never — it's your personal archive |

To reset seen issues (get a fresh batch):
```powershell
echo "[]" > seen_issues.json
```

To reset the health cache:
```powershell
echo "{}" > repo_health_cache.json
```

---

## Email not arriving?

1. Check `digest.log` — the digest is always written there regardless of email status
2. Verify env vars are set: `$env:GMAIL_ADDRESS` and `$env:GMAIL_APP_PASSWORD`
3. Check your Gmail App Password hasn't expired (regenerate at https://myaccount.google.com/apppasswords)
4. Check spam folder

---

## Scheduling automatic runs (optional)

To run the agent automatically without GitHub Actions, use Windows Task Scheduler:

1. Open **Task Scheduler** → **Create Basic Task**
2. Name: `OSS Agent`
3. Trigger: **Daily** at your preferred time
4. Action: **Start a program**
   - Program: `powershell.exe`
   - Arguments: `-NonInteractive -File "C:\path\to\repo\Run-Agent.ps1"`
5. Finish

The agent will run whether or not you're at your desk — `digest.log` catches the output,
and the email lands in your inbox whenever it runs.
