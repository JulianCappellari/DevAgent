[CmdletBinding()]
param(
    [switch]$Install,
    [switch]$DemoSandbox,
    [switch]$Sandbox,
    [string]$RepoRoot,
    [string]$Model
)

$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $devagentPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    if ($Install -or -not (Test-Path -LiteralPath $devagentPython)) {
        if (-not (Test-Path -LiteralPath $devagentPython)) {
            python -m venv .venv
            if ($LASTEXITCODE -ne 0) { throw 'No se pudo crear el entorno virtual de DevAgent.' }
        }
        & $devagentPython -m pip install -r requirements.txt
        if ($LASTEXITCODE -ne 0) { throw 'No se pudieron instalar las dependencias de DevAgent.' }
    }

    if ($RepoRoot) { $env:DEVAGENT_REPO_ROOT = (Resolve-Path -LiteralPath $RepoRoot).Path }
    if ($Model) { $env:DEVAGENT_MODEL = $Model }

    if ($DemoSandbox -or $Sandbox) {
        $devagentImageId = & docker --context desktop-linux image inspect python:3.13-slim --format '{{.Id}}'
        if ($LASTEXITCODE -ne 0 -or $devagentImageId -notmatch '^sha256:[a-f0-9]{64}$') {
            throw 'Iniciá Docker Desktop y ejecutá docker pull python:3.13-slim para preparar la demo.'
        }
        $env:DEVAGENT_TEST_IMAGE = $devagentImageId
    }
    if ($Sandbox) {
        $devagentNodeId = & docker --context desktop-linux image inspect node:24-slim --format '{{.Id}}'
        if ($LASTEXITCODE -ne 0 -or $devagentNodeId -notmatch '^sha256:[a-f0-9]{64}$') {
            throw 'Ejecutá docker pull node:24-slim para preparar el perfil de Node.'
        }
        $env:DEVAGENT_NODE_TEST_IMAGE = $devagentNodeId
    }

    & $devagentPython -m devagent
    if ($LASTEXITCODE -ne 0) { throw 'DevAgent terminó con un error. Revisá la salida anterior.' }
}
finally {
    Pop-Location
}
