# Run generate.py with the Anthropic key from the User-scope environment (never printed).
$env:ANTHROPIC_API_KEY = [Environment]::GetEnvironmentVariable('ANTHROPIC_API_KEY', 'User')
$env:PYDANTIC_AI_NO_BANNER = '1'
Set-Location $PSScriptRoot
uv run python generate.py @args
