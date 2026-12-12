"""Guards for the Omnix executable rebrand (EDW-39).

The executable/product name is Omnix, but the user data directory and keyring
service name must stay ``gaming_ai_assistant`` so existing installs keep their
settings, profiles, and stored credentials.
"""

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SPECS = ["Omnix.spec", "Omnix_DEBUG.spec"]


def _read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


@pytest.mark.parametrize("spec", SPECS)
def test_spec_is_valid_python_without_old_name(spec):
    text = _read(spec)
    ast.parse(text)
    assert "GamingAIAssistant" not in text
    assert "Gaming AI Assistant" not in text
    assert "icon=APP_ICON" in text
    assert "version=VERSION_INFO" in text


def test_release_spec_names_executable_omnix():
    text = _read("Omnix.spec")
    assert text.count("name='Omnix'") == 2  # EXE and COLLECT
    assert "name='Omnix.app'" in text
    assert "bundle_identifier='com.shingoku2.omnix'" in text


def test_debug_spec_keeps_console():
    text = _read("Omnix_DEBUG.spec")
    assert text.count("name='Omnix_DEBUG'") == 2
    assert "console=True" in text


def test_old_spec_files_removed():
    assert not (REPO_ROOT / "GamingAIAssistant.spec").exists()
    assert not (REPO_ROOT / "GamingAIAssistant_DEBUG.spec").exists()


@pytest.mark.parametrize("icon", ["omnix.ico", "omnix.icns", "omnix.png"])
def test_app_icons_committed(icon):
    path = REPO_ROOT / "assets" / "icons" / icon
    assert path.is_file() and path.stat().st_size > 0


def test_user_data_dir_and_keyring_service_unchanged():
    config_text = _read("src/omnix/config.py")
    assert (
        'CONFIG_DIR = Path(os.getenv("OMNIX_CONFIG_DIR", '
        'str(Path.home() / ".gaming_ai_assistant")))'
    ) in config_text
    credential_text = _read("src/omnix/credential_store.py")
    assert '_DEFAULT_SERVICE_NAME = "gaming_ai_assistant"' in credential_text
