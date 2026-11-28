"""
Macro Runner Module
Executes macros with keyboard/mouse input simulation
Cross-platform support with anti-cheat awareness
"""

import logging
import secrets
import threading
import time
from enum import Enum
from typing import Callable, Optional

from omnix.capabilities import DesktopCapabilities, detect_desktop_capabilities
from omnix.config import DEFAULT_MAX_MACRO_REPEAT
from omnix.macro_manager import Macro, MacroManager, MacroStep, MacroStepType

logger = logging.getLogger(__name__)

# Try to import input simulation library
try:
    from pynput import keyboard, mouse  # type: ignore[import-untyped]
    from pynput.keyboard import Controller as KeyboardController  # type: ignore[import-untyped]
    from pynput.keyboard import Key, KeyCode

    PYNPUT_AVAILABLE = True
except ImportError:
    PYNPUT_AVAILABLE = False
    logger.warning("pynput not available - macro execution will be limited")
    mouse = None
    keyboard = None
    Key = None
    KeyCode = None
    KeyboardController = None


class MacroExecutionState(Enum):
    """States of macro execution"""

    IDLE = "idle"
    RUNNING = "running"
    PAUSED = "paused"
    STOPPED = "stopped"
    COMPLETED = "completed"
    ERROR = "error"


class MacroRunner:
    """
    Executes macros with keyboard/mouse input simulation
    Runs in background thread to keep UI responsive
    """

    def __init__(
        self,
        enabled: bool = True,
        macro_manager: Optional[MacroManager] = None,
        config=None,
        capabilities: Optional[DesktopCapabilities] = None,
    ):
        """
        Initialize the macro runner

        Args:
            enabled: Whether macros are enabled (respects anti-cheat awareness)
            macro_manager: The MacroManager instance with UI action handlers
            config: Configuration object with timeout settings
        """
        self.enabled = enabled
        self.macro_manager = macro_manager
        self.config = config
        self.capabilities = capabilities or detect_desktop_capabilities()
        self.state = MacroExecutionState.IDLE
        self.current_macro: Optional[Macro] = None
        self.execution_thread: Optional[threading.Thread] = None

        # Callbacks
        self.on_step_executed: Optional[Callable] = None
        self.on_macro_finished: Optional[Callable] = None
        self.on_error: Optional[Callable] = None

        # Input controllers (created lazily to allow tests to mock imports)
        self.keyboard_controller = None
        self.mouse_controller = None

        # Keys pressed by KEY_DOWN steps and not yet released; released on any
        # exit (stop, timeout, error) so a macro can't leave a key stuck down.
        self._held_keys: list = []

        logger.info(
            f"MacroRunner initialized (enabled={enabled}, macro_manager={'present' if macro_manager else 'None'})"
        )

    def execute_macro(self, macro: Macro) -> bool:
        """
        Execute a macro in background thread

        Args:
            macro: Macro to execute

        Returns:
            True if execution started successfully
        """
        if not self.enabled:
            logger.warning("Macro execution is disabled")
            return False

        if not self.capabilities.automation_available:
            message = self.capabilities.reason or "Desktop automation is unavailable."
            logger.warning(message)
            if self.on_error:
                self.on_error(message)
            return False

        # Lazy attempt to import controllers so tests can patch 'pynput' imports even when
        # the library isn't installed in the environment.
        if self.keyboard_controller is None or self.mouse_controller is None:
            try:
                from pynput import mouse as pynput_mouse
                from pynput.keyboard import Controller as KeyboardController

                self.keyboard_controller = KeyboardController()
                self.mouse_controller = pynput_mouse.Controller()
            except Exception:
                logger.debug("pynput controllers unavailable at runtime; input simulation disabled")

        if self.state in (MacroExecutionState.RUNNING, MacroExecutionState.PAUSED):
            logger.warning("Macro already executing or paused")
            return False

        # Validate repeat count against configured maximum (global or per-macro)
        max_repeat = DEFAULT_MAX_MACRO_REPEAT  # Default safety limit
        if self.config and hasattr(self.config, "max_macro_repeat"):
            max_repeat = self.config.max_macro_repeat
        if macro.max_repeat is not None:
            max_repeat = macro.max_repeat

        if macro.repeat > max_repeat:
            error_msg = (
                f"Macro repeat count ({macro.repeat}) exceeds maximum allowed ({max_repeat})"
            )
            logger.error(error_msg)
            if self.on_error:
                self.on_error(error_msg)
            return False

        # Validate macro
        is_valid, errors = self._validate_macro(macro)
        if not is_valid:
            error_msg = "; ".join(errors)
            logger.error(f"Macro validation failed: {error_msg}")
            if self.on_error:
                self.on_error(f"Macro validation failed: {error_msg}")
            return False

        self.current_macro = macro
        self.state = MacroExecutionState.RUNNING

        # If macro is very short (no delays and single repeat), execute synchronously
        try:
            total_ms = macro.get_total_duration() if hasattr(macro, "get_total_duration") else 0
        except Exception as e:
            logger.warning(f"get_total_duration failed: {e}, assuming 0")
            total_ms = 0

        if total_ms <= 50 and macro.repeat <= 1:
            # Execute inline to make unit tests deterministic for tiny macros
            try:
                self._execute_macro_thread()
            finally:
                logger.info(f"Executed macro synchronously: {macro.name}")
            return True

        # Otherwise start execution in background thread
        self.execution_thread = threading.Thread(target=self._execute_macro_thread, daemon=True)
        self.execution_thread.start()

        logger.info(f"Started executing macro: {macro.name}")
        return True

    def is_running(self) -> bool:
        """Return True if a macro is currently running."""
        return self.state == MacroExecutionState.RUNNING

    def stop_macro(self) -> None:
        """Stop any running or paused macro execution."""
        if self.state in (MacroExecutionState.RUNNING, MacroExecutionState.PAUSED):
            self.state = MacroExecutionState.STOPPED

        # Join background thread if present
        if self.execution_thread and self.execution_thread.is_alive():
            try:
                self.execution_thread.join(timeout=1.0)
            except Exception as e:
                logger.warning(f"Failed to join execution thread: {e}")

    def _execute_macro_thread(self):
        """Execute macro in background thread"""
        error_reported = False
        try:
            macro = self.current_macro
            if not macro:
                return

            # Get timeout setting (default: 30 seconds). Macro-level override takes precedence.
            timeout_seconds = 30
            if self.config and hasattr(self.config, "macro_execution_timeout"):
                timeout_seconds = self.config.macro_execution_timeout
            if macro.execution_timeout is not None:
                timeout_seconds = macro.execution_timeout

            # Track start time for timeout enforcement
            start_time = time.monotonic()
            deadline = start_time + timeout_seconds

            # Execute macro 'repeat' times
            for repeat_count in range(macro.repeat):
                # Check for timeout
                elapsed_time = time.monotonic() - start_time
                if elapsed_time > timeout_seconds:
                    error_msg = (
                        f"Macro exceeded {timeout_seconds}s timeout (elapsed: {elapsed_time:.1f}s)"
                    )
                    logger.error(error_msg)
                    if self.on_error:
                        self.on_error(error_msg)
                        error_reported = True
                    self.state = MacroExecutionState.ERROR
                    return

                if self.state == MacroExecutionState.STOPPED:
                    logger.info("Macro execution stopped by user")
                    break

                logger.debug(f"Executing macro repeat {repeat_count + 1}/{macro.repeat}")

                # Execute each step
                for step_idx, step in enumerate(macro.steps):
                    # Pausing doesn't suspend the safety deadline; the check
                    # below runs after the wait so an expired pause errors out.
                    self._wait_while_paused(deadline)

                    # Check for timeout in inner loop too
                    elapsed_time = time.monotonic() - start_time
                    if elapsed_time > timeout_seconds:
                        error_msg = f"Macro exceeded {timeout_seconds}s timeout (elapsed: {elapsed_time:.1f}s)"
                        logger.error(error_msg)
                        if self.on_error:
                            self.on_error(error_msg)
                            error_reported = True
                        self.state = MacroExecutionState.ERROR
                        return

                    if self.state == MacroExecutionState.STOPPED:
                        logger.info("Macro execution stopped by user")
                        break

                    try:
                        self._execute_step(step, deadline=deadline)

                        # Callback for each step
                        if self.on_step_executed:
                            self.on_step_executed(step_idx + 1, len(macro.steps))

                    except Exception as e:
                        logger.error(f"Error executing step {step_idx + 1}: {e}")
                        if self.on_error:
                            self.on_error(f"Error in step {step_idx + 1}: {str(e)}")
                            error_reported = True
                        raise

                # Check if a long step inside the loop exceeded the deadline
                elapsed_time = time.monotonic() - start_time
                if self.state != MacroExecutionState.STOPPED and elapsed_time > timeout_seconds:
                    error_msg = (
                        f"Macro exceeded {timeout_seconds}s timeout (elapsed: {elapsed_time:.1f}s)"
                    )
                    logger.error(error_msg)
                    if self.on_error:
                        self.on_error(error_msg)
                        error_reported = True
                    self.state = MacroExecutionState.ERROR
                    return

            if self.state == MacroExecutionState.STOPPED:
                return

            # Macro completed successfully
            self.state = MacroExecutionState.COMPLETED
            logger.info(f"Macro execution completed: {macro.name}")

            if self.on_macro_finished:
                self.on_macro_finished(macro)

        except Exception as e:
            self.state = MacroExecutionState.ERROR
            logger.error(f"Macro execution error: {e}")
            if self.on_error and not error_reported:
                self.on_error(f"Macro execution error: {str(e)}")
        finally:
            self._release_held_keys()

    def _wait_while_paused(self, deadline: float) -> None:
        """Block between steps while paused; returns on resume, stop or deadline."""
        while self.state == MacroExecutionState.PAUSED and time.monotonic() <= deadline:
            time.sleep(0.05)

    def _release_held_keys(self) -> None:
        """Release every key a KEY_DOWN step left pressed."""
        if self.keyboard_controller:
            for key in reversed(self._held_keys):
                try:
                    self.keyboard_controller.release(key)
                except Exception as e:
                    logger.warning(f"Failed to release held key {key}: {e}")
        self._held_keys.clear()

    def _interruptible_sleep(self, duration_sec: float, deadline: Optional[float] = None):
        """
        Sleep for duration, waking up immediately if stopped or if deadline expires.

        Args:
            duration_sec: Duration to sleep in seconds
            deadline: Optional monotonic deadline timestamp
        """
        end_time = time.monotonic() + max(0.0, duration_sec)
        if deadline is not None:
            end_time = min(end_time, deadline)
        while time.monotonic() < end_time:
            if self.state == MacroExecutionState.STOPPED:
                return
            # Sleep in small increments to remain responsive
            sleep_chunk = min(0.1, end_time - time.monotonic())
            if sleep_chunk > 0:
                time.sleep(sleep_chunk)

    def _execute_step(self, step: MacroStep, deadline: Optional[float] = None):
        """
        Execute a single macro step

        Args:
            step: MacroStep to execute
            deadline: Optional monotonic execution timeout deadline
        """
        # Add optional jitter to delays (respecting step jitter or macro-level jitter)
        delay = step.duration_ms if step.duration_ms > 0 else 0
        if step.type == MacroStepType.DELAY.value:
            jitter_max = step.delay_jitter_ms
            if (
                jitter_max <= 0
                and self.current_macro is not None
                and self.current_macro.randomize_delay
                and self.current_macro.delay_jitter_ms > 0
            ):
                jitter_max = self.current_macro.delay_jitter_ms
            if jitter_max > 0:
                jitter = secrets.randbelow(jitter_max + 1)
                delay = delay + jitter

        try:
            if step.type == MacroStepType.KEY_PRESS.value:
                if step.key is None:
                    raise ValueError("Key press step requires a key")
                self._press_key(step.key)
                if delay > 0:
                    self._interruptible_sleep(delay / 1000.0, deadline=deadline)

            elif step.type == MacroStepType.KEY_DOWN.value:
                if step.key is None:
                    raise ValueError("Key down step requires a key")
                self._key_down(step.key)
                if step.duration_ms > 0:
                    self._interruptible_sleep(step.duration_ms / 1000.0, deadline=deadline)
                    self._key_up(step.key)

            elif step.type == MacroStepType.KEY_UP.value:
                if step.key is None:
                    raise ValueError("Key up step requires a key")
                self._key_up(step.key)

            elif step.type == MacroStepType.KEY_SEQUENCE.value:
                if step.key is None:
                    raise ValueError("Key sequence step requires text")
                self._type_sequence(step.key)
                if delay > 0:
                    self._interruptible_sleep(delay / 1000.0, deadline=deadline)

            elif step.type == MacroStepType.MOUSE_MOVE.value:
                if step.x is None or step.y is None:
                    raise ValueError("Mouse move step requires x and y coordinates")
                self._move_mouse(step.x, step.y)
                if delay > 0:
                    self._interruptible_sleep(delay / 1000.0, deadline=deadline)

            elif step.type == MacroStepType.MOUSE_CLICK.value:
                if step.button is None:
                    raise ValueError("Mouse click step requires a button")
                self._click_mouse(step.button, step.x, step.y)
                if delay > 0:
                    self._interruptible_sleep(delay / 1000.0, deadline=deadline)

            elif step.type == MacroStepType.MOUSE_SCROLL.value:
                if step.x is None or step.y is None:
                    raise ValueError("Mouse scroll step requires x and y coordinates")
                self._scroll_mouse(step.x, step.y, step.scroll_amount)
                if delay > 0:
                    self._interruptible_sleep(delay / 1000.0, deadline=deadline)

            elif step.type == MacroStepType.DELAY.value:
                self._interruptible_sleep(delay / 1000.0, deadline=deadline)

            # Handle UI/legacy actions via the MacroManager
            elif self.macro_manager and step.type in self.macro_manager.action_handlers:
                logger.debug(f"Executing UI action: {step.type}")
                handler = self.macro_manager.action_handlers[step.type]

                # Note: UI action steps typically don't have parameters
                # For SEND_MESSAGE action, the text would be stored in 'key' field
                params = {}
                if step.type == MacroStepType.SEND_MESSAGE.value and step.key:
                    params["message"] = step.key

                # Execute the handler
                handler(**params)

                # Apply delay if specified
                if delay > 0:
                    self._interruptible_sleep(delay / 1000.0, deadline=deadline)

            # Handle known UI actions without registered handlers
            elif step.type in [e.value for e in MacroStepType]:
                logger.warning(f"Skipping unhandled legacy/UI action type: {step.type}")
            else:
                raise ValueError(f"Unknown macro step type: {step.type}")

        except Exception as e:
            logger.error(f"Error executing step {step.type}: {e}")
            raise

    def _press_key(self, key_combo: str):
        """Press and release a key or key combination"""
        if not self.keyboard_controller:
            return

        keys = self._parse_key_combo(key_combo)
        pressed: list = []

        try:
            # Press all keys
            for key in keys:
                self.keyboard_controller.press(key)
                pressed.append(key)
                time.sleep(0.01)  # Small delay between key press
        finally:
            # Always release every key that was successfully pressed
            for key in reversed(pressed):
                try:
                    self.keyboard_controller.release(key)
                    time.sleep(0.01)
                except Exception as exc:
                    logger.warning(f"Failed to release key {key}: {exc}")

    def _key_down(self, key_combo: str):
        """Press down a key without releasing"""
        if not self.keyboard_controller:
            return

        keys = self._parse_key_combo(key_combo)

        for key in keys:
            self.keyboard_controller.press(key)
            self._held_keys.append(key)
            time.sleep(0.01)

    def _key_up(self, key_combo: str):
        """Release a pressed key"""
        if not self.keyboard_controller:
            return

        keys = self._parse_key_combo(key_combo)

        for key in reversed(keys):
            self.keyboard_controller.release(key)
            if key in self._held_keys:
                self._held_keys.remove(key)
            time.sleep(0.01)

    def _type_sequence(self, text: str):
        """Type a sequence of characters"""
        if not self.keyboard_controller:
            return

        for char in text:
            self.keyboard_controller.type(char)
            time.sleep(0.01)  # Small delay between characters

    def _move_mouse(self, x: int, y: int):
        """Move mouse to position"""
        if not self.mouse_controller:
            return

        self.mouse_controller.position = (x, y)

    def _click_mouse(self, button: str, x: Optional[int] = None, y: Optional[int] = None):
        """Click mouse button"""
        if not self.mouse_controller:
            return

        # Move to position if specified
        if x is not None and y is not None:
            self.mouse_controller.position = (x, y)

        # Click button
        button_map = {
            "left": mouse.Button.left,
            "right": mouse.Button.right,
            "middle": mouse.Button.middle,
        }

        click_button = button_map.get(button, mouse.Button.left)
        self.mouse_controller.click(click_button)

    def _scroll_mouse(self, x: int, y: int, amount: int):
        """
        Scroll mouse wheel

        Note: Scroll direction behavior may vary by OS:
        - Windows: Positive amount scrolls up, negative scrolls down
        - macOS: Direction may be inverted if "natural scrolling" is enabled
        - Linux: Behavior depends on desktop environment settings

        Args:
            x: X coordinate to scroll at
            y: Y coordinate to scroll at
            amount: Scroll amount (positive = up on Windows, negative = down)
        """
        if not self.mouse_controller:
            return

        # Move to position
        self.mouse_controller.position = (x, y)

        # Scroll (dx=0, dy=amount)
        # pynput uses (dx, dy) where dy is vertical scroll
        self.mouse_controller.scroll(0, amount)

    def _parse_key_combo(self, key_combo: str) -> list:
        """
        Parse key combination string into pynput keys

        Args:
            key_combo: Key combination string (e.g., "ctrl+shift+a")

        Returns:
            List of pynput Key/KeyCode objects
        """
        if not Key or not KeyCode:
            return []

        keys = []
        parts = key_combo.lower().split("+")

        for part in parts:
            part = part.strip()

            # Map common key names
            key_map = {
                "ctrl": Key.ctrl_l,
                "control": Key.ctrl_l,
                "shift": Key.shift_l,
                "alt": Key.alt_l,
                "win": Key.cmd,
                "cmd": Key.cmd,
                "super": Key.cmd,
                "tab": Key.tab,
                "esc": Key.esc,
                "escape": Key.esc,
                "enter": Key.enter,
                "return": Key.enter,
                "space": Key.space,
                "backspace": Key.backspace,
                "delete": Key.delete,
                "up": Key.up,
                "down": Key.down,
                "left": Key.left,
                "right": Key.right,
                "home": Key.home,
                "end": Key.end,
                "pageup": Key.page_up,
                "pagedown": Key.page_down,
                "f1": Key.f1,
                "f2": Key.f2,
                "f3": Key.f3,
                "f4": Key.f4,
                "f5": Key.f5,
                "f6": Key.f6,
                "f7": Key.f7,
                "f8": Key.f8,
                "f9": Key.f9,
                "f10": Key.f10,
                "f11": Key.f11,
                "f12": Key.f12,
            }

            if part in key_map:
                keys.append(key_map[part])
            elif len(part) == 1:
                # Single character key
                try:
                    keys.append(KeyCode.from_char(part))
                except ValueError:
                    logger.warning(f"Cannot convert character to key: {part}")
            else:
                logger.warning(f"Unknown key: {part}")

        return keys

    def pause_macro(self):
        """Pause currently executing macro"""
        if self.state == MacroExecutionState.RUNNING:
            self.state = MacroExecutionState.PAUSED
            logger.info("Macro execution paused")

    def resume_macro(self):
        """Resume paused macro"""
        if self.state == MacroExecutionState.PAUSED:
            self.state = MacroExecutionState.RUNNING
            logger.info("Macro execution resumed")

    def _validate_macro(self, macro: Macro) -> tuple[bool, list]:
        """
        Quick validation of macro before execution

        Returns:
            Tuple of (is_valid, error_list)
        """
        errors = []

        if not macro.name:
            errors.append("Macro name is empty")

        if len(macro.steps) == 0:
            errors.append("Macro has no steps")

        if macro.repeat < 1:
            errors.append("Repeat count must be at least 1")

        # Check that we have required input simulation capabilities
        if not PYNPUT_AVAILABLE:
            errors.append("Input simulation library (pynput) not available")

        return len(errors) == 0, errors

    def get_state(self) -> MacroExecutionState:
        """Get current execution state"""
        return self.state
