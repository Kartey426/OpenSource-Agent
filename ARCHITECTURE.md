# OSS Issue Agent — Architecture

> A zero-cost on-demand pipeline that finds, ranks, health-checks repos, deep-dives into top issues, and emails you a digest.
> Runs locally via `Run-Agent.ps1` with a **local Ollama model** on your GPU.

---

## High-level flow

```
Run-Agent.ps1 (on demand)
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
│  3. Rank with LLM   │─►─── mistral:7b / phi3 / …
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

### Trigger — `Run-Agent.ps1`

The pipeline is triggered **on demand** by running `.\Run-Agent.ps1` from the repo root.
There is no scheduler — run it whenever you want a digest. To automate it, point
Windows Task Scheduler at `Run-Agent.ps1` (see [USAGE.md](USAGE.md)).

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
ollama_model: mistral:7b
ollama_base_url: http://localhost:11434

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

The ranker runs **twice** on the same batch and averages the scores. LLM rankings have
1–2 point of noise on borderline issues — averaging two passes stabilises the order
without significantly increasing runtime (GPU inference is fast).

Each pass sends a compact JSON payload (url + repo + title + first 400 chars of body + comment count)
and receives `{url, score, reason}` sorted descending.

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
| `mistral:7b` | ~4 GB | `ollama pull mistral:7b` | Good default |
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

### Step 7 — Persist State

**Script:** `scripts/agent.py` → `persist()`

After the digest is sent, three files are written to disk:

- `seen_issues.json` — updated with every URL fetched this run (not just top-N), so the same issue never appears again
- `repo_health_cache.json` — updated health scores; entries expire after 1 day and are re-fetched next run
- `digest.log` — the formatted digest is appended with a timestamp header (always, even if email fails)

All three files are gitignored — they live locally and persist between runs automatically.

---

## Setup checklist

See **[SETUP.md](SETUP.md)** for detailed step-by-step instructions.

```
□ Python venv created: py -3.14 -m venv .venv && pip install -r requirements.txt
□ GITHUB_TOKEN set in PowerShell profile
□ Gmail App Password created
□ GMAIL_ADDRESS + GMAIL_APP_PASSWORD set in PowerShell profile
□ config.yaml — email_to and languages configured
□ Ollama installed + mistral:7b pulled
□ setup\Set-OllamaEnv.ps1 run once (memory limits)
□ .\Run-Agent.ps1 run once to verify end-to-end
```

---

## Cost breakdown

| Component | Cost |
|---|---|
| GitHub API | Free with token (5 000 req/hr) |
| Ollama model inference | **$0** (runs on your RTX 3050 GPU) |
| Gmail delivery | Free (Gmail free tier) |
| **Total** | **$0 / year** |

---

## File layout

```
.
├── .github/
│   └── workflows/
│       └── digest.yml             # Legacy Actions workflow (unused — kept for reference)
├── scripts/
│   ├── agent.py               # Orchestrator: wires all 7 steps together
│   ├── config.py              # Loads config.yaml + env vars into AppConfig dataclass
│   ├── github_client.py       # All GitHub REST API calls (search, health, deep-dive)
│   ├── ollama_client.py       # Ranking prompt + deep-dive synthesis prompt
│   ├── notifier.py            # Format digest, send email, append to digest.log
│   ├── state.py               # Read/write seen_issues.json + repo_health_cache.json
│   ├── test_github_client.py  # Manual smoke test for GitHubClient
│   ├── eval_ranker.py         # Diagnostic: tier separation, spread, consistency
│   ├── test_ranker_sanity.py  # pytest: does obvious good issue beat obvious bad?
│   └── golden_set.json        # Manually labelled issues for eval_ranker.py
├── setup/
│   ├── Install-Runner.ps1     # Legacy: installs self-hosted Actions runner (unused)
│   └── Set-OllamaEnv.ps1      # One-time: sets Ollama memory/GPU env vars persistently
├── Run-Agent.ps1              # Entry point: activate venv, start Ollama, run agent
├── config.yaml                # Your settings (languages, model, email, health thresholds)
├── requirements.txt           # Python dependencies (requests, pyyaml)
├── seen_issues.json           # Dedup store (gitignored — local only)
├── repo_health_cache.json     # Cached health scores (gitignored — local only)
├── digest.log                 # Append-only digest history (gitignored — local only)
├── SETUP.md                   # First-time setup instructions
├── USAGE.md                   # Day-to-day usage, tuning, testing
└── ARCHITECTURE.md            # This document
```
