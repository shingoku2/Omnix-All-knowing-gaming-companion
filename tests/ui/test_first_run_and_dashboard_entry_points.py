"""First-run setup wizard and its Quick Settings entry point (EDW-43).

The startup tests drive the real ``omnix.__main__.main()`` against a fresh
``OMNIX_CONFIG_DIR``; only the slow/system-touching collaborators (game
detection, AI assistant, the GUI event loop) and the wizard's modal ``exec``
are replaced.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QDialog

import omnix.ai_assistant as ai_mod
import omnix.ai_router as ai_router_mod
import omnix.game_detector as gd_mod
import omnix.gui as gui_mod
from omnix.config import Config
from omnix.gui import MainWindow
from omnix.setup_wizard import SetupWizard
from omnix.ui.design_system import OmnixDesignSystem

WIZARD_RESULT = {"ollama_host": "http://gpu-box:11434", "ollama_model": "mistral"}


def _finish_exec(shown):
    def fake_exec(self):
        shown.append(self)
        self.setup_complete.emit("ollama", dict(WIZARD_RESULT))
        return QDialog.DialogCode.Accepted

    return fake_exec


def _cancel_exec(shown):
    def fake_exec(self):
        shown.append(self)
        return QDialog.DialogCode.Rejected

    return fake_exec


@pytest.fixture
def startup(tmp_path, monkeypatch, qapp):
    """Run main() against ``tmp_path/profile`` and report what it started."""
    import omnix.__main__ as main_mod

    profile_dir = tmp_path / "profile"
    monkeypatch.delenv("OMNIX_SKIP_SETUP_WIZARD", raising=False)
    monkeypatch.setenv("OMNIX_CONFIG_DIR", str(profile_dir))
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    for key in ("OLLAMA_HOST", "OLLAMA_BASE_URL", "OLLAMA_MODEL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(main_mod, "_pause_for_exit", lambda: None)

    detector = MagicMock()
    detector.common_games = {}
    detector.detect_running_game.return_value = None
    monkeypatch.setattr(gd_mod, "GameDetector", lambda: detector)

    assistant_configs = []
    monkeypatch.setattr(
        ai_mod, "AIAssistant", lambda **kw: assistant_configs.append(kw["config"]) or MagicMock()
    )

    gui_configs = []
    monkeypatch.setattr(gui_mod, "run_gui", lambda _ai, cfg, *a, **kw: gui_configs.append(cfg))

    def run():
        gui_configs.clear()
        assistant_configs.clear()
        main_mod.main()
        assert len(gui_configs) == 1, "main window must still start"
        return SimpleNamespace(config=gui_configs[0], assistant_config=assistant_configs[0])

    return SimpleNamespace(run=run, profile_dir=profile_dir)


def _saved(profile_dir):
    return json.loads((profile_dir / "config.json").read_text(encoding="utf-8"))


@pytest.mark.ui
class TestFirstRunSetupWizard:
    def test_first_run_shows_wizard_applies_settings_and_persists_flag(self, startup, monkeypatch):
        shown = []
        monkeypatch.setattr(SetupWizard, "exec", _finish_exec(shown))

        result = startup.run()

        assert len(shown) == 1
        assert result.config.ollama_host == WIZARD_RESULT["ollama_host"]
        assert result.config.ollama_model == WIZARD_RESULT["ollama_model"]
        assert result.config.setup_completed is True
        # The AI assistant is built after the wizard, from the chosen values.
        assert result.assistant_config.ollama_host == WIZARD_RESULT["ollama_host"]
        saved = _saved(startup.profile_dir)
        assert saved["setup_completed"] is True
        assert saved["ollama_host"] == WIZARD_RESULT["ollama_host"]
        assert saved["ollama_model"] == WIZARD_RESULT["ollama_model"]

        # Second launch: the flag sticks and the settings reload from disk.
        result = startup.run()
        assert len(shown) == 1
        assert result.config.ollama_host == WIZARD_RESULT["ollama_host"]
        assert result.config.ollama_model == WIZARD_RESULT["ollama_model"]

    def test_cancelling_wizard_still_opens_app_and_does_not_reopen(self, startup, monkeypatch):
        shown = []
        monkeypatch.setattr(SetupWizard, "exec", _cancel_exec(shown))

        result = startup.run()

        assert len(shown) == 1
        assert result.config.ollama_host == "http://localhost:11434"
        assert _saved(startup.profile_dir)["setup_completed"] is True

        startup.run()
        assert len(shown) == 1

    @pytest.mark.parametrize(
        "name, content",
        [
            # Written by Config.save() before the flag existed.
            ("config.json", {"settings_version": 1, "ollama_model": "phi3"}),
            # Legacy, unstamped config.json from an older release.
            ("config.json", {"ai_provider": "ollama", "ollama_model": "phi3"}),
            # A profile that only ever saved keybinds.
            ("keybinds.json", {}),
        ],
    )
    def test_existing_profile_without_flag_skips_wizard(self, startup, monkeypatch, name, content):
        startup.profile_dir.mkdir(parents=True)
        (startup.profile_dir / name).write_text(json.dumps(content), encoding="utf-8")
        shown = []
        monkeypatch.setattr(SetupWizard, "exec", _finish_exec(shown))

        result = startup.run()

        assert shown == []
        assert result.config.setup_completed is True
        assert result.config.ollama_host == "http://localhost:11434"

    def test_skip_env_var_suppresses_wizard(self, startup, monkeypatch):
        monkeypatch.setenv("OMNIX_SKIP_SETUP_WIZARD", "1")
        shown = []
        monkeypatch.setattr(SetupWizard, "exec", _finish_exec(shown))

        result = startup.run()

        assert shown == []
        assert result.config.setup_completed is False


def _client_host(provider) -> str:
    """The host the provider's underlying ollama.Client actually talks to."""
    return str(provider.client._client.base_url)


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    """A dashboard around a real AIAssistant and a fresh global AI router."""
    monkeypatch.setattr(MainWindow, "_refresh_model_list", lambda self: None)
    monkeypatch.setattr(ai_router_mod, "_router", None)
    for key in ("OLLAMA_HOST", "OLLAMA_BASE_URL", "OLLAMA_MODEL", "AI_PROVIDER"):
        monkeypatch.delenv(key, raising=False)
    cfg = Config(require_keys=False, config_dir=str(tmp_path))
    assistant = ai_mod.AIAssistant(config=cfg)
    win = MainWindow(assistant, cfg, object(), OmnixDesignSystem(), None)
    qtbot.addWidget(win)
    yield win
    win.close()


@pytest.mark.ui
class TestStartupConsoleText:
    """EDW-44: startup output must not advertise features the app lacks."""

    def test_startup_tips_do_not_mention_tray_or_unwired_hotkey(
        self, startup, monkeypatch, capsys, caplog
    ):
        monkeypatch.setenv("OMNIX_SKIP_SETUP_WIZARD", "1")
        # A host with embedded credentials must not reach stdout or the log.
        monkeypatch.setenv("OLLAMA_HOST", "http://user:s3cr3t@gpu-box:11434")

        with caplog.at_level(logging.DEBUG):
            startup.run()

        out = capsys.readouterr().out
        logged = "\n".join(record.getMessage() for record in caplog.records)
        assert "Tips:" in out
        assert "TOGGLE OVERLAY" in out
        assert "Configuration loaded" in logged
        for text in (out, logged):
            assert "system tray" not in text.lower()
            # No global hotkey listener is started, so don't promise one.
            assert "ctrl+shift+g" not in text.lower()
            assert "hotkey" not in text.lower()
            assert "s3cr3t" not in text
        assert "Ollama host: http://***@gpu-box:11434" in out
        assert "Ollama host: http://***@gpu-box:11434" in logged

    def test_wizard_finish_logs_redacted_host(self, caplog):
        wizard = MagicMock(ollama_host="http://user:s3cr3t@gpu-box:11434", ollama_model="llama3")

        with caplog.at_level(logging.INFO, logger="omnix.setup_wizard"):
            SetupWizard.finish_setup(wizard)

        logged = "\n".join(record.getMessage() for record in caplog.records)
        assert "host=http://***@gpu-box:11434" in logged
        assert "s3cr3t" not in logged
        # The real host (with credentials) is still handed to the caller.
        wizard.setup_complete.emit.assert_called_once_with(
            "ollama",
            {"ollama_host": "http://user:s3cr3t@gpu-box:11434", "ollama_model": "llama3"},
        )

    def test_config_error_points_to_wizard_and_settings_not_env_file(
        self, startup, monkeypatch, capsys
    ):
        monkeypatch.setenv("OMNIX_SKIP_SETUP_WIZARD", "1")

        def bad_detector():
            raise ValueError("bad setting")

        monkeypatch.setattr(gd_mod, "GameDetector", bad_detector)

        with pytest.raises(SystemExit):
            startup.run()

        out = capsys.readouterr().out
        assert "Configuration Error: bad setting" in out
        assert "same folder as the .exe" not in out
        assert "Edit .env" not in out
        assert "setup wizard" in out
        assert "System Settings" in out
        assert "ollama.com/download" in out


@pytest.mark.ui
class TestDashboardEntryPoints:
    def test_setup_wizard_button_reruns_wizard_and_updates_model(self, qtbot, window, monkeypatch):
        shown = []
        monkeypatch.setattr(SetupWizard, "exec", _finish_exec(shown))

        window.setup_wizard_btn.click()

        assert len(shown) == 1
        # Pre-filled from the current config, not the wizard's hard-coded defaults.
        assert shown[0].host_input.text() == "http://localhost:11434"
        assert window.config.ollama_host == WIZARD_RESULT["ollama_host"]
        assert window.config.ollama_model == WIZARD_RESULT["ollama_model"]
        assert window.model_combo.currentText() == WIZARD_RESULT["ollama_model"]
        assert window.ai_assistant.current_model == WIZARD_RESULT["ollama_model"]
        assert _saved(Path(window.config.config_dir))["setup_completed"] is True

    def test_rerunning_wizard_with_new_host_rebuilds_assistant_and_router_clients(
        self, qtbot, window, monkeypatch
    ):
        assistant = window.ai_assistant
        old_provider = assistant.provider_instance
        old_router_provider = ai_router_mod.get_router().get_provider()
        assert _client_host(old_provider).startswith("http://localhost:11434")
        assert _client_host(old_router_provider).startswith("http://localhost:11434")
        monkeypatch.setattr(SetupWizard, "exec", _finish_exec([]))

        window.setup_wizard_btn.click()

        new_host = WIZARD_RESULT["ollama_host"]
        provider = assistant.provider_instance
        assert provider is not old_provider
        assert provider.base_url == new_host
        assert _client_host(provider).startswith(new_host)
        assert provider.default_model == WIZARD_RESULT["ollama_model"]

        router_provider = ai_router_mod.get_router().get_provider()
        assert router_provider is not old_router_provider
        assert assistant.router.get_provider() is router_provider
        assert _client_host(router_provider).startswith(new_host)
        assert router_provider.default_model == WIZARD_RESULT["ollama_model"]
