# Starts the spike 1 backend on loopback. Picks up ANTHROPIC_API_KEY from the user environment
# if this shell was started before it was set. Extra env vars (KS_*) pass straight through.
if (-not $env:ANTHROPIC_API_KEY) {
    $env:ANTHROPIC_API_KEY = [Environment]::GetEnvironmentVariable('ANTHROPIC_API_KEY', 'User')
}
$env:PYDANTIC_AI_NO_BANNER = '1'
$env:PYDANTIC_AI_NO_VERSION_CHECK = '1'
Set-Location $PSScriptRoot
uv run uvicorn app:app --host 127.0.0.1 --port 8001
