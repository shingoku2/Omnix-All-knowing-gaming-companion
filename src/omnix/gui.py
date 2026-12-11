"""
Omnix GUI Module
================

PyQt6 interface styled with the Omnix QSS theme. Pure native PyQt6 — no QWebEngineView.
Provides the main dashboard, chat panel, and in-game overlay window.
"""

from __future__ import annotations

import html
import logging
import os
import sys
from pathlib import Path
from typing import Dict, Optional

import psutil  # type: ignore[import-untyped]
from PyQt6.QtCore import QEvent, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from omnix.capabilities import detect_desktop_capabilities
from omnix.config import Config
from omnix.credential_store import CredentialStore
from omnix.game_profile import GameProfileStore
from omnix.keybind_manager import KeybindManager
from omnix.macro_manager import MacroManager
from omnix.providers_tab import FetchModelsThread
from omnix.session_recap_dialog import SessionRecapDialog
from omnix.settings_dialog import TabbedSettingsDialog
from omnix.setup_wizard import run_setup_wizard
from omnix.ui.design_system import OmnixDesignSystem, design_system
from omnix.ui.theme_manager import OmnixThemeManager

logger = logging.getLogger(__name__)


class AIWorkerThread(QThread):
    """Background worker that calls the AI assistant without blocking the UI."""

    finished = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, assistant, question: str, game_context: Optional[Dict] = None):
        super().__init__()
        self.assistant = assistant
        self.question = question
        self.game_context = game_context or {}

    def run(self) -> None:
        try:
            if self.isInterruptionRequested():
                return
            if self.assistant is None:
                response = "Omnix is standing by. Configure an AI provider to begin."
            else:
                response = self.assistant.ask_question(
                    self.question, game_context=self.game_context
                )
            if not self.isInterruptionRequested():
                self.finished.emit(response or "")
        except Exception as exc:
            logger.exception("AI worker failed")
            if not self.isInterruptionRequested():
                self.error.emit(str(exc))


class OverlayWindow(QWidget):
    """
    Frameless always-on-top in-game overlay — pure PyQt6, no WebEngine.
    Draggable, resizable, minimizable. Saves position/size to config.
    """

    def __init__(self, assistant, config: Config, ds: OmnixDesignSystem):
        super().__init__()
        self.assistant = assistant
        self.config = config
        self.design_system = ds
        self.ai_worker: Optional[AIWorkerThread] = None
        self._retired_workers: list[QThread] = []
        self._drag_pos = None
        self._minimized = bool(getattr(config, "overlay_minimized", False))
        self._saved_height = int(getattr(config, "overlay_height", 420))

        stay_on_top = bool(getattr(config, "overlay_stay_on_top", True))
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if stay_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setGeometry(
            int(getattr(config, "overlay_x", 100)),
            int(getattr(config, "overlay_y", 100)),
            int(getattr(config, "overlay_width", 420)),
            self._saved_height,
        )
        self.setStyleSheet(
            ds.generate_overlay_stylesheet(float(getattr(config, "overlay_opacity", 0.92)))
        )

        # Root layout
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Outer frame (gives the frosted-glass border look)
        self._frame = QFrame()
        self._frame.setObjectName("overlay-frame")
        frame_layout = QVBoxLayout(self._frame)
        frame_layout.setContentsMargins(10, 6, 10, 10)
        frame_layout.setSpacing(6)

        # Title bar
        title_bar = self._build_title_bar()
        frame_layout.addLayout(title_bar)

        # Chat display
        self.chat_display = QTextEdit()
        self.chat_display.setObjectName("chat-display")
        self.chat_display.setReadOnly(True)
        self.chat_display.setAcceptRichText(True)
        self.chat_display.setMinimumHeight(160)
        frame_layout.addWidget(self.chat_display, 1)

        # Input row
        input_row = QHBoxLayout()
        self.chat_input = QLineEdit()
        self.chat_input.setObjectName("chat-input")
        self.chat_input.setPlaceholderText("Ask OMNIX...")
        self.chat_input.setAccessibleName("Overlay question")
        self.chat_input.returnPressed.connect(self._on_send)
        input_row.addWidget(self.chat_input, 1)

        self.send_btn = QPushButton("▶")
        self.send_btn.setFixedWidth(36)
        self.send_btn.clicked.connect(self._on_send)
        input_row.addWidget(self.send_btn)

        frame_layout.addLayout(input_row)
        root.addWidget(self._frame)

        # Save timer (debounced position/size save)
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self._save_geometry)

        if self._minimized:
            self._apply_minimized_state()

    def _build_title_bar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)

        logo = QLabel("OMNIX //")
        logo.setObjectName("omnix-logo-subtitle")
        bar.addWidget(logo)
        bar.addStretch()

        self.min_btn = QPushButton("─")
        self.min_btn.setFixedSize(22, 22)
        self.min_btn.setToolTip("Minimize overlay")
        self.min_btn.clicked.connect(self.toggle_minimize)
        self.min_btn.setVisible(bool(getattr(self.config, "overlay_show_minimize", True)))
        bar.addWidget(self.min_btn)

        close_btn = QPushButton("✕")
        close_btn.setFixedSize(22, 22)
        close_btn.setToolTip("Hide overlay")
        close_btn.clicked.connect(self.hide)
        bar.addWidget(close_btn)

        return bar

    def toggle_minimize(self) -> None:
        self._minimized = not self._minimized
        self.config.overlay_minimized = self._minimized
        if self._minimized:
            self._saved_height = self.height()
            self._apply_minimized_state()
        else:
            self.chat_display.setVisible(True)
            self.chat_input.setVisible(True)
            self.send_btn.setVisible(True)
            self.setFixedHeight(self._saved_height)
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)

    def _apply_minimized_state(self) -> None:
        self.chat_display.setVisible(False)
        self.chat_input.setVisible(False)
        self.send_btn.setVisible(False)
        self.setFixedHeight(40)

    def _on_send(self) -> None:
        text = self.chat_input.text().strip()
        if not text or self.ai_worker is not None:
            return
        self.chat_input.clear()
        self._append_chat("YOU", text, is_user=True)
        self.ai_worker = AIWorkerThread(self.assistant, text)
        self.ai_worker.finished.connect(self._on_response)
        self.ai_worker.error.connect(self._on_error)
        self.ai_worker.start()

    def _finalize_worker(self) -> None:
        worker = self.ai_worker
        self.ai_worker = None
        if worker is not None:
            if worker.isRunning():
                worker.wait(2000)
            if worker.isRunning():
                self._retired_workers.append(worker)
        self._retired_workers = [w for w in self._retired_workers if w.isRunning()]

    def _on_response(self, response: str) -> None:
        self._append_chat("OMNIX", response, is_user=False)
        self._finalize_worker()

    def _on_error(self, msg: str) -> None:
        self._append_chat("OMNIX", f"[ERROR] {msg}", is_user=False)
        self._finalize_worker()

    def _append_chat(self, sender: str, text: str, is_user: bool) -> None:
        color = "#ec4899" if is_user else "#22d3ee"
        safe_sender = html.escape(sender)
        safe_text = html.escape(text).replace("\n", "<br/>")
        chat_html = (
            f'<p style="margin:2px 0;">'
            f'<span style="color:{color};font-size:8px;letter-spacing:2px;">{safe_sender}</span><br/>'
            f'<span style="color:#e5e7eb;font-size:11px;">{safe_text}</span>'
            f"</p>"
        )
        self.chat_display.append(chat_html)
        sb = self.chat_display.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    # Drag-to-move
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:
        if self._drag_pos and event.buttons() == Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            self._save_timer.start(400)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_pos = None

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self._save_timer.start(400)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._save_timer.start(400)

    def _save_geometry(self) -> None:
        try:
            self.config.overlay_x = self.x()
            self.config.overlay_y = self.y()
            self.config.overlay_width = self.width()
            self.config.overlay_height = self._saved_height if self._minimized else self.height()
            self.config.save()
        except Exception as e:
            logger.warning(f"Failed to save overlay geometry: {e}")

    def _cleanup_threads(self) -> None:
        if self._save_timer:
            self._save_timer.stop()
        workers = list(self._retired_workers)
        if self.ai_worker is not None:
            workers.append(self.ai_worker)
        # An interrupted worker emits neither ``finished`` nor ``error``, so
        # ``_finalize_worker`` never runs for it. Release the active slot here,
        # or a reopened overlay rejects every later message in ``_on_send``.
        self.ai_worker = None
        for worker in workers:
            if worker.isRunning():
                worker.requestInterruption()
                worker.wait(2000)
        # Keep references to workers that are still running so Qt never
        # destroys a live QThread.
        self._retired_workers = [w for w in workers if w.isRunning()]

    def event(self, event) -> bool:
        if event is not None and event.type() == QEvent.Type.DeferredDelete:
            self._cleanup_threads()
        return super().event(event)

    def closeEvent(self, event) -> None:
        self._cleanup_threads()
        self._save_geometry()
        super().closeEvent(event)


class MainWindow(QMainWindow):
    """
    Omnix main dashboard — pure PyQt6, no QWebEngineView.
    Layout: Header | [Chat Panel | Game Status | Stats/Settings] | Footer
    """

    def __init__(
        self,
        ai_assistant,
        config: Config,
        credential_store: CredentialStore,
        design_system: OmnixDesignSystem = design_system,
        game_detector=None,
    ):
        super().__init__()
        self.ai_assistant = ai_assistant
        self.config = config
        self.credential_store = credential_store
        self.design_system = design_system or OmnixDesignSystem()
        self.game_detector = game_detector
        initial_game = getattr(ai_assistant, "current_game", None)
        self.current_game: Optional[Dict] = initial_game if isinstance(initial_game, dict) else None
        self._missed_game_polls: int = 0
        self._game_clear_threshold: int = 3
        self.ai_worker: Optional[AIWorkerThread] = None
        self._retired_workers: list[QThread] = []
        self.model_fetch_thread: Optional[FetchModelsThread] = None
        self.game_timer: Optional[QTimer] = None
        self.capabilities = detect_desktop_capabilities()

        self.setWindowTitle("Omnix Gaming Companion")
        self.resize(1280, 800)
        self.setMinimumSize(960, 640)
        stylesheet_factory = getattr(self.design_system, "generate_complete_stylesheet", None)
        self.setStyleSheet(stylesheet_factory() if stylesheet_factory else "")

        self.keybind_manager = KeybindManager(self.capabilities)
        self.macro_manager = MacroManager()
        # Restore what Settings saved; otherwise the tabs fall back to
        # defaults/examples and the next "Save All" overwrites the user's data.
        self.keybind_manager.load_from_dict(getattr(config, "keybinds", None) or {})
        self.macro_manager.load_from_dict(getattr(config, "macros", None) or {})
        config_dir = getattr(config, "config_dir", None)
        self.profile_store = GameProfileStore(
            config_dir=Path(config_dir) if config_dir is not None else None
        )
        self.theme_manager = OmnixThemeManager(
            config_dir=str(config_dir) if config_dir is not None else None
        )
        self.settings_dialog: Optional[TabbedSettingsDialog] = None
        self.session_recap_dialog: Optional[SessionRecapDialog] = None

        # Build overlay (native PyQt6 — no WebEngine)
        self.overlay_window = OverlayWindow(ai_assistant, config, self.design_system)

        # Central widget container
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # ── Header ──────────────────────────────────────────────────────────
        header = self._build_header()
        root_layout.addLayout(header)

        # ── Body (3-column grid) ─────────────────────────────────────────────
        body = QHBoxLayout()
        body.setContentsMargins(12, 8, 12, 8)
        body.setSpacing(12)

        # Column 1 — Chat (flex: 3)
        self.chat_panel = self._build_chat_panel()
        body.addWidget(self.chat_panel, 3)

        # Column 2 — Game status + session (flex: 4)
        self.game_panel = self._build_game_panel()
        body.addWidget(self.game_panel, 4)

        # Column 3 — Stats + quick settings (flex: 3)
        right_column = QVBoxLayout()
        right_column.setSpacing(8)
        self.stats_panel = self._build_stats_panel()
        self.quick_settings_panel = self._build_quick_settings_panel()
        right_column.addWidget(self.stats_panel, 2)
        right_column.addWidget(self.quick_settings_panel, 3)
        right_wrapper = QWidget()
        right_wrapper.setLayout(right_column)
        body.addWidget(right_wrapper, 3)

        root_layout.addLayout(body, 1)

        # ── Footer ───────────────────────────────────────────────────────────
        footer = self._build_footer()
        root_layout.addLayout(footer)

        # Reflect any startup-detected game immediately instead of waiting for
        # the first 5-second detection poll.
        self._apply_game_ui(self.current_game)

        # ── Timers ───────────────────────────────────────────────────────────
        self.stats_timer = QTimer(self)
        self.stats_timer.timeout.connect(self._update_system_stats)
        self.stats_timer.start(1000)

        if self.game_detector:
            self._start_game_detection()

    # ── PANEL BUILDERS ────────────────────────────────────────────────────────

    def _build_header(self) -> QHBoxLayout:
        layout = QHBoxLayout()
        frame = QFrame()
        frame.setObjectName("top-bar")
        frame.setFixedHeight(54)
        frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        h = QHBoxLayout(frame)
        h.setContentsMargins(20, 0, 20, 0)

        logo = QLabel("OMNIX")
        logo.setObjectName("omnix-logo")
        h.addWidget(logo)

        sub = QLabel("// ALL-KNOWING GAMING COMPANION")
        sub.setObjectName("omnix-logo-subtitle")
        sub.setContentsMargins(10, 6, 0, 0)
        h.addWidget(sub)

        h.addStretch()

        self.game_status_label = QLabel("NO GAME DETECTED")
        self.game_status_label.setObjectName("top-bar-user")
        h.addWidget(self.game_status_label)

        layout.addWidget(frame)
        return layout

    def _build_chat_panel(self) -> QFrame:
        """Left column: chat history + input."""
        panel = QFrame()
        panel.setObjectName("hud-panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        title = QLabel("CHAT")
        title.setObjectName("panel-title")
        layout.addWidget(title)

        # Chat display
        self.chat_display = QTextEdit()
        self.chat_display.setObjectName("chat-display")
        self.chat_display.setReadOnly(True)
        self.chat_display.setAcceptRichText(True)
        layout.addWidget(self.chat_display, 1)

        # Input row
        input_row = QHBoxLayout()
        self.chat_input = QLineEdit()
        self.chat_input.setObjectName("chat-input")
        self.chat_input.setPlaceholderText("Ask OMNIX anything...")
        self.chat_input.setAccessibleName("Ask Omnix")
        self.chat_input.returnPressed.connect(self._on_send_clicked)
        input_row.addWidget(self.chat_input, 1)

        send_btn = QPushButton("SEND")
        send_btn.setObjectName("neon-button-primary")
        send_btn.setFixedWidth(72)
        send_btn.clicked.connect(self._on_send_clicked)
        input_row.addWidget(send_btn)

        layout.addLayout(input_row)
        return panel

    def _build_game_panel(self) -> QFrame:
        """Center column: detected game info + session."""
        panel = QFrame()
        panel.setObjectName("hud-panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        title = QLabel("GAME INTELLIGENCE")
        title.setObjectName("panel-title")
        layout.addWidget(title)

        self.game_name_label = QLabel("── STANDBY ──")
        self.game_name_label.setObjectName("game-name-label")
        self.game_name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.game_name_label)

        self.game_info_label = QLabel("Launch a game to begin session tracking.")
        self.game_info_label.setObjectName("game-info-label")
        self.game_info_label.setWordWrap(True)
        self.game_info_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.game_info_label)

        layout.addStretch()

        session_title = QLabel("SESSION")
        session_title.setObjectName("panel-title")
        layout.addWidget(session_title)

        self.session_label = QLabel("No active session.")
        self.session_label.setObjectName("game-info-label")
        self.session_label.setWordWrap(True)
        layout.addWidget(self.session_label)

        self.session_recap_btn = QPushButton("SESSION RECAP")
        self.session_recap_btn.setObjectName("neon-button-secondary")
        self.session_recap_btn.clicked.connect(self._open_session_recap)
        layout.addWidget(self.session_recap_btn)

        return panel

    def _build_stats_panel(self) -> QFrame:
        """Top-right: CPU / RAM live stats."""
        panel = QFrame()
        panel.setObjectName("hud-panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(6)

        title = QLabel("SYSTEM TELEMETRY")
        title.setObjectName("panel-title")
        layout.addWidget(title)

        self.cpu_label = QLabel("CPU: ---%")
        self.cpu_label.setObjectName("stat-value")
        layout.addWidget(self.cpu_label)

        self.ram_label = QLabel("RAM: ---%")
        self.ram_label.setObjectName("stat-value")
        layout.addWidget(self.ram_label)

        self.ai_status_label = QLabel("AI: IDLE")
        self.ai_status_label.setObjectName("stat-value")
        layout.addWidget(self.ai_status_label)

        return panel

    def _build_quick_settings_panel(self) -> QFrame:
        """Bottom-right: quick access settings."""
        panel = QFrame()
        panel.setObjectName("hud-panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        title = QLabel("QUICK SETTINGS")
        title.setObjectName("panel-title")
        layout.addWidget(title)

        model_label = QLabel("AI Model")
        model_label.setObjectName("stat-label")
        layout.addWidget(model_label)

        self.model_combo = QComboBox()
        self.model_combo.setObjectName("omnix-combo")
        self.model_combo.addItem(getattr(self.config, "ollama_model", "llama3"))
        self.model_combo.currentTextChanged.connect(self._on_model_changed)
        layout.addWidget(self.model_combo)
        self._refresh_model_list()

        layout.addStretch()

        macro_btn = QPushButton("MACRO MANAGER")
        macro_btn.setObjectName("neon-button-secondary")
        macro_btn.clicked.connect(self._open_macro_manager)
        layout.addWidget(macro_btn)

        knowledge_btn = QPushButton("KNOWLEDGE BASE")
        knowledge_btn.setObjectName("neon-button-secondary")
        knowledge_btn.clicked.connect(self._open_knowledge_manager)
        layout.addWidget(knowledge_btn)

        self.setup_wizard_btn = QPushButton("SETUP WIZARD")
        self.setup_wizard_btn.setObjectName("neon-button-secondary")
        self.setup_wizard_btn.clicked.connect(self._run_setup_wizard)
        layout.addWidget(self.setup_wizard_btn)

        if not self.capabilities.automation_available:
            automation_notice = QLabel(self.capabilities.reason)
            automation_notice.setObjectName("game-info-label")
            automation_notice.setWordWrap(True)
            automation_notice.setAccessibleName("Desktop automation unavailable")
            layout.addWidget(automation_notice)

        return panel

    def _build_footer(self) -> QHBoxLayout:
        footer = QHBoxLayout()
        footer.setContentsMargins(12, 6, 12, 10)
        footer.setSpacing(12)

        overlay_btn = QPushButton("TOGGLE OVERLAY")
        overlay_btn.setObjectName("neon-button-primary")
        overlay_btn.setMinimumHeight(44)
        overlay_btn.clicked.connect(self._toggle_overlay)
        footer.addWidget(overlay_btn, 1)

        settings_btn = QPushButton("SYSTEM SETTINGS")
        settings_btn.setObjectName("neon-button-secondary")
        settings_btn.setMinimumHeight(44)
        settings_btn.clicked.connect(self._open_settings)
        footer.addWidget(settings_btn, 1)

        return footer

    # ── SLOT HANDLERS ─────────────────────────────────────────────────────────

    def _on_send_clicked(self) -> None:
        text = self.chat_input.text().strip()
        if not text or self.ai_worker is not None:
            return
        self.chat_input.clear()
        self._append_chat("YOU", text, is_user=True)
        self.ai_status_label.setText("AI: THINKING...")
        game_context = self.current_game or {}
        self.ai_worker = AIWorkerThread(self.ai_assistant, text, game_context)
        self.ai_worker.finished.connect(self._handle_response)
        self.ai_worker.error.connect(self._handle_error)
        self.ai_worker.start()

    def _finalize_worker(self) -> None:
        worker = self.ai_worker
        self.ai_worker = None
        if worker is not None:
            if worker.isRunning():
                worker.wait(2000)
            if worker.isRunning():
                self._retired_workers.append(worker)
        self._retired_workers = [w for w in self._retired_workers if w.isRunning()]

    def _handle_response(self, response: str) -> None:
        self._append_chat("OMNIX", response, is_user=False)
        self.ai_status_label.setText("AI: IDLE")
        self._finalize_worker()

    def _handle_error(self, message: str) -> None:
        self._append_chat("OMNIX", f"[ERROR] {message}", is_user=False)
        self.ai_status_label.setText("AI: ERROR")
        self._finalize_worker()

    def _append_chat(self, sender: str, text: str, is_user: bool) -> None:
        color = "#ec4899" if is_user else "#22d3ee"
        safe_sender = html.escape(sender)
        safe_text = html.escape(text).replace("\n", "<br/>")
        chat_html = (
            f'<p style="margin:4px 0;">'
            f'<span style="color:{color};font-size:9px;letter-spacing:2px;'
            f'text-transform:uppercase;">{safe_sender}</span><br/>'
            f'<span style="color:#e5e7eb;font-size:12px;">{safe_text}</span>'
            f'</p><hr style="border:none;border-top:1px solid #1e293b;"/>'
        )
        self.chat_display.append(chat_html)
        sb = self.chat_display.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def _update_system_stats(self) -> None:
        try:
            cpu = psutil.cpu_percent()
            ram = psutil.virtual_memory().percent
            self.cpu_label.setText(f"CPU: {cpu:.1f}%")
            self.ram_label.setText(f"RAM: {ram:.1f}%")
        except Exception as e:
            logger.error(f"Stats update error: {e}")

    def _start_game_detection(self) -> None:
        self.game_timer = QTimer(self)
        self.game_timer.timeout.connect(self._check_game)
        self.game_timer.start(5000)

    def _resolve_game_profile_id(self, detected: Optional[Dict]) -> Optional[str]:
        """Resolve a detected game dict to its GameProfile ID for macro scoping."""
        if not detected:
            return None
        explicit_id = detected.get("profile_id") or detected.get("id")
        if explicit_id:
            return str(explicit_id)

        exe_name = detected.get("process_name") or os.path.basename(detected.get("exe") or "")
        if exe_name:
            profile = self.profile_store.get_profile_by_executable(exe_name)
            if profile and profile.id not in ("generic_game", "fallback"):
                return profile.id

        game_name = (detected.get("name") or "").strip().lower()
        if game_name:
            for profile in self.profile_store.list_profiles():
                if profile.display_name.strip().lower() == game_name:
                    return profile.id
        return None

    def _apply_game_ui(self, detected: Optional[Dict]) -> None:
        """Update dashboard game labels and keybind scope for ``detected``."""
        if detected:
            name = detected.get("name", "Unknown")
            self.game_status_label.setText(f"GAME: {name.upper()}")
            self.game_name_label.setText(name.upper())
            info = detected.get("description", "Game detected. Ask OMNIX for assistance.")
            self.game_info_label.setText(info)
            self.keybind_manager.set_active_game(self._resolve_game_profile_id(detected))
        else:
            self.game_status_label.setText("NO GAME DETECTED")
            self.game_name_label.setText("── STANDBY ──")
            self.game_info_label.setText("Launch a game to begin session tracking.")
            self.keybind_manager.set_active_game(None)

    def _check_game(self) -> None:
        try:
            if self.game_detector:
                prev_name = self.current_game.get("name") if self.current_game else None
                detected = self.game_detector.detect_running_game()
                new_name = detected.get("name") if detected else None

                if detected:
                    self._missed_game_polls = 0
                    self.current_game = detected
                    self._apply_game_ui(detected)
                else:
                    if self.current_game is not None:
                        self._missed_game_polls += 1
                        if self._missed_game_polls < self._game_clear_threshold:
                            # Ignore single/transient missed polls so a brief
                            # flicker does not wipe conversation history.
                            return
                    self._missed_game_polls = 0
                    self.current_game = None
                    self._apply_game_ui(None)

                if new_name != prev_name and self.ai_assistant is not None:
                    set_game = getattr(self.ai_assistant, "set_current_game", None)
                    if callable(set_game):
                        set_game(detected)
        except Exception as e:
            logger.error(f"Game detection error: {e}")

    def _toggle_overlay(self) -> None:
        if self.overlay_window.isVisible():
            self.overlay_window.hide()
        else:
            self.overlay_window.show()

    def _open_settings(self) -> None:
        self._open_settings_tab(0)

    def _open_settings_tab(self, index: int) -> None:
        if not self.settings_dialog:
            self.settings_dialog = TabbedSettingsDialog(
                self,
                self.config,
                self.keybind_manager,
                self.macro_manager,
                self.theme_manager,
            )
            self.settings_dialog.overlay_appearance_changed.connect(
                self._on_overlay_appearance_changed
            )
            self.settings_dialog.theme_changed.connect(self._on_theme_changed)
            self.settings_dialog.provider_config_changed.connect(self._on_provider_config_changed)
            self.settings_dialog.game_profiles_changed.connect(self._on_game_profiles_changed)
        self.settings_dialog.set_current_tab(index)
        self.settings_dialog.exec()

    def _on_game_profiles_changed(self) -> None:
        """Pick up profile edits from Settings so macro hotkey scoping stays current."""
        tab = getattr(self.settings_dialog, "game_profiles_tab", None)
        edited_store = getattr(tab, "store", None)
        if isinstance(edited_store, GameProfileStore):
            # Share the exact store Settings mutated; it may live in a
            # different directory than this window's own snapshot.
            self.profile_store = edited_store
        else:
            config_dir = getattr(self.config, "config_dir", None)
            self.profile_store = GameProfileStore(
                config_dir=Path(config_dir) if config_dir is not None else None
            )
        if self.current_game:
            self.keybind_manager.set_active_game(self._resolve_game_profile_id(self.current_game))

    def _on_overlay_appearance_changed(self, appearance: dict) -> None:
        if not self.overlay_window:
            return
        opacity = float(appearance.get("opacity", getattr(self.config, "overlay_opacity", 0.92)))
        self.overlay_window.setStyleSheet(self.theme_manager.get_overlay_stylesheet(opacity))
        if "show_minimize" in appearance and hasattr(self.overlay_window, "min_btn"):
            self.overlay_window.min_btn.setVisible(bool(appearance["show_minimize"]))
        if "stay_on_top" in appearance:
            was_visible = self.overlay_window.isVisible()
            flags = self.overlay_window.windowFlags()
            if appearance["stay_on_top"]:
                flags |= Qt.WindowType.WindowStaysOnTopHint
            else:
                flags &= ~Qt.WindowType.WindowStaysOnTopHint
            self.overlay_window.setWindowFlags(flags)
            if was_visible:
                self.overlay_window.show()

    def _on_theme_changed(self, _theme: dict) -> None:
        self.setStyleSheet(self.theme_manager.get_stylesheet())
        if self.overlay_window:
            opacity = float(getattr(self.config, "overlay_opacity", 0.92))
            self.overlay_window.setStyleSheet(self.theme_manager.get_overlay_stylesheet(opacity))

    def _on_provider_config_changed(self, _provider: str, _credentials: dict) -> None:
        model = getattr(self.config, "ollama_model", None)
        if model:
            self.model_combo.blockSignals(True)
            if self.model_combo.findText(model) < 0:
                self.model_combo.addItem(model)
            self.model_combo.setCurrentText(model)
            self.model_combo.blockSignals(False)
            self._sync_assistant_model(model)
        self._refresh_model_list()

    def _open_macro_manager(self) -> None:
        self._open_settings_tab(4)

    def _open_knowledge_manager(self) -> None:
        self._open_settings_tab(2)

    def _run_setup_wizard(self) -> None:
        if run_setup_wizard(self.config, parent=self):
            self._on_provider_config_changed("ollama", {})

    def _open_session_recap(self) -> None:
        # The assistant logs chat events under its active profile's ID.
        profile = getattr(self.ai_assistant, "current_profile", None)
        profile_id = getattr(profile, "id", None) or self._resolve_game_profile_id(
            self.current_game
        )
        game_name = (self.current_game or {}).get("name") or getattr(profile, "display_name", None)
        if self.session_recap_dialog is not None:
            self.session_recap_dialog.close()
            self.session_recap_dialog.deleteLater()
        self.session_recap_dialog = SessionRecapDialog(self, profile_id, game_name, self.config)
        self.session_recap_dialog.show()

    def _sync_assistant_model(self, model: str) -> None:
        if not model or self.ai_assistant is None:
            return
        if hasattr(self.ai_assistant, "current_model"):
            self.ai_assistant.current_model = model
        provider_inst = getattr(self.ai_assistant, "provider_instance", None)
        if provider_inst is not None and hasattr(provider_inst, "default_model"):
            provider_inst.default_model = model

    def _on_model_changed(self, model: str) -> None:
        if model:
            self.config.ollama_model = model
            self._sync_assistant_model(model)
            try:
                self.config.save()
            except Exception as e:
                logger.error(f"Failed to save model config: {e}")

    def _refresh_model_list(self) -> None:
        """Populate the Quick Settings model dropdown with installed Ollama models."""
        base_url = getattr(self.config, "ollama_host", None) or "http://localhost:11434"

        if self.model_fetch_thread and self.model_fetch_thread.isRunning():
            return

        self.model_fetch_thread = FetchModelsThread(base_url)
        self.model_fetch_thread.models_fetched.connect(self._on_models_fetched)
        self.model_fetch_thread.start()

    def _on_models_fetched(self, models: list) -> None:
        if not models:
            return
        current = self.model_combo.currentText() or getattr(self.config, "ollama_model", "")
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItems(models)
        if current and current in models:
            self.model_combo.setCurrentText(current)
        self.model_combo.blockSignals(False)

    def send_message_to_ai(self, text: str) -> None:
        """Public API — kept for backward compat."""
        self.chat_input.setText(text)
        self._on_send_clicked()

    def _cleanup_threads(self) -> None:
        if self.stats_timer:
            self.stats_timer.stop()
        if self.game_timer:
            self.game_timer.stop()
        if self.overlay_window:
            self.overlay_window._cleanup_threads()
        if self.settings_dialog:
            self.settings_dialog.cleanup_threads()
        if self.session_recap_dialog is not None:
            self.session_recap_dialog.close()
        if self.model_fetch_thread and self.model_fetch_thread.isRunning():
            self.model_fetch_thread.requestInterruption()
            if not self.model_fetch_thread.wait(5000):
                self.model_fetch_thread.terminate()
                self.model_fetch_thread.wait(1000)
        workers = list(self._retired_workers)
        if self.ai_worker is not None:
            workers.append(self.ai_worker)
        for worker in workers:
            if worker.isRunning():
                worker.requestInterruption()
                if not worker.wait(5000):
                    worker.terminate()
                    worker.wait(1000)
        self._retired_workers.clear()

    def event(self, event) -> bool:
        if event is not None and event.type() == QEvent.Type.DeferredDelete:
            self._cleanup_threads()
        return super().event(event)

    def closeEvent(self, event) -> None:
        if self.overlay_window:
            self.overlay_window.close()
        self._cleanup_threads()
        super().closeEvent(event)


def run_gui(
    ai_assistant,
    config: Config,
    credential_store: CredentialStore,
    ds: OmnixDesignSystem = design_system,
    game_detector=None,
) -> None:
    """Launch the Omnix GUI."""
    app_instance = QApplication.instance()
    if app_instance is None:
        app = QApplication(sys.argv)
    elif isinstance(app_instance, QApplication):
        app = app_instance
    else:
        raise RuntimeError("A non-GUI QCoreApplication is already running")

    # Set dark palette as fallback
    app.setStyle("Fusion")

    window = MainWindow(ai_assistant, config, credential_store, ds, game_detector)
    window.show()
    sys.exit(app.exec())


__all__ = [
    "AIWorkerThread",
    "OverlayWindow",
    "MainWindow",
    "run_gui",
]
