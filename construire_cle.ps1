# Construit cle_usb\ : cle complete (installation rapide, sans internet) par defaut.
# -Leger      : sans Python ni bibliotheques (~2 Go), telecharges par INSTALLER.bat
# -SansModele : sans le modele (~2 Go), telecharge par INSTALLER.bat
param([switch]$Leger, [switch]$SansModele)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$out = Join-Path $root "cle_usb"
$setup = Join-Path $out "setup"
$py = Join-Path $root ".venv\Scripts\python.exe"
$model = "whisper-large-v3-french-distil-dec16"
$dlls = "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcruntime140_1.dll", "concrt140.dll", "vcomp140.dll"

if (Test-Path $out) { Remove-Item $out -Recurse -Force }
New-Item -ItemType Directory -Force "$setup\runtime" | Out-Null
foreach ($dll in $dlls) {
    $f = Join-Path "$env:SystemRoot\System32" $dll
    if (Test-Path $f) { Copy-Item $f "$setup\runtime" }
}

if (-not $Leger) {
    $pyVer = (& $py -c "import platform; print(platform.python_version())").Trim()
    Write-Host "Python $pyVer portable..."
    $zip = Join-Path $env:TEMP "python-$pyVer-embed-amd64.zip"
    if (-not (Test-Path $zip)) {
        Invoke-WebRequest "https://www.python.org/ftp/python/$pyVer/python-$pyVer-embed-amd64.zip" -OutFile $zip -UseBasicParsing
    }
    Expand-Archive $zip "$setup\python"
    $pth = Get-ChildItem "$setup\python\python*._pth"
    $lines = (Get-Content $pth.FullName) -replace '^#\s*import site', 'import site'
    $lines = @($lines[0..($lines.Count - 2)]) + @("Lib\site-packages", "..\app") + @($lines[-1])
    Set-Content $pth.FullName $lines -Encoding ascii
    Copy-Item "$setup\runtime\*.dll" "$setup\python"

    Write-Host "Bibliotheques..."
    & $py -m pip install -q --target "$setup\python\Lib\site-packages" -r "$root\requirements.txt" pip
    & $py -m pip install -q --target "$setup\cuda" nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"
    Get-ChildItem $setup -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
}

Write-Host "Programme et modele..."
robocopy "$root\app" "$setup\app" /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
if (-not $SansModele) {
    robocopy "$root\models\$model\ctranslate2" "$setup\models\$model\ctranslate2" /E /NFL /NDL /NJH /NJS /NP | Out-Null
}
Copy-Item "$root\requirements.txt" $setup
Copy-Item "$root\usb\INSTALLER.bat" $out
$ps = Get-Content "$root\usb\installer.ps1" -Raw -Encoding UTF8
[IO.File]::WriteAllText("$setup\installer.ps1", $ps, (New-Object Text.UTF8Encoding $true))

$size = (Get-ChildItem $out -Recurse -File | Measure-Object Length -Sum).Sum / 1GB
Write-Host ("Termine : {0} ({1:N1} Go). Copie ce dossier sur la cle USB." -f $out, $size)
