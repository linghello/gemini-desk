$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { py -3.12 -m venv (Join-Path $root '.venv'); if ($LASTEXITCODE) { exit $LASTEXITCODE } }
& $python -m pip install -r (Join-Path $root 'requirements.txt')
if ($LASTEXITCODE) { exit $LASTEXITCODE }
$app = Join-Path $root 'app'
& $python -m pip install --target (Join-Path $app 'vision/packages') numpy==2.2.6 onnxruntime==1.23.2 tokenizers==0.22.1
if ($LASTEXITCODE) { exit $LASTEXITCODE }
& $python -m pip install --no-deps --target (Join-Path $app 'renderer/packages') quickjs-ng==0.18.0.2 skia-python==144.1
if ($LASTEXITCODE) { exit $LASTEXITCODE }
$site = Join-Path $root '.venv/Lib/site-packages'
[IO.File]::WriteAllText((Join-Path $site 'gemini-desk-source.pth'),(Join-Path $root 'vendor')+[Environment]::NewLine)
