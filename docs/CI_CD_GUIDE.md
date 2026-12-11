# CI/CD Pipeline Guide for Omnix 3.0

Omnix uses GitHub-hosted runners to validate the native PyQt6 Python package.
The active workflows are `.github/workflows/ci.yml` and
`.github/workflows/release.yml`. Tauri CI and releases are owned by the separate
[Omnix Tauri](https://github.com/shingoku2/Omnix-Tauri) repository; self-hosted
workflows are not release targets.

**Last reviewed:** 2026-09-07

## Continuous integration

CI runs on pushes to `main`, `staging`, and `dev`, and pull requests targeting
`main` or `staging`.

The test job is a Python 3.11 matrix:

| Runner | Purpose | Platform prerequisite |
| --- | --- | --- |
| `ubuntu-latest` | Linux package and headless GUI tests | Install `libegl1` before importing PyQt6 |
| `windows-latest` | Windows path, package, and GUI behavior | None beyond Python dependencies |
| `macos-latest` | macOS path, package, and GUI behavior | None beyond Python dependencies |

Every test runner sets:

```text
QT_QPA_PLATFORM=offscreen
OMNIX_MASTER_PASSWORD=ci-only-master-password
PYNPUT_BACKEND=dummy
```

The job then installs `setuptools>=83` and `.[dev,build]`, compiles and imports
the package, runs pytest with XML coverage, and runs Bandit at medium-or-higher
severity.

The separate Ubuntu lint job checks Black, isort, fatal flake8 errors, and the
active environment with `pip-audit --local --skip-editable`. It explicitly
upgrades `setuptools>=83` because `[build-system].requires` applies only to
pip's isolated build environment; it does not upgrade the environment that
pip-audit examines.

## Local reproduction

Install the same development inputs used by CI:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip "setuptools>=83" ".[dev,build]"
```

On Ubuntu/Debian, install the Qt runtime prerequisite:

```bash
sudo apt-get update
sudo apt-get install --yes libegl1
```

Run the CI-equivalent checks:

```bash
export QT_QPA_PLATFORM=offscreen
export OMNIX_MASTER_PASSWORD=ci-only-master-password
export PYNPUT_BACKEND=dummy

python -m compileall -q src
python -c "import omnix; print(omnix.__version__)"
pytest --cov=omnix --cov-report=xml
black --check src tests
isort --check-only src tests
flake8 src/omnix --count --select=E9,F63,F7,F82 --show-source --statistics
bandit -q -r src/omnix -ll
pip-audit --local --skip-editable
```

When changing UI, game, macro, or platform-sensitive code, also run:

```bash
pytest tests/ui/test_gui_minimal.py tests/unit/test_macro_runner_execution.py -v
```

## Cross-platform filesystem tests

Knowledge ingestion intentionally restricts local files to the user's allowed
directories. Containment checks must compare canonical paths on both sides:

- Resolve the candidate path.
- Resolve every allowed root.
- Use `Path.relative_to()` or an equivalent component-aware comparison; never
  use string prefixes.

This matters in CI because macOS can expose temporary paths as `/var/...` while
resolving them to `/private/var/...`; Windows can likewise normalize aliases or
path spellings. Tests should use disposable paths and cover a non-canonical
allowed-root alias. Never point tests at a real user directory.

## Troubleshooting

### `ImportError: libEGL.so.1`

The Ubuntu runner is missing the EGL runtime used by PyQt6. Confirm the
Linux-only `libegl1` installation step runs before Python imports or pytest.
`QT_QPA_PLATFORM=offscreen` controls display behavior but does not replace
native shared libraries.

### File ingestion says a temporary file is outside the allowed root

Compare the displayed path with `Path.home()` after calling `.resolve()` on
both. A resolved candidate and unresolved allowed root can refer to the same
location but fail a lexical `relative_to()` comparison.

### pip-audit reports vulnerable setuptools

Check the active environment, not only `pyproject.toml`:

```bash
python -m pip show setuptools
python -m pip install --upgrade "setuptools>=83"
pip-audit --local --skip-editable
```

The CI remediation was prompted by `setuptools 79.0.1` and
`PYSEC-2026-3447`, whose listed fix version was 83.0.0.

### A run stays queued with no steps and is canceled after 24 hours

Inspect `runs-on`. Historical Omnix workflows used `self-hosted`; without an
online matching runner GitHub queued the job until its timeout. The supported
CI workflow uses the hosted OS matrix. A no-step cancellation is a scheduling
problem, not a pytest failure.

### Inspecting runs

```bash
gh run list --workflow ci.yml --limit 10
gh run view RUN_ID --json conclusion,jobs,url
gh run view RUN_ID --log-failed
gh run rerun RUN_ID --failed
```

## Release workflow

`.github/workflows/release.yml` builds unsigned PyInstaller bundles from
`Omnix.spec` on `ubuntu-latest`, `windows-latest` and `macos-latest` (Python
3.11, `pip install ".[build]"` like CI; `uv.lock` is not used by CI yet), plus
an Inno Setup installer on Windows. Builds are unsigned and there is no
auto-update; see [Distribution decisions](#distribution-decisions-edw-46).
Review `WINDOWS_BUILD_INSTRUCTIONS.md` before changing packaging.

| Job | Manual run (`workflow_dispatch`) | Tag push (`v*`) |
| --- | --- | --- |
| Version guard (`scripts/release_version.py label`) | `__init__.py` and `pyproject.toml` versions must match; label `<version>-dev.<short sha>` | Same check, plus the tag must be `v<version>` or `v<version>-rcN`; label is the tag without `v` |
| Build (per OS) | PyInstaller build, smoke test, package, upload one artifact per OS; on Windows also build the installer and install-test it | Same |
| Checksums and release | Download the four release files, write `SHA256SUMS.txt`, write release notes, upload combined `Omnix-<label>-all` artifact | Same, then check the tag still points at the built commit and `gh release create` (pre-release when the tag contains `rc`), or `gh release upload --clobber` if the release already exists |

Archives are named `Omnix-<label>-<os>-<arch>`: `linux-x64.tar.gz` and
`windows-x64.zip` contain the `Omnix/` folder, and `macos-<arch>.zip` (made with
`ditto`, architecture detected on the runner) contains `Omnix.app`. The
`<arch>` comes from `scripts/release_version.py arch`, which maps
`platform.machine()` case-insensitively (`AMD64`/`x86_64` → `x64`,
`ARM64`/`aarch64` → `arm64`) and fails on anything else.

**Windows installer.** The Windows job also compiles `installer/omnix.iss`
(Inno Setup 6.3+; installed with `choco install innosetup` when the runner
lacks it) into `Omnix-<label>-windows-x64-setup.exe`, passing
`/DAppVersion=<__version__>` (from `scripts/release_version.py version`),
`/DVersionLabel=<label>` and `/DSourceDir=<workspace>\dist\Omnix`. It installs
per user only (`PrivilegesRequired=lowest` with no
`PrivilegesRequiredOverridesAllowed`, into
`%LOCALAPPDATA%\Programs\Omnix`, uninstall entry under HKCU) and never deletes
`~/.gaming_ai_assistant` on uninstall. There is deliberately no all-users
option: frozen builds write `.env` next to `Omnix.exe`
(`Config.save_to_env()`), which would fail under Program Files. CI then installs it silently with
into a temp folder, runs the smoke test against the installed
`Omnix.exe`, uninstalls silently and checks that `Omnix.exe` and the uninstall
registry entry are gone, printing the setup/uninstall logs on failure. The
`AppId` GUID in `omnix.iss` is fixed (upgrades find the existing install by
it) and `tests/unit/test_installer_script.py` guards it; never change it.

The release job requires exactly these four files (and nothing else) before
writing `SHA256SUMS.txt` over all of them: `linux-x64.tar.gz`,
`windows-x64.zip`, `windows-x64-setup.exe` and `macos-<arch>.zip`.

**Smoke test.** `scripts/smoke_test_frozen.py <executable> --timeout 15`
launches the frozen app with `QT_QPA_PLATFORM=offscreen`, a fresh temporary
`OMNIX_CONFIG_DIR` and `OMNIX_SKIP_SETUP_WIZARD=1`, then fails unless the
process is still running after 15 seconds and
`<OMNIX_CONFIG_DIR>/logs/gaming_ai_assistant_*.log` contains
`Calling run_gui()`. The log is checked instead of stdout because the Windows
build has no console. On failure the step prints the log tail. Run it locally
after `pyinstaller Omnix.spec --clean --noconfirm`:

```bash
python scripts/smoke_test_frozen.py dist/Omnix/Omnix   # Omnix.exe on Windows,
                                                       # dist/Omnix.app/Contents/MacOS/Omnix on macOS
```

**Release notes** come from `scripts/release_version.py notes`: the
`## <version>` / `## [<version>]` section of `CHANGELOG.md` (falling back to
`## [Unreleased]`), followed by a fixed block: installer vs portable zip on Windows, unsigned
builds (SmartScreen/Gatekeeper), checking `SHA256SUMS.txt`, the lack of
auto-update, and the experimental, untested macOS build. The notes are generated on manual
runs too and included in the combined artifact, so check them there before
tagging.

### Cutting a release

1. Bump the version in **both** `pyproject.toml` (`[project].version`) and
   `src/omnix/__init__.py` (`__version__`). The workflow fails if they differ.
2. Update `CHANGELOG.md`: add a `## [X.Y.Z] - YYYY-MM-DD` section (or keep the
   changes under `## [Unreleased]`). Merge to `main`.
3. Test without tagging: *Actions → Release → Run workflow* on `main` (or
   `gh workflow run release.yml --ref main`). Download the
   `Omnix-X.Y.Z-dev.<sha>-all` artifact, check `release-notes.md`, and try the
   archives. No GitHub Release is created.
4. Push a release candidate tag:
   `git tag vX.Y.Z-rc1 && git push origin vX.Y.Z-rc1`. The workflow
   publishes a **pre-release** with the four release files and `SHA256SUMS.txt`.
5. Check the pre-release page: assets, checksums, notes, and a manual install
   (installer and portable zip) on Windows. Fix issues and repeat with `-rc2`, `-rc3`, ...
6. Push the final tag `vX.Y.Z` from the same commit. The workflow publishes
   a normal (non-pre-release) GitHub Release.

A tag that does not match the version (for example `v3.0.1` while the code says
`3.0.0`) fails in the version guard before anything is built. To retry a failed
tag build, fix the problem, delete the tag locally and remotely
(`git push origin :refs/tags/vX.Y.Z-rc1`; also delete the Release if one was
created) and push it again, or move on to the next `-rcN`.

Every job checks out the triggering commit (`github.sha`), and the release job
fails if the tag has since been moved to another commit. Re-running a failed
release job is safe: the combined artifact is overwritten, and if the GitHub
Release already exists its assets are replaced (`gh release upload --clobber`;
its title and notes are left as they are).

### Distribution decisions (EDW-46)

Decided for the first public release (v3.0.0); revisit when download numbers
justify the cost of signing.

| Topic | Decision |
| --- | --- |
| Formats | Windows: Inno Setup installer (per user only, no admin) plus portable zip. Linux: `tar.gz`. macOS: zipped `Omnix.app`, labelled **experimental** because it is built by CI but untested on a real Mac. |
| Code signing | None. No Windows Authenticode certificate and no Apple Developer ID signing or notarization, so SmartScreen and Gatekeeper warn on first launch. The README and release notes explain how to proceed. |
| Integrity | Every release ships `SHA256SUMS.txt` covering all release files; users are told to verify before running. |
| Updates | No auto-update or update check. Users download new releases from GitHub Releases; settings in `~/.gaming_ai_assistant` carry over. |

Revisit signing (an Authenticode certificate, Apple notarization, or both) if
downloads grow enough that SmartScreen/Gatekeeper friction costs users; adding
auto-update should only follow signing, since unsigned self-updates are unsafe.

## 2026-09-07 remediation record

The following CI failures were diagnosed and fixed:

- Ubuntu pytest initialization: installed `libegl1` for PyQt6.
- macOS/Windows knowledge ingestion tests: resolved allowed roots before path
  containment comparisons and added an alias-path regression test.
- Ubuntu lint dependency audit: explicitly upgraded the audited environment to
  `setuptools>=83` and raised the package build-system floor.

Local verification after the changes produced 343 passed and 8 skipped tests;
the focused GUI/macro set passed 28 tests, the focused knowledge set passed 22,
and Black, isort, flake8, Bandit, `git diff --check`, and pip-audit passed.

## References

- [CI workflow](../.github/workflows/ci.yml)
- [Release workflow](../.github/workflows/release.yml)
- [Testing guide](../TESTING.md)
- [Quick CI reference](QUICK_START_CI.md)
- [GitHub Actions runs](https://github.com/shingoku2/Omnix-All-knowing-gaming-companion/actions)
