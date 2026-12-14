param(
    [switch]$SkipDependencies,
    [switch]$SkipOptionalPackages,
    [string]$Python = "",
    [string]$ReportPath = ""
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$app = Join-Path $root 'app'
$vendor = Join-Path $root 'vendor'
$projectVenv = Join-Path $root '.venv'

function Get-PythonCandidate {
    $existing = Join-Path $projectVenv 'Scripts\python.exe'
    if (Test-Path -LiteralPath $existing) { return $existing }
    if ($Python) {
        $given = [IO.Path]::GetFullPath($Python)
        if (Test-Path -LiteralPath $given) { return $given }
        throw "Python executable was not found: $given"
    }
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($py) {
        try {
            $found = & $py.Source -3.12 -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $found -and (Test-Path -LiteralPath $found.Trim())) { return $found.Trim() }
        } catch { }
    }
    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) {
        $ver = & $python.Source -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0) {
            $parts = $ver.Trim().Split('.')
            if ($parts.Count -eq 2 -and [int]$parts[0] -eq 3 -and [int]$parts[1] -ge 11 -and [int]$parts[1] -le 14) {
                return $python.Source
            }
        }
    }
    throw 'Python 3.11-3.14 was not found. Install Python 3.12 first without changing PATH or existing installations.'
}

try {
    $selected = Get-PythonCandidate
    $venvPython = $selected
    $projectRuntime = Join-Path $projectVenv 'Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $projectRuntime)) {
        Write-Host 'Creating isolated .venv ...'
        & $selected -m venv $projectVenv
        if ($LASTEXITCODE) { throw 'Could not create .venv.' }
        $venvPython = $projectRuntime
    }
    if (-not (Test-Path -LiteralPath $venvPython)) { throw 'Isolated Python executable is missing.' }

    if (-not $SkipDependencies) {
        Write-Host 'Installing Python dependencies into the isolated environment ...'
        & $venvPython -m pip install --disable-pip-version-check -r (Join-Path $root 'requirements.txt')
        if ($LASTEXITCODE) { throw 'requirements.txt installation failed.' }
        if (-not $SkipOptionalPackages) {
            & $venvPython -m pip install --disable-pip-version-check --target (Join-Path $app 'vision/packages') numpy==2.2.6 onnxruntime==1.23.2 tokenizers==0.22.1
            if ($LASTEXITCODE) { throw 'Local vision dependency installation failed.' }
            & $venvPython -m pip install --disable-pip-version-check --no-deps --target (Join-Path $app 'renderer/packages') quickjs-ng==0.18.0.2 skia-python==144.1
            if ($LASTEXITCODE) { throw 'Effect renderer dependency installation failed.' }
        } else {
            Write-Host 'Optional vision and renderer packages skipped (-SkipOptionalPackages).'
        }
    } else {
        Write-Host 'Dependency installation skipped (-SkipDependencies).'
    }

    $site = Join-Path $projectVenv 'Lib\site-packages'
    New-Item -ItemType Directory -Force -Path $site | Out-Null
    [IO.File]::WriteAllText((Join-Path $site 'gemini-desk-source.pth'), $vendor + [Environment]::NewLine)

    if (-not $ReportPath) {
        $state = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'GeminiDesk\Studio' } else { Join-Path $root 'work' }
        $ReportPath = Join-Path $state 'install-report.json'
    }
    Write-Host 'Running post-install checks (WebView2, FFmpeg encoders and scale reset_sar) ...'
    $saved = $env:PYTHONPATH
    $env:PYTHONPATH = $vendor
    try {
        & $venvPython -B (Join-Path $app 'selfcheck.py') --root $root --report $ReportPath
        $checkCode = $LASTEXITCODE
    } finally {
        $env:PYTHONPATH = $saved
    }
    if ($checkCode) {
        Write-Error "Post-install self-check failed. See $ReportPath for details."
        exit $checkCode
    }
    Write-Host "Installation and self-check completed. Report: $ReportPath"
    exit 0
} catch {
    Write-Error $_
    exit 1
}
