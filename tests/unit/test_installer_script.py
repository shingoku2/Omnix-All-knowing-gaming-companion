"""Static checks for the Inno Setup script installer/omnix.iss (EDW-40).

Inno Setup only runs on Windows CI, so these guard the settings that must not
drift: the fixed AppId (upgrades and the uninstall entry depend on it), the
per-user install and the file name the release workflow expects.
"""

import re
from pathlib import Path

import pytest

ISS_PATH = Path(__file__).resolve().parents[2] / "installer" / "omnix.iss"

# Never change this: Windows finds existing installs by AppId.
EXPECTED_APP_ID = "D7FFA3B6-5431-4067-8F5F-B49DC2FDD850"


@pytest.fixture(scope="module")
def setup_section():
    text = ISS_PATH.read_text(encoding="utf-8")
    match = re.search(r"^\[Setup\]\s*$(.*?)(?=^\[)", text, re.M | re.S)
    assert match, "installer/omnix.iss has no [Setup] section"
    directives = {}
    for line in match.group(1).splitlines():
        line = line.strip()
        if not line or line.startswith(";"):
            continue
        key, sep, value = line.partition("=")
        assert sep, f"Unexpected [Setup] line: {line!r}"
        assert key.strip() not in directives, f"Duplicate [Setup] directive {key.strip()}"
        directives[key.strip()] = value.strip()
    return directives


def test_app_id_is_fixed(setup_section):
    # "{{" escapes the brace, so the literal AppId is {GUID}.
    assert setup_section["AppId"] == "{{" + EXPECTED_APP_ID + "}"


def test_installs_per_user_only(setup_section):
    # Frozen builds write .env next to Omnix.exe (Config.save_to_env), so an
    # all-users install under Program Files would break saving settings.
    assert setup_section["PrivilegesRequired"] == "lowest"
    assert "PrivilegesRequiredOverridesAllowed" not in setup_section
    assert setup_section["DefaultDirName"] == r"{autopf}\{#AppName}"


def test_output_name_uses_version_label(setup_section):
    assert setup_section["OutputBaseFilename"] == "Omnix-{#VersionLabel}-windows-x64-setup"
    assert setup_section["AppVersion"] == "{#AppVersion}"


def test_required_defines_are_enforced():
    text = ISS_PATH.read_text(encoding="utf-8")
    for define in ("AppVersion", "VersionLabel", "SourceDir"):
        assert re.search(rf"^#ifndef {define}\s*\n\s*#error ", text, re.M), define


def test_referenced_repo_files_exist(setup_section):
    installer_dir = ISS_PATH.parent
    for key in ("SetupIconFile", "LicenseFile"):
        path = installer_dir / setup_section[key].replace("\\", "/")
        assert path.is_file(), f"{key} points at missing {path}"
