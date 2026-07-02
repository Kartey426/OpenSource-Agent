# OSS Issue Agent

On-demand GitHub "good first issue" digest — powered by **Ollama** (free local LLM) running on your own GPU.
Filters for **actively maintained repos**, and produces a **full contributor brief** for the top 5 issues. Delivered to your **inbox via Gmail**.

## Quick start

1. Follow **[SETUP.md](SETUP.md)** to install dependencies, configure Gmail, and pull the Ollama model
2. Edit **`config.yaml`** — set your languages, model, `email_to`, and health thresholds
3. Run:

```powershell
.\Run-Agent.ps1
```

That's it. Whenever you run it, the agent will:
- Search GitHub for fresh "good first issues" in your languages
- Skip anything you've already seen
- Rank issues using a local Ollama model on **your GPU** (runs twice, scores averaged for stability)
- **Health-check every repo** — drop issues from inactive, low-star, or unresponsive projects
- **Deep-dive the top 5** — fetch the full issue thread, prior PRs, README, and CONTRIBUTING.md, then synthesise a contributor brief
- **Email you the digest** + write to `digest.log`

## Configuration

See [`config.yaml`](config.yaml) — change languages, labels, model, top_n, email, and health thresholds.

```yaml
ollama_model: mistral:7b
email_to: your.email@gmail.com

health:
  min_stars: 100
  min_forks: 10
  max_days_since_last_commit: 90
  min_merged_prs_last_90d: 3
```

**Recommended Ollama models (by VRAM):**

| Model | VRAM | Notes |
|---|---|---|
| `phi3` | 2.3 GB | Fastest, good for low-end GPUs |
| `mistral:7b` | ~4 GB | Good default |
| `llama3:8b-q4_0` | 4.7 GB | Spills into RAM on 4 GB VRAM — avoid |

## Docs

| File | What's in it |
|---|---|
| **[SETUP.md](SETUP.md)** | First-time setup: Python env, GitHub token, Gmail, Ollama |
| **[USAGE.md](USAGE.md)** | Day-to-day usage, tuning, testing, state management |
| **[ARCHITECTURE.md](ARCHITECTURE.md)** | Full pipeline breakdown, health formula, LLM prompts, file layout |

## Cost

**$0.** Local GPU inference + Gmail free tier + GitHub API free tier.
