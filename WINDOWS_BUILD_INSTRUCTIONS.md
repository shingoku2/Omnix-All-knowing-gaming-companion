# Windows build instructions

Use Python 3.11.5+ and build from a clean virtual environment:

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[build]"
python -m PyInstaller Omnix.spec --clean --noconfirm
```

The output is an unsigned onedir bundle under
`dist\Omnix`. Test it on a Windows machine with Ollama installed.

To build the installer as well, install [Inno Setup 6.3+](https://jrsoftware.org/isinfo.php)
and run (the release workflow does the same, see `installer\omnix.iss`):

```powershell
& "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" /DAppVersion=3.0.0 /DVersionLabel=3.0.0-local `
  "/DSourceDir=$PWD\dist\Omnix" "/O$PWD" installer\omnix.iss
```

Signing, notarization, and automatic updates are intentionally outside the 3.0
build; the release workflow produces unsigned artifacts for Windows, macOS, and
Linux.
