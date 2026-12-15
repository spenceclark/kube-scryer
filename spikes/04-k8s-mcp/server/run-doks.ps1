# Run doks.py ask with the Anthropic key from the User-scope environment (never printed).
$env:ANTHROPIC_API_KEY = [Environment]::GetEnvironmentVariable('ANTHROPIC_API_KEY', 'User')
Set-Location $PSScriptRoot
uv run python doks.py ask @args
