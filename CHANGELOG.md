# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- First-run setup wizard: a brand-new profile opens the Ollama setup wizard
  before the dashboard, and its host/model are saved to `config.json` with a
  new `setup_completed` flag. Existing profiles (any user data already in the
  profile directory) skip it. Cancelling still opens the app and does not
  reopen the wizard; re-run it from Quick Settings → Setup Wizard, which
  rebuilds the assistant's and router's Ollama clients so a new host applies
  without a restart. `OMNIX_SKIP_SETUP_WIZARD=1` suppresses it. The wizard no
  longer writes `.env`.
- Windows installer `Omnix-<version>-windows-x64-setup.exe` (Inno Setup),
  released alongside the portable zip. It installs per user only (no
  administrator rights), adds a Start menu shortcut and an optional desktop
  shortcut, and uninstalls from Settings → Apps while keeping your data in
  `~/.gaming_ai_assistant`. The release workflow install-tests it on every run
  and includes it in `SHA256SUMS.txt`.

### Changed

- Dependabot version updates for Python and GitHub Actions now run monthly
  instead of weekly, grouped into one PR per ecosystem and capped at 2 open
  PRs each. Security updates are unchanged. Dropped the `reviewers` option,
  which GitHub no longer supports.
- README install/download docs: per-OS release downloads (macOS marked
  experimental), Ollama requirements, unsigned-build and checksum
  instructions, data folder location, quick start and troubleshooting.
- Removed misleading startup tips: the system-tray tip (there is no tray) and
  the Ctrl+Shift+G hotkey tip (no global hotkey listener is started yet; use
  the Toggle Overlay button). Configuration-error help now points to the setup
  wizard and System Settings instead of a `.env` file beside the `.exe`, and
  `.env.example` uses the parsed `ctrl+shift+g` hotkey format.
- Split the Rust/Tauri edition into the standalone
  [Omnix Tauri](https://github.com/shingoku2/Omnix-Tauri) repository with its
  Tauri-specific history, CI, dependency updates, and contributor guidance.
- Updated Python repository context and documentation to enforce the boundary
  between the Python/PyQt6 and Rust/Tauri editions.
- Renamed the desktop executable and app metadata from `GamingAIAssistant` to
  `Omnix`: the PyInstaller specs are now `Omnix.spec` / `Omnix_DEBUG.spec`,
  producing `dist/Omnix/Omnix[.exe]` (and `Omnix.app` on macOS) with an app
  icon, a Windows version resource, and a macOS bundle identifier
  `com.shingoku2.omnix`. The user data directory (`~/.gaming_ai_assistant`)
  and the keyring service name (`gaming_ai_assistant`) are unchanged, so
  existing settings, profiles, and stored credentials carry over.
- Reduced the PyInstaller bundle (Linux build: 231 MB → 180 MB on disk,
  96 MB → 76 MB as `.tar.gz`). The specs now drop the Qt GTK3 platform theme
  and the GTK/GLib/Pango/Cairo libraries only it needed, embedded-only Qt
  platform/input plugins, unused image-format plugins and Qt translations, and
  exclude `lxml` and `pypdfium2` (unused: BeautifulSoup uses `html.parser` and
  pdfplumber text extraction does not need pdfium). pdfplumber, pdfminer and
  Pillow are still bundled. UPX is now explicitly off to avoid antivirus false
  positives.
- Rewrote the release workflow: tag pushes must match the app version
  (`vX.Y.Z` or `vX.Y.Z-rcN`), each OS build is smoke tested headless, archives
  are named `Omnix-<version>-<os>-<arch>` with a `SHA256SUMS.txt`, and tags
  publish a GitHub Release (a pre-release for `-rcN`). Manual runs build and
  upload test artifacts without releasing.

### Removed

- Removed the license-key gate and Supabase licensing (`omnix.licensing`,
  `omnix.license_dialog`, and the `supabase/` Edge Function and migration).
  Omnix is free software under the MIT License and starts without a license
  key. `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `OMNIX_LICENSE_KEY`, and
  `OMNIX_DEV_MODE` are no longer read; leftover values in `.env` are harmless.

### Fixed

- The macOS app keeps `.env` in the per-user profile folder instead of inside
  `Omnix.app`, so saving settings works when macOS runs the app from a
  read-only location. Settings in an existing `.env` beside the app still load
  and are copied to the new file on the first save.

- `Config.save()` was a no-op because `config_path` was never set, so overlay
  position/size and the Quick Settings model choice were lost on restart. It
  now defaults to `config.json` in the profile directory, which loads after
  `.env` and is kept in sync by every Settings save. Only files stamped with
  `settings_version` (written by this version) are applied; a pre-3.0
  `config.json` contributes only its API key, which moves into the vault.
  Loading accepts only known settings with valid types.
- GitHub-hosted Ubuntu CI now installs `libegl1` before pytest imports PyQt6,
  preventing `ImportError: libEGL.so.1` during pytest-qt initialization.
- Knowledge-ingestion containment checks now resolve both the candidate file and
  allowed roots, avoiding false rejections from macOS and Windows path aliases
  while preserving traversal protection.
- CI upgrades the active environment to `setuptools>=83` before pip-audit, and
  the package build-system floor now matches the fixed dependency version for
  `PYSEC-2026-3447`.

### Tests

- Added a cross-platform regression test for an aliased knowledge-ingestion
  home path. Verified 343 passed and 8 skipped tests locally, plus clean Black,
  isort, flake8, Bandit, and pip-audit checks.

### Removed

- Unused AI macro generator (`omnix.macro_ai_generator`); no UI reached it.
- HRM (Hierarchical Reasoning Model) integration: `src/hrm_integration.py`, the HRM Settings tab, `HRM_ENABLED`/`HRM_MAX_INFERENCE_TIME` config, the vendored `HRM-main/` model source, and the Tauri `hrm.rs` reasoning-prefix module. No longer used by the app.

## 3.0.0 - 2026-09-05

- Consolidated the application into the installable `omnix` Python package and
  retired the React and Tauri clients.
- Added atomic, backed-up profile schema migrations.
- Added SQLite FTS5 persistence for knowledge chunks with TF-IDF reranking.
- Added explicit Windows/macOS/X11 capability handling and safe Wayland feature
  disablement.
- Moved license lookup and seat enforcement behind a private Supabase Edge
  Function.
- Refreshed the native desktop theme, wired macro and knowledge settings, and
  added cooperative worker shutdown.
- Added Python 3.11 cross-platform CI, dependency locking, and unsigned desktop
  release bundles.

## [2.0.2] - 2026-08-28

### Added

- Live Ollama model dropdowns on the dashboard's Quick Settings "AI Model" field and the Game Profile editor's Model field, using the same `FetchModelsThread` as the Providers settings tab instead of a static default-only input. (#221)

### Fixed

- **FetchModelsThread response parsing**: the installed `ollama` package returns a `ListResponse`/`Model` pydantic object (`Model.model`), not the `{"models": [{"name": ...}]}` dict shape the parser assumed, so every model fetch silently failed and fell back to the `llama3` placeholder everywhere. (#221)
- `main.py` / `license_dialog.py` called `credential_store.get_credential`/`set_credential` with the old single-arg signature; updated to the current `(service, key)` signature. (#221)
- `gui.py`'s `OverlayWindow` called the renamed `design_system.get_overlay_stylesheet` instead of `generate_overlay_stylesheet`. (#221)
- **credential_store.py**: missing `sys` import crashed the interactive password-prompt fallback; wired up the previously-unused `FileLock` for real cross-process locking; scoped the password-fallback key file per-instance instead of sharing one global temp-dir path across every `CredentialStore`. (#220)
- **gui.py**: escaped sender/text before interpolating into the chat `QTextEdit` HTML — was vulnerable to HTML injection via chat content. (#220)
- **knowledge_ingestion.py**: blocked SSRF in URL-based knowledge pack ingestion by validating scheme and resolved IP (rejects loopback/private/link-local/reserved) on the initial URL and every redirect hop. (#220)
- **keybind_manager.py**: `KeybindManager` is now a `QObject` that dispatches global hotkey callbacks through a queued signal, so they run on the Qt GUI thread instead of the pynput listener thread touching widgets directly. (#220)
- **base_store.py, session_logger.py**: JSON writes are now atomic (temp file + `os.replace`); `session_logger` flushes every event instead of every 10th and fixes session-ID parsing for `game_profile_id` values containing underscores. (#220)
- **config.py**: a plaintext `AI_API_KEY` found in `.env` is migrated into the encrypted `CredentialStore` instead of being written back to disk in plaintext on every settings save. (#220)
- **ai_assistant.py**: `clear_history()` no longer locks the AI into a persona for a game literally named "Unknown Game" when no game is detected. (#220)
- **settings_tabs.py**: added the missing `Config` import — `save_config()` called `Config.save_to_env()` without it, raising `NameError` at runtime. (#220)
- Fixed the Omnix Tauri CI workflow, broken on every run since introduction: wrong action reference, a `WindowConfig.label` type mismatch, unused-variable build failures, missing Linux system deps (`libwebkit2gtk-4.1-dev`, `libxdo-dev`), and a Rust `tauri` crate version mismatch against the npm `@tauri-apps/api` version. (#220)

### Changed

- Bumped React, Vite, ESLint, and other devDependencies in `frontend/` and `omnix-tauri/` to latest compatible versions; ran `npm audit fix` in `omnix-tauri/`. (#220)

### Tests

- Fixed pre-existing bugs in `test_core.py`, `test_gui.py`, `test_imports.py`, `test_overlay_geometry.py`, and `test_session_coaching.py`. Full suite went from 346 passed / 12 failing to 358 passed / 8 skipped (torch not installed) / 0 failing. (#220)

## [2.0.1] - 2026-05-08

### Fixed

- **Thread safety in AIAssistant**: `_add_system_context` and `clear_history` could be called concurrently without proper locking, causing race conditions. Changed `_history_lock` from `Lock()` to `RLock()` (allows re-entry from same thread) and added lock guards to `_add_system_context`.
- **Config.save_to_env preserved other env vars**: When updating only `ollama_host`, the method was regenerating the `.env` file and wiping `AI_API_KEY`, `AI_BASE_URL`, `AI_MODEL`, and other pre-existing values. Fixed by using `setdefault` for values and explicitly preserving AI API settings block.
- **GameWatcher None profile handling**: `_handle_game_active` accessed `profile.display_name` without checking if `profile` was `None` first. Now returns early if `get_profile_by_executable` returns `None`.
- **Hash cache invalidation TypeError**: `KnowledgeIndex` used `hash(tuple(sorted(common_games.items())))` but dict values contain lists which are not hashable. Fixed by using `frozenset(self.common_games.keys())` instead.
- **MacroRunner max_repeat hardcoded default**: `execute_macro` defaulted `max_repeat` to 100 instead of using the `DEFAULT_MAX_MACRO_REPEAT` config constant (10). Fixed to import and use the config constant.
- **Macro update_at field name typo**: `update_macro` was setting `macro.modified_at` instead of `macro.updated_at`, so the timestamp was never actually updated. Fixed the field name.

### Changed

- Updated error message in `main.py` to reference Ollama configuration instead of deprecated Anthropic API key setup.

## [2.0.0] - 2025-12-09

### Added

- HRM (Heuristic Reasoning Model) integration for structured reasoning on puzzle, strategy, and optimization questions
- Intelligent question type detection with game genre-aware routing
- Automatic Ollama model discovery
- Config preservation for environment variables

### Changed

- Migrated from multi-provider AI (OpenAI, Anthropic, Gemini) to Ollama-only for privacy-first, local inference
- Removed API key storage requirement (unless using secured Ollama endpoint)
- Unified token-based design system with backward compatibility

### Fixed

- TF-IDF model persistence - search results now consistent across restarts
