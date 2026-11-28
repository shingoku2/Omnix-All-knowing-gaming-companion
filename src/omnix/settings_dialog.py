"""
Settings Dialog Module
Comprehensive tabbed settings dialog for the Gaming AI Assistant
"""

import logging
from typing import Dict, Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
)

from omnix.appearance_tabs import AppAppearanceTab, OverlayAppearanceTab
from omnix.game_profiles_tab import GameProfilesTab
from omnix.keybind_manager import KeybindManager
from omnix.knowledge_packs_tab import KnowledgePacksTab
from omnix.macro_manager import MacroManager
from omnix.providers_tab import ProvidersTab
from omnix.settings_tabs import KeybindingsTab, MacrosTab
from omnix.ui.theme_manager import OmnixThemeManager, get_theme_manager

logger = logging.getLogger(__name__)


class TabbedSettingsDialog(QDialog):
    """
    Comprehensive settings dialog with tabs for:
    - General (AI provider, API keys, sessions)
    - Keybindings
    - Macros
    - App Appearance
    - Overlay Appearance
    """

    # Signals
    settings_saved = pyqtSignal(dict)  # Emits all settings as dict
    keybinds_changed = pyqtSignal(dict)
    macros_changed = pyqtSignal(dict)
    theme_changed = pyqtSignal(dict)
    overlay_appearance_changed = pyqtSignal(dict)
    provider_config_changed = pyqtSignal(str, dict)  # default_provider, credentials
    game_profiles_changed = pyqtSignal()  # Emitted when game profiles are modified

    def __init__(
        self,
        parent,
        config,
        keybind_manager: KeybindManager,
        macro_manager: MacroManager,
        theme_manager: OmnixThemeManager,
        # Keep reference to original SettingsDialog for General tab
        original_settings_widget=None,
    ):
        super().__init__(parent)
        self.config = config
        self.keybind_manager = keybind_manager
        self.macro_manager = macro_manager
        self.theme_manager = theme_manager  # Now OmnixThemeManager
        self.original_settings_widget = original_settings_widget

        # Get the new theme manager for appearance tabs
        self.omnix_theme_manager = theme_manager

        self.init_ui()

    def init_ui(self):
        """Initialize the tabbed settings dialog UI"""
        self.setWindowTitle("Settings")
        self.setMinimumSize(800, 600)
        self.setModal(True)

        layout = QVBoxLayout()

        # Title
        title = QLabel("⚙️ Application Settings")
        title.setStyleSheet("""
            QLabel {
                color: #14b8a6;
                font-size: 18pt;
                font-weight: bold;
                padding: 15px;
            }
        """)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)

        # Tab widget
        self.tab_widget = QTabWidget()

        # Add tabs
        self.add_tabs()

        layout.addWidget(self.tab_widget)

        # Bottom buttons
        button_layout = QHBoxLayout()

        self.save_button = QPushButton("Save All Settings")
        self.save_button.setStyleSheet("""
            QPushButton {
                background-color: #14b8a6;
                color: white;
                border: none;
                border-radius: 5px;
                padding: 10px 20px;
                font-size: 12pt;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #0f9688;
            }
            QPushButton:pressed {
                background-color: #0d7a6f;
            }
        """)
        self.save_button.clicked.connect(self.save_all_settings)
        button_layout.addWidget(self.save_button)

        cancel_button = QPushButton("Cancel")
        cancel_button.setStyleSheet("""
            QPushButton {
                background-color: #6b7280;
                color: white;
                border: none;
                border-radius: 5px;
                padding: 10px 20px;
                font-size: 12pt;
            }
            QPushButton:hover {
                background-color: #4b5563;
            }
        """)
        cancel_button.clicked.connect(self.reject)
        button_layout.addWidget(cancel_button)

        button_layout.addStretch()
        layout.addLayout(button_layout)

        self.setLayout(layout)

        # Apply theme styling
        self.apply_dialog_theme()

    def add_tabs(self):
        """Add all tabs to the tab widget"""
        # AI Providers tab (most important, so it goes first)
        self.providers_tab = ProvidersTab(self.config)
        self.providers_tab.provider_config_changed.connect(self.on_provider_config_changed)
        self.tab_widget.addTab(self.providers_tab, "🔑 AI Providers")

        # Game Profiles tab
        self.game_profiles_tab = GameProfilesTab(
            ollama_host=getattr(self.config, "ollama_host", None)
        )
        self.game_profiles_tab.profile_changed.connect(self.on_game_profiles_changed)
        self.tab_widget.addTab(self.game_profiles_tab, "🎮 Game Profiles")

        # Knowledge Packs tab
        self.knowledge_packs_tab = KnowledgePacksTab(self)
        self.knowledge_packs_tab.packs_changed.connect(self.on_packs_changed)
        self.tab_widget.addTab(self.knowledge_packs_tab, "📚 Knowledge Packs")

        # Keybindings tab
        self.keybindings_tab = KeybindingsTab(self.keybind_manager, self.macro_manager)
        self.keybindings_tab.keybinds_changed.connect(self.on_keybinds_changed)
        self.tab_widget.addTab(self.keybindings_tab, "⌨️ Keybindings")

        # Macros tab
        self.macros_tab = MacrosTab(self.macro_manager)
        self.macros_tab.macros_changed.connect(self.on_macros_changed)
        self.tab_widget.addTab(self.macros_tab, "⚡ Macros")

        # App Appearance tab (uses new design system)
        self.app_appearance_tab = AppAppearanceTab(self.omnix_theme_manager)
        self.app_appearance_tab.theme_changed.connect(self.on_theme_changed)
        self.tab_widget.addTab(self.app_appearance_tab, "🎨 App Appearance")

        # Overlay Appearance tab (uses new design system)
        self.overlay_appearance_tab = OverlayAppearanceTab(self.omnix_theme_manager, self.config)
        self.overlay_appearance_tab.overlay_appearance_changed.connect(
            self.on_overlay_appearance_changed
        )
        self.tab_widget.addTab(self.overlay_appearance_tab, "🪟 Overlay Appearance")

    def set_current_tab(self, tab_index: int):
        """Set the current tab by index"""
        if 0 <= tab_index < self.tab_widget.count():
            self.tab_widget.setCurrentIndex(tab_index)
            logger.info(f"Switched to tab {tab_index}")
        else:
            logger.warning(f"Invalid tab index: {tab_index} (max: {self.tab_widget.count() - 1})")

    def on_keybinds_changed(self, keybinds_dict: dict):
        """Handle keybinds changed"""
        logger.info(f"Keybinds changed: {len(keybinds_dict)} keybinds")
        self.keybinds_changed.emit(keybinds_dict)

    def on_macros_changed(self, macros_dict: dict):
        """Handle macros changed"""
        logger.info(f"Macros changed: {len(macros_dict)} macros")
        self.macros_changed.emit(macros_dict)

    def on_theme_changed(self):
        """Handle theme changed (from new design system)"""
        logger.info("Theme changed (from new design system)")
        # Emit empty dict for backward compatibility
        self.theme_changed.emit({})

    def on_overlay_appearance_changed(self, appearance_dict: dict):
        """Handle overlay appearance changed"""
        logger.info("Overlay appearance changed")
        self.overlay_appearance_changed.emit(appearance_dict)

    def on_provider_config_changed(self, default_provider: str, credentials: dict):
        """Handle provider configuration changed"""
        logger.info(f"Provider config changed: {default_provider}, {len(credentials)} credentials")
        self.provider_config_changed.emit(default_provider, credentials)

    def on_game_profiles_changed(self):
        """Handle game profiles changed"""
        logger.info("Game profiles changed")
        self.game_profiles_changed.emit()

    def on_packs_changed(self):
        """Handle knowledge packs being updated"""
        logger.info("Knowledge packs changed")

    def on_config_changed(self, config_dict: dict):
        """Handle general configuration changes"""
        logger.info(f"Configuration changed: {config_dict}")

    def save_all_settings(self):
        """Save all settings from all tabs"""
        try:
            # Get all settings
            keybinds = self.keybindings_tab.get_keybinds()
            macros = self.macros_tab.get_macros()

            # Theme is now managed by OmnixThemeManager and saves itself
            self.omnix_theme_manager.save_theme()
            theme: Dict[str, object] = {}  # Empty dict for backward compatibility

            overlay_appearance = self.overlay_appearance_tab.get_overlay_settings()
            self.config.overlay_opacity = overlay_appearance["opacity"]
            self.config.overlay_stay_on_top = overlay_appearance["stay_on_top"]
            self.config.overlay_edge_snapping = overlay_appearance["edge_snapping"]
            self.config.overlay_show_minimize = overlay_appearance["show_minimize"]

            # Save provider configuration (emits provider_config_changed via ProvidersTab)
            self.providers_tab.blockSignals(True)
            try:
                provider_saved = self.providers_tab.save_provider_config()
            finally:
                self.providers_tab.blockSignals(False)
            if not provider_saved:
                # If provider config save failed, don't proceed
                return

            # Get provider config
            default_provider, credentials = self.providers_tab.get_provider_config()

            # Save to config
            self.config.save_keybinds(keybinds)
            self.config.save_macros(macros)
            # Theme is saved via omnix_theme_manager above

            # Save provider to .env
            if default_provider:
                from omnix.config import Config

                Config.save_to_env(
                    provider=default_provider,
                    session_tokens=self.config.session_tokens,
                    overlay_hotkey=self.config.overlay_hotkey,
                    check_interval=self.config.check_interval,
                    overlay_x=self.config.overlay_x,
                    overlay_y=self.config.overlay_y,
                    overlay_width=self.config.overlay_width,
                    overlay_height=self.config.overlay_height,
                    overlay_minimized=self.config.overlay_minimized,
                    overlay_opacity=self.config.overlay_opacity,
                )
                # Update the config object in memory so changes take effect immediately
                self.config.ai_provider = default_provider

            # config.json overrides .env on load, so it must match too.
            if not self.config.save():
                raise OSError("could not write config.json; see the log for details")

            # Emit signals
            self.keybinds_changed.emit(keybinds)
            self.macros_changed.emit(macros)
            self.theme_changed.emit(theme)
            self.overlay_appearance_changed.emit(overlay_appearance)
            self.provider_config_changed.emit(default_provider, credentials)

            # Emit comprehensive settings saved signal
            all_settings = {
                "keybinds": keybinds,
                "macros": macros,
                "theme": theme,
                "overlay_appearance": overlay_appearance,
                "default_provider": default_provider,
                "credentials": credentials,
            }
            self.settings_saved.emit(all_settings)

            logger.info("All settings saved successfully")

            QMessageBox.information(
                self,
                "Settings Saved",
                "All settings have been saved successfully!\n\n"
                "Some changes may require restarting the application to take full effect.",
            )

            self.accept()

        except Exception as e:
            logger.error(f"Error saving settings: {e}", exc_info=True)
            QMessageBox.critical(self, "Save Error", f"Failed to save settings:\n{str(e)}")

    def cleanup_threads(self):
        """Clean up background threads owned by child tabs."""
        if hasattr(self, "providers_tab") and hasattr(self.providers_tab, "cleanup_threads"):
            self.providers_tab.cleanup_threads()
        if hasattr(self, "knowledge_packs_tab") and hasattr(
            self.knowledge_packs_tab, "cleanup_threads"
        ):
            self.knowledge_packs_tab.cleanup_threads()

    def done(self, result: int) -> None:
        self.cleanup_threads()
        super().done(result)

    def closeEvent(self, event) -> None:
        self.cleanup_threads()
        super().closeEvent(event)

    def apply_dialog_theme(self):
        """Apply theme styling to the dialog"""
        # Get current theme tokens
        colors = self.omnix_theme_manager.tokens.colors

        # Apply dark theme by default
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {colors.bg_primary};
                color: {colors.text_primary};
            }}
            QLabel {{
                color: {colors.text_primary};
            }}
            QTabWidget::pane {{
                border: 2px solid {colors.bg_secondary};
                border-radius: 5px;
                background: {colors.bg_primary};
            }}
            QTabBar::tab {{
                background: {colors.bg_secondary};
                color: {colors.text_primary};
                border: 2px solid {colors.bg_secondary};
                border-bottom: none;
                border-top-left-radius: 5px;
                border-top-right-radius: 5px;
                padding: 10px 20px;
                margin-right: 2px;
                font-size: 11pt;
                font-weight: bold;
            }}
            QTabBar::tab:selected {{
                background: {colors.accent_primary};
                color: white;
            }}
            QTabBar::tab:hover {{
                background: {colors.accent_primary};
                opacity: 0.8;
            }}
        """)
