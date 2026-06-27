# Setup Guide

Everything you need before running `Run-Agent.ps1` for the first time.
The agent runs **locally on demand** — no GitHub Actions, no scheduler, no server.

---

## 1. Python environment

Requires Python 3.11+. Check with `py --list`.

```powershell
# From repo root
py -3.14 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

---

## 2. GitHub Personal Access Token

Needed to call the GitHub API (search issues, fetch repo data, etc.).

### Create a token

1. Go to → https://github.com/settings/tokens
2. Click **"Generate new token (classic)"**
3. Name: `OSS Agent`
4. Expiry: 90 days (or no expiry)
5. Scopes: tick **`public_repo`** only
6. Click **"Generate token"** → copy the `ghp_...` value immediately (shown once)

### Save it as an environment variable

```powershell
# Current terminal session only
$env:GITHUB_TOKEN = "ghp_xxxxxxxxxxxxxxxxxxxx"
```

To make it persist across sessions, add it to your PowerShell profile:

```powershell
notepad $PROFILE
# Add this line and save:
$env:GITHUB_TOKEN = "ghp_xxxxxxxxxxxxxxxxxxxx"
```

**Never commit this value.** `.gitignore` already excludes `.env` and similar files.

---

## 3. Gmail App Password

Used to email you the digest. Not required — if skipped, the digest is only written to `digest.log`.

### Prerequisite

Your Gmail account must have **2-Step Verification enabled**.
Check at → https://myaccount.google.com/security

### Create the app password

1. Go to → https://myaccount.google.com/apppasswords
2. App name: `OSS Agent` → click **Create**
3. Copy the 16-character code (shown once, e.g. `abcd efgh ijkl mnop`)
4. Remove the spaces: `abcdefghijklmnop`

### Save as environment variables

```powershell
$env:GMAIL_ADDRESS      = "your.email@gmail.com"
$env:GMAIL_APP_PASSWORD = "abcdefghijklmnop"
```

Add both to your PowerShell profile (same as the GitHub token above) to persist them.

---

## 4. config.yaml — set your email address

Open `config.yaml` and update:

```yaml
email_to: your.email@gmail.com
```

This is the **recipient** address. It can be your Gmail or any other inbox.

---

## 5. Ollama — one-time install and model pull

1. Download and install Ollama from https://ollama.com/download
2. Pull the model once:

```powershell
ollama pull mistral:7b-q4_0
```

This downloads ~4 GB to `~/.ollama/models` and is reused on every subsequent run.

### Configure memory limits (recommended for 8 GB RAM)

Run once to set persistent Windows environment variables that prevent VRAM/RAM spikes:

```powershell
.\setup\Set-OllamaEnv.ps1
```

Then restart your terminal. This sets:

- `OLLAMA_KEEP_ALIVE=0` — unloads model immediately after use
- `OLLAMA_MAX_LOADED_MODELS=1` — never loads more than one model at a time
- `OLLAMA_GPU_LAYERS=99` — pushes all layers to your RTX 3050 GPU

---

## 6. Running the agent

```powershell
# From repo root (activates venv automatically)
.\Run-Agent.ps1
```

Output:

- Email sent to `email_to` (if Gmail is configured)
- `digest.log` appended (always, as permanent history)
- `seen_issues.json` updated (so the same issues are never shown again)
- `repo_health_cache.json` updated (avoids redundant API calls next run)

---

## Summary checklist

```
□ Python venv created and dependencies installed
□ GITHUB_TOKEN set in PowerShell profile
□ Gmail 2-Step Verification enabled
□ Gmail App Password created
□ GMAIL_ADDRESS set in PowerShell profile
□ GMAIL_APP_PASSWORD set in PowerShell profile
□ config.yaml — email_to set to your address
□ Ollama installed + mistral:7b-q4_0 pulled
□ Set-OllamaEnv.ps1 run once
□ Run-Agent.ps1 once to verify everything works
```
