# TeleFlix installer for Windows. Run it with:
#   irm https://raw.githubusercontent.com/iHacker777/TeleFlix/main/install.ps1 | iex
# or as .\install.ps1 inside a TeleFlix folder, which is also how you update.
#
# Optional environment variables:
#   TELEFLIX_REPO_URL      Git repository to clone
#   TELEFLIX_DIR           Folder to install into (default: %USERPROFILE%\TeleFlix)
#   TELEFLIX_NO_SHORTCUTS  Set to 1 to skip the Start menu and desktop shortcuts
#   TELEFLIX_NO_LAUNCH     Set to 1 to skip opening TeleFlix when setup finishes
$ErrorActionPreference = "Stop"

$RepoUrl = if ($env:TELEFLIX_REPO_URL) { $env:TELEFLIX_REPO_URL } else { "https://github.com/iHacker777/TeleFlix.git" }
$DefaultDir = if ($env:TELEFLIX_DIR) { $env:TELEFLIX_DIR } else { Join-Path $HOME "TeleFlix" }

Write-Host "========================================" -ForegroundColor Red
Write-Host "  TeleFlix One-Click Installer (Windows)" -ForegroundColor Red
Write-Host "========================================" -ForegroundColor Red

function Refresh-Path {
    $machine = [System.Environment]::GetEnvironmentVariable("Path", "Machine")
    $user = [System.Environment]::GetEnvironmentVariable("Path", "User")
    $env:Path = "$machine;$user"
}

function Ensure-WingetPackage($Id, $CommandName, $Label) {
    if (Get-Command $CommandName -ErrorAction SilentlyContinue) {
        Write-Host "$Label ready." -ForegroundColor Green
        return
    }
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw "$Label is missing and winget was not found. Please install $Label manually and re-run."
    }
    Write-Host "Installing $Label via winget..." -ForegroundColor Yellow
    winget install --id $Id --exact --accept-source-agreements --accept-package-agreements
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to install $Label via winget."
    }
    Refresh-Path
}

# 1. Determine project directory
if ((Test-Path ".\pyproject.toml") -and (Test-Path ".\app")) {
    $ProjectDir = (Get-Location).Path
    Write-Host "[1/5] Using existing repository: $ProjectDir"
} else {
    Ensure-WingetPackage "Git.Git" "git" "Git"
    $ProjectDir = $DefaultDir
    if (Test-Path (Join-Path $ProjectDir ".git")) {
        Write-Host "[1/5] Updating existing TeleFlix checkout in $ProjectDir..."
        git -C $ProjectDir pull --ff-only
    } else {
        Write-Host "[1/5] Cloning TeleFlix into $ProjectDir..."
        git clone $RepoUrl $ProjectDir
        if ($LASTEXITCODE -ne 0) { throw "git clone failed." }
    }
    Set-Location $ProjectDir
}

# 2. Ensure Python 3.12+
function Find-Python312Plus {
    foreach ($cmd in @("python3.13", "python3.12", "python", "python3")) {
        if (Get-Command $cmd -ErrorAction SilentlyContinue) {
            try {
                $ok = & $cmd -c "import sys; print(1 if sys.version_info >= (3,12) else 0)" 2>$null
                if ($LASTEXITCODE -eq 0 -and "$ok".Trim() -eq "1") {
                    return [PSCustomObject]@{ Exe = $cmd; VerArg = $null }
                }
            } catch {}
        }
    }
    if (Get-Command "py" -ErrorAction SilentlyContinue) {
        foreach ($ver in @("-3.13", "-3.12", "-3")) {
            try {
                $ok = & py $ver -c "import sys; print(1 if sys.version_info >= (3,12) else 0)" 2>$null
                if ($LASTEXITCODE -eq 0 -and "$ok".Trim() -eq "1") {
                    return [PSCustomObject]@{ Exe = "py"; VerArg = $ver }
                }
            } catch {}
        }
    }
    return $null
}

$PyInfo = Find-Python312Plus
if (-not $PyInfo) {
    Ensure-WingetPackage "Python.Python.3.13" "python3.13" "Python 3.13"
    $PyInfo = Find-Python312Plus
}
if (-not $PyInfo) {
    throw "Python 3.12+ could not be located. Restart PowerShell after installing Python 3.13 and re-run."
}
$PyDesc = if ($PyInfo.VerArg) { "$($PyInfo.Exe) $($PyInfo.VerArg)" } else { $PyInfo.Exe }
Write-Host "[2/5] Python ready: $PyDesc"

# 3. Ensure FFmpeg
Ensure-WingetPackage "Gyan.FFmpeg" "ffmpeg" "FFmpeg"

# 4. Create venv, install TeleFlix, and prepare .env
Write-Host "[3/5] Setting up virtual environment and installing packages..."

function Get-SmartAppControlState {
    # 0 = Off, 1 = On, 2 = Evaluation (Windows may turn it On later); $null if unknown
    try {
        $policy = Get-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy" -Name "VerifiedAndReputablePolicyState" -ErrorAction Stop
        return [int]$policy.VerifiedAndReputablePolicyState
    } catch {
        return $null
    }
}

$SacState = Get-SmartAppControlState
$SacActive = ($SacState -eq 1 -or $SacState -eq 2)
if ($SacActive) {
    # pip runs "rustc --version" whenever Rust is on PATH, and Smart App Control blocks the
    # unsigned Rust compiler with a "Part of this app has been blocked" notice. TeleFlix's
    # packages don't need Rust, so hide it from this script's PATH.
    $env:Path = (($env:Path -split ';') | Where-Object { $_ -and ($_ -notmatch '\\\.cargo\\bin\\?$') }) -join ';'
}

$VenvDir = Join-Path $ProjectDir ".venv"
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    if ($PyInfo.VerArg) {
        & $PyInfo.Exe $PyInfo.VerArg -m venv $VenvDir
    } else {
        & $PyInfo.Exe -m venv $VenvDir
    }
    if ($LASTEXITCODE -ne 0) { throw "Failed to create virtual environment." }
}
& $VenvPython -m pip install --upgrade pip | Out-Null
& $VenvPython -m pip install -e $ProjectDir
if ($LASTEXITCODE -ne 0) { throw "Failed to install TeleFlix Python dependencies." }

# Best-effort C-accelerated Telegram decryption (uses prebuilt wheel when available).
# Windows Smart App Control blocks cryptg's unsigned binary and shows a "Part of this
# app has been blocked" notice every time TeleFlix starts, so skip it there. TeleFlix
# then decrypts with the OpenSSL bundled with Python (app/services/crypto_accel.py).
if ($SacActive) {
    Write-Host "Smart App Control is active: skipping cryptg (Windows would block it). TeleFlix will use Python's built-in OpenSSL instead." -ForegroundColor Yellow
} else {
    $PrevErrPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    & $VenvPython -m pip install --only-binary :all: cryptg 2>$null | Out-Null
    $ErrorActionPreference = $PrevErrPref
    $global:LASTEXITCODE = 0
}

$EnvFile = Join-Path $ProjectDir ".env"
$EnvExample = Join-Path $ProjectDir ".env.example"
if ((-not (Test-Path $EnvFile)) -and (Test-Path $EnvExample)) {
    Copy-Item $EnvExample $EnvFile
    Write-Host "[4/5] Created .env from .env.example."
} else {
    Write-Host "[4/5] .env ready."
}

# 5. Add TeleFlix to the Start menu and desktop, then open it.
# The shortcuts run windows\launcher.py with the venv's pythonw.exe. Python's own launchers
# are signed by the Python Software Foundation, so Smart App Control allows them; it blocks
# the unsigned .venv\Scripts\uvicorn.exe that pip creates.
$DataDir = Join-Path $ProjectDir "data"
if (-not (Test-Path $DataDir)) { New-Item -ItemType Directory -Path $DataDir | Out-Null }

function New-TeleFlixShortcut($Path, $ProjectDir) {
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($Path)
    $shortcut.TargetPath = Join-Path $ProjectDir ".venv\Scripts\pythonw.exe"
    $shortcut.Arguments = '"' + (Join-Path $ProjectDir "windows\launcher.py") + '"'
    $shortcut.WorkingDirectory = $ProjectDir
    $shortcut.IconLocation = (Join-Path $ProjectDir "windows\teleflix.ico") + ",0"
    $shortcut.Description = "Start TeleFlix"
    $shortcut.Save()
}

if ($env:TELEFLIX_NO_SHORTCUTS -eq "1") {
    Write-Host "[5/5] Skipping shortcuts (TELEFLIX_NO_SHORTCUTS=1)."
} else {
    New-TeleFlixShortcut (Join-Path ([Environment]::GetFolderPath("Programs")) "TeleFlix.lnk") $ProjectDir
    try {
        New-TeleFlixShortcut (Join-Path ([Environment]::GetFolderPath("Desktop")) "TeleFlix.lnk") $ProjectDir
        Write-Host "[5/5] Added TeleFlix to the Start menu and desktop."
    } catch {
        Write-Host "[5/5] Added TeleFlix to the Start menu (couldn't add a desktop shortcut: $($_.Exception.Message))."
    }
}

Write-Host ""
if ($env:TELEFLIX_NO_LAUNCH -eq "1") {
    Write-Host "TeleFlix is installed. Open it from the Start menu, or double-click 'Start TeleFlix.bat' in $ProjectDir." -ForegroundColor Green
} else {
    Start-Process -FilePath (Join-Path $VenvDir "Scripts\pythonw.exe") -ArgumentList ('"' + (Join-Path $ProjectDir "windows\launcher.py") + '"') -WorkingDirectory $ProjectDir
    Write-Host "TeleFlix is starting and will open in its own window." -ForegroundColor Green
    Write-Host "Next time, open TeleFlix from the Start menu or the desktop shortcut."
}
Write-Host "TeleFlix runs in a minimized 'TeleFlix server' window. Close that window to stop TeleFlix."
