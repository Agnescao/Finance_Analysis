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

$env:HOME = $root
$env:USERPROFILE = $root
$env:FINANCE_RAG_BACKEND_URL = "http://127.0.0.1:8000"

Set-Location $root
& .\.venv\Scripts\streamlit.exe run finance_rag\app\streamlit_app.py --server.address 127.0.0.1 --server.port 8501
