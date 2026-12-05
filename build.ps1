# Builds the Windows release: dist\Mistfall-Auction-Lister\ (the program folder) and dist\Mistfall-Auction-Lister.zip.
#
# Once, from this folder:
#   python -m venv .venv
#   .venv\Scripts\python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
#   .venv\Scripts\python -m pip install -r requirements.txt
# Then each time:
#   powershell -ExecutionPolicy Bypass -File build.ps1
#
# The processor-only build of torch keeps the download small; the text reader runs on the processor.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = ".venv\Scripts\python.exe"
$models = Join-Path $env:USERPROFILE ".EasyOCR\model"
if (-not (Test-Path (Join-Path $models "english_g2.pth"))) {
    Write-Host "Fetching the text reader's model files (once)..."
    & $py -c "import easyocr; easyocr.Reader(['en'], gpu=False, verbose=False)"
}
# torchvision 0.2x ships its compiled operators as _C_stable.pyd (and image_stable.pyd with its picture libraries),
# which PyInstaller's torchvision hook does not pick up; without them easyocr stops at "operator torchvision::nms does
# not exist". So they go in by hand, into the torchvision folder where torchvision looks for them.
$tv = & $py -c "import os, torchvision; print(os.path.dirname(torchvision.__file__))"
$tvBins = Get-ChildItem $tv -File | Where-Object { $_.Extension -in ".pyd", ".dll" } |
    ForEach-Object { "--add-binary"; "$($_.FullName);torchvision" }
& $py -m PyInstaller --noconfirm --clean --onedir --windowed --name "Mistfall-Auction-Lister" `
    --icon "assets\icon.ico" `
    @tvBins `
    --add-data "assets;assets" `
    --add-data "$models\craft_mlt_25k.pth;easyocr" `
    --add-data "$models\english_g2.pth;easyocr" `
    --collect-all easyocr `
    --hidden-import win32timezone `
    auction_lister.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
Copy-Item README.md, LICENSE "dist\Mistfall-Auction-Lister\"
& $py -c "import shutil; shutil.make_archive('dist/Mistfall-Auction-Lister', 'zip', 'dist', 'Mistfall-Auction-Lister')"
Write-Host "Built dist\Mistfall-Auction-Lister.zip"
