$ErrorActionPreference = "Stop"

$connections = Get-NetTCPConnection -LocalPort 8501 -State Listen -ErrorAction SilentlyContinue
if (-not $connections) {
    Write-Output "No frontend process is listening on port 8501."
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

Write-Output ("Stopped frontend process(es): " + ($stopped -join ", "))
