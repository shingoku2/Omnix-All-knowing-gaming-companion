"""
Session Logger Module
Tracks user interactions and AI responses per game profile for coaching and recap
"""

import json
import logging
import os
import re
import tempfile
import threading
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

_SESSION_ID_RE = re.compile(r"\d{8}_\d{6}(?:_\d+)?")
_SAFE_PROFILE_RE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass
class SessionEvent:
    """
    Represents a single event in a gaming session

    Attributes:
        timestamp: When the event occurred
        event_type: Type of event ('question', 'answer', 'macro', 'knowledge_query', etc.)
        game_profile_id: Associated game profile
        content: Event content (question text, answer summary, etc.)
        meta: Additional metadata
    """

    timestamp: datetime
    event_type: str
    game_profile_id: str
    content: str
    meta: Dict = field(default_factory=dict)

    def __post_init__(self):
        # Convert string timestamp back to datetime if needed
        if isinstance(self.timestamp, str):
            self.timestamp = datetime.fromisoformat(self.timestamp)

    def to_dict(self) -> Dict:
        """Convert to dictionary for JSON serialization"""
        data = asdict(self)
        data["timestamp"] = self.timestamp.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: Dict) -> "SessionEvent":
        """Create from dictionary"""
        valid_fields = {"timestamp", "event_type", "game_profile_id", "content", "meta"}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)


class SessionLogger:
    """
    Logs gaming session events for coaching and recap features
    """

    # Maximum events kept per session. The in-memory buffer is the source
    # for every full rewrite of the session file, so it must hold the whole
    # (capped) session or older events are erased from disk.
    MAX_EVENTS_ON_DISK = 500

    # Session timeout (if no events for this duration, consider it a new session)
    SESSION_TIMEOUT = timedelta(hours=2)

    def __init__(self, config_dir: Optional[str] = None):
        """
        Initialize session logger

        Args:
            config_dir: Directory to store session logs (defaults to ~/.gaming_ai_assistant)
        """
        if config_dir is None:
            config_dir = os.getenv("OMNIX_CONFIG_DIR") or os.path.expanduser(
                "~/.gaming_ai_assistant"
            )

        self.config_dir = Path(config_dir).expanduser()
        self.logs_dir = self.config_dir / "session_logs"
        self.logs_dir.mkdir(parents=True, exist_ok=True)

        # In-memory event storage: {game_profile_id: deque of events}
        self.events: Dict[str, deque] = {}

        # Current session IDs: {game_profile_id: session_id}
        self.current_sessions: Dict[str, str] = {}

        # Last event timestamps: {game_profile_id: datetime}
        self.last_event_time: Dict[str, datetime] = {}

        # Re-entrant lock protecting in-memory session state and disk writes
        self._save_lock = threading.RLock()

        logger.info(f"SessionLogger initialized at {self.logs_dir}")

    @staticmethod
    def _safe_profile_prefix(game_profile_id: str) -> str:
        """Sanitize profile ID for safe use in session filenames."""
        sanitized = _SAFE_PROFILE_RE.sub("_", str(game_profile_id or "unknown")).strip(".")
        return sanitized or "unknown"

    def _get_session_file(self, game_profile_id: str, session_id: str) -> Path:
        """Get the file path for a session log"""
        safe_profile = self._safe_profile_prefix(game_profile_id)
        safe_session = _SAFE_PROFILE_RE.sub("_", str(session_id or "0")).strip(".") or "0"
        return self.logs_dir / f"{safe_profile}_{safe_session}.json"

    def _session_files(self, game_profile_id: str) -> List[Path]:
        """Session files for exactly this profile, most recent first.

        A bare ``{id}_*.json`` glob also matches other profiles that share the
        prefix (``elden`` vs ``elden_ring``), so require the remainder to be a
        session timestamp.
        """
        prefix = f"{self._safe_profile_prefix(game_profile_id)}_"
        prefix_len = len(prefix)
        return sorted(
            (
                path
                for path in self.logs_dir.iterdir()
                if path.is_file()
                and path.suffix == ".json"
                and path.stem.startswith(prefix)
                and _SESSION_ID_RE.fullmatch(path.stem[prefix_len:])
            ),
            reverse=True,
        )

    def _allocate_session_id(self, game_profile_id: str, now: datetime) -> str:
        """Create a unique session ID that never overwrites an existing log file."""
        base_id = now.strftime("%Y%m%d_%H%M%S")
        candidate = base_id
        counter = 1
        while self._get_session_file(game_profile_id, candidate).exists():
            candidate = f"{base_id}_{counter}"
            counter += 1
        return candidate

    def _get_current_session_id(self, game_profile_id: str) -> str:
        """
        Get or create current session ID for a game

        Creates a new session if:
        - No previous session exists
        - Last event was more than SESSION_TIMEOUT ago
        """
        now = datetime.now()

        # Check if we should start a new session
        last_time = self.last_event_time.get(game_profile_id)
        session_id: str
        if last_time is None or (now - last_time) > self.SESSION_TIMEOUT:
            # New session: start a fresh buffer so the previous session's
            # events aren't written into this session's file.
            session_id = self._allocate_session_id(game_profile_id, now)
            self.current_sessions[game_profile_id] = session_id
            self.events[game_profile_id] = deque(maxlen=self.MAX_EVENTS_ON_DISK)
            logger.info(f"Started new session for {game_profile_id}: {session_id}")
        else:
            # Continue existing session
            existing_session_id = self.current_sessions.get(game_profile_id)
            if existing_session_id:
                session_id = existing_session_id
            else:
                # Shouldn't happen, but create one just in case
                session_id = self._allocate_session_id(game_profile_id, now)
                self.current_sessions[game_profile_id] = session_id

        self.last_event_time[game_profile_id] = now
        return session_id

    def log_event(
        self, game_profile_id: str, event_type: str, content: str, meta: Optional[Dict] = None
    ) -> None:
        """
        Log a session event

        Args:
            game_profile_id: Game profile ID
            event_type: Type of event ('question', 'answer', 'macro', etc.)
            content: Event content
            meta: Optional metadata
        """
        try:
            # Create event
            event = SessionEvent(
                timestamp=datetime.now(),
                event_type=event_type,
                game_profile_id=game_profile_id,
                content=content,
                meta=meta or {},
            )

            with self._save_lock:
                # Resolve the session first: a new session resets the buffer.
                session_id = self._get_current_session_id(game_profile_id)

                if game_profile_id not in self.events:
                    self.events[game_profile_id] = deque(maxlen=self.MAX_EVENTS_ON_DISK)

                self.events[game_profile_id].append(event)

                # Persist to disk on every event so a crash/forced kill loses at
                # most the event currently being logged rather than up to 9.
                self._save_session(game_profile_id, session_id)

            logger.debug(f"Logged {event_type} event for {game_profile_id}")

        except Exception as e:
            logger.error(f"Failed to log event: {e}", exc_info=True)

    def _save_session(self, game_profile_id: str, session_id: str) -> None:
        """Save current session to disk"""
        try:
            with self._save_lock:
                if game_profile_id not in self.events:
                    return

                session_file = self._get_session_file(game_profile_id, session_id)

                # Convert events to dict under the lock so deque cannot mutate mid-snapshot
                events_data = [event.to_dict() for event in self.events[game_profile_id]]

                # Limit to MAX_EVENTS_ON_DISK
                if len(events_data) > self.MAX_EVENTS_ON_DISK:
                    events_data = events_data[-self.MAX_EVENTS_ON_DISK :]

                # Save atomically (temp file + rename) so a crash mid-write
                # can't leave a truncated session file.
                temp_path = None
                try:
                    with tempfile.NamedTemporaryFile(
                        "w", delete=False, dir=session_file.parent, encoding="utf-8", suffix=".tmp"
                    ) as f:
                        temp_path = Path(f.name)
                        json.dump(
                            {
                                "game_profile_id": game_profile_id,
                                "session_id": session_id,
                                "events": events_data,
                            },
                            f,
                            indent=2,
                        )
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(temp_path, session_file)
                finally:
                    if temp_path is not None and temp_path.exists():
                        try:
                            temp_path.unlink()
                        except OSError:
                            pass

            logger.debug(f"Saved session {session_id} for {game_profile_id}")

        except Exception as e:
            logger.error(f"Failed to save session: {e}")

    def _load_session(self, game_profile_id: str, session_id: str) -> List[SessionEvent]:
        """Load a session from disk"""
        try:
            session_file = self._get_session_file(game_profile_id, session_id)

            if not session_file.exists():
                return []

            with open(session_file, "r", encoding="utf-8") as f:
                data = json.load(f)

            if not isinstance(data, dict):
                return []

            events: List[SessionEvent] = []
            for raw_event in data.get("events", []):
                if not isinstance(raw_event, dict):
                    continue
                try:
                    events.append(SessionEvent.from_dict(raw_event))
                except Exception as item_exc:
                    logger.warning(
                        "Skipping malformed event in session %s: %s", session_id, item_exc
                    )
            logger.debug(f"Loaded {len(events)} events for session {session_id}")
            return events

        except Exception as e:
            logger.error(f"Failed to load session: {e}")
            return []

    def get_current_session_events(self, game_profile_id: str) -> List[SessionEvent]:
        """
        Get events from the current session

        Args:
            game_profile_id: Game profile ID

        Returns:
            List of events in chronological order
        """
        with self._save_lock:
            if game_profile_id not in self.events:
                return []

            return list(self.events[game_profile_id])

    def get_recent_events(self, game_profile_id: str, limit: int = 50) -> List[SessionEvent]:
        """
        Get recent events across all sessions

        Args:
            game_profile_id: Game profile ID
            limit: Maximum number of events to return

        Returns:
            List of recent events in chronological order
        """
        if limit <= 0:
            return []

        # Get current session events
        with self._save_lock:
            events = self.get_current_session_events(game_profile_id)
            active_session_id = self.current_sessions.get(game_profile_id)

        # If we need more, load from recent session files
        if len(events) < limit:
            session_files = self._session_files(game_profile_id)
            prefix_len = len(self._safe_profile_prefix(game_profile_id)) + 1

            for session_file in session_files[:5]:  # Check last 5 sessions
                # Strip the known "{safe_profile}_" prefix rather than
                # splitting on the first underscore, which mis-parses when
                # game_profile_id itself contains an underscore.
                session_id = session_file.stem[prefix_len:]
                if session_id != active_session_id:
                    # Load historical session
                    historical_events = self._load_session(game_profile_id, session_id)
                    events = historical_events + events

                if len(events) >= limit:
                    break

        # Return most recent events up to limit
        return events[-limit:] if len(events) > limit else events

    def get_session_summary(self, game_profile_id: str) -> Dict:
        """
        Get a summary of the current session

        Args:
            game_profile_id: Game profile ID

        Returns:
            Dictionary with session statistics
        """
        with self._save_lock:
            events = self.get_current_session_events(game_profile_id)
            session_id = self.current_sessions.get(game_profile_id, "unknown")

        if not events:
            return {
                "total_events": 0,
                "session_id": None,
                "start_time": None,
                "duration_minutes": 0,
                "event_types": {},
            }

        # Count event types
        event_types: Dict[str, int] = {}
        for event in events:
            event_types[event.event_type] = event_types.get(event.event_type, 0) + 1

        # Calculate duration
        start_time = events[0].timestamp
        end_time = events[-1].timestamp
        duration = (end_time - start_time).total_seconds() / 60

        return {
            "total_events": len(events),
            "session_id": session_id,
            "start_time": start_time.isoformat(),
            "duration_minutes": round(duration, 1),
            "event_types": event_types,
        }

    def clear_session(self, game_profile_id: str) -> None:
        """
        Clear current session for a game (keeps disk logs)

        Args:
            game_profile_id: Game profile ID
        """
        with self._save_lock:
            if game_profile_id in self.events:
                # Save before clearing
                session_id = self.current_sessions.get(game_profile_id)
                if session_id:
                    self._save_session(game_profile_id, session_id)

                # Clear memory
                del self.events[game_profile_id]
                self.current_sessions.pop(game_profile_id, None)
                self.last_event_time.pop(game_profile_id, None)

                logger.info(f"Cleared session for {game_profile_id}")

    def get_all_sessions(self, game_profile_id: str) -> List[str]:
        """
        Get all session IDs for a game profile

        Args:
            game_profile_id: Game profile ID

        Returns:
            List of session IDs (sorted by date, most recent first)
        """
        session_files = self._session_files(game_profile_id)
        prefix_len = len(self._safe_profile_prefix(game_profile_id)) + 1

        session_ids = []
        for session_file in session_files:
            session_id = session_file.stem[prefix_len:]
            session_ids.append(session_id)

        return session_ids


# Global session logger instance
_session_logger: Optional[SessionLogger] = None


def get_session_logger() -> SessionLogger:
    """Get or create the global session logger instance"""
    global _session_logger
    if _session_logger is None:
        _session_logger = SessionLogger()
    return _session_logger
