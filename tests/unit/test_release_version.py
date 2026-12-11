"""Tests for scripts/release_version.py, the release workflow's version guard (EDW-38)."""

import importlib.util
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def rv():
    path = REPO_ROOT / "scripts" / "release_version.py"
    spec = importlib.util.spec_from_file_location("release_version", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _make_repo(root: Path, init_version="3.1.0", pyproject_version="3.1.0", changelog=""):
    (root / "src" / "omnix").mkdir(parents=True)
    (root / "src" / "omnix" / "__init__.py").write_text(
        f'"""Pkg."""\n\n__version__ = "{init_version}"\n', encoding="utf-8"
    )
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "x"\nversion = "{pyproject_version}"\n', encoding="utf-8"
    )
    (root / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
    return root


def test_repository_versions_agree(rv):
    assert rv.checked_version() == rv.read_init_version() == rv.read_pyproject_version()


def test_checked_version_rejects_mismatch(rv, tmp_path):
    _make_repo(tmp_path, init_version="3.1.0", pyproject_version="3.0.0")
    with pytest.raises(rv.ReleaseVersionError, match="mismatch"):
        rv.checked_version(tmp_path)


@pytest.mark.parametrize(
    "tag, label",
    [("v3.0.0", "3.0.0"), ("v3.0.0-rc1", "3.0.0-rc1"), ("v3.0.0-rc12", "3.0.0-rc12")],
)
def test_tag_label_accepts_version_and_rc(rv, tag, label):
    assert rv.tag_label(tag, "3.0.0") == label


@pytest.mark.parametrize(
    "tag",
    [
        "3.0.0",  # missing v
        "v3.0.1",  # wrong version
        "v3.0",
        "v3.0.0.1",
        "v3x0x0",  # dots must be literal
        "v3.0.0-rc",
        "v3.0.0-rc0",
        "v3.0.0-beta1",
        "v3.0.0-rc1-extra",
        "v3.0.0rc1",
    ],
)
def test_tag_label_rejects_other_tags(rv, tag):
    with pytest.raises(rv.ReleaseVersionError):
        rv.tag_label(tag, "3.0.0")


def test_dev_label(rv):
    assert rv.dev_label("abc1234", "3.0.0") == "3.0.0-dev.abc1234"
    with pytest.raises(rv.ReleaseVersionError):
        rv.dev_label("not a sha", "3.0.0")


@pytest.mark.parametrize(
    "machine, arch",
    [
        ("AMD64", "x64"),
        ("AMD64\r", "x64"),  # Windows Python under Git Bash
        ("amd64", "x64"),
        ("x86_64", "x64"),
        (" x86_64\n", "x64"),
        ("ARM64", "arm64"),
        ("arm64", "arm64"),
        ("aarch64", "arm64"),
    ],
)
def test_normalize_arch(rv, machine, arch):
    assert rv.normalize_arch(machine) == arch


@pytest.mark.parametrize("machine", ["", "i386", "sparc", "armv7l"])
def test_normalize_arch_rejects_unknown(rv, machine):
    with pytest.raises(rv.ReleaseVersionError, match="Unknown machine"):
        rv.normalize_arch(machine)


def test_main_arch(rv, capsys, monkeypatch):
    assert rv.main(["arch", "--machine", "AMD64\r"]) == 0
    assert capsys.readouterr().out == "x64\n"

    monkeypatch.setattr(rv.platform, "machine", lambda: "aarch64")
    assert rv.main(["arch"]) == 0
    assert capsys.readouterr().out == "arm64\n"

    assert rv.main(["arch", "--machine", "sparc"]) == 1
    assert "Unknown machine" in capsys.readouterr().err


CHANGELOG = """\
# Changelog

## [Unreleased]

- Pending change.

## [3.1.0] - 2026-12-01

### Added

- New thing.

## 3.0.0 - 2026-09-05

- Old thing.

[3.1.0]: https://example.com/compare/v3.0.0...v3.1.0
[3.0.0]: https://example.com/releases/tag/v3.0.0
"""


@pytest.mark.parametrize(
    "version, expected",
    [("3.1.0", "### Added\n\n- New thing."), ("3.0.0", "- Old thing.")],
)
def test_changelog_section_finds_version(rv, version, expected):
    assert rv.changelog_section(CHANGELOG, version) == expected


def test_changelog_section_falls_back_to_unreleased(rv):
    assert rv.changelog_section(CHANGELOG, "9.9.9") == "- Pending change."


def test_changelog_section_requires_some_section(rv):
    with pytest.raises(rv.ReleaseVersionError):
        rv.changelog_section("# Changelog\n", "3.0.0")


def test_changelog_section_stops_before_intro_of_next_section(rv):
    changelog = "# Changelog\n\n## 3.0.0\n\n- A.\n\n## 2.0.0\n\n- B.\n"
    assert rv.changelog_section(changelog, "3.0.0") == "- A."


def test_real_changelog_notes_for_3_0_0(rv):
    """The real CHANGELOG's 3.0.0 section must not pick up the file intro."""
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    body = rv.changelog_section(changelog, "3.0.0")

    assert body.startswith("- Consolidated the application into the installable `omnix`")
    assert "All notable changes" not in body
    assert "Keep a Changelog" not in body
    assert "## " not in body
    assert "]: http" not in body


def test_release_notes_include_fixed_footer(rv, tmp_path):
    _make_repo(tmp_path, changelog=CHANGELOG)
    notes = rv.release_notes(tmp_path)
    assert notes.startswith("### Added\n\n- New thing.")
    for phrase in ("SmartScreen", "Gatekeeper", "SHA256SUMS.txt", "No auto-update", "EXPERIMENTAL"):
        assert phrase in notes
    # One line tells Windows users the installer from the portable zip.
    windows = [line for line in notes.splitlines() if "-windows-x64-setup.exe" in line]
    assert len(windows) == 1
    assert "-windows-x64.zip" in windows[0] and "portable" in windows[0]
    # macOS shasum may not support --ignore-missing; hash the archive instead.
    assert "`shasum -a 256 <archive>`" in notes
    assert "shasum -a 256 -c" not in notes


def test_main_exit_codes(rv, tmp_path, capsys):
    _make_repo(tmp_path, changelog=CHANGELOG)

    assert rv.main(["label", "--tag", "v3.1.0-rc2"], root=tmp_path) == 0
    assert capsys.readouterr().out.strip() == "3.1.0-rc2"

    assert rv.main(["label", "--dev", "deadbee"], root=tmp_path) == 0
    assert capsys.readouterr().out.strip() == "3.1.0-dev.deadbee"

    assert rv.main(["version"], root=tmp_path) == 0
    assert capsys.readouterr().out.strip() == "3.1.0"

    assert rv.main(["label", "--tag", "v3.0.0"], root=tmp_path) == 1
    assert "does not match" in capsys.readouterr().err

    out = tmp_path / "notes.md"
    assert rv.main(["notes", "--output", str(out)], root=tmp_path) == 0
    assert "New thing." in out.read_text(encoding="utf-8")


def test_version_command_rejects_mismatch(rv, tmp_path, capsys):
    _make_repo(tmp_path, init_version="3.1.0", pyproject_version="3.0.0")
    assert rv.main(["version"], root=tmp_path) == 1
    assert "mismatch" in capsys.readouterr().err
