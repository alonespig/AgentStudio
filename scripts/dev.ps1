# Start the API, worker and frontend. Start the database first.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot -Parent)
$log = New-Item -ItemType Directory -Force .local
$python = (Resolve-Path "backend\.venv\Scripts\python.exe").Path
$node = (Get-Command node.exe).Source
if (!(Test-Path "frontend/node_modules/vite/bin/vite.js")) { throw "Run npm ci under frontend" }
foreach ($port in 8000,5173) {
    if (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue) {
        throw "Port $port already in use"
    }
}
& $python -m alembic -c backend/alembic.ini upgrade head
if ($LASTEXITCODE) { throw "Database migration failed" }
$api = Start-Process -FilePath $python -WorkingDirectory "$PWD\backend" -ArgumentList "-m","uvicorn","app.main:app","--host","127.0.0.1","--port","8000" -WindowStyle Hidden -PassThru -RedirectStandardError "$log\backend.log" -RedirectStandardOutput "$log\access.log"
$worker = Start-Process -FilePath $python -WorkingDirectory "$PWD\backend" -ArgumentList "-m","app.worker" -WindowStyle Hidden -PassThru -RedirectStandardError "$log\worker-error.log" -RedirectStandardOutput "$log\worker.log"
$web = Start-Process -FilePath $node -WorkingDirectory "$PWD\frontend" -ArgumentList "node_modules/vite/bin/vite.js" -WindowStyle Hidden -PassThru -RedirectStandardError "$log\web-error.log" -RedirectStandardOutput "$log\web.log"
Write-Output "AgentStudio http://127.0.0.1:5173  Web PID $($web.Id), API PID $($api.Id), Worker PID $($worker.Id)"
