"""
Omnix - Main Application Entry Point
"""

import atexit
import logging
import os
import sys
import traceback
from pathlib import Path

from omnix.security import redact_url
from omnix.utils import cleanup_logging, setup_logging

log_file_path = setup_logging()
logger = logging.getLogger(__name__)

atexit.register(cleanup_logging)


def global_exception_handler(exc_type, exc_value, exc_traceback):
    """Catch and log all unhandled exceptions."""
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_traceback)
        return

    logger.critical("=" * 70)
    logger.critical("UNHANDLED EXCEPTION CAUGHT!")
    logger.critical("=" * 70)
    logger.critical("Exception Type: %s", exc_type.__name__)
    logger.critical("Exception Value: %s", exc_value)
    logger.critical("Traceback:")
    for line in traceback.format_exception(exc_type, exc_value, exc_traceback):
        logger.critical(line.rstrip())

    # Flush logs immediately to ensure everything is written
    for handler in logging.getLogger().handlers:
        handler.flush()

    print("\n" + "=" * 70)
    print("💥 UNHANDLED EXCEPTION!")
    print("=" * 70)
    print(f"Type: {exc_type.__name__}")
    print(f"Message: {exc_value}")
    print("\nFull traceback:")
    print("".join(traceback.format_exception(exc_type, exc_value, exc_traceback)))
    print("=" * 70)
    print(f"\n📝 Full error log saved to: {log_file_path}")
    print()


sys.excepthook = global_exception_handler

# Printed before the GUI starts. Keep every line true of the shipped app: there
# is no system tray, and no global hotkey listener is started at runtime.
STARTUP_TIPS = (
    "Use the TOGGLE OVERLAY button to show or hide the in-game overlay",
    "The app checks for a running game every few seconds",
    "Ask questions about the game in the chat",
    "Change the Ollama host or model in System Settings",
)

CONFIG_ERROR_HELP = (
    "Omnix needs Ollama installed and running (https://ollama.com/download)\n"
    "with at least one model pulled, for example: ollama pull llama3\n"
    "Set the Ollama host and model in the first-run setup wizard or in\n"
    "System Settings. Settings are saved to config.json in the Omnix data\n"
    "folder; no .env file is needed."
)


def _pause_for_exit() -> None:
    """Wait for Enter only when running attached to an interactive terminal."""
    try:
        if sys.stdin is not None and sys.stdin.isatty():
            input("Press Enter to exit...")
    except (EOFError, OSError, RuntimeError, ValueError):
        pass


def main():
    """Main application entry point with improved error handling."""

    print("=" * 60)
    print("🎮 Omnix")
    print("=" * 60)
    print(f"📝 Logging to: {log_file_path}")
    print()

    from omnix.ai_assistant import AIAssistant
    from omnix.config import Config
    from omnix.game_detector import GameDetector
    from omnix.gui import run_gui
    from omnix.ui.design_system import design_system

    try:
        logger.info("Step 1: Loading configuration...")
        print("Loading configuration...")

        from omnix.migrations import migrate_user_data

        config_dir = Path(
            os.getenv("OMNIX_CONFIG_DIR") or str(Path.home() / ".gaming_ai_assistant")
        ).expanduser()
        migration = migrate_user_data(config_dir)
        if migration.changed:
            logger.info(
                "User profile upgraded from schema %s to %s (backup: %s)",
                migration.previous_version,
                migration.current_version,
                migration.backup_dir or "not required",
            )

        config = Config(require_keys=False, config_dir=str(config_dir))

        # First run: let the wizard pick the Ollama host/model before the AI
        # assistant is built from them. run_gui() reuses this QApplication.
        from omnix.setup_wizard import run_setup_wizard, should_show_setup_wizard

        if should_show_setup_wizard(config):
            from PyQt6.QtWidgets import QApplication

            if QApplication.instance() is None:
                _wizard_app = QApplication(sys.argv)  # noqa: F841 - kept alive for run_gui
            logger.info("First run detected - showing setup wizard")
            run_setup_wizard(config)

        logger.info("Configuration loaded")
        logger.info("  AI Provider: %s", config.ai_provider)
        logger.info("  Check interval: %s", config.check_interval)
        logger.info("  Ollama host: %s", redact_url(config.ollama_host))
        logger.info("  Configuration complete: %s", config.is_configured())

        print("[OK] Configuration loaded")
        print(f"  AI Provider: {config.ai_provider}")
        print(f"  Ollama host: {redact_url(config.ollama_host)}")
        if not config.is_configured():
            print("  ⚠️  Ollama host not set - configure it in System Settings")
        print()

        credential_store = config.credential_store
        session_tokens = config.session_tokens.get(config.ai_provider, {})

        if session_tokens:
            logger.info("Loaded session tokens for provider %s", config.ai_provider)
        else:
            logger.info("No session tokens found for provider %s", config.ai_provider)

        logger.info("Step 2: Initializing game detector...")
        print("Initializing game detector...")

        game_detector = GameDetector()

        logger.info("Game detector initialized")
        logger.info("  Known games: %s", len(game_detector.common_games))

        print("[OK] Game detector ready")
        print(f"  Known games: {len(game_detector.common_games)}")
        print()

        ai_assistant = None
        if config.has_provider_key() or session_tokens:
            logger.info("Step 3: Initializing AI assistant...")
            print("Initializing AI assistant...")

            ai_assistant = AIAssistant(
                provider=config.ai_provider,
                config=config,
                session_tokens=session_tokens,
            )

            logger.info("AI assistant initialized")
            logger.info("  Provider: %s", ai_assistant.provider)

            print("[OK] AI assistant ready")
            print()
        else:
            logger.info("Step 3: Skipping AI assistant initialization (no credentials)")
            print("[INFO] AI assistant will be initialized after you configure Ollama")
            print()

        logger.info("Step 4: Scanning for running games...")
        print("Scanning for running games...")

        game = game_detector.detect_running_game()
        if game:
            if ai_assistant is not None:
                ai_assistant.set_current_game(game)
            logger.info(
                "Detected game: %s (PID: %s)",
                game.get("name"),
                game.get("pid", "unknown"),
            )
            print(f"[OK] Detected game: {game['name']}")
        else:
            logger.info("No game currently running")
            print("  No game currently running")
        print()

        logger.info("=" * 70)
        logger.info("All initialization complete - Starting GUI...")
        logger.info("=" * 70)

        print("=" * 60)
        print("Starting GUI...")
        print("=" * 60)
        print()
        print("Tips:")
        for tip in STARTUP_TIPS:
            print(f"  • {tip}")
        print()

        logger.info("Calling run_gui()...")
        run_gui(ai_assistant, config, credential_store, design_system, game_detector)
        logger.info("GUI exited normally")

    except ValueError as e:
        logger.error("Configuration error: %s", e, exc_info=True)
        # Flush logs immediately
        for handler in logging.getLogger().handlers:
            handler.flush()
        print(f"\n❌ Configuration Error: {e}")
        print()
        print(CONFIG_ERROR_HELP)
        print()
        print(f"Check the log file for details: {log_file_path}")
        print()
        _pause_for_exit()
        sys.exit(1)

    except ImportError as e:
        logger.error("Import error: %s", e, exc_info=True)
        # Flush logs immediately
        for handler in logging.getLogger().handlers:
            handler.flush()
        print(f"\n❌ Import Error: {e}")
        print("\nThis usually means a required library is missing.")
        print(f"Check the log file for details: {log_file_path}")
        print()
        _pause_for_exit()
        sys.exit(1)

    except KeyboardInterrupt:
        logger.info("User interrupted (Ctrl+C)")
        print("\n\n👋 Shutting down...")
        sys.exit(0)

    except Exception as e:
        logger.error("Unexpected error: %s", e, exc_info=True)
        # Flush logs immediately
        for handler in logging.getLogger().handlers:
            handler.flush()
        print(f"\n❌ Unexpected Error: {e}")
        print()
        print("Full error details:")
        traceback.print_exc()
        print()
        print(f"📝 Full log saved to: {log_file_path}")
        print()
        _pause_for_exit()
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        logger.error("Fatal error in main: %s", e, exc_info=True)
        # Flush logs immediately
        for handler in logging.getLogger().handlers:
            handler.flush()
        print(f"\n💥 FATAL ERROR: {e}")
        print(f"📝 Check log file: {log_file_path}")
        _pause_for_exit()
        sys.exit(1)
