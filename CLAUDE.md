# Omnix contributor context

Follow [AGENTS.md](AGENTS.md). This repository's canonical 3.0 application is
the Python 3.11.5+ PyQt6 package in `src/omnix`. Keep Tauri code in the separate
[Omnix Tauri](https://github.com/shingoku2/Omnix-Tauri) repository and do not
recreate it here. Do not add flat `src.<module>` imports.

Architecture and data-migration contracts live in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and
[docs/UPGRADING.md](docs/UPGRADING.md).

CI uses GitHub-hosted Python 3.11 runners on Ubuntu, Windows, and macOS. Read
[docs/CI_CD_GUIDE.md](docs/CI_CD_GUIDE.md) before changing runner packages,
headless Qt setup, path-sensitive tests, or dependency auditing.

Tests that compare bytes written through a `TextIOWrapper` must expect
`os.linesep`, not `"\n"`: with `newline=None` the wrapper writes `"\r\n"` on
Windows. Stacked PRs that do not target `main` skip the CI test matrix, so a
Windows-only failure there first shows up after merge.

`scripts/smoke_test_frozen.py` has two test files: mocked unit tests in
`tests/unit/test_smoke_test_frozen_checker.py` (fake `Popen` and clock, run on
every OS) and real-subprocess checks in
`tests/integration/test_smoke_test_frozen.py` (POSIX only). Change both when
the checker's behavior changes.

Claude Code cloud sessions run `.claude/hooks/session-start.sh` (registered in
`.claude/settings.json`). It installs the Qt system libraries, builds `.venv`
with `.[dev,build]`, and exports the CI test variables (`QT_QPA_PLATFORM`,
`OMNIX_MASTER_PASSWORD`, `PYNPUT_BACKEND`). Keep it in sync with the CI
install steps. The CI lint job runs `black --check src tests` directly; never
wrap it in `find -exec ... \;`, which swallows failures.

Run tests locally the way CI does: set `QT_QPA_PLATFORM=offscreen`,
`OMNIX_MASTER_PASSWORD=<any>`, and `PYNPUT_BACKEND=dummy`, and install `libegl1`
on Linux. `pytest.ini` pins `asyncio_default_fixture_loop_scope`; without it,
`-W error::DeprecationWarning` turns pytest-asyncio's warning into an
INTERNALERROR before collection.

Data-durability conventions (see `tests/unit/test_review_fixes.py`):
- Write user files atomically (temp file + `os.replace`); `config.py` has
  `_atomic_write_text`/`_atomic_write_json`.
- `Config.save_to_env` must keep `.env` keys it does not manage.
- Frozen builds find `.env` through `_frozen_env_path()`: beside the
  executable on Windows and Linux, but in the profile directory on macOS,
  because `Omnix.app/Contents/MacOS` is often read-only. Until the new file
  exists, macOS still loads the old `.env` beside the executable, and the
  first `save_to_env` copies its unmanaged keys across.
- `Config.save()` writes `<config_dir>/config.json`, which loads after `.env`
  and so wins. Any code that calls `save_to_env` with in-memory `Config` values
  must also call `config.save()`, or a stale JSON value overrides the change on
  restart. Only `_PERSISTED_FIELDS` load (type-checked; `_POSITIVE_FIELDS` must
  be > 0; `ai_provider` must be supported), and only from files stamped with
  exactly `int` `settings_version`; `save()` keeps unmanaged keys such as
  `schema_version`. UI save handlers must check `save()`'s result and must not
  report success when it returns False.
- Tests of `Config.save()` must change a persisted value before saving and
  assert the new value is on disk; asserting a value that was already in the
  input file lets a save that writes nothing pass.
- Never write `AI_API_KEY` to JSON or back to `.env` once it is in the vault.
- `CredentialStore` quarantines the vault only on `InvalidToken`, never when the
  key is merely unavailable this run.
- `MainWindow` loads saved keybinds/macros into its managers at startup; the
  Settings tabs fall back to defaults when a manager is empty.
- `MainWindow` refreshes its `profile_store` on
  `TabbedSettingsDialog.game_profiles_changed` (adopting the Settings tab's
  store) and re-resolves the active game's profile ID, so macro hotkey scoping
  sees profile edits without a restart.
- `AIWorkerThread` emits no signal once interrupted, so `_cleanup_threads`
  must clear `ai_worker` itself and keep still-running workers in
  `_retired_workers`; otherwise a reopened `OverlayWindow` ignores all input.

Dependency security: `requires-python` is `>=3.11.5` because soupsieve 4.x
(needed for its CVE fixes) requires it; with `>=3.11` uv keeps a vulnerable
soupsieve 2.x fork for 3.11.0-3.11.4. Audit the lock the way Dependabot sees
it with `uv export --frozen --all-extras --no-hashes --no-emit-project -o
<file>` then `pip-audit --no-deps --disable-pip -r <file>`.

Dependabot (`.github/dependabot.yml`): version updates for `pip` and
`github-actions` run monthly, each ecosystem grouped into one PR, with
`open-pull-requests-limit: 2`. Security updates ignore those settings and still
open right away. Do not add `reviewers`: GitHub removed that option in 2025;
use CODEOWNERS for review requests instead.

Log redaction: `security.redact_url` masks everything up to the last `@` as
userinfo, because `urlsplit` ends the netloc at the first `/`, `?` or `#` and
would leave part of a password typed with those characters in the path or
query. If an `@` comes after the first `/`, `?` or `#`, the URL is ambiguous
(password with a delimiter, or `@` in the query) and everything after the
scheme becomes `***`. Over-redacting is accepted; never relax this back to
parsing the netloc first.
