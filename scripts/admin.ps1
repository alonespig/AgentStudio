param([ValidateSet("init-admin","reset-admin")][string]$Command = "init-admin")
$ErrorActionPreference = "Stop"
Push-Location (Join-Path (Split-Path $PSScriptRoot -Parent) "backend")
try {
    & .\.venv\Scripts\python.exe -m alembic upgrade head
    if ($LASTEXITCODE) { throw "Migration failed" }
    & .\.venv\Scripts\python.exe -m app.cli $Command
    $result = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $result
