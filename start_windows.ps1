param([int]$Port)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if ($PSBoundParameters.ContainsKey("Port")) {
    & $python -B manage.py runhttps --port $Port
} else {
    & $python -B manage.py runhttps
}
exit $LASTEXITCODE
