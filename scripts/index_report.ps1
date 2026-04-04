param(
    [Parameter(Mandatory=$true, Position=0)]
    [string]$FileName
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot

$envFile = Join-Path $root ".env"
if (Test-Path $envFile) {
    foreach ($rawLine in Get-Content $envFile) {
        $line = $rawLine.Trim()
        if (-not $line -or $line.StartsWith("#") -or -not $line.Contains("=")) {
            continue
        }

        $parts = $line.Split("=", 2)
        $name = $parts[0].Trim()
        $value = $parts[1].Trim()
        if (
            ($value.StartsWith('"') -and $value.EndsWith('"')) -or
            ($value.StartsWith("'") -and $value.EndsWith("'"))
        ) {
            $value = $value.Substring(1, $value.Length - 2)
        }

        if ($name -and -not (Test-Path "Env:$name")) {
            Set-Item -Path "Env:$name" -Value $value
        }
    }
}

Set-Location $root
& .\.venv\Scripts\python.exe -m finance_rag.app.index_reports --file $FileName --skip-parse --append --replace-docs
