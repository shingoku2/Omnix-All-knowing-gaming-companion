"""Where frozen builds keep .env.

The macOS build is an Omnix.app bundle whose executable folder is often
read-only, so it must keep .env in the per-user config directory. Windows
and Linux keep .env beside the executable.
"""

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from omnix import config as config_module
from omnix.config import Config, _frozen_env_path

CONFIG_DIR = Path("/home/player/.gaming_ai_assistant")
MAC_EXE = "/Applications/Omnix.app/Contents/MacOS/Omnix"
WIN_EXE = "C:/Users/player/AppData/Local/Programs/Omnix/Omnix.exe"


def _frozen_sys(platform: str, executable: str):
    patcher = patch.object(config_module, "sys")
    mock_sys = patcher.start()
    mock_sys.frozen = True
    mock_sys.platform = platform
    mock_sys.executable = executable
    return patcher


@pytest.mark.unit
class TestFrozenEnvPath:
    def test_macos_uses_config_dir_not_app_bundle(self):
        patcher = _frozen_sys("darwin", MAC_EXE)
        try:
            with patch.object(config_module, "CONFIG_DIR", CONFIG_DIR):
                path = _frozen_env_path()
        finally:
            patcher.stop()
        assert path == CONFIG_DIR / ".env"
        assert "Omnix.app" not in str(path)

    @pytest.mark.parametrize("platform", ["win32", "linux"])
    def test_windows_and_linux_keep_env_beside_executable(self, platform):
        patcher = _frozen_sys(platform, WIN_EXE)
        try:
            with patch.object(config_module, "CONFIG_DIR", CONFIG_DIR):
                path = _frozen_env_path()
        finally:
            patcher.stop()
        assert path == Path(WIN_EXE).parent / ".env"

    def test_save_to_env_on_macos_writes_to_config_dir(self):
        patcher = _frozen_sys("darwin", MAC_EXE)
        try:
            with (
                patch.object(config_module, "CONFIG_DIR", CONFIG_DIR),
                patch.object(Path, "exists", return_value=False),
                patch.object(config_module, "_atomic_write_text") as write,
                patch.object(config_module, "ensure_private_file"),
            ):
                saved = Config.save_to_env(overlay_hotkey="ctrl+alt+o")
        finally:
            patcher.stop()
        written_path, text = write.call_args.args
        assert written_path == CONFIG_DIR / ".env"
        assert saved == CONFIG_DIR / ".env"
        assert "OVERLAY_HOTKEY=ctrl+alt+o" in text
