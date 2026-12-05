param([string]$Dest = (Join-Path $env:LOCALAPPDATA "Transcription"), [switch]$Test)
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$src = $PSScriptRoot
$pyVer = "3.12.10"
$py = Join-Path $Dest "python\python.exe"
$model = "whisper-large-v3-french-distil-dec16"
$nvidiaDir = Join-Path $Dest "python\Lib\site-packages\nvidia"

function Copier($from, $to, [string[]]$opts) {
    robocopy $from $to @opts /MT:16 /NFL /NDL /NJH /NJS /NP /R:2 /W:1 | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Échec de la copie de $from" }
}

function Pip {
    & $py -m pip install --disable-pip-version-check --no-warn-script-location @args
    if ($LASTEXITCODE -ne 0) { throw "Le téléchargement a échoué. Vérifie la connexion internet puis relance l'installation." }
}

Write-Host ""
Write-Host "=== Installation de Transcription ===" -ForegroundColor Cyan
Write-Host "Dossier : $Dest"
Write-Host ""

$old = Join-Path $env:LOCALAPPDATA "TranscriptionFR"
Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
    Where-Object { $_.ExecutablePath -like "$Dest*" -or $_.ExecutablePath -like "$old*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
if ((Test-Path $old) -and -not (Test-Path $Dest)) { Move-Item $old $Dest }
foreach ($dir in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))) {
    Remove-Item (Join-Path $dir "Transcription FR.lnk") -ErrorAction SilentlyContinue
}

$nvidia = Get-CimInstance Win32_VideoController | Where-Object { $_.Name -match "NVIDIA" }

if (Test-Path "$src\python\python.exe") {
    Write-Host "[1/4] Copie de Python et des bibliothèques depuis la clé..."
    Copier "$src\python" (Join-Path $Dest "python") @("/MIR", "/XD", $nvidiaDir)
    if ($nvidia) {
        Write-Host "[2/4] Carte NVIDIA détectée ($($nvidia[0].Name)) : copie de CUDA..."
        Copier "$src\cuda" (Join-Path $Dest "python\Lib\site-packages") @("/E")
    } else {
        Write-Host "[2/4] Pas de carte NVIDIA : la transcription utilisera le processeur."
    }
} else {
    if (-not (Test-Path $py)) {
        Write-Host "[1/4] Téléchargement de Python $pyVer..."
        $zip = Join-Path $env:TEMP "python-$pyVer-embed-amd64.zip"
        Invoke-WebRequest "https://www.python.org/ftp/python/$pyVer/python-$pyVer-embed-amd64.zip" -OutFile $zip -UseBasicParsing -ErrorAction Stop
        Expand-Archive $zip (Join-Path $Dest "python") -Force -ErrorAction Stop
        Remove-Item $zip
        $pth = Get-ChildItem (Join-Path $Dest "python\python*._pth")
        $lines = (Get-Content $pth.FullName) -replace '^#\s*import site', 'import site'
        $lines = @($lines[0..($lines.Count - 2)]) + @("Lib\site-packages", "..\app") + @($lines[-1])
        Set-Content $pth.FullName $lines -Encoding ascii
        Copy-Item "$src\runtime\*.dll" (Join-Path $Dest "python") -ErrorAction SilentlyContinue
    }
    & $py -m pip --version *> $null
    if ($LASTEXITCODE -ne 0) {
        $getpip = Join-Path $env:TEMP "get-pip.py"
        Invoke-WebRequest "https://bootstrap.pypa.io/get-pip.py" -OutFile $getpip -UseBasicParsing -ErrorAction Stop
        & $py $getpip --no-warn-script-location
        if ($LASTEXITCODE -ne 0) { throw "Installation de pip impossible." }
        Remove-Item $getpip
    }
    Write-Host "      Téléchargement des bibliothèques..."
    Pip -r "$src\requirements.txt"
    if ($nvidia) {
        Write-Host "[2/4] Carte NVIDIA détectée ($($nvidia[0].Name)) : téléchargement de CUDA (~1 Go)..."
        Pip nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"
    } else {
        Write-Host "[2/4] Pas de carte NVIDIA : la transcription utilisera le processeur."
    }
}

Write-Host "[3/4] Copie du programme et du modèle de transcription..."
Copier "$src\app" (Join-Path $Dest "app") @("/MIR")
if (Test-Path "$src\models\$model") {
    Copier "$src\models" (Join-Path $Dest "models") @("/E")
} elseif (-not (Test-Path (Join-Path $Dest "models\$model\ctranslate2\model.bin"))) {
    Write-Host "      Modèle absent de la clé : téléchargement (~2 Go)..."
    & $py -c "from huggingface_hub import snapshot_download as d; d('bofenghuang/$model', allow_patterns=['ctranslate2/*'], local_dir=r'$Dest\models\$model')"
    if ($LASTEXITCODE -ne 0) { throw "Le téléchargement du modèle a échoué." }
}

if ($Test) { Write-Host "Test terminé."; exit 0 }

Write-Host "[4/4] Création des raccourcis..."
$shell = New-Object -ComObject WScript.Shell
foreach ($dir in @([Environment]::GetFolderPath("Desktop"), [Environment]::GetFolderPath("Programs"))) {
    $lnk = $shell.CreateShortcut((Join-Path $dir "Transcription.lnk"))
    $lnk.TargetPath = Join-Path $Dest "python\pythonw.exe"
    $lnk.Arguments = "`"$Dest\app\server.py`""
    $lnk.WorkingDirectory = Join-Path $Dest "app"
    $lnk.IconLocation = Join-Path $Dest "app\static\icon.ico"
    $lnk.Save()
}

Write-Host ""
Write-Host "Installation terminée. La clé USB peut être retirée." -ForegroundColor Green
Write-Host "Lance l'application avec l'icône « Transcription » du bureau."
Start-Process (Join-Path $Dest "python\pythonw.exe") -ArgumentList "`"$Dest\app\server.py`"" -WorkingDirectory (Join-Path $Dest "app")
