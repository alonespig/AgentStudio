# Optional Windows development PostgreSQL, never used inside Compose.
param([ValidateSet("start","stop")][string]$Action = "start")
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$bin = ".local\node_modules\@embedded-postgres\windows-x64\native\bin"
$pg = ".local\pgdata"
if (!(Test-Path -LiteralPath "$bin\pg_ctl.exe")) {
    throw "Install locally with npm.cmd --prefix .local install --ignore-scripts @embedded-postgres/windows-x64@17.12.0-beta.19"
}
if ($Action -eq "stop") {
    & "$bin\pg_ctl.exe" -D $pg -m fast -w stop
    exit $LASTEXITCODE
}
if (!(Test-Path -LiteralPath ".env")) { throw "Run scripts/configure.py first" }
if (!(Test-Path -LiteralPath "$pg\PG_VERSION")) {
    $pw = (Get-Content -LiteralPath .env | Where-Object { $_.StartsWith("POSTGRES_PASSWORD=") }).Substring(18)
    $tempFile = Join-Path ".local" ([System.IO.Path]::GetRandomFileName())
    try {
        Set-Content -LiteralPath $tempFile -Value $pw -Encoding ascii
        & "$bin\initdb.exe" --pgdata=$pg --username=agentstudio --pwfile=$tempFile --auth=scram-sha-256 -E UTF8 --locale=C
        if ($LASTEXITCODE) { throw "PostgreSQL initialization failed" }
    } finally {
        Remove-Item -LiteralPath $tempFile -ErrorAction SilentlyContinue
    }
}
& "$bin\pg_ctl.exe" -D $pg status | Out-Null
if ($LASTEXITCODE) {
    & "$bin\pg_ctl.exe" -D $pg -l ".local\postgres.log" -o "-p 55432 -h 127.0.0.1" -w start
    if ($LASTEXITCODE) { throw "PostgreSQL failed to start" }
}
& "backend\.venv\Scripts\python.exe" "scripts\local-db.py"
exit $LASTEXITCODE
