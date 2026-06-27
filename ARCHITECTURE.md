# OSS Issue Agent — Architecture

> A zero-cost daily pipeline that finds, ranks, health-checks repos, deep-dives into top issues, and emails you a digest.
> Runs on a **self-hosted GitHub Actions runner** on your own machine with a **local Ollama model** on your GPU.

---

## High-level flow

```
GitHub Actions (workflow_dispatch or cron)
        │
        ▼
┌─────────────────────┐      config.yaml
│  1. Search issues   │◄─── (your languages,
│  filtered by lang   │      labels, top_n)
└────────┬────────────┘
         │  GitHub Issues API
         │  free · 5 000 req/hr with token
         ▼
┌─────────────────────┐      seen_issues.json
│  2. Filter seen     │◄──► (dedup store –
│  skip already-seen  │      committed to repo)
└────────┬────────────┘
         │
         ▼
┌─────────────────────┐      Ollama (local on your GPU)
│  3. Rank with LLM   │─►─── mistral:7b-q4_0 / phi3 / …
│  score + explain    │      ~$0 / year
└────────┬────────────┘
         │
         ▼
┌─────────────────────┐      GitHub Repo API
│  4. Repo health     │─►── stars, forks, last commit,
│  score each repo    │      PR merge time, open issues
└────────┬────────────┘
         │  drop repos below health threshold
         ▼
┌─────────────────────┐      GitHub API (issues, PRs,
│  5. Deep-dive       │─►── README, CONTRIBUTING.md)
│  top 5 issues only  │      + Ollama synthesis
└────────┬────────────┘
         │
         ▼
┌─────────────────────┐      Gmail SMTP
│  6. Send digest     │─►─── email to configured address
│  push notification  │      + digest.log fallback (always)
└────────┬────────────┘
         │
         ▼
┌─────────────────────┐      GitHub repo
│  7. Commit & persist│─►── stores seen_issues.json
│  update dedup store │      + digest.log history
└─────────────────────┘
```

---

## Components

### Trigger — GitHub Actions

| Field | Value |
|---|---|
| Trigger | `workflow_dispatch` (manual) |
| Schedule | Uncomment cron in `digest.yml` for automatic daily runs |
| Runner | **Self-hosted** (your laptop with RTX 3050 / 8 GB RAM) |
| Manual trigger | Supported via Actions tab → Run workflow |

The runner is a Windows service installed on your machine. It picks up queued jobs whenever your laptop is on. No cloud infrastructure to maintain.

---

### Config — `config.yaml`

Your personal settings, committed to the repo.

```yaml
languages:
  - Python
  - TypeScript
  - Go
  - Rust

labels:
  - "good first issue"

top_n: 10
deep_dive_n: 5          # how many top-ranked issues get the full deep-dive
ollama_model: mistral   # swap for llama3, phi3, gemma2, qwen2, codellama …

# Repo health thresholds — issues from repos below these are dropped
health:
  min_stars: 100
  min_forks: 10
  max_days_since_last_commit: 90   # repos silent for 3+ months are excluded
  min_merged_prs_last_90d: 3       # must show active merging
```

---

### Step 1 — Search GitHub Issues

**Script:** `scripts/agent.py` → `search_issues()`  
**API:** `GET /search/issues`  
**Auth:** `GITHUB_TOKEN` secret (automatically provided by Actions, no setup needed)

For each language in `config.yaml` the agent runs a query like:

```
is:open is:issue label:"good first issue" language:Python sort:updated
```

Up to 20 results per language are fetched. The raw issue title, body (truncated to 800 chars), labels, and comment count are retained for the next steps.

---

### Step 2 — Filter Seen Issues

**Script:** `scripts/agent.py` → `filter_seen()`  
**Store:** `seen_issues.json` (a flat JSON array of URLs, committed to the repo)

Issue URLs are checked against the store. Already-seen issues are discarded. After the run the store is updated with every URL that was fetched (not just the top-N), so the same issue is never presented twice.

The store grows by at most `languages × 20` entries per day and stays small in practice because closed issues fall out of the search results naturally.

---

### Step 3 — Rank with Ollama

**Script:** `scripts/agent.py` → `rank_with_ollama()`  
**Runtime:** Ollama running on your machine (GPU inference via CUDA)  
**Model:** configured via `ollama_model` in `config.yaml`

#### Why self-hosted Ollama instead of a cloud API?

| | Cloud API (OpenAI / Anthropic) | Ollama (local GPU) |
|---|---|---|
| Cost | ~$0.15–$5 / year | **$0** |
| API key needed | Yes | No |
| Network round-trip | Yes | No (local HTTP) |
| Model choice | Fixed | Any GGUF-compatible model |
| Speed on RTX 3050 | ~1s/req (network) | ~30–50 tok/s (GPU) |

#### How ranking works

A single prompt is sent with a compact JSON array of all new issues (url + repo + title + first 400 chars of body + comment count). The model returns a JSON array of `{url, score, reason}` objects sorted descending by score.

```
Score criteria (1-10, high = good first issue):
  + Clear, specific description of what needs to change
  + No deep domain knowledge required
  + Maintainer has engaged in comments
  − Vague scope ("improve performance", "refactor X")
  − Requires understanding the full codebase
  − No maintainer response
```

If Ollama fails (model not pulled, timeout, malformed JSON) the agent falls back to unranked order and logs a warning — the digest still sends.

#### Recommended models (RTX 3050, 4 GB VRAM)

| Model | VRAM | Pull command | Notes |
|---|---|---|---|
| `phi3` | 2.3 GB | `ollama pull phi3` | Fastest; good for weak GPUs |
| `mistral:7b-q4_0` | 3.8 GB | `ollama pull mistral:7b-q4_0` | Best quality at 4 GB VRAM |
| `llama3:8b-q4_0` | 4.7 GB | `ollama pull llama3:8b-q4_0` | Spills to RAM — avoid on 4 GB |

---

### Step 4 — Repo Health Score

**Script:** `scripts/agent.py` → `health_filter()`  
**API:** `GET /repos/{owner}/{repo}` · `GET /repos/{owner}/{repo}/pulls` (merged, last 90 days)

After ranking, every unique repo in the candidate list is evaluated before any issue advances further. Repos that fall below any threshold in `config.yaml` are dropped entirely — issues from ghost projects or tiny side projects never make it into the digest.

#### Signals collected per repo

| Signal | API field | What it measures |
|---|---|---|
| Stars | `stargazers_count` | Community interest / adoption |
| Forks | `forks_count` | Active developer base |
| Days since last commit | `pushed_at` | Is anyone still working on it? |
| Merged PRs last 90 days | `/pulls?state=closed&merged` | Do maintainers actually review and merge? |
| Open issue ratio | `open_issues_count / stargazers_count` | Overwhelmed maintainers vs healthy queue |

#### Health score formula

```
health_score = (
    min(stars / 1000, 1.0) * 30     # up to 30 pts for popularity
  + min(forks / 100,  1.0) * 20     # up to 20 pts for developer adoption
  + recency_score                   * 30     # 30 pts if committed this week, scaling to 0 at 90 days
  + min(merged_prs_90d / 10, 1.0)  * 20     # up to 20 pts for merge activity
)
# Max = 100. Repos scoring below config health thresholds are discarded.
```

Repo health data is cached per run (one API call per unique repo, not per issue) to stay well within rate limits.

---

### Step 5 — Issue Deep-Dive (top 5 only)

**Script:** `scripts/agent.py` → `deep_dive()`  
**Applies to:** the top 5 issues after ranking + health filtering  
**APIs used:** issue thread · linked PRs · `README.md` · `CONTRIBUTING.md`  
**LLM:** Ollama (same model, second prompt)

For each of the top 5 issues the agent fetches additional context and asks the LLM to synthesise a contributor brief. This is the multi-step retrieval that justifies the extra API calls.

#### Data fetched per issue

```
1. Full issue thread          GET /repos/{owner}/{repo}/issues/{n}/comments
   → what has already been discussed, any maintainer hints

2. Linked/referenced PRs      scan issue body + comments for #PR mentions
   → was this attempted before? what approach did others take?

3. README (first 2 000 chars) GET /repos/{owner}/{repo}/readme  (base64 decoded)
   → project purpose, tech stack, local dev setup

4. CONTRIBUTING.md            GET /repos/{owner}/{repo}/contents/CONTRIBUTING.md
   → how to run tests, branch naming, sign-off requirements
```

#### Deep-dive prompt

```
You are an expert open source mentor. Write a practical contributor brief.
Rules:
  - Be specific. Name actual files, functions, or modules where possible.
  - Scan comments for #<number> PR references — those are prior attempts.
  - difficulty must be: trivial, easy, medium, or hard
  - Use null (not the string 'None') when info is absent.

Return JSON: {summary, files_likely, prior_art, setup_steps, difficulty, gotchas}
```

#### Output in digest

Issues 1–5 get the full brief; issues 6–10 get the short summary from Step 3.

```
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
DEEP DIVE #1  [score 9/10 · health 82]
Fix pagination bug in REST client
org/repo  |  ⭐ 4200

WHAT TO DO
Add a next_page check in client/rest.py before yielding results.
The paginator currently stops after the first page silently.

FILES LIKELY INVOLVED
  client/rest.py  ·  tests/test_pagination.py

PRIOR ART
PR #318 attempted this in 2023 but was closed — maintainer wants
the fix in rest.py, not a wrapper.

SETUP
  pip install -e ".[dev]"  &&  pytest tests/

DIFFICULTY  easy  —  Gotcha: mock the HTTP layer, don’t hit live API in tests.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
https://github.com/org/repo/issues/42
```

---

### Step 6 — Send Daily Digest

**Script:** `scripts/notifier.py` → `send_email()` / `append_to_log()`

The digest is structured in two tiers — deep-dive briefs for the top 5, short summaries for the rest:

```
# Issues 1-5: full deep-dive brief (see Step 5 format above)

# Issues 6-10: short summary
6. [7/10] Add --verbose flag to CLI   [health 91]
   org/repo | ⭐ 8100
   Well-described, isolated change with no domain knowledge needed.
   https://github.com/org/repo/issues/99
```

Two delivery modes run on every run:

| Mode | How | Setup |
|---|---|---|
| Email | Gmail SMTP via `smtplib` (port 587, TLS) | Set `GMAIL_ADDRESS` + `GMAIL_APP_PASSWORD` secrets |
| Log file | Appended to `digest.log` in the repo | Automatic, no setup |

Email uses Python's built-in `smtplib` — no extra dependencies.

---

### Step 7 — Commit and Persist

```yaml
- name: Commit seen_issues.json
  run: |
    git add seen_issues.json digest.log repo_health_cache.json
    git commit -m "chore: update dedup store [skip ci]"
    git push
```

The `[skip ci]` trailer prevents the commit from re-triggering the workflow. Three files are committed atomically:

- `seen_issues.json` — dedup store so issues are never repeated
- `digest.log` — full append-only history of every digest sent
- `repo_health_cache.json` — repo health scores cached across runs (avoids re-fetching the same repos daily)

---

## Setup checklist

See **[SETUP.md](SETUP.md)** for detailed step-by-step instructions.

```
□ Fork / create a new GitHub repo
□ Edit config.yaml (languages, model, email_to)
□ Install Ollama + pull mistral:7b-q4_0
□ Run setup\Set-OllamaEnv.ps1 (memory limits)
□ Create Gmail App Password → add GMAIL_ADDRESS + GMAIL_APP_PASSWORD to repo secrets
□ Run setup\Install-Runner.ps1 to install self-hosted Actions runner
□ Verify runner shows Idle in GitHub → Settings → Actions → Runners
□ Trigger workflow manually once to verify
```

---

## Cost breakdown

| Component | Cost |
|---|---|
| GitHub Actions (public repo) | Free (unlimited minutes) |
| GitHub Actions (private repo) | Free up to 2 000 min/month; job takes ~3-6 min on GPU |
| GitHub Issues API | Free with token (5 000 req/hr) |
| GitHub Repo / PR / Contents API | Free with token; ~50-70 calls per run |
| Ollama model inference | **$0** (runs on your RTX 3050 GPU) |
| Gmail delivery | Free (Gmail free tier) |
| **Total** | **$0 / year** |

---

## File layout

```
.
├── .github/
│   └── workflows/
│       └── digest.yml             # Actions workflow (self-hosted runner, manual trigger, Ollama, commit)
├── scripts/
│   ├── agent.py               # Orchestrator: wires all 7 steps together
│   ├── config.py              # Loads config.yaml + env vars into AppConfig dataclass
│   ├── github_client.py       # All GitHub REST API calls (search, health, deep-dive)
│   ├── ollama_client.py       # Ranking prompt + deep-dive synthesis prompt
│   ├── notifier.py            # Format digest, send email, append to digest.log
│   ├── state.py               # Read/write seen_issues.json + repo_health_cache.json
│   └── test_github_client.py  # Manual smoke test for GitHubClient
├── setup/
│   ├── Install-Runner.ps1     # One-time: installs self-hosted Actions runner as Windows service
│   └── Set-OllamaEnv.ps1      # One-time: sets Ollama memory/GPU env vars persistently
├── config.yaml                # Your profile settings (languages, model, email, health thresholds)
├── seen_issues.json           # Dedup store – auto-updated by the workflow
├── repo_health_cache.json     # Cached health scores – avoids redundant API calls
├── digest.log                 # Append-only digest history
├── requirements.txt           # Python dependencies (requests, pyyaml)
├── SETUP.md                   # Step-by-step setup instructions
└── ARCHITECTURE.md            # This document
```
