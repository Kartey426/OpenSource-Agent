# setup/Set-OllamaEnv.ps1
#
# Run this ONCE to configure Ollama environment variables as persistent
# user-level environment variables on Windows.
# After running, restart your terminal (or log out/in) for changes to take effect.
#
# Usage:
#   .\setup\Set-OllamaEnv.ps1

$vars = @{
    # Never load more than one model into VRAM/RAM at a time
    OLLAMA_MAX_LOADED_MODELS = "1"

    # Unload the model from memory immediately after a request finishes.
    # Without this Ollama keeps the model hot for 5 minutes — wasting VRAM while you work.
    OLLAMA_KEEP_ALIVE        = "0"

    # Single inference at a time — no parallel requests needed for this pipeline
    OLLAMA_NUM_PARALLEL      = "1"

    # Explicitly tell Ollama to use CUDA (your RTX 3050).
    # Ollama auto-detects this, but setting it explicitly prevents fallback to CPU.
    OLLAMA_GPU_LAYERS        = "99"   # 99 = push as many layers to GPU as possible
}

foreach ($key in $vars.Keys) {
    [System.Environment]::SetEnvironmentVariable($key, $vars[$key], "User")
    Write-Host "Set $key = $($vars[$key])"
}

Write-Host ""
Write-Host "Done. Restart your terminal or log out/in for changes to take effect."
Write-Host "Verify with: ollama serve (check startup logs for GPU detection)"
