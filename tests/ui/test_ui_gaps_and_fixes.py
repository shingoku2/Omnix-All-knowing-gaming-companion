"""Headless UI tests covering theme manager, overlay modes, UI components, MainWindow, settings tabs, dialogs, and wizards."""

from __future__ import annotations

import functools
import json
import sys
import threading
import types
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QMessageBox

from omnix.appearance_tabs import AppAppearanceTab
from omnix.config import Config
from omnix.credential_store import CredentialStoreError
from omnix.game_profile import GameProfile, GameProfileStore
from omnix.game_profiles_tab import GameProfileDialog, GameProfilesTab
from omnix.gui import MainWindow, OverlayWindow
from omnix.keybind_manager import KeybindManager, MacroKeybind
from omnix.knowledge_pack import KnowledgePack
from omnix.knowledge_packs_tab import IngestionWorker, KnowledgePacksTab
from omnix.license_dialog import LicenseDialog
from omnix.macro_manager import MacroManager, MacroStep, MacroStepType
from omnix.overlay_modes import ModeTransitionHelper, OverlayModeConfig
from omnix.session_recap_dialog import SessionRecapDialog
from omnix.settings_dialog import TabbedSettingsDialog
from omnix.settings_tabs import KeybindEditDialog, MacrosTab, MacroStepDialog
from omnix.setup_wizard import FetchModelsThread as WizardFetchModelsThread
from omnix.setup_wizard import SetupWizard
from omnix.ui.components.avatar_display import OmnixAvatarDisplay
from omnix.ui.components.overlay import (
    OmnixOverlayChatWidget,
    OmnixOverlayPanel,
    OmnixOverlayStatus,
    OmnixOverlayTip,
)
from omnix.ui.design_system import OmnixDesignSystem
from omnix.ui.theme_manager import OmnixThemeManager


@pytest.mark.unit
class TestThemeManagerAndOverlayModes:
    def test_theme_manager_live_stylesheet_reset_persistence_and_callbacks(self, tmp_path):
        tm = OmnixThemeManager(config_dir=str(tmp_path))
        called = []
        cb = functools.partial(called.append, "changed")
        tm.add_update_callback(cb)

        tm.update_color("accent_primary", "#FF00AA")
        assert "#FF00AA" in tm.get_stylesheet()
        assert tm.is_customized("colors", "accent_primary")
        assert called == ["changed"]

        tm.save_theme()
        reloaded = OmnixThemeManager(config_dir=str(tmp_path))
        assert reloaded.tokens.colors.accent_primary == "#FF00AA"
        # Only the 1 modified token is marked customized, not all tokens
        assert reloaded._customized_tokens == {"colors.accent_primary"}
        assert "#FF00AA" in reloaded.get_stylesheet()

        # Export / import round-trip
        export_file = tmp_path / "exported.json"
        reloaded.export_theme(str(export_file))
        reloaded.reset_to_defaults()
        assert "#FF00AA" not in reloaded.get_stylesheet()
        assert reloaded._customized_tokens == set()

        reloaded.import_theme(str(export_file))
        assert reloaded.tokens.colors.accent_primary == "#FF00AA"

        tm.remove_update_callback(cb)
        tm.update_spacing("base", 16)
        assert len(called) == 1

    def test_theme_manager_v1_migration(self, tmp_path):
        (tmp_path / "theme.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "theme": {
                        "primary_color": "#112233",
                        "font_size": 13,
                        "spacing": 10,
                        "border_radius": 6,
                    },
                }
            ),
            encoding="utf-8",
        )
        tm = OmnixThemeManager(config_dir=str(tmp_path))
        assert tm.tokens.colors.accent_primary == "#112233"
        assert tm.tokens.typography.size_base == 13
        assert tm.tokens.spacing.base == 10
        assert tm.tokens.radius.base == 6

    def test_overlay_modes_and_transitions(self):
        assert OverlayModeConfig.is_valid_mode("compact")
        assert OverlayModeConfig.is_valid_mode("full")
        assert not OverlayModeConfig.is_valid_mode("invalid")
        assert set(OverlayModeConfig.list_modes()) == {"compact", "full"}
        assert OverlayModeConfig.get_display_name("compact") == "Compact"
        assert OverlayModeConfig.should_show_conversation_history("full") is True
        assert OverlayModeConfig.should_show_conversation_history("compact") is False
        assert OverlayModeConfig.should_show_model_selector("full") is True
        assert OverlayModeConfig.should_show_provider_selector("full") is True
        assert OverlayModeConfig.get_input_rows("compact") == 1
        assert OverlayModeConfig.get_history_rows("full") == 15
        assert OverlayModeConfig.get_icon("compact")

        assert ModeTransitionHelper.calculate_new_size(500, 120, "compact", "full") == (900, 700)
        assert ModeTransitionHelper.calculate_new_size(900, 700, "full", "compact") == (500, 120)
        assert ModeTransitionHelper.calculate_new_size(100, 50, "compact", "compact") == (300, 80)
        assert ModeTransitionHelper.should_preserve_position("compact", "full") is True
        assert "compact" in ModeTransitionHelper.get_transition_message("full", "compact").lower()
        assert "full" in ModeTransitionHelper.get_transition_message("compact", "full").lower()


@pytest.mark.ui
class TestUIComponentsFixes:
    def test_overlay_panel_opacity_clamp_and_qss_format(self, qtbot):
        panel_hi = OmnixOverlayPanel(opacity=2.5)
        qtbot.addWidget(panel_hi)
        assert panel_hi.opacity == 1.0
        assert "#ff0F0F1A" in panel_hi.styleSheet()

        panel_lo = OmnixOverlayPanel(opacity=-0.5)
        qtbot.addWidget(panel_lo)
        assert panel_lo.opacity == 0.0
        assert "#000F0F1A" in panel_lo.styleSheet()

        # Design system also clamps opacity
        ds = OmnixDesignSystem()
        assert "#ff0A0C14" in ds.generate_overlay_stylesheet(3.0)
        assert "#000A0C14" in ds.generate_overlay_stylesheet(-1.0)

    def test_overlay_chat_escapes_html_and_tip_status_widgets(self, qtbot):
        chat = OmnixOverlayChatWidget()
        qtbot.addWidget(chat)
        chat.add_message("<b>User</b>", "<script>alert(1)</script>")
        rendered = chat.chat_display.toPlainText()
        assert "<b>User</b>" in rendered
        assert "<script>alert(1)</script>" in rendered

        tip = OmnixOverlayTip(message="Low HP", duration=100, tip_type="warning")
        qtbot.addWidget(tip)
        tip.set_message("Use potion")
        assert tip.message_label.text() == "Use potion"

        status = OmnixOverlayStatus()
        qtbot.addWidget(status)
        status.set_status("Macro Active", "success")
        assert status.status_text.text() == "Macro Active"

    def test_avatar_display_thinking_restores_active_status(self, qtbot):
        avatar = OmnixAvatarDisplay()
        qtbot.addWidget(avatar)
        avatar.set_game_context("Elden Ring")
        assert avatar.status_label.text() == "Active"
        avatar.set_thinking(True)
        assert avatar.status_label.text() == "Thinking..."
        avatar.set_thinking(False)
        assert avatar.status_label.text() == "Active"
        avatar.set_game_context(None)
        assert avatar.status_label.text() == "Ready"


@pytest.mark.ui
class TestMainWindowAndOverlayFixes:
    def test_overlay_minimize_hides_send_btn_and_preserves_saved_height(self, qtbot, tmp_path):
        cfg = Config(require_keys=False, config_dir=str(tmp_path))
        cfg.overlay_height = 420
        overlay = OverlayWindow(None, cfg, OmnixDesignSystem())
        qtbot.addWidget(overlay)

        overlay.toggle_minimize()
        assert overlay._minimized is True
        assert overlay.send_btn.isHidden() is True
        overlay._save_geometry()
        assert cfg.overlay_height == 420  # Must NOT overwrite with 40

        overlay.toggle_minimize()
        assert overlay._minimized is False
        assert overlay.send_btn.isHidden() is False

    def test_overlay_close_during_request_does_not_block_later_messages(self, qtbot, tmp_path):
        import threading

        cfg = Config(require_keys=False, config_dir=str(tmp_path))
        release = threading.Event()
        assistant = MagicMock()
        assistant.ask_question.side_effect = lambda *a, **k: release.wait(5) and "late"
        overlay = OverlayWindow(assistant, cfg, OmnixDesignSystem())
        qtbot.addWidget(overlay)

        overlay.chat_input.setText("first")
        overlay._on_send()
        first_worker = overlay.ai_worker
        assert first_worker is not None

        # Close mid-request: the interrupted worker emits no signal.
        overlay.close()
        assert overlay.ai_worker is None
        release.set()
        assert first_worker.wait(5000)

        # Reopened overlay must accept and answer a new message.
        assistant.ask_question.side_effect = None
        assistant.ask_question.return_value = "second answer"
        overlay.show()
        overlay.chat_input.setText("second")
        overlay._on_send()
        assert overlay.ai_worker is not None
        qtbot.waitUntil(lambda: overlay.ai_worker is None, timeout=5000)
        assert "second answer" in overlay.chat_display.toPlainText()
        overlay.close()

    def test_main_window_propagates_game_and_model_and_stops_game_timer(
        self, qtbot, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(MainWindow, "_refresh_model_list", lambda self: None)
        cfg = Config(require_keys=False, config_dir=str(tmp_path))
        assistant = MagicMock()
        assistant.current_model = "llama3"
        assistant.provider_instance = SimpleNamespace(default_model="llama3")

        detector = MagicMock()
        detector.detect_running_game.return_value = {"name": "Elden Ring", "exe": "eldenring.exe"}

        window = MainWindow(assistant, cfg, object(), OmnixDesignSystem(), detector)
        qtbot.addWidget(window)

        window._check_game()
        assistant.set_current_game.assert_called_once_with(
            {"name": "Elden Ring", "exe": "eldenring.exe"}
        )

        # Same game on second poll does NOT call set_current_game again
        window._check_game()
        assert assistant.set_current_game.call_count == 1

        # Model change syncs assistant & provider default_model
        window._on_model_changed("mistral")
        assert cfg.ollama_model == "mistral"
        assert assistant.current_model == "mistral"
        assert assistant.provider_instance.default_model == "mistral"

        # Closing stops timers cleanly
        assert window.game_timer is not None and window.game_timer.isActive()
        window.close()
        assert not window.game_timer.isActive()
        assert not window.stats_timer.isActive()

    def test_main_window_preserves_startup_game_debounces_flicker_and_unifies_overlay_theme(
        self, qtbot, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(MainWindow, "_refresh_model_list", lambda self: None)
        cfg = Config(require_keys=False, config_dir=str(tmp_path))
        elden = {
            "name": "Elden Ring",
            "exe": "/games/eldenring.exe",
            "process_name": "eldenring.exe",
        }

        assistant = MagicMock()
        assistant.current_game = elden

        detector = MagicMock()
        detector.detect_running_game.return_value = elden

        window = MainWindow(assistant, cfg, object(), OmnixDesignSystem(), detector)
        qtbot.addWidget(window)

        # Startup game is reflected in UI labels immediately (before first poll)
        # and resolved to its GameProfile ID for macro scoping.
        assert window.game_status_label.text() == "GAME: ELDEN RING"
        assert window.game_name_label.text() == "ELDEN RING"
        assert window.keybind_manager.active_game_profile_id == "elden_ring"

        # First poll sees the same startup game -> must NOT wipe chat via set_current_game
        window._check_game()
        assistant.set_current_game.assert_not_called()

        # Single missed poll -> transient flicker ignored, game & chat preserved
        detector.detect_running_game.return_value = None
        window._check_game()
        assert window.current_game == elden
        assistant.set_current_game.assert_not_called()

        # Game returns on next poll -> missed counter resets, still no set_current_game
        detector.detect_running_game.return_value = elden
        window._check_game()
        assistant.set_current_game.assert_not_called()

        # Consecutive missed polls reaching threshold clear the game once
        detector.detect_running_game.return_value = None
        for _ in range(window._game_clear_threshold):
            window._check_game()
        assert window.current_game is None
        assistant.set_current_game.assert_called_once_with(None)

        # Theme save and overlay appearance save use the same stylesheet source
        window.theme_manager.update_color("accent_primary", "#FF00AA")
        cfg.overlay_opacity = 0.8
        window._on_theme_changed({})
        theme_qss = window.overlay_window.styleSheet()
        window._on_overlay_appearance_changed({"opacity": 0.8})
        appearance_qss = window.overlay_window.styleSheet()
        assert appearance_qss == theme_qss
        assert "#FF00AA" in appearance_qss

        window.close()

    def test_main_window_refreshes_profile_store_after_settings_profile_change(
        self, qtbot, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(MainWindow, "_refresh_model_list", lambda self: None)
        cfg = Config(require_keys=False, config_dir=str(tmp_path))
        custom_game = {
            "name": "My Indie Game",
            "exe": "/games/myindie.exe",
            "process_name": "myindie.exe",
        }
        assistant = MagicMock()
        assistant.current_game = custom_game
        detector = MagicMock()
        detector.detect_running_game.return_value = custom_game

        window = MainWindow(assistant, cfg, object(), OmnixDesignSystem(), detector)
        qtbot.addWidget(window)
        assert window.keybind_manager.active_game_profile_id is None

        # Settings mutates its own store (a different instance/dir than the window's).
        settings_store = GameProfileStore(config_dir=tmp_path / "settings_store")
        assert settings_store.create_profile(
            GameProfile(
                id="my_indie",
                display_name="My Indie Game",
                exe_names=["myindie.exe"],
                system_prompt="Help with My Indie Game.",
            )
        )
        window.settings_dialog = SimpleNamespace(
            game_profiles_tab=SimpleNamespace(store=settings_store)
        )

        window._on_game_profiles_changed()

        assert window.profile_store is settings_store
        assert window.keybind_manager.active_game_profile_id == "my_indie"
        window.settings_dialog = None
        window.close()


@pytest.mark.ui
class TestSettingsTabsAndDialogsFixes:
    def test_macros_tab_no_double_population_and_step_dialog_key_down_up(self, qtbot):
        mgr = MacroManager()
        tab = MacrosTab(mgr)
        qtbot.addWidget(tab)
        assert tab.macros_list.count() == len(mgr.get_all_macros())

        # MacroStepDialog supports KEY_DOWN and KEY_UP
        for step_type in (MacroStepType.KEY_DOWN.value, MacroStepType.KEY_UP.value):
            dlg = MacroStepDialog(MacroStep(type=step_type, key="shift"))
            qtbot.addWidget(dlg)
            dlg.save_step()
            saved = dlg.get_step()
            assert saved is not None
            assert saved.type == step_type
            assert saved.key == "shift"

    def test_keybind_edit_dialog_supports_macro_underscore_prefix(self, qtbot):
        km = KeybindManager(SimpleNamespace(global_hotkeys=False))
        mm = MacroManager()
        macro = mm.create_macro("Heal", "Drink flask")
        existing = MacroKeybind(
            macro_id=macro.id,
            keys="ctrl+h",
            description="Heal",
            enabled=False,
            system_wide=False,
            game_profile_id="elden_ring",
        )
        km.register_macro_keybind(existing, lambda: None)
        stored_kb = km.get_keybind(f"macro_{macro.id}")
        assert stored_kb is not None
        dlg = KeybindEditDialog(stored_kb, km, mm)
        qtbot.addWidget(dlg)
        dlg.keys_input.setText("ctrl+shift+h")
        dlg.save_keybind()
        assert dlg.is_macro_action() is True
        updated = dlg.get_macro_keybind()
        assert updated is not None
        assert updated.macro_id == macro.id
        assert updated.enabled is False
        assert updated.system_wide is False
        assert updated.game_profile_id == "elden_ring"

    def test_app_appearance_restore_defaults_clears_nested_layouts(
        self, qtbot, tmp_path, monkeypatch
    ):
        tm = OmnixThemeManager(config_dir=str(tmp_path))
        tab = AppAppearanceTab(tm)
        qtbot.addWidget(tab)
        before_count = tab.main_layout.count()

        monkeypatch.setattr(
            QMessageBox, "question", staticmethod(lambda *a, **kw: QMessageBox.StandardButton.Yes)
        )
        monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **kw: None))

        tab.restore_defaults()
        assert tab.main_layout.count() == before_count

        tab.close()
        assert tab.on_theme_updated not in tm._update_callbacks

    def test_settings_dialog_saves_overlay_flags_and_emits_provider_once(
        self, qtbot, tmp_path, monkeypatch
    ):
        from omnix import providers_tab

        monkeypatch.setattr(providers_tab.ProvidersTab, "refresh_models", lambda self: None)
        monkeypatch.setattr(Config, "save_to_env", staticmethod(lambda **kw: None))
        monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **kw: None))

        cfg = Config(require_keys=False, config_dir=str(tmp_path))
        km = KeybindManager(SimpleNamespace(global_hotkeys=False))
        mm = MacroManager()
        tm = OmnixThemeManager(config_dir=str(tmp_path))

        dlg = TabbedSettingsDialog(None, cfg, km, mm, tm)
        qtbot.addWidget(dlg)
        dlg.set_current_tab(1)
        assert dlg.tab_widget.currentIndex() == 1

        dlg.overlay_appearance_tab.stay_on_top_check.setChecked(False)
        dlg.overlay_appearance_tab.edge_snapping_check.setChecked(False)
        dlg.overlay_appearance_tab.show_minimize_check.setChecked(False)

        emitted = []
        dlg.provider_config_changed.connect(lambda p, c: emitted.append(p))
        dlg.save_all_settings()

        assert len(emitted) == 1
        assert cfg.overlay_stay_on_top is False
        assert cfg.overlay_edge_snapping is False
        assert cfg.overlay_show_minimize is False

    def test_providers_tab_retains_blocked_fetch_worker_until_finished(
        self, qtbot, tmp_path, monkeypatch
    ):
        import threading

        from PyQt6.QtCore import QThread, pyqtSignal

        from omnix import providers_tab

        release = threading.Event()

        class BlockingFetch(QThread):
            models_fetched = pyqtSignal(list)
            fetch_failed = pyqtSignal(str)

            def run(self):
                # Simulates client.list() ignoring requestInterruption()
                release.wait(5)
                self.models_fetched.emit(["stale-model"])

        monkeypatch.setattr(providers_tab.ProvidersTab, "refresh_models", lambda self: None)
        cfg = Config(require_keys=False, config_dir=str(tmp_path))
        tab = providers_tab.ProvidersTab(cfg)
        qtbot.addWidget(tab)

        stale = []
        old = BlockingFetch()
        old.models_fetched.connect(lambda models: stale.append(models))
        tab.fetch_thread = old
        old.start()

        tab._stop_or_retire(old, timeout_ms=50)
        assert old.isRunning()
        assert old in tab._retired_threads

        # The caller may now replace fetch_thread; the retired worker stays referenced
        tab.fetch_thread = None
        release.set()
        qtbot.waitUntil(lambda: old not in tab._retired_threads, timeout=5000)
        assert old.isFinished()
        # Stale results from the superseded worker were disconnected
        assert stale == []

        # A worker that finishes promptly is never retired
        release.set()
        quick = BlockingFetch()
        quick.start()
        tab._stop_or_retire(quick, timeout_ms=2000)
        assert quick.isFinished()
        assert tab._retired_threads == []
        tab.cleanup_threads()

    def test_setup_wizard_fetch_models_supports_pydantic_models(self, qtbot, monkeypatch):
        fake_client = MagicMock()
        fake_client.list.return_value = SimpleNamespace(
            models=[SimpleNamespace(model="llama3:8b"), SimpleNamespace(model="mistral:latest")]
        )
        monkeypatch.setitem(
            sys.modules,
            "ollama",
            types.SimpleNamespace(Client=lambda host, timeout: fake_client),
        )
        thread = WizardFetchModelsThread("http://localhost:11434")
        fetched = []
        thread.models_fetched.connect(fetched.append)
        thread.run()
        assert fetched == [["llama3:8b", "mistral:latest"]]

        wizard = SetupWizard()
        qtbot.addWidget(wizard)
        wizard.next_page()
        assert wizard.pages.currentIndex() == 1
        wizard.previous_page()
        assert wizard.pages.currentIndex() == 0

    def test_game_profile_dialog_sanitizes_id_and_tab_uses_profile_id(
        self, qtbot, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(GameProfileDialog, "refresh_models", lambda self: None)
        dlg = GameProfileDialog()
        qtbot.addWidget(dlg)
        dlg.name_input.setText("Counter-Strike 2!!")
        dlg.prompt_input.setText("CS2 tactical coach")
        profile = dlg.get_profile()
        assert profile is not None
        assert profile.id == "counter_strike_2"

        store = GameProfileStore(config_dir=str(tmp_path))
        monkeypatch.setattr("omnix.game_profiles_tab.get_profile_store", lambda: store)
        tab = GameProfilesTab()
        qtbot.addWidget(tab)
        assert tab.table.rowCount() >= 1
        tab.table.selectRow(0)
        selected = tab._get_selected_profile()
        assert selected is not None

    def test_knowledge_packs_tab_hidden_column_and_empty_source_ingestion(
        self, qtbot, tmp_path, monkeypatch
    ):
        tab = KnowledgePacksTab()
        qtbot.addWidget(tab)
        assert tab.table.isColumnHidden(5) is True

        # IngestionWorker with 0 sources still saves and calls index.add_pack
        empty_pack = KnowledgePack(
            id="empty1", name="Empty", description="", game_profile_id="g1", sources=[]
        )
        fake_index = MagicMock()
        fake_index.knowledge_store.save_pack.return_value = True
        worker = IngestionWorker(empty_pack, fake_index)
        results = []
        worker.finished.connect(lambda ok, msg: results.append((ok, msg)))
        worker.run()
        fake_index.knowledge_store.save_pack.assert_called_once_with(empty_pack)
        fake_index.add_pack.assert_called_once_with(empty_pack)
        assert results == [(True, "No sources to ingest")]

    def test_knowledge_packs_tab_busy_ingestion_preserves_index(self, qtbot, monkeypatch):
        from PyQt6.QtWidgets import QDialog, QTableWidgetItem

        from omnix import knowledge_packs_tab as kpt_mod

        tab = KnowledgePacksTab()
        qtbot.addWidget(tab)
        tab.index = MagicMock()
        tab.store = MagicMock()
        tab.profile_store = MagicMock()
        tab.profile_store.list_profiles.return_value = []

        pack = KnowledgePack(
            id="p1", name="Pack 1", description="", game_profile_id="g1", sources=[]
        )
        updated_pack = KnowledgePack(
            id="p1", name="Pack 1", description="", game_profile_id="g2", sources=[]
        )
        tab.store.load_pack.return_value = pack
        tab.table.setRowCount(1)
        tab.table.setItem(0, 5, QTableWidgetItem("p1"))
        tab.table.selectRow(0)

        # Simulate an active ingestion worker
        busy_worker = MagicMock()
        busy_worker.isRunning.return_value = True
        tab.ingestion_worker = busy_worker

        info_mock = MagicMock()
        monkeypatch.setattr(QMessageBox, "information", info_mock)

        # reindex_pack must not remove the pack from the index while busy
        tab.reindex_pack()
        tab.index.remove_pack.assert_not_called()
        assert info_mock.call_count == 1

        # edit_pack with a game_profile_id change must also preserve the index while busy
        fake_dialog = MagicMock()
        fake_dialog.exec.return_value = QDialog.DialogCode.Accepted
        fake_dialog.get_pack.return_value = updated_pack
        monkeypatch.setattr(kpt_mod, "KnowledgePackDialog", lambda *a, **kw: fake_dialog)

        tab.edit_pack()
        fake_dialog.exec.assert_not_called()
        tab.index.remove_pack.assert_not_called()
        tab.store.save_pack.assert_not_called()
        assert info_mock.call_count == 2

        # Clear mock worker so closeEvent doesn't try to wait on it
        tab.ingestion_worker = None

    def test_session_recap_dialog_routes_progress_error_to_progress_text(
        self, qtbot, tmp_path, monkeypatch
    ):
        cfg = Config(require_keys=False, config_dir=str(tmp_path))
        dlg = SessionRecapDialog(game_profile_id=None, game_name="Elden Ring", config=cfg)
        qtbot.addWidget(dlg)

        dlg.session_text.setPlainText("Session OK")
        dlg.on_progress_error("Backend offline")
        assert dlg.session_text.toPlainText() == "Session OK"
        assert "Backend offline" in dlg.progress_text.toPlainText()

    def test_license_dialog_handles_empty_key_and_unwritable_vault(self, qtbot, monkeypatch):
        monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **kw: None))
        store = MagicMock()
        store.set_credential.side_effect = CredentialStoreError("read-only")
        validator = MagicMock()
        validator.credential_store = store
        validator.validate.return_value = (True, "Valid")

        dlg = LicenseDialog(validator)
        qtbot.addWidget(dlg)

        # Empty key rejected without calling validator
        dlg._on_activate()
        assert "enter a license key" in dlg.status_label.text().lower()
        validator.validate.assert_not_called()

        # Valid key with unwritable vault does not raise
        dlg.key_input.setText("KEY-VALID-1234")
        dlg._on_activate()
        validator.validate.assert_called_once_with("KEY-VALID-1234")
        assert dlg.result() == dlg.DialogCode.Accepted
