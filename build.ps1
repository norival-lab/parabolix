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
    --add-data "data\mobiles.json;data" `
    --collect-binaries onnxruntime `
    --exclude-module cv2 `
    --exclude-module PIL `
    --exclude-module ddddocr `
    parabolix\main.py

if ($LASTEXITCODE -ne 0) { throw "Falha no PyInstaller." }

# Guarantee data files & ONNX OCR model sit directly next to Parabolix.exe (single copy)
$distData = "dist\Parabolix\data"
$distModels = "$distData\models"
if (-not (Test-Path $distModels)) { New-Item -ItemType Directory -Path $distModels -Force | Out-Null }
Copy-Item -Path "data\mobiles.json" -Destination "$distData\mobiles.json" -Force
Copy-Item -Path "data\models\*" -Destination $distModels -Force

if ($GithubRepo.Trim() -ne "") {
    $cfg = @{ github_repo = $GithubRepo.Trim() } | ConvertTo-Json
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText((Join-Path (Resolve-Path $distData) "update_config.json"), $cfg, $utf8NoBom)
    Write-Host "Configurado auto-update para: $($GithubRepo.Trim())"
}

$zipPath = "dist\Parabolix-win64.zip"
if (Test-Path $zipPath) { Remove-Item $zipPath -Force }
Start-Sleep -Seconds 2

& $py -c "
import pathlib, zipfile, time
root = pathlib.Path('dist/Parabolix')
out = pathlib.Path('dist/Parabolix-win64.zip')
for attempt in range(3):
    try:
        with zipfile.ZipFile(out, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for p in sorted(root.rglob('*')):
                if p.is_file():
                    zf.write(p, p.relative_to(root))
        break
    except PermissionError:
        if attempt == 2:
            raise
        time.sleep(2)
print(f'Zip criado: {out} ({out.stat().st_size / (1024*1024):.2f} MB)')
"
if ($LASTEXITCODE -ne 0) { throw "Falha ao compactar $zipPath." }

Write-Host "Pronto! Pacote criado em: $zipPath"
