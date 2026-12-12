"""Where frozen builds keep .env.

The macOS build is an Omnix.app bundle whose executable folder is often
read-only, so it must keep .env in the per-user profile directory. Windows
and Linux keep .env beside the executable.
"""

import sys
from pathlib import Path
from unittest.mock import mock_open, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from omnix import config as config_module
from omnix.config import Config, _frozen_env_path

PROFILE_DIR = Path("/home/player/omnix-profile")
MAC_EXE = "/Applications/Omnix.app/Contents/MacOS/Omnix"
LEGACY_MAC_ENV = Path(MAC_EXE).parent / ".env"
WIN_EXE = "C:/Users/player/AppData/Local/Programs/Omnix/Omnix.exe"


@pytest.fixture
def frozen(monkeypatch):
    """Pretend to be a frozen build on the given platform."""
    monkeypatch.setenv("OMNIX_CONFIG_DIR", str(PROFILE_DIR))

    def _set(platform: str, executable: str):
        patcher = patch.object(config_module, "sys")
        mock_sys = patcher.start()
        mock_sys.frozen = True
        mock_sys.platform = platform
        mock_sys.executable = executable
        return patcher

    patchers = []
    yield lambda platform, executable: patchers.append(_set(platform, executable))
    for patcher in patchers:
        patcher.stop()


def _save(existing_files: dict):
    """Run save_to_env with only ``existing_files`` present; return (path, text)."""

    def exists(path):
        return path in existing_files

    def fake_open(path, *args, **kwargs):
        return mock_open(read_data=existing_files[Path(path)])()

    with (
        patch.object(Path, "exists", exists),
        patch("builtins.open", fake_open),
        patch.object(config_module, "_atomic_write_text") as write,
        patch.object(config_module, "ensure_private_file"),
    ):
        saved = Config.save_to_env(overlay_hotkey="ctrl+alt+o")
    written_path, text = write.call_args.args
    assert saved == written_path
    return written_path, text


@pytest.mark.unit
class TestFrozenEnvPath:
    def test_macos_uses_profile_dir_not_app_bundle(self, frozen):
        frozen("darwin", MAC_EXE)
        assert _frozen_env_path() == PROFILE_DIR / ".env"

    def test_macos_expands_home_in_profile_dir(self, frozen, monkeypatch):
        frozen("darwin", MAC_EXE)
        monkeypatch.setenv("OMNIX_CONFIG_DIR", "~/omnix-profile")
        assert _frozen_env_path() == Path("~/omnix-profile").expanduser() / ".env"

    @pytest.mark.parametrize("platform", ["win32", "linux"])
    def test_windows_and_linux_keep_env_beside_executable(self, frozen, platform):
        frozen(platform, WIN_EXE)
        assert _frozen_env_path() == Path(WIN_EXE).parent / ".env"

    def test_save_on_macos_writes_to_profile_dir(self, frozen):
        frozen("darwin", MAC_EXE)
        written_path, text = _save({})
        assert written_path == PROFILE_DIR / ".env"
        assert "OVERLAY_HOTKEY=ctrl+alt+o" in text

    def test_first_macos_save_carries_over_legacy_env(self, frozen):
        frozen("darwin", MAC_EXE)
        legacy = "OMNIX_MASTER_PASSWORD=test-master-password\nOLLAMA_MODEL=mistral\n"
        written_path, text = _save({LEGACY_MAC_ENV: legacy})
        assert written_path == PROFILE_DIR / ".env"
        assert "OMNIX_MASTER_PASSWORD=test-master-password" in text
        assert "OLLAMA_MODEL=mistral" in text

    def test_macos_save_prefers_new_env_once_it_exists(self, frozen):
        frozen("darwin", MAC_EXE)
        written_path, text = _save(
            {
                PROFILE_DIR / ".env": "KEEP_ME=new\n",
                LEGACY_MAC_ENV: "STALE_KEY=old\n",
            }
        )
        assert "KEEP_ME=new" in text
        assert "STALE_KEY" not in text
