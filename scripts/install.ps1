# Poseidon installer for Windows. Run in PowerShell (5.1, the one Windows ships with, or 7):
#   irm https://raw.githubusercontent.com/ShabariRepo/poseidon/main/scripts/install.ps1 | iex
# Kept to PowerShell 5.1 syntax and plain ASCII: 5.1 reads files without a BOM as ANSI.
# POSEIDON_NO_START=1 skips starting Poseidon at the end; POSEIDON_PACKAGE installs
# something other than poseidon-ai from PyPI (CI passes the checkout).

function Install-Poseidon {
    # Under "irm | iex" an exit would close the window before the message is read,
    # so every failure prints and returns instead.
    function Fail($msg) { Write-Host ""; Write-Host $msg -ForegroundColor Red; Write-Host "" }

    $minor = 10
    $candidates = @()
    foreach ($name in @("py", "python", "python3")) {
        $cmd = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        # WindowsApps\python.exe is the Microsoft Store shortcut, not Python.
        if ($cmd -and $cmd.Source -notlike "*\WindowsApps\*") { $candidates += $cmd.Source }
    }
    $py = $null
    foreach ($exe in $candidates) {
        $pyArgs = @()
        if ((Split-Path $exe -Leaf) -ieq "py.exe") { $pyArgs = @("-3") }
        try {
            $out = & $exe @pyArgs -c "import sys; print(1 if sys.version_info >= (3,$minor) else 0)" 2>$null
        } catch { $out = $null }
        if ("$out".Trim() -eq "1") { $py = @{ Exe = $exe; Args = $pyArgs }; break }
    }
    if (-not $py) {
        if ($candidates.Count -gt 0) {
            Fail "Poseidon needs Python 3.$minor or newer, and yours is older. Update it from https://python.org, then run this again."
        } else {
            Fail "Poseidon needs Python 3.$minor or newer. Install it from https://python.org (tick 'Add python.exe to PATH'), open a new PowerShell window, then run this again."
        }
        return
    }

    $dir = Join-Path $env:USERPROFILE ".poseidon-app"
    $venvPy = Join-Path $dir "venv\Scripts\python.exe"
    if (-not (Test-Path $venvPy)) {
        $pyArgs = $py.Args
        & $py.Exe @pyArgs -m venv (Join-Path $dir "venv")
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPy)) { Fail "Could not create Poseidon's Python environment in $dir."; return }
    }

    $package = $env:POSEIDON_PACKAGE
    if (-not $package) { $package = "poseidon-ai" }
    Write-Host "Installing Poseidon..."
    # pip.exe cannot replace itself on Windows; python -m pip can.
    & $venvPy -m pip install -q --upgrade pip
    if ($LASTEXITCODE -ne 0) { Fail "Could not update pip. Check your internet connection, then run this again."; return }
    & $venvPy -m pip install -q --upgrade $package
    if ($LASTEXITCODE -ne 0) { Fail "Could not install Poseidon. Check your internet connection, then run this again."; return }

    $exe = Join-Path $dir "venv\Scripts\poseidon.exe"
    if ($env:POSEIDON_NO_START -eq "1") { Write-Host "Poseidon installed at $exe"; return }
    Write-Host "Poseidon installed. Starting..."
    & $exe
}

Install-Poseidon
