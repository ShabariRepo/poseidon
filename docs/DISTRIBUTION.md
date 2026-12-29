# Poseidon — distribution & install

## Current state (2026-12-28)

| Piece | State | Left to do |
|---|---|---|
| PyPI package (`poseidon-ai`) | Published by `release.yml` on a `v*` tag | Nothing. A tag publishes at once and a version can never be replaced. |
| One-line installers (`scripts/install.sh`, `scripts/install.ps1`) | Work; need Python 3.10+. `install.ps1` runs on PowerShell 5.1 and has a CI job | Nothing. |
| Command-line binaries (Mac arm64 + Intel, Windows, Linux) | Built on a tag, attached to the GitHub release as `.tar.gz`, unsigned | Signing (P8). |
| Double-click installers (Mac `.dmg`, Windows Setup `.exe`) | Built by the `build-installers` job, workflow artifacts only | Open them on a clean Mac and a clean Windows machine, then signing (P8), then attach to the release and link them. |

### The double-click app

`poseidon/desktop.py` is the app. Opening it starts the server, opens the
browser and puts a Poseidon icon in the Mac menu bar or the Windows tray
(Open Poseidon, Open the Poseidon folder, Quit Poseidon). Quitting stops the
server. The folder is `~/Poseidon`; set `POSEIDON_WORKDIR` to change it. A
second launch finds the running copy and only opens the browser. Errors show
a dialog, and the log is `~/.poseidon/logs/app.log`.

Build it locally:

```bash
pip install . -r packaging/requirements-app.txt
pyinstaller packaging/poseidon-app.spec          # dist/Poseidon.app or dist/Poseidon/Poseidon.exe
dist/Poseidon.app/Contents/MacOS/Poseidon --self-test
packaging/make_dmg.sh dist/Poseidon.app dist/Poseidon.dmg                     # Mac
python packaging/make_ico.py && iscc packaging/windows/poseidon.iss           # Windows (Inno Setup 6)
```

Signing (P8): add these repository secrets and the signing steps in
`build-installers` run on their own. Mac: `MACOS_CERT_P12` (base64 Developer
ID Application .p12), `MACOS_CERT_PASSWORD`, `MACOS_SIGN_IDENTITY`,
`APPLE_ID`, `APPLE_TEAM_ID`, `APPLE_APP_PASSWORD`. Windows (Azure Trusted
Signing): `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`,
`AZURE_SIGNING_ENDPOINT`, `AZURE_SIGNING_ACCOUNT`, `AZURE_CERT_PROFILE`.

## Two ways to ship (pick based on audience)

### Option A — one-line install (needs Python). Cheapest, works this week.
Publish to PyPI, then host these on `getbonito.com/poseidon`. Requires the user to have **Python 3.10+**.

- **Mac / Linux:** `curl -fsSL https://getbonito.com/poseidon/install.sh | sh`
- **Windows (PowerShell):** `irm https://getbonito.com/poseidon/install.ps1 | iex`
- **Any OS with Python, manual:** `pipx install poseidon-ai` then `poseidon ~/my-project`

Pros: trivial to maintain (publish once, works everywhere). Cons: assumes Python — fine for developers, a barrier for non-technical consumers.

### Option B — downloadable app (no Python). Best consumer UX, needs certs.
`release.yml` already builds standalone binaries (bundled Python) per OS on a tag:
`poseidon-macos-arm64`, `poseidon-macos-x86_64`, `poseidon-windows-x86_64`, `poseidon-linux-x86_64`.

Host them on the Bonito site + GitHub Releases. **Must be signed first:**
- **macOS:** codesign with a Developer ID cert + `notarytool` submit + staple. Without it, Gatekeeper blocks ("developer cannot be verified"). Cert = Apple Developer Program, $99/yr.
- **Windows:** code-sign the `.exe` (Azure Trusted Signing or an OV cert). Without it, SmartScreen warns. Runs, but looks unsafe.
- **Linux:** no signing needed; ship the tarball (or wrap as an AppImage later).

Pros: double-click, no Python, true consumer app. Cons: per-OS builds (CI handles it), plus the signing certs + notarization step.

## Recommended rollout
1. **Now:** configure PyPI trusted publishing → push a `v0.14.0` tag → `pipx install poseidon-ai` and both curl/irm one-liners work. Put the one-liners on getbonito.com/poseidon. Ship to developer-ish users immediately.
2. **Then (for the mass-consumer download):** get the Apple Developer cert + Windows signing, wire the two signing steps into `release.yml` (TODOs are already marked there), and link the signed binaries on the Bonito site.

## Per-OS install steps (once PyPI is live)

**macOS**
1. Have Python 3.10+ (`python3 --version`; if missing, `brew install python` or python.org).
2. `curl -fsSL https://getbonito.com/poseidon/install.sh | sh`
3. Poseidon opens in your browser. First run auto-opens Settings — pick a connection (an API key, Bonito Gateway, or local Ollama).

**Linux**
1. Python 3.10+ (`python3 --version`; `apt install python3 python3-venv` etc. if needed).
2. `curl -fsSL https://getbonito.com/poseidon/install.sh | sh`
3. Same first-run flow.

**Windows**
1. Install Python 3.10+ from python.org — **check "Add python.exe to PATH"** during setup.
2. Open PowerShell → `irm https://getbonito.com/poseidon/install.ps1 | iex`
3. Same first-run flow.

**Any OS, developer path (no installer):**
`pipx install poseidon-ai && poseidon ~/my-project` (or `pip install poseidon-ai` in a venv).

## What runs where
Poseidon is a local server (FastAPI/uvicorn on `localhost:4747`) that opens a browser UI. It runs entirely on the user's machine — provider keys never leave it. Deps are small (fastapi, uvicorn, httpx, openpyxl, python-docx, pypdf). No database server (SQLite file in `~/.poseidon`).
