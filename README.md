# OSS Issue Agent

Daily GitHub "good first issue" digest — powered by **Ollama** (free local LLM) + a **self-hosted GitHub Actions runner** on your own machine.
Filters for **actively maintained repos**, and produces a **full contributor brief** for the top 5 issues. Delivered to your **inbox via Gmail**.

## Quick start

1. **Fork this repo** (or create a new one and copy these files)
2. Edit **`config.yaml`** — set your languages, model, `email_to`, and repo health thresholds
3. Follow **[SETUP.md](SETUP.md)** to install the self-hosted runner and configure Gmail
4. Run the workflow manually once: *Actions → OSS Daily Digest → Run workflow*

That's it. Trigger the workflow whenever you want a digest (or set a cron schedule). The agent will:
- Search GitHub for fresh "good first issues" in your languages
- Skip anything you've already seen
- Score and rank them using a local Ollama model running on **your GPU** (free, fast)
- **Health-check every repo** — drop issues from inactive, low-star, or unresponsive projects
- **Deep-dive the top 5** — fetch the full issue thread, prior PRs, README, and CONTRIBUTING.md, then synthesise a contributor brief: what to do, which files to touch, prior attempts, setup steps, and gotchas
- **Email you the digest** via Gmail (or write to `digest.log` if email isn't configured)
- Commit the updated dedup store back to the repo

## Configuration

See [`config.yaml`](config.yaml) — change languages, labels, model, top_n, email, and health thresholds.

```yaml
ollama_model: mistral:7b-q4_0   # fits in 4 GB VRAM (RTX 3050)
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
| `mistral:7b-q4_0` | 3.8 GB | Best quality that fits in 4 GB VRAM |
| `llama3:8b-q4_0` | 4.7 GB | Spills into RAM on 4 GB VRAM — avoid |

## Setup

See **[SETUP.md](SETUP.md)** for step-by-step instructions covering:
- GitHub personal access token (local testing only)
- Gmail App Password (for email delivery)
- Self-hosted Actions runner installation
- Ollama model pull and memory configuration

## Architecture

See **[ARCHITECTURE.md](ARCHITECTURE.md)** for a full breakdown of all 7 pipeline steps, the health scoring formula, the LLM prompts, and the file layout.

## Cost

**$0 / year.** Self-hosted runner on your own hardware + Ollama local GPU inference + Gmail free tier.
