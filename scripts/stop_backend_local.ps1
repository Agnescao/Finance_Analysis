$ErrorActionPreference = "Stop"

$connections = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if (-not $connections) {
    Write-Output "No backend process is listening on port 8000."
    exit 0
}

$stopped = @()
foreach ($connection in $connections) {
    $targetProcessId = $connection.OwningProcess
    if ($stopped -contains $targetProcessId) {
        continue
    }
    Stop-Process -Id $targetProcessId -Force -ErrorAction SilentlyContinue
    $stopped += $targetProcessId
}

Write-Output ("Stopped backend process(es): " + ($stopped -join ", "))
