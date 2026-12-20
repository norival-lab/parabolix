# Builds portable Parabolix.exe (onedir) and zips it for GitHub Releases
param(
    [string]$GithubRepo = ""
)

$ErrorActionPreference = "Stop"

$py = ".\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    throw "Ambiente virtual .venv nao encontrado. Execute: python -m venv .venv"
}

& $py -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Instalando PyInstaller no .venv..."
    & $py -m pip install pyinstaller
    if ($LASTEXITCODE -ne 0) { throw "Falha ao instalar PyInstaller." }
}

Write-Host "Gerando dist\Parabolix\Parabolix.exe..."
& $py -m PyInstaller `
    --onedir `
    --windowed `
    --noconfirm `
    --clean `
    --name Parabolix `
    --add-data "data;data" `
    parabolix\main.py

if ($LASTEXITCODE -ne 0) { throw "Falha no PyInstaller." }

# Guarantee data files sit directly next to Parabolix.exe (PyInstaller 6 uses _internal\)
$distData = "dist\Parabolix\data"
if (-not (Test-Path $distData)) { New-Item -ItemType Directory -Path $distData | Out-Null }
Copy-Item -Path "data\mobiles.json" -Destination "$distData\mobiles.json" -Force
if (Test-Path "data\wind_templates.json") {
    Copy-Item -Path "data\wind_templates.json" -Destination "$distData\wind_templates.json" -Force
}

if ($GithubRepo.Trim() -ne "") {
    $cfg = @{ github_repo = $GithubRepo.Trim() } | ConvertTo-Json
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText((Join-Path (Resolve-Path $distData) "update_config.json"), $cfg, $utf8NoBom)
    Write-Host "Configurado auto-update para: $($GithubRepo.Trim())"
}

$zipPath = "dist\Parabolix-win64.zip"
if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
Compress-Archive -Path "dist\Parabolix\*" -DestinationPath $zipPath -Force

Write-Host "Pronto! Pacote criado em: $zipPath"
