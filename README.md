# Omnix 3.0

Omnix is a privacy-first desktop gaming companion. It detects active games, adds
game-specific local knowledge to Ollama conversations, runs opt-in macros, and
provides a movable in-game assistant overlay.

The 3.0 application in this repository has one interface and one runtime:
native PyQt6 on Python 3.11.5+. The Rust/Tauri edition is maintained separately
in [Omnix Tauri](https://github.com/shingoku2/Omnix-Tauri).

## Features

- Local AI through Ollama, with no cloud AI account required.
- First-run setup wizard for the Ollama host and model, re-runnable from Quick
  Settings.
- Passive game detection and custom game profiles.
- PDF, web, text, and note knowledge packs with SQLite FTS5 and TF-IDF ranking.
- Explicitly enabled keyboard and mouse macros with repeat and timeout limits.
- Native dashboard, settings, and always-on-top overlay.
- Encrypted credential storage using the operating-system keyring, with a
  password-derived fallback where a keyring is unavailable.
- Versioned, automatic profile migrations with timestamped recovery backups.

## Download

Get the latest release from the
[Releases page](https://github.com/shingoku2/Omnix-All-knowing-gaming-companion/releases).
These files appear there starting with the first release (the v3.0.0 release
candidate). Until a release has been published, use
[Run from source](#run-from-source) instead. Replace `<version>` below with
the release version.

| OS | File | How to run |
| --- | --- | --- |
| Windows 10/11 (x64) | `Omnix-<version>-windows-x64-setup.exe` (installer) | Run the installer, then launch Omnix from the Start menu. |
| Windows 10/11 (x64) | `Omnix-<version>-windows-x64.zip` (portable) | Extract the zip and run `Omnix.exe` from the extracted folder. |
| Linux (x64) | `Omnix-<version>-linux-x64.tar.gz` | Extract, then run `./Omnix/Omnix`. |
| macOS (Apple Silicon) — **experimental** | `Omnix-<version>-macos-arm64.zip` (contains `Omnix.app`) | Extract and open `Omnix.app`. |

The Windows installer installs for your user only (no administrator rights
needed; there is no all-users option) into `%LOCALAPPDATA%\Programs\Omnix`,
adds a Start menu shortcut and optionally a desktop shortcut. Uninstall it
from **Settings → Apps**. Uninstalling keeps your settings and data in
`~/.gaming_ai_assistant` (`%USERPROFILE%\.gaming_ai_assistant` on Windows);
delete that folder yourself if you want them gone.

> **macOS is experimental.** The macOS build is produced by CI but has never
> been tested on a real Mac. Expect rough edges and please report issues.

### Unsigned builds

Omnix builds are **not code-signed** (no Windows Authenticode signature, no
Apple notarization), so your operating system will warn you the first time you
run them. Before you run a download, **verify it** against
`SHA256SUMS.txt` from the same release:

```powershell
# Windows (PowerShell): compare the hash with the file's line in SHA256SUMS.txt
Get-FileHash Omnix-<version>-windows-x64-setup.exe -Algorithm SHA256
```

```bash
# Linux (run in the folder containing the download and SHA256SUMS.txt)
sha256sum -c SHA256SUMS.txt --ignore-missing
```

```bash
# macOS: compare the printed hash with the file's line in SHA256SUMS.txt
shasum -a 256 Omnix-<version>-macos-arm64.zip
```

Only if the hash matches, allow the app to run:

- **Windows SmartScreen:** click **More info** → **Run anyway**.
- **macOS Gatekeeper:** right-click `Omnix.app` → **Open**, or open
  **System Settings → Privacy & Security** and click **Open Anyway**.

There is **no auto-update**. To upgrade, download the new release manually
(running a newer installer upgrades the existing install). Your settings and
data are kept (see [Your data](#your-data)).

## Requirements

- [Ollama](https://ollama.com/download) installed and running.
- At least one model pulled, for example:

  ```bash
  ollama pull llama3
  ```

No API key or account is needed: Omnix talks to your local Ollama server.
Ollama is the only AI provider you can configure in the app; to use a
different Ollama host or model, open **System Settings** or re-run the setup
wizard from **Quick Settings → Setup Wizard**.

## Quick start

1. Install and start Ollama, and pull a model (see [Requirements](#requirements)).
2. Launch Omnix. On first run the **setup wizard** checks that Ollama is
   reachable, helps you install it if not, and lets you pick a model.
3. Type a question in the chat. Start a game and Omnix detects it within a
   few seconds and tailors its answers to that game.
4. Use **Toggle Overlay** to show the in-game overlay.

## Your data

Settings and data are stored in a `.gaming_ai_assistant` folder in your home
directory (a legacy name, kept for compatibility):

- Windows: `%USERPROFILE%\.gaming_ai_assistant`
  (e.g. `C:\Users\<you>\.gaming_ai_assistant`)
- Linux/macOS: `~/.gaming_ai_assistant`

Set the `OMNIX_CONFIG_DIR` environment variable to use a different folder.
The folder holds `config.json` (your settings), keybinds, macros, theme,
knowledge packs, the encrypted credential vault, logs under `logs/`, and
recovery backups under `backups/`.

## Troubleshooting

- **Omnix cannot reach Ollama / no models listed:** make sure Ollama is running
  (`ollama list` should work in a terminal) and that you have pulled a model.
  Then re-run **Quick Settings → Setup Wizard** or check the host in
  **System Settings** (default `http://localhost:11434`).
- **Crashes or startup errors:** the log file is in the `logs/` folder of
  your data directory (see [Your data](#your-data)); the path is also printed
  at startup. Include it when reporting an issue, but review it for secrets
  (such as credentials in a custom Ollama host URL) before sharing.
- **Macros unavailable:** on macOS grant Accessibility permission; on Linux
  use an X11 session (Wayland intentionally disables automation).

## Development

### Run from source

Install Python 3.11.5 or newer and [Ollama](https://ollama.com/), then run:

```bash
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip "setuptools>=83"
python -m pip install -e .
ollama pull llama3
python -m omnix
```

For development:

```bash
python -m pip install -e ".[dev,build]"
pre-commit install
pytest
```

`python main.py` remains available as a source-checkout compatibility entry
point. The installed command is `omnix`. For building and debugging desktop
bundles, see [EXE_TROUBLESHOOTING.md](EXE_TROUBLESHOOTING.md).

### Desktop support

| Platform | Dashboard/overlay | Game detection | Macros/global input |
| --- | --- | --- | --- |
| Windows 10/11 | Supported | Supported | Supported |
| macOS 13+ | Supported | Supported | Supported after Accessibility permission |
| Linux X11 | Supported | Supported | Supported |
| Linux Wayland | Supported | Supported | Disabled with an explanation |

Wayland intentionally blocks synthetic global input in Omnix. Use an X11
session if macros are required. Global hotkeys are not started by the app yet,
so the overlay is toggled from the dashboard. Games with anti-cheat rules
may prohibit automation regardless of operating-system support; users are
responsible for the rules of each game.

### Configuration and upgrades

User data remains in `~/.gaming_ai_assistant` by default. Override it with
`OMNIX_CONFIG_DIR`. On startup, Omnix upgrades older profiles before loading
them and places recovery copies in `backups/schema-<version>-<timestamp>`.
See [UPGRADING.md](docs/UPGRADING.md) for the 3.0 migration contract.

Important environment variables:

- `OLLAMA_HOST` and `OLLAMA_MODEL`
- `OMNIX_CONFIG_DIR`
- `OMNIX_MASTER_PASSWORD` for headless systems without a keyring

Do not commit `.env`, API credentials, or encrypted user vaults.

### Quality and releases

```bash
pytest
black --check src tests
isort --check-only src tests
flake8 src/omnix --select=E9,F63,F7,F82
bandit -r src/omnix -ll
pyinstaller Omnix.spec --clean --noconfirm
```

CI uses GitHub-hosted Python 3.11 runners for Windows, macOS, and Linux. Ubuntu
installs `libegl1` for headless PyQt6, and the lint job audits the active
dependency environment with pip-audit. Tag builds and manual release runs create
unsigned PyInstaller bundles for all three operating systems plus a Windows
installer, with a `SHA256SUMS.txt`. See [CI_CD_GUIDE.md](docs/CI_CD_GUIDE.md)
for reproduction and troubleshooting. Code signing and automatic updates are
intentionally outside the 3.0 release scope (see
[Distribution decisions](docs/CI_CD_GUIDE.md#distribution-decisions-edw-46)).

### Architecture

The installable package lives in `src/omnix`. UI code depends on application
services and stores; persistence and integrations do not depend on PyQt. See
[ARCHITECTURE.md](docs/ARCHITECTURE.md).

## License

Omnix is free software under the MIT License; no license key is required. See
[LICENSE](LICENSE).
