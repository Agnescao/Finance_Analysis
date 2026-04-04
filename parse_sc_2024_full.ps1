$ErrorActionPreference = "Stop"

$pdfPath = "D:\PythonProject\Finance_Rag\data\reports\citi-2025-annual-report.pdf"
$outputRoot = "D:\PythonProject\Finance_Rag\data\mineru"
$docDir = Join-Path $outputRoot "citi-2025-annual-report"
$mineruExe = "D:\PythonProject\Finance_Rag\.venv\Scripts\mineru.exe"

if (-not (Test-Path $mineruExe)) {
    throw "mineru.exe not found: $mineruExe"
}

if (-not (Test-Path $pdfPath)) {
    throw "PDF not found: $pdfPath"
}

if (-not (Test-Path $outputRoot)) {
    New-Item -ItemType Directory -Path $outputRoot | Out-Null
}

if (Test-Path $docDir) {
    $timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $backupDir = "${docDir}_backup_$timestamp"
    Write-Host "Existing output detected. Backing up to: $backupDir"
    Move-Item -LiteralPath $docDir -Destination $backupDir
}

Write-Host ""
Write-Host "=== Full Parse:citi-2025-annual-report.pdf ==="
Write-Host "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') Starting full parse"

& $mineruExe `
    -p $pdfPath `
    -o $outputRoot `
    -b pipeline `
    -m txt `
    -l en `
    -t false `
    -f false

if ($LASTEXITCODE -ne 0) {
    throw "MinerU full parse failed with exit code $LASTEXITCODE"
}

Write-Host "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') Full parse finished"
